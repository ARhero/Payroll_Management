import datetime as dt
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest

from apps.attendance import engine as e

pytestmark = pytest.mark.calc

TZ = "Asia/Kolkata"
IST = ZoneInfo(TZ)
DAY = dt.date(2026, 11, 3)  # a Tuesday

GENERAL = e.ShiftRule(
    start=dt.time(9, 30),
    end=dt.time(18, 30),
    break_minutes=60,
    grace_in_minutes=15,
    grace_out_minutes=10,
    half_day_min_minutes=240,
    full_day_min_minutes=420,
    ot_eligible=True,
    ot_after_minutes=30,
)
NIGHT = e.ShiftRule(
    start=dt.time(22, 0), end=dt.time(6, 0), half_day_min_minutes=240, full_day_min_minutes=420
)


def at(h: int, m: int = 0, day: dt.date = DAY) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(h, m), IST)


def ctx(**kw) -> e.DayContext:
    return e.DayContext(work_date=kw.pop("work_date", DAY), employed=kw.pop("employed", True), **kw)


@pytest.mark.parametrize(
    ("punches", "status", "paid", "lop", "late", "worked"),
    [
        ([at(9, 30), at(18, 30)], "P", "1", "0", 0, 480),
        ([at(9, 45), at(18, 30)], "P", "1", "0", 0, 465),  # inside 15-min grace
        ([at(9, 46), at(18, 30)], "P", "1", "0", 16, 464),  # 1 min past grace -> late 16
        ([at(9, 30), at(16, 30)], "HD", "0.5", "0.5", 0, 360),  # 7h span - 1h break
        ([at(9, 30), at(13, 30)], "HD", "0.5", "0.5", 0, 240),  # exactly half-day minimum
        ([at(9, 30), at(13, 29)], "A", "0", "1", 0, 239),  # 1 minute short of half day
        ([], "A", "0", "1", 0, 0),
        ([at(9, 30)], "A", "0", "1", 0, 0),  # single punch: missing out
    ],
)
def test_working_day(punches, status, paid, lop, late, worked):
    r = e.evaluate_day(ctx(), GENERAL, punches, TZ)
    assert (r.status, r.paid_days, r.lop_days, r.late_minutes, r.worked_minutes) == (
        status,
        D(paid),
        D(lop),
        late,
        worked,
    )
    assert r.paid_days + r.lop_days == 1


def test_full_day_threshold_is_inclusive():
    # 420 worked = 8h span - 60 break
    r = e.evaluate_day(ctx(), GENERAL, [at(9, 30), at(17, 30)], TZ)
    assert r.worked_minutes == 420 and r.status == "P"


def test_missing_out_punch_is_flagged():
    r = e.evaluate_day(ctx(), GENERAL, [at(9, 30)], TZ)
    assert r.remarks == "missing punch" and r.first_in == at(9, 30) and r.last_out is None


def test_early_out_beyond_grace():
    r = e.evaluate_day(ctx(), GENERAL, [at(9, 0), at(18, 0)], TZ)
    assert r.early_out_minutes == 30 and r.status == "P"


def test_overtime_counts_only_past_threshold():
    scheduled = GENERAL.scheduled_minutes()  # 480
    r = e.evaluate_day(ctx(), GENERAL, [at(9, 30), at(18, 59)], TZ)  # +29 min
    assert r.ot_minutes == 0
    r = e.evaluate_day(ctx(), GENERAL, [at(9, 30), at(19, 0)], TZ)  # +30 min
    assert scheduled == 480 and r.ot_minutes == 30


@pytest.mark.parametrize(
    ("kw", "status"),
    [({"holiday_name": "Diwali"}, "H"), ({"is_weekly_off": True}, "WO")],
)
def test_holiday_and_weekly_off_are_paid_and_work_is_overtime(kw, status):
    r = e.evaluate_day(ctx(**kw), GENERAL, [at(10), at(14)], TZ)
    assert r.status == status and r.paid_days == 1 and r.lop_days == 0
    assert r.ot_minutes == 240  # short span: no break deducted


def test_holiday_beats_leave_and_weekly_off():
    leave = e.LeaveOnDay(D("1"), True, 7)
    r = e.evaluate_day(
        ctx(holiday_name="Republic Day", is_weekly_off=True, leave=leave), GENERAL, [], TZ
    )
    assert r.status == "H" and r.leave_days == 0


def test_not_employed_is_neither_paid_nor_lop():
    r = e.evaluate_day(ctx(employed=False), GENERAL, [at(9), at(18)], TZ)
    assert (r.status, r.paid_days, r.lop_days) == ("NA", D("0"), D("0"))


@pytest.mark.parametrize(
    ("leave", "punches", "status", "paid", "lop"),
    [
        (e.LeaveOnDay(D("1"), True, 1), [], "L", "1", "0"),
        (e.LeaveOnDay(D("1"), False, 1), [], "LOP", "0", "1"),
        (
            e.LeaveOnDay(D("0.5"), True, 1),
            [at(9, 30), at(14, 30)],
            "L",
            "1",
            "0",
        ),  # half work + half leave
        (e.LeaveOnDay(D("0.5"), True, 1), [], "L", "0.5", "0.5"),  # half leave, no work
        (e.LeaveOnDay(D("0.5"), True, 1), [at(9, 30), at(18, 30)], "L", "1", "0"),  # capped at 1
        (e.LeaveOnDay(D("0.5"), False, 1), [at(9, 30), at(14, 30)], "LOP", "0.5", "0.5"),
    ],
)
def test_leave_days(leave, punches, status, paid, lop):
    r = e.evaluate_day(ctx(leave=leave), GENERAL, punches, TZ)
    assert (r.status, r.paid_days, r.lop_days, r.leave_days) == (
        status,
        D(paid),
        D(lop),
        leave.fraction,
    )


def test_night_shift_crosses_midnight():
    assert NIGHT.crosses_midnight
    lo, hi = e.punch_window(DAY, NIGHT, TZ)
    assert lo == at(16) and hi == at(16, day=DAY + dt.timedelta(days=1))
    punches = [at(22, 5), at(6, 2, day=DAY + dt.timedelta(days=1))]
    r = e.evaluate_day(ctx(), NIGHT, punches, TZ)
    assert r.status == "P" and r.worked_minutes == 477
    assert r.late_minutes == 5  # no grace period on this shift


def test_punch_window_is_24h_from_six_hours_before_start():
    lo, hi = e.punch_window(DAY, GENERAL, TZ)
    assert (lo, hi) == (at(3, 30), at(3, 30, day=DAY + dt.timedelta(days=1)))


@pytest.mark.parametrize(
    ("day", "rules", "expected"),
    [
        (dt.date(2026, 11, 1), [{"weekday": 6, "weeks": "all"}], True),  # Sunday
        (dt.date(2026, 11, 2), [{"weekday": 6, "weeks": "all"}], False),
        (dt.date(2026, 11, 14), [{"weekday": 5, "weeks": [2, 4]}], True),  # 2nd Saturday
        (dt.date(2026, 11, 7), [{"weekday": 5, "weeks": [2, 4]}], False),  # 1st Saturday
        (dt.date(2026, 11, 28), [{"weekday": 5, "weeks": [2, 4]}], True),  # 4th Saturday
        (dt.date(2026, 10, 31), [{"weekday": 5, "weeks": [2, 4]}], False),  # 5th Saturday
    ],
)
def test_weekly_off_rules(day, rules, expected):
    assert e.is_weekly_off(day, rules) is expected


def r(status, paid="0", lop="0", leave="0", late=False, ot=0):
    return e.DayResult(
        status=status,
        paid_days=D(paid),
        lop_days=D(lop),
        leave_days=D(leave),
        is_late=late,
        ot_minutes=ot,
    )


def test_month_summary_totals_and_late_deduction():
    days = (
        [r("NA")] * 2
        + [r("P", "1", late=True)] * 7
        + [r("P", "1", ot=45)] * 10
        + [r("HD", "0.5", "0.5")]
        + [r("A", "0", "1")] * 2
        + [r("L", "1", leave="1")]
        + [r("LOP", "0", "1", leave="1")]
        + [r("WO", "1")] * 4
        + [r("H", "1")] * 2
    )
    s = e.summarize_month(days, 30, late_marks_per_half_day=3)
    assert s.employed_days == 28
    assert s.present_days == D("17.5")
    assert (s.weekly_offs, s.holidays) == (4, 2)
    assert (s.paid_leave_days, s.unpaid_leave_days, s.absent_days) == (D("1"), D("1"), D("2.5"))
    assert s.late_marks == 7 and s.late_deduction_days == D("1")  # 7 // 3 = 2 halves
    assert s.lop_days == D("3.5") + D("1")
    assert s.paid_days == D("24.5") - D("1")
    assert s.paid_days + s.lop_days == s.employed_days
    assert s.ot_minutes == 450


def test_late_deduction_off_and_capped_by_presence():
    days = [r("P", "1", late=True)] * 6
    assert e.summarize_month(days, 6, 0).late_deduction_days == 0
    one_present = [r("P", "1", late=True)] + [r("A", "0", "1")] * 5
    capped = e.summarize_month(one_present * 1, 6, 1)
    assert capped.late_deduction_days == D("0.5")


def test_break_only_deducted_from_full_day_spans():
    half = e.evaluate_day(ctx(), GENERAL, [at(9, 30), at(16, 29)], TZ)  # 419-minute span
    assert (half.worked_minutes, half.status) == (419, "HD")
    full = e.evaluate_day(ctx(), GENERAL, [at(9, 30), at(16, 30)], TZ)  # 420 span - 60 break
    assert (full.worked_minutes, full.status) == (360, "HD")
