"""Pure compliance calculations: due-date calendar, statutory bonus, gratuity.

No Django imports (import-linter). Rule values arrive in frozen snapshots; the numbers in this
module are calendar structure only (12 months, 1 April start of the financial year).
"""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from apps.core.money import Rounding, round_money

ZERO = Decimal("0")
HUNDRED = Decimal("100")
FY_FIRST_MONTH = 4


class RuleError(ValueError):
    pass


# ---------------------------------------------------------------------------- calendar
@dataclass(frozen=True)
class Obligation:
    period_start: dt.date
    period_end: dt.date
    due: dt.date


def _month_end(year: int, month: int) -> dt.date:
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def _add_month(year: int, month: int, n: int = 1) -> tuple[int, int]:
    index = year * 12 + month - 1 + n
    return index // 12, index % 12 + 1


def _md_after(md: str, after: dt.date) -> dt.date:
    """The first date with month-day `MM-DD` falling after `after`."""
    month, day = (int(p) for p in md.split("-"))
    candidate = dt.date(after.year, month, min(day, calendar.monthrange(after.year, month)[1]))
    if candidate <= after:
        candidate = dt.date(
            after.year + 1, month, min(day, calendar.monthrange(after.year + 1, month)[1])
        )
    return candidate


def fy_months(fy: int) -> list[tuple[int, int]]:
    return [_add_month(fy, FY_FIRST_MONTH, i) for i in range(12)]


def obligations(frequency: str, rule: dict[str, Any], fy: int) -> list[Obligation]:
    """Periods falling in financial year `fy` and their due dates."""
    out: list[Obligation] = []
    if frequency == "monthly":
        overrides = rule.get("month_overrides", {})
        for year, month in fy_months(fy):
            end = _month_end(year, month)
            if str(month) in overrides:
                due = _md_after(overrides[str(month)], end)
            else:
                ny, nm = _add_month(year, month)
                day = rule.get("day")
                if day == "last":
                    due = _month_end(ny, nm)
                elif isinstance(day, int):
                    due = dt.date(ny, nm, min(day, calendar.monthrange(ny, nm)[1]))
                else:
                    raise RuleError("Monthly due-date rule needs a day.")
            out.append(Obligation(dt.date(year, month, 1), end, due))
    elif frequency == "quarterly":
        quarters = rule.get("quarters") or {}
        months = fy_months(fy)
        for q in range(4):
            (sy, sm), (ey, em) = months[q * 3], months[q * 3 + 2]
            end = _month_end(ey, em)
            if str(q + 1) not in quarters:
                raise RuleError(f"Quarter {q + 1} has no due date.")
            out.append(Obligation(dt.date(sy, sm, 1), end, _md_after(quarters[str(q + 1)], end)))
    elif frequency == "half_yearly":
        for period in rule.get("periods") or []:
            period_months = list(period["months"])
            # place the period so that it falls inside (or ends inside) the FY
            first = period_months[0]
            start_year = fy if first >= FY_FIRST_MONTH else fy + 1
            sy, sm = start_year, first
            ey, em = _add_month(sy, sm, len(period_months) - 1)
            end = _month_end(ey, em)
            out.append(Obligation(dt.date(sy, sm, 1), end, _md_after(period["due"], end)))
        out.sort(key=lambda o: o.period_start)
    elif frequency == "annual":
        if rule.get("period") == "calendar":
            start, end = dt.date(fy, 1, 1), dt.date(fy, 12, 31)
        else:
            start, end = dt.date(fy, FY_FIRST_MONTH, 1), dt.date(fy + 1, 3, 31)
        out.append(Obligation(start, end, _md_after(rule["due"], end)))
    else:
        raise RuleError(f"Unknown frequency {frequency}.")
    return out


def status_of(obligation: Obligation, filing_status: str | None, today: dt.date) -> str:
    """not_due | due | overdue | generated | filed | paid."""
    if filing_status in ("filed", "paid"):
        return filing_status
    if today > obligation.due:
        return "overdue"
    if filing_status == "generated":
        return "generated"
    return "due" if today > obligation.period_end else "not_due"


# ---------------------------------------------------------------------------- bonus
@dataclass(frozen=True)
class BonusRuleSnap:
    id: int
    version: int
    eligibility_wage_ceiling: Decimal
    calculation_wage_ceiling: Decimal
    min_percent: Decimal
    max_percent: Decimal
    min_days_worked: int

    def ref(self) -> dict[str, Any]:
        return {"table": "bonus_rule", "id": self.id, "version": self.version}


@dataclass(frozen=True)
class BonusMonth:
    period: str  # YYYY-MM
    bonus_wage: Decimal  # wages earned in the month counting for bonus (basic + DA style heads)
    full_month_wage: Decimal  # monthly rate, for the eligibility test
    paid_days: Decimal


@dataclass(frozen=True)
class BonusResult:
    eligible: bool
    reason: str
    days_worked: Decimal
    wage_ceiling: Decimal
    months: tuple[dict[str, str], ...]
    bonus_wages: Decimal
    percent: Decimal
    amount: Decimal
    rule: dict[str, Any] = field(default_factory=dict)


def compute_bonus(
    months: tuple[BonusMonth, ...],
    rule: BonusRuleSnap,
    percent: Decimal,
    minimum_wage: Decimal | None = None,
) -> BonusResult:
    """Bonus for one employee for one accounting year.

    A month counts when the employee's monthly wage rate is within the eligibility ceiling;
    the wage counted is capped at the calculation ceiling (or the minimum wage, if higher)
    and pro-rated by what was actually earned that month."""
    if not rule.min_percent <= percent <= rule.max_percent:
        raise RuleError(
            f"Bonus must be between {rule.min_percent.normalize()}% and "
            f"{rule.max_percent.normalize()}%."
        )
    ceiling = max(rule.calculation_wage_ceiling, minimum_wage or ZERO)
    days = sum((m.paid_days for m in months), ZERO)
    detail = []
    counted = ZERO
    for m in months:
        if m.full_month_wage > rule.eligibility_wage_ceiling or m.full_month_wage <= 0:
            detail.append({"period": m.period, "wage": "0", "note": "above eligibility ceiling"})
            continue
        share = m.bonus_wage / m.full_month_wage if m.full_month_wage else ZERO
        wage = round_money(
            min(m.full_month_wage, ceiling) * min(share, Decimal("1")), Rounding.PAISE
        )
        counted += wage
        detail.append({"period": m.period, "wage": str(wage), "note": ""})
    if days < rule.min_days_worked:
        reason = f"Worked {days} days; at least {rule.min_days_worked} needed."
        return BonusResult(
            False, reason, days, ceiling, tuple(detail), ZERO, percent, ZERO, rule.ref()
        )
    if counted == 0:
        return BonusResult(
            False,
            "Wage above the eligibility ceiling all year.",
            days,
            ceiling,
            tuple(detail),
            ZERO,
            percent,
            ZERO,
            rule.ref(),
        )
    amount = round_money(counted * percent / HUNDRED, Rounding.NEAREST_RUPEE)
    return BonusResult(True, "", days, ceiling, tuple(detail), counted, percent, amount, rule.ref())


# ---------------------------------------------------------------------------- gratuity
@dataclass(frozen=True)
class GratuityRuleSnap:
    id: int
    version: int
    min_years: Decimal
    min_years_fixed_term: Decimal | None
    days_numerator: int
    days_denominator: int
    max_amount: Decimal
    round_up_after_months: int

    def ref(self) -> dict[str, Any]:
        return {"table": "gratuity_rule", "id": self.id, "version": self.version}


@dataclass(frozen=True)
class GratuityResult:
    service_years: Decimal  # actual, to two decimals
    counted_years: int
    eligible: bool
    wage: Decimal
    amount: Decimal  # payable if the employee left on the date (0 when not eligible)
    liability: Decimal  # accrued liability for provisioning (ignores eligibility)
    capped: bool
    rule: dict[str, Any]


def service(join: dt.date, on: dt.date) -> tuple[int, int, int]:
    """(years, months, days) of service from `join` to `on` inclusive of the joining day."""
    if on < join:
        return 0, 0, 0
    end = on + dt.timedelta(days=1)
    years = end.year - join.year
    months = end.month - join.month
    days = end.day - join.day
    if days < 0:
        months -= 1
        py, pm = _add_month(end.year, end.month, -1)
        days += calendar.monthrange(py, pm)[1]
    if months < 0:
        years -= 1
        months += 12
    return years, months, days


def compute_gratuity(
    join: dt.date,
    on: dt.date,
    monthly_wage: Decimal,
    rule: GratuityRuleSnap,
    fixed_term: bool = False,
) -> GratuityResult:
    years, months, days = service(join, on)
    actual = (Decimal(years) + (Decimal(months) + Decimal(days) / 30) / 12).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    # a part year of more than `round_up_after_months` months counts as a full year
    counted = years + (1 if (months, days) > (rule.round_up_after_months, 0) else 0)
    threshold = (
        rule.min_years_fixed_term if fixed_term and rule.min_years_fixed_term else rule.min_years
    )
    eligible = actual >= threshold
    raw = monthly_wage * rule.days_numerator * counted / rule.days_denominator
    liability = round_money(min(raw, rule.max_amount), Rounding.NEAREST_RUPEE)
    return GratuityResult(
        service_years=actual,
        counted_years=counted,
        eligible=eligible,
        wage=monthly_wage,
        amount=liability if eligible else ZERO,
        liability=liability,
        capped=raw > rule.max_amount,
        rule=rule.ref(),
    )
