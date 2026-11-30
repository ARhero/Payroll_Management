"""Build engine snapshots from the rule tables. A `RuleBook` loads every rule once per run."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q

from . import engine as e
from .models import (
    BonusRule,
    ComplianceDueDate,
    ESIRule,
    GratuityRule,
    LWFRule,
    PFRule,
    PTSlab,
    WageDefinitionRule,
)


def _ref(table: str, obj: object) -> e.RuleRef:
    return e.RuleRef(table, obj.pk, obj.version)  # type: ignore[attr-defined]


def _on(day: dt.date) -> Q:
    return Q(effective_from__lte=day) & (Q(effective_to__isnull=True) | Q(effective_to__gte=day))


def pf_snap(r: PFRule) -> e.PFRuleSnap:
    return e.PFRuleSnap(
        ref=_ref("pf", r),
        employee_rate=r.employee_rate,
        employer_epf_rate=r.employer_epf_rate,
        employer_eps_rate=r.employer_eps_rate,
        edli_rate=r.edli_rate,
        admin_charge_rate=r.admin_charge_rate,
        edli_admin_rate=r.edli_admin_rate,
        wage_ceiling=r.wage_ceiling,
        eps_wage_ceiling=r.eps_wage_ceiling,
        eps_age_limit=r.eps_age_limit,
        rounding=r.rounding,
    )


def esi_snap(r: ESIRule) -> e.ESIRuleSnap:
    return e.ESIRuleSnap(
        ref=_ref("esi", r),
        employee_rate=r.employee_rate,
        employer_rate=r.employer_rate,
        wage_ceiling=r.wage_ceiling,
        disabled_wage_ceiling=r.disabled_wage_ceiling,
        employee_exempt_daily_wage=r.employee_exempt_daily_wage,
        contribution_period_start_months=tuple(r.contribution_period_start_months),
        rounding=r.rounding,
    )


def pt_snap(r: PTSlab) -> e.PTSlabSnap:
    return e.PTSlabSnap(
        ref=_ref("pt", r),
        gender=r.gender,
        basis=r.basis,
        wage_from=r.wage_from,
        wage_to=r.wage_to,
        amount=r.amount,
        month_overrides={k: Decimal(str(v)) for k, v in (r.month_overrides or {}).items()},
        deduction_months=tuple(r.deduction_months or ()),
    )


def lwf_snap(r: LWFRule) -> e.LWFRuleSnap:
    return e.LWFRuleSnap(
        ref=_ref("lwf", r),
        wage_from=r.wage_from,
        wage_to=r.wage_to,
        basis=r.basis,
        employee_value=r.employee_value,
        employer_value=r.employer_value,
        employee_cap=r.employee_cap,
        employer_cap=r.employer_cap,
        deduction_months=tuple(r.deduction_months or ()),
    )


class MissingRule(LookupError):
    pass


@dataclass
class RuleBook:
    """Every statutory rule effective on `day` (normally the payroll period end)."""

    day: dt.date
    pf: e.PFRuleSnap | None = None
    esi: e.ESIRuleSnap | None = None
    wage_definition: e.WageDefinitionSnap | None = None
    pt: dict[str, list[e.PTSlabSnap]] = field(default_factory=dict)
    lwf: dict[str, list[e.LWFRuleSnap]] = field(default_factory=dict)

    @classmethod
    def load(cls, day: dt.date) -> RuleBook:
        book = cls(day)
        pf = PFRule.objects.filter(_on(day)).order_by("-effective_from").first()
        esi = ESIRule.objects.filter(_on(day)).order_by("-effective_from").first()
        wd = WageDefinitionRule.objects.filter(_on(day)).order_by("-effective_from").first()
        book.pf = pf_snap(pf) if pf else None
        book.esi = esi_snap(esi) if esi else None
        book.wage_definition = (
            e.WageDefinitionSnap(_ref("wage_definition", wd), wd.exclusion_cap_percent)
            if wd
            else None
        )
        for slab in PTSlab.objects.filter(_on(day)).order_by("state_id", "gender", "wage_from"):
            book.pt.setdefault(slab.state_id, []).append(pt_snap(slab))
        for rule in LWFRule.objects.filter(_on(day)).order_by("state_id", "wage_from"):
            book.lwf.setdefault(rule.state_id, []).append(lwf_snap(rule))
        return book

    def require_pf(self) -> e.PFRuleSnap:
        if self.pf is None:
            raise MissingRule(f"No PF rule is effective on {self.day:%d-%m-%Y}.")
        return self.pf

    def require_esi(self) -> e.ESIRuleSnap:
        if self.esi is None:
            raise MissingRule(f"No ESI rule is effective on {self.day:%d-%m-%Y}.")
        return self.esi


def unverified_counts() -> dict[str, int]:
    return {
        "pf": PFRule.objects.filter(verified_on__isnull=True).count(),
        "esi": ESIRule.objects.filter(verified_on__isnull=True).count(),
        "pt": PTSlab.objects.filter(verified_on__isnull=True).count(),
        "lwf": LWFRule.objects.filter(verified_on__isnull=True).count(),
        "wage_definition": WageDefinitionRule.objects.filter(verified_on__isnull=True).count(),
        "gratuity": GratuityRule.objects.filter(verified_on__isnull=True).count(),
        "bonus": BonusRule.objects.filter(verified_on__isnull=True).count(),
        "due_dates": ComplianceDueDate.objects.filter(verified_on__isnull=True).count(),
    }


def bonus_rule(on: dt.date) -> BonusRule:
    rule = BonusRule.objects.filter(_on(on)).first()
    if rule is None:
        raise MissingRule(f"No statutory bonus rule in force on {on:%d-%m-%Y}.")
    return rule


def gratuity_rule(on: dt.date) -> GratuityRule:
    rule = GratuityRule.objects.filter(_on(on)).first()
    if rule is None:
        raise MissingRule(f"No gratuity rule in force on {on:%d-%m-%Y}.")
    return rule


def due_dates(on: dt.date) -> list[ComplianceDueDate]:
    return list(ComplianceDueDate.objects.filter(_on(on)).order_by("return_type", "state_id"))
