"""Loan EMI schedules (reducing balance; 0% for salary advances)."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from apps.core.money import ZERO, Rounding, round_money

TWELVE_HUNDRED = Decimal("1200")


@dataclass(frozen=True)
class Installment:
    due_month: dt.date
    opening: Decimal
    principal: Decimal
    interest: Decimal
    amount: Decimal
    closing: Decimal


def add_months(day: dt.date, months: int) -> dt.date:
    index = day.year * 12 + day.month - 1 + months
    return dt.date(index // 12, index % 12 + 1, 1)


def emi_amount(principal: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    if months <= 0 or principal <= 0:
        raise ValueError("principal and tenure must be positive")
    if annual_rate <= 0:
        return round_money(principal / months, Rounding.UP_RUPEE)
    r = annual_rate / TWELVE_HUNDRED
    factor = (1 + r) ** months
    return round_money(principal * r * factor / (factor - 1), Rounding.UP_RUPEE)


def schedule(
    principal: Decimal,
    annual_rate: Decimal,
    months: int,
    first_month: dt.date,
    emi: Decimal | None = None,
) -> list[Installment]:
    """Interest on the opening balance each month; the last instalment clears the balance.
    Passing a fixed `emi` (after a prepayment) shortens the tenure instead."""
    emi = emi or emi_amount(principal, annual_rate, months)
    r = annual_rate / TWELVE_HUNDRED
    rows: list[Installment] = []
    balance = principal
    month = first_month.replace(day=1)
    while balance > 0 and len(rows) < 600:
        interest = round_money(balance * r, Rounding.NEAREST_RUPEE) if annual_rate > 0 else ZERO
        principal_part = min(emi - interest, balance)
        if principal_part <= 0:
            raise ValueError("EMI does not cover the interest")
        amount = principal_part + interest
        rows.append(
            Installment(month, balance, principal_part, interest, amount, balance - principal_part)
        )
        balance -= principal_part
        month = add_months(month, 1)
    return rows
