"""Attendance use cases. Day status is computed by `apps.attendance.engine` from punches,
shift rules, holidays, weekly offs, approved leave and approved regularisations, in bulk."""

from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import secrets
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core import audit, context, workflows
from apps.core.models import ApprovalRequest, ApproverType, User
from apps.employees.models import Employee
from apps.org.models import Company

from . import engine
from .models import (
    AttendanceDay,
    AttendanceDevice,
    AttendancePeriod,
    AttendanceSummary,
    DayStatus,
    Holiday,
    Punch,
    RegularizationRequest,
    Shift,
    ShiftAssignment,
    WeeklyOffPolicy,
)

TZ = settings.TIME_ZONE
UPDATE_FIELDS = [
    "shift",
    "status",
    "first_in",
    "last_out",
    "worked_minutes",
    "late_minutes",
    "early_out_minutes",
    "is_late",
    "ot_minutes",
    "paid_days",
    "lop_days",
    "leave_days",
    "leave_type",
    "holiday_name",
    "source",
    "remarks",
    "updated_at",
]


def today() -> dt.date:
    return timezone.localdate()


def daterange(start: dt.date, end: dt.date) -> Iterable[dt.date]:
    for i in range((end - start).days + 1):
        yield start + dt.timedelta(days=i)


def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    from apps.leave.engine import month_bounds as mb

    return mb(year, month)


# ----------------------------------------------------------------------------- defaults
def ensure_defaults(company: Company) -> tuple[Shift, WeeklyOffPolicy]:
    """Every company needs a default shift and weekly-off policy; create sensible ones."""
    shift = Shift.objects.filter(company=company, is_default=True).first()
    if shift is None:
        shift = Shift.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            code="GEN",
            name="General",
            start_time=dt.time(9, 30),
            end_time=dt.time(18, 30),
            break_minutes=60,
            grace_in_minutes=15,
            half_day_min_minutes=240,
            full_day_min_minutes=420,
            is_default=True,
        )
    policy = WeeklyOffPolicy.objects.filter(company=company, is_default=True).first()
    if policy is None:
        policy = WeeklyOffPolicy.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            name="Sundays",
            rules=[{"weekday": 6, "weeks": "all"}],
            is_default=True,
        )
    return shift, policy


def shift_rule(shift: Shift) -> engine.ShiftRule:
    return engine.ShiftRule(
        start=shift.start_time,
        end=shift.end_time,
        break_minutes=shift.break_minutes,
        grace_in_minutes=shift.grace_in_minutes,
        grace_out_minutes=shift.grace_out_minutes,
        half_day_min_minutes=shift.half_day_min_minutes,
        full_day_min_minutes=shift.full_day_min_minutes,
        ot_eligible=shift.ot_eligible,
        ot_after_minutes=shift.ot_after_minutes,
    )


# ----------------------------------------------------------------------------- context
@dataclass
class Context:
    """Everything needed to evaluate a date range for a set of employees, loaded in bulk."""

    company: Company
    start: dt.date
    end: dt.date
    employees: list[Employee]
    default_shift: Shift
    default_policy: WeeklyOffPolicy
    shifts: dict[int, Shift] = field(default_factory=dict)
    policies: dict[int, WeeklyOffPolicy] = field(default_factory=dict)
    assignments: dict[int, list[ShiftAssignment]] = field(default_factory=dict)
    holidays_all: dict[dt.date, str] = field(default_factory=dict)
    holidays_branch: dict[int, dict[dt.date, str]] = field(default_factory=dict)
    leaves: dict[tuple[int, dt.date], engine.LeaveOnDay] = field(default_factory=dict)
    punches: dict[int, list[dt.datetime]] = field(default_factory=dict)
    regularized: dict[tuple[int, dt.date], tuple[dt.datetime, dt.datetime]] = field(
        default_factory=dict
    )
    existing: dict[tuple[int, dt.date], tuple[bool, str]] = field(default_factory=dict)

    def rules_for(self, employee: Employee, day: dt.date) -> tuple[Shift, WeeklyOffPolicy]:
        for a in self.assignments.get(employee.pk, []):
            if a.effective_from <= day and (a.effective_to is None or day <= a.effective_to):
                return self.shifts[a.shift_id], self.policies[a.weekly_off_policy_id]
        return self.default_shift, self.default_policy

    def holiday(self, employee: Employee, day: dt.date) -> str | None:
        branch = self.holidays_branch.get(employee.branch_id, {})
        return branch.get(day) or self.holidays_all.get(day)

    def punches_between(
        self, employee_id: int, lo: dt.datetime, hi: dt.datetime
    ) -> list[dt.datetime]:
        times = self.punches.get(employee_id, [])
        return times[bisect.bisect_left(times, lo) : bisect.bisect_left(times, hi)]


def employed_between(company: Company, start: dt.date, end: dt.date) -> Any:
    return Employee.objects.filter(company=company, date_of_joining__lte=end).filter(
        Q(date_of_leaving__isnull=True) | Q(date_of_leaving__gte=start)
    )


def load_context(
    company: Company, start: dt.date, end: dt.date, employee_ids: Iterable[int] | None = None
) -> Context:
    from apps.leave.selectors import approved_leave_days

    default_shift, default_policy = ensure_defaults(company)
    employees_qs = employed_between(company, start, end)
    if employee_ids is not None:
        employees_qs = employees_qs.filter(pk__in=list(employee_ids))
    employees = list(
        employees_qs.only(
            "id",
            "tenant_id",
            "company_id",
            "branch_id",
            "date_of_joining",
            "date_of_leaving",
        )
    )
    ids = [e.pk for e in employees]
    ctx = Context(company, start, end, employees, default_shift, default_policy)
    ctx.shifts = {s.pk: s for s in Shift.objects.filter(company=company)}
    ctx.policies = {p.pk: p for p in WeeklyOffPolicy.objects.filter(company=company)}
    for a in ShiftAssignment.objects.filter(employee_id__in=ids, effective_from__lte=end).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=start)
    ):
        ctx.assignments.setdefault(a.employee_id, []).append(a)
    for h in Holiday.objects.filter(
        calendar__company=company, date__range=(start, end), is_optional=False
    ).prefetch_related("calendar__branches"):
        branches = list(h.calendar.branches.all())
        if not branches:
            ctx.holidays_all[h.date] = h.name
        for b in branches:
            ctx.holidays_branch.setdefault(b.pk, {})[h.date] = h.name
    ctx.leaves = approved_leave_days(ids, start, end)
    lo = timezone.make_aware(dt.datetime.combine(start - dt.timedelta(days=1), dt.time()))
    hi = timezone.make_aware(dt.datetime.combine(end + dt.timedelta(days=2), dt.time()))
    for emp_id, at in Punch.objects.filter(
        employee_id__in=ids, punched_at__gte=lo, punched_at__lt=hi
    ).values_list("employee_id", "punched_at"):
        ctx.punches.setdefault(emp_id, []).append(at)
    for times in ctx.punches.values():
        times.sort()
    # Oldest first, so the latest approved times for a day (e.g. an HR correction) win.
    for r in RegularizationRequest.objects.filter(
        employee_id__in=ids, work_date__range=(start, end), status="approved"
    ).order_by("pk"):
        ctx.regularized[(r.employee_id, r.work_date)] = (r.requested_in, r.requested_out)
    for emp_id, day, locked, source in AttendanceDay.objects.filter(
        employee_id__in=ids, work_date__range=(start, end)
    ).values_list("employee_id", "work_date", "is_locked", "source"):
        ctx.existing[(emp_id, day)] = (locked, source)
    return ctx


# ----------------------------------------------------------------------------- processing
def evaluate(
    ctx: Context, employee: Employee, day: dt.date
) -> tuple[Shift, engine.DayResult, bool]:
    shift, policy = ctx.rules_for(employee, day)
    rule = shift_rule(shift)
    employed = employee.date_of_joining <= day and (
        employee.date_of_leaving is None or day <= employee.date_of_leaving
    )
    regularized = ctx.regularized.get((employee.pk, day))
    if regularized:
        punches = list(regularized)
    else:
        lo, hi = engine.punch_window(day, rule, TZ)
        punches = ctx.punches_between(employee.pk, lo, hi)
    day_ctx = engine.DayContext(
        work_date=day,
        employed=employed,
        is_weekly_off=engine.is_weekly_off(day, policy.rules),
        holiday_name=ctx.holiday(employee, day),
        leave=ctx.leaves.get((employee.pk, day)),
    )
    return shift, engine.evaluate_day(day_ctx, rule, punches, TZ), bool(regularized)


def process_range(
    company: Company,
    start: dt.date,
    end: dt.date,
    employee_ids: Iterable[int] | None = None,
) -> int:
    """(Re)compute attendance days up to today. Locked and manually set days are kept."""
    end = min(end, today())
    if end < start:
        return 0
    ctx = load_context(company, start, end, employee_ids)
    rows: list[AttendanceDay] = []
    for employee in ctx.employees:
        for day in daterange(start, end):
            locked, source = ctx.existing.get((employee.pk, day), (False, ""))
            if locked or source in (AttendanceDay.Source.MANUAL, AttendanceDay.Source.IMPORT):
                continue
            shift, r, regularized = evaluate(ctx, employee, day)
            rows.append(
                AttendanceDay(
                    tenant_id=company.tenant_id,
                    company_id=company.pk,
                    employee_id=employee.pk,
                    work_date=day,
                    shift=shift,
                    status=r.status,
                    first_in=r.first_in,
                    last_out=r.last_out,
                    worked_minutes=r.worked_minutes,
                    late_minutes=r.late_minutes,
                    early_out_minutes=r.early_out_minutes,
                    is_late=r.is_late,
                    ot_minutes=r.ot_minutes,
                    paid_days=r.paid_days,
                    lop_days=r.lop_days,
                    leave_days=r.leave_days,
                    leave_type_id=r.leave_type_id,
                    holiday_name=r.remarks if r.status == "H" else "",
                    source=(
                        AttendanceDay.Source.REGULARIZED
                        if regularized
                        else AttendanceDay.Source.COMPUTED
                    ),
                    remarks=r.remarks if r.status != "H" else "",
                )
            )
    for i in range(0, len(rows), 2000):
        AttendanceDay.objects.bulk_create(
            rows[i : i + 2000],
            update_conflicts=True,
            unique_fields=["employee", "work_date"],
            update_fields=UPDATE_FIELDS,
        )
    return len(rows)


def process_employee_dates(employee: Employee, dates: Iterable[dt.date]) -> int:
    dates = sorted(set(dates))
    if not dates:
        return 0
    return process_range(employee.company, dates[0], dates[-1], [employee.pk])


# ----------------------------------------------------------------------------- locks
def locked_months(company_id: int, start: dt.date, end: dt.date) -> list[AttendancePeriod]:
    return list(
        AttendancePeriod.objects.filter(
            company_id=company_id, is_locked=True, period_start__lte=end, period_end__gte=start
        )
    )


def assert_unlocked(company_id: int, start: dt.date, end: dt.date) -> None:
    periods = locked_months(company_id, start, end)
    if periods:
        names = ", ".join(str(p) for p in periods)
        raise ValidationError(f"Attendance for {names} is locked.")


# ----------------------------------------------------------------------------- punches
@dataclass(frozen=True)
class PunchIn:
    employee: Employee
    at: dt.datetime
    direction: str = Punch.Direction.UNKNOWN
    source: str = Punch.Source.DEVICE
    device: AttendanceDevice | None = None


def record_punches(company: Company, entries: list[PunchIn]) -> int:
    """Store punches (duplicates ignored) and recompute the affected days."""
    objs = [
        Punch(
            tenant_id=company.tenant_id,
            company_id=company.pk,
            employee=e.employee,
            punched_at=e.at,
            direction=e.direction,
            source=e.source,
            device=e.device,
        )
        for e in entries
    ]
    ids = {e.employee.pk for e in entries}
    before = Punch.objects.filter(employee_id__in=ids).count()
    Punch.objects.bulk_create(objs, ignore_conflicts=True)
    stored = Punch.objects.filter(employee_id__in=ids).count() - before
    touched: dict[int, set[dt.date]] = defaultdict(set)
    by_id = {e.employee.pk: e.employee for e in entries}
    for e in entries:
        local = timezone.localtime(e.at).date()
        touched[e.employee.pk].update({local, local - dt.timedelta(days=1)})  # night shifts
    for emp_id, dates in touched.items():
        process_employee_dates(by_id[emp_id], dates)
    return stored


def punch_now(employee: Employee) -> Punch:
    now = timezone.now().replace(microsecond=0)
    record_punches(employee.company, [PunchIn(employee, now, source=Punch.Source.WEB)])
    punch = Punch.objects.get(employee=employee, punched_at=now, source=Punch.Source.WEB)
    audit.record("punch", punch, after={"at": now.isoformat(), "source": "web"})
    return punch


# ----------------------------------------------------------------------------- devices
def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def issue_device_key(device: AttendanceDevice) -> str:
    """Returns the plaintext key once; only its hash is stored."""
    key = "dev_" + secrets.token_urlsafe(32)
    device.key_prefix = key[4:12]
    device.key_hash = hash_key(key)
    device.save(update_fields=["key_prefix", "key_hash", "updated_at"])
    audit.record("issue_key", device)
    return key


def device_for_key(key: str) -> AttendanceDevice | None:
    if not key.startswith("dev_") or len(key) < 20:
        return None
    candidate = AttendanceDevice.all_tenants.filter(
        key_prefix=key[4:12], is_active=True
    ).select_related(
        "company"
    )  # device auth runs before tenant context exists
    for device in candidate:
        if secrets.compare_digest(device.key_hash, hash_key(key)):
            return device
    return None


def ingest_device_punches(device: AttendanceDevice, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """rows: [{"employee_code": "KTS0001", "timestamp": aware datetime, "direction": "in"}]"""
    codes = {r["employee_code"] for r in rows}
    employees = {
        e.employee_code: e
        for e in Employee.objects.filter(company=device.company, employee_code__in=codes)
    }
    unknown = sorted(codes - set(employees))
    entries = [
        PunchIn(
            employees[r["employee_code"]],
            r["timestamp"],
            r.get("direction") or "unknown",
            Punch.Source.DEVICE,
            device,
        )
        for r in rows
        if r["employee_code"] in employees
    ]
    stored = record_punches(device.company, entries)
    device.last_seen_at = timezone.now()
    device.save(update_fields=["last_seen_at"])
    return {"received": len(rows), "stored": stored, "unknown_employee_codes": unknown}


# ----------------------------------------------------------------------------- manual edits
MANUAL_FRACTIONS = {
    DayStatus.PRESENT: (Decimal("1"), Decimal("0")),
    DayStatus.ABSENT: (Decimal("0"), Decimal("1")),
    DayStatus.HALF_DAY: (Decimal("0.5"), Decimal("0.5")),
    DayStatus.WEEKLY_OFF: (Decimal("1"), Decimal("0")),
    DayStatus.HOLIDAY: (Decimal("1"), Decimal("0")),
}


@transaction.atomic
def set_day_manually(
    employee: Employee, work_date: dt.date, status: str, remarks: str, source: str = "manual"
) -> AttendanceDay:
    """HR override for one day. Leave is applied through leave requests, not here.
    `status="auto"` removes the override and recomputes the day."""
    assert_unlocked(employee.company_id, work_date, work_date)
    if work_date > today():
        raise ValidationError({"work_date": "Cannot set attendance for a future date."})
    existing = AttendanceDay.objects.filter(employee=employee, work_date=work_date).first()
    before = audit.snapshot(existing) if existing else None
    if status == "auto":
        if existing:
            existing.source = AttendanceDay.Source.COMPUTED
            existing.save(update_fields=["source", "updated_at"])
        process_employee_dates(employee, [work_date])
        day = AttendanceDay.objects.get(employee=employee, work_date=work_date)
        audit.record("update", day, before=before, after=audit.snapshot(day))
        return day
    if status not in MANUAL_FRACTIONS:
        raise ValidationError({"status": "Use P, A, HD, WO or H. Apply leave through a request."})
    if not remarks.strip():
        raise ValidationError({"remarks": "Give a reason for the manual change."})
    paid, lop = MANUAL_FRACTIONS[DayStatus(status)]
    day, _ = AttendanceDay.objects.update_or_create(
        employee=employee,
        work_date=work_date,
        defaults={
            "tenant_id": employee.tenant_id,
            "company_id": employee.company_id,
            "status": status,
            "paid_days": paid,
            "lop_days": lop,
            "leave_days": Decimal("0"),
            "leave_type": None,
            "source": source,
            "remarks": remarks[:300],
            "is_late": False,
            "late_minutes": 0,
        },
    )
    audit.record("update" if before else "create", day, before=before, after=audit.snapshot(day))
    return day


@transaction.atomic
def set_day_times(
    employee: Employee,
    work_date: dt.date,
    in_time: dt.time,
    out_time: dt.time,
    remarks: str,
) -> AttendanceDay:
    """HR enters in/out times for a day (forgot to punch, wrong punch). Stored as an approved
    regularisation, so the times replace that day's punches and the shift rules work out
    Present / Half day / late / overtime as usual (D-060)."""
    assert_unlocked(employee.company_id, work_date, work_date)
    if work_date > today():
        raise ValidationError({"work_date": "Cannot set attendance for a future date."})
    if work_date < employee.date_of_joining or (
        employee.date_of_leaving is not None and work_date > employee.date_of_leaving
    ):
        raise ValidationError({"work_date": "The employee was not employed on this date."})
    if not remarks.strip():
        raise ValidationError({"remarks": "Give a reason for the manual change."})
    requested_in = _aware(work_date, in_time)
    out_day = work_date + dt.timedelta(days=1) if out_time <= in_time else work_date
    requested_out = _aware(out_day, out_time)
    existing = AttendanceDay.objects.filter(employee=employee, work_date=work_date).first()
    before = audit.snapshot(existing) if existing else None
    req = RegularizationRequest.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        work_date=work_date,
        requested_in=requested_in,
        requested_out=requested_out,
        reason=remarks[:300],
        status=RegularizationRequest.Status.APPROVED,
    )
    audit.record("create", req, after=audit.snapshot(req))
    if existing and existing.source in (AttendanceDay.Source.MANUAL, AttendanceDay.Source.IMPORT):
        existing.source = AttendanceDay.Source.COMPUTED
        existing.save(update_fields=["source", "updated_at"])
    process_employee_dates(employee, [work_date])
    day = AttendanceDay.objects.get(employee=employee, work_date=work_date)
    audit.record("update" if before else "create", day, before=before, after=audit.snapshot(day))
    return day


BULK_MAX_DAYS = 31
BULK_MAX_CELLS = 5000
NON_WORKING = {
    DayStatus.WEEKLY_OFF,
    DayStatus.HOLIDAY,
    DayStatus.LEAVE,
    DayStatus.UNPAID_LEAVE,
    DayStatus.NOT_EMPLOYED,
}


@transaction.atomic
def set_days_bulk(
    company: Company,
    employees: list[Employee],
    start: dt.date,
    end: dt.date,
    status: str,
    remarks: str,
    only_working_days: bool = True,
) -> dict[str, int]:
    """Mark many employees and/or days at once (e.g. a site without punching, or a day the
    device was down). With `only_working_days`, weekly offs, holidays and leave days are
    left alone. All or nothing: any error rolls the whole batch back."""
    if end < start:
        raise ValidationError({"to": "The end date is before the start date."})
    if end > today():
        raise ValidationError({"to": "Cannot set attendance for a future date."})
    days = (end - start).days + 1
    if days > BULK_MAX_DAYS:
        raise ValidationError({"to": f"Mark at most {BULK_MAX_DAYS} days at a time."})
    if not employees:
        raise ValidationError({"employees": "Choose at least one employee."})
    if len(employees) * days > BULK_MAX_CELLS:
        raise ValidationError(
            {"employees": f"Too many cells at once (limit {BULK_MAX_CELLS}); narrow it down."}
        )
    if status != "auto" and status not in MANUAL_FRACTIONS:
        raise ValidationError({"status": "Use P, A, HD, WO, H or auto."})
    if status != "auto" and not remarks.strip():
        raise ValidationError({"remarks": "Give a reason for the manual change."})
    assert_unlocked(company.pk, start, end)
    # Make sure every day has a computed row, so offs, holidays and leave are known.
    process_range(company, start, end, [e.pk for e in employees])
    current = {
        (emp_id, day): day_status
        for emp_id, day, day_status in AttendanceDay.objects.filter(
            employee__in=employees, work_date__range=(start, end)
        ).values_list("employee_id", "work_date", "status")
    }
    updated = skipped = 0
    for employee in employees:
        for day in daterange(start, end):
            employed = employee.date_of_joining <= day and (
                employee.date_of_leaving is None or day <= employee.date_of_leaving
            )
            off = current.get((employee.pk, day)) in NON_WORKING
            if not employed or (only_working_days and status != "auto" and off):
                skipped += 1
                continue
            set_day_manually(employee, day, status, remarks)
            updated += 1
    return {"updated": updated, "skipped": skipped}


# ----------------------------------------------------------------------------- regularisation
def _aware(day: dt.date, at: dt.time) -> dt.datetime:
    return timezone.make_aware(dt.datetime.combine(day, at))


@transaction.atomic
def request_regularization(
    employee: Employee,
    user: User,
    work_date: dt.date,
    in_time: dt.time,
    out_time: dt.time,
    reason: str,
) -> RegularizationRequest:
    if work_date > today():
        raise ValidationError({"work_date": "Cannot regularise a future date."})
    window = settings.ATTENDANCE_REGULARIZATION_DAYS
    if (today() - work_date).days > window:
        raise ValidationError({"work_date": f"Only the last {window} days can be regularised."})
    if work_date < employee.date_of_joining:
        raise ValidationError({"work_date": "Before your date of joining."})
    assert_unlocked(employee.company_id, work_date, work_date)
    if RegularizationRequest.objects.filter(
        employee=employee, work_date=work_date, status="pending"
    ).exists():
        raise ValidationError({"work_date": "A request for this date is already pending."})
    if not reason.strip():
        raise ValidationError({"reason": "Give a reason."})
    requested_in = _aware(work_date, in_time)
    out_day = work_date + dt.timedelta(days=1) if out_time <= in_time else work_date
    requested_out = _aware(out_day, out_time)
    req = RegularizationRequest.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        work_date=work_date,
        requested_in=requested_in,
        requested_out=requested_out,
        reason=reason[:300],
    )
    audit.record("create", req, after=audit.snapshot(req))
    workflows.submit(
        req,
        module="attendance_regularization",
        company_id=employee.company_id,
        requester=user,
        requester_employee_id=employee.pk,
        title=f"Attendance regularisation for {work_date:%d-%m-%Y}",
    )
    return req


def _regularization_approved(req: RegularizationRequest, _: ApprovalRequest) -> None:
    assert_unlocked(req.company_id, req.work_date, req.work_date)
    req.status = RegularizationRequest.Status.APPROVED
    req.save(update_fields=["status", "updated_at"])
    AttendanceDay.objects.filter(
        employee_id=req.employee_id, work_date=req.work_date, source="manual"
    ).update(source=AttendanceDay.Source.COMPUTED)
    process_employee_dates(req.employee, [req.work_date])


def _regularization_rejected(req: RegularizationRequest, _: ApprovalRequest) -> None:
    req.status = RegularizationRequest.Status.REJECTED
    req.save(update_fields=["status", "updated_at"])


@transaction.atomic
def cancel_regularization(req: RegularizationRequest, user: User) -> RegularizationRequest:
    from django.contrib.contenttypes.models import ContentType

    if req.status != RegularizationRequest.Status.PENDING:
        raise ValidationError("Only pending requests can be cancelled.")
    approval = ApprovalRequest.objects.filter(
        content_type=ContentType.objects.get_for_model(req), object_id=req.pk, status="pending"
    ).first()
    if approval:
        workflows.cancel(approval, actor=user)
    req.status = RegularizationRequest.Status.CANCELLED
    req.save(update_fields=["status", "updated_at"])
    return req


def register_workflows() -> None:
    workflows.register(
        "attendance_regularization",
        workflows.Handler(
            on_approved=_regularization_approved,  # type: ignore[arg-type]
            on_rejected=_regularization_rejected,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager")
            ],
        ),
    )


# ----------------------------------------------------------------------------- shift assignment
@transaction.atomic
def assign_shift(
    employees: Iterable[Employee],
    shift: Shift,
    policy: WeeklyOffPolicy,
    effective_from: dt.date,
) -> int:
    """Close each employee's open assignment the day before and open a new one."""
    count = 0
    for employee in employees:
        if shift.company_id != employee.company_id or policy.company_id != employee.company_id:
            raise ValidationError("Shift, policy and employee must belong to the same company.")
        assert_unlocked(employee.company_id, effective_from, effective_from)
        later = ShiftAssignment.objects.filter(
            employee=employee, effective_from__gte=effective_from
        )
        later.delete()  # replaced by this assignment
        current = ShiftAssignment.objects.filter(
            employee=employee, effective_to__isnull=True
        ).first()
        if current is None:
            current = ShiftAssignment.objects.filter(
                employee=employee, effective_to__gte=effective_from
            ).first()
        if current:
            current.effective_to = effective_from - dt.timedelta(days=1)
            current.save(update_fields=["effective_to", "updated_at"])
        a = ShiftAssignment.objects.create(
            tenant_id=employee.tenant_id,
            company_id=employee.company_id,
            employee=employee,
            shift=shift,
            weekly_off_policy=policy,
            effective_from=effective_from,
        )
        audit.record("create", a, after=audit.snapshot(a))
        count += 1
    return count


# ----------------------------------------------------------------------------- period lock
def get_period(company: Company, year: int, month: int) -> AttendancePeriod:
    start, end = month_bounds(year, month)
    period, _ = AttendancePeriod.objects.get_or_create(
        company=company,
        period_start=start,
        defaults={"tenant_id": company.tenant_id, "period_end": end},
    )
    return period


def pending_in_period(company: Company, start: dt.date, end: dt.date) -> dict[str, int]:
    from apps.leave.models import LeaveRequest

    return {
        "leave_requests": LeaveRequest.objects.filter(
            company=company, status="pending", from_date__lte=end, to_date__gte=start
        ).count(),
        "regularizations": RegularizationRequest.objects.filter(
            company=company, status="pending", work_date__range=(start, end)
        ).count(),
    }


def _as_result(day: AttendanceDay) -> engine.DayResult:
    return engine.DayResult(
        status=day.status,
        is_late=day.is_late,
        ot_minutes=day.ot_minutes,
        paid_days=day.paid_days,
        lop_days=day.lop_days,
        leave_days=day.leave_days,
    )


@transaction.atomic
def lock_period(
    company: Company, year: int, month: int, *, force: bool = False
) -> AttendancePeriod:
    period = AttendancePeriod.objects.select_for_update().get(
        pk=get_period(company, year, month).pk
    )
    if period.is_locked:
        raise ValidationError("This month is already locked.")
    if period.period_end >= today():
        raise ValidationError("Only a month that has ended can be locked.")
    pending = pending_in_period(company, period.period_start, period.period_end)
    if any(pending.values()) and not force:
        raise ValidationError(
            f"{pending['leave_requests']} leave request(s) and {pending['regularizations']} "
            "regularisation(s) are still pending for this month. Decide them, or lock anyway."
        )
    process_range(company, period.period_start, period.period_end)
    ctx = load_context(company, period.period_end, period.period_end)
    days_by_employee: dict[int, list[AttendanceDay]] = defaultdict(list)
    for day in AttendanceDay.objects.filter(
        company=company, work_date__range=(period.period_start, period.period_end)
    ):
        days_by_employee[day.employee_id].append(day)
    days_in_period = (period.period_end - period.period_start).days + 1
    summaries = []
    employees = {e.pk: e for e in employed_between(company, period.period_start, period.period_end)}
    for emp_id, days in days_by_employee.items():
        employee = employees.get(emp_id)
        if employee is None:
            continue
        last_day = min(period.period_end, employee.date_of_leaving or period.period_end)
        shift, _ = ctx.rules_for(employee, last_day)
        s = engine.summarize_month(
            [_as_result(d) for d in days], days_in_period, shift.late_marks_per_half_day
        )
        summaries.append(
            AttendanceSummary(
                tenant_id=company.tenant_id,
                company_id=company.pk,
                period=period,
                employee_id=emp_id,
                days_in_period=s.days_in_period,
                employed_days=s.employed_days,
                present_days=s.present_days,
                weekly_offs=s.weekly_offs,
                holidays=s.holidays,
                paid_leave_days=s.paid_leave_days,
                unpaid_leave_days=s.unpaid_leave_days,
                absent_days=s.absent_days,
                late_marks=s.late_marks,
                late_deduction_days=s.late_deduction_days,
                lop_days=s.lop_days,
                paid_days=s.paid_days,
                ot_minutes=s.ot_minutes,
            )
        )
    AttendanceSummary.objects.bulk_create(summaries)
    AttendanceDay.objects.filter(
        company=company, work_date__range=(period.period_start, period.period_end)
    ).update(is_locked=True)
    period.is_locked = True
    period.locked_at = timezone.now()
    period.locked_by_id = context.get_meta().user_id
    period.save()
    audit.record(
        "lock",
        period,
        after={
            "month": f"{year}-{month:02d}",
            "employees": len(summaries),
            "forced": force,
            **pending,
        },
    )
    return period


@transaction.atomic
def unlock_period(period: AttendancePeriod, reason: str) -> AttendancePeriod:
    period = AttendancePeriod.objects.select_for_update().get(pk=period.pk)
    if not period.is_locked:
        raise ValidationError("This month is not locked.")
    if period.consumed_by_payroll:
        raise ValidationError("Payroll has used this month; correct it through payroll arrears.")
    if not reason.strip():
        raise ValidationError({"reason": "Give a reason for unlocking."})
    AttendanceDay.objects.filter(
        company_id=period.company_id, work_date__range=(period.period_start, period.period_end)
    ).update(is_locked=False)
    period.summaries.all().delete()
    period.is_locked = False
    period.locked_at = None
    period.locked_by = None
    period.save()
    audit.record("unlock", period, after={"reason": reason})
    return period
