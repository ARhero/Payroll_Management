"""Effective-dated statutory rule tables (global, edited by the platform Super Admin).

No rate, ceiling or slab lives in code (CLAUDE.md rule 1). Every computed amount records the
(table, id, version) it used. Editing a row bumps its version; for a change in law, add a new
row from the new effective date instead of editing the old one.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.core.money import Rounding


def rate_field(**kwargs: Any) -> models.DecimalField:
    return models.DecimalField(max_digits=7, decimal_places=4, **kwargs)


def money_field(**kwargs: Any) -> models.DecimalField:
    return models.DecimalField(max_digits=14, decimal_places=2, **kwargs)


class RuleBase(models.Model):
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1, editable=False)
    source_note = models.CharField(max_length=300, blank=True, help_text="Notification / circular")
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

    def clean(self) -> None:
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError({"effective_to": "Must be on or after the start."})


def rounding_field(default: str) -> models.CharField:
    return models.CharField(
        max_length=20, choices=[(r.value, r.value) for r in Rounding], default=default
    )


class PFRule(RuleBase):
    """EPF & MP Act: employee and employer shares (EPF / EPS), EDLI and admin charges."""

    jurisdiction = models.CharField(max_length=2, default="IN", editable=False)
    employee_rate = rate_field()
    employer_epf_rate = rate_field()
    employer_eps_rate = rate_field()
    edli_rate = rate_field()
    admin_charge_rate = rate_field()
    edli_admin_rate = rate_field(default=0)
    wage_ceiling = money_field()
    eps_wage_ceiling = money_field()
    eps_age_limit = models.PositiveSmallIntegerField()
    rounding = rounding_field(Rounding.NEAREST_RUPEE)

    class Meta:
        db_table = "statutory_pf_rule"
        ordering = ["-effective_from"]
        verbose_name = "PF rule"

    def __str__(self) -> str:
        return f"PF from {self.effective_from:%d-%m-%Y} (v{self.version})"


class ESIRule(RuleBase):
    """ESI Act: shares, wage ceiling for coverage, contribution periods."""

    jurisdiction = models.CharField(max_length=2, default="IN", editable=False)
    employee_rate = rate_field()
    employer_rate = rate_field()
    wage_ceiling = money_field()
    disabled_wage_ceiling = money_field()
    employee_exempt_daily_wage = money_field(
        help_text="Average daily wage at or below which the employee share is not deducted.",
    )
    contribution_period_start_months = models.JSONField(
        help_text="Months that start a contribution period, e.g. [4, 10]."
    )
    rounding = rounding_field(Rounding.UP_RUPEE)

    class Meta:
        db_table = "statutory_esi_rule"
        ordering = ["-effective_from"]
        verbose_name = "ESI rule"

    def __str__(self) -> str:
        return f"ESI from {self.effective_from:%d-%m-%Y} (v{self.version})"


class GenderScope(models.TextChoices):
    ANY = "any"
    MALE = "male"
    FEMALE = "female"


class PTSlab(RuleBase):
    """Professional tax slab for one state. `basis=half_yearly` compares six months' wages
    and deducts only in `deduction_months`; `month_overrides` handles e.g. a higher February."""

    class Basis(models.TextChoices):
        MONTHLY = "monthly"
        HALF_YEARLY = "half_yearly"

    state = models.ForeignKey("org.State", on_delete=models.PROTECT, related_name="pt_slabs")
    gender = models.CharField(max_length=10, choices=GenderScope.choices, default=GenderScope.ANY)
    basis = models.CharField(max_length=12, choices=Basis.choices, default=Basis.MONTHLY)
    wage_from = money_field()
    wage_to = money_field(null=True, blank=True, help_text="Blank = no upper limit")
    amount = money_field()
    month_overrides = models.JSONField(default=dict, blank=True, help_text='e.g. {"2": 300}')
    deduction_months = models.JSONField(default=list, blank=True, help_text="Empty = every month")

    class Meta:
        db_table = "statutory_pt_slab"
        ordering = ["state", "gender", "wage_from"]
        verbose_name = "PT slab"
        indexes = [models.Index(fields=["state", "effective_from"])]

    def __str__(self) -> str:
        return f"PT {self.state_id} {self.gender} {self.wage_from}-{self.wage_to or '∞'}: {self.amount}"


class LWFRule(RuleBase):
    """Labour Welfare Fund for one state (and optional wage band)."""

    class Basis(models.TextChoices):
        FIXED = "fixed"
        PERCENT = "percent"

    state = models.ForeignKey("org.State", on_delete=models.PROTECT, related_name="lwf_rules")
    wage_from = money_field(default=0)
    wage_to = money_field(null=True, blank=True)
    basis = models.CharField(max_length=10, choices=Basis.choices, default=Basis.FIXED)
    employee_value = rate_field(help_text="Amount, or % of wage for percent basis")
    employer_value = rate_field()
    employee_cap = money_field(null=True, blank=True)
    employer_cap = money_field(null=True, blank=True)
    deduction_months = models.JSONField(
        default=list, help_text="Months deducted; empty = every month"
    )

    class Meta:
        db_table = "statutory_lwf_rule"
        ordering = ["state", "wage_from"]
        verbose_name = "LWF rule"

    def __str__(self) -> str:
        return f"LWF {self.state_id} from {self.effective_from:%d-%m-%Y}"


class WageDefinitionRule(RuleBase):
    """Labour Codes: excluded components above this % of total remuneration count as wages."""

    jurisdiction = models.CharField(max_length=2, default="IN", editable=False)
    exclusion_cap_percent = rate_field()

    class Meta:
        db_table = "statutory_wage_definition_rule"
        ordering = ["-effective_from"]

    def __str__(self) -> str:
        return f"Wage definition from {self.effective_from:%d-%m-%Y}"


def active(qs: models.QuerySet, on: Any) -> models.QuerySet:
    return qs.filter(effective_from__lte=on).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=on)
    )


class GratuityRule(RuleBase):
    """Payment of Gratuity Act / Code on Social Security: eligibility and formula."""

    jurisdiction = models.CharField(max_length=2, default="IN", editable=False)
    min_years = models.DecimalField(max_digits=5, decimal_places=2)
    min_years_fixed_term = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    days_numerator = models.PositiveSmallIntegerField(help_text="Days of wages per year (e.g. 15)")
    days_denominator = models.PositiveSmallIntegerField(help_text="Days in a month (e.g. 26)")
    max_amount = money_field()
    round_up_after_months = models.PositiveSmallIntegerField(
        help_text="A part year of more than this many months counts as a full year"
    )

    class Meta:
        db_table = "statutory_gratuity_rule"
        ordering = ["-effective_from"]

    def __str__(self) -> str:
        return f"Gratuity from {self.effective_from:%d-%m-%Y}"


class BonusRule(RuleBase):
    """Payment of Bonus Act / Code on Wages: eligibility, calculation ceiling, min/max %."""

    jurisdiction = models.CharField(max_length=2, default="IN", editable=False)
    eligibility_wage_ceiling = money_field(help_text="Monthly wage at or below which bonus is due")
    calculation_wage_ceiling = money_field(
        help_text="Monthly wage used for the calculation is capped here (or the minimum wage)"
    )
    min_percent = rate_field()
    max_percent = rate_field()
    min_days_worked = models.PositiveSmallIntegerField()

    class Meta:
        db_table = "statutory_bonus_rule"
        ordering = ["-effective_from"]

    def __str__(self) -> str:
        return f"Bonus from {self.effective_from:%d-%m-%Y}"


class ComplianceDueDate(RuleBase):
    """When a return or payment is due. `rule` examples:
    monthly  {"day": 15}                         -> 15th of the following month
    monthly  {"day": 7, "month_overrides": {"3": "04-30"}}
    quarterly {"quarters": {"1": "07-31", "2": "10-31", "3": "01-31", "4": "05-31"}}
    half_yearly {"periods": [{"months": [4,5,6,7,8,9], "due": "10-15"}, ...]}
    annual   {"due": "06-15"}                    -> date in the following FY / year
    """

    class Frequency(models.TextChoices):
        MONTHLY = "monthly"
        QUARTERLY = "quarterly"
        HALF_YEARLY = "half_yearly"
        ANNUAL = "annual"

    return_type = models.CharField(max_length=30)
    label = models.CharField(max_length=120, help_text="Return / challan name shown to users")
    state = models.ForeignKey(
        "org.State", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    frequency = models.CharField(max_length=12, choices=Frequency.choices)
    rule = models.JSONField(default=dict)

    class Meta:
        db_table = "statutory_compliance_due_date"
        ordering = ["return_type", "state"]

    def __str__(self) -> str:
        return f"{self.label} {self.state_id or ''}".strip()
