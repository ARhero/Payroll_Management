"""CTC breakup: turn an annual CTC and a salary structure into monthly component amounts.

Employer PF and ESI contributions are part of CTC; the balancing component (e.g. Special
Allowance) takes whatever is left. Because employer ESI depends on gross, which depends on the
balancing component, the balance is found by fixed-point iteration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from apps.core.money import PAISE, ZERO, round_money
from apps.statutory import engine as stat

from . import formula
from .types import EARNING, REIMBURSEMENT, ComponentDef

TWELVE = Decimal("12")
HUNDRED = Decimal("100")


class StructureError(ValueError):
    pass


@dataclass(frozen=True)
class StructureLine:
    component: ComponentDef
    calc_type: str  # fixed | percent_of_ctc | percent_of_component | formula | balancing
    value: Decimal = ZERO
    base_code: str | None = None
    formula: str = ""


@dataclass(frozen=True)
class BreakupContext:
    pf_rule: stat.PFRuleSnap | None
    esi_rule: stat.ESIRuleSnap | None
    pf_settings: stat.PFSettings = field(default_factory=stat.PFSettings)
    pf_applicable: bool = True
    esi_enabled: bool = True
    esi_disabled_person: bool = False
    age: int | None = None
    wage_rule: stat.WageDefinitionSnap | None = None
    apply_labour_code_wage: bool = False


@dataclass(frozen=True)
class BreakupLine:
    component: ComponentDef
    monthly: Decimal
    annual: Decimal


@dataclass(frozen=True)
class EmployerLine:
    code: str
    name: str
    monthly: Decimal
    annual: Decimal


@dataclass(frozen=True)
class Breakup:
    lines: tuple[BreakupLine, ...]
    employer: tuple[EmployerLine, ...]
    monthly_ctc: Decimal
    monthly_gross: Decimal
    warnings: tuple[str, ...]


def _dependencies(line: StructureLine) -> set[str]:
    if line.calc_type == "percent_of_component" and line.base_code:
        return {line.base_code}
    if line.calc_type == "formula":
        try:
            return formula.variables(line.formula) - {"CTC", "CTC_ANNUAL"}
        except formula.FormulaError as exc:
            raise StructureError(f"{line.component.code}: {exc}") from exc
    return set()


def order_lines(lines: list[StructureLine]) -> list[StructureLine]:
    """Topological order of non-balancing lines; rejects unknown references and cycles."""
    by_code = {line.component.code: line for line in lines}
    balancing = {line.component.code for line in lines if line.calc_type == "balancing"}
    if len(balancing) > 1:
        raise StructureError("Only one component can be the balancing component.")
    ordered: list[StructureLine] = []
    state: dict[str, str] = {}

    def visit(code: str, chain: tuple[str, ...]) -> None:
        if state.get(code) == "done":
            return
        if state.get(code) == "visiting":
            raise StructureError(f"Circular reference: {' -> '.join((*chain, code))}")
        line = by_code[code]
        state[code] = "visiting"
        for dep in _dependencies(line):
            if dep in balancing:
                raise StructureError(f"{code} cannot depend on the balancing component {dep}.")
            if dep not in by_code:
                raise StructureError(f"{code} refers to unknown component {dep}.")
            visit(dep, (*chain, code))
        state[code] = "done"
        ordered.append(line)

    for line in lines:
        if line.calc_type != "balancing":
            visit(line.component.code, ())
    return ordered


def _value(
    line: StructureLine, monthly_ctc: Decimal, annual_ctc: Decimal, known: dict[str, Decimal]
) -> Decimal:
    if line.calc_type == "fixed":
        raw = line.value
    elif line.calc_type == "percent_of_ctc":
        raw = monthly_ctc * line.value / HUNDRED
    elif line.calc_type == "percent_of_component":
        raw = known[line.base_code or ""] * line.value / HUNDRED
    elif line.calc_type == "formula":
        try:
            raw = formula.evaluate(
                line.formula, {"CTC": monthly_ctc, "CTC_ANNUAL": annual_ctc, **known}
            )
        except formula.FormulaError as exc:
            raise StructureError(f"{line.component.code}: {exc}") from exc
    else:  # pragma: no cover - balancing handled by caller
        raise StructureError(f"Unknown calculation type {line.calc_type}")
    return round_money(max(raw, ZERO), line.component.rounding)


def employer_contributions(
    amounts: dict[str, Decimal], components: dict[str, ComponentDef], ctx: BreakupContext
) -> tuple[stat.PFResult, stat.ESIResult]:
    earnings = {c: a for c, a in amounts.items() if components[c].kind == EARNING}
    pf_wage = sum((a for c, a in earnings.items() if components[c].in_pf_wage), ZERO)
    if ctx.apply_labour_code_wage and ctx.wage_rule is not None:
        total = sum(earnings.values(), ZERO)
        code_wage = sum((a for c, a in earnings.items() if components[c].in_labour_code_wage), ZERO)
        pf_wage = stat.labour_code_wage(total, code_wage, ctx.wage_rule)
    pf = (
        stat.compute_pf(pf_wage, ctx.pf_rule, ctx.pf_settings, ctx.age, ctx.pf_applicable)
        if ctx.pf_rule
        else stat.NO_PF
    )
    esi = stat.NO_ESI
    if ctx.esi_rule and ctx.esi_enabled:
        esi_wage = sum((a for c, a in earnings.items() if components[c].in_esi_wage), ZERO)
        if esi_wage > 0 and stat.esi_eligible_wage(esi_wage, ctx.esi_rule, ctx.esi_disabled_person):
            esi = stat.compute_esi(esi_wage, ctx.esi_rule, True, Decimal("30"))
    return pf, esi


def compute_breakup(
    lines: list[StructureLine], annual_ctc: Decimal, ctx: BreakupContext
) -> Breakup:
    if annual_ctc <= 0:
        raise StructureError("CTC must be more than zero.")
    monthly_ctc = round_money(annual_ctc / TWELVE, "paise")
    components = {line.component.code: line.component for line in lines}
    amounts: dict[str, Decimal] = {}
    for line in order_lines(lines):
        amounts[line.component.code] = _value(line, monthly_ctc, annual_ctc, amounts)
    balancing = next((line for line in lines if line.calc_type == "balancing"), None)
    warnings: list[str] = []

    def in_ctc(values: dict[str, Decimal]) -> Decimal:
        return sum(
            (a for c, a in values.items() if components[c].kind in (EARNING, REIMBURSEMENT)), ZERO
        )

    pf, esi = employer_contributions(amounts, components, ctx)
    if balancing is not None:
        code = balancing.component.code
        amounts[code] = ZERO
        for _ in range(60):
            employer = pf.employer_total + esi.employer
            new_balance = monthly_ctc - in_ctc(amounts) + amounts[code] - employer
            if abs(new_balance - amounts[code]) < PAISE:
                amounts[code] = new_balance
                break
            amounts[code] = new_balance
            pf, esi = employer_contributions(amounts, components, ctx)
        else:
            warnings.append("The breakup did not settle (ESI coverage changes near the ceiling).")
        pf, esi = employer_contributions(amounts, components, ctx)
        amounts[code] = (
            monthly_ctc - (in_ctc(amounts) - amounts[code]) - pf.employer_total - esi.employer
        )
        if amounts[code] < 0:
            warnings.append(
                f"CTC is too low for this structure: {balancing.component.name} would be negative."
            )
    else:
        gap = monthly_ctc - in_ctc(amounts) - pf.employer_total - esi.employer
        if abs(gap) >= Decimal("1"):
            warnings.append(
                f"Components add up to ₹{gap} {'less' if gap > 0 else 'more'} than CTC."
            )

    employer_lines: list[EmployerLine] = []
    for code, name, monthly in (
        ("PF_ER", "Employer PF", pf.employer_total),
        ("ESI_ER", "Employer ESI", esi.employer),
    ):
        if monthly:
            employer_lines.append(EmployerLine(code, name, monthly, monthly * TWELVE))

    result_lines: list[BreakupLine] = []
    annual_others = ZERO
    for line in lines:
        code = line.component.code
        monthly = amounts.get(code, ZERO)
        if line.calc_type == "balancing":
            continue
        annual = monthly * TWELVE
        if line.component.kind in (EARNING, REIMBURSEMENT):
            annual_others += annual
        result_lines.append(BreakupLine(line.component, monthly, annual))
    if balancing is not None:
        monthly = amounts[balancing.component.code]
        employer_annual = sum((e.annual for e in employer_lines), ZERO)
        result_lines.append(
            BreakupLine(balancing.component, monthly, annual_ctc - annual_others - employer_annual)
        )
    result_lines.sort(key=lambda b: (b.component.order, b.component.code))
    gross = sum((b.monthly for b in result_lines if b.component.kind == EARNING), ZERO)
    return Breakup(tuple(result_lines), tuple(employer_lines), monthly_ctc, gross, tuple(warnings))
