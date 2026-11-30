"""Income tax on salary: FY rule tables (global), declarations, proofs, computations, FBP.

Rates, slabs, limits and section labels live in the rule tables below and are seeded per
financial year (D-008, D-035). Code refers to deduction heads by stable codes only.
"""

from __future__ import annotations

from pathlib import PurePath
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.db import models

from apps.core.fields import EncryptedTextField, MoneyField
from apps.core.models import CompanyScopedModel


def money(**kw: Any) -> MoneyField:
    return MoneyField(**kw)


def rate(**kw: Any) -> models.DecimalField:
    return models.DecimalField(max_digits=7, decimal_places=4, **kw)


class Regime(models.TextChoices):
    OLD = "old", "Old regime"
    NEW = "new", "New regime"


class TaxRuleBase(models.Model):
    """Versioned, verifiable rule row for one financial year (fy_start_year 2026 = FY 2026-27)."""

    fy_start_year = models.PositiveSmallIntegerField()
    version = models.PositiveIntegerField(default=1, editable=False)
    source_note = models.CharField(
        max_length=300, blank=True, help_text="Finance Act / notification"
    )
    verified_on = models.DateField(
        null=True, blank=True, help_text="Set only after checking against the official source."
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk is not None:
            self.version += 1
        super().save(*args, **kwargs)


class TaxRegime(TaxRuleBase):
    code = models.CharField(max_length=3, choices=Regime.choices)
    label = models.CharField(max_length=80)
    act_label = models.CharField(max_length=80, help_text="e.g. Income-tax Act, 2025")
    tds_section_label = models.CharField(max_length=40, blank=True)
    standard_deduction = money()
    cess_rate = rate()
    rebate_section_label = models.CharField(max_length=40, blank=True)
    rebate_income_ceiling = money(null=True, blank=True)
    rebate_max = money(default=0)
    rebate_marginal_relief = models.BooleanField(default=False)
    surcharge_marginal_relief = models.BooleanField(default=True)
    taxable_rounding_multiple = models.PositiveIntegerField(
        default=1, help_text="Round taxable income to a multiple of this (₹)"
    )
    tax_rounding_multiple = models.PositiveIntegerField(
        default=1, help_text="Round the final tax to a multiple of this (₹)"
    )
    senior_age = models.PositiveSmallIntegerField(
        default=0, help_text="Age for senior-citizen slabs/limits (0 = none)"
    )
    super_senior_age = models.PositiveSmallIntegerField(default=0)
    is_default = models.BooleanField(default=False)

    class Meta:
        ordering = ["-fy_start_year", "code"]
        constraints = [
            models.UniqueConstraint(fields=["fy_start_year", "code"], name="tax_regime_fy_code")
        ]

    def __str__(self) -> str:
        return f"{self.label} FY {self.fy_start_year}-{(self.fy_start_year + 1) % 100:02d}"


class TaxSlab(models.Model):
    class AgeBand(models.TextChoices):
        ANY = "any"
        BELOW_60 = "below_60"
        FROM_60_TO_80 = "60_to_80"
        ABOVE_80 = "above_80"

    regime = models.ForeignKey(TaxRegime, on_delete=models.CASCADE, related_name="slabs")
    age_band = models.CharField(max_length=10, choices=AgeBand.choices, default=AgeBand.ANY)
    income_from = money()
    income_to = money(null=True, blank=True)
    rate = rate()

    class Meta:
        ordering = ["regime", "age_band", "income_from"]


class TaxSurcharge(models.Model):
    regime = models.ForeignKey(TaxRegime, on_delete=models.CASCADE, related_name="surcharges")
    income_from = money(help_text="Applies to income above this")
    income_to = money(null=True, blank=True)
    rate = rate()

    class Meta:
        ordering = ["regime", "income_from"]


class DeductionGroup(TaxRuleBase):
    """Aggregate limit shared by several heads (e.g. the 80C family)."""

    code = models.CharField(max_length=30)
    label = models.CharField(max_length=80)
    max_amount = money()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["fy_start_year", "code"], name="tax_group_fy_code")
        ]

    def __str__(self) -> str:
        return f"{self.label} ({self.fy_start_year})"


class DeductionHead(TaxRuleBase):
    class Kind(models.TextChoices):
        DEDUCTION = "deduction"
        EXEMPTION = "exemption"  # reduces salary income (HRA, LTA)
        AUTO = "auto"  # filled from payroll (employee PF, professional tax)

    class Allowed(models.TextChoices):
        OLD = "old"
        NEW = "new"
        BOTH = "both"

    class SeniorBasis(models.TextChoices):
        NONE = "none"
        SELF = "self"
        PARENTS = "parents"

    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    section_label = models.CharField(max_length=60)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.DEDUCTION)
    allowed_regimes = models.CharField(max_length=4, choices=Allowed.choices, default=Allowed.OLD)
    group = models.ForeignKey(
        DeductionGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="heads"
    )
    max_amount = money(null=True, blank=True)
    senior_max_amount = money(null=True, blank=True)
    senior_basis = models.CharField(
        max_length=8, choices=SeniorBasis.choices, default=SeniorBasis.NONE
    )
    params = models.JSONField(default=dict, blank=True, help_text="Head-specific rule values")
    requires_proof = models.BooleanField(default=True)
    order = models.PositiveSmallIntegerField(default=100)
    help_text = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["fy_start_year", "order"]
        constraints = [
            models.UniqueConstraint(fields=["fy_start_year", "code"], name="tax_head_fy_code")
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.section_label}, {self.fy_start_year})"


# ---------------------------------------------------------------------------- company data
class TaxSettings(CompanyScopedModel):
    declarations_open = models.BooleanField(default=True)
    declaration_deadline = models.DateField(null=True, blank=True)
    proofs_open = models.BooleanField(default=False)
    proof_deadline = models.DateField(null=True, blank=True)
    verified_only_from_month = models.PositiveSmallIntegerField(
        default=1,
        help_text="From this calendar month, only proof-verified amounts count for TDS",
    )
    fbp_enabled = models.BooleanField(default=False)
    fbp_window_open = models.BooleanField(default=False)

    class Meta(CompanyScopedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["company"], name="tax_settings_company")]


class TaxDeclaration(CompanyScopedModel):
    class Status(models.TextChoices):
        DRAFT = "draft"
        SUBMITTED = "submitted"
        VERIFIED = "verified"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="tax_declarations"
    )
    fy_start_year = models.PositiveSmallIntegerField()
    regime = models.CharField(max_length=3, choices=Regime.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    rent_metro = models.BooleanField(default=False, help_text="Rented home in a metro city")
    landlord_name = models.CharField(max_length=120, blank=True)
    landlord_pan = EncryptedTextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["employee", "fy_start_year"], name="tax_decl_emp_fy")
        ]


class DeclarationItem(models.Model):
    declaration = models.ForeignKey(TaxDeclaration, on_delete=models.CASCADE, related_name="items")
    head_code = models.CharField(max_length=30)
    declared_amount = money(default=0)
    verified_amount = money(null=True, blank=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["declaration", "head_code"], name="tax_item_head")
        ]


def proof_path(instance: InvestmentProof, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    decl = instance.item.declaration
    return f"tenant/{decl.tenant_id}/company/{decl.company_id}/tax-proofs/{uuid4().hex}{ext}"


class InvestmentProof(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        ACCEPTED = "accepted"
        REJECTED = "rejected"

    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    item = models.ForeignKey(DeclarationItem, on_delete=models.CASCADE, related_name="proofs")
    file = models.FileField(upload_to=proof_path)
    amount = money()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    accepted_amount = money(null=True, blank=True)
    remarks = models.CharField(max_length=300, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )


class PreviousEmployment(CompanyScopedModel):
    """Income from an earlier employer in the same FY (counts towards projection and TDS)."""

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    fy_start_year = models.PositiveSmallIntegerField()
    employer_name = models.CharField(max_length=160)
    taxable_salary = money(default=0)
    provident_fund = money(default=0)
    professional_tax = money(default=0)
    tds = money(default=0)

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["employee", "fy_start_year"], name="tax_prev_emp_fy")
        ]


class OpeningTaxBalance(CompanyScopedModel):
    """Pay from this employer earlier in the FY, before payroll ran on this system (go-live)."""

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    fy_start_year = models.PositiveSmallIntegerField()
    months = models.PositiveSmallIntegerField(help_text="Months covered")
    taxable_salary = money(default=0)
    basic = money(default=0)
    hra = money(default=0)
    provident_fund = money(default=0)
    professional_tax = money(default=0)
    tds = money(default=0)

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["employee", "fy_start_year"], name="tax_opening_fy")
        ]


class TaxComputation(CompanyScopedModel):
    """Snapshot of the tax projection used for one payroll run (or an on-demand projection)."""

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    fy_start_year = models.PositiveSmallIntegerField()
    payroll_employee = models.OneToOneField(
        "payroll.PayrollEmployee",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="tax_computation",
    )
    regime = models.CharField(max_length=3, choices=Regime.choices)
    gross_salary = money()
    exemptions = money()
    standard_deduction = money()
    deductions = money()
    taxable_income = money()
    tax_on_income = money()
    rebate = money()
    surcharge = money()
    cess = money()
    total_tax = money()
    tds_till_date = money()
    months_remaining = models.PositiveSmallIntegerField()
    monthly_tds = money()
    lines = models.JSONField(default=list)
    rule_versions = models.JSONField(default=dict)

    class Meta(CompanyScopedModel.Meta):
        indexes = [models.Index(fields=["employee", "fy_start_year"])]


# ---------------------------------------------------------------------------- FBP
class FBPHead(CompanyScopedModel):
    """A claim category employees can allocate part of their salary to, tax-free when claimed."""

    category = models.OneToOneField(
        "payroll.ReimbursementCategory", on_delete=models.CASCADE, related_name="fbp_head"
    )
    annual_limit = money()
    is_active = models.BooleanField(default=True)


class FBPAllocation(CompanyScopedModel):
    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    fy_start_year = models.PositiveSmallIntegerField()
    head = models.ForeignKey(FBPHead, on_delete=models.PROTECT, related_name="allocations")
    annual_amount = money(help_text="Amount from effective_from to the end of the FY")
    effective_from = models.DateField(help_text="First month the allocation applies")
    settled_in_adjustment = models.ForeignKey(
        "payroll.PayrollAdjustment",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "fy_start_year", "head"], name="tax_fbp_alloc_unique"
            )
        ]
