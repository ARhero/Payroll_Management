import datetime as dt
from decimal import Decimal as D

import pytest

from apps.leave import engine as e

pytestmark = pytest.mark.calc

d = dt.date
NOV = {d(2026, 11, 1), d(2026, 11, 8), d(2026, 11, 15)}  # Sundays
DIWALI = d(2026, 11, 9)  # Monday holiday (test data)


def days(rows):
    return [(day, D(str(v))) for day, v in rows]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((d(2026, 11, 3), d(2026, 11, 3), "full", "full"), [(d(2026, 11, 3), 1)]),
        ((d(2026, 11, 3), d(2026, 11, 3), "first_half", "first_half"), [(d(2026, 11, 3), 0.5)]),
        ((d(2026, 11, 3), d(2026, 11, 3), "second_half", "second_half"), [(d(2026, 11, 3), 0.5)]),
        ((d(2026, 11, 3), d(2026, 11, 3), "full", "second_half"), [(d(2026, 11, 3), 0.5)]),
        (
            (d(2026, 11, 3), d(2026, 11, 5), "second_half", "first_half"),
            [(d(2026, 11, 3), 0.5), (d(2026, 11, 4), 1), (d(2026, 11, 5), 0.5)],
        ),
    ],
)
def test_sessions(args, expected):
    assert e.count_leave_days(*args, non_working=set(), sandwich=False) == days(expected)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ((d(2026, 11, 3), d(2026, 11, 3), "first_half", "second_half"), "one session"),
        ((d(2026, 11, 3), d(2026, 11, 4), "first_half", "full"), "start in the second half"),
        ((d(2026, 11, 3), d(2026, 11, 4), "full", "second_half"), "end in the first half"),
        ((d(2026, 11, 4), d(2026, 11, 3), "full", "full"), "before the start"),
    ],
)
def test_invalid_sessions(args, message):
    with pytest.raises(e.LeaveRuleError, match=message):
        e.count_leave_days(*args, non_working=set(), sandwich=False)


def test_holidays_and_weekly_offs_are_free_without_sandwich():
    # Fri 6 .. Tue 10: Sun 8 off, Mon 9 holiday
    got = e.count_leave_days(d(2026, 11, 6), d(2026, 11, 10), "full", "full", NOV | {DIWALI}, False)
    assert [day.day for day, _ in got] == [6, 7, 10]
    assert sum(v for _, v in got) == 3


def test_sandwich_rule_counts_days_between_leave_days():
    got = e.count_leave_days(d(2026, 11, 6), d(2026, 11, 10), "full", "full", NOV | {DIWALI}, True)
    assert sum(v for _, v in got) == 5


def test_sandwich_does_not_charge_leading_or_trailing_offs():
    # Sat 7 .. Mon 9 with Sun 8 off and Mon 9 holiday: only Sat is charged
    got = e.count_leave_days(d(2026, 11, 7), d(2026, 11, 9), "full", "full", NOV | {DIWALI}, True)
    assert got == days([(d(2026, 11, 7), 1)])


def test_all_non_working_days_charge_nothing():
    assert (
        e.count_leave_days(d(2026, 11, 8), d(2026, 11, 9), "full", "full", NOV | {DIWALI}, True)
        == []
    )


@pytest.mark.parametrize(
    ("start_month", "day", "year"),
    [
        (1, d(2026, 1, 1), 2026),
        (1, d(2026, 12, 31), 2026),
        (4, d(2026, 3, 31), 2025),
        (4, d(2026, 4, 1), 2026),
    ],
)
def test_leave_year(start_month, day, year):
    assert e.leave_year_of(day, start_month) == year
    start, end = e.leave_year_bounds(year, start_month)
    assert start <= day <= end and (end - start).days in (364, 365)


MONTHLY = e.AccrualPolicy("monthly", D("1.25"))


@pytest.mark.parametrize(
    ("doj", "dol", "expected"),
    [
        (d(2020, 1, 1), None, "1.25"),  # full month
        (d(2026, 11, 1), None, "1.25"),  # joined on the 1st
        (d(2026, 11, 16), None, "0.5"),  # 15/30 * 1.25 = 0.625 -> 0.5
        (d(2026, 11, 30), None, "0"),  # 1/30 * 1.25 = 0.04 -> 0
        (d(2026, 12, 1), None, "0"),  # joins after the period
        (d(2020, 1, 1), d(2026, 11, 20), "1"),  # 20/30 * 1.25 = 0.83 -> 1
        (d(2020, 1, 1), d(2026, 10, 31), "0"),  # left before
    ],
)
def test_monthly_accrual_prorated(doj, dol, expected):
    assert e.accrual_credit(MONTHLY, d(2026, 11, 1), d(2026, 11, 30), doj, dol) == D(expected)


def test_accrual_without_prorating_and_none():
    no_prorate = e.AccrualPolicy("monthly", D("1"), prorate_first_period=False)
    assert e.accrual_credit(no_prorate, d(2026, 11, 1), d(2026, 11, 30), d(2026, 11, 29), None) == 1
    assert (
        e.accrual_credit(
            e.AccrualPolicy("none", D("5")), d(2026, 1, 1), d(2026, 12, 31), d(2020, 1, 1), None
        )
        == 0
    )


@pytest.mark.parametrize(
    ("closing", "cap", "encash_cap", "expected"),
    [
        ("20", "15", "3", ("15", "3", "2")),
        ("10", "15", "3", ("10", "0", "0")),
        ("20", None, "3", ("20", "0", "0")),
        ("20", "0", "0", ("0", "0", "20")),
        ("-2", "15", "3", ("-2", "0", "0")),
        ("0", "15", "3", ("0", "0", "0")),
    ],
)
def test_year_end_split(closing, cap, encash_cap, expected):
    s = e.year_end_split(D(closing), D(cap) if cap else None, D(encash_cap))
    assert (s.carry_forward, s.encash, s.lapse) == tuple(D(x) for x in expected)


RULES = e.EligibilityRules(
    balance_tracked=True,
    allowed_in_probation=False,
    gender="any",
    employment_types=(),
    min_days_per_request=D("0.5"),
    max_days_per_request=D("5"),
    max_days_per_year=D("12"),
    notice_days=2,
    allow_negative_days=D("0"),
    allow_backdated_days=7,
    allow_half_day=True,
)
ME = e.Applicant("female", "permanent", False, d(2024, 1, 1))
TODAY = d(2026, 11, 2)


def check(**kw):
    args = {
        "rules": RULES,
        "applicant": ME,
        "from_date": d(2026, 11, 10),
        "days": D("2"),
        "has_half_day": False,
        "today": TODAY,
        "available": D("5"),
        "used_this_year": D("0"),
    }
    args.update(kw)
    return e.validate_request(**args)


def test_valid_request_has_no_errors():
    assert check() == []


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"days": D("6")}, "At most 5"),
        ({"available": D("1.5")}, "Not enough balance"),
        ({"used_this_year": D("11")}, "per leave year"),
        ({"from_date": d(2026, 11, 3)}, "in advance"),
        ({"from_date": d(2026, 10, 20)}, "in the past"),
        ({"applicant": e.Applicant("female", "permanent", True, d(2026, 9, 1))}, "probation"),
        ({"days": D("0")}, "holidays or weekly offs"),
        ({"from_date": d(2023, 12, 1), "today": d(2023, 11, 1)}, "date of joining"),
    ],
)
def test_rule_violations(kw, message):
    errors = check(**kw)
    assert any(message in err for err in errors), errors


def test_gender_type_and_half_day_rules():
    maternity = e.EligibilityRules(
        **{**RULES.__dict__, "gender": "female", "balance_tracked": False}
    )
    assert check(rules=maternity, applicant=e.Applicant("male", "permanent", False, d(2024, 1, 1)))
    contract_only = e.EligibilityRules(**{**RULES.__dict__, "employment_types": ("contract",)})
    assert any("employment type" in m for m in check(rules=contract_only))
    no_half = e.EligibilityRules(**{**RULES.__dict__, "allow_half_day": False})
    assert any("Half days" in m for m in check(rules=no_half, has_half_day=True))
    negative = e.EligibilityRules(**{**RULES.__dict__, "allow_negative_days": D("2")})
    assert check(rules=negative, available=D("0")) == []


def test_round_to_half():
    assert [e.round_to_half(D(x)) for x in ("0.24", "0.25", "0.74", "0.75", "1.3")] == [
        D("0"),
        D("0.5"),
        D("0.5"),
        D("1"),
        D("1.5"),
    ]
