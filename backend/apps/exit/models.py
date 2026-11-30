"""Separation: exit requests, clearance, full & final settlement."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel

DEFAULT_CLEARANCE = [
    {"title": "Hand over work and documents", "owner": "manager"},
    {"title": "Return laptop, ID card and other assets", "owner": "it"},
    {"title": "Disable email and system accounts", "owner": "it"},
    {"title": "Settle advances, claims and dues", "owner": "finance"},
    {"title": "Exit interview", "owner": "hr"},
]


class ExitSettings(CompanyScopedModel):
    """Company policy choices for separation (not statutory values)."""

    class Basis(models.TextChoices):
        GROSS = "gross", "Monthly gross"
        BASIC = "basic", "Basic (+DA)"

    default_notice_days = models.PositiveSmallIntegerField(default=30)
    notice_days_by_grade = models.JSONField(
        default=dict, blank=True, help_text="grade code -> days"
    )
    recover_notice_shortfall = models.BooleanField(default=True)
    notice_pay_basis = models.CharField(max_length=5, choices=Basis.choices, default=Basis.GROSS)
    notice_divisor_days = models.PositiveSmallIntegerField(
        default=30, help_text="Days per month for notice pay; 0 = calendar days of the month"
    )
    encashment_basis = models.CharField(max_length=5, choices=Basis.choices, default=Basis.BASIC)
    encashment_divisor_days = models.PositiveSmallIntegerField(default=30)
    include_bonus_in_fnf = models.BooleanField(default=False)
    clearance_items = models.JSONField(default=list, blank=True)

    class Meta(CompanyScopedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["company"], name="exit_settings_company")]


class ExitRequest(CompanyScopedModel):
    class ExitType(models.TextChoices):
        RESIGNATION = "resignation"
        TERMINATION = "termination"
        RETIREMENT = "retirement"
        DEATH = "death"
        ABSCONDING = "absconding"
        CONTRACT_END = "contract_end", "End of contract"

    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        WITHDRAWN = "withdrawn"
        COMPLETED = "completed"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="exits"
    )
    exit_type = models.CharField(
        max_length=15, choices=ExitType.choices, default=ExitType.RESIGNATION
    )
    resignation_date = models.DateField()
    requested_last_day = models.DateField()
    notice_days = models.PositiveSmallIntegerField()
    approved_last_day = models.DateField(null=True, blank=True)
    notice_waived = models.BooleanField(default=False, help_text="Employer waives the shortfall")
    reason = models.CharField(max_length=500, blank=True)
    remarks = models.CharField(max_length=500, blank=True)
    exit_interview_notes = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    approved_at = models.DateTimeField(null=True, blank=True)
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-created_at"]

    @property
    def last_working_day(self) -> Any:
        return self.approved_last_day or self.requested_last_day


class Clearance(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        CLEARED = "cleared"
        NOT_APPLICABLE = "not_applicable", "Not applicable"

    exit_request = models.ForeignKey(
        ExitRequest, on_delete=models.CASCADE, related_name="clearances"
    )
    title = models.CharField(max_length=200)
    owner = models.CharField(max_length=10)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.PENDING)
    recovery_amount = MoneyField(default=0, help_text="E.g. an asset not returned")
    remarks = models.CharField(max_length=300, blank=True)
    cleared_at = models.DateTimeField(null=True, blank=True)
    cleared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]


class Settlement(CompanyScopedModel):
    class Status(models.TextChoices):
        DRAFT = "draft"
        APPROVED = "approved"
        PAID = "paid"

    exit_request = models.OneToOneField(
        ExitRequest, on_delete=models.CASCADE, related_name="settlement"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    last_working_day = models.DateField()
    inputs = models.JSONField(default=dict)
    gross_earnings = MoneyField(default=0)
    total_deductions = MoneyField(default=0)
    tds = MoneyField(default=0)
    net_payable = MoneyField(default=0)
    rule_versions = models.JSONField(default=dict)
    warnings = models.JSONField(default=list)
    computed_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    paid_on = models.DateField(null=True, blank=True)
    payment_reference = models.CharField(max_length=60, blank=True)
    letters = models.JSONField(default=dict, help_text="letter type -> generated letter id")


class SettlementLine(models.Model):
    class Kind(models.TextChoices):
        EARNING = "earning"
        DEDUCTION = "deduction"

    settlement = models.ForeignKey(Settlement, on_delete=models.CASCADE, related_name="lines")
    code = models.CharField(max_length=30)
    label = models.CharField(max_length=150)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = MoneyField()
    taxable = models.BooleanField(default=False)
    is_manual = models.BooleanField(default=False)
    meta = models.JSONField(default=dict, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]
