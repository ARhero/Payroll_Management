from __future__ import annotations

from decimal import Decimal
from pathlib import PurePath
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.fields import EncryptedTextField, MoneyField
from apps.core.models import CompanyScopedModel
from apps.core.money import Rounding

ROUNDING_CHOICES = [(r.value, r.value) for r in Rounding]
ZERO = Decimal("0")


class PayrollSettings(CompanyScopedModel):
    """Company-level payroll choices (not statutory rates; those live in apps.statutory)."""

    class Proration(models.TextChoices):
        CALENDAR = "calendar", "Calendar days of the month"
        FIXED = "fixed", "Fixed divisor (e.g. 30)"

    pf_enabled = models.BooleanField(default=True)
    pf_employee_on_actual = models.BooleanField(default=False)
    pf_employer_on_actual = models.BooleanField(default=False)
    pf_include_admin_charges = models.BooleanField(default=True)
    apply_labour_code_wage = models.BooleanField(
        default=False, help_text="PF wages follow the Labour Codes' 50% wage test."
    )
    esi_enabled = models.BooleanField(default=True)
    pt_enabled = models.BooleanField(default=True)
    lwf_enabled = models.BooleanField(default=True)
    proration = models.CharField(
        max_length=10, choices=Proration.choices, default=Proration.CALENDAR
    )
    fixed_divisor_days = models.PositiveSmallIntegerField(default=30)
    net_pay_rounding = models.CharField(
        max_length=20, choices=ROUNDING_CHOICES, default=Rounding.NEAREST_RUPEE
    )
    overtime_from_attendance = models.BooleanField(default=True)
    overtime_multiplier = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("2"))
    overtime_divisor_days = models.PositiveSmallIntegerField(default=26)
    overtime_hours_per_day = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("8")
    )
    debit_account_number = EncryptedTextField(blank=True)
    debit_ifsc = models.CharField(max_length=11, blank=True)
    bank_file_format = models.ForeignKey(
        "BankFileFormat", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    payslip_note = models.CharField(max_length=300, blank=True)
    email_payslips = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_settings"
        constraints = [models.UniqueConstraint(fields=["company"], name="uniq_payroll_settings")]


class ComponentKind(models.TextChoices):
    EARNING = "earning"
    DEDUCTION = "deduction"
    EMPLOYER = "employer_contribution"
    REIMBURSEMENT = "reimbursement"


class SalaryComponent(CompanyScopedModel):
    """A pay head. Wage flags decide which statutory base each component counts towards, so a
    company can follow its own reading of the Acts/Codes without code changes."""

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=25, choices=ComponentKind.choices)
    is_system = models.BooleanField(
        default=False, help_text="Statutory/system head; cannot be edited"
    )
    is_taxable = models.BooleanField(default=True)
    tax_head = models.CharField(max_length=40, blank=True, help_text="Label used by the tax engine")
    in_pf_wage = models.BooleanField(default=False)
    in_esi_wage = models.BooleanField(default=False)
    in_pt_wage = models.BooleanField(default=False)
    in_lwf_wage = models.BooleanField(default=False)
    in_gratuity_wage = models.BooleanField(default=False)
    in_bonus_wage = models.BooleanField(default=False)
    in_labour_code_wage = models.BooleanField(default=False)
    in_overtime_wage = models.BooleanField(default=False)
    is_prorated = models.BooleanField(default=True)
    rounding = models.CharField(
        max_length=20, choices=ROUNDING_CHOICES, default=Rounding.NEAREST_RUPEE
    )
    show_on_payslip = models.BooleanField(default=True)
    payslip_order = models.PositiveSmallIntegerField(default=100)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_component"
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uniq_component_code")
        ]
        ordering = ["payslip_order", "code"]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class SalaryStructure(CompanyScopedModel):
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=300, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_structure"
        constraints = [
            models.UniqueConstraint(fields=["company", "name"], name="uniq_structure_name")
        ]

    def __str__(self) -> str:
        return self.name


class StructureComponent(models.Model):
    class CalcType(models.TextChoices):
        FIXED = "fixed", "Fixed monthly amount"
        PERCENT_OF_CTC = "percent_of_ctc", "% of monthly CTC"
        PERCENT_OF_COMPONENT = "percent_of_component", "% of another component"
        FORMULA = "formula", "Formula"
        BALANCING = "balancing", "Balancing (rest of CTC)"

    structure = models.ForeignKey(SalaryStructure, on_delete=models.CASCADE, related_name="lines")
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="+")
    calc_type = models.CharField(max_length=25, choices=CalcType.choices)
    value = models.DecimalField(max_digits=14, decimal_places=4, default=ZERO)
    base_component = models.ForeignKey(
        SalaryComponent, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    formula = models.CharField(max_length=500, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "payroll_structure_component"
        ordering = ["order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["structure", "component"], name="uniq_structure_component"
            ),
            models.UniqueConstraint(
                fields=["structure"],
                condition=Q(calc_type="balancing"),
                name="one_balancing_component",
            ),
        ]


class EmployeeSalary(CompanyScopedModel):
    """Effective-dated CTC and its breakup (inclusive end, NULL = open). Overlaps rejected."""

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="salaries"
    )
    structure = models.ForeignKey(SalaryStructure, on_delete=models.PROTECT, related_name="+")
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    annual_ctc = MoneyField()
    monthly_gross = MoneyField(default=ZERO)
    reason = models.CharField(max_length=20, default="revision")
    remarks = models.CharField(max_length=300, blank=True)
    warnings = models.JSONField(default=list, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_employee_salary"
        ordering = ["employee", "-effective_from"]


class EmployeeSalaryLine(models.Model):
    salary = models.ForeignKey(EmployeeSalary, on_delete=models.CASCADE, related_name="lines")
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="+")
    monthly_amount = MoneyField()
    annual_amount = MoneyField()

    class Meta:
        db_table = "payroll_employee_salary_line"
        ordering = ["component__payslip_order"]


# ============================================================================ inputs
class PayrollAdjustment(CompanyScopedModel):
    """One-time earning or deduction for a month (incentive, bonus, recovery, ...)."""

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    period_start = models.DateField(help_text="First day of the payroll month")
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="+")
    amount = MoneyField()
    remarks = models.CharField(max_length=300, blank=True)
    consumed_in_run = models.ForeignKey(
        "PayrollRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_adjustment"
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="adjustment_positive")
        ]


class OvertimeEntry(CompanyScopedModel):
    """Manually recorded overtime (attendance overtime is taken from the locked summary)."""

    class Status(models.TextChoices):
        APPROVED = "approved"
        CANCELLED = "cancelled"

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    period_start = models.DateField()
    hours = models.DecimalField(max_digits=6, decimal_places=2)
    remarks = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.APPROVED)
    paid_in_run = models.ForeignKey(
        "PayrollRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_overtime"
        constraints = [models.CheckConstraint(condition=Q(hours__gt=0), name="overtime_positive")]


class SalaryHold(CompanyScopedModel):
    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    period_start = models.DateField()
    reason = models.CharField(max_length=300)
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_salary_hold"
        constraints = [
            models.UniqueConstraint(fields=["employee", "period_start"], name="uniq_salary_hold")
        ]


class ReimbursementCategory(CompanyScopedModel):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)
    monthly_limit = MoneyField(null=True, blank=True)
    is_taxable = models.BooleanField(default=False)
    requires_bill = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_reimbursement_category"
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uniq_reimbursement_category")
        ]
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


def bill_upload_to(instance: ReimbursementClaim, filename: str) -> str:
    return (
        f"tenant/{instance.tenant_id}/company/{instance.company_id}/reimbursements/"
        f"{uuid4().hex}{PurePath(filename).suffix.lower()}"
    )


class ReimbursementClaim(CompanyScopedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"
        PAID = "paid"

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    category = models.ForeignKey(
        ReimbursementCategory, on_delete=models.PROTECT, related_name="claims"
    )
    bill_date = models.DateField()
    amount = MoneyField()
    approved_amount = MoneyField(null=True, blank=True)
    description = models.CharField(max_length=300, blank=True)
    bill = models.FileField(upload_to=bill_upload_to, null=True, blank=True, max_length=300)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    decided_at = models.DateTimeField(null=True, blank=True)
    paid_in_run = models.ForeignKey(
        "PayrollRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_reimbursement_claim"
        ordering = ["-bill_date"]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="claim_positive")]

    def approval_summary(self) -> dict[str, Any]:
        return {
            "employee": self.employee.full_name,
            "employee_code": self.employee.employee_code,
            "reason": self.description,
            "changes": {
                "category": {"from": None, "to": self.category.name},
                "bill_date": {"from": None, "to": self.bill_date.strftime("%d-%m-%Y")},
                "amount": {"from": None, "to": f"₹{self.amount}"},
            },
        }


class Loan(CompanyScopedModel):
    class LoanType(models.TextChoices):
        LOAN = "loan"
        ADVANCE = "salary_advance", "Salary advance"

    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"
        DISBURSED = "disbursed"
        CLOSED = "closed"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="loans"
    )
    loan_type = models.CharField(max_length=20, choices=LoanType.choices, default=LoanType.LOAN)
    principal = MoneyField()
    interest_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=ZERO, help_text="Annual %, reducing balance"
    )
    tenure_months = models.PositiveSmallIntegerField()
    emi_amount = MoneyField(default=ZERO)
    first_emi_month = models.DateField(null=True, blank=True)
    purpose = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    disbursed_on = models.DateField(null=True, blank=True)
    outstanding_principal = MoneyField(default=ZERO)
    closed_on = models.DateField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_loan"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(principal__gt=0), name="loan_principal_positive"),
            models.CheckConstraint(condition=Q(tenure_months__gt=0), name="loan_tenure_positive"),
        ]

    def approval_summary(self) -> dict[str, Any]:
        return {
            "employee": self.employee.full_name,
            "employee_code": self.employee.employee_code,
            "reason": self.purpose,
            "changes": {
                "type": {"from": None, "to": self.get_loan_type_display()},
                "amount": {"from": None, "to": f"₹{self.principal}"},
                "tenure": {"from": None, "to": f"{self.tenure_months} months"},
            },
        }


class LoanEMI(models.Model):
    class Status(models.TextChoices):
        DUE = "due"
        DEDUCTED = "deducted"
        SKIPPED = "skipped"
        PREPAID = "prepaid"
        CANCELLED = "cancelled"

    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name="emis")
    due_month = models.DateField()
    opening_principal = MoneyField()
    principal_part = MoneyField()
    interest_part = MoneyField()
    amount = MoneyField()
    closing_principal = MoneyField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DUE)
    deducted_in_run = models.ForeignKey(
        "PayrollRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        db_table = "payroll_loan_emi"
        ordering = ["due_month", "id"]


# ============================================================================ runs
class PayrollRun(CompanyScopedModel):
    class RunType(models.TextChoices):
        REGULAR = "regular"
        REVERSAL = "reversal"

    class Status(models.TextChoices):
        DRAFT = "draft"
        PROCESSING = "processing"
        PROCESSED = "processed"
        REVIEWED = "reviewed"
        LOCKED = "locked"
        PAID = "paid"
        REVERSED = "reversed"
        FAILED = "failed"

    period_start = models.DateField()
    period_end = models.DateField()
    run_type = models.CharField(max_length=10, choices=RunType.choices, default=RunType.REGULAR)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    reverses = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversals"
    )
    total_employees = models.PositiveIntegerField(default=0)
    processed_employees = models.PositiveIntegerField(default=0)
    total_gross = MoneyField(default=ZERO)
    total_deductions = MoneyField(default=ZERO)
    total_employer = MoneyField(default=ZERO)
    total_net = MoneyField(default=ZERO)
    error = models.TextField(blank=True)
    skipped = models.JSONField(
        default=list, blank=True, help_text="Employees left out, with reasons"
    )
    processed_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    paid_on = models.DateField(null=True, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    notes = models.CharField(max_length=300, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_run"
        ordering = ["-period_start", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "period_start"],
                condition=Q(run_type="regular") & ~Q(status__in=["reversed", "failed"]),
                name="one_active_regular_run_per_month",
            )
        ]

    def __str__(self) -> str:
        return f"{self.get_run_type_display()} {self.period_start:%b %Y}"

    @property
    def is_final(self) -> bool:
        return self.status in (self.Status.LOCKED, self.Status.PAID, self.Status.REVERSED)


class PayrollEmployee(CompanyScopedModel):
    class Status(models.TextChoices):
        OK = "ok"
        WARNING = "warning"
        ERROR = "error"

    run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name="employees")
    employee = models.ForeignKey("employees.Employee", on_delete=models.PROTECT, related_name="+")
    days_in_period = models.PositiveSmallIntegerField()
    paid_days = models.DecimalField(max_digits=5, decimal_places=2)
    lop_days = models.DecimalField(max_digits=5, decimal_places=2)
    gross_earnings = MoneyField(default=ZERO)
    total_deductions = MoneyField(default=ZERO)
    employer_contributions = MoneyField(default=ZERO)
    net_pay = MoneyField(default=ZERO)
    is_on_hold = models.BooleanField(default=False)
    hold_released = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OK)
    messages = models.JSONField(default=list, blank=True)
    input_snapshot = models.JSONField(default=dict)
    rule_versions = models.JSONField(default=dict)
    bank_account = models.ForeignKey(
        "employees.BankAccount", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_run_employee"
        ordering = ["run", "employee__employee_code"]
        constraints = [
            models.UniqueConstraint(fields=["run", "employee"], name="uniq_run_employee")
        ]


class PayrollLine(models.Model):
    """One amount on a payslip. Statutory lines carry the rule (table, id, version) used."""

    payroll_employee = models.ForeignKey(
        PayrollEmployee, on_delete=models.CASCADE, related_name="lines"
    )
    component = models.ForeignKey(
        SalaryComponent, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=25)
    amount = MoneyField()
    is_arrear = models.BooleanField(default=False)
    basis = MoneyField(null=True, blank=True, help_text="Wage base the amount was computed on")
    rule = models.JSONField(null=True, blank=True)
    meta = models.JSONField(default=dict, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "payroll_line"
        ordering = ["order", "id"]


class Arrear(CompanyScopedModel):
    """Arrears for a past month, paid in a later run (prevents paying the same revision twice)."""

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    for_period_start = models.DateField()
    paid_in_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name="arrears")
    salary_signature = models.JSONField(help_text="Salary ids the past month is now computed with")
    amounts = models.JSONField(help_text="code -> amount difference")

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_arrear"
        ordering = ["for_period_start"]


def payslip_upload_to(instance: Payslip, filename: str) -> str:
    pe = instance.payroll_employee
    return (
        f"tenant/{pe.tenant_id}/company/{pe.company_id}/payslips/"
        f"{pe.run.period_start:%Y-%m}/{uuid4().hex}{PurePath(filename).suffix}"
    )


class Payslip(models.Model):
    payroll_employee = models.OneToOneField(
        PayrollEmployee, on_delete=models.CASCADE, related_name="payslip"
    )
    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    file = models.FileField(upload_to=payslip_upload_to, max_length=300)
    content_type = models.CharField(max_length=60, default="application/pdf")
    generated_at = models.DateTimeField(auto_now_add=True)
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payroll_payslip"


class BankFileFormat(models.Model):
    """Column layout for salary transfer files. tenant=NULL rows are system formats.

    `columns`: [{"header": "Beneficiary A/c", "field": "account_number"}, ...]; fields:
    employee_code, name, account_number, ifsc, bank_name, amount, narration, payment_date,
    debit_account_number, debit_ifsc, email.
    """

    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    tenant = models.ForeignKey(
        "core.Tenant", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=80)
    delimiter = models.CharField(max_length=3, default=",")
    include_header = models.BooleanField(default=True)
    date_format = models.CharField(max_length=20, default="%d-%m-%Y")
    amount_decimals = models.PositiveSmallIntegerField(default=2)
    file_extension = models.CharField(max_length=5, default="csv")
    columns = models.JSONField()

    class Meta:
        db_table = "payroll_bank_file_format"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class BankFile(CompanyScopedModel):
    run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name="bank_files")
    format = models.ForeignKey(BankFileFormat, on_delete=models.PROTECT, related_name="+")
    file = models.FileField(upload_to="bank-files/%Y/%m/", max_length=300)
    record_count = models.PositiveIntegerField()
    total_amount = MoneyField()
    held_released = models.BooleanField(default=False, help_text="File for released held salaries")

    class Meta(CompanyScopedModel.Meta):
        db_table = "payroll_bank_file"
        ordering = ["-created_at"]
