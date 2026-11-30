"""Pure leave calculations: day counting (half days, sandwich rule), accrual credits,
year-end split, and request validation. No Django imports (enforced by import-linter)."""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Collection
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0")
HALF = Decimal("0.5")
ONE = Decimal("1")

FULL, FIRST_HALF, SECOND_HALF = "full", "first_half", "second_half"


class LeaveRuleError(ValueError):
    pass


def leave_year_of(day: dt.date, start_month: int) -> int:
    """Leave years are named by the calendar year they start in."""
    return day.year if day.month >= start_month else day.year - 1


def leave_year_bounds(year: int, start_month: int) -> tuple[dt.date, dt.date]:
    start = dt.date(year, start_month, 1)
    end = dt.date(year + 1, start_month, 1) - dt.timedelta(days=1)
    return start, end


def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    return dt.date(year, month, 1), dt.date(year, month, calendar.monthrange(year, month)[1])


def count_leave_days(
    from_date: dt.date,
    to_date: dt.date,
    from_session: str,
    to_session: str,
    non_working: Collection[dt.date],
    sandwich: bool,
) -> list[tuple[dt.date, Decimal]]:
    """Days charged for a request, per date.

    A request may start in the second half of a day and end in the first half of a day.
    Holidays and weekly offs are free, unless `sandwich` is on and they fall between two
    charged days of the same request.
    """
    if to_date < from_date:
        raise LeaveRuleError("The end date is before the start date.")
    single = from_date == to_date
    if single:
        if {from_session, to_session} == {FIRST_HALF, SECOND_HALF}:
            raise LeaveRuleError("Choose one session for a single-day request.")
    else:
        if from_session == FIRST_HALF:
            raise LeaveRuleError("A multi-day request can start in the second half, not the first.")
        if to_session == SECOND_HALF:
            raise LeaveRuleError("A multi-day request can end in the first half, not the second.")

    def fraction(day: dt.date) -> Decimal:
        if single:
            session = from_session if from_session != FULL else to_session
            return HALF if session in (FIRST_HALF, SECOND_HALF) else ONE
        if day == from_date and from_session == SECOND_HALF:
            return HALF
        if day == to_date and to_session == FIRST_HALF:
            return HALF
        return ONE

    days = [from_date + dt.timedelta(days=i) for i in range((to_date - from_date).days + 1)]
    working = [d for d in days if d not in non_working]
    if not working:
        return []
    first, last = working[0], working[-1]
    charged: list[tuple[dt.date, Decimal]] = []
    for day in days:
        if day in non_working:
            if sandwich and first < day < last:
                charged.append((day, ONE))
            continue
        charged.append((day, fraction(day)))
    return charged


def round_to_half(value: Decimal) -> Decimal:
    return (value * 2).quantize(ONE, rounding=ROUND_HALF_UP) / 2


@dataclass(frozen=True)
class AccrualPolicy:
    frequency: str  # monthly | quarterly | yearly | none
    amount: Decimal
    prorate_first_period: bool = True


def accrual_credit(
    policy: AccrualPolicy,
    period_start: dt.date,
    period_end: dt.date,
    date_of_joining: dt.date,
    date_of_leaving: dt.date | None,
) -> Decimal:
    """Days to credit for one accrual period. Joiners/leavers inside the period get a share
    (rounded to the nearest half day) when prorating is on."""
    if policy.frequency == "none" or policy.amount <= 0:
        return ZERO
    if date_of_joining > period_end or (date_of_leaving and date_of_leaving < period_start):
        return ZERO
    start = max(period_start, date_of_joining)
    end = min(period_end, date_of_leaving) if date_of_leaving else period_end
    if not policy.prorate_first_period or (start == period_start and end == period_end):
        return policy.amount
    total = Decimal((period_end - period_start).days + 1)
    employed = Decimal((end - start).days + 1)
    return round_to_half(policy.amount * employed / total)


@dataclass(frozen=True)
class YearEndSplit:
    carry_forward: Decimal
    encash: Decimal
    lapse: Decimal


def year_end_split(
    closing: Decimal, carry_forward_cap: Decimal | None, encash_cap: Decimal
) -> YearEndSplit:
    """Carry forward up to the cap, encash up to the encashment cap, lapse the rest.
    A negative closing balance is carried forward as is (recovered from next year)."""
    if closing <= 0:
        return YearEndSplit(closing, ZERO, ZERO)
    carry = closing if carry_forward_cap is None else min(closing, carry_forward_cap)
    rest = closing - carry
    encash = min(rest, max(encash_cap, ZERO))
    return YearEndSplit(carry, encash, rest - encash)


@dataclass(frozen=True)
class EligibilityRules:
    balance_tracked: bool
    allowed_in_probation: bool
    gender: str  # any | female | male
    employment_types: tuple[str, ...]
    min_days_per_request: Decimal
    max_days_per_request: Decimal | None
    max_days_per_year: Decimal | None
    notice_days: int
    allow_negative_days: Decimal
    allow_backdated_days: int
    allow_half_day: bool


@dataclass(frozen=True)
class Applicant:
    gender: str
    employment_type: str
    on_probation: bool
    date_of_joining: dt.date


def validate_request(
    rules: EligibilityRules,
    applicant: Applicant,
    from_date: dt.date,
    days: Decimal,
    has_half_day: bool,
    today: dt.date,
    available: Decimal,
    used_this_year: Decimal,
) -> list[str]:
    """Human-readable reasons the request is not allowed (empty list = allowed).
    `available` = closing balance minus days in other pending requests."""
    errors: list[str] = []
    if rules.gender != "any" and applicant.gender != rules.gender:
        errors.append("This leave type is not available to you.")
    if rules.employment_types and applicant.employment_type not in rules.employment_types:
        errors.append("This leave type is not available for your employment type.")
    if applicant.on_probation and not rules.allowed_in_probation:
        errors.append("This leave type cannot be taken during probation.")
    if from_date < applicant.date_of_joining:
        errors.append("Leave cannot start before your date of joining.")
    if days <= 0:
        errors.append("The selected dates are all holidays or weekly offs.")
        return errors
    if has_half_day and not rules.allow_half_day:
        errors.append("Half days are not allowed for this leave type.")
    if days < rules.min_days_per_request:
        errors.append(f"At least {rules.min_days_per_request} day(s) per request.")
    if rules.max_days_per_request is not None and days > rules.max_days_per_request:
        errors.append(f"At most {rules.max_days_per_request} day(s) per request.")
    if rules.max_days_per_year is not None and used_this_year + days > rules.max_days_per_year:
        errors.append(f"At most {rules.max_days_per_year} day(s) per leave year.")
    if from_date >= today and (from_date - today).days < rules.notice_days:
        errors.append(f"Apply at least {rules.notice_days} day(s) in advance.")
    if (today - from_date).days > rules.allow_backdated_days:
        errors.append(
            f"Requests can start at most {rules.allow_backdated_days} day(s) in the past."
        )
    if rules.balance_tracked and days > available + rules.allow_negative_days:
        errors.append(f"Not enough balance: {available} day(s) available.")
    return errors
