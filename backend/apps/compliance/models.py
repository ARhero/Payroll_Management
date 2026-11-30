"""Compliance outputs: generated returns/files, challans, Form 16, company compliance settings."""

from __future__ import annotations

from pathlib import PurePath
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.fields import EncryptedTextField, MoneyField
from apps.core.models import CompanyScopedModel


class ReturnType(models.TextChoices):
    PF_ECR = "PF_ECR", "PF ECR"
    ESI = "ESI", "ESI contribution"
    PT = "PT", "Professional tax"
    LWF = "LWF", "Labour welfare fund"
    TDS_PAYMENT = "TDS_PAYMENT", "TDS deposit"
    TDS_24Q = "TDS_24Q", "TDS return (24Q)"
    FORM16 = "FORM16", "Form 16"
    BONUS = "BONUS", "Statutory bonus"
    GRATUITY = "GRATUITY", "Gratuity provision"


class ComplianceSettings(CompanyScopedModel):
    """Deductor / employer details used on returns, and company choices for bonus."""

    responsible_person_name = models.CharField(max_length=120, blank=True)
    responsible_person_designation = models.CharField(max_length=80, blank=True)
    responsible_person_pan = EncryptedTextField(blank=True)
    responsible_person_email = models.EmailField(blank=True)
    responsible_person_phone = models.CharField(max_length=20, blank=True)
    deductor_category = models.CharField(
        max_length=40, default="Company", help_text="As the return utility lists it"
    )
    lwf_registrations = models.JSONField(default=dict, blank=True, help_text="state -> number")
    bonus_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    bonus_minimum_wage = MoneyField(
        null=True, blank=True, help_text="Monthly minimum wage, if higher than the bonus ceiling"
    )
    form16_signatory_place = models.CharField(max_length=80, blank=True)

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["company"], name="compliance_settings_company")
        ]


def filing_path(instance: Filing, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    return (
        f"tenant/{instance.tenant_id}/company/{instance.company_id}/compliance/"
        f"{instance.return_type.lower()}/{uuid4().hex}{ext}"
    )


class Filing(CompanyScopedModel):
    """One generated return or register for a period (and state, for PT/LWF)."""

    class Status(models.TextChoices):
        GENERATED = "generated"
        FILED = "filed"
        PAID = "paid"
        SUPERSEDED = "superseded"

    return_type = models.CharField(max_length=20, choices=ReturnType.choices)
    state = models.ForeignKey(
        "org.State", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    period_start = models.DateField()
    period_end = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.GENERATED)
    version = models.PositiveSmallIntegerField(default=1)
    revises = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="revisions"
    )
    file = models.FileField(upload_to=filing_path, blank=True)
    file_name = models.CharField(max_length=120, blank=True)
    totals = models.JSONField(default=dict)
    params = models.JSONField(default=dict, blank=True, help_text="Inputs, e.g. bonus %")
    rule_versions = models.JSONField(default=dict)
    source_runs = models.JSONField(default=list)
    warnings = models.JSONField(default=list)
    acknowledgement_no = models.CharField(max_length=60, blank=True)
    filed_on = models.DateField(null=True, blank=True)
    generated_at = models.DateTimeField(auto_now_add=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-period_start", "return_type"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "return_type", "state", "period_start"],
                condition=~Q(status="superseded"),
                name="compliance_one_current_filing",
                nulls_distinct=False,
            )
        ]
        indexes = [models.Index(fields=["company", "return_type", "period_start"])]

    def amount_due(self) -> Any:
        return self.totals.get("amount_due", "0")


class FilingLine(models.Model):
    filing = models.ForeignKey(Filing, on_delete=models.CASCADE, related_name="lines")
    employee = models.ForeignKey(
        "employees.Employee", null=True, on_delete=models.PROTECT, related_name="+"
    )
    values = models.JSONField(default=dict)

    class Meta:
        indexes = [models.Index(fields=["filing", "employee"])]


def challan_path(instance: Challan, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    f = instance.filing
    return f"tenant/{f.tenant_id}/company/{f.company_id}/challans/{uuid4().hex}{ext}"


class Challan(models.Model):
    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    filing = models.ForeignKey(Filing, on_delete=models.CASCADE, related_name="challans")
    challan_no = models.CharField(max_length=40)
    bsr_code = models.CharField(max_length=7, blank=True, help_text="Bank BSR code (TDS)")
    amount = MoneyField()
    paid_on = models.DateField()
    file = models.FileField(upload_to=challan_path, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )


def form16_path(instance: Form16, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    return (
        f"tenant/{instance.tenant_id}/company/{instance.company_id}/form16/"
        f"{instance.fy_start_year}/{uuid4().hex}{ext}"
    )


class Form16(CompanyScopedModel):
    class Signature(models.TextChoices):
        UNSIGNED = "unsigned"
        SIGNED = "signed"
        FAILED = "failed"

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    fy_start_year = models.PositiveSmallIntegerField()
    part_a = models.FileField(upload_to=form16_path, blank=True)
    part_b = models.FileField(upload_to=form16_path, blank=True)
    part_b_data = models.JSONField(default=dict)
    signature_status = models.CharField(
        max_length=10, choices=Signature.choices, default=Signature.UNSIGNED
    )
    generated_at = models.DateTimeField(null=True, blank=True)
    published = models.BooleanField(default=False, help_text="Visible to the employee in ESS")

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["employee", "fy_start_year"], name="form16_emp_fy")
        ]
