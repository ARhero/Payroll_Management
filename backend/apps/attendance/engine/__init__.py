"""Pure attendance calculations: one day from punches and rules, and a month summary.

No Django imports (enforced by import-linter). Times are timezone-aware datetimes; the caller
passes the company time zone name.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo

ZERO = Decimal("0")
HALF = Decimal("0.5")
ONE = Decimal("1")

# A day's punches are those within [scheduled start - 6h, scheduled start + 18h): a fixed
# 24-hour window per work date, so night shifts that cross midnight stay on one work date.
WINDOW_BEFORE = dt.timedelta(hours=6)
WINDOW_LENGTH = dt.timedelta(hours=24)

PRESENT, ABSENT, HALF_DAY = "P", "A", "HD"
WEEKLY_OFF, HOLIDAY, LEAVE, UNPAID_LEAVE, NOT_EMPLOYED = "WO", "H", "L", "LOP", "NA"


@dataclass(frozen=True)
class ShiftRule:
    start: dt.time
    end: dt.time
    break_minutes: int = 0
    grace_in_minutes: int = 0
    grace_out_minutes: int = 0
    half_day_min_minutes: int = 240
    full_day_min_minutes: int = 480
    ot_eligible: bool = False
    ot_after_minutes: int = 0

    @property
    def crosses_midnight(self) -> bool:
        return self.end <= self.start

    def scheduled(self, work_date: dt.date, tz: ZoneInfo) -> tuple[dt.datetime, dt.datetime]:
        start = dt.datetime.combine(work_date, self.start, tz)
        end_date = work_date + dt.timedelta(days=1) if self.crosses_midnight else work_date
        return start, dt.datetime.combine(end_date, self.end, tz)

    def scheduled_minutes(self) -> int:
        start, end = self.scheduled(dt.date(2000, 1, 3), ZoneInfo("UTC"))
        return int((end - start).total_seconds() // 60) - self.break_minutes


def punch_window(
    work_date: dt.date, shift: ShiftRule, tz_name: str
) -> tuple[dt.datetime, dt.datetime]:
    start, _ = shift.scheduled(work_date, ZoneInfo(tz_name))
    return start - WINDOW_BEFORE, start - WINDOW_BEFORE + WINDOW_LENGTH


@dataclass(frozen=True)
class LeaveOnDay:
    fraction: Decimal  # 0.5 or 1
    is_paid: bool
    leave_type_id: int


@dataclass(frozen=True)
class DayContext:
    work_date: dt.date
    employed: bool
    is_weekly_off: bool = False
    holiday_name: str | None = None
    leave: LeaveOnDay | None = None


@dataclass(frozen=True)
class DayResult:
    status: str
    first_in: dt.datetime | None = None
    last_out: dt.datetime | None = None
    worked_minutes: int = 0
    late_minutes: int = 0
    early_out_minutes: int = 0
    is_late: bool = False
    ot_minutes: int = 0
    paid_days: Decimal = ZERO
    lop_days: Decimal = ZERO
    leave_days: Decimal = ZERO
    leave_type_id: int | None = None
    remarks: str = ""


def _minutes(delta: dt.timedelta) -> int:
    return max(0, int(delta.total_seconds() // 60))


def evaluate_day(
    ctx: DayContext, shift: ShiftRule, punches: Sequence[dt.datetime], tz_name: str
) -> DayResult:
    """Status and paid/LOP fractions for one employee-day.

    Precedence: not employed > holiday > weekly off > full-day leave > punches (with any
    half-day leave). Work on a holiday or weekly off counts as overtime when the shift allows.
    """
    if not ctx.employed:
        return DayResult(status=NOT_EMPLOYED)

    tz = ZoneInfo(tz_name)
    ordered = sorted(punches)
    first_in = ordered[0] if ordered else None
    last_out = ordered[-1] if len(ordered) >= 2 and ordered[-1] > ordered[0] else None
    span = _minutes(last_out - first_in) if first_in and last_out else 0
    # The break is only deducted from full-day spans, so a half-day worker who skips
    # lunch is not pushed below the half-day threshold (D-026).
    worked = span - shift.break_minutes if span >= shift.full_day_min_minutes else span

    if ctx.holiday_name or ctx.is_weekly_off:
        ot = worked if shift.ot_eligible else 0
        return DayResult(
            status=HOLIDAY if ctx.holiday_name else WEEKLY_OFF,
            paid_days=ONE,
            ot_minutes=ot,
            remarks=ctx.holiday_name or "",
            first_in=first_in,
            last_out=last_out,
            worked_minutes=worked,
        )

    leave = ctx.leave
    if leave is not None and leave.fraction >= ONE:
        return DayResult(
            status=LEAVE if leave.is_paid else UNPAID_LEAVE,
            paid_days=ONE if leave.is_paid else ZERO,
            lop_days=ZERO if leave.is_paid else ONE,
            leave_days=ONE,
            leave_type_id=leave.leave_type_id,
            first_in=first_in,
            last_out=last_out,
            worked_minutes=worked,
        )

    if worked >= shift.full_day_min_minutes:
        credit = ONE
    elif worked >= shift.half_day_min_minutes:
        credit = HALF
    else:
        credit = ZERO
    leave_fraction = leave.fraction if leave else ZERO
    present = min(credit, ONE - leave_fraction)
    paid_leave = leave_fraction if leave and leave.is_paid else ZERO
    paid = present + paid_leave
    lop = ONE - paid

    start, end = shift.scheduled(ctx.work_date, tz)
    late = 0
    early = 0
    if first_in and present > 0:
        late_by = _minutes(first_in - start)
        late = late_by if late_by > shift.grace_in_minutes else 0
    if last_out and present > 0:
        early_by = _minutes(end - last_out)
        early = early_by if early_by > shift.grace_out_minutes else 0
    ot = 0
    if shift.ot_eligible and present == ONE:
        extra = worked - shift.scheduled_minutes()
        ot = extra if extra >= shift.ot_after_minutes and extra > 0 else 0

    if leave is not None:
        status = LEAVE if leave.is_paid else UNPAID_LEAVE
    elif present == ONE:
        status = PRESENT
    elif present == HALF:
        status = HALF_DAY
    else:
        status = ABSENT
    remarks = "missing punch" if first_in and not last_out else ""
    return DayResult(
        status=status,
        late_minutes=late,
        early_out_minutes=early,
        is_late=late > 0,
        ot_minutes=ot,
        paid_days=paid,
        lop_days=lop,
        leave_days=leave_fraction,
        leave_type_id=leave.leave_type_id if leave else None,
        remarks=remarks,
        first_in=first_in,
        last_out=last_out,
        worked_minutes=worked,
    )


@dataclass(frozen=True)
class MonthSummary:
    days_in_period: int
    employed_days: int
    present_days: Decimal
    weekly_offs: int
    holidays: int
    paid_leave_days: Decimal
    unpaid_leave_days: Decimal
    absent_days: Decimal
    late_marks: int
    late_deduction_days: Decimal
    lop_days: Decimal
    paid_days: Decimal
    ot_minutes: int


def summarize_month(
    days: Iterable[DayResult], days_in_period: int, late_marks_per_half_day: int
) -> MonthSummary:
    """Totals for payroll. Every N late marks deduct half a day (moved from paid to LOP),
    never more than the days actually present."""
    rows = list(days)
    employed = [d for d in rows if d.status != NOT_EMPLOYED]
    present = sum(
        (
            d.paid_days - (d.leave_days if d.status == LEAVE else ZERO)
            for d in employed
            if d.status not in (WEEKLY_OFF, HOLIDAY)
        ),
        ZERO,
    )
    paid_leave = sum((d.leave_days for d in employed if d.status == LEAVE), ZERO)
    unpaid_leave = sum((d.leave_days for d in employed if d.status == UNPAID_LEAVE), ZERO)
    lop = sum((d.lop_days for d in employed), ZERO)
    paid = sum((d.paid_days for d in employed), ZERO)
    late_marks = sum(1 for d in employed if d.is_late)
    deduction = ZERO
    if late_marks_per_half_day > 0:
        deduction = HALF * (late_marks // late_marks_per_half_day)
        deduction = min(deduction, max(present, ZERO))
    return MonthSummary(
        days_in_period=days_in_period,
        employed_days=len(employed),
        present_days=present,
        weekly_offs=sum(1 for d in employed if d.status == WEEKLY_OFF),
        holidays=sum(1 for d in employed if d.status == HOLIDAY),
        paid_leave_days=paid_leave,
        unpaid_leave_days=unpaid_leave,
        absent_days=lop - unpaid_leave,
        late_marks=late_marks,
        late_deduction_days=deduction,
        lop_days=lop + deduction,
        paid_days=paid - deduction,
        ot_minutes=sum(d.ot_minutes for d in employed),
    )


def is_weekly_off(day: dt.date, rules: Sequence[dict[str, object]]) -> bool:
    """rules: [{"weekday": 6, "weeks": "all"}, {"weekday": 5, "weeks": [2, 4]}]"""
    nth = (day.day - 1) // 7 + 1
    for rule in rules:
        if rule.get("weekday") != day.weekday():
            continue
        weeks = rule.get("weeks", "all")
        if weeks == "all" or (isinstance(weeks, list) and nth in weeks):
            return True
    return False
