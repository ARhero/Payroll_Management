"""Leave use cases: balances (ledger-backed), requests and approvals, accruals, year end."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.attendance import engine as attendance_engine
from apps.attendance import services as attendance
from apps.core import audit, workflows
from apps.core.models import ApprovalRequest, ApproverType, User
from apps.employees.models import Employee
from apps.org.models import Company

from . import engine
from .models import LeaveBalance, LeaveLedger, LeavePolicy, LeaveRequest, LeaveType
from .selectors import requested_days

ZERO = Decimal("0")

FIELD_FOR_KIND = {
    LeaveLedger.Kind.OPENING: ("opening", 1),
    LeaveLedger.Kind.CARRY_FORWARD: ("opening", 1),
    LeaveLedger.Kind.ACCRUAL: ("accrued", 1),
    LeaveLedger.Kind.ADJUSTMENT: ("adjusted", 1),
    LeaveLedger.Kind.AVAILED: ("availed", -1),
    LeaveLedger.Kind.CANCELLED: ("availed", -1),
    LeaveLedger.Kind.ENCASHED: ("encashed", -1),
    LeaveLedger.Kind.LAPSED: ("lapsed", -1),
}


# ----------------------------------------------------------------------------- lookups
def leave_year_of(company: Company, day: dt.date) -> int:
    return engine.leave_year_of(day, company.leave_year_start_month)


def year_bounds(company: Company, year: int) -> tuple[dt.date, dt.date]:
    return engine.leave_year_bounds(year, company.leave_year_start_month)


def policy_for(leave_type: LeaveType, on: dt.date) -> LeavePolicy:
    policy = (
        LeavePolicy.objects.filter(leave_type=leave_type, effective_from__lte=on)
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=on))
        .first()
    )
    if policy is None:
        raise ValidationError(f"{leave_type.name} has no policy for {on:%d-%m-%Y}.")
    return policy


def balance_for(
    employee: Employee, leave_type: LeaveType, year: int, lock: bool = False
) -> LeaveBalance:
    qs = LeaveBalance.objects.select_for_update() if lock else LeaveBalance.objects
    try:
        balance, _ = qs.get_or_create(
            employee=employee,
            leave_type=leave_type,
            leave_year=year,
            defaults={"tenant_id": employee.tenant_id, "company_id": employee.company_id},
        )
    except IntegrityError:  # created concurrently
        balance = qs.get(employee=employee, leave_type=leave_type, leave_year=year)
    return balance


def post(
    balance: LeaveBalance,
    kind: str,
    days: Decimal,
    txn_date: dt.date,
    reference: str,
    remarks: str = "",
) -> LeaveLedger | None:
    """Add a ledger movement and update the cached balance. Returns None if `reference`
    was already posted to this balance (jobs are idempotent)."""
    if days == 0:
        return None
    with transaction.atomic():
        balance = LeaveBalance.objects.select_for_update().get(pk=balance.pk)
        if LeaveLedger.objects.filter(balance=balance, reference=reference).exists():
            return None
        entry = LeaveLedger.objects.create(
            tenant_id=balance.tenant_id,
            company_id=balance.company_id,
            balance=balance,
            kind=kind,
            days=days,
            txn_date=txn_date,
            reference=reference[:80],
            remarks=remarks[:300],
        )
        field_name, sign = FIELD_FOR_KIND[LeaveLedger.Kind(kind)]
        setattr(balance, field_name, getattr(balance, field_name) + sign * days)
        balance.save(update_fields=[field_name, "updated_at"])
    return entry


# ----------------------------------------------------------------------------- requests
@dataclass(frozen=True)
class Preview:
    breakdown: list[tuple[dt.date, Decimal]]
    days: Decimal
    leave_year: int
    balance_tracked: bool
    available: Decimal | None
    errors: list[str]


def _non_working_days(employee: Employee, start: dt.date, end: dt.date) -> set[dt.date]:
    ctx = attendance.load_context(employee.company, start, end, [employee.pk])
    emp = next((e for e in ctx.employees if e.pk == employee.pk), employee)
    result = set()
    for day in attendance.daterange(start, end):
        _, policy = ctx.rules_for(emp, day)
        if ctx.holiday(emp, day) or attendance_engine.is_weekly_off(day, policy.rules):
            result.add(day)
    return result


def preview(
    employee: Employee,
    leave_type: LeaveType,
    from_date: dt.date,
    to_date: dt.date,
    from_session: str = "full",
    to_session: str = "full",
    exclude_request_id: int | None = None,
) -> Preview:
    company = employee.company
    if leave_type.company_id != employee.company_id or not leave_type.is_active:
        raise ValidationError({"leave_type": "Not available."})
    year = leave_year_of(company, from_date)
    if leave_year_of(company, to_date) != year:
        raise ValidationError("A request cannot cross leave years; split it into two.")
    policy = policy_for(leave_type, from_date)
    try:
        breakdown = engine.count_leave_days(
            from_date,
            to_date,
            from_session,
            to_session,
            _non_working_days(employee, from_date, to_date),
            policy.sandwich_rule,
        )
    except engine.LeaveRuleError as exc:
        raise ValidationError(str(exc)) from exc
    days = sum((d for _, d in breakdown), ZERO)
    y_start, y_end = year_bounds(company, year)
    tracked = policy.balance_mode == LeavePolicy.BalanceMode.ACCRUAL
    available: Decimal | None = None
    if tracked:
        closing = balance_for(employee, leave_type, year).closing
        pending = requested_days(
            employee.pk, leave_type.pk, y_start, y_end, ["pending"], exclude_request_id
        )
        available = closing - pending
    used = requested_days(
        employee.pk, leave_type.pk, y_start, y_end, ["pending", "approved"], exclude_request_id
    )
    rules = engine.EligibilityRules(
        balance_tracked=tracked,
        allowed_in_probation=policy.allowed_in_probation,
        gender=policy.gender,
        employment_types=tuple(policy.employment_types or ()),
        min_days_per_request=policy.min_days_per_request,
        max_days_per_request=policy.max_days_per_request,
        max_days_per_year=policy.max_days_per_year,
        notice_days=policy.notice_days,
        allow_negative_days=policy.allow_negative_days,
        allow_backdated_days=policy.allow_backdated_days,
        allow_half_day=leave_type.allow_half_day,
    )
    applicant = engine.Applicant(
        gender=employee.gender,
        employment_type=employee.employment_type,
        on_probation=employee.status == "probation",
        date_of_joining=employee.date_of_joining,
    )
    errors = engine.validate_request(
        rules,
        applicant,
        from_date,
        days,
        any(d != 1 for _, d in breakdown),
        attendance.today(),
        available or ZERO,
        used,
    )
    overlap = LeaveRequest.objects.filter(
        employee=employee,
        status__in=["pending", "approved"],
        from_date__lte=to_date,
        to_date__gte=from_date,
    ).exclude(pk=exclude_request_id or 0)
    taken = {item["date"]: Decimal(str(item["days"])) for r in overlap for item in r.day_breakdown}
    for day, fraction in breakdown:
        if taken.get(day.isoformat(), ZERO) + fraction > 1:
            errors.append(f"You already have leave on {day:%d-%m-%Y}.")
            break
    if attendance.locked_months(employee.company_id, from_date, to_date):
        errors.append("Attendance for these dates is already locked.")
    return Preview(breakdown, days, year, tracked, available, errors)


@transaction.atomic
def apply(
    employee: Employee,
    user: User,
    leave_type: LeaveType,
    from_date: dt.date,
    to_date: dt.date,
    from_session: str = "full",
    to_session: str = "full",
    reason: str = "",
) -> LeaveRequest:
    # Serialise requests per employee so two parallel submissions can't overdraw a balance.
    Employee.objects.select_for_update().filter(pk=employee.pk).first()
    p = preview(employee, leave_type, from_date, to_date, from_session, to_session)
    if p.errors:
        raise ValidationError(p.errors)
    req = LeaveRequest.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        leave_type=leave_type,
        from_date=from_date,
        to_date=to_date,
        from_session=from_session,
        to_session=to_session,
        days=p.days,
        day_breakdown=[{"date": d.isoformat(), "days": str(f)} for d, f in p.breakdown],
        reason=reason[:500],
    )
    audit.record("create", req, after=audit.snapshot(req))
    workflows.submit(
        req,
        module="leave",
        company_id=employee.company_id,
        requester=user,
        requester_employee_id=employee.pk,
        title=f"{leave_type.name}: {from_date:%d-%m-%Y} to {to_date:%d-%m-%Y} ({p.days} days)",
        amount=p.days,
    )
    return req


def _dates(req: LeaveRequest) -> list[dt.date]:
    return [dt.date.fromisoformat(item["date"]) for item in req.day_breakdown]


def _approved(req: LeaveRequest, _: ApprovalRequest | None) -> None:
    attendance.assert_unlocked(req.company_id, req.from_date, req.to_date)
    req.status = LeaveRequest.Status.APPROVED
    req.decided_at = timezone.now()
    req.save(update_fields=["status", "decided_at", "updated_at"])
    policy = policy_for(req.leave_type, req.from_date)
    if policy.balance_mode == LeavePolicy.BalanceMode.ACCRUAL:
        year = leave_year_of(req.employee.company, req.from_date)
        balance = balance_for(req.employee, req.leave_type, year)
        post(balance, LeaveLedger.Kind.AVAILED, -req.days, req.from_date, f"leave:{req.public_id}")
    attendance.process_employee_dates(req.employee, _dates(req))


def _rejected(req: LeaveRequest, _: ApprovalRequest) -> None:
    req.status = LeaveRequest.Status.REJECTED
    req.decided_at = timezone.now()
    req.save(update_fields=["status", "decided_at", "updated_at"])


@transaction.atomic
def cancel(req: LeaveRequest, user: User) -> LeaveRequest:
    """Pending: withdraw the approval. Approved: give the days back and recompute
    attendance, unless the month is already locked."""
    from django.contrib.contenttypes.models import ContentType

    req = LeaveRequest.objects.select_for_update().get(pk=req.pk)
    if req.status == LeaveRequest.Status.PENDING:
        approval = ApprovalRequest.objects.filter(
            content_type=ContentType.objects.get_for_model(req),
            object_id=req.pk,
            status="pending",
        ).first()
        if approval:
            approval.status = ApprovalRequest.Status.CANCELLED
            approval.current_approver_ids = []
            approval.decided_at = timezone.now()
            approval.save()
    elif req.status == LeaveRequest.Status.APPROVED:
        attendance.assert_unlocked(req.company_id, req.from_date, req.to_date)
        year = leave_year_of(req.employee.company, req.from_date)
        balance = balance_for(req.employee, req.leave_type, year)
        if LeaveLedger.objects.filter(balance=balance, reference=f"leave:{req.public_id}").exists():
            post(
                balance,
                LeaveLedger.Kind.CANCELLED,
                req.days,
                attendance.today(),
                f"cancel:{req.public_id}",
            )
    else:
        raise ValidationError("Only pending or approved requests can be cancelled.")
    before = audit.snapshot(req)
    req.status = LeaveRequest.Status.CANCELLED
    req.save(update_fields=["status", "updated_at"])
    audit.record("cancel", req, before=before, after=audit.snapshot(req))
    attendance.process_employee_dates(req.employee, _dates(req))
    return req


def register_workflows() -> None:
    workflows.register(
        "leave",
        workflows.Handler(
            on_approved=_approved,  # type: ignore[arg-type]
            on_rejected=_rejected,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager")
            ],
        ),
    )


# ----------------------------------------------------------------------------- balances
@transaction.atomic
def adjust(
    employee: Employee, leave_type: LeaveType, year: int, days: Decimal, remarks: str
) -> LeaveLedger:
    if not remarks.strip():
        raise ValidationError({"remarks": "Give a reason for the adjustment."})
    balance = balance_for(employee, leave_type, year)
    entry = post(
        balance,
        LeaveLedger.Kind.ADJUSTMENT,
        days,
        attendance.today(),
        f"adjust:{uuid.uuid4().hex}",
        remarks,
    )
    if entry is None:
        raise ValidationError({"days": "Enter a non-zero number of days."})
    audit.record("adjust", balance, after={"days": str(days), "remarks": remarks})
    return entry


def set_opening(
    employee: Employee, leave_type: LeaveType, year: int, days: Decimal, reference: str = "opening"
) -> LeaveLedger:
    balance = balance_for(employee, leave_type, year)
    if LeaveLedger.objects.filter(
        balance=balance, kind__in=[LeaveLedger.Kind.OPENING, LeaveLedger.Kind.CARRY_FORWARD]
    ).exists():
        raise ValidationError("An opening balance already exists; use an adjustment instead.")
    start, _ = year_bounds(employee.company, year)
    entry = post(balance, LeaveLedger.Kind.OPENING, days, start, reference, "opening balance")
    if entry is None:
        raise ValidationError("Opening balance must not be zero.")
    audit.record("opening", balance, after={"days": str(days)})
    return entry


def _eligible(policy: LeavePolicy, employee: Employee) -> bool:
    if policy.gender != "any" and employee.gender != policy.gender:
        return False
    return not policy.employment_types or employee.employment_type in policy.employment_types


@transaction.atomic
def run_accruals(
    company: Company,
    year: int,
    month: int,
    frequencies: tuple[str, ...] = ("monthly", "quarterly", "yearly"),
) -> int:
    """Credit accruals for periods ending in (year, month) — monthly and quarterly — and
    yearly grants for a leave year starting in (year, month). Safe to run again."""
    m_start, m_end = engine.month_bounds(year, month)
    start_month = company.leave_year_start_month
    credited = 0
    for leave_type in LeaveType.objects.filter(company=company, is_active=True):
        policy = (
            LeavePolicy.objects.filter(leave_type=leave_type, effective_from__lte=m_end)
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=m_end))
            .first()
        )
        if policy is None or policy.balance_mode != LeavePolicy.BalanceMode.ACCRUAL:
            continue
        freq = policy.accrual_frequency
        if freq not in frequencies:
            continue
        if freq == "monthly":
            p_start, p_end = m_start, m_end
        elif freq == "quarterly" and (month - start_month) % 3 == 2:
            q_year, q_month = (year, month - 2) if month > 2 else (year - 1, month + 10)
            p_start, p_end = engine.month_bounds(q_year, q_month)[0], m_end
        elif freq == "yearly" and month == start_month:
            p_start, p_end = engine.leave_year_bounds(year, start_month)
        else:
            continue
        rule = engine.AccrualPolicy(freq, policy.accrual_amount, policy.prorate_first_period)
        reference = f"accrual:{freq}:{p_start:%Y-%m}"
        leave_year = engine.leave_year_of(p_start if freq == "yearly" else p_end, start_month)
        for employee in attendance.employed_between(company, p_start, p_end):
            if not _eligible(policy, employee):
                continue
            credit = engine.accrual_credit(
                rule, p_start, p_end, employee.date_of_joining, employee.date_of_leaving
            )
            balance = balance_for(employee, leave_type, leave_year)
            if policy.max_balance is not None:
                credit = min(credit, max(policy.max_balance - balance.closing, ZERO))
            if post(
                balance,
                LeaveLedger.Kind.ACCRUAL,
                credit,
                p_end,
                reference,
                f"{freq} accrual {p_start:%b %Y}",
            ):
                credited += 1
    audit.record(
        "run_accruals", company, after={"month": f"{year}-{month:02d}", "credited": credited}
    )
    return credited


@transaction.atomic
def run_year_end(company: Company, leave_year: int) -> dict[str, int]:
    """Carry forward / encash / lapse each balance of `leave_year` into the next year."""
    _, y_end = year_bounds(company, leave_year)
    if y_end >= attendance.today():
        raise ValidationError("The leave year has not ended yet.")
    counts = {"carried": 0, "encashed": 0, "lapsed": 0}
    for balance in LeaveBalance.objects.filter(
        company=company, leave_year=leave_year
    ).select_related("leave_type", "employee"):
        try:
            policy = policy_for(balance.leave_type, y_end)
        except ValidationError:
            continue
        if policy.balance_mode != LeavePolicy.BalanceMode.ACCRUAL:
            continue
        split = engine.year_end_split(balance.closing, policy.carry_forward_cap, policy.encash_cap)
        if post(
            balance,
            LeaveLedger.Kind.ENCASHED,
            -split.encash,
            y_end,
            f"yearend:{leave_year}:encash",
            "year-end encashment",
        ):
            counts["encashed"] += 1
        if post(
            balance,
            LeaveLedger.Kind.LAPSED,
            -split.lapse,
            y_end,
            f"yearend:{leave_year}:lapse",
            "year-end lapse",
        ):
            counts["lapsed"] += 1
        employee = balance.employee
        if employee.date_of_leaving and employee.date_of_leaving <= y_end:
            continue
        nxt = balance_for(employee, balance.leave_type, leave_year + 1)
        if post(
            nxt,
            LeaveLedger.Kind.CARRY_FORWARD,
            split.carry_forward,
            y_end + dt.timedelta(days=1),
            f"carry:{leave_year}",
            f"carried from {leave_year}",
        ):
            counts["carried"] += 1
    audit.record("run_year_end", company, after={"leave_year": leave_year, **counts})
    return counts


def ensure_defaults(company: Company) -> None:
    """A Loss of Pay type always exists so unpaid absence can be requested."""
    lop, created = LeaveType.objects.get_or_create(
        company=company,
        code="LOP",
        defaults={
            "tenant_id": company.tenant_id,
            "name": "Leave without pay",
            "is_paid": False,
            "color": "#94a3b8",
        },
    )
    if created:
        LeavePolicy.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            leave_type=lop,
            effective_from=dt.date(2000, 1, 1),
            balance_mode=LeavePolicy.BalanceMode.UNLIMITED,
            accrual_frequency=LeavePolicy.Frequency.NONE,
        )


def summary(employee: Employee, year: int) -> list[dict[str, Any]]:
    """Balances for ESS: every active type the employee is eligible for."""
    y_start, y_end = year_bounds(employee.company, year)
    rows = []
    balances = {
        b.leave_type_id: b for b in LeaveBalance.objects.filter(employee=employee, leave_year=year)
    }
    for leave_type in LeaveType.objects.filter(company_id=employee.company_id, is_active=True):
        try:
            policy = policy_for(leave_type, min(max(attendance.today(), y_start), y_end))
        except ValidationError:
            continue
        if not _eligible(policy, employee):
            continue
        b = balances.get(leave_type.pk)
        pending = requested_days(employee.pk, leave_type.pk, y_start, y_end, ["pending"])
        tracked = policy.balance_mode == LeavePolicy.BalanceMode.ACCRUAL
        rows.append(
            {
                "leave_type": leave_type,
                "balance_tracked": tracked,
                "opening": b.opening if b else ZERO,
                "accrued": b.accrued if b else ZERO,
                "adjusted": b.adjusted if b else ZERO,
                "availed": b.availed if b else ZERO,
                "encashed": b.encashed if b else ZERO,
                "lapsed": b.lapsed if b else ZERO,
                "closing": b.closing if b else ZERO,
                "pending": pending,
                "available": (b.closing if b else ZERO) - pending if tracked else None,
                "used": requested_days(employee.pk, leave_type.pk, y_start, y_end, ["approved"]),
            }
        )
    return rows
