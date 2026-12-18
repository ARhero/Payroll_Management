from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

from django.contrib.auth.models import AnonymousUser
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import exceptions, mixins, permissions, serializers, status, viewsets
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit, context
from apps.core.api.base import AuditedModelViewSet, CompanyContextMixin, error_response
from apps.employees.models import Employee
from apps.employees.selectors import employees_for
from apps.org.models import Branch

from . import services
from .models import (
    AttendanceDay,
    AttendanceDevice,
    AttendancePeriod,
    AttendanceSummary,
    Holiday,
    HolidayCalendar,
    RegularizationRequest,
    Shift,
    ShiftAssignment,
    WeeklyOffPolicy,
)

MonthParam = OpenApiParameter("month", str, description="YYYY-MM (default: current month)")


def parse_month(value: str | None) -> tuple[int, int]:
    if not value:
        today = services.today()
        return today.year, today.month
    try:
        year, month = (int(p) for p in value.split("-"))
        dt.date(year, month, 1)
    except (ValueError, TypeError) as exc:
        raise exceptions.ValidationError({"month": "Use YYYY-MM."}) from exc
    return year, month


def employee_in_scope(request: Request, public_id: str, code: str) -> Employee:
    company = request.company
    employee = (
        employees_for(request.user.pk, company.pk, request.perms, code)
        .filter(public_id=public_id)
        .first()
    )
    if employee is None:
        raise Http404("Employee not found.")
    return employee


def my_employee(request: Request) -> Employee:
    employee = Employee.objects.filter(user=request.user).select_related("company").first()
    if employee is None:
        raise Http404("No employee profile is linked to this login.")
    return employee


def ref(obj: Any) -> dict[str, Any] | None:
    if obj is None:
        return None
    name = obj.full_name if isinstance(obj, Employee) else getattr(obj, "name", str(obj))
    return {"public_id": str(obj.public_id), "name": name}


# ============================================================================ configuration
class ShiftSerializer(serializers.ModelSerializer):
    crosses_midnight = serializers.BooleanField(read_only=True)

    class Meta:
        model = Shift
        fields = [
            "public_id",
            "code",
            "name",
            "start_time",
            "end_time",
            "crosses_midnight",
            "break_minutes",
            "grace_in_minutes",
            "grace_out_minutes",
            "half_day_min_minutes",
            "full_day_min_minutes",
            "late_marks_per_half_day",
            "ot_eligible",
            "ot_after_minutes",
            "is_default",
            "is_active",
        ]

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        half = attrs.get("half_day_min_minutes", getattr(self.instance, "half_day_min_minutes", 0))
        full = attrs.get("full_day_min_minutes", getattr(self.instance, "full_day_min_minutes", 0))
        if full < half:
            raise serializers.ValidationError(
                {"full_day_min_minutes": "Must be at least the half-day minutes."}
            )
        return attrs


class DefaultFlagMixin:
    """Setting is_default on one row clears it on the others (one default per company)."""

    def perform_create(self, serializer: Any) -> None:
        self._clear_default(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer: Any) -> None:
        self._clear_default(serializer)
        super().perform_update(serializer)

    def _clear_default(self, serializer: Any) -> None:
        if serializer.validated_data.get("is_default"):
            qs = self.model.objects.filter(company=self.request.company, is_default=True)
            if serializer.instance is not None:
                qs = qs.exclude(pk=serializer.instance.pk)
            qs.update(is_default=False)


# Config endpoints: employees hold attendance.create (to punch) and leave.create (to apply),
# so every config write is mapped to the stronger `edit` permission (D-025).
CONFIG_WRITES = {"create": "edit", "update": "edit", "partial_update": "edit", "destroy": "edit"}


class EnsureDefaultsMixin:
    def get_queryset(self) -> QuerySet:
        services.ensure_defaults(self.require_company(self.request))
        return super().get_queryset()


class ShiftViewSet(EnsureDefaultsMixin, DefaultFlagMixin, AuditedModelViewSet):
    model = Shift
    serializer_class = ShiftSerializer
    permission_module = "attendance"
    action_permissions = CONFIG_WRITES
    pagination_class = None


class WeeklyOffPolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = WeeklyOffPolicy
        fields = ["public_id", "name", "rules", "is_default"]

    def validate_rules(self, rules: Any) -> Any:
        if not isinstance(rules, list):
            raise serializers.ValidationError("Must be a list.")
        for rule in rules:
            weekday = rule.get("weekday") if isinstance(rule, dict) else None
            weeks = rule.get("weeks", "all") if isinstance(rule, dict) else None
            if weekday not in range(7):
                raise serializers.ValidationError("weekday must be 0 (Mon) to 6 (Sun).")
            if weeks != "all" and not (
                isinstance(weeks, list) and weeks and all(w in range(1, 6) for w in weeks)
            ):
                raise serializers.ValidationError('weeks must be "all" or a list of 1-5.')
        return rules


class WeeklyOffPolicyViewSet(EnsureDefaultsMixin, DefaultFlagMixin, AuditedModelViewSet):
    model = WeeklyOffPolicy
    serializer_class = WeeklyOffPolicySerializer
    permission_module = "attendance"
    action_permissions = CONFIG_WRITES
    pagination_class = None


class HolidaySerializer(serializers.ModelSerializer):
    class Meta:
        model = Holiday
        fields = ["date", "name", "is_optional"]


class HolidayCalendarSerializer(serializers.ModelSerializer):
    holidays = HolidaySerializer(many=True)
    branches = serializers.SlugRelatedField(
        slug_field="public_id", many=True, queryset=Branch.objects.none(), required=False
    )

    class Meta:
        model = HolidayCalendar
        fields = ["public_id", "name", "year", "branches", "holidays"]

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        company = getattr(self.context.get("request"), "company", None)
        fields["branches"].child_relation.queryset = (
            Branch.objects.filter(company=company) if company else Branch.objects.none()
        )
        return fields

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        year = attrs.get("year", getattr(self.instance, "year", None))
        dates = [h["date"] for h in attrs.get("holidays", [])]
        if any(d.year != year for d in dates):
            raise serializers.ValidationError(
                {"holidays": "All dates must be in the calendar year."}
            )
        if len(set(dates)) != len(dates):
            raise serializers.ValidationError({"holidays": "Each date may appear once."})
        return attrs

    @transaction.atomic
    def create(self, validated: dict[str, Any]) -> HolidayCalendar:
        holidays = validated.pop("holidays", [])
        branches = validated.pop("branches", [])
        calendar = HolidayCalendar.objects.create(**validated)
        calendar.branches.set(branches)
        Holiday.objects.bulk_create([Holiday(calendar=calendar, **h) for h in holidays])
        return calendar

    @transaction.atomic
    def update(self, instance: HolidayCalendar, validated: dict[str, Any]) -> HolidayCalendar:
        holidays = validated.pop("holidays", None)
        branches = validated.pop("branches", None)
        for k, v in validated.items():
            setattr(instance, k, v)
        instance.save()
        if branches is not None:
            instance.branches.set(branches)
        if holidays is not None:
            instance.holidays.all().delete()
            Holiday.objects.bulk_create([Holiday(calendar=instance, **h) for h in holidays])
        return instance


class HolidayCalendarViewSet(AuditedModelViewSet):
    model = HolidayCalendar
    serializer_class = HolidayCalendarSerializer
    permission_module = "attendance"
    action_permissions = CONFIG_WRITES
    pagination_class = None

    def get_queryset(self) -> QuerySet[HolidayCalendar]:
        qs = super().get_queryset().prefetch_related("holidays", "branches")
        if year := self.request.query_params.get("year"):
            qs = qs.filter(year=year)
        return qs


class DeviceSerializer(serializers.ModelSerializer):
    branch = serializers.SlugRelatedField(slug_field="public_id", queryset=Branch.objects.none())
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = AttendanceDevice
        fields = [
            "public_id",
            "name",
            "serial_number",
            "branch",
            "branch_name",
            "key_prefix",
            "is_active",
            "last_seen_at",
        ]
        read_only_fields = ["key_prefix", "last_seen_at"]

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        company = getattr(self.context.get("request"), "company", None)
        fields["branch"].queryset = (
            Branch.objects.filter(company=company) if company else Branch.objects.none()
        )
        return fields


class DeviceViewSet(AuditedModelViewSet):
    model = AttendanceDevice
    serializer_class = DeviceSerializer
    permission_module = "attendance"
    pagination_class = None
    action_permissions = {**CONFIG_WRITES, "list": "edit", "retrieve": "edit", "rotate_key": "edit"}
    http_method_names = ["get", "post", "patch", "delete"]

    @extend_schema(responses={201: dict})
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        company = self.require_company(request)
        with transaction.atomic():
            device = s.save(
                company=company, tenant_id=company.tenant_id, key_prefix="", key_hash=""
            )
            audit.record("create", device, after=audit.snapshot(device))
            key = services.issue_device_key(device)
        return Response(
            {**DeviceSerializer(device, context={"request": request}).data, "api_key": key}, 201
        )

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="rotate-key")
    def rotate_key(self, request: Request, public_id: str | None = None) -> Response:
        device = self.get_object()
        return Response({"api_key": services.issue_device_key(device)})


class ShiftAssignmentSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    shift = serializers.CharField(source="shift.code")
    weekly_off_policy = serializers.CharField(source="weekly_off_policy.name")

    class Meta:
        model = ShiftAssignment
        fields = [
            "public_id",
            "employee",
            "shift",
            "weekly_off_policy",
            "effective_from",
            "effective_to",
        ]

    def get_employee(self, obj: ShiftAssignment) -> dict[str, Any] | None:
        return {
            "public_id": str(obj.employee.public_id),
            "name": obj.employee.full_name,
            "employee_code": obj.employee.employee_code,
        }


class AssignShiftSerializer(serializers.Serializer):
    employees = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=2000)
    shift = serializers.UUIDField()
    weekly_off_policy = serializers.UUIDField()
    effective_from = serializers.DateField()


class ShiftAssignmentViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = ShiftAssignmentSerializer
    permission_module = "attendance"
    action_permissions = {"assign": "edit"}

    def get_queryset(self) -> QuerySet[ShiftAssignment]:
        company = self.require_company(self.request)
        qs = ShiftAssignment.objects.filter(company=company).select_related(
            "employee", "shift", "weekly_off_policy"
        )
        if emp := self.request.query_params.get("employee"):
            qs = qs.filter(employee__public_id=emp)
        if self.request.query_params.get("current") == "true":
            today = services.today()
            qs = qs.filter(effective_from__lte=today).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=today)
            )
        return qs.order_by("employee__employee_code", "-effective_from")

    @extend_schema(request=AssignShiftSerializer, responses={200: dict})
    @action(detail=False, methods=["post"])
    def assign(self, request: Request) -> Response:
        s = AssignShiftSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        company = self.require_company(request)
        shift = Shift.objects.filter(company=company, public_id=s.validated_data["shift"]).first()
        policy = WeeklyOffPolicy.objects.filter(
            company=company, public_id=s.validated_data["weekly_off_policy"]
        ).first()
        if shift is None or policy is None:
            return error_response("invalid", "Unknown shift or weekly-off policy.", 400)
        employees = list(
            employees_for(request.user.pk, company.pk, request.perms, "attendance.edit").filter(
                public_id__in=s.validated_data["employees"]
            )
        )
        if len(employees) != len(set(s.validated_data["employees"])):
            return error_response("invalid", "Some employees were not found.", 400)
        count = services.assign_shift(employees, shift, policy, s.validated_data["effective_from"])
        start = s.validated_data["effective_from"]
        services.process_range(company, start, services.today(), [e.pk for e in employees])
        return Response({"assigned": count})


# ============================================================================ device ingestion
class DeviceKeyAuthentication(BaseAuthentication):
    def authenticate(self, request: Request) -> tuple[Any, Any] | None:
        key = request.headers.get("X-Device-Key")
        if not key:
            return None
        device = services.device_for_key(key)
        if device is None:
            raise exceptions.AuthenticationFailed("Unknown or inactive device key.")
        context.set_tenant(device.tenant_id)
        context.set_company(device.company_id)
        return AnonymousUser(), device

    def authenticate_header(self, request: Request) -> str:
        return "Device-Key"


class IsDevice(permissions.BasePermission):
    def has_permission(self, request: Request, view: Any) -> bool:
        return isinstance(request.auth, AttendanceDevice)


class DevicePunchSerializer(serializers.Serializer):
    employee_code = serializers.CharField(max_length=30)
    timestamp = serializers.DateTimeField(
        help_text="ISO 8601 with offset, e.g. 2026-11-03T09:28:00+05:30"
    )
    direction = serializers.ChoiceField(
        choices=["in", "out", "unknown"], required=False, default="unknown"
    )


class DevicePunchView(APIView):
    """Biometric devices post punches here with header `X-Device-Key`."""

    authentication_classes = [DeviceKeyAuthentication]
    permission_classes = [IsDevice]

    @extend_schema(
        request=DevicePunchSerializer(many=True),
        responses=inline_serializer(
            "DevicePunchResult",
            {
                "received": serializers.IntegerField(),
                "stored": serializers.IntegerField(),
                "unknown_employee_codes": serializers.ListField(child=serializers.CharField()),
            },
        ),
    )
    def post(self, request: Request) -> Response:
        s = DevicePunchSerializer(data=request.data, many=True)
        s.is_valid(raise_exception=True)
        if len(s.validated_data) > 5000:
            return error_response("too_many", "Send at most 5000 punches per request.", 400)
        return Response(services.ingest_device_punches(request.auth, list(s.validated_data)))


# ============================================================================ days & register
class AttendanceDaySerializer(serializers.ModelSerializer):
    leave_type = serializers.CharField(source="leave_type.code", default=None)
    shift = serializers.CharField(source="shift.code", default=None)

    class Meta:
        model = AttendanceDay
        fields = [
            "work_date",
            "status",
            "shift",
            "first_in",
            "last_out",
            "worked_minutes",
            "late_minutes",
            "early_out_minutes",
            "is_late",
            "ot_minutes",
            "paid_days",
            "lop_days",
            "leave_days",
            "leave_type",
            "holiday_name",
            "source",
            "remarks",
            "is_locked",
        ]


class ManualDaySerializer(serializers.Serializer):
    """Either a `status` (P, A, HD, WO, H; `auto` removes the override) or `in_time` and
    `out_time`, which the shift rules turn into a status."""

    employee = serializers.UUIDField()
    work_date = serializers.DateField()
    status = serializers.ChoiceField(
        choices=["P", "A", "HD", "WO", "H", "auto"], required=False, allow_blank=True
    )
    in_time = serializers.TimeField(required=False, allow_null=True)
    out_time = serializers.TimeField(required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        has_times = attrs.get("in_time") is not None or attrs.get("out_time") is not None
        if has_times:
            if attrs.get("status"):
                raise serializers.ValidationError("Give either a status or in/out times, not both.")
            if attrs.get("in_time") is None:
                raise serializers.ValidationError({"in_time": "Enter the in time."})
            if attrs.get("out_time") is None:
                raise serializers.ValidationError({"out_time": "Enter the out time."})
        elif not attrs.get("status"):
            raise serializers.ValidationError({"status": "Choose a status or enter times."})
        return attrs


class BulkDaysSerializer(serializers.Serializer):
    employees = serializers.ListField(
        child=serializers.UUIDField(), min_length=1, max_length=services.BULK_MAX_CELLS
    )
    from_date = serializers.DateField()
    to = serializers.DateField()
    status = serializers.ChoiceField(choices=["P", "A", "HD", "WO", "H", "auto"])
    remarks = serializers.CharField(required=False, allow_blank=True, default="")
    only_working_days = serializers.BooleanField(required=False, default=True)


class BulkDaysResultSerializer(serializers.Serializer):
    updated = serializers.IntegerField()
    skipped = serializers.IntegerField()


class AttendanceDayView(CompanyContextMixin, APIView):
    """GET: days for one employee and date range. POST: HR sets a day manually."""

    permission_module = "attendance"

    @extend_schema(
        parameters=[
            OpenApiParameter("employee", str, required=True),
            OpenApiParameter("from", dt.date),
            OpenApiParameter("to", dt.date),
        ],
        responses=AttendanceDaySerializer(many=True),
    )
    def get(self, request: Request) -> Response:
        employee = employee_in_scope(
            request, request.query_params.get("employee", ""), "attendance.view"
        )
        start = request.query_params.get("from")
        end = request.query_params.get("to")
        qs = AttendanceDay.objects.filter(employee=employee).select_related("leave_type", "shift")
        if start:
            qs = qs.filter(work_date__gte=start)
        if end:
            qs = qs.filter(work_date__lte=end)
        return Response(AttendanceDaySerializer(qs[:400], many=True).data)

    def get_permission_code(self, request: Request) -> str | None:
        return "attendance.view" if request.method == "GET" else "attendance.edit"

    @extend_schema(request=ManualDaySerializer, responses=AttendanceDaySerializer)
    def post(self, request: Request) -> Response:
        s = ManualDaySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        data = s.validated_data
        employee = employee_in_scope(request, str(data["employee"]), "attendance.edit")
        if data.get("in_time") is not None:
            day = services.set_day_times(
                employee, data["work_date"], data["in_time"], data["out_time"], data["remarks"]
            )
        else:
            day = services.set_day_manually(
                employee, data["work_date"], data["status"], data["remarks"]
            )
        return Response(AttendanceDaySerializer(day).data)


class BulkDaysView(CompanyContextMixin, APIView):
    """HR marks a status for many employees over a date range in one go."""

    permission_module = "attendance"

    def get_permission_code(self, request: Request) -> str | None:
        return "attendance.edit"

    @extend_schema(request=BulkDaysSerializer, responses=BulkDaysResultSerializer)
    def post(self, request: Request) -> Response:
        s = BulkDaysSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        data = s.validated_data
        wanted = {str(u) for u in data["employees"]}
        employees = list(
            employees_for(request.user.pk, request.company.pk, request.perms, "attendance.edit")
            .filter(public_id__in=wanted)
            .order_by("employee_code")
        )
        if len(employees) != len(wanted):
            raise Http404("One or more employees were not found.")
        result = services.set_days_bulk(
            request.company,
            employees,
            data["from_date"],
            data["to"],
            data["status"],
            data["remarks"],
            data["only_working_days"],
        )
        return Response(result)


class RegisterView(CompanyContextMixin, APIView):
    """Monthly muster: one row per employee, one status per day, with totals."""

    permission_module = "attendance"

    @extend_schema(
        parameters=[
            MonthParam,
            OpenApiParameter("branch", str),
            OpenApiParameter("department", str),
            OpenApiParameter("q", str),
            OpenApiParameter("page", int),
        ],
        responses={200: dict},
    )
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        year, month = parse_month(request.query_params.get("month"))
        start, end = services.month_bounds(year, month)
        employees = employees_for(request.user.pk, company.pk, request.perms, "attendance.view")
        employees = employees.filter(date_of_joining__lte=end).filter(
            Q(date_of_leaving__isnull=True) | Q(date_of_leaving__gte=start)
        )
        p = request.query_params
        if p.get("branch"):
            employees = employees.filter(branch__public_id=p["branch"])
        if p.get("department"):
            employees = employees.filter(department__public_id=p["department"])
        if q := p.get("q"):
            employees = employees.filter(
                Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(employee_code__icontains=q)
            )
        employees = employees.order_by("employee_code").select_related("designation")
        count = employees.count()
        page = max(1, int(p.get("page", 1) or 1))
        page_size = 50
        page_employees = list(employees[(page - 1) * page_size : page * page_size])
        days: defaultdict[int, dict[str, Any]] = defaultdict(dict)
        totals: dict[int, dict[str, Any]] = defaultdict(
            lambda: {"paid": 0, "lop": 0, "late": 0, "ot": 0}
        )
        for d in AttendanceDay.objects.filter(
            employee__in=page_employees, work_date__range=(start, end)
        ).only(
            "employee_id",
            "work_date",
            "status",
            "paid_days",
            "lop_days",
            "is_late",
            "ot_minutes",
            "source",
            "leave_type_id",
        ):
            days[d.employee_id][d.work_date.isoformat()] = {
                "status": d.status,
                "late": d.is_late,
                "manual": d.source in ("manual", "import"),
            }
            t = totals[d.employee_id]
            t["paid"] += d.paid_days
            t["lop"] += d.lop_days
            t["late"] += int(d.is_late)
            t["ot"] += d.ot_minutes
        period = AttendancePeriod.objects.filter(company=company, period_start=start).first()
        return Response(
            {
                "month": f"{year}-{month:02d}",
                "dates": [d.isoformat() for d in services.daterange(start, end)],
                "is_locked": bool(period and period.is_locked),
                "count": count,
                "page": page,
                "page_size": page_size,
                "rows": [
                    {
                        "employee": {
                            "public_id": str(e.public_id),
                            "name": e.full_name,
                            "employee_code": e.employee_code,
                            "designation": e.designation.name,
                        },
                        "days": days.get(e.pk, {}),
                        "totals": {
                            k: str(v) if not isinstance(v, int) else v
                            for k, v in totals[e.pk].items()
                        },
                    }
                    for e in page_employees
                ],
            }
        )


class ProcessView(CompanyContextMixin, APIView):
    permission_module = "attendance"

    def get_permission_code(self, request: Request) -> str | None:
        return "attendance.edit"

    @extend_schema(
        request=inline_serializer("ProcessMonth", {"month": serializers.CharField()}),
        responses={200: dict},
    )
    def post(self, request: Request) -> Response:
        company = self.require_company(request)
        year, month = parse_month(request.data.get("month"))
        start, end = services.month_bounds(year, month)
        services.assert_unlocked(company.pk, start, end)
        count = services.process_range(company, start, end)
        audit.record("process", company, after={"month": f"{year}-{month:02d}", "days": count})
        return Response({"processed_days": count})


# ============================================================================ periods
class PeriodSerializer(serializers.ModelSerializer):
    month = serializers.SerializerMethodField()
    locked_by = serializers.CharField(source="locked_by.email", default=None)

    class Meta:
        model = AttendancePeriod
        fields = [
            "public_id",
            "month",
            "period_start",
            "period_end",
            "is_locked",
            "locked_at",
            "locked_by",
            "consumed_by_payroll",
        ]

    def get_month(self, obj: AttendancePeriod) -> str:
        return obj.period_start.strftime("%Y-%m")


class SummarySerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceSummary
        exclude = [
            "id",
            "tenant",
            "company",
            "period",
            "created_by",
            "updated_by",
            "created_at",
            "updated_at",
        ]

    def get_employee(self, obj: AttendanceSummary) -> dict[str, Any]:
        return {
            "public_id": str(obj.employee.public_id),
            "name": obj.employee.full_name,
            "employee_code": obj.employee.employee_code,
        }


class PeriodViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = PeriodSerializer
    permission_module = "attendance"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {"lock": "lock", "unlock": "lock", "summaries": "view", "status": "view"}

    def get_queryset(self) -> QuerySet[AttendancePeriod]:
        return AttendancePeriod.objects.filter(
            company=self.require_company(self.request)
        ).select_related("locked_by")

    @extend_schema(parameters=[MonthParam], responses={200: dict})
    @action(detail=False, methods=["get"])
    def status(self, request: Request) -> Response:
        """Lock status and pending items for a month (for the lock screen)."""
        company = self.require_company(request)
        year, month = parse_month(request.query_params.get("month"))
        start, end = services.month_bounds(year, month)
        period = AttendancePeriod.objects.filter(company=company, period_start=start).first()
        return Response(
            {
                "month": f"{year}-{month:02d}",
                "period": PeriodSerializer(period).data if period else None,
                "pending": services.pending_in_period(company, start, end),
                "can_lock": end < services.today() and not (period and period.is_locked),
            }
        )

    @extend_schema(
        request=inline_serializer(
            "LockMonth",
            {"month": serializers.CharField(), "force": serializers.BooleanField(default=False)},
        ),
        responses=PeriodSerializer,
    )
    @action(detail=False, methods=["post"])
    def lock(self, request: Request) -> Response:
        company = self.require_company(request)
        year, month = parse_month(request.data.get("month"))
        period = services.lock_period(company, year, month, force=bool(request.data.get("force")))
        return Response(PeriodSerializer(period).data)

    @extend_schema(
        request=inline_serializer("UnlockMonth", {"reason": serializers.CharField()}),
        responses=PeriodSerializer,
    )
    @action(detail=True, methods=["post"])
    def unlock(self, request: Request, public_id: str | None = None) -> Response:
        period = services.unlock_period(self.get_object(), str(request.data.get("reason", "")))
        return Response(PeriodSerializer(period).data)

    @extend_schema(responses=SummarySerializer(many=True))
    @action(detail=True, methods=["get"])
    def summaries(self, request: Request, public_id: str | None = None) -> Response:
        period = self.get_object()
        allowed = employees_for(
            request.user.pk, period.company_id, request.perms, "attendance.view"
        )
        rows = (
            period.summaries.filter(employee__in=allowed)
            .select_related("employee")
            .order_by("employee__employee_code")
        )
        return Response(SummarySerializer(rows, many=True).data)


# ============================================================================ regularisation
class RegularizationSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()

    class Meta:
        model = RegularizationRequest
        fields = [
            "public_id",
            "employee",
            "work_date",
            "requested_in",
            "requested_out",
            "reason",
            "status",
            "created_at",
        ]

    def get_employee(self, obj: RegularizationRequest) -> dict[str, Any] | None:
        return ref(obj.employee)


class RegularizationCreateSerializer(serializers.Serializer):
    work_date = serializers.DateField()
    in_time = serializers.TimeField()
    out_time = serializers.TimeField()
    reason = serializers.CharField(max_length=300)


class RegularizationViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """HR/manager list of regularisations in scope (decisions happen in Approvals)."""

    serializer_class = RegularizationSerializer
    permission_module = "attendance"

    def get_queryset(self) -> QuerySet[RegularizationRequest]:
        company = self.require_company(self.request)
        allowed = employees_for(
            self.request.user.pk, company.pk, self.request.perms, "attendance.view"
        )
        qs = RegularizationRequest.objects.filter(employee__in=allowed).select_related("employee")
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status=s)
        return qs


# ============================================================================ ESS
class MyAttendanceView(CompanyContextMixin, APIView):
    @extend_schema(parameters=[MonthParam], responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        year, month = parse_month(request.query_params.get("month"))
        start, end = services.month_bounds(year, month)
        days = AttendanceDay.objects.filter(
            employee=employee, work_date__range=(start, end)
        ).select_related("leave_type", "shift")
        ctx = services.load_context(employee.company, start, end, [employee.pk])
        emp = next((e for e in ctx.employees if e.pk == employee.pk), employee)
        shift, policy = ctx.rules_for(emp, min(services.today(), end))
        rows = list(days)
        totals = {
            "present": str(sum((d.paid_days for d in rows if d.status in ("P", "HD")), 0)),
            "lop": str(sum((d.lop_days for d in rows), 0)),
            "late": sum(1 for d in rows if d.is_late),
            "leave": str(sum((d.leave_days for d in rows), 0)),
        }
        today = services.today()
        today_punches = [
            p.isoformat()
            for p in ctx.punches.get(employee.pk, [])
            if services.timezone.localtime(p).date() == today
        ]
        period = AttendancePeriod.objects.filter(
            company=employee.company, period_start=start
        ).first()
        return Response(
            {
                "month": f"{year}-{month:02d}",
                "dates": [d.isoformat() for d in services.daterange(start, end)],
                "days": AttendanceDaySerializer(rows, many=True).data,
                "holidays": {
                    d.isoformat(): n
                    for d, n in {
                        **ctx.holidays_all,
                        **ctx.holidays_branch.get(emp.branch_id, {}),
                    }.items()
                },
                "shift": ShiftSerializer(shift).data,
                "weekly_off_rules": policy.rules,
                "totals": totals,
                "today_punches": today_punches,
                "is_locked": bool(period and period.is_locked),
            }
        )


class MyPunchView(CompanyContextMixin, APIView):
    @extend_schema(request=None, responses={201: dict})
    def post(self, request: Request) -> Response:
        employee = my_employee(request)
        if not request.perms.has("attendance.create"):
            raise exceptions.PermissionDenied()
        punch = services.punch_now(employee)
        return Response(
            {"punched_at": punch.punched_at.isoformat()}, status=status.HTTP_201_CREATED
        )


class MyRegularizationViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = RegularizationSerializer
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[RegularizationRequest]:
        return RegularizationRequest.objects.filter(
            employee__user=self.request.user
        ).select_related("employee")

    @extend_schema(
        request=RegularizationCreateSerializer, responses={201: RegularizationSerializer}
    )
    def create(self, request: Request) -> Response:
        s = RegularizationCreateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        req = services.request_regularization(
            my_employee(request), request.user, **s.validated_data
        )
        return Response(RegularizationSerializer(req).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=RegularizationSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        req = services.cancel_regularization(self.get_object(), request.user)
        return Response(RegularizationSerializer(req).data)


class MyHolidaysView(CompanyContextMixin, APIView):
    @extend_schema(parameters=[OpenApiParameter("year", int)], responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        year = int(request.query_params.get("year") or services.today().year)
        holidays = (
            Holiday.objects.filter(calendar__company=employee.company, calendar__year=year)
            .filter(Q(calendar__branches__isnull=True) | Q(calendar__branches=employee.branch_id))
            .distinct()
            .order_by("date")
        )
        return Response(
            [
                {"date": h.date.isoformat(), "name": h.name, "is_optional": h.is_optional}
                for h in holidays
            ]
        )
