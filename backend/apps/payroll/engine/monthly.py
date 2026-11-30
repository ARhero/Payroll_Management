"""Monthly payroll calculation for one employee. Pure and deterministic: the same `MonthInput`,
`Options` and `Rules` always give the same `MonthResult`, so any month can be recomputed from
its stored snapshot (used for arrears and audits).

Order: earnings (prorated) -> overtime -> one-time items -> statutory (PF, ESI, PT, LWF) ->
TDS -> other deductions -> loan EMIs (skipped if pay is short) -> net rounding.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from apps.core.money import ZERO, Rounding, round_money
from apps.statutory import engine as stat

from .types import (
    DEDUCTION,
    EARNING,
    EMPLOYER,
    REIMBURSEMENT,
    ROUNDING,
    ComponentDef,
    component_from,
    decimal,
    to_jsonable,
)

SYSTEM_NAMES = {
    "PF_EE": "Provident Fund",
    "ESI_EE": "ESI",
    "PT": "Professional Tax",
    "LWF_EE": "Labour Welfare Fund",
    "TDS": "Income Tax (TDS)",
    "LOAN": "Loan / advance recovery",
    "NET_ROUND": "Net pay rounding",
    "PF_EPF_ER": "Employer EPF",
    "PF_EPS_ER": "Employer EPS (pension)",
    "PF_EDLI_ER": "EDLI",
    "PF_ADMIN_ER": "PF admin charges",
    "ESI_ER": "Employer ESI",
    "LWF_ER": "Employer LWF",
}
ORDER = {
    "PF_EE": 500,
    "ESI_EE": 510,
    "PT": 520,
    "LWF_EE": 530,
    "TDS": 540,
    "LOAN": 600,
    "NET_ROUND": 900,
    "PF_EPF_ER": 700,
    "PF_EPS_ER": 710,
    "PF_EDLI_ER": 720,
    "PF_ADMIN_ER": 730,
    "ESI_ER": 740,
    "LWF_ER": 750,
}


# ============================================================================ inputs
@dataclass(frozen=True)
class SalaryAmount:
    component: ComponentDef
    monthly: Decimal


@dataclass(frozen=True)
class SalarySegment:
    """Part of the month covered by one salary record (mid-month revisions give two)."""

    salary_id: int
    days: int
    amounts: tuple[SalaryAmount, ...]


@dataclass(frozen=True)
class OneTime:
    component: ComponentDef
    amount: Decimal
    source: str  # "adjustment:12", "claim:5", ...


@dataclass(frozen=True)
class LoanDue:
    emi_id: int
    loan_id: int
    amount: Decimal


@dataclass(frozen=True)
class ArrearItem:
    """A difference for a past month, already computed (earnings and PF/ESI shares)."""

    code: str
    name: str
    kind: str
    amount: Decimal
    for_period: str  # "2026-09"


@dataclass(frozen=True)
class Profile:
    pf_applicable: bool = True
    esi_covered: bool = False
    pt_applicable: bool = True
    lwf_applicable: bool = True
    age: int | None = None
    gender: str = "any"
    state: str = ""


@dataclass(frozen=True)
class MonthInput:
    employee_id: int
    period: str  # "2026-11"
    days_in_period: int
    paid_days: Decimal
    lop_days: Decimal
    segments: tuple[SalarySegment, ...]
    profile: Profile
    one_time: tuple[OneTime, ...] = ()
    overtime_hours: Decimal = ZERO
    overtime_component: ComponentDef | None = None
    loans: tuple[LoanDue, ...] = ()
    arrears: tuple[ArrearItem, ...] = ()
    tds: Decimal = ZERO
    tds_rule: dict[str, Any] | None = None

    @property
    def month(self) -> int:
        return int(self.period[5:7])

    def to_json(self) -> dict[str, Any]:
        return to_jsonable(self)

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> MonthInput:
        return cls(
            employee_id=d["employee_id"],
            period=d["period"],
            days_in_period=d["days_in_period"],
            paid_days=decimal(d["paid_days"]),
            lop_days=decimal(d["lop_days"]),
            segments=tuple(
                SalarySegment(
                    s["salary_id"],
                    s["days"],
                    tuple(
                        SalaryAmount(component_from(a["component"]), decimal(a["monthly"]))
                        for a in s["amounts"]
                    ),
                )
                for s in d["segments"]
            ),
            profile=Profile(**d["profile"]),
            one_time=tuple(
                OneTime(component_from(o["component"]), decimal(o["amount"]), o["source"])
                for o in d["one_time"]
            ),
            overtime_hours=decimal(d["overtime_hours"]),
            overtime_component=(
                component_from(d["overtime_component"]) if d["overtime_component"] else None
            ),
            loans=tuple(
                LoanDue(lo["emi_id"], lo["loan_id"], decimal(lo["amount"])) for lo in d["loans"]
            ),
            arrears=tuple(
                ArrearItem(a["code"], a["name"], a["kind"], decimal(a["amount"]), a["for_period"])
                for a in d["arrears"]
            ),
            tds=decimal(d["tds"]),
            tds_rule=d.get("tds_rule"),
        )


@dataclass(frozen=True)
class Options:
    pf: stat.PFSettings = field(default_factory=stat.PFSettings)
    pf_enabled: bool = True
    esi_enabled: bool = True
    pt_enabled: bool = True
    lwf_enabled: bool = True
    apply_labour_code_wage: bool = False
    proration: str = "calendar"  # calendar | fixed
    fixed_divisor_days: int = 30
    net_rounding: str = Rounding.NEAREST_RUPEE
    overtime_multiplier: Decimal = Decimal("2")
    overtime_divisor_days: int = 26
    overtime_hours_per_day: Decimal = Decimal("8")


@dataclass(frozen=True)
class Rules:
    pf: stat.PFRuleSnap | None = None
    esi: stat.ESIRuleSnap | None = None
    pt: tuple[stat.PTSlabSnap, ...] = ()
    lwf: tuple[stat.LWFRuleSnap, ...] = ()
    wage_definition: stat.WageDefinitionSnap | None = None


# ============================================================================ outputs
@dataclass(frozen=True)
class Line:
    code: str
    name: str
    kind: str
    amount: Decimal
    order: int = 100
    basis: Decimal | None = None
    rule: dict[str, Any] | None = None
    is_arrear: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MonthResult:
    lines: tuple[Line, ...]
    gross_earnings: Decimal
    total_deductions: Decimal
    employer_contributions: Decimal
    net_pay: Decimal
    status: str  # ok | warning | error
    messages: tuple[str, ...]
    loans_deducted: tuple[int, ...]
    wages: dict[str, Decimal]
    rule_versions: dict[str, Any]

    def amounts(self) -> dict[str, Decimal]:
        """code -> total amount (current month lines only, not arrears)."""
        totals: dict[str, Decimal] = {}
        for line in self.lines:
            if not line.is_arrear:
                totals[line.code] = totals.get(line.code, ZERO) + line.amount
        return totals


# ============================================================================ calculation
def _rate_and_cover(
    segments: Sequence[SalarySegment],
) -> tuple[dict[str, tuple[ComponentDef, Decimal]], int]:
    """Day-weighted full-month rate per component over the days covered by a salary."""
    covered = sum(s.days for s in segments)
    rates: dict[str, tuple[ComponentDef, Decimal]] = {}
    if covered <= 0:
        return rates, 0
    for seg in segments:
        for a in seg.amounts:
            prior = rates.get(a.component.code)
            weighted = a.monthly * seg.days / covered
            rates[a.component.code] = (a.component, (prior[1] if prior else ZERO) + weighted)
    return rates, covered


def _factor(inp: MonthInput, opts: Options, prorated: bool, covered: int) -> Decimal:
    days = Decimal(inp.days_in_period)
    unpaid_days = days - inp.paid_days if prorated else days - Decimal(covered)
    if opts.proration == "fixed":
        divisor = Decimal(opts.fixed_divisor_days)
        return max(divisor - unpaid_days, ZERO) / divisor
    return max(days - unpaid_days, ZERO) / days


def compute_month(inp: MonthInput, opts: Options, rules: Rules) -> MonthResult:
    lines: list[Line] = []
    messages: list[str] = []
    status = "ok"

    # ---- earnings and fixed deductions from the salary
    rates, covered = _rate_and_cover(inp.segments)
    statutory_base: list[tuple[ComponentDef, Decimal]] = []
    for comp, rate in rates.values():
        if comp.kind == REIMBURSEMENT:
            continue  # paid through claims, not every month
        amount = round_money(rate * _factor(inp, opts, comp.is_prorated, covered), comp.rounding)
        if amount <= 0:
            continue
        lines.append(Line(comp.code, comp.name, comp.kind, amount, comp.order, basis=rate))
        if comp.kind == EARNING:
            statutory_base.append((comp, amount))

    # ---- overtime
    if inp.overtime_hours > 0 and inp.overtime_component is not None:
        base = sum((r for c, r in rates.values() if c.in_overtime_wage and c.kind == EARNING), ZERO)
        hourly = base / Decimal(opts.overtime_divisor_days) / opts.overtime_hours_per_day
        amount = round_money(
            hourly * opts.overtime_multiplier * inp.overtime_hours, inp.overtime_component.rounding
        )
        if amount > 0:
            ot = inp.overtime_component
            lines.append(
                Line(
                    ot.code,
                    ot.name,
                    EARNING,
                    amount,
                    ot.order,
                    basis=base,
                    meta={
                        "hours": str(inp.overtime_hours),
                        "multiplier": str(opts.overtime_multiplier),
                    },
                )
            )
            statutory_base.append((ot, amount))

    # ---- one-time items (adjustments, approved claims)
    for item in inp.one_time:
        c = item.component
        lines.append(
            Line(c.code, c.name, c.kind, item.amount, c.order, meta={"source": item.source})
        )
        if c.kind == EARNING:
            statutory_base.append((c, item.amount))

    # ---- statutory wages
    def wage(flag: str) -> Decimal:
        return sum((a for c, a in statutory_base if getattr(c, flag)), ZERO)

    pf_wage = wage("in_pf_wage")
    if opts.apply_labour_code_wage and rules.wage_definition is not None:
        remuneration = sum((a for _, a in statutory_base), ZERO)
        pf_wage = stat.labour_code_wage(
            remuneration, wage("in_labour_code_wage"), rules.wage_definition
        )
    wages = {
        "pf": pf_wage,
        "esi": wage("in_esi_wage"),
        "pt": wage("in_pt_wage"),
        "lwf": wage("in_lwf_wage"),
    }
    versions: dict[str, Any] = {}

    def add(
        code: str, kind: str, amount: Decimal, basis: Decimal | None, ref: stat.RuleRef | None
    ) -> None:
        if amount:
            lines.append(
                Line(
                    code,
                    SYSTEM_NAMES[code],
                    kind,
                    amount,
                    ORDER[code],
                    basis=basis,
                    rule=ref.as_dict() if ref else None,
                )
            )

    if opts.pf_enabled and rules.pf is not None:
        pf = stat.compute_pf(pf_wage, rules.pf, opts.pf, inp.profile.age, inp.profile.pf_applicable)
        if pf.ref:
            versions["pf"] = pf.ref.as_dict()
        add("PF_EE", DEDUCTION, pf.employee, pf.employee_wage, pf.ref)
        add("PF_EPF_ER", EMPLOYER, pf.employer_epf, pf.employer_wage, pf.ref)
        add("PF_EPS_ER", EMPLOYER, pf.employer_eps, pf.eps_wage, pf.ref)
        add("PF_EDLI_ER", EMPLOYER, pf.edli, min(pf_wage, rules.pf.wage_ceiling), pf.ref)
        add("PF_ADMIN_ER", EMPLOYER, pf.admin, pf.employer_wage, pf.ref)
    if opts.esi_enabled and rules.esi is not None:
        esi = stat.compute_esi(wages["esi"], rules.esi, inp.profile.esi_covered, inp.paid_days)
        if esi.ref:
            versions["esi"] = esi.ref.as_dict()
            if esi.employee_exempt:
                messages.append(
                    "ESI employee share not deducted: average daily wage is at or below the exemption limit."
                )
        add("ESI_EE", DEDUCTION, esi.employee, esi.esi_wage, esi.ref)
        add("ESI_ER", EMPLOYER, esi.employer, esi.esi_wage, esi.ref)
    if opts.pt_enabled:
        pt = stat.compute_pt(
            wages["pt"], rules.pt, inp.month, inp.profile.gender, inp.profile.pt_applicable
        )
        if pt.ref:
            versions["pt"] = pt.ref.as_dict()
        add("PT", DEDUCTION, pt.amount, pt.wage, pt.ref)
    if opts.lwf_enabled:
        lwf = stat.compute_lwf(wages["lwf"], rules.lwf, inp.month, inp.profile.lwf_applicable)
        if lwf.ref:
            versions["lwf"] = lwf.ref.as_dict()
        add("LWF_EE", DEDUCTION, lwf.employee, wages["lwf"], lwf.ref)
        add("LWF_ER", EMPLOYER, lwf.employer, wages["lwf"], lwf.ref)
    if inp.tds > 0:
        tds = round_money(inp.tds)
        lines.append(
            Line("TDS", SYSTEM_NAMES["TDS"], DEDUCTION, tds, ORDER["TDS"], rule=inp.tds_rule)
        )
        if inp.tds_rule:
            versions["tds"] = inp.tds_rule

    # ---- arrears (differences for past months, outside this month's statutory bases)
    for a in inp.arrears:
        if a.amount:
            lines.append(
                Line(
                    a.code,
                    f"{a.name} (arrears {a.for_period})",
                    a.kind,
                    a.amount,
                    300,
                    is_arrear=True,
                    meta={"for_period": a.for_period},
                )
            )

    # ---- totals before loans
    def total(*kinds: str) -> Decimal:
        return sum((ln.amount for ln in lines if ln.kind in kinds), ZERO)

    gross = total(EARNING, REIMBURSEMENT)
    deductions = total(DEDUCTION)
    if gross - deductions < 0:
        status = "error"
        messages.append(f"Deductions (₹{deductions}) are more than earnings (₹{gross}).")

    # ---- loan EMIs, only while net pay stays positive
    deducted: list[int] = []
    available = gross - deductions
    for due in inp.loans:
        if due.amount <= available:
            lines.append(
                Line(
                    "LOAN",
                    SYSTEM_NAMES["LOAN"],
                    DEDUCTION,
                    due.amount,
                    ORDER["LOAN"],
                    meta={"emi_id": due.emi_id, "loan_id": due.loan_id},
                )
            )
            available -= due.amount
            deducted.append(due.emi_id)
        else:
            if status == "ok":
                status = "warning"
            messages.append(f"Loan EMI of ₹{due.amount} not recovered this month: net pay too low.")
    deductions = total(DEDUCTION)
    net = gross - deductions

    # ---- net rounding
    rounded = round_money(net, opts.net_rounding) if net > 0 else net
    if rounded != net:
        lines.append(
            Line(
                "NET_ROUND", SYSTEM_NAMES["NET_ROUND"], ROUNDING, rounded - net, ORDER["NET_ROUND"]
            )
        )
    if inp.paid_days <= 0 and not inp.arrears and not inp.one_time:
        status = "warning" if status == "ok" else status
        messages.append("No paid days this month.")
    lines.sort(key=lambda ln: (ln.order, ln.is_arrear, ln.code))
    return MonthResult(
        lines=tuple(lines),
        gross_earnings=gross,
        total_deductions=deductions,
        employer_contributions=total(EMPLOYER),
        net_pay=rounded,
        status=status,
        messages=tuple(messages),
        loans_deducted=tuple(deducted),
        wages=wages,
        rule_versions=versions,
    )


ARREAR_CODES_STATUTORY = {
    "PF_EE",
    "PF_EPF_ER",
    "PF_EPS_ER",
    "PF_EDLI_ER",
    "PF_ADMIN_ER",
    "ESI_EE",
    "ESI_ER",
}


def salary_only(inp: MonthInput) -> MonthInput:
    """A past month as it should be recomputed for arrears: same attendance, overtime and
    one-time items (they still count towards PF/ESI wages), without loans, arrears or TDS.
    Only salary heads, overtime and PF/ESI shares are then compared (`arrear_items`)."""
    return MonthInput(
        employee_id=inp.employee_id,
        period=inp.period,
        days_in_period=inp.days_in_period,
        paid_days=inp.paid_days,
        lop_days=inp.lop_days,
        segments=inp.segments,
        profile=inp.profile,
        one_time=inp.one_time,
        overtime_hours=inp.overtime_hours,
        overtime_component=inp.overtime_component,
    )


def arrear_items(
    paid: dict[str, Decimal],
    names: dict[str, tuple[str, str]],
    recomputed: MonthResult,
    for_period: str,
) -> tuple[ArrearItem, ...]:
    """Differences between what a past month should have been and what was paid for it
    (earnings, overtime and PF/ESI only; PT, LWF and TDS are not revisited)."""
    # one-time items (adjustments, claims) are identical before and after a revision
    now = {ln.code: ln for ln in recomputed.lines if not ln.is_arrear and "source" not in ln.meta}
    codes = {c for c, (_, kind) in names.items() if kind == EARNING} | ARREAR_CODES_STATUTORY
    codes |= {c for c, ln in now.items() if ln.kind == EARNING}
    items: list[ArrearItem] = []
    for code in sorted(codes):
        new = now[code].amount if code in now else ZERO
        diff = new - paid.get(code, ZERO)
        if diff == 0:
            continue
        name, kind = (
            (now[code].name, now[code].kind) if code in now else names.get(code, (code, EARNING))
        )
        items.append(ArrearItem(code, name, kind, diff, for_period))
    return tuple(items)
