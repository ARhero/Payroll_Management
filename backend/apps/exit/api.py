"""Exit API: settings, exit requests (HR + ESS resignation), clearance, full & final."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any

from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import employee_in_scope, my_employee
from apps.core import audit
from apps.core.api.base import CompanyContextMixin
from apps.employees.selectors import employees_for

from . import services
from .models import Clearance, ExitRequest, ExitSettings, Settlement


def _date(value: Any, field: str, required: bool = True) -> dt.date | None:
    if value in (None, ""):
        if required:
            raise serializers.ValidationError({field: "Required."})
        return None
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        raise serializers.ValidationError({field: "Use YYYY-MM-DD."}) from exc


def settlement_json(s: Settlement) -> dict[str, Any]:
    return {
        "public_id": str(s.public_id),
        "status": s.status,
        "last_working_day": s.last_working_day,
        "inputs": {k: v for k, v in s.inputs.items() if k not in ("claims", "loans")},
        "lines": [
            {
                "code": ln.code,
                "label": ln.label,
                "kind": ln.kind,
                "amount": str(ln.amount),
                "taxable": ln.taxable,
                "is_manual": ln.is_manual,
                "meta": ln.meta,
            }
            for ln in s.lines.all()
        ],
        "gross_earnings": str(s.gross_earnings),
        "total_deductions": str(s.total_deductions),
        "tds": str(s.tds),
        "net_payable": str(s.net_payable),
        "rule_versions": s.rule_versions,
        "warnings": s.warnings,
        "computed_at": s.computed_at,
        "approved_at": s.approved_at,
        "paid_on": s.paid_on,
        "payment_reference": s.payment_reference,
        "letters": s.letters,
    }


def exit_json(r: ExitRequest, *, detail: bool = False) -> dict[str, Any]:
    e = r.employee
    data: dict[str, Any] = {
        "public_id": str(r.public_id),
        "employee": {
            "public_id": str(e.public_id),
            "name": e.full_name,
            "employee_code": e.employee_code,
            "designation": e.designation.name,
            "department": e.department.name,
        },
        "exit_type": r.exit_type,
        "resignation_date": r.resignation_date,
        "requested_last_day": r.requested_last_day,
        "approved_last_day": r.approved_last_day,
        "notice_days": r.notice_days,
        "notice_waived": r.notice_waived,
        "reason": r.reason,
        "status": r.status,
        "settlement_status": r.settlement.status if hasattr(r, "settlement") else None,
        "created_at": r.created_at,
    }
    if detail:
        data["remarks"] = r.remarks
        data["exit_interview_notes"] = r.exit_interview_notes
        data["clearances"] = [
            {
                "id": c.pk,
                "title": c.title,
                "owner": c.owner,
                "status": c.status,
                "recovery_amount": str(c.recovery_amount),
                "remarks": c.remarks,
                "cleared_at": c.cleared_at,
            }
            for c in r.clearances.all()
        ]
        data["settlement"] = settlement_json(r.settlement) if hasattr(r, "settlement") else None
    return data


class ExitSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExitSettings
        fields = [
            "default_notice_days",
            "notice_days_by_grade",
            "recover_notice_shortfall",
            "notice_pay_basis",
            "notice_divisor_days",
            "encashment_basis",
            "encashment_divisor_days",
            "include_bonus_in_fnf",
            "clearance_items",
        ]

    def validate_clearance_items(self, value: Any) -> Any:
        if not isinstance(value, list) or not all(
            isinstance(i, dict) and i.get("title") for i in value
        ):
            raise serializers.ValidationError("A list of {title, owner}.")
        return value


class SettingsView(CompanyContextMixin, APIView):
    permission_module = "exit"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "exit.view" if request.method == "GET" else "exit.edit"

    @extend_schema(responses=ExitSettingsSerializer)
    def get(self, request: Request) -> Response:
        return Response(
            ExitSettingsSerializer(services.settings_for(self.require_company(request))).data
        )

    @extend_schema(request=ExitSettingsSerializer, responses=ExitSettingsSerializer)
    def patch(self, request: Request) -> Response:
        obj = services.settings_for(self.require_company(request))
        s = ExitSettingsSerializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        before = audit.snapshot(obj)
        obj = s.save()
        audit.record("update", obj, before=before, after=audit.snapshot(obj))
        return Response(ExitSettingsSerializer(obj).data)


class ExitViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "exit"
    lookup_field = "public_id"
    action_permissions = {
        "create": "create",
        "adjust": "edit",
        "clearance": "edit",
        "compute": "edit",
        "approve_settlement": "approve",
        "reopen": "approve",
        "pay": "edit",
    }

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        allowed = employees_for(self.request.user.pk, company.pk, self.request.perms, "exit.view")
        qs = ExitRequest.objects.filter(company=company, employee__in=allowed).select_related(
            "employee__designation", "employee__department"
        )
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status__in=s.split(","))
        return qs.order_by("-created_at")

    def check_permissions(self, request: Request) -> None:
        super().check_permissions(request)
        if self.action not in ("list", "retrieve") and not request.perms.at_least(
            f"exit.{self.action_permissions.get(self.action, 'view')}", "company"
        ):
            self.permission_denied(request)

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(
        operation_id="exits_list",
        parameters=[OpenApiParameter("status", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([exit_json(r) for r in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(exit_json(self.get_object(), detail=True))

    @extend_schema(
        request=inline_serializer(
            "ExitIn",
            {
                "employee": serializers.UUIDField(),
                "exit_type": serializers.CharField(),
                "resignation_date": serializers.DateField(),
                "requested_last_day": serializers.DateField(),
                "reason": serializers.CharField(required=False),
            },
        ),
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        employee = employee_in_scope(request, str(request.data.get("employee")), "exit.create")
        req = services.submit(
            employee,
            {
                "exit_type": request.data.get("exit_type"),
                "resignation_date": _date(
                    request.data.get("resignation_date"), "resignation_date", False
                ),
                "requested_last_day": _date(
                    request.data.get("requested_last_day"), "requested_last_day", False
                ),
                "reason": request.data.get("reason", ""),
            },
            request.user,
            by_hr=True,
        )
        return Response(exit_json(req, detail=True), status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer(
            "ExitAdjust",
            {
                "approved_last_day": serializers.DateField(required=False),
                "notice_waived": serializers.BooleanField(required=False),
                "remarks": serializers.CharField(required=False),
                "exit_interview_notes": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def adjust(self, request: Request, public_id: str | None = None) -> Response:
        data: dict[str, Any] = {
            k: request.data.get(k)
            for k in ("notice_waived", "remarks", "exit_interview_notes")
            if k in request.data
        }
        if "approved_last_day" in request.data:
            data["approved_last_day"] = _date(
                request.data.get("approved_last_day"), "approved_last_day"
            )
        return Response(exit_json(services.update(self.get_object(), data), detail=True))

    @extend_schema(
        request=inline_serializer(
            "ClearanceIn",
            {
                "id": serializers.IntegerField(),
                "status": serializers.CharField(),
                "recovery_amount": serializers.DecimalField(
                    max_digits=14, decimal_places=2, required=False
                ),
                "remarks": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def clearance(self, request: Request, public_id: str | None = None) -> Response:
        req = self.get_object()
        item = Clearance.objects.filter(exit_request=req, pk=request.data.get("id")).first()
        if item is None:
            raise Http404
        try:
            recovery = Decimal(str(request.data.get("recovery_amount") or "0"))
        except InvalidOperation as exc:
            raise serializers.ValidationError({"recovery_amount": "Enter an amount."}) from exc
        services.clear(
            item,
            request.user,
            str(request.data.get("status")),
            recovery,
            str(request.data.get("remarks", "")),
        )
        return Response(exit_json(req, detail=True))

    @extend_schema(
        request=inline_serializer(
            "ComputeFnF",
            {"manual": serializers.ListField(child=serializers.DictField(), required=False)},
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def compute(self, request: Request, public_id: str | None = None) -> Response:
        req = self.get_object()
        manual = request.data.get("manual")
        if manual is not None and not isinstance(manual, list):
            raise serializers.ValidationError(
                {"manual": "A list of {label, kind, amount, taxable}."}
            )
        for m in manual or []:
            if (
                not isinstance(m, dict)
                or not m.get("label")
                or m.get("kind") not in ("earning", "deduction")
            ):
                raise serializers.ValidationError(
                    {"manual": "Each item needs a label, kind (earning/deduction) and amount."}
                )
            try:
                Decimal(str(m.get("amount")))
            except InvalidOperation as exc:
                raise serializers.ValidationError(
                    {"manual": f"{m['label']}: enter an amount."}
                ) from exc
        services.compute_settlement(req, manual, request.user)
        req.refresh_from_db()
        return Response(exit_json(req, detail=True))

    def _settlement(self) -> Settlement:
        req = self.get_object()
        if not hasattr(req, "settlement"):
            raise Http404
        return req.settlement

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="settlement/approve")
    def approve_settlement(self, request: Request, public_id: str | None = None) -> Response:
        services.approve_settlement(self._settlement(), request.user)
        return Response(exit_json(self.get_object(), detail=True))

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="settlement/reopen")
    def reopen(self, request: Request, public_id: str | None = None) -> Response:
        services.reopen(self._settlement())
        return Response(exit_json(self.get_object(), detail=True))

    @extend_schema(
        request=inline_serializer(
            "FnFPay",
            {"paid_on": serializers.DateField(), "payment_reference": serializers.CharField()},
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="settlement/pay")
    def pay(self, request: Request, public_id: str | None = None) -> Response:
        paid_on = _date(request.data.get("paid_on"), "paid_on")
        if paid_on is None:  # _date raises for a missing required value; keeps mypy happy
            raise serializers.ValidationError({"paid_on": "Required."})
        services.mark_paid(
            self._settlement(),
            paid_on,
            str(request.data.get("payment_reference", "")),
            request.user,
        )
        return Response(exit_json(self.get_object(), detail=True))


class MyExitView(CompanyContextMixin, APIView):
    """ESS: see and submit / withdraw my resignation."""

    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        req = ExitRequest.objects.filter(employee=employee).order_by("-created_at").first()
        return Response(
            {
                "notice_days": services.notice_days_for(employee),
                "exit": (
                    exit_json(req, detail=False)
                    | {
                        "clearances": [
                            {"title": c.title, "owner": c.owner, "status": c.status}
                            for c in req.clearances.all()
                        ]
                    }
                    if req
                    else None
                ),
            }
        )

    @extend_schema(
        request=inline_serializer(
            "Resign",
            {
                "requested_last_day": serializers.DateField(required=False),
                "reason": serializers.CharField(),
            },
        ),
        responses={201: dict},
    )
    def post(self, request: Request) -> Response:
        if not request.perms.has("exit.create"):
            raise serializers.ValidationError("You cannot submit a resignation here.")
        employee = my_employee(request)
        req = services.submit(
            employee,
            {
                "requested_last_day": _date(
                    request.data.get("requested_last_day"), "requested_last_day", False
                ),
                "reason": request.data.get("reason", ""),
            },
            request.user,
        )
        return Response(exit_json(req), status=status.HTTP_201_CREATED)


class MyExitWithdrawView(CompanyContextMixin, APIView):
    @extend_schema(request=None, responses={200: dict})
    def post(self, request: Request) -> Response:
        employee = my_employee(request)
        req = ExitRequest.objects.filter(
            employee=employee, status=ExitRequest.Status.PENDING
        ).first()
        if req is None:
            raise Http404
        return Response(exit_json(services.withdraw(req, request.user)))
