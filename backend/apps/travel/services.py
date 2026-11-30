"""Travel: request → manager approval → advance (finance) → expense claim → manager + finance
approval → settled through payroll (reimbursement, or recovery of an unspent advance)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core import audit, workflows
from apps.core.models import ApprovalRequest, ApproverType
from apps.employees.models import Employee

from .models import Expense, ExpenseLine, TravelRequest, TravelSettings

ZERO = Decimal("0")
BILL_TYPES = {
    ".pdf": b"%PDF",
    ".png": b"\x89PNG",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
}


def settings_for(company: Any) -> TravelSettings:
    obj, _ = TravelSettings.objects.get_or_create(
        company=company, defaults={"tenant_id": company.tenant_id}
    )
    return obj


# ---------------------------------------------------------------------------- requests
@transaction.atomic
def request_trip(employee: Employee, data: dict[str, Any], user: Any) -> TravelRequest:
    if data["return_on"] < data["depart_on"]:
        raise ValidationError({"return_on": "Must be on or after the departure date."})
    for key in ("estimated_cost", "advance_requested"):
        if data.get(key, ZERO) < 0:
            raise ValidationError({key: "Cannot be negative."})
    if data.get("advance_requested", ZERO) > data.get("estimated_cost", ZERO):
        raise ValidationError(
            {"advance_requested": "The advance cannot exceed the estimated cost."}
        )
    trip = TravelRequest.objects.create(
        tenant_id=employee.tenant_id, company_id=employee.company_id, employee=employee, **data
    )
    workflows.submit(
        trip,
        module="travel",
        company_id=employee.company_id,
        requester=user,
        title=f"Travel: {trip.from_city} to {trip.to_city} ({employee.full_name})",
        requester_employee_id=employee.pk,
        amount=trip.estimated_cost,
    )
    audit.record("create", trip, after={"to": trip.to_city, "advance": str(trip.advance_requested)})
    return trip


def _trip_approved(trip: TravelRequest, req: ApprovalRequest) -> None:
    trip.status = TravelRequest.Status.APPROVED
    trip.save(update_fields=["status", "updated_at"])


def _trip_rejected(trip: TravelRequest, req: ApprovalRequest) -> None:
    trip.status = TravelRequest.Status.REJECTED
    trip.save(update_fields=["status", "updated_at"])


@transaction.atomic
def pay_advance(
    trip: TravelRequest, amount: Decimal, paid_on: dt.date, reference: str
) -> TravelRequest:
    if trip.status != TravelRequest.Status.APPROVED:
        raise ValidationError("Approve the trip first.")
    if amount <= 0 or amount > trip.advance_requested:
        raise ValidationError({"amount": f"Between 1 and the ₹{trip.advance_requested} requested."})
    if trip.advance_paid:
        raise ValidationError("The advance is already paid.")
    trip.advance_paid, trip.advance_paid_on, trip.advance_reference = (
        amount,
        paid_on,
        reference[:60],
    )
    trip.save()
    audit.record("advance", trip, after={"amount": str(amount), "reference": reference})
    trip.refresh_from_db()
    return trip


@transaction.atomic
def cancel_trip(trip: TravelRequest, user: Any) -> TravelRequest:
    if (
        trip.status not in (TravelRequest.Status.PENDING, TravelRequest.Status.APPROVED)
        or trip.advance_paid
    ):
        raise ValidationError("This trip cannot be cancelled (advance paid or already settled).")
    pending = ApprovalRequest.objects.filter(
        module="travel", object_id=trip.pk, status="pending"
    ).first()
    if pending is not None:
        try:
            workflows.cancel(pending, actor=user)
        except workflows.WorkflowError as exc:
            raise ValidationError(str(exc)) from exc
    trip.status = TravelRequest.Status.CANCELLED
    trip.save(update_fields=["status", "updated_at"])
    return trip


# ---------------------------------------------------------------------------- expenses
def expense_for(trip: TravelRequest) -> Expense:
    exp = getattr(trip, "expense", None)
    if exp is None:
        if trip.status != TravelRequest.Status.APPROVED:
            raise ValidationError("Expenses are claimed for approved trips.")
        exp = Expense.objects.create(
            tenant_id=trip.tenant_id, company_id=trip.company_id, trip=trip
        )
    return exp


def check_bill(upload: Any) -> None:
    name = (upload.name or "").lower()
    ext = name[name.rfind(".") :] if "." in name else ""
    if ext not in BILL_TYPES or (upload.size or 0) > 5 * 1024 * 1024:
        raise ValidationError({"bill": "Attach a PDF, PNG or JPG up to 5 MB."})
    head = upload.read(4)
    upload.seek(0)
    if not head.startswith(BILL_TYPES[ext][:4]):
        raise ValidationError({"bill": "The file content does not match its type."})


@transaction.atomic
def add_line(exp: Expense, data: dict[str, Any], bill: Any = None) -> ExpenseLine:
    if exp.status not in (Expense.Status.DRAFT, Expense.Status.REJECTED):
        raise ValidationError("The claim is already submitted.")
    trip = exp.trip
    if (
        not trip.depart_on - dt.timedelta(days=7)
        <= data["spent_on"]
        <= trip.return_on + dt.timedelta(days=2)
    ):
        raise ValidationError({"spent_on": "Outside the trip dates."})
    if data["amount"] <= 0:
        raise ValidationError({"amount": "Must be more than zero."})
    if data["kind"] not in ExpenseLine.Kind.values:
        raise ValidationError({"kind": "Unknown expense type."})
    line = ExpenseLine(
        expense=exp,
        kind=data["kind"],
        spent_on=data["spent_on"],
        description=str(data.get("description", ""))[:200],
        amount=data["amount"],
    )
    if bill is not None:
        check_bill(bill)
        line.bill.save(bill.name, bill, save=False)
    line.save()
    if exp.status == Expense.Status.REJECTED:
        exp.status = Expense.Status.DRAFT
        exp.save(update_fields=["status", "updated_at"])
    return line


def remove_line(line: ExpenseLine) -> None:
    if line.expense.status not in (Expense.Status.DRAFT, Expense.Status.REJECTED):
        raise ValidationError("The claim is already submitted.")
    line.delete()


def policy_warnings(exp: Expense) -> list[str]:
    """Soft per-day limits by grade (company travel policy): flagged, not blocked."""
    settings = settings_for(exp.trip.employee.company)
    grade = exp.trip.employee.grade
    limits = settings.limits.get(grade.code if grade else "", None) or settings.limits.get("*", {})
    warnings = []
    days = (exp.trip.return_on - exp.trip.depart_on).days + 1
    for kind, limit in limits.items():
        spent = sum((ln.amount for ln in exp.lines.all() if ln.kind == kind), ZERO)
        if spent > Decimal(str(limit)) * days:
            warnings.append(
                f"{ExpenseLine.Kind(kind).label}: ₹{spent} is above the ₹{limit}/day policy for {days} day(s)."
            )
    missing = exp.lines.filter(bill="", amount__gt=0).exclude(kind=ExpenseLine.Kind.LOCAL).count()
    if missing:
        warnings.append(f"{missing} item(s) without a bill.")
    return warnings


@transaction.atomic
def submit_expense(exp: Expense, user: Any) -> Expense:
    if exp.status not in (Expense.Status.DRAFT, Expense.Status.REJECTED):
        raise ValidationError("Already submitted.")
    total = exp.lines.aggregate(t=Sum("amount"))["t"] or ZERO
    if total <= 0 and exp.trip.advance_paid <= 0:
        raise ValidationError("Add your expenses first.")
    exp.warnings = policy_warnings(exp)
    exp.status = Expense.Status.SUBMITTED
    exp.submitted_at = timezone.now()
    exp.save()
    employee = exp.trip.employee
    workflows.submit(
        exp,
        module="travel_expense",
        company_id=employee.company_id,
        requester=user,
        title=f"Travel claim ₹{total}: {exp.trip.to_city} ({employee.full_name})",
        requester_employee_id=employee.pk,
        amount=total,
    )
    return exp


def _expense_approved(exp: Expense, req: ApprovalRequest) -> None:
    """Settle through payroll: pay (spent - advance) as a non-taxable claim, or recover the
    unspent advance as a one-time deduction in the next open month."""
    from apps.payroll import inputs
    from apps.payroll.models import ReimbursementCategory, ReimbursementClaim, SalaryComponent

    trip = exp.trip
    employee = trip.employee
    total = exp.lines.aggregate(t=Sum("amount"))["t"] or ZERO
    exp.approved_amount = total
    net = total - trip.advance_paid
    if net > 0:
        category, _ = ReimbursementCategory.objects.get_or_create(
            company=employee.company,
            code="TRIP",
            defaults={
                "tenant_id": employee.tenant_id,
                "name": "Business travel",
                "is_taxable": False,
                "requires_bill": False,
            },
        )
        exp.reimbursement = ReimbursementClaim.objects.create(
            tenant_id=employee.tenant_id,
            company_id=employee.company_id,
            employee=employee,
            category=category,
            bill_date=trip.return_on,
            amount=net,
            approved_amount=net,
            status="approved",
            description=f"Travel to {trip.to_city} ({trip.depart_on:%d-%m-%Y})",
        )
    elif net < 0:
        component = SalaryComponent.objects.get(company=employee.company, code="RECOVERY")
        month = timezone.localdate().replace(day=1)
        for _ in range(3):  # next month that is still open
            try:
                exp.recovery = inputs.add_adjustment(
                    employee, month, component, -net, f"Unspent travel advance ({trip.to_city})"
                )
                break
            except ValidationError:
                month = (month + dt.timedelta(days=32)).replace(day=1)
    exp.status = Expense.Status.SETTLED
    exp.save()
    trip.status = TravelRequest.Status.CLOSED
    trip.save(update_fields=["status", "updated_at"])
    audit.record(
        "settle",
        exp,
        after={"total": str(total), "advance": str(trip.advance_paid), "net": str(net)},
    )


def _expense_rejected(exp: Expense, req: ApprovalRequest) -> None:
    exp.status = Expense.Status.REJECTED
    exp.save(update_fields=["status", "updated_at"])


def register_workflows() -> None:
    workflows.register(
        "travel",
        workflows.Handler(
            on_approved=_trip_approved,  # type: ignore[arg-type]
            on_rejected=_trip_rejected,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager")
            ],
        ),
    )
    workflows.register(
        "travel_expense",
        workflows.Handler(
            on_approved=_expense_approved,  # type: ignore[arg-type]
            on_rejected=_expense_rejected,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager"),
                workflows.StepSpec(ApproverType.ROLE, role_code="finance"),
            ],
        ),
    )
