"""Payroll inputs entered during the month: reimbursement claims, one-time adjustments,
overtime entries."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import PurePath
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core import audit, workflows
from apps.core.models import ApprovalRequest, ApproverType, User
from apps.employees.models import Employee

from .models import (
    OvertimeEntry,
    PayrollAdjustment,
    PayrollRun,
    ReimbursementCategory,
    ReimbursementClaim,
    SalaryComponent,
)

BILL_TYPES = {
    ".pdf": b"%PDF",
    ".png": b"\x89PNG",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
}
MAX_BILL_BYTES = 5 * 1024 * 1024


def _month(day: dt.date) -> dt.date:
    return day.replace(day=1)


def assert_month_open(company_id: int, period_start: dt.date) -> None:
    if PayrollRun.objects.filter(
        company_id=company_id,
        period_start=period_start,
        run_type="regular",
        status__in=["locked", "paid"],
    ).exists():
        raise ValidationError(f"Payroll for {period_start:%B %Y} is already locked.")


def check_bill(upload: Any) -> None:
    ext = PurePath(upload.name or "").suffix.lower()
    if ext not in BILL_TYPES:
        raise ValidationError({"bill": "Upload a PDF, PNG or JPG."})
    if (upload.size or 0) > MAX_BILL_BYTES:
        raise ValidationError({"bill": "The file must be 5 MB or smaller."})
    head = upload.read(8)
    upload.seek(0)
    if not head.startswith(BILL_TYPES[ext]):
        raise ValidationError({"bill": "The file content does not match its type."})


# ============================================================================ claims
@transaction.atomic
def submit_claim(
    employee: Employee,
    user: User,
    category: ReimbursementCategory,
    bill_date: dt.date,
    amount: Decimal,
    description: str,
    bill: Any | None,
) -> ReimbursementClaim:
    if category.company_id != employee.company_id or not category.is_active:
        raise ValidationError({"category": "Not available."})
    if amount <= 0:
        raise ValidationError({"amount": "Must be more than zero."})
    if bill_date > timezone.localdate():
        raise ValidationError({"bill_date": "The bill date cannot be in the future."})
    if category.requires_bill and bill is None:
        raise ValidationError({"bill": f"Attach the bill for {category.name}."})
    if bill is not None:
        check_bill(bill)
    if category.monthly_limit is not None:
        start = _month(bill_date)
        end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
        used = ReimbursementClaim.objects.filter(
            employee=employee,
            category=category,
            bill_date__range=(start, end),
            status__in=["pending", "approved", "paid"],
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        if used + amount > category.monthly_limit:
            raise ValidationError(
                {
                    "amount": f"Monthly limit for {category.name} is ₹{category.monthly_limit}; ₹{used} already claimed."
                }
            )
    from apps.tax.services import fbp_balance

    balance = fbp_balance(employee, category.pk, bill_date)
    if balance is not None and amount > balance:
        left = max(balance, Decimal("0"))
        raise ValidationError(
            {"amount": f"Only ₹{left} of your {category.name} allocation is left."}
        )
    claim = ReimbursementClaim.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        category=category,
        bill_date=bill_date,
        amount=amount,
        description=description[:300],
        bill=bill,
    )
    audit.record("create", claim, after=audit.snapshot(claim))
    workflows.submit(
        claim,
        module="reimbursement",
        company_id=employee.company_id,
        requester=user,
        requester_employee_id=employee.pk,
        amount=amount,
        title=f"{category.name} claim of ₹{amount} ({bill_date:%d-%m-%Y})",
    )
    return claim


def _claim_approved(claim: ReimbursementClaim, _: ApprovalRequest) -> None:
    claim.status = ReimbursementClaim.Status.APPROVED
    claim.approved_amount = claim.approved_amount or claim.amount
    claim.decided_at = timezone.now()
    claim.save(update_fields=["status", "approved_amount", "decided_at", "updated_at"])


def _claim_rejected(claim: ReimbursementClaim, _: ApprovalRequest) -> None:
    claim.status = ReimbursementClaim.Status.REJECTED
    claim.decided_at = timezone.now()
    claim.save(update_fields=["status", "decided_at", "updated_at"])


@transaction.atomic
def cancel_claim(claim: ReimbursementClaim, user: User) -> ReimbursementClaim:
    from django.contrib.contenttypes.models import ContentType

    if claim.status != ReimbursementClaim.Status.PENDING:
        raise ValidationError("Only pending claims can be cancelled.")
    approval = ApprovalRequest.objects.filter(
        content_type=ContentType.objects.get_for_model(claim), object_id=claim.pk, status="pending"
    ).first()
    if approval:
        workflows.cancel(approval, actor=user)
    claim.status = ReimbursementClaim.Status.CANCELLED
    claim.save(update_fields=["status", "updated_at"])
    return claim


def register_workflows() -> None:
    workflows.register(
        "reimbursement",
        workflows.Handler(
            on_approved=_claim_approved,  # type: ignore[arg-type]
            on_rejected=_claim_rejected,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager"),
                workflows.StepSpec(ApproverType.ROLE, role_code="finance"),
            ],
        ),
    )


# ============================================================================ adjustments & OT
@transaction.atomic
def add_adjustment(
    employee: Employee,
    period_start: dt.date,
    component: SalaryComponent,
    amount: Decimal,
    remarks: str,
    *,
    allow_system: bool = False,
) -> PayrollAdjustment:
    """`allow_system` is for internal callers (e.g. FBP settlement) posting system pay heads."""
    period_start = _month(period_start)
    if component.company_id != employee.company_id or (component.is_system and not allow_system):
        raise ValidationError({"component": "Choose one of the company's own pay heads."})
    if component.kind not in ("earning", "deduction"):
        raise ValidationError({"component": "Only earnings and deductions can be adjusted."})
    if amount <= 0:
        raise ValidationError({"amount": "Must be more than zero."})
    assert_month_open(employee.company_id, period_start)
    adj = PayrollAdjustment.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        period_start=period_start,
        component=component,
        amount=amount,
        remarks=remarks[:300],
    )
    audit.record("create", adj, after=audit.snapshot(adj))
    return adj


@transaction.atomic
def delete_adjustment(adj: PayrollAdjustment) -> None:
    if adj.consumed_in_run_id:
        raise ValidationError("This adjustment has been paid in a locked run.")
    audit.record("delete", adj, before=audit.snapshot(adj))
    adj.delete()


@transaction.atomic
def add_overtime(
    employee: Employee, period_start: dt.date, hours: Decimal, remarks: str
) -> OvertimeEntry:
    period_start = _month(period_start)
    if hours <= 0 or hours > 200:
        raise ValidationError({"hours": "Enter between 0 and 200 hours."})
    assert_month_open(employee.company_id, period_start)
    entry = OvertimeEntry.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        period_start=period_start,
        hours=hours,
        remarks=remarks[:300],
    )
    audit.record("create", entry, after=audit.snapshot(entry))
    return entry


@transaction.atomic
def cancel_overtime(entry: OvertimeEntry) -> OvertimeEntry:
    if entry.paid_in_run_id:
        raise ValidationError("This overtime has been paid in a locked run.")
    entry.status = OvertimeEntry.Status.CANCELLED
    entry.save(update_fields=["status", "updated_at"])
    audit.record("cancel", entry)
    return entry
