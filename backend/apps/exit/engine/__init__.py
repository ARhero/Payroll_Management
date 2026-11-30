"""Pure full & final settlement arithmetic. No Django imports (import-linter).

Statutory pieces (gratuity, bonus, TDS) are computed by their own engines and passed in; this
module adds notice pay / recovery, leave encashment, recoveries and manual items.
"""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from apps.core.money import Rounding, round_money

ZERO = Decimal("0")
EARNING = "earning"
DEDUCTION = "deduction"


@dataclass(frozen=True)
class ManualItem:
    code: str
    label: str
    kind: str
    amount: Decimal
    taxable: bool = False


@dataclass(frozen=True)
class FnFInput:
    resignation_date: dt.date
    last_working_day: dt.date
    notice_required_days: int
    notice_waived: bool
    recover_shortfall: bool
    notice_monthly_wage: Decimal
    notice_divisor_days: int  # 0 = calendar days of the last month
    encashable_leave_days: Decimal
    encash_monthly_wage: Decimal
    encash_divisor_days: int
    gratuity: Decimal = ZERO
    bonus: Decimal = ZERO
    reimbursements: Decimal = ZERO
    loan_outstanding: Decimal = ZERO
    clearance_recovery: Decimal = ZERO
    manual: tuple[ManualItem, ...] = ()


@dataclass(frozen=True)
class FnFLine:
    code: str
    label: str
    kind: str
    amount: Decimal
    taxable: bool = False
    meta: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class FnFResult:
    lines: tuple[FnFLine, ...]
    notice_served_days: int
    notice_shortfall_days: int
    gross_earnings: Decimal
    taxable_earnings: Decimal
    total_deductions: Decimal
    net_before_tds: Decimal


def served_days(resignation: dt.date, last_day: dt.date) -> int:
    return max(0, (last_day - resignation).days + 1)


def per_day(monthly: Decimal, divisor: int, month_of: dt.date) -> Decimal:
    days = divisor or calendar.monthrange(month_of.year, month_of.month)[1]
    return monthly / days


def compute(inp: FnFInput) -> FnFResult:
    if inp.last_working_day < inp.resignation_date:
        raise ValueError("The last working day is before the resignation date.")
    lines: list[FnFLine] = []
    served = served_days(inp.resignation_date, inp.last_working_day)
    shortfall = max(0, inp.notice_required_days - served)

    if shortfall and inp.recover_shortfall and not inp.notice_waived:
        rate = per_day(inp.notice_monthly_wage, inp.notice_divisor_days, inp.last_working_day)
        amount = round_money(rate * shortfall, Rounding.NEAREST_RUPEE)
        lines.append(
            FnFLine(
                "NOTICE_RECOVERY",
                f"Notice period shortfall ({shortfall} days)",
                DEDUCTION,
                amount,
                meta={"days": str(shortfall), "per_day": str(round_money(rate, Rounding.PAISE))},
            )
        )
    if inp.encashable_leave_days > 0:
        rate = per_day(inp.encash_monthly_wage, inp.encash_divisor_days, inp.last_working_day)
        amount = round_money(rate * inp.encashable_leave_days, Rounding.NEAREST_RUPEE)
        lines.append(
            FnFLine(
                "LEAVE_ENCASH",
                f"Leave encashment ({inp.encashable_leave_days.normalize()} days)",
                EARNING,
                amount,
                taxable=True,
                meta={
                    "days": str(inp.encashable_leave_days),
                    "per_day": str(round_money(rate, Rounding.PAISE)),
                },
            )
        )
    if inp.gratuity > 0:
        lines.append(FnFLine("GRATUITY", "Gratuity", EARNING, inp.gratuity, taxable=True))
    if inp.bonus > 0:
        lines.append(
            FnFLine("BONUS", "Statutory bonus (year to date)", EARNING, inp.bonus, taxable=True)
        )
    if inp.reimbursements > 0:
        lines.append(
            FnFLine("REIMBURSEMENT", "Approved claims not yet paid", EARNING, inp.reimbursements)
        )
    if inp.loan_outstanding > 0:
        lines.append(FnFLine("LOAN", "Loan / advance outstanding", DEDUCTION, inp.loan_outstanding))
    if inp.clearance_recovery > 0:
        lines.append(
            FnFLine("CLEARANCE", "Recoveries from clearance", DEDUCTION, inp.clearance_recovery)
        )
    for m in inp.manual:
        if m.amount <= 0:
            raise ValueError(f"{m.label}: amount must be more than zero.")
        if m.kind not in (EARNING, DEDUCTION):
            raise ValueError(f"{m.label}: kind must be earning or deduction.")
        lines.append(
            FnFLine(
                m.code, m.label, m.kind, m.amount, m.taxable and m.kind == EARNING, {"manual": "1"}
            )
        )

    gross = sum((ln.amount for ln in lines if ln.kind == EARNING), ZERO)
    taxable = sum((ln.amount for ln in lines if ln.kind == EARNING and ln.taxable), ZERO)
    deductions = sum((ln.amount for ln in lines if ln.kind == DEDUCTION), ZERO)
    return FnFResult(
        lines=tuple(lines),
        notice_served_days=served,
        notice_shortfall_days=shortfall,
        gross_earnings=gross,
        taxable_earnings=taxable,
        total_deductions=deductions,
        net_before_tds=gross - deductions,
    )
