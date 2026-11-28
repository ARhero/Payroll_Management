from decimal import Decimal

import pytest

from apps.core.money import Rounding, prorate, round_money, to_money

pytestmark = pytest.mark.calc


@pytest.mark.parametrize(
    ("value", "mode", "expected"),
    [
        ("1234.49", Rounding.NEAREST_RUPEE, "1234.00"),
        ("1234.50", Rounding.NEAREST_RUPEE, "1235.00"),
        ("-10.50", Rounding.NEAREST_RUPEE, "-11.00"),
        ("1234.01", Rounding.UP_RUPEE, "1235.00"),
        ("1234.00", Rounding.UP_RUPEE, "1234.00"),
        ("1234.99", Rounding.DOWN_RUPEE, "1234.00"),
        ("1234.555", Rounding.PAISE, "1234.56"),
        ("1234.554", "paise", "1234.55"),
        (0, Rounding.NEAREST_RUPEE, "0.00"),
    ],
)
def test_round_money(value, mode, expected):
    result = round_money(value, mode)
    assert result == Decimal(expected)
    assert result.as_tuple().exponent == -2


def test_float_is_rejected():
    with pytest.raises(TypeError):
        to_money(1.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        round_money(True)


def test_unknown_rounding_mode_is_rejected():
    with pytest.raises(ValueError, match="bankers"):
        round_money("1", "bankers")


@pytest.mark.parametrize(
    ("amount", "paid", "days", "expected"),
    [
        ("31000", "31", "31", "31000.00"),  # full month
        ("31000", "15", "31", "15000.00"),  # mid-month joiner
        ("30000", "0", "30", "0.00"),  # full LOP
        ("25000", "14.5", "28", "12946.00"),  # February, half-day LOP: 12946.43 -> 12946
    ],
)
def test_prorate_then_round(amount, paid, days, expected):
    result = round_money(prorate(Decimal(amount), Decimal(paid), Decimal(days)))
    assert result == Decimal(expected)


@pytest.mark.parametrize(("paid", "days"), [("-1", "30"), ("31", "30"), ("1", "0")])
def test_prorate_rejects_bad_days(paid, days):
    with pytest.raises(ValueError, match="days"):
        prorate(Decimal("1000"), Decimal(paid), Decimal(days))
