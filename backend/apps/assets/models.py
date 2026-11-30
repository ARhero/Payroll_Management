"""Company assets and who holds them."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel


class AssetCategory(CompanyScopedModel):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="asset_category_code")
        ]


class Asset(CompanyScopedModel):
    class Status(models.TextChoices):
        IN_STOCK = "in_stock", "In stock"
        ASSIGNED = "assigned"
        IN_REPAIR = "in_repair", "In repair"
        LOST = "lost"
        RETIRED = "retired"

    category = models.ForeignKey(AssetCategory, on_delete=models.PROTECT, related_name="assets")
    asset_tag = models.CharField(max_length=40)
    name = models.CharField(max_length=150)
    make = models.CharField(max_length=80, blank=True)
    model = models.CharField(max_length=80, blank=True)
    serial_no = models.CharField(max_length=80, blank=True)
    purchase_date = models.DateField(null=True, blank=True)
    cost = MoneyField(null=True, blank=True)
    branch = models.ForeignKey(
        "org.Branch", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.IN_STOCK)
    notes = models.CharField(max_length=500, blank=True)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["asset_tag"]
        constraints = [
            models.UniqueConstraint(fields=["company", "asset_tag"], name="asset_tag_unique")
        ]

    def __str__(self) -> str:
        return f"{self.asset_tag} {self.name}"


class AssetAssignment(CompanyScopedModel):
    class Condition(models.TextChoices):
        NEW = "new"
        GOOD = "good"
        FAIR = "fair"
        DAMAGED = "damaged"

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="assignments")
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT, related_name="asset_assignments"
    )
    issued_on = models.DateField()
    expected_return = models.DateField(null=True, blank=True)
    condition_out = models.CharField(
        max_length=10, choices=Condition.choices, default=Condition.GOOD
    )
    returned_on = models.DateField(null=True, blank=True)
    condition_in = models.CharField(max_length=10, choices=Condition.choices, blank=True)
    recovery_amount = MoneyField(default=0, help_text="Charged to the employee (damage / loss)")
    remarks = models.CharField(max_length=300, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-issued_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["asset"],
                condition=Q(returned_on__isnull=True),
                name="asset_one_open_assignment",
            )
        ]
