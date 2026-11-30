"""Tax API: admin (settings, rules, declarations, proofs, FBP) and ESS (declaration, proofs,
projection / regime calculator, previous employment, FBP allocation)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Count, Q, QuerySet, Sum
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import CONFIG_WRITES, my_employee
from apps.core import audit
from apps.core.api.base import AuditedModelViewSet, CompanyContextMixin, error_response
from apps.core.fields import mask
from apps.employees.models import Employee
from apps.employees.selectors import employees_for
from apps.payroll.models import ReimbursementCategory, ReimbursementClaim

from . import services
from .models import (
    DeclarationItem,
    FBPAllocation,
    FBPHead,
    InvestmentProof,
    PreviousEmployment,
    TaxDeclaration,
    TaxSettings,
)
from .selectors import TaxBook, fy_bounds, fy_label, fy_of, rules_json, unverified_counts


def fy_param(request: Request) -> int:
    raw = request.query_params.get("fy")
    if raw in (None, "") and request.method != "GET":
        raw = request.data.get("fy")
    if raw in (None, ""):
        return fy_of(timezone.localdate())
    try:
        return int(str(raw))
    except ValueError as exc:
        raise serializers.ValidationError({"fy": "Use the starting year, e.g. 2026."}) from exc


def emp_ref(e: Employee) -> dict[str, Any]:
    return {"public_id": str(e.public_id), "name": e.full_name, "employee_code": e.employee_code}


def money(value: Any, field: str) -> Decimal:
    try:
        return Decimal(str(value if value not in (None, "") else "0"))
    except InvalidOperation as exc:
        raise serializers.ValidationError({field: "Enter an amount."}) from exc


# ============================================================================ serializers
class TaxSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaxSettings
        fields = [
            "declarations_open",
            "declaration_deadline",
            "proofs_open",
            "proof_deadline",
            "verified_only_from_month",
            "fbp_enabled",
            "fbp_window_open",
        ]

    def validate_verified_only_from_month(self, value: int) -> int:
        if not 1 <= value <= 12:
            raise serializers.ValidationError("A calendar month, 1 to 12.")
        return value


def proof_json(p: InvestmentProof) -> dict[str, Any]:
    return {
        "public_id": str(p.public_id),
        "amount": str(p.amount),
        "status": p.status,
        "accepted_amount": str(p.accepted_amount) if p.accepted_amount is not None else None,
        "remarks": p.remarks,
        "uploaded_at": p.uploaded_at,
        "reviewed_at": p.reviewed_at,
    }


def declaration_json(d: TaxDeclaration, *, unmask: bool = False) -> dict[str, Any]:
    prev = PreviousEmployment.objects.filter(
        employee_id=d.employee_id, fy_start_year=d.fy_start_year
    ).first()
    return {
        "public_id": str(d.public_id),
        "employee": emp_ref(d.employee),
        "fy": d.fy_start_year,
        "fy_label": fy_label(d.fy_start_year),
        "regime": d.regime,
        "status": d.status,
        "rent_metro": d.rent_metro,
        "landlord_name": d.landlord_name,
        "landlord_pan": d.landlord_pan if unmask else mask(d.landlord_pan),
        "submitted_at": d.submitted_at,
        "verified_at": d.verified_at,
        "items": [
            {
                "head": i.head_code,
                "declared_amount": str(i.declared_amount),
                "verified_amount": (
                    str(i.verified_amount) if i.verified_amount is not None else None
                ),
                "details": i.details,
                "proofs": [proof_json(p) for p in i.proofs.all()],
            }
            for i in d.items.prefetch_related("proofs").order_by("head_code")
        ],
        "previous_employment": (
            {
                "employer_name": prev.employer_name,
                "taxable_salary": str(prev.taxable_salary),
                "provident_fund": str(prev.provident_fund),
                "professional_tax": str(prev.professional_tax),
                "tds": str(prev.tds),
            }
            if prev
            else None
        ),
    }


class ItemIn(serializers.Serializer):
    head = serializers.CharField()
    declared_amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0")
    )
    details = serializers.DictField(required=False)


class DeclarationIn(serializers.Serializer):
    fy = serializers.IntegerField(required=False)
    regime = serializers.ChoiceField(choices=["old", "new"], required=False)
    rent_metro = serializers.BooleanField(required=False)
    landlord_name = serializers.CharField(required=False, allow_blank=True)
    landlord_pan = serializers.RegexField(
        r"^([A-Z]{5}[0-9]{4}[A-Z])?$", required=False, allow_blank=True
    )
    items = ItemIn(many=True, required=False)
    submit = serializers.BooleanField(default=False)


class PreviousIn(serializers.Serializer):
    fy = serializers.IntegerField(required=False)
    employer_name = serializers.CharField(max_length=160)
    taxable_salary = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0")
    )
    provident_fund = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), default=Decimal("0")
    )
    professional_tax = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), default=Decimal("0")
    )
    tds = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), default=Decimal("0")
    )


# ============================================================================ admin
class SettingsView(CompanyContextMixin, APIView):
    permission_module = "tax"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "tax.view" if request.method == "GET" else "tax.edit"

    @extend_schema(responses=TaxSettingsSerializer)
    def get(self, request: Request) -> Response:
        return Response(
            TaxSettingsSerializer(services.settings_for(self.require_company(request))).data
        )

    @extend_schema(request=TaxSettingsSerializer, responses=TaxSettingsSerializer)
    def patch(self, request: Request) -> Response:
        obj = services.settings_for(self.require_company(request))
        s = TaxSettingsSerializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        before = audit.snapshot(obj)
        obj = s.save()
        audit.record("update", obj, before=before, after=audit.snapshot(obj))
        return Response(TaxSettingsSerializer(obj).data)


class RulesView(CompanyContextMixin, APIView):
    """Read-only tax rules for a FY (edited by the platform admin)."""

    @extend_schema(parameters=[OpenApiParameter("fy", int)], responses={200: dict})
    def get(self, request: Request) -> Response:
        fy = fy_param(request)
        return Response({**rules_json(fy), "unverified": unverified_counts()})


class DeclarationViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "tax"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {
        "verify": "approve",
        "review": "approve",
        "proof": "view",
        "partial_update": "edit",
    }

    def get_queryset(self) -> QuerySet[TaxDeclaration]:
        company = self.require_company(self.request)
        allowed = employees_for(self.request.user.pk, company.pk, self.request.perms, "tax.view")
        qs = TaxDeclaration.objects.filter(company=company, employee__in=allowed).select_related(
            "employee"
        )
        p = self.request.query_params
        qs = qs.filter(fy_start_year=fy_param(self.request))
        if s := p.get("status"):
            qs = qs.filter(status__in=s.split(","))
        if q := p.get("q"):
            qs = qs.filter(
                Q(employee__first_name__icontains=q)
                | Q(employee__last_name__icontains=q)
                | Q(employee__employee_code__icontains=q)
            )
        if p.get("pending_proofs"):
            qs = qs.filter(items__proofs__status="pending").distinct()
        return qs.order_by("employee__employee_code")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(
        operation_id="tax_declarations_list",
        parameters=[OpenApiParameter("fy", int), OpenApiParameter("status", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        pending: dict[int, int] = {}
        if page:
            pending = dict(
                InvestmentProof.objects.filter(item__declaration__in=page, status="pending")
                .values("item__declaration_id")
                .annotate(n=Count("pk"))
                .values_list("item__declaration_id", "n")
            )
        rows = [
            {
                "public_id": str(d.public_id),
                "employee": emp_ref(d.employee),
                "regime": d.regime,
                "status": d.status,
                "submitted_at": d.submitted_at,
                "pending_proofs": pending.get(d.pk, 0),
            }
            for d in page or []
        ]
        return self.get_paginated_response(rows)

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        d = self.get_object()
        return Response(declaration_json(d))

    @extend_schema(request=DeclarationIn, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        d = self.get_object()
        s = DeclarationIn(data=request.data)
        s.is_valid(raise_exception=True)
        services.save_declaration(d.employee, d.fy_start_year, s.validated_data, as_admin=True)
        d.refresh_from_db()
        return Response(declaration_json(d))

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def verify(self, request: Request, public_id: str | None = None) -> Response:
        d = services.verify_declaration(self.get_object(), request.user)
        return Response(declaration_json(d))

    @extend_schema(
        request=inline_serializer(
            "ProofReview",
            {
                "proof": serializers.UUIDField(),
                "status": serializers.ChoiceField(choices=["accepted", "rejected"]),
                "accepted_amount": serializers.DecimalField(
                    max_digits=14, decimal_places=2, required=False, allow_null=True
                ),
                "remarks": serializers.CharField(required=False, allow_blank=True),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def review(self, request: Request, public_id: str | None = None) -> Response:
        d = self.get_object()
        proof = InvestmentProof.objects.filter(
            item__declaration=d, public_id=request.data.get("proof")
        ).first()
        if proof is None:
            raise Http404
        raw = request.data.get("accepted_amount")
        services.review_proof(
            proof,
            request.user,
            str(request.data.get("status", "")),
            None if raw in (None, "") else money(raw, "accepted_amount"),
            str(request.data.get("remarks", "")),
        )
        return Response(declaration_json(d))

    @extend_schema(
        parameters=[OpenApiParameter("proof", str, required=True)],
        responses=inline_serializer("ProofUrl", {"url": serializers.CharField()}),
    )
    @action(detail=True, methods=["get"])
    def proof(self, request: Request, public_id: str | None = None) -> Response:
        d = self.get_object()
        proof = InvestmentProof.objects.filter(
            item__declaration=d, public_id=request.query_params.get("proof")
        ).first()
        if proof is None:
            raise Http404
        audit.record("download", d, after={"proof": str(proof.public_id)})
        return Response({"url": proof.file.url})


class FBPHeadSerializer(serializers.ModelSerializer):
    category = serializers.SlugRelatedField(
        slug_field="code", queryset=ReimbursementCategory.objects.none()
    )
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = FBPHead
        fields = ["public_id", "category", "category_name", "annual_limit", "is_active"]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request is not None and getattr(request, "company", None) is not None:
            self.fields["category"].queryset = ReimbursementCategory.objects.filter(
                company=request.company
            )

    def validate_category(self, value: ReimbursementCategory) -> ReimbursementCategory:
        if value.is_taxable:
            raise serializers.ValidationError(
                "Flexible benefits must use a non-taxable claim category."
            )
        return value

    def validate_annual_limit(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("Must be more than zero.")
        return value


class FBPHeadViewSet(AuditedModelViewSet):
    model = FBPHead
    serializer_class = FBPHeadSerializer
    permission_module = "tax"
    min_scope = "company"
    action_permissions = {**CONFIG_WRITES, "settle": "approve"}
    select_related = ("category",)
    pagination_class = None

    @extend_schema(
        request=inline_serializer("FBPSettle", {"fy": serializers.IntegerField()}),
        responses={200: dict},
    )
    @action(detail=False, methods=["post"])
    def settle(self, request: Request) -> Response:
        fy = fy_param(request)
        done = services.settle_fbp(self.require_company(request), fy)
        return Response({"settled": done})


# ============================================================================ ESS
def _require(request: Request, code: str) -> Response | None:
    if not request.perms.has(code):
        return error_response("permission_denied", "You cannot change tax details.", 403)
    return None


class MyDeclarationView(CompanyContextMixin, APIView):
    @extend_schema(parameters=[OpenApiParameter("fy", int)], responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        fy = fy_param(request)
        decl = services.declaration_for(employee, fy)
        settings = services.settings_for(employee.company)
        book = TaxBook.load(fy)
        return Response(
            {
                **declaration_json(decl, unmask=True),
                "window": TaxSettingsSerializer(settings).data,
                "regimes": [{"code": r.code, "label": r.label} for r in book.regimes.values()],
                "default_regime": book.default_regime,
            }
        )

    @extend_schema(request=DeclarationIn, responses={200: dict})
    def put(self, request: Request) -> Response:
        if denied := _require(request, "tax.create"):
            return denied
        employee = my_employee(request)
        s = DeclarationIn(data=request.data)
        s.is_valid(raise_exception=True)
        fy = s.validated_data.get("fy") or fy_of(timezone.localdate())
        decl = services.save_declaration(
            employee, fy, s.validated_data, submit=s.validated_data.get("submit", False)
        )
        return Response(declaration_json(decl, unmask=True))


class MyProofView(CompanyContextMixin, APIView):
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "ProofIn",
                {
                    "fy": serializers.IntegerField(required=False),
                    "head": serializers.CharField(),
                    "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                    "file": serializers.FileField(),
                },
            )
        },
        responses={201: dict},
    )
    def post(self, request: Request) -> Response:
        if denied := _require(request, "tax.create"):
            return denied
        employee = my_employee(request)
        fy = fy_param(request)
        decl = services.declaration_for(employee, fy)
        item = DeclarationItem.objects.filter(
            declaration=decl, head_code=request.data.get("head")
        ).first()
        if item is None:
            return error_response(
                "invalid",
                "Declare an amount for this head first.",
                400,
                {"head": ["Not declared."]},
            )
        file = request.FILES.get("file")
        if file is None:
            return error_response("invalid", "Attach the proof.", 400, {"file": ["Required."]})
        proof = services.upload_proof(item, file, money(request.data.get("amount"), "amount"))
        return Response(proof_json(proof), status=status.HTTP_201_CREATED)


class MyProjectionView(CompanyContextMixin, APIView):
    """GET: old vs new regime with saved declarations. POST: the same with what-if amounts."""

    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        latest = services.latest_computation(employee)
        return Response(
            {
                **services.project(employee),
                "latest_run": (
                    {
                        "month": latest.payroll_employee.run.period_start.strftime("%Y-%m"),
                        "regime": latest.regime,
                        "total_tax": str(latest.total_tax),
                        "monthly_tds": str(latest.monthly_tds),
                        "tds_till_date": str(latest.tds_till_date),
                        "lines": latest.lines,
                    }
                    if latest and latest.payroll_employee
                    else None
                ),
            }
        )

    @extend_schema(
        request=inline_serializer(
            "WhatIf",
            {
                "claims": serializers.DictField(
                    child=serializers.DecimalField(max_digits=14, decimal_places=2)
                ),
                "rent_paid": serializers.DecimalField(
                    max_digits=14, decimal_places=2, required=False
                ),
                "rent_metro": serializers.BooleanField(required=False),
                "parents_senior": serializers.BooleanField(required=False),
            },
        ),
        responses={200: dict},
    )
    def post(self, request: Request) -> Response:
        employee = my_employee(request)
        claims = request.data.get("claims") or {}
        if not isinstance(claims, dict):
            return error_response("invalid", "claims must be an object.", 400)
        data: dict[str, Any] = dict(request.data)
        overrides: dict[str, Any] = {
            "claims": {str(k): money(v, "claims") for k, v in claims.items()},
            **{k: data[k] for k in ("rent_paid", "rent_metro", "parents_senior") if k in data},
        }
        return Response(services.project(employee, overrides=overrides))


class MyPreviousEmploymentView(CompanyContextMixin, APIView):
    @extend_schema(request=PreviousIn, responses={200: dict})
    def put(self, request: Request) -> Response:
        if denied := _require(request, "tax.create"):
            return denied
        employee = my_employee(request)
        settings = services.settings_for(employee.company)
        if not settings.declarations_open:
            return error_response("invalid", "The declaration window is closed.", 400)
        s = PreviousIn(data=request.data)
        s.is_valid(raise_exception=True)
        fy = s.validated_data.pop("fy", None) or fy_of(timezone.localdate())
        services.save_previous_employment(employee, fy, s.validated_data)
        return Response(declaration_json(services.declaration_for(employee, fy), unmask=True))


class MyFBPView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        fy = fy_of(timezone.localdate())
        settings = services.settings_for(employee.company)
        start, end = fy_bounds(fy)
        allocations = {
            a.head_id: a for a in FBPAllocation.objects.filter(employee=employee, fy_start_year=fy)
        }
        heads = []
        for h in FBPHead.objects.filter(company=employee.company, is_active=True).select_related(
            "category"
        ):
            a = allocations.get(h.pk)
            claimed = ReimbursementClaim.objects.filter(
                employee=employee,
                category=h.category,
                bill_date__range=(start, end),
                status__in=["pending", "approved", "paid"],
            ).aggregate(t=Sum("amount"))["t"] or Decimal("0")
            heads.append(
                {
                    "code": h.category.code,
                    "name": h.category.name,
                    "annual_limit": str(h.annual_limit),
                    "allocated": str(a.annual_amount) if a else "0",
                    "effective_from": a.effective_from if a else None,
                    "claimed": str(claimed),
                }
            )
        return Response(
            {
                "fy": fy,
                "fy_label": fy_label(fy),
                "enabled": settings.fbp_enabled,
                "window_open": settings.fbp_window_open,
                "heads": heads,
            }
        )

    @extend_schema(
        request=inline_serializer(
            "FBPIn",
            {
                "amounts": serializers.DictField(
                    child=serializers.DecimalField(max_digits=14, decimal_places=2)
                )
            },
        ),
        responses={200: dict},
    )
    def put(self, request: Request) -> Response:
        if denied := _require(request, "tax.create"):
            return denied
        employee = my_employee(request)
        amounts = request.data.get("amounts") or {}
        if not isinstance(amounts, dict):
            return error_response("invalid", "amounts must be an object.", 400)
        services.allocate_fbp(
            employee,
            fy_of(timezone.localdate()),
            {str(k): money(v, "amounts") for k, v in amounts.items()},
        )
        return self.get(request)
