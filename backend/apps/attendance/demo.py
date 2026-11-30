"""Phase 2 demo data: shifts, weekly offs, holidays, leave setup and ~3 months of attendance.

Called by `seed_demo`. Builds punches in bulk and lets the normal services compute days, so the
demo exercises the real rules. Holiday dates are illustrative: verify against the state's
official list before relying on them.
"""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.employees.models import Employee
from apps.leave import engine as leave_engine
from apps.leave import services as leave_services
from apps.leave.models import LeaveLedger, LeavePolicy, LeaveRequest, LeaveType
from apps.org.models import Branch, Company

from . import services
from .models import Holiday, HolidayCalendar, Punch, RegularizationRequest, Shift, WeeklyOffPolicy

NATIONAL_2026 = [
    ("2026-01-26", "Republic Day"),
    ("2026-03-04", "Holi"),
    ("2026-04-03", "Good Friday"),
    ("2026-08-15", "Independence Day"),
    ("2026-10-02", "Gandhi Jayanti"),
    ("2026-10-20", "Dussehra"),
    ("2026-11-09", "Diwali (observed)"),
    ("2026-12-25", "Christmas"),
]
STATE_2026 = {
    "OD": [
        ("2026-04-01", "Utkal Divas"),
        ("2026-06-15", "Raja Parba"),
        ("2026-10-19", "Maha Navami"),
    ],
    "MH": [("2026-05-01", "Maharashtra Day"), ("2026-09-14", "Ganesh Chaturthi")],
    "KA": [("2026-03-19", "Ugadi"), ("2026-11-02", "Kannada Rajyotsava (observed)")],
}

LEAVE_TYPES: list[tuple[str, str, bool, bool, str, dict[str, Any]]] = [
    # code, name, paid, encashable, colour, policy
    (
        "CL",
        "Casual leave",
        True,
        False,
        "#0ea5e9",
        {
            "accrual_amount": Decimal("1"),
            "carry_forward_cap": Decimal("0"),
            "max_days_per_request": Decimal("3"),
        },
    ),
    (
        "SL",
        "Sick leave",
        True,
        False,
        "#f97316",
        {"accrual_amount": Decimal("1"), "carry_forward_cap": Decimal("30")},
    ),
    (
        "EL",
        "Earned leave",
        True,
        True,
        "#22c55e",
        {
            "accrual_amount": Decimal("1.25"),
            "carry_forward_cap": Decimal("45"),
            "encash_cap": Decimal("15"),
            "sandwich_rule": True,
            "notice_days": 7,
            "allowed_in_probation": False,
            "max_balance": Decimal("60"),
        },
    ),
    (
        "ML",
        "Maternity leave",
        True,
        False,
        "#ec4899",
        {
            "balance_mode": "unlimited",
            "accrual_frequency": "none",
            "gender": "female",
            "max_days_per_request": Decimal("182"),
            "max_days_per_year": Decimal("182"),
            "min_days_per_request": Decimal("1"),
        },
    ),
]


def _setup(company: Company) -> None:
    tenant_id = company.tenant_id
    services.ensure_defaults(company)
    leave_services.ensure_defaults(company)
    if company.employee_code_prefix == "KTS":
        WeeklyOffPolicy.objects.filter(company=company, is_default=True).update(is_default=False)
        WeeklyOffPolicy.objects.create(
            tenant_id=tenant_id,
            company=company,
            name="Sundays + 2nd/4th Saturdays",
            rules=[{"weekday": 6, "weeks": "all"}, {"weekday": 5, "weeks": [2, 4]}],
            is_default=True,
        )
        Shift.objects.filter(company=company, is_default=True).update(late_marks_per_half_day=3)
    else:
        Shift.objects.create(
            tenant_id=tenant_id,
            company=company,
            code="NGT",
            name="Night",
            start_time=dt.time(22),
            end_time=dt.time(6),
            break_minutes=30,
            grace_in_minutes=10,
            half_day_min_minutes=240,
            full_day_min_minutes=420,
            ot_eligible=True,
            ot_after_minutes=30,
        )
        Shift.objects.filter(company=company, is_default=True).update(ot_eligible=True)
    national = HolidayCalendar.objects.create(
        tenant_id=tenant_id, company=company, name="National", year=2026
    )
    Holiday.objects.bulk_create(
        [
            Holiday(calendar=national, date=dt.date.fromisoformat(d), name=n)
            for d, n in NATIONAL_2026
        ]
    )
    for branch in Branch.objects.filter(company=company):
        rows = STATE_2026.get(branch.state_id, [])
        if rows:
            cal = HolidayCalendar.objects.create(
                tenant_id=tenant_id, company=company, name=f"{branch.name} (state)", year=2026
            )
            cal.branches.set([branch])
            Holiday.objects.bulk_create(
                [Holiday(calendar=cal, date=dt.date.fromisoformat(d), name=n) for d, n in rows]
            )
    for code, name, paid, encash, color, policy in LEAVE_TYPES:
        lt = LeaveType.objects.create(
            tenant_id=tenant_id,
            company=company,
            code=code,
            name=name,
            is_paid=paid,
            is_encashable=encash,
            color=color,
        )
        LeavePolicy.objects.create(
            tenant_id=tenant_id,
            company=company,
            leave_type=lt,
            effective_from=dt.date(2025, 1, 1),
            **policy,
        )


def _approve_leave(
    employee: Employee, lt: LeaveType, start: dt.date, end: dt.date, reason: str
) -> None:
    """Historic approved leave (bypasses notice/backdating rules that apply to new requests)."""
    non_working = leave_services._non_working_days(employee, start, end)
    policy = leave_services.policy_for(lt, start)
    breakdown = leave_engine.count_leave_days(
        start, end, "full", "full", non_working, policy.sandwich_rule
    )
    if not breakdown:
        return
    days = sum((d for _, d in breakdown), Decimal("0"))
    req = LeaveRequest.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        leave_type=lt,
        from_date=start,
        to_date=end,
        days=days,
        reason=reason,
        status="approved",
        day_breakdown=[{"date": d.isoformat(), "days": str(f)} for d, f in breakdown],
        decided_at=timezone.now(),
    )
    if policy.balance_mode == "accrual":
        balance = leave_services.balance_for(
            employee, lt, leave_services.leave_year_of(employee.company, start)
        )
        leave_services.post(
            balance, LeaveLedger.Kind.AVAILED, -days, start, f"leave:{req.public_id}"
        )


def seed_company(
    company: Company, rng: random.Random, start: dt.date, open_months: int = 0
) -> dict[str, int]:
    if LeaveType.objects.filter(company=company, code="EL").exists():
        return {}
    _setup(company)
    yesterday = timezone.localdate() - dt.timedelta(days=1)
    employees = list(Employee.objects.filter(company=company).select_related("user"))
    if company.employee_code_prefix != "KTS":
        night = Shift.objects.get(company=company, code="NGT")
        policy = WeeklyOffPolicy.objects.get(company=company, is_default=True)
        operators = [
            e for e in employees if e.reporting_manager_id and e.direct_reports.count() == 0
        ][:10]
        services.assign_shift(operators, night, policy, start)

    # Accruals for the leave year so far (opening of the year = 2 days carried, for realism).
    types = {t.code: t for t in LeaveType.objects.filter(company=company)}
    for e in employees:
        for code in ("EL", "SL"):
            opening = Decimal(rng.choice(["0", "2", "4.5"]))
            if opening:
                leave_services.set_opening(e, types[code], 2026, opening, "opening:demo")
    for month in range(1, yesterday.month):
        leave_services.run_accruals(company, 2026, month)

    ctx = services.load_context(company, start, yesterday)
    tz = timezone.get_current_timezone()
    punches: list[Punch] = []
    leave_days: set[tuple[int, dt.date]] = set()
    for e in employees:
        if rng.random() < 0.7:  # some approved leave in the window
            day = start + dt.timedelta(days=rng.randint(0, (yesterday - start).days - 3))
            code = rng.choice(["CL", "SL", "EL"])
            length = 1 if code != "EL" else rng.randint(2, 4)
            end = min(day + dt.timedelta(days=length - 1), yesterday)
            _approve_leave(
                e, types[code], day, end, rng.choice(["Family function", "Unwell", "Travel"])
            )
            for d in services.daterange(day, end):
                leave_days.add((e.pk, d))
        emp = next((x for x in ctx.employees if x.pk == e.pk), None)
        if emp is None:
            continue
        for day in services.daterange(max(start, e.date_of_joining), yesterday):
            shift, policy = ctx.rules_for(emp, day)
            from . import engine

            if (
                (e.pk, day) in leave_days
                or ctx.holiday(emp, day)
                or engine.is_weekly_off(day, policy.rules)
            ):
                continue
            roll = rng.random()
            if roll < 0.03:
                continue  # absent
            begin = dt.datetime.combine(day, shift.start_time, tz)
            late = rng.random() < 0.15
            first = begin + dt.timedelta(
                minutes=rng.randint(16, 55) if late else rng.randint(-20, 12)
            )
            punches.append(
                Punch(
                    tenant_id=company.tenant_id,
                    company_id=company.pk,
                    employee_id=e.pk,
                    punched_at=first,
                    direction="in",
                    source="device",
                )
            )
            if roll < 0.05:
                continue  # forgot to punch out
            hours = rng.uniform(4.2, 5.5) if roll < 0.08 else rng.uniform(9.0, 10.3)
            punches.append(
                Punch(
                    tenant_id=company.tenant_id,
                    company_id=company.pk,
                    employee_id=e.pk,
                    punched_at=first + dt.timedelta(hours=hours),
                    direction="out",
                    source="device",
                )
            )
    Punch.objects.bulk_create(punches, batch_size=5000, ignore_conflicts=True)
    services.process_range(company, start, yesterday)

    # Lock completed months before the current one (minus `open_months`, which end-to-end tests
    # leave open so they can lock and run payroll for a finished month themselves).
    cutoff = timezone.localdate().replace(day=1)
    for _ in range(open_months):
        cutoff = (cutoff - dt.timedelta(days=1)).replace(day=1)
    locked = 0
    month_start = start
    while True:
        m_end = leave_engine.month_bounds(month_start.year, month_start.month)[1]
        if m_end >= cutoff:
            break
        services.lock_period(company, month_start.year, month_start.month, force=True)
        locked += 1
        month_start = m_end + dt.timedelta(days=1)

    # Open items for managers to try: pending leave and regularisation requests.
    pending = 0
    for e in [x for x in employees if x.reporting_manager_id and x.user_id][:12]:
        if e.user is None:
            continue
        future = timezone.localdate() + dt.timedelta(days=rng.randint(9, 30))
        try:
            leave_services.apply(e, e.user, types["CL"], future, future, reason="Personal work")
            pending += 1
        except ValidationError:
            pass  # demo data: skip employees the policy does not allow
        missed = (
            services.AttendanceDay.objects.filter(
                employee=e,
                remarks="missing punch",
                work_date__gte=timezone.localdate().replace(day=1),
            )
            .order_by("work_date")
            .first()
        )
        if missed and not RegularizationRequest.objects.filter(employee=e).exists():
            services.request_regularization(
                e, e.user, missed.work_date, dt.time(9, 30), dt.time(18, 35), "Forgot to punch out"
            )
    return {"punches": len(punches), "locked_months": locked, "pending_leave": pending}
