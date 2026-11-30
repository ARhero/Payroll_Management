"""Compliance API: settings, calendar, filings (generate / file / challans / download), TDS
deposits, bonus posting, Form 16 (admin and ESS)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any

from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import my_employee, parse_month
from apps.core import audit
from apps.core.api.base import CompanyContextMixin
from apps.core.fields import mask
from apps.statutory.selectors import unverified_counts
from apps.tax.selectors import fy_of

from . import services
from .models import Filing, Form16, ReturnType


def _date(value: Any, field: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        raise serializers.ValidationError({field: "Use YYYY-MM-DD."}) from exc


def _money(value: Any, field: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError) as exc:
        raise serializers.ValidationError({field: "Enter an amount."}) from exc


def _fy(request: Request) -> int:
    raw = request.query_params.get("fy") or (
        request.data.get("fy") if request.method != "GET" else None
    )
    if raw in (None, ""):
        return fy_of(timezone.localdate())
    try:
        return int(str(raw))
    except ValueError as exc:
        raise serializers.ValidationError({"fy": "Use the starting year, e.g. 2026."}) from exc


# ============================================================================ settings
class ComplianceSettingsSerializer(serializers.Serializer):
    responsible_person_name = serializers.CharField(required=False, allow_blank=True)
    responsible_person_designation = serializers.CharField(required=False, allow_blank=True)
    responsible_person_pan = serializers.RegexField(
        r"^([A-Z]{5}[0-9]{4}[A-Z])?$", required=False, allow_blank=True, write_only=True
    )
    responsible_person_pan_masked = serializers.SerializerMethodField()
    responsible_person_email = serializers.EmailField(required=False, allow_blank=True)
    responsible_person_phone = serializers.CharField(required=False, allow_blank=True)
    deductor_category = serializers.CharField(required=False)
    lwf_registrations = serializers.DictField(
        child=serializers.CharField(allow_blank=True), required=False
    )
    bonus_percent = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    bonus_minimum_wage = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, allow_null=True
    )
    form16_signatory_place = serializers.CharField(required=False, allow_blank=True)

    def get_responsible_person_pan_masked(self, obj: Any) -> str | None:
        return mask(obj.responsible_person_pan)

    def update(self, instance: Any, validated: dict[str, Any]) -> Any:
        for k, v in validated.items():
            setattr(instance, k, v)
        instance.save()
        return instance


class SettingsView(CompanyContextMixin, APIView):
    permission_module = "compliance"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "compliance.view" if request.method == "GET" else "compliance.edit"

    @extend_schema(responses=ComplianceSettingsSerializer)
    def get(self, request: Request) -> Response:
        return Response(
            ComplianceSettingsSerializer(services.settings_for(self.require_company(request))).data
        )

    @extend_schema(request=ComplianceSettingsSerializer, responses=ComplianceSettingsSerializer)
    def patch(self, request: Request) -> Response:
        obj = services.settings_for(self.require_company(request))
        s = ComplianceSettingsSerializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        before = audit.snapshot(obj)
        obj = s.save()
        audit.record("update", obj, before=before, after=audit.snapshot(obj))
        return Response(ComplianceSettingsSerializer(obj).data)


class CalendarView(CompanyContextMixin, APIView):
    permission_module = "compliance"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "compliance.view"

    @extend_schema(parameters=[OpenApiParameter("fy", int)], responses={200: dict})
    def get(self, request: Request) -> Response:
        fy = _fy(request)
        return Response(
            {
                "fy": fy,
                "items": services.calendar(self.require_company(request), fy),
                "unverified": unverified_counts(),
            }
        )


# ============================================================================ filings
def filing_json(f: Filing, *, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "public_id": str(f.public_id),
        "return_type": f.return_type,
        "return_label": ReturnType(f.return_type).label,
        "state": f.state_id,
        "period_start": f.period_start,
        "period_end": f.period_end,
        "due_date": f.due_date,
        "status": f.status,
        "version": f.version,
        "revises": str(f.revises.public_id) if f.revises else None,
        "file_name": f.file_name,
        "has_file": bool(f.file),
        "totals": f.totals,
        "params": f.params,
        "warnings": f.warnings,
        "acknowledgement_no": f.acknowledgement_no,
        "filed_on": f.filed_on,
        "generated_at": f.generated_at,
        "challans": [
            {
                "public_id": str(c.public_id),
                "challan_no": c.challan_no,
                "bsr_code": c.bsr_code,
                "amount": str(c.amount),
                "paid_on": c.paid_on,
            }
            for c in f.challans.order_by("paid_on")
        ],
    }
    if detail:
        data["rule_versions"] = f.rule_versions
        data["lines"] = [
            {"employee_code": ln.employee.employee_code if ln.employee else None, **ln.values}
            for ln in f.lines.select_related("employee")[:500]
        ]
        data["line_count"] = f.lines.count()
    return data


class GenerateIn(serializers.Serializer):
    return_type = serializers.ChoiceField(choices=ReturnType.choices)
    period_start = serializers.DateField(required=False)
    month = serializers.CharField(required=False)
    state = serializers.CharField(required=False, allow_blank=True)
    revise = serializers.BooleanField(default=False)
    percent = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)


class FilingViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "compliance"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {
        "generate": "create",
        "filed": "edit",
        "challans": "edit",
        "download": "export",
        "post_bonus": "approve",
        "tds_payment": "edit",
    }

    def get_queryset(self) -> Any:
        qs = Filing.objects.filter(company=self.require_company(self.request)).select_related(
            "revises"
        )
        p = self.request.query_params
        if t := p.get("return_type"):
            qs = qs.filter(return_type=t)
        if p.get("current"):
            qs = qs.exclude(status=Filing.Status.SUPERSEDED)
        if fy := p.get("fy"):
            start = dt.date(int(fy), 4, 1)
            qs = qs.filter(
                period_start__gte=start, period_start__lt=start.replace(year=start.year + 1)
            )
        return qs.order_by("-period_start", "return_type", "state_id", "-version")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return GenerateIn

    @extend_schema(
        operation_id="compliance_filings_list",
        parameters=[OpenApiParameter("return_type", str), OpenApiParameter("fy", int)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([filing_json(f) for f in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(filing_json(self.get_object(), detail=True))

    @extend_schema(request=GenerateIn, responses={201: dict})
    @action(detail=False, methods=["post"])
    def generate(self, request: Request) -> Response:
        s = GenerateIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if d.get("period_start"):
            start = d["period_start"]
        else:
            year, month = parse_month(d.get("month"))
            start = dt.date(year, month, 1)
        filing = services.generate(
            self.require_company(request),
            d["return_type"],
            start=start,
            state=d.get("state") or None,
            user=request.user,
            revise=d["revise"],
            percent=d.get("percent"),
        )
        return Response(filing_json(filing, detail=True), status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer(
            "Filed",
            {"acknowledgement_no": serializers.CharField(), "filed_on": serializers.DateField()},
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def filed(self, request: Request, public_id: str | None = None) -> Response:
        filing = services.mark_filed(
            self.get_object(),
            str(request.data.get("acknowledgement_no", "")),
            _date(request.data.get("filed_on"), "filed_on"),
        )
        return Response(filing_json(filing))

    @extend_schema(
        request=inline_serializer(
            "ChallanIn",
            {
                "challan_no": serializers.CharField(),
                "bsr_code": serializers.CharField(required=False),
                "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                "paid_on": serializers.DateField(),
            },
        ),
        responses={201: dict},
    )
    @action(detail=True, methods=["post"])
    def challans(self, request: Request, public_id: str | None = None) -> Response:
        filing = self.get_object()
        services.add_challan(
            filing,
            challan_no=str(request.data.get("challan_no", "")),
            bsr_code=str(request.data.get("bsr_code", "")),
            amount=_money(request.data.get("amount"), "amount"),
            paid_on=_date(request.data.get("paid_on"), "paid_on"),
            user=request.user,
        )
        filing.refresh_from_db()
        return Response(filing_json(filing), status=status.HTTP_201_CREATED)

    @extend_schema(responses=inline_serializer("FilingUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def download(self, request: Request, public_id: str | None = None) -> Response:
        filing = self.get_object()
        if not filing.file:
            raise Http404
        audit.record("download", filing, after={"file": filing.file_name})
        return Response({"url": filing.file.url, "file_name": filing.file_name})

    @extend_schema(
        request=inline_serializer("PostBonus", {"month": serializers.CharField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="post-bonus")
    def post_bonus(self, request: Request, public_id: str | None = None) -> Response:
        year, month = parse_month(request.data.get("month"))
        count = services.post_bonus(self.get_object(), dt.date(year, month, 1), request.user)
        return Response({"employees": count})

    @extend_schema(
        request=inline_serializer(
            "TdsPayment",
            {
                "month": serializers.CharField(),
                "challan_no": serializers.CharField(),
                "bsr_code": serializers.CharField(),
                "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                "paid_on": serializers.DateField(),
            },
        ),
        responses={201: dict},
    )
    @action(detail=False, methods=["post"], url_path="tds-payment")
    def tds_payment(self, request: Request) -> Response:
        year, month = parse_month(request.data.get("month"))
        filing = services.record_tds_payment(
            self.require_company(request),
            dt.date(year, month, 1),
            challan_no=str(request.data.get("challan_no", "")),
            bsr_code=str(request.data.get("bsr_code", "")),
            amount=_money(request.data.get("amount"), "amount"),
            paid_on=_date(request.data.get("paid_on"), "paid_on"),
            user=request.user,
        )
        return Response(filing_json(filing), status=status.HTTP_201_CREATED)


# ============================================================================ Form 16
def form16_json(f: Form16) -> dict[str, Any]:
    return {
        "public_id": str(f.public_id),
        "employee": {
            "public_id": str(f.employee.public_id),
            "name": f.employee.full_name,
            "employee_code": f.employee.employee_code,
        },
        "fy": f.fy_start_year,
        "has_part_a": bool(f.part_a),
        "has_part_b": bool(f.part_b),
        "signature_status": f.signature_status,
        "published": f.published,
        "generated_at": f.generated_at,
        "summary": f.part_b_data,
    }


class Form16ViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "compliance"
    min_scope = "company"
    lookup_field = "public_id"
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    action_permissions = {
        "generate": "create",
        "part_a": "create",
        "publish": "approve",
        "download": "export",
    }

    def get_queryset(self) -> Any:
        return (
            Form16.objects.filter(
                company=self.require_company(self.request), fy_start_year=_fy(self.request)
            )
            .select_related("employee")
            .order_by("employee__employee_code")
        )

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(parameters=[OpenApiParameter("fy", int)], responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([form16_json(f) for f in page or []])

    @extend_schema(
        request=inline_serializer("F16Gen", {"fy": serializers.IntegerField()}),
        responses={200: dict},
    )
    @action(detail=False, methods=["post"])
    def generate(self, request: Request) -> Response:
        from .tasks import generate_form16

        fy = _fy(request)
        company = self.require_company(request)
        generate_form16.delay(company.pk, fy, request.user.pk)
        return Response({"queued": True, "fy": fy}, status=status.HTTP_202_ACCEPTED)

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "PartA", {"fy": serializers.IntegerField(), "file": serializers.FileField()}
            )
        },
        responses={200: dict},
    )
    @action(detail=False, methods=["post"], url_path="part-a")
    def part_a(self, request: Request) -> Response:
        upload = request.FILES.get("file")
        if upload is None:
            raise serializers.ValidationError({"file": "Attach the zip of Part A PDFs."})
        return Response(services.upload_part_a(self.require_company(request), _fy(request), upload))

    @extend_schema(
        request=inline_serializer("F16Pub", {"fy": serializers.IntegerField()}),
        responses={200: dict},
    )
    @action(detail=False, methods=["post"])
    def publish(self, request: Request) -> Response:
        return Response(
            {"published": services.publish_form16(self.require_company(request), _fy(request))}
        )

    @extend_schema(
        parameters=[OpenApiParameter("part", str)],
        responses=inline_serializer("F16Url", {"url": serializers.CharField()}),
    )
    @action(detail=True, methods=["get"])
    def download(self, request: Request, public_id: str | None = None) -> Response:
        f = (
            Form16.objects.filter(company=self.require_company(request), public_id=public_id)
            .select_related("employee")
            .first()
        )
        if f is None:
            raise Http404
        return _form16_file(f, request.query_params.get("part", "b"))


def _form16_file(f: Form16, part: str) -> Response:
    file = f.part_a if part == "a" else f.part_b
    if not file:
        raise Http404
    audit.record("download", f, object_type="compliance.form16", after={"part": part})
    return Response({"url": file.url})


class MyForm16View(CompanyContextMixin, APIView):
    @extend_schema(operation_id="me_form16_list", responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        rows = Form16.objects.filter(employee=employee, published=True).order_by("-fy_start_year")
        return Response([form16_json(f) for f in rows])


class MyForm16DownloadView(CompanyContextMixin, APIView):
    @extend_schema(
        parameters=[OpenApiParameter("part", str)],
        responses=inline_serializer("MyF16Url", {"url": serializers.CharField()}),
    )
    def get(self, request: Request, public_id: str) -> Response:
        employee = my_employee(request)
        f = Form16.objects.filter(employee=employee, published=True, public_id=public_id).first()
        if f is None:
            raise Http404
        return _form16_file(f, request.query_params.get("part", "b"))
