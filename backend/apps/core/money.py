"""Money helpers shared by every calculation engine.

Pure Python (no Django) so engines may import it. All amounts are Decimal; floats are rejected.
Rounding modes are named so that salary components and statutory rules can store them as data.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from enum import StrEnum

ZERO = Decimal("0.00")
PAISE = Decimal("0.01")
RUPEE = Decimal("1")


class Rounding(StrEnum):
    NEAREST_RUPEE = "nearest_rupee"  # half-up to whole rupee (common default)
    UP_RUPEE = "up_rupee"  # next whole rupee (e.g. ESI contributions)
    DOWN_RUPEE = "down_rupee"
    PAISE = "paise"  # half-up to 2 decimals, no rupee rounding


def to_money(value: Decimal | int | str) -> Decimal:
    """Convert to Decimal without going through float. Floats are a bug in money code."""
    if isinstance(value, float):
        raise TypeError("float is not allowed for money; pass Decimal, int or str")
    if isinstance(value, bool):
        raise TypeError("bool is not money")
    return value if isinstance(value, Decimal) else Decimal(value)


def round_money(
    value: Decimal | int | str, mode: Rounding | str = Rounding.NEAREST_RUPEE
) -> Decimal:
    """Round once, at the end of a component's calculation. Result always has 2 decimals."""
    amount = to_money(value)
    mode = Rounding(mode)
    if mode is Rounding.PAISE:
        return amount.quantize(PAISE, rounding=ROUND_HALF_UP)
    rounding = {
        Rounding.NEAREST_RUPEE: ROUND_HALF_UP,
        Rounding.UP_RUPEE: ROUND_CEILING,
        Rounding.DOWN_RUPEE: ROUND_FLOOR,
    }[mode]
    return amount.quantize(RUPEE, rounding=rounding).quantize(PAISE)


def prorate(amount: Decimal, paid_days: Decimal, period_days: Decimal) -> Decimal:
    """Unrounded pro-rata amount. Caller applies the component's rounding."""
    amount, paid_days, period_days = to_money(amount), to_money(paid_days), to_money(period_days)
    if period_days <= 0:
        raise ValueError("period_days must be positive")
    if paid_days < 0 or paid_days > period_days:
        raise ValueError("paid_days must be between 0 and period_days")
    return amount * paid_days / period_days
