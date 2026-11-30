from __future__ import annotations

from django.db import models
from django.db.models import Q

from apps.core.fields import EncryptedTextField
from apps.core.models import CompanyScopedModel, TenantScopedModel


class State(models.Model):
    """Indian state / union territory. Global reference data; drives PT, LWF and holidays."""

    code = models.CharField(max_length=2, primary_key=True)
    name = models.CharField(max_length=80)
    is_union_territory = models.BooleanField(default=False)

    class Meta:
        db_table = "org_state"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Company(TenantScopedModel):
    """A legal employer entity with its own statutory registrations."""

    legal_name = models.CharField(max_length=200)
    short_name = models.CharField(max_length=60, blank=True)
    pan = EncryptedTextField(blank=True)
    tan = models.CharField(max_length=10, blank=True)
    cin = models.CharField(max_length=21, blank=True)
    gstin = models.CharField(max_length=15, blank=True)
    pf_establishment_code = models.CharField(max_length=30, blank=True)
    esi_employer_code = models.CharField(max_length=30, blank=True)
    registered_address = models.JSONField(default=dict, blank=True)
    state = models.ForeignKey(State, null=True, blank=True, on_delete=models.PROTECT)
    employee_code_prefix = models.CharField(max_length=10, default="EMP")
    next_employee_number = models.PositiveIntegerField(default=1)
    leave_year_start_month = models.PositiveSmallIntegerField(
        default=1, help_text="1 = January (calendar year), 4 = April (financial year)"
    )
    is_active = models.BooleanField(default=True)

    class Meta(TenantScopedModel.Meta):
        db_table = "org_company"
        verbose_name_plural = "companies"
        ordering = ["legal_name"]

    def __str__(self) -> str:
        return self.short_name or self.legal_name


class Branch(CompanyScopedModel):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20)
    state = models.ForeignKey(State, on_delete=models.PROTECT)
    city = models.CharField(max_length=80, blank=True)
    address = models.JSONField(default=dict, blank=True)
    pt_registration = models.CharField(max_length=40, blank=True)
    esi_sub_code = models.CharField(max_length=40, blank=True)
    is_esi_covered = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "org_branch"
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="uniq_branch_code")]
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Department(CompanyScopedModel):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    head = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "org_department"
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uniq_department_code"),
            models.CheckConstraint(
                condition=~Q(parent=models.F("id")), name="department_not_own_parent"
            ),
        ]
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Designation(CompanyScopedModel):
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "org_designation"
        constraints = [
            models.UniqueConstraint(fields=["company", "name"], name="uniq_designation_name")
        ]
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Grade(CompanyScopedModel):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80, blank=True)
    level = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "org_grade"
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="uniq_grade_code")]
        ordering = ["level", "code"]

    def __str__(self) -> str:
        return self.code


class CostCentre(CompanyScopedModel):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "org_cost_centre"
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uniq_cost_centre_code")
        ]
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"
