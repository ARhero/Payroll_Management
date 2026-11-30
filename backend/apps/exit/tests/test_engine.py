"""Full & final engine (fixture values only)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from apps.exit.engine import FnFInput, ManualItem, compute, per_day, served_days


def base(**kw: object) -> FnFInput:
    values: dict[str, object] = {
        "resignation_date": dt.date(2026, 10, 1),
        "last_working_day": dt.date(2026, 10, 31),
        "notice_required_days": 60,
        "notice_waived": False,
        "recover_shortfall": True,
        "notice_monthly_wage": D("60000"),
        "notice_divisor_days": 30,
        "encashable_leave_days": D("0"),
        "encash_monthly_wage": D("30000"),
        "encash_divisor_days": 30,
    }
    values.update(kw)
    return FnFInput(**values)  # type: ignore[arg-type]


def lines(r):
    return {ln.code: ln.amount for ln in r.lines}


def test_served_and_per_day() -> None:
    assert served_days(dt.date(2026, 10, 1), dt.date(2026, 10, 31)) == 31
    assert served_days(dt.date(2026, 10, 5), dt.date(2026, 10, 1)) == 0
    assert per_day(D("31000"), 0, dt.date(2026, 10, 15)) == D("1000")  # calendar days
    assert per_day(D("30000"), 30, dt.date(2027, 2, 1)) == D("1000")


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({}, D("58000")),  # 60 - 31 = 29 days x 2,000
        ({"notice_waived": True}, None),
        ({"recover_shortfall": False}, None),
        ({"notice_required_days": 30}, None),  # served in full
        ({"notice_divisor_days": 0}, D("56129")),  # 60,000 / 31 x 29
    ],
)
def test_notice_recovery(kw: dict, expected: D | None) -> None:
    r = compute(base(**kw))
    assert lines(r).get("NOTICE_RECOVERY") == expected


def test_full_settlement_totals() -> None:
    r = compute(
        base(
            notice_required_days=31,
            encashable_leave_days=D("12.5"),
            gratuity=D("86538"),
            bonus=D("4200"),
            reimbursements=D("1500"),
            loan_outstanding=D("20000"),
            clearance_recovery=D("3000"),
            manual=(
                ManualItem("ARREAR", "Pending incentive", "earning", D("5000"), taxable=True),
                ManualItem("CANTEEN", "Canteen dues", "deduction", D("800")),
            ),
        )
    )
    got = lines(r)
    assert got["LEAVE_ENCASH"] == D("12500")  # 30,000 / 30 x 12.5
    assert r.gross_earnings == D("12500") + D("86538") + D("4200") + D("1500") + D("5000")
    assert r.taxable_earnings == r.gross_earnings - D("1500")  # claims are not taxable
    assert r.total_deductions == D("23800")
    assert r.net_before_tds == r.gross_earnings - D("23800")
    assert r.notice_shortfall_days == 0


@pytest.mark.parametrize(
    "item",
    [ManualItem("X", "Bad", "earning", D("0")), ManualItem("X", "Bad", "other", D("1"))],
)
def test_manual_item_validation(item: ManualItem) -> None:
    with pytest.raises(ValueError, match="Bad"):
        compute(base(manual=(item,)))


def test_last_day_before_resignation() -> None:
    with pytest.raises(ValueError, match="before the resignation"):
        compute(base(last_working_day=dt.date(2026, 9, 30)))
