"""Pure statutory calculators: PF, ESI, professional tax, LWF and the Labour Codes wage test.

Inputs are rule *snapshots* (frozen dataclasses built from the rule tables); rates are
percentages as stored (12.0000 means 12%). No Django imports (import-linter contract).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from apps.core.money import ZERO, Rounding, round_money

HUNDRED = Decimal("100")


@dataclass(frozen=True)
class RuleRef:
    table: str
    id: int
    version: int

    def as_dict(self) -> dict[str, object]:
        return {"table": self.table, "id": self.id, "version": self.version}


def pct(amount: Decimal, rate: Decimal, rounding: str) -> Decimal:
    return round_money(amount * rate / HUNDRED, rounding)


# ============================================================================ PF
@dataclass(frozen=True)
class PFRuleSnap:
    ref: RuleRef
    employee_rate: Decimal
    employer_epf_rate: Decimal
    employer_eps_rate: Decimal
    edli_rate: Decimal
    admin_charge_rate: Decimal
    edli_admin_rate: Decimal
    wage_ceiling: Decimal
    eps_wage_ceiling: Decimal
    eps_age_limit: int
    rounding: str = Rounding.NEAREST_RUPEE


@dataclass(frozen=True)
class PFSettings:
    """Company choices: contribute on actual PF wages instead of the ceiling."""

    employee_on_actual: bool = False
    employer_on_actual: bool = False
    include_admin_charges: bool = True


@dataclass(frozen=True)
class PFResult:
    pf_wage: Decimal
    employee_wage: Decimal
    employer_wage: Decimal
    eps_wage: Decimal
    employee: Decimal
    employer_epf: Decimal
    employer_eps: Decimal
    edli: Decimal
    admin: Decimal
    ref: RuleRef | None

    @property
    def employer_total(self) -> Decimal:
        return self.employer_epf + self.employer_eps


NO_PF = PFResult(ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, None)


def compute_pf(
    pf_wage: Decimal, rule: PFRuleSnap, settings: PFSettings, age: int | None, applicable: bool
) -> PFResult:
    """Employee share on the (capped or actual) PF wage. Employer share at the same total
    rate, of which EPS takes its rate on wages up to the EPS ceiling (until the EPS age
    limit) and EPF gets the rest. EDLI on wages up to the ceiling; admin charges on PF wage."""
    if not applicable or pf_wage <= 0:
        return NO_PF
    capped = min(pf_wage, rule.wage_ceiling)
    employee_wage = pf_wage if settings.employee_on_actual else capped
    employer_wage = pf_wage if settings.employer_on_actual else capped
    employee = pct(employee_wage, rule.employee_rate, rule.rounding)
    employer_total = pct(
        employer_wage, rule.employer_epf_rate + rule.employer_eps_rate, rule.rounding
    )
    eps_eligible = age is None or age < rule.eps_age_limit
    eps_wage = min(employer_wage, rule.eps_wage_ceiling) if eps_eligible else ZERO
    eps = min(pct(eps_wage, rule.employer_eps_rate, rule.rounding), employer_total)
    edli = pct(capped, rule.edli_rate, rule.rounding)
    admin_rate = rule.admin_charge_rate + rule.edli_admin_rate
    admin = (
        pct(employer_wage, admin_rate, rule.rounding) if settings.include_admin_charges else ZERO
    )
    return PFResult(
        pf_wage=pf_wage,
        employee_wage=employee_wage,
        employer_wage=employer_wage,
        eps_wage=eps_wage,
        employee=employee,
        employer_epf=employer_total - eps,
        employer_eps=eps,
        edli=edli,
        admin=admin,
        ref=rule.ref,
    )


# ============================================================================ ESI
@dataclass(frozen=True)
class ESIRuleSnap:
    ref: RuleRef
    employee_rate: Decimal
    employer_rate: Decimal
    wage_ceiling: Decimal
    disabled_wage_ceiling: Decimal
    employee_exempt_daily_wage: Decimal
    contribution_period_start_months: tuple[int, ...]
    rounding: str = Rounding.UP_RUPEE


@dataclass(frozen=True)
class ESIResult:
    esi_wage: Decimal
    employee: Decimal
    employer: Decimal
    ref: RuleRef | None
    employee_exempt: bool = False


NO_ESI = ESIResult(ZERO, ZERO, ZERO, None)


def esi_ceiling(rule: ESIRuleSnap, disabled: bool) -> Decimal:
    return rule.disabled_wage_ceiling if disabled else rule.wage_ceiling


def esi_eligible_wage(monthly_wage_rate: Decimal, rule: ESIRuleSnap, disabled: bool) -> bool:
    """Coverage test on the full monthly wage rate (not the prorated amount)."""
    return monthly_wage_rate <= esi_ceiling(rule, disabled)


def contribution_period_start(year: int, month: int, rule: ESIRuleSnap) -> tuple[int, int]:
    """Start (year, month) of the ESI contribution period containing (year, month)."""
    starts = sorted(rule.contribution_period_start_months)
    candidates = [(year, m) for m in starts if m <= month] or [(year - 1, starts[-1])]
    return max(candidates)


def compute_esi(
    esi_wage: Decimal, rule: ESIRuleSnap, covered: bool, paid_days: Decimal
) -> ESIResult:
    """`covered` is decided once per contribution period by the caller (an employee covered at
    the period start stays covered for the whole period even if wages rise)."""
    if not covered or esi_wage <= 0:
        return NO_ESI
    daily = esi_wage / paid_days if paid_days > 0 else ZERO
    exempt = daily <= rule.employee_exempt_daily_wage
    employee = ZERO if exempt else pct(esi_wage, rule.employee_rate, rule.rounding)
    employer = pct(esi_wage, rule.employer_rate, rule.rounding)
    return ESIResult(esi_wage, employee, employer, rule.ref, exempt)


# ============================================================================ PT
@dataclass(frozen=True)
class PTSlabSnap:
    ref: RuleRef
    gender: str
    basis: str
    wage_from: Decimal
    wage_to: Decimal | None
    amount: Decimal
    month_overrides: dict[str, Decimal] = field(default_factory=dict)
    deduction_months: tuple[int, ...] = ()


@dataclass(frozen=True)
class PTResult:
    wage: Decimal
    amount: Decimal
    ref: RuleRef | None


def compute_pt(
    wage: Decimal, slabs: Sequence[PTSlabSnap], month: int, gender: str, applicable: bool = True
) -> PTResult:
    """Pick the slab for the employee's gender (falling back to `any`) that contains the wage.
    Half-yearly slabs compare six months' wages and deduct only in their deduction months."""
    if not applicable or not slabs:
        return PTResult(wage, ZERO, None)
    specific = [s for s in slabs if s.gender == gender]
    candidates = specific or [s for s in slabs if s.gender == "any"]
    for slab in candidates:
        if slab.deduction_months and month not in slab.deduction_months:
            continue
        basis_wage = wage * 6 if slab.basis == "half_yearly" else wage
        if basis_wage >= slab.wage_from and (slab.wage_to is None or basis_wage <= slab.wage_to):
            amount = slab.month_overrides.get(str(month), slab.amount)
            return PTResult(wage, Decimal(amount), slab.ref)
    return PTResult(wage, ZERO, None)


# ============================================================================ LWF
@dataclass(frozen=True)
class LWFRuleSnap:
    ref: RuleRef
    wage_from: Decimal
    wage_to: Decimal | None
    basis: str
    employee_value: Decimal
    employer_value: Decimal
    employee_cap: Decimal | None
    employer_cap: Decimal | None
    deduction_months: tuple[int, ...] = ()


@dataclass(frozen=True)
class LWFResult:
    employee: Decimal
    employer: Decimal
    ref: RuleRef | None


NO_LWF = LWFResult(ZERO, ZERO, None)


def _cap(value: Decimal, cap: Decimal | None) -> Decimal:
    return min(value, cap) if cap is not None else value


def compute_lwf(
    wage: Decimal, rules: Sequence[LWFRuleSnap], month: int, applicable: bool = True
) -> LWFResult:
    if not applicable:
        return NO_LWF
    for rule in rules:
        if rule.deduction_months and month not in rule.deduction_months:
            continue
        if wage < rule.wage_from or (rule.wage_to is not None and wage > rule.wage_to):
            continue
        if rule.basis == "percent":
            ee = _cap(pct(wage, rule.employee_value, Rounding.NEAREST_RUPEE), rule.employee_cap)
            er = _cap(pct(wage, rule.employer_value, Rounding.NEAREST_RUPEE), rule.employer_cap)
        else:
            ee = round_money(rule.employee_value, Rounding.PAISE)
            er = round_money(rule.employer_value, Rounding.PAISE)
        return LWFResult(ee, er, rule.ref)
    return NO_LWF


# ============================================================================ Labour Codes
@dataclass(frozen=True)
class WageDefinitionSnap:
    ref: RuleRef
    exclusion_cap_percent: Decimal


def labour_code_wage(
    total_remuneration: Decimal, wage_components: Decimal, rule: WageDefinitionSnap
) -> Decimal:
    """Code on Wages: if excluded components exceed the cap % of total remuneration, the
    excess is added back to wages."""
    excluded = total_remuneration - wage_components
    allowed = total_remuneration * rule.exclusion_cap_percent / HUNDRED
    if excluded > allowed:
        return round_money(wage_components + (excluded - allowed), Rounding.PAISE)
    return wage_components
