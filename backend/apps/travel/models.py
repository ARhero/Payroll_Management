"""Business travel: requests (with optional advance) and expense claims against them."""

from __future__ import annotations

from pathlib import PurePath
from uuid import uuid4

from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel


class TravelSettings(CompanyScopedModel):
    """Company travel policy: per-day limits by grade and category (soft limits, flagged)."""

    limits = models.JSONField(
        default=dict, blank=True, help_text='{"<grade code or *>": {"hotel": 4000, "meals": 1000}}'
    )

    class Meta(CompanyScopedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["company"], name="travel_settings_company")]


class TravelRequest(CompanyScopedModel):
    class Mode(models.TextChoices):
        AIR = "air"
        TRAIN = "train"
        BUS = "bus"
        CAR = "car"
        OTHER = "other"

    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"
        CLOSED = "closed", "Settled"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="travel_requests"
    )
    purpose = models.CharField(max_length=300)
    from_city = models.CharField(max_length=80)
    to_city = models.CharField(max_length=80)
    depart_on = models.DateField()
    return_on = models.DateField()
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.TRAIN)
    estimated_cost = MoneyField(default=0)
    advance_requested = MoneyField(default=0)
    advance_paid = MoneyField(default=0)
    advance_paid_on = models.DateField(null=True, blank=True)
    advance_reference = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-depart_on"]


class Expense(CompanyScopedModel):
    """The expense claim for one trip (one per trip)."""

    class Status(models.TextChoices):
        DRAFT = "draft"
        SUBMITTED = "submitted"
        APPROVED = "approved"
        REJECTED = "rejected"
        SETTLED = "settled"

    trip = models.OneToOneField(TravelRequest, on_delete=models.CASCADE, related_name="expense")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    approved_amount = MoneyField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reimbursement = models.ForeignKey(
        "payroll.ReimbursementClaim",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    recovery = models.ForeignKey(
        "payroll.PayrollAdjustment",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    warnings = models.JSONField(default=list)


def bill_path(instance: ExpenseLine, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    e = instance.expense
    return f"tenant/{e.tenant_id}/company/{e.company_id}/travel/{uuid4().hex}{ext}"


class ExpenseLine(models.Model):
    class Kind(models.TextChoices):
        FARE = "fare", "Travel fare"
        HOTEL = "hotel", "Hotel"
        MEALS = "meals", "Meals"
        LOCAL = "local", "Local conveyance"
        OTHER = "other"

    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    expense = models.ForeignKey(Expense, on_delete=models.CASCADE, related_name="lines")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    spent_on = models.DateField()
    description = models.CharField(max_length=200, blank=True)
    amount = MoneyField()
    bill = models.FileField(upload_to=bill_path, blank=True)

    class Meta:
        ordering = ["spent_on", "pk"]
