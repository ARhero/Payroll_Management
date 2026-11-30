"""Compliance engine: due-date calendar, statutory bonus, gratuity (fixture values only)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from apps.compliance.engine import (
    BonusMonth,
    BonusRuleSnap,
    GratuityRuleSnap,
    Obligation,
    RuleError,
    compute_bonus,
    compute_gratuity,
    obligations,
    service,
    status_of,
)

d = dt.date

BONUS = BonusRuleSnap(1, 1, D("21000"), D("7000"), D("8.33"), D("20"), 30)
GRATUITY = GratuityRuleSnap(1, 1, D("5"), D("1"), 15, 26, D("2000000"), 6)


# ---------------------------------------------------------------------------- calendar
def test_monthly_due_dates_and_overrides() -> None:
    pf = obligations("monthly", {"day": 15}, 2026)
    assert len(pf) == 12
    assert (pf[0].period_start, pf[0].due) == (d(2026, 4, 1), d(2026, 5, 15))
    assert (pf[-1].period_end, pf[-1].due) == (d(2027, 3, 31), d(2027, 4, 15))
    tds = obligations("monthly", {"day": 7, "month_overrides": {"3": "04-30"}}, 2026)
    assert tds[0].due == d(2026, 5, 7) and tds[-1].due == d(2027, 4, 30)
    last = obligations("monthly", {"day": "last"}, 2026)
    assert last[0].due == d(2026, 5, 31)
    assert last[9].due == d(2027, 2, 28)  # January's return is due at the end of February


def test_quarterly_half_yearly_and_annual() -> None:
    q = obligations(
        "quarterly", {"quarters": {"1": "07-31", "2": "10-31", "3": "01-31", "4": "05-31"}}, 2026
    )
    assert [(o.period_start, o.period_end, o.due) for o in q] == [
        (d(2026, 4, 1), d(2026, 6, 30), d(2026, 7, 31)),
        (d(2026, 7, 1), d(2026, 9, 30), d(2026, 10, 31)),
        (d(2026, 10, 1), d(2026, 12, 31), d(2027, 1, 31)),
        (d(2027, 1, 1), d(2027, 3, 31), d(2027, 5, 31)),
    ]
    half = obligations(
        "half_yearly",
        {
            "periods": [
                {"months": [1, 2, 3, 4, 5, 6], "due": "07-15"},
                {"months": [7, 8, 9, 10, 11, 12], "due": "01-15"},
            ]
        },
        2026,
    )
    assert [(o.period_start, o.due) for o in half] == [
        (d(2026, 7, 1), d(2027, 1, 15)),
        (d(2027, 1, 1), d(2027, 7, 15)),
    ]
    tn = obligations(
        "half_yearly", {"periods": [{"months": [10, 11, 12, 1, 2, 3], "due": "04-30"}]}, 2026
    )
    assert (tn[0].period_start, tn[0].period_end, tn[0].due) == (
        d(2026, 10, 1),
        d(2027, 3, 31),
        d(2027, 4, 30),
    )
    cal = obligations("annual", {"period": "calendar", "due": "01-15"}, 2026)
    assert (cal[0].period_start, cal[0].due) == (d(2026, 1, 1), d(2027, 1, 15))
    fy = obligations("annual", {"period": "fy", "due": "06-15"}, 2026)
    assert (fy[0].period_end, fy[0].due) == (d(2027, 3, 31), d(2027, 6, 15))


@pytest.mark.parametrize(
    ("frequency", "rule"),
    [("monthly", {}), ("quarterly", {"quarters": {"1": "07-31"}}), ("weekly", {})],
)
def test_bad_calendar_rules(frequency: str, rule: dict) -> None:
    with pytest.raises(RuleError):
        obligations(frequency, rule, 2026)


@pytest.mark.parametrize(
    ("today", "filing", "expected"),
    [
        (d(2026, 4, 20), None, "not_due"),
        (d(2026, 5, 2), None, "due"),
        (d(2026, 5, 2), "generated", "generated"),
        (d(2026, 5, 16), "generated", "overdue"),
        (d(2026, 5, 16), "filed", "filed"),
        (d(2026, 6, 1), "paid", "paid"),
    ],
)
def test_status(today: dt.date, filing: str | None, expected: str) -> None:
    ob = Obligation(d(2026, 4, 1), d(2026, 4, 30), d(2026, 5, 15))
    assert status_of(ob, filing, today) == expected


# ---------------------------------------------------------------------------- bonus
def months(
    wage: str, bonus: str | None = None, days: str = "30", n: int = 12
) -> tuple[BonusMonth, ...]:
    return tuple(
        BonusMonth(f"2026-{i + 1:02d}", D(bonus or wage), D(wage), D(days)) for i in range(n)
    )


@pytest.mark.parametrize(
    ("data", "percent", "minimum_wage", "eligible", "amount"),
    [
        (months("15000"), "8.33", None, True, "6997"),  # 7,000 x 12 x 8.33%
        (months("15000"), "20", None, True, "16800"),
        (months("15000"), "8.33", "9000", True, "8996"),  # minimum wage above the ceiling
        (months("6000"), "8.33", None, True, "5998"),  # below the calculation ceiling
        (months("15000", bonus="7500"), "8.33", None, True, "3499"),  # half month each
        (months("25000"), "8.33", None, False, "0"),  # above the eligibility ceiling
        (months("15000", days="2", n=12), "8.33", None, False, "0"),  # 24 days < 30
        (months("21000"), "8.33", None, True, "6997"),  # exactly at the eligibility ceiling
    ],
)
def test_bonus(data, percent, minimum_wage, eligible, amount) -> None:
    r = compute_bonus(data, BONUS, D(percent), D(minimum_wage) if minimum_wage else None)
    assert (r.eligible, r.amount) == (eligible, D(amount))
    assert r.rule["table"] == "bonus_rule"


def test_bonus_mixed_months_and_percent_limits() -> None:
    data = months("15000", n=6) + tuple(
        BonusMonth(f"2026-{i:02d}", D("30000"), D("30000"), D("30")) for i in range(7, 13)
    )
    r = compute_bonus(data, BONUS, D("8.33"))
    assert r.bonus_wages == D("42000") and r.amount == D("3499")
    assert sum(1 for m in r.months if m["note"]) == 6
    with pytest.raises(RuleError):
        compute_bonus(data, BONUS, D("25"))
    with pytest.raises(RuleError):
        compute_bonus(data, BONUS, D("5"))


# ---------------------------------------------------------------------------- gratuity
@pytest.mark.parametrize(
    ("join", "on", "expected"),
    [
        (d(2016, 4, 1), d(2026, 3, 31), (10, 0, 0)),
        (d(2016, 4, 1), d(2026, 9, 30), (10, 6, 0)),
        (d(2016, 4, 1), d(2026, 10, 1), (10, 6, 1)),
        (d(2022, 1, 10), d(2026, 12, 31), (4, 11, 22)),
        (d(2026, 5, 1), d(2026, 4, 30), (0, 0, 0)),
    ],
)
def test_service(join: dt.date, on: dt.date, expected: tuple[int, int, int]) -> None:
    assert service(join, on) == expected


@pytest.mark.parametrize(
    ("join", "on", "wage", "fixed", "counted", "eligible", "amount", "liability", "capped"),
    [
        (d(2016, 4, 1), d(2026, 9, 30), "30000", False, 10, True, "173077", "173077", False),
        (d(2016, 4, 1), d(2026, 10, 1), "30000", False, 11, True, "190385", "190385", False),
        (d(2022, 1, 10), d(2026, 12, 31), "30000", False, 5, False, "0", "86538", False),
        (d(2022, 1, 10), d(2026, 12, 31), "30000", True, 5, True, "86538", "86538", False),
        (d(2016, 4, 1), d(2026, 3, 31), "400000", False, 10, True, "2000000", "2000000", True),
    ],
)
def test_gratuity(join, on, wage, fixed, counted, eligible, amount, liability, capped) -> None:
    r = compute_gratuity(join, on, D(wage), GRATUITY, fixed_term=fixed)
    assert (r.counted_years, r.eligible, r.amount, r.liability, r.capped) == (
        counted,
        eligible,
        D(amount),
        D(liability),
        capped,
    )


def test_gratuity_without_fixed_term_rule() -> None:
    old = GratuityRuleSnap(2, 1, D("5"), None, 15, 26, D("2000000"), 6)
    r = compute_gratuity(d(2024, 1, 1), d(2026, 1, 1), D("10000"), old, fixed_term=True)
    assert not r.eligible and r.service_years == D("2.00")
