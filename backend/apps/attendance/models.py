from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.db import models
from django.db.models import Q

from apps.core.models import CompanyScopedModel

ZERO = Decimal("0")


class Shift(CompanyScopedModel):
    """Working-time rules. A shift ending at or before its start time crosses midnight."""

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)
    start_time = models.TimeField()
    end_time = models.TimeField()
    break_minutes = models.PositiveSmallIntegerField(default=0)
    grace_in_minutes = models.PositiveSmallIntegerField(default=0)
    grace_out_minutes = models.PositiveSmallIntegerField(default=0)
    half_day_min_minutes = models.PositiveSmallIntegerField(
        default=240, help_text="Worked minutes for a half day; less is absent."
    )
    full_day_min_minutes = models.PositiveSmallIntegerField(
        default=480, help_text="Worked minutes for a full day; less is a half day."
    )
    late_marks_per_half_day = models.PositiveSmallIntegerField(
        default=0, help_text="Every N late marks in a month deduct half a day. 0 = no deduction."
    )
    ot_eligible = models.BooleanField(default=False)
    ot_after_minutes = models.PositiveSmallIntegerField(
        default=30, help_text="Extra minutes beyond the shift needed before OT counts."
    )
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_shift"
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uniq_shift_code"),
            models.UniqueConstraint(
                fields=["company"], condition=Q(is_default=True), name="one_default_shift"
            ),
            models.CheckConstraint(
                condition=Q(full_day_min_minutes__gte=models.F("half_day_min_minutes")),
                name="shift_full_day_gte_half_day",
            ),
        ]
        ordering = ["start_time", "code"]

    def __str__(self) -> str:
        return f"{self.code} ({self.start_time:%H:%M}-{self.end_time:%H:%M})"

    @property
    def crosses_midnight(self) -> bool:
        return self.end_time <= self.start_time


class WeeklyOffPolicy(CompanyScopedModel):
    """`rules`: [{"weekday": 6, "weeks": "all"}, {"weekday": 5, "weeks": [2, 4]}] where
    weekday is Monday=0 .. Sunday=6 and weeks are the n-th occurrence in the month."""

    name = models.CharField(max_length=80)
    rules = models.JSONField(default=list)
    is_default = models.BooleanField(default=False)

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_weekly_off_policy"
        constraints = [
            models.UniqueConstraint(
                fields=["company"], condition=Q(is_default=True), name="one_default_weekly_off"
            )
        ]

    def __str__(self) -> str:
        return self.name


class ShiftAssignment(CompanyScopedModel):
    """Effective-dated shift + weekly-off rules for an employee (inclusive end, NULL = open).
    Employees without an assignment use the company's default shift and weekly-off policy."""

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="shift_assignments"
    )
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="assignments")
    weekly_off_policy = models.ForeignKey(
        WeeklyOffPolicy, on_delete=models.PROTECT, related_name="assignments"
    )
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_shift_assignment"
        ordering = ["employee", "-effective_from"]
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True)
                | Q(effective_to__gte=models.F("effective_from")),
                name="shift_assignment_valid_range",
            )
        ]


class HolidayCalendar(CompanyScopedModel):
    """Holidays for a year. Applies to the listed branches, or to all branches if none."""

    name = models.CharField(max_length=100)
    year = models.PositiveSmallIntegerField()
    branches = models.ManyToManyField("org.Branch", blank=True, related_name="holiday_calendars")

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_holiday_calendar"
        ordering = ["-year", "name"]

    def __str__(self) -> str:
        return f"{self.name} {self.year}"


class Holiday(models.Model):
    calendar = models.ForeignKey(HolidayCalendar, on_delete=models.CASCADE, related_name="holidays")
    date = models.DateField()
    name = models.CharField(max_length=100)
    is_optional = models.BooleanField(default=False)

    class Meta:
        db_table = "attendance_holiday"
        ordering = ["date"]
        constraints = [
            models.UniqueConstraint(fields=["calendar", "date"], name="uniq_holiday_date")
        ]

    def __str__(self) -> str:
        return f"{self.date:%d-%m-%Y} {self.name}"


class AttendanceDevice(CompanyScopedModel):
    """Biometric terminal. Authenticates with `X-Device-Key`; only a hash is stored."""

    branch = models.ForeignKey("org.Branch", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=80)
    serial_number = models.CharField(max_length=60, blank=True)
    key_prefix = models.CharField(max_length=8, db_index=True)
    key_hash = models.CharField(max_length=64)
    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_device"

    def __str__(self) -> str:
        return self.name


class Punch(CompanyScopedModel):
    class Source(models.TextChoices):
        DEVICE = "device"
        WEB = "web"
        IMPORT = "import"
        MANUAL = "manual"

    class Direction(models.TextChoices):
        IN = "in"
        OUT = "out"
        UNKNOWN = "unknown"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="punches"
    )
    punched_at = models.DateTimeField()
    direction = models.CharField(
        max_length=10, choices=Direction.choices, default=Direction.UNKNOWN
    )
    source = models.CharField(max_length=10, choices=Source.choices)
    device = models.ForeignKey(
        AttendanceDevice, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_punch"
        indexes = [models.Index(fields=["employee", "punched_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "punched_at", "source"], name="uniq_punch"
            )  # devices often resend the same batch
        ]
        ordering = ["punched_at"]


class DayStatus(models.TextChoices):
    PRESENT = "P", "Present"
    ABSENT = "A", "Absent"
    HALF_DAY = "HD", "Half day"
    WEEKLY_OFF = "WO", "Weekly off"
    HOLIDAY = "H", "Holiday"
    LEAVE = "L", "Leave"
    UNPAID_LEAVE = "LOP", "Leave without pay"
    NOT_EMPLOYED = "NA", "Not employed"


class AttendanceDay(CompanyScopedModel):
    """One row per employee per date. `paid_days` + `lop_days` are what payroll consumes;
    days outside employment are neither (pro-rata handles them)."""

    class Source(models.TextChoices):
        COMPUTED = "computed"
        MANUAL = "manual"
        IMPORT = "import"
        REGULARIZED = "regularized"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="attendance_days"
    )
    work_date = models.DateField()
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=3, choices=DayStatus.choices)
    first_in = models.DateTimeField(null=True, blank=True)
    last_out = models.DateTimeField(null=True, blank=True)
    worked_minutes = models.PositiveIntegerField(default=0)
    late_minutes = models.PositiveIntegerField(default=0)
    early_out_minutes = models.PositiveIntegerField(default=0)
    is_late = models.BooleanField(default=False)
    ot_minutes = models.PositiveIntegerField(default=0)
    paid_days = models.DecimalField(max_digits=3, decimal_places=2, default=ZERO)
    lop_days = models.DecimalField(max_digits=3, decimal_places=2, default=ZERO)
    leave_days = models.DecimalField(max_digits=3, decimal_places=2, default=ZERO)
    leave_type = models.ForeignKey(
        "leave.LeaveType", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    holiday_name = models.CharField(max_length=100, blank=True)
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.COMPUTED)
    remarks = models.CharField(max_length=300, blank=True)
    is_locked = models.BooleanField(default=False)

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_day"
        constraints = [
            models.UniqueConstraint(fields=["employee", "work_date"], name="uniq_attendance_day"),
            models.CheckConstraint(
                condition=Q(paid_days__gte=0) & Q(lop_days__gte=0) & Q(paid_days__lte=1),
                name="attendance_day_fractions",
            ),
        ]
        indexes = [models.Index(fields=["company", "work_date"])]
        ordering = ["work_date"]


class RegularizationRequest(CompanyScopedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="regularizations"
    )
    work_date = models.DateField()
    requested_in = models.DateTimeField()
    requested_out = models.DateTimeField()
    reason = models.CharField(max_length=300)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_regularization"
        ordering = ["-work_date"]
        constraints = [
            models.CheckConstraint(
                condition=Q(requested_out__gt=models.F("requested_in")),
                name="regularization_out_after_in",
            )
        ]

    def approval_summary(self) -> dict[str, object]:
        def hhmm(value: dt.datetime) -> str:
            from django.utils import timezone

            return timezone.localtime(value).strftime("%H:%M")

        return {
            "employee": self.employee.full_name,
            "employee_code": self.employee.employee_code,
            "reason": self.reason,
            "changes": {
                "date": {"from": None, "to": self.work_date.strftime("%d-%m-%Y")},
                "in_time": {"from": None, "to": hhmm(self.requested_in)},
                "out_time": {"from": None, "to": hhmm(self.requested_out)},
            },
        }


class AttendancePeriod(CompanyScopedModel):
    """A calendar month for a company. Locking freezes its days and stores per-employee
    summaries for payroll. Unlocking is allowed (with a reason) until payroll consumes it."""

    period_start = models.DateField()
    period_end = models.DateField()
    is_locked = models.BooleanField(default=False)
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    consumed_by_payroll = models.BooleanField(default=False)

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_period"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "period_start"], name="uniq_attendance_period"
            )
        ]
        ordering = ["-period_start"]

    def __str__(self) -> str:
        return f"{self.period_start:%b %Y}"


class AttendanceSummary(CompanyScopedModel):
    """Per employee per locked period: the numbers payroll uses (paid days, LOP, OT)."""

    period = models.ForeignKey(AttendancePeriod, on_delete=models.CASCADE, related_name="summaries")
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="attendance_summaries"
    )
    days_in_period = models.PositiveSmallIntegerField()
    employed_days = models.PositiveSmallIntegerField()
    present_days = models.DecimalField(max_digits=5, decimal_places=2)
    weekly_offs = models.PositiveSmallIntegerField()
    holidays = models.PositiveSmallIntegerField()
    paid_leave_days = models.DecimalField(max_digits=5, decimal_places=2)
    unpaid_leave_days = models.DecimalField(max_digits=5, decimal_places=2)
    absent_days = models.DecimalField(max_digits=5, decimal_places=2)
    late_marks = models.PositiveSmallIntegerField()
    late_deduction_days = models.DecimalField(max_digits=5, decimal_places=2)
    lop_days = models.DecimalField(max_digits=5, decimal_places=2)
    paid_days = models.DecimalField(max_digits=5, decimal_places=2)
    ot_minutes = models.PositiveIntegerField()

    class Meta(CompanyScopedModel.Meta):
        db_table = "attendance_summary"
        constraints = [
            models.UniqueConstraint(fields=["period", "employee"], name="uniq_attendance_summary")
        ]
