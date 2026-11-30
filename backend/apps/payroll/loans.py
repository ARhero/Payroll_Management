"""Loans and salary advances: apply -> approve -> disburse -> EMIs recovered by payroll ->
prepay / foreclose; the balance is recovered in full & final settlement (Phase 6)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core import audit, workflows
from apps.core.models import ApprovalRequest, ApproverType, User
from apps.core.money import ZERO
from apps.employees.models import Employee

from .engine import loans as engine
from .models import Loan, LoanEMI, PayrollRun

MAX_TENURE_MONTHS = 120


@transaction.atomic
def apply(
    employee: Employee,
    user: User,
    loan_type: str,
    principal: Decimal,
    tenure_months: int,
    purpose: str,
) -> Loan:
    if principal <= 0 or not 0 < tenure_months <= MAX_TENURE_MONTHS:
        raise ValidationError("Enter an amount and a tenure of 1 to 120 months.")
    if Loan.objects.filter(employee=employee, status__in=["pending", "approved"]).exists():
        raise ValidationError("You already have a loan request in progress.")
    loan = Loan.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        loan_type=loan_type,
        principal=principal,
        tenure_months=tenure_months,
        purpose=purpose[:300],
    )
    audit.record("create", loan, after=audit.snapshot(loan))
    workflows.submit(
        loan,
        module="loan",
        company_id=employee.company_id,
        requester=user,
        requester_employee_id=employee.pk,
        amount=principal,
        title=f"{loan.get_loan_type_display()} of ₹{principal} over {tenure_months} months",
    )
    return loan


def _approved(loan: Loan, _: ApprovalRequest) -> None:
    loan.status = Loan.Status.APPROVED
    loan.save(update_fields=["status", "updated_at"])


def _rejected(loan: Loan, _: ApprovalRequest) -> None:
    loan.status = Loan.Status.REJECTED
    loan.save(update_fields=["status", "updated_at"])


def register_workflows() -> None:
    workflows.register(
        "loan",
        workflows.Handler(
            on_approved=_approved,  # type: ignore[arg-type]
            on_rejected=_rejected,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager"),
                workflows.StepSpec(ApproverType.ROLE, role_code="finance"),
            ],
        ),
    )


def _write_schedule(
    loan: Loan, principal: Decimal, first_month: dt.date, emi: Decimal | None = None
) -> None:
    rows = engine.schedule(principal, loan.interest_rate, loan.tenure_months, first_month, emi)
    LoanEMI.objects.bulk_create(
        [
            LoanEMI(
                loan=loan,
                due_month=r.due_month,
                opening_principal=r.opening,
                principal_part=r.principal,
                interest_part=r.interest,
                amount=r.amount,
                closing_principal=r.closing,
            )
            for r in rows
        ]
    )


@transaction.atomic
def disburse(
    loan: Loan, disbursed_on: dt.date, first_emi_month: dt.date, interest_rate: Decimal
) -> Loan:
    if loan.status != Loan.Status.APPROVED:
        raise ValidationError("Only approved loans can be disbursed.")
    if first_emi_month.replace(day=1) < disbursed_on.replace(day=1):
        raise ValidationError({"first_emi_month": "Recovery cannot start before disbursement."})
    if interest_rate < 0:
        raise ValidationError({"interest_rate": "Cannot be negative."})
    loan.interest_rate = interest_rate if loan.loan_type == Loan.LoanType.LOAN else ZERO
    loan.disbursed_on = disbursed_on
    loan.first_emi_month = first_emi_month.replace(day=1)
    loan.emi_amount = engine.emi_amount(loan.principal, loan.interest_rate, loan.tenure_months)
    loan.outstanding_principal = loan.principal
    loan.status = Loan.Status.DISBURSED
    loan.save()
    _write_schedule(loan, loan.principal, loan.first_emi_month)
    audit.record(
        "disburse", loan, after={"emi": str(loan.emi_amount), "rate": str(loan.interest_rate)}
    )
    return loan


def _close_if_settled(loan: Loan) -> None:
    if loan.outstanding_principal <= 0 and not loan.emis.filter(status="due").exists():
        loan.status = Loan.Status.CLOSED
        loan.closed_on = timezone.localdate()
        loan.save(update_fields=["status", "closed_on", "updated_at"])


def record_deductions(emi_ids: list[int], run: PayrollRun) -> None:
    for emi in LoanEMI.objects.filter(pk__in=emi_ids).select_related("loan"):
        emi.status = LoanEMI.Status.DEDUCTED
        emi.deducted_in_run = run
        emi.save(update_fields=["status", "deducted_in_run"])
        loan = emi.loan
        loan.outstanding_principal -= emi.principal_part
        loan.save(update_fields=["outstanding_principal", "updated_at"])
        _close_if_settled(loan)


def undo_deductions(run: PayrollRun) -> None:
    for emi in LoanEMI.objects.filter(deducted_in_run=run).select_related("loan"):
        loan = emi.loan
        loan.outstanding_principal += emi.principal_part
        if loan.status == Loan.Status.CLOSED:
            loan.status = Loan.Status.DISBURSED
            loan.closed_on = None
        loan.save(update_fields=["outstanding_principal", "status", "closed_on", "updated_at"])
        emi.status = LoanEMI.Status.DUE
        emi.deducted_in_run = None
        emi.save(update_fields=["status", "deducted_in_run"])


def _next_free_month(loan: Loan) -> dt.date:
    last = loan.emis.filter(status=LoanEMI.Status.DEDUCTED).order_by("-due_month").first()
    today = timezone.localdate().replace(day=1)
    start = engine.add_months(last.due_month, 1) if last else loan.first_emi_month or today
    return max(start, today)


@transaction.atomic
def prepay(loan: Loan, amount: Decimal, paid_on: dt.date) -> Loan:
    """Part-payment outside payroll: same EMI, shorter tenure."""
    loan = Loan.objects.select_for_update().get(pk=loan.pk)
    if loan.status != Loan.Status.DISBURSED:
        raise ValidationError("Only an active loan can be prepaid.")
    if not 0 < amount <= loan.outstanding_principal:
        raise ValidationError({"amount": f"Enter up to ₹{loan.outstanding_principal}."})
    loan.emis.filter(status="due").update(status=LoanEMI.Status.CANCELLED)
    LoanEMI.objects.create(
        loan=loan,
        due_month=paid_on.replace(day=1),
        opening_principal=loan.outstanding_principal,
        principal_part=amount,
        interest_part=ZERO,
        amount=amount,
        closing_principal=loan.outstanding_principal - amount,
        status=LoanEMI.Status.PREPAID,
    )
    loan.outstanding_principal -= amount
    loan.save(update_fields=["outstanding_principal", "updated_at"])
    if loan.outstanding_principal > 0:
        _write_schedule(
            loan, loan.outstanding_principal, _next_free_month(loan), emi=loan.emi_amount
        )
    _close_if_settled(loan)
    audit.record("prepay", loan, after={"amount": str(amount)})
    return loan


@transaction.atomic
def foreclose(loan: Loan) -> Loan:
    """Recover the whole outstanding principal in the next payroll."""
    loan = Loan.objects.select_for_update().get(pk=loan.pk)
    if loan.status != Loan.Status.DISBURSED:
        raise ValidationError("Only an active loan can be foreclosed.")
    loan.emis.filter(status="due").update(status=LoanEMI.Status.CANCELLED)
    balance = loan.outstanding_principal
    LoanEMI.objects.create(
        loan=loan,
        due_month=_next_free_month(loan),
        opening_principal=balance,
        principal_part=balance,
        interest_part=ZERO,
        amount=balance,
        closing_principal=ZERO,
    )
    audit.record("foreclose", loan, after={"amount": str(balance)})
    return loan


@transaction.atomic
def skip_emi(emi: LoanEMI) -> Loan:
    """Defer one instalment: the schedule moves on by a month."""
    if emi.status != LoanEMI.Status.DUE:
        raise ValidationError("Only a due instalment can be skipped.")
    loan = emi.loan
    future = list(
        loan.emis.filter(status="due", due_month__gte=emi.due_month).order_by("due_month")
    )
    for row in future:
        row.due_month = engine.add_months(row.due_month, 1)
        row.save(update_fields=["due_month"])
    audit.record("skip_emi", loan, after={"month": emi.due_month.isoformat()})
    return loan


def outstanding_total(employee: Employee) -> Decimal:
    return (
        Loan.objects.filter(employee=employee, status="disbursed").aggregate(
            total=Sum("outstanding_principal")
        )["total"]
        or ZERO
    )


@transaction.atomic
def close_in_settlement(loan: Loan, on: dt.date, reference: str) -> Decimal:
    """Recover the whole outstanding principal in full & final settlement and close the loan."""
    loan = Loan.objects.select_for_update().get(pk=loan.pk)
    if loan.status != Loan.Status.DISBURSED:
        return ZERO
    balance = loan.outstanding_principal
    loan.emis.filter(status="due").update(status=LoanEMI.Status.CANCELLED)
    loan.outstanding_principal = ZERO
    loan.status = Loan.Status.CLOSED
    loan.closed_on = on
    loan.save()
    audit.record(
        "closed_in_settlement", loan, after={"amount": str(balance), "reference": reference}
    )
    return balance
