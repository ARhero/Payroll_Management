"""Pure income-tax calculation on salary. No Django imports (import-linter enforces this).

All rates, slabs, limits and labels come in through the snapshot dataclasses; the only numbers
in this module are structural (0, 12 months, 100 for percentages).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from apps.core.money import Rounding, round_money

ZERO = Decimal("0")
HUNDRED = Decimal("100")
MONTHS_IN_YEAR = 12


# ---------------------------------------------------------------------------- rule snapshots
@dataclass(frozen=True)
class Slab:
    income_from: Decimal
    income_to: Decimal | None
    rate: Decimal


@dataclass(frozen=True)
class SurchargeBand:
    income_from: Decimal  # applies to income above this
    income_to: Decimal | None
    rate: Decimal


@dataclass(frozen=True)
class RegimeSnap:
    id: int
    version: int
    fy_start_year: int
    code: str  # old | new
    label: str
    standard_deduction: Decimal
    cess_rate: Decimal
    slabs: dict[
        str, tuple[Slab, ...]
    ]  # age band -> slabs ("any" or below_60 / 60_to_80 / above_80)
    surcharges: tuple[SurchargeBand, ...] = ()
    rebate_income_ceiling: Decimal | None = None
    rebate_max: Decimal = ZERO
    rebate_marginal_relief: bool = False
    surcharge_marginal_relief: bool = True
    taxable_rounding_multiple: int = 1
    tax_rounding_multiple: int = 1
    senior_age: int = 0  # 0 = no age-based slabs or limits
    super_senior_age: int = 0

    def ref(self) -> dict[str, Any]:
        return {"table": "tax_regime", "id": self.id, "version": self.version}


@dataclass(frozen=True)
class GroupSnap:
    id: int
    version: int
    code: str
    label: str
    max_amount: Decimal


@dataclass(frozen=True)
class HeadSnap:
    id: int
    version: int
    code: str
    name: str
    section_label: str
    kind: str  # deduction | exemption | auto
    allowed_regimes: str  # old | new | both
    group: str | None = None
    max_amount: Decimal | None = None
    senior_max_amount: Decimal | None = None
    senior_basis: str = "none"  # none | self | parents
    params: dict[str, Any] = field(default_factory=dict)

    def allowed(self, regime: str) -> bool:
        return self.allowed_regimes in ("both", regime)


# ---------------------------------------------------------------------------- inputs / outputs
@dataclass(frozen=True)
class SalaryFigures:
    """Annual salary figures for the FY (actuals so far + current month + projection)."""

    gross_taxable: Decimal  # taxable salary from this employer (excludes exempt heads)
    basic: Decimal = ZERO  # salary for HRA purposes (basic + DA forming part of retirement)
    hra_received: Decimal = ZERO
    months_with_hra: int = MONTHS_IN_YEAR
    employee_pf: Decimal = ZERO
    professional_tax: Decimal = ZERO


@dataclass(frozen=True)
class PreviousEmployer:
    taxable_salary: Decimal = ZERO
    provident_fund: Decimal = ZERO
    professional_tax: Decimal = ZERO
    tds: Decimal = ZERO


@dataclass(frozen=True)
class TaxInput:
    fy_start_year: int
    age: int | None
    salary: SalaryFigures
    claims: dict[str, Decimal] = field(default_factory=dict)  # head code -> amount claimed
    rent_paid: Decimal = ZERO
    rent_metro: bool = False
    parents_senior: bool = False
    previous: PreviousEmployer = field(default_factory=PreviousEmployer)
    tds_paid: Decimal = ZERO  # by this employer so far in the FY
    months_remaining: int = MONTHS_IN_YEAR  # including the current month


@dataclass(frozen=True)
class TaxLine:
    code: str
    label: str
    amount: Decimal
    section: str = ""


@dataclass(frozen=True)
class TaxResult:
    regime: str
    gross_salary: Decimal
    exemptions: Decimal
    standard_deduction: Decimal
    deductions: Decimal
    taxable_income: Decimal
    tax_on_income: Decimal
    rebate: Decimal
    surcharge: Decimal
    cess: Decimal
    total_tax: Decimal
    tds_till_date: Decimal
    balance_tax: Decimal
    months_remaining: int
    monthly_tds: Decimal
    lines: tuple[TaxLine, ...]
    rule_versions: dict[str, Any]


class TaxRuleError(ValueError):
    """The rules needed for a computation are missing or inconsistent."""


# ---------------------------------------------------------------------------- helpers
def age_band(age: int | None, regime: RegimeSnap) -> str:
    """Pick the slab set for an age; the thresholds are regime fields."""
    bands = regime.slabs
    if "any" in bands or age is None:
        return "any" if "any" in bands else "below_60"
    if regime.super_senior_age and age >= regime.super_senior_age and "above_80" in bands:
        return "above_80"
    if regime.senior_age and age >= regime.senior_age and "60_to_80" in bands:
        return "60_to_80"
    return "below_60"


def slab_tax(income: Decimal, slabs: tuple[Slab, ...]) -> Decimal:
    tax = ZERO
    for s in slabs:
        if income <= s.income_from:
            continue
        top = income if s.income_to is None else min(income, s.income_to)
        tax += (top - s.income_from) * s.rate / HUNDRED
    return tax


def round_to_multiple(amount: Decimal, multiple: int) -> Decimal:
    if multiple <= 1:
        return round_money(amount, Rounding.NEAREST_RUPEE)
    m = Decimal(multiple)
    return ((amount / m).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * m).quantize(
        Decimal("0.01")
    )


def _surcharge_rate(income: Decimal, bands: tuple[SurchargeBand, ...]) -> tuple[Decimal, Decimal]:
    """(rate, threshold) of the band the income falls in."""
    rate, threshold = ZERO, ZERO
    for b in bands:
        if income > b.income_from and (b.income_to is None or income <= b.income_to):
            rate, threshold = b.rate, b.income_from
    return rate, threshold


def tax_before_cess(
    income: Decimal, regime: RegimeSnap, slabs: tuple[Slab, ...]
) -> tuple[Decimal, Decimal, Decimal]:
    """(tax on income, rebate, surcharge) with rebate and surcharge marginal relief."""
    tax = slab_tax(income, slabs)
    rebate = ZERO
    ceiling = regime.rebate_income_ceiling
    if ceiling is not None and regime.rebate_max > 0:
        if income <= ceiling:
            rebate = min(tax, regime.rebate_max)
        elif regime.rebate_marginal_relief:
            # tax payable may not exceed the income above the rebate ceiling
            excess = income - ceiling
            if tax > excess:
                rebate = tax - excess
    net = tax - rebate
    rate, threshold = _surcharge_rate(income, regime.surcharges)
    surcharge = net * rate / HUNDRED
    if surcharge > 0 and regime.surcharge_marginal_relief:
        at_threshold_tax, at_rebate, at_surcharge = tax_before_cess(threshold, regime, slabs)
        limit = (at_threshold_tax - at_rebate + at_surcharge) + (income - threshold)
        surcharge = max(ZERO, min(surcharge, limit - net))
    return tax, rebate, surcharge


def _head_limit(head: HeadSnap, inp: TaxInput, senior_age: int) -> Decimal | None:
    senior = False
    if head.senior_basis == "self":
        senior = inp.age is not None and senior_age > 0 and inp.age >= senior_age
    elif head.senior_basis == "parents":
        senior = inp.parents_senior
    if senior and head.senior_max_amount is not None:
        return head.senior_max_amount
    return head.max_amount


def hra_exemption(inp: TaxInput, head: HeadSnap) -> tuple[Decimal, dict[str, str]]:
    """Least of: HRA received; rent paid less a % of salary; a % of salary (metro / non-metro)."""
    s = inp.salary
    if s.hra_received <= 0 or inp.rent_paid <= 0:
        return ZERO, {}
    p = head.params
    try:
        excess_rate = Decimal(str(p["rent_excess_over_salary_rate"]))
        city_rate = Decimal(str(p["metro_rate" if inp.rent_metro else "non_metro_rate"]))
    except KeyError as exc:
        raise TaxRuleError(f"HRA rule is missing {exc.args[0]}") from exc
    # rent and salary are compared over the months the employee received HRA
    share = Decimal(s.months_with_hra) / MONTHS_IN_YEAR
    rent = inp.rent_paid * share if share < 1 else inp.rent_paid
    a = s.hra_received
    b = max(ZERO, rent - s.basic * excess_rate / HUNDRED)
    c = s.basic * city_rate / HUNDRED
    value = min(a, b, c)
    return round_money(value, Rounding.NEAREST_RUPEE), {
        "hra_received": str(a),
        "rent_less_salary_share": str(round_money(b, Rounding.NEAREST_RUPEE)),
        "salary_share": str(round_money(c, Rounding.NEAREST_RUPEE)),
    }


# ---------------------------------------------------------------------------- main
def compute_tax(
    inp: TaxInput,
    regime: RegimeSnap,
    heads: tuple[HeadSnap, ...],
    groups: tuple[GroupSnap, ...] = (),
) -> TaxResult:
    if regime.fy_start_year != inp.fy_start_year:
        raise TaxRuleError("Regime rules are for a different financial year.")
    band = age_band(inp.age, regime)
    slabs = regime.slabs.get(band) or regime.slabs.get("any")
    if not slabs:
        raise TaxRuleError(f"No slabs for {regime.label} ({band}).")
    senior_age = regime.senior_age
    lines: list[TaxLine] = []
    versions: dict[str, Any] = {"regime": regime.ref(), "heads": {}, "groups": {}}

    gross = inp.salary.gross_taxable + inp.previous.taxable_salary
    lines.append(TaxLine("GROSS", "Salary from this employer", inp.salary.gross_taxable))
    if inp.previous.taxable_salary:
        lines.append(TaxLine("PREV", "Salary from previous employer", inp.previous.taxable_salary))

    by_code = {h.code: h for h in heads if h.allowed(regime.code)}
    exemptions = ZERO
    deductions = ZERO
    group_used: dict[str, Decimal] = {}
    group_limits = {g.code: g for g in groups}

    def claim(code: str) -> Decimal:
        return max(ZERO, inp.claims.get(code, ZERO))

    # exemptions from salary
    for head in sorted(by_code.values(), key=lambda h: h.code):
        if head.kind != "exemption":
            continue
        if head.code == "HRA":
            amount, detail = hra_exemption(inp, head)
        else:
            amount, detail = claim(head.code), {}
        limit = _head_limit(head, inp, senior_age)
        if limit is not None:
            amount = min(amount, limit)
        if amount > 0:
            exemptions += amount
            lines.append(TaxLine(head.code, head.name, amount, head.section_label))
            versions["heads"][head.code] = {"id": head.id, "version": head.version, **detail}

    standard = min(regime.standard_deduction, max(ZERO, gross - exemptions))
    lines.append(TaxLine("STD_DEDUCTION", "Standard deduction", standard))

    # automatic amounts from payroll
    auto = {
        "PF_EE": inp.salary.employee_pf + inp.previous.provident_fund,
        "PT": inp.salary.professional_tax + inp.previous.professional_tax,
    }
    for head in sorted(
        by_code.values(), key=lambda h: (h.kind != "auto", h.code)
    ):  # payroll amounts fill groups first
        if head.kind == "exemption":
            continue
        amount = auto.get(head.code, ZERO) if head.kind == "auto" else claim(head.code)
        limit = _head_limit(head, inp, senior_age)
        if limit is not None:
            amount = min(amount, limit)
        if head.group:
            g = group_limits.get(head.group)
            if g is None:
                raise TaxRuleError(f"Deduction group {head.group} is missing.")
            room = max(ZERO, g.max_amount - group_used.get(head.group, ZERO))
            amount = min(amount, room)
            group_used[head.group] = group_used.get(head.group, ZERO) + amount
            versions["groups"][g.code] = {"id": g.id, "version": g.version}
        if amount > 0:
            deductions += amount
            lines.append(TaxLine(head.code, head.name, amount, head.section_label))
            versions["heads"][head.code] = {"id": head.id, "version": head.version}

    taxable = max(ZERO, gross - exemptions - standard - deductions)
    taxable = round_to_multiple(taxable, regime.taxable_rounding_multiple)
    tax, rebate, surcharge = tax_before_cess(taxable, regime, slabs)
    cess = (tax - rebate + surcharge) * regime.cess_rate / HUNDRED
    total = round_to_multiple(tax - rebate + surcharge + cess, regime.tax_rounding_multiple)
    tax = round_money(tax, Rounding.NEAREST_RUPEE)
    rebate = round_money(rebate, Rounding.NEAREST_RUPEE)
    surcharge = round_money(surcharge, Rounding.NEAREST_RUPEE)
    cess = round_money(cess, Rounding.NEAREST_RUPEE)

    paid = inp.tds_paid + inp.previous.tds
    balance = max(ZERO, total - paid)
    months = max(1, inp.months_remaining)
    monthly = round_money(balance / months, Rounding.NEAREST_RUPEE)
    lines += [
        TaxLine("TAXABLE", "Taxable income", taxable),
        TaxLine("TAX", "Tax on income", tax),
        TaxLine("REBATE", "Rebate", rebate),
        TaxLine("SURCHARGE", "Surcharge", surcharge),
        TaxLine("CESS", "Health and education cess", cess),
        TaxLine("TOTAL", "Total tax for the year", total),
        TaxLine("PAID", "Tax deducted so far", paid),
    ]
    return TaxResult(
        regime=regime.code,
        gross_salary=gross,
        exemptions=exemptions,
        standard_deduction=standard,
        deductions=deductions,
        taxable_income=taxable,
        tax_on_income=tax,
        rebate=rebate,
        surcharge=surcharge,
        cess=cess,
        total_tax=total,
        tds_till_date=paid,
        balance_tax=balance,
        months_remaining=months,
        monthly_tds=monthly,
        lines=tuple(lines),
        rule_versions=versions,
    )


def compare(
    inp: TaxInput,
    regimes: dict[str, RegimeSnap],
    heads: tuple[HeadSnap, ...],
    groups: tuple[GroupSnap, ...] = (),
) -> dict[str, TaxResult]:
    """Both regimes side by side (ESS calculator)."""
    return {code: compute_tax(inp, r, heads, groups) for code, r in regimes.items()}


def to_json(result: TaxResult) -> dict[str, Any]:
    return {
        "regime": result.regime,
        "gross_salary": str(result.gross_salary),
        "exemptions": str(result.exemptions),
        "standard_deduction": str(result.standard_deduction),
        "deductions": str(result.deductions),
        "taxable_income": str(result.taxable_income),
        "tax_on_income": str(result.tax_on_income),
        "rebate": str(result.rebate),
        "surcharge": str(result.surcharge),
        "cess": str(result.cess),
        "total_tax": str(result.total_tax),
        "tds_till_date": str(result.tds_till_date),
        "balance_tax": str(result.balance_tax),
        "months_remaining": result.months_remaining,
        "monthly_tds": str(result.monthly_tds),
        "lines": [
            {"code": x.code, "label": x.label, "amount": str(x.amount), "section": x.section}
            for x in result.lines
        ],
        "rule_versions": result.rule_versions,
    }
