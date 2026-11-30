"""Assets API: categories, register, issue/return, export; my assets (ESS)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Q
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import employee_in_scope, my_employee
from apps.core import audit
from apps.core.api.base import CompanyContextMixin
from apps.org.models import Branch

from . import services
from .models import Asset, AssetAssignment, AssetCategory


def _date(v: Any, field: str, required: bool = True) -> dt.date | None:
    if v in (None, ""):
        if required:
            raise serializers.ValidationError({field: "Required."})
        return None
    try:
        return dt.date.fromisoformat(str(v))
    except ValueError as exc:
        raise serializers.ValidationError({field: "Use YYYY-MM-DD."}) from exc


def assignment_json(a: AssetAssignment) -> dict[str, Any]:
    return {
        "id": a.pk,
        "employee": {
            "public_id": str(a.employee.public_id),
            "name": a.employee.full_name,
            "employee_code": a.employee.employee_code,
        },
        "issued_on": a.issued_on,
        "expected_return": a.expected_return,
        "condition_out": a.condition_out,
        "returned_on": a.returned_on,
        "condition_in": a.condition_in,
        "recovery_amount": str(a.recovery_amount),
        "remarks": a.remarks,
    }


def asset_json(x: Asset, *, history: bool = False) -> dict[str, Any]:
    open_a = next((a for a in x.assignments.all() if a.returned_on is None), None)
    data: dict[str, Any] = {
        "public_id": str(x.public_id),
        "asset_tag": x.asset_tag,
        "name": x.name,
        "category": {"public_id": str(x.category.public_id), "name": x.category.name},
        "make": x.make,
        "model": x.model,
        "serial_no": x.serial_no,
        "purchase_date": x.purchase_date,
        "cost": str(x.cost) if x.cost is not None else None,
        "branch": (
            {"public_id": str(x.branch.public_id), "name": x.branch.name} if x.branch else None
        ),
        "status": x.status,
        "notes": x.notes,
        "holder": assignment_json(open_a) if open_a else None,
    }
    if history:
        data["history"] = [assignment_json(a) for a in x.assignments.all()]
    return data


class AssetIn(serializers.Serializer):
    category = serializers.UUIDField()
    asset_tag = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=150)
    make = serializers.CharField(required=False, allow_blank=True, default="")
    model = serializers.CharField(required=False, allow_blank=True, default="")
    serial_no = serializers.CharField(required=False, allow_blank=True, default="")
    purchase_date = serializers.DateField(required=False, allow_null=True)
    cost = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, allow_null=True
    )
    branch = serializers.UUIDField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class CategoryViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "asset"
    min_scope = "company"
    pagination_class = None
    action_permissions = {"create": "create"}

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        services.ensure_categories(company)
        return AssetCategory.objects.filter(company=company).order_by("name")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(operation_id="asset_categories_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(
            [
                {"public_id": str(c.public_id), "code": c.code, "name": c.name}
                for c in self.get_queryset()
            ]
        )

    @extend_schema(
        request=inline_serializer(
            "AssetCategoryIn", {"code": serializers.CharField(), "name": serializers.CharField()}
        ),
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        company = self.require_company(request)
        code = str(request.data.get("code", "")).strip().upper()[:20]
        name = str(request.data.get("name", "")).strip()[:80]
        if not code or not name:
            raise serializers.ValidationError({"code": "Code and name are required."})
        if AssetCategory.objects.filter(company=company, code=code).exists():
            raise serializers.ValidationError({"code": "Already used."})
        c = AssetCategory.objects.create(
            tenant_id=company.tenant_id, company=company, code=code, name=name
        )
        return Response(
            {"public_id": str(c.public_id), "code": c.code, "name": c.name},
            status=status.HTTP_201_CREATED,
        )


class AssetViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "asset"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {
        "create": "create",
        "partial_update": "edit",
        "issue": "edit",
        "return_asset": "edit",
        "set_status": "edit",
        "register": "export",
    }

    def get_queryset(self) -> Any:
        qs = (
            Asset.objects.filter(company=self.require_company(self.request))
            .select_related("category", "branch")
            .prefetch_related("assignments__employee")
        )
        p = self.request.query_params
        if s := p.get("status"):
            qs = qs.filter(status__in=s.split(","))
        if c := p.get("category"):
            qs = qs.filter(category__public_id=c)
        if q := p.get("q"):
            qs = qs.filter(
                Q(asset_tag__icontains=q)
                | Q(name__icontains=q)
                | Q(serial_no__icontains=q)
                | Q(
                    assignments__returned_on__isnull=True,
                    assignments__employee__first_name__icontains=q,
                )
            ).distinct()
        return qs.order_by("asset_tag")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return AssetIn

    def _data(self, request: Request, partial: bool) -> dict[str, Any]:
        s = AssetIn(data=request.data, partial=partial)
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        company = self.require_company(request)
        if "category" in d:
            d["category"] = AssetCategory.objects.filter(
                company=company, public_id=d["category"]
            ).first()
            if d["category"] is None:
                raise serializers.ValidationError({"category": "Unknown."})
        if "branch" in d:
            d["branch"] = (
                Branch.objects.filter(company=company, public_id=d["branch"]).first()
                if d["branch"]
                else None
            )
        return d

    @extend_schema(
        operation_id="assets_list",
        parameters=[OpenApiParameter("status", str), OpenApiParameter("q", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([asset_json(x) for x in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(asset_json(self.get_object(), history=True))

    @extend_schema(request=AssetIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        company = self.require_company(request)
        d = self._data(request, False)
        if Asset.objects.filter(company=company, asset_tag=d["asset_tag"]).exists():
            raise serializers.ValidationError({"asset_tag": "This tag is already used."})
        x = Asset.objects.create(tenant_id=company.tenant_id, company=company, **d)
        audit.record("create", x, after={"tag": x.asset_tag})
        return Response(asset_json(x), status=status.HTTP_201_CREATED)

    @extend_schema(request=AssetIn, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        x = self.get_object()
        before = audit.snapshot(x)
        for k, v in self._data(request, True).items():
            setattr(x, k, v)
        x.save()
        audit.record("update", x, before=before, after=audit.snapshot(x))
        return Response(asset_json(x))

    @extend_schema(
        request=inline_serializer(
            "AssetIssue",
            {
                "employee": serializers.UUIDField(),
                "issued_on": serializers.DateField(),
                "condition": serializers.CharField(required=False),
                "expected_return": serializers.DateField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def issue(self, request: Request, public_id: str | None = None) -> Response:
        employee = employee_in_scope(request, str(request.data.get("employee")), "asset.edit")
        issued = _date(request.data.get("issued_on"), "issued_on")
        if issued is None:
            raise serializers.ValidationError({"issued_on": "Required."})
        services.issue(
            self.get_object(),
            employee,
            issued_on=issued,
            condition=str(request.data.get("condition") or "good"),
            expected_return=_date(request.data.get("expected_return"), "expected_return", False),
            user=request.user,
        )
        return Response(asset_json(self.get_object(), history=True))

    @extend_schema(
        request=inline_serializer(
            "AssetReturn",
            {
                "returned_on": serializers.DateField(),
                "condition": serializers.CharField(),
                "recovery_amount": serializers.DecimalField(
                    max_digits=14, decimal_places=2, required=False
                ),
                "remarks": serializers.CharField(required=False),
                "lost": serializers.BooleanField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="return")
    def return_asset(self, request: Request, public_id: str | None = None) -> Response:
        x = self.get_object()
        a = x.assignments.filter(returned_on__isnull=True).first()
        if a is None:
            raise serializers.ValidationError("This asset is not issued.")
        returned = _date(request.data.get("returned_on"), "returned_on")
        if returned is None:
            raise serializers.ValidationError({"returned_on": "Required."})
        try:
            recovery = Decimal(str(request.data.get("recovery_amount") or "0"))
        except InvalidOperation as exc:
            raise serializers.ValidationError({"recovery_amount": "Enter an amount."}) from exc
        services.return_asset(
            a,
            returned_on=returned,
            condition=str(request.data.get("condition") or "good"),
            recovery=recovery,
            remarks=str(request.data.get("remarks", "")),
            lost=bool(request.data.get("lost")),
            user=request.user,
        )
        return Response(asset_json(self.get_object(), history=True))

    @extend_schema(
        request=inline_serializer("AssetStatus", {"status": serializers.CharField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request: Request, public_id: str | None = None) -> Response:
        return Response(
            asset_json(services.set_status(self.get_object(), str(request.data.get("status"))))
        )

    @extend_schema(
        responses={
            (200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"): bytes
        }
    )
    @action(detail=False, methods=["get"])
    def register(self, request: Request) -> HttpResponse:
        company = self.require_company(request)
        audit.record("export_register", company, after={"report": "assets"})
        response = HttpResponse(
            services.register_workbook(company),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="asset-register.xlsx"'
        return response


class MyAssetsView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        rows = (
            AssetAssignment.objects.filter(employee=employee)
            .select_related("asset__category")
            .order_by("-issued_on")
        )
        return Response(
            [
                {
                    "asset_tag": a.asset.asset_tag,
                    "name": a.asset.name,
                    "category": a.asset.category.name,
                    "serial_no": a.asset.serial_no,
                    "issued_on": a.issued_on,
                    "returned_on": a.returned_on,
                }
                for a in rows
            ]
        )
