from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import models
from django.db.models import Q

from apps.core.models import CompanyScopedModel


class LeaveType(CompanyScopedModel):
    code = models.CharField(max_length=10)
    name = models.CharField(max_length=60)
    is_paid = models.BooleanField(default=True)
    is_encashable = models.BooleanField(default=False)
    allow_half_day = models.BooleanField(default=True)
    color = models.CharField(max_length=7, default="#6366f1")
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "leave_type"
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="uniq_leave_code")]
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class LeavePolicy(CompanyScopedModel):
    """Effective-dated rules for a leave type (inclusive end, NULL = open).

    `balance_mode`:
      - accrual: balance builds up (monthly/quarterly/yearly credits) and is consumed;
      - unlimited: no balance tracking (e.g. LOP, maternity), only per-request/per-year caps.
    """

    class BalanceMode(models.TextChoices):
        ACCRUAL = "accrual"
        UNLIMITED = "unlimited"

    class Frequency(models.TextChoices):
        MONTHLY = "monthly"
        QUARTERLY = "quarterly"
        YEARLY = "yearly"
        NONE = "none"

    class Gender(models.TextChoices):
        ANY = "any"
        FEMALE = "female"
        MALE = "male"

    leave_type = models.ForeignKey(LeaveType, on_delete=models.CASCADE, related_name="policies")
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    balance_mode = models.CharField(
        max_length=10, choices=BalanceMode.choices, default=BalanceMode.ACCRUAL
    )
    accrual_frequency = models.CharField(
        max_length=10, choices=Frequency.choices, default=Frequency.MONTHLY
    )
    accrual_amount = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0"), help_text="Days credited per period."
    )
    prorate_first_period = models.BooleanField(
        default=True, help_text="Joiners get a share of the period they join in."
    )
    max_balance = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    carry_forward_cap = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, help_text="NULL = carry all."
    )
    encash_cap = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0"),
        help_text="Days above the carry-forward cap that are encashed at year end; rest lapse.",
    )
    sandwich_rule = models.BooleanField(
        default=False, help_text="Holidays/weekly offs between leave days count as leave."
    )
    allowed_in_probation = models.BooleanField(default=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, default=Gender.ANY)
    employment_types = models.JSONField(
        default=list, blank=True, help_text="Empty = all employment types."
    )
    min_days_per_request = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.5")
    )
    max_days_per_request = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    max_days_per_year = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    notice_days = models.PositiveSmallIntegerField(default=0)
    allow_negative_days = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0"),
        help_text="How far the balance may go below zero.",
    )
    allow_backdated_days = models.PositiveSmallIntegerField(
        default=30, help_text="How many days in the past a request may start."
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "leave_policy"
        ordering = ["leave_type", "-effective_from"]
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True)
                | Q(effective_to__gte=models.F("effective_from")),
                name="leave_policy_valid_range",
            )
        ]


class LeaveBalance(CompanyScopedModel):
    """Cached totals per employee, type and leave year; the ledger is the source of truth.
    closing = opening + accrued + adjusted - availed - encashed - lapsed."""

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="leave_balances"
    )
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="balances")
    leave_year = models.PositiveSmallIntegerField(
        help_text="Calendar year the leave year starts in"
    )
    opening = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0"))
    accrued = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0"))
    adjusted = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0"))
    availed = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0"))
    encashed = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0"))
    lapsed = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0"))

    class Meta(CompanyScopedModel.Meta):
        db_table = "leave_balance"
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "leave_type", "leave_year"], name="uniq_leave_balance"
            )
        ]

    @property
    def closing(self) -> Decimal:
        return (
            self.opening + self.accrued + self.adjusted - self.availed - self.encashed - self.lapsed
        )


class LeaveLedger(CompanyScopedModel):
    """Every balance movement. `reference` makes jobs idempotent (one accrual per period)."""

    class Kind(models.TextChoices):
        OPENING = "opening"
        ACCRUAL = "accrual"
        ADJUSTMENT = "adjustment"
        AVAILED = "availed"
        CANCELLED = "cancelled"
        ENCASHED = "encashed"
        LAPSED = "lapsed"
        CARRY_FORWARD = "carry_forward"

    balance = models.ForeignKey(LeaveBalance, on_delete=models.CASCADE, related_name="entries")
    kind = models.CharField(max_length=15, choices=Kind.choices)
    days = models.DecimalField(max_digits=7, decimal_places=2, help_text="+ credit / - debit")
    txn_date = models.DateField()
    reference = models.CharField(max_length=80)
    remarks = models.CharField(max_length=300, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "leave_ledger"
        ordering = ["txn_date", "id"]
        constraints = [
            models.UniqueConstraint(fields=["balance", "reference"], name="uniq_ledger_reference")
        ]


class Session(models.TextChoices):
    FULL = "full"
    FIRST_HALF = "first_half"
    SECOND_HALF = "second_half"


class LeaveRequest(CompanyScopedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="leave_requests"
    )
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="requests")
    from_date = models.DateField()
    to_date = models.DateField()
    from_session = models.CharField(max_length=12, choices=Session.choices, default=Session.FULL)
    to_session = models.CharField(max_length=12, choices=Session.choices, default=Session.FULL)
    days = models.DecimalField(max_digits=6, decimal_places=2)
    day_breakdown = models.JSONField(default=list, help_text='[{"date": "...", "days": 0.5}]')
    reason = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "leave_request"
        ordering = ["-from_date"]
        indexes = [models.Index(fields=["employee", "status", "from_date"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(to_date__gte=models.F("from_date")), name="leave_request_range"
            )
        ]

    def approval_summary(self) -> dict[str, Any]:
        def label(date: Any, session: str) -> str:
            suffix = {"first_half": " (first half)", "second_half": " (second half)"}.get(
                session, ""
            )
            return f"{date:%d-%m-%Y}{suffix}"

        return {
            "employee": self.employee.full_name,
            "employee_code": self.employee.employee_code,
            "reason": self.reason,
            "changes": {
                "leave_type": {"from": None, "to": self.leave_type.name},
                "from": {"from": None, "to": label(self.from_date, self.from_session)},
                "to": {"from": None, "to": label(self.to_date, self.to_session)},
                "days": {"from": None, "to": str(self.days)},
            },
        }
