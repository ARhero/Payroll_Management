from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import (
    CONFIG_WRITES,
    MonthParam,
    employee_in_scope,
    my_employee,
    parse_month,
)
from apps.attendance.services import month_bounds, today
from apps.core.api.base import AuditedModelViewSet, CompanyContextMixin, error_response
from apps.employees.selectors import employees_for

from . import services
from .models import LeaveLedger, LeavePolicy, LeaveRequest, LeaveType, Session


# ============================================================================ configuration
class LeaveTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeaveType
        fields = [
            "public_id",
            "code",
            "name",
            "is_paid",
            "is_encashable",
            "allow_half_day",
            "color",
            "is_active",
        ]

    def validate_color(self, value: str) -> str:
        if not (len(value) == 7 and value.startswith("#")):
            raise serializers.ValidationError("Use a hex colour like #6366f1.")
        return value


class LeaveTypeViewSet(AuditedModelViewSet):
    model = LeaveType
    serializer_class = LeaveTypeSerializer
    permission_module = "leave"
    action_permissions = CONFIG_WRITES
    pagination_class = None


class LeavePolicySerializer(serializers.ModelSerializer):
    leave_type = serializers.SlugRelatedField(
        slug_field="public_id", queryset=LeaveType.objects.none()
    )
    leave_type_code = serializers.CharField(source="leave_type.code", read_only=True)

    class Meta:
        model = LeavePolicy
        fields = [
            "public_id",
            "leave_type",
            "leave_type_code",
            "effective_from",
            "effective_to",
            "balance_mode",
            "accrual_frequency",
            "accrual_amount",
            "prorate_first_period",
            "max_balance",
            "carry_forward_cap",
            "encash_cap",
            "sandwich_rule",
            "allowed_in_probation",
            "gender",
            "employment_types",
            "min_days_per_request",
            "max_days_per_request",
            "max_days_per_year",
            "notice_days",
            "allow_negative_days",
            "allow_backdated_days",
        ]

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        company = getattr(self.context.get("request"), "company", None)
        fields["leave_type"].queryset = (
            LeaveType.objects.filter(company=company) if company else LeaveType.objects.none()
        )
        return fields

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        start = attrs.get("effective_from", getattr(self.instance, "effective_from", None))
        end = attrs.get("effective_to", getattr(self.instance, "effective_to", None))
        if start and end and end < start:
            raise serializers.ValidationError({"effective_to": "Must be on or after the start."})
        if (
            attrs.get("balance_mode") == "accrual"
            and attrs.get("accrual_frequency") != "none"
            and attrs.get("accrual_amount", Decimal("0")) <= 0
        ):
            raise serializers.ValidationError(
                {"accrual_amount": "Enter the days credited per period."}
            )
        return attrs


class LeavePolicyViewSet(AuditedModelViewSet):
    model = LeavePolicy
    serializer_class = LeavePolicySerializer
    permission_module = "leave"
    action_permissions = CONFIG_WRITES
    pagination_class = None
    select_related = ("leave_type",)

    def get_queryset(self) -> QuerySet[LeavePolicy]:
        qs = super().get_queryset()
        if lt := self.request.query_params.get("leave_type"):
            qs = qs.filter(leave_type__public_id=lt)
        return qs


# ============================================================================ balances
class BalanceRowSerializer(serializers.Serializer):
    leave_type = serializers.SerializerMethodField()
    balance_tracked = serializers.BooleanField()
    opening = serializers.DecimalField(max_digits=7, decimal_places=2)
    accrued = serializers.DecimalField(max_digits=7, decimal_places=2)
    adjusted = serializers.DecimalField(max_digits=7, decimal_places=2)
    availed = serializers.DecimalField(max_digits=7, decimal_places=2)
    encashed = serializers.DecimalField(max_digits=7, decimal_places=2)
    lapsed = serializers.DecimalField(max_digits=7, decimal_places=2)
    closing = serializers.DecimalField(max_digits=7, decimal_places=2)
    pending = serializers.DecimalField(max_digits=7, decimal_places=2)
    available = serializers.DecimalField(max_digits=7, decimal_places=2, allow_null=True)
    used = serializers.DecimalField(max_digits=7, decimal_places=2)

    def get_leave_type(self, row: dict[str, Any]) -> dict[str, Any]:
        t = row["leave_type"]
        return {
            "public_id": str(t.public_id),
            "code": t.code,
            "name": t.name,
            "color": t.color,
            "is_paid": t.is_paid,
            "allow_half_day": t.allow_half_day,
        }


class LedgerSerializer(serializers.ModelSerializer):
    leave_type = serializers.CharField(source="balance.leave_type.code")

    class Meta:
        model = LeaveLedger
        fields = ["leave_type", "kind", "days", "txn_date", "remarks", "created_at"]


class AdjustSerializer(serializers.Serializer):
    employee = serializers.UUIDField()
    leave_type = serializers.UUIDField()
    leave_year = serializers.IntegerField(min_value=2000, max_value=2100)
    days = serializers.DecimalField(max_digits=6, decimal_places=2)
    remarks = serializers.CharField(max_length=300)


def year_param(request: Request, company: Any) -> int:
    value = request.query_params.get("year")
    return int(value) if value else services.leave_year_of(company, today())


class BalanceView(CompanyContextMixin, APIView):
    permission_module = "leave"

    def get_permission_code(self, request: Request) -> str | None:
        return "leave.view" if request.method == "GET" else "leave.edit"

    @extend_schema(
        parameters=[
            OpenApiParameter("employee", str, required=True),
            OpenApiParameter("year", int),
        ],
        responses={200: dict},
    )
    def get(self, request: Request) -> Response:
        employee = employee_in_scope(
            request, request.query_params.get("employee", ""), "leave.view"
        )
        year = year_param(request, employee.company)
        ledger = (
            LeaveLedger.objects.filter(balance__employee=employee, balance__leave_year=year)
            .select_related("balance__leave_type")
            .order_by("-txn_date", "-id")[:200]
        )
        return Response(
            {
                "leave_year": year,
                "balances": BalanceRowSerializer(services.summary(employee, year), many=True).data,
                "ledger": LedgerSerializer(ledger, many=True).data,
            }
        )

    @extend_schema(request=AdjustSerializer, responses={201: dict})
    def post(self, request: Request) -> Response:
        s = AdjustSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        employee = employee_in_scope(request, str(s.validated_data["employee"]), "leave.edit")
        leave_type = LeaveType.objects.filter(
            company=employee.company, public_id=s.validated_data["leave_type"]
        ).first()
        if leave_type is None:
            return error_response("invalid", "Unknown leave type.", 400)
        services.adjust(
            employee,
            leave_type,
            s.validated_data["leave_year"],
            s.validated_data["days"],
            s.validated_data["remarks"],
        )
        return Response({"ok": True}, status=status.HTTP_201_CREATED)


# ============================================================================ requests
class LeaveRequestSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequest
        fields = [
            "public_id",
            "employee",
            "leave_type",
            "from_date",
            "to_date",
            "from_session",
            "to_session",
            "days",
            "day_breakdown",
            "reason",
            "status",
            "created_at",
            "decided_at",
        ]

    def get_employee(self, obj: LeaveRequest) -> dict[str, Any]:
        return {
            "public_id": str(obj.employee.public_id),
            "name": obj.employee.full_name,
            "employee_code": obj.employee.employee_code,
        }

    def get_leave_type(self, obj: LeaveRequest) -> dict[str, Any]:
        return {
            "code": obj.leave_type.code,
            "name": obj.leave_type.name,
            "color": obj.leave_type.color,
        }


class ApplySerializer(serializers.Serializer):
    leave_type = serializers.UUIDField()
    from_date = serializers.DateField()
    to_date = serializers.DateField()
    from_session = serializers.ChoiceField(choices=Session.choices, default=Session.FULL)
    to_session = serializers.ChoiceField(choices=Session.choices, default=Session.FULL)
    reason = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)


def _leave_type(employee: Any, public_id: Any) -> LeaveType:
    leave_type = LeaveType.objects.filter(
        company_id=employee.company_id, public_id=public_id, is_active=True
    ).first()
    if leave_type is None:
        raise serializers.ValidationError({"leave_type": "Unknown leave type."})
    return leave_type


class LeaveRequestViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """Requests of employees in scope (managers: their team). Decisions happen in Approvals."""

    serializer_class = LeaveRequestSerializer
    permission_module = "leave"
    lookup_field = "public_id"
    action_permissions = {"cancel": "edit"}

    def get_queryset(self) -> QuerySet[LeaveRequest]:
        company = self.require_company(self.request)
        code = self.get_permission_code(self.request) or "leave.view"
        allowed = employees_for(self.request.user.pk, company.pk, self.request.perms, code)
        qs = LeaveRequest.objects.filter(employee__in=allowed).select_related(
            "employee", "leave_type"
        )
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        if p.get("employee"):
            qs = qs.filter(employee__public_id=p["employee"])
        if p.get("from"):
            qs = qs.filter(to_date__gte=p["from"])
        if p.get("to"):
            qs = qs.filter(from_date__lte=p["to"])
        return qs

    @extend_schema(request=None, responses=LeaveRequestSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        req = services.cancel(self.get_object(), request.user)
        return Response(LeaveRequestSerializer(req).data)


class LeaveCalendarView(CompanyContextMixin, APIView):
    """Approved and pending leave of everyone in scope for a month (team calendar)."""

    permission_module = "leave"

    @extend_schema(parameters=[MonthParam], responses=LeaveRequestSerializer(many=True))
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        year, month = parse_month(request.query_params.get("month"))
        start, end = month_bounds(year, month)
        allowed = employees_for(request.user.pk, company.pk, request.perms, "leave.view")
        qs = (
            LeaveRequest.objects.filter(
                employee__in=allowed,
                status__in=["approved", "pending"],
                from_date__lte=end,
                to_date__gte=start,
            )
            .select_related("employee", "leave_type")
            .order_by("employee__first_name", "from_date")
        )
        return Response(LeaveRequestSerializer(qs, many=True).data)


class JobsView(CompanyContextMixin, APIView):
    permission_module = "leave"

    def get_permission_code(self, request: Request) -> str | None:
        return "leave.edit"

    @extend_schema(
        request=inline_serializer(
            "LeaveJob",
            {
                "job": serializers.ChoiceField(choices=["accrual", "year_end"]),
                "month": serializers.CharField(required=False),
                "leave_year": serializers.IntegerField(required=False),
            },
        ),
        responses={200: dict},
    )
    def post(self, request: Request) -> Response:
        company = self.require_company(request)
        job = request.data.get("job")
        if job == "accrual":
            year, month = parse_month(request.data.get("month"))
            return Response({"credited": services.run_accruals(company, year, month)})
        if job == "year_end":
            try:
                leave_year = int(request.data.get("leave_year"))
            except (TypeError, ValueError):
                return error_response("invalid", "Give leave_year.", 400)
            return Response(services.run_year_end(company, leave_year))
        return error_response("invalid", "job must be accrual or year_end.", 400)


# ============================================================================ ESS
class MyBalancesView(CompanyContextMixin, APIView):
    @extend_schema(parameters=[OpenApiParameter("year", int)], responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        year = year_param(request, employee.company)
        y_start, y_end = services.year_bounds(employee.company, year)
        return Response(
            {
                "leave_year": year,
                "year_start": y_start,
                "year_end": y_end,
                "balances": BalanceRowSerializer(services.summary(employee, year), many=True).data,
            }
        )


class MyPreviewView(CompanyContextMixin, APIView):
    @extend_schema(request=ApplySerializer, responses={200: dict})
    def post(self, request: Request) -> Response:
        s = ApplySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        employee = my_employee(request)
        d = s.validated_data
        p = services.preview(
            employee,
            _leave_type(employee, d["leave_type"]),
            d["from_date"],
            d["to_date"],
            d["from_session"],
            d["to_session"],
        )
        return Response(
            {
                "days": str(p.days),
                "leave_year": p.leave_year,
                "balance_tracked": p.balance_tracked,
                "available": None if p.available is None else str(p.available),
                "breakdown": [{"date": day.isoformat(), "days": str(f)} for day, f in p.breakdown],
                "errors": p.errors,
            }
        )


class MyLeaveRequestViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = LeaveRequestSerializer
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[LeaveRequest]:
        qs = LeaveRequest.objects.filter(employee__user=self.request.user).select_related(
            "employee", "leave_type"
        )
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status__in=s.split(","))
        return qs

    @extend_schema(request=ApplySerializer, responses={201: LeaveRequestSerializer})
    def create(self, request: Request) -> Response:
        s = ApplySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        employee = my_employee(request)
        if not request.perms.has("leave.create"):
            return error_response("permission_denied", "You cannot apply for leave.", 403)
        d = s.validated_data
        req = services.apply(
            employee,
            request.user,
            _leave_type(employee, d["leave_type"]),
            d["from_date"],
            d["to_date"],
            d["from_session"],
            d["to_session"],
            d["reason"],
        )
        return Response(LeaveRequestSerializer(req).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=LeaveRequestSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        req = self.get_object()
        if req.status == "approved" and req.from_date <= today():
            return error_response(
                "invalid", "Leave that has started can only be cancelled by HR.", 400
            )
        return Response(LeaveRequestSerializer(services.cancel(req, request.user)).data)
