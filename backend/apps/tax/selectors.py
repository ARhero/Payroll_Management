"""Read-side helpers for tax: FY arithmetic, rule snapshots and year-to-date payroll figures."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db.models import Sum

from apps.statutory.selectors import MissingRule

from . import engine as e
from .models import DeductionGroup, DeductionHead, TaxRegime

ZERO = Decimal("0")
FY_FIRST_MONTH = 4  # April: the Indian financial / tax year starts on 1 April
YTD_STATUSES = ("locked", "paid", "reversed")  # reversal runs net reversed runs out


class MissingTaxRules(MissingRule):
    pass


def fy_of(day: dt.date) -> int:
    return day.year if day.month >= FY_FIRST_MONTH else day.year - 1


def fy_bounds(fy: int) -> tuple[dt.date, dt.date]:
    return dt.date(fy, FY_FIRST_MONTH, 1), dt.date(fy + 1, FY_FIRST_MONTH, 1) - dt.timedelta(days=1)


def fy_label(fy: int) -> str:
    return f"{fy}-{(fy + 1) % 100:02d}"


def month_index(day: dt.date) -> int:
    """1 for April ... 12 for March."""
    return (day.month - FY_FIRST_MONTH) % 12 + 1


def months_remaining(period_start: dt.date, date_of_leaving: dt.date | None = None) -> int:
    """Months left in the FY including the given month (shortened by a known exit)."""
    left = 12 - month_index(period_start) + 1
    if date_of_leaving and fy_of(date_of_leaving) == fy_of(period_start):
        if date_of_leaving >= period_start:
            left = month_index(date_of_leaving) - month_index(period_start) + 1
        else:
            left = 1
    return max(1, left)


def _money(v: Decimal | None) -> Decimal | None:
    return None if v is None else Decimal(v)


@dataclass(frozen=True)
class TaxBook:
    fy: int
    regimes: dict[str, e.RegimeSnap]
    heads: tuple[e.HeadSnap, ...]
    groups: tuple[e.GroupSnap, ...]
    default_regime: str

    @classmethod
    def load(cls, fy: int) -> TaxBook:
        regimes: dict[str, e.RegimeSnap] = {}
        default = "new"
        for r in TaxRegime.objects.filter(fy_start_year=fy).prefetch_related("slabs", "surcharges"):
            bands: dict[str, list[e.Slab]] = defaultdict(list)
            for s in r.slabs.all():
                bands[s.age_band].append(e.Slab(s.income_from, _money(s.income_to), s.rate))
            regimes[r.code] = e.RegimeSnap(
                id=r.pk,
                version=r.version,
                fy_start_year=fy,
                code=r.code,
                label=r.label,
                standard_deduction=r.standard_deduction,
                cess_rate=r.cess_rate,
                slabs={k: tuple(sorted(v, key=lambda x: x.income_from)) for k, v in bands.items()},
                surcharges=tuple(
                    e.SurchargeBand(x.income_from, _money(x.income_to), x.rate)
                    for x in r.surcharges.order_by("income_from")
                ),
                rebate_income_ceiling=_money(r.rebate_income_ceiling),
                rebate_max=r.rebate_max,
                rebate_marginal_relief=r.rebate_marginal_relief,
                surcharge_marginal_relief=r.surcharge_marginal_relief,
                taxable_rounding_multiple=r.taxable_rounding_multiple,
                tax_rounding_multiple=r.tax_rounding_multiple,
                senior_age=r.senior_age,
                super_senior_age=r.super_senior_age,
            )
            if r.is_default:
                default = r.code
        if not regimes:
            raise MissingTaxRules(f"No income-tax rules for FY {fy_label(fy)}.")
        heads = tuple(
            e.HeadSnap(
                id=h.pk,
                version=h.version,
                code=h.code,
                name=h.name,
                section_label=h.section_label,
                kind=h.kind,
                allowed_regimes=h.allowed_regimes,
                group=h.group.code if h.group else None,
                max_amount=_money(h.max_amount),
                senior_max_amount=_money(h.senior_max_amount),
                senior_basis=h.senior_basis,
                params=h.params,
            )
            for h in DeductionHead.objects.filter(fy_start_year=fy).select_related("group")
        )
        groups = tuple(
            e.GroupSnap(g.pk, g.version, g.code, g.label, g.max_amount)
            for g in DeductionGroup.objects.filter(fy_start_year=fy)
        )
        return cls(fy, regimes, heads, groups, default)

    def regime(self, code: str) -> e.RegimeSnap:
        try:
            return self.regimes[code]
        except KeyError as exc:
            raise MissingTaxRules(f"No {code} regime for FY {fy_label(self.fy)}.") from exc


def ytd_lines(
    company_id: int, employee_ids: list[int], fy: int, before: dt.date
) -> dict[int, dict[str, Decimal]]:
    """employee -> component code -> amount paid in the FY in runs before `before`."""
    from apps.payroll.models import PayrollLine

    start, _ = fy_bounds(fy)
    rows = (
        PayrollLine.objects.filter(
            payroll_employee__run__company_id=company_id,
            payroll_employee__employee_id__in=employee_ids,
            payroll_employee__run__period_start__gte=start,
            payroll_employee__run__period_start__lt=before,
            payroll_employee__run__status__in=YTD_STATUSES,
        )
        .values("payroll_employee__employee_id", "code")
        .annotate(total=Sum("amount"))
    )
    out: dict[int, dict[str, Decimal]] = defaultdict(dict)
    for r in rows:
        out[r["payroll_employee__employee_id"]][r["code"]] = r["total"]
    return out


def unverified_counts() -> dict[str, int]:
    return {
        "regimes": TaxRegime.objects.filter(verified_on__isnull=True).count(),
        "heads": DeductionHead.objects.filter(verified_on__isnull=True).count(),
        "groups": DeductionGroup.objects.filter(verified_on__isnull=True).count(),
    }


def rules_json(fy: int) -> dict[str, Any]:
    regimes = []
    for r in TaxRegime.objects.filter(fy_start_year=fy).prefetch_related("slabs", "surcharges"):
        regimes.append(
            {
                "code": r.code,
                "label": r.label,
                "act_label": r.act_label,
                "standard_deduction": str(r.standard_deduction),
                "cess_rate": str(r.cess_rate),
                "rebate_section_label": r.rebate_section_label,
                "rebate_income_ceiling": str(r.rebate_income_ceiling or ""),
                "rebate_max": str(r.rebate_max),
                "is_default": r.is_default,
                "version": r.version,
                "verified_on": r.verified_on,
                "slabs": [
                    {
                        "age_band": s.age_band,
                        "income_from": str(s.income_from),
                        "income_to": str(s.income_to) if s.income_to is not None else None,
                        "rate": str(s.rate),
                    }
                    for s in r.slabs.all()
                ],
                "surcharges": [
                    {
                        "income_from": str(s.income_from),
                        "income_to": str(s.income_to) if s.income_to is not None else None,
                        "rate": str(s.rate),
                    }
                    for s in r.surcharges.all()
                ],
            }
        )
    heads = [
        {
            "code": h.code,
            "name": h.name,
            "section_label": h.section_label,
            "kind": h.kind,
            "allowed_regimes": h.allowed_regimes,
            "group": h.group.code if h.group else None,
            "group_limit": str(h.group.max_amount) if h.group else None,
            "max_amount": str(h.max_amount) if h.max_amount is not None else None,
            "senior_max_amount": (
                str(h.senior_max_amount) if h.senior_max_amount is not None else None
            ),
            "senior_basis": h.senior_basis,
            "requires_proof": h.requires_proof,
            "system": bool((h.params or {}).get("system")),
            "help_text": h.help_text,
            "version": h.version,
            "verified_on": h.verified_on,
        }
        for h in DeductionHead.objects.filter(fy_start_year=fy).select_related("group")
    ]
    return {"fy": fy, "label": fy_label(fy), "regimes": regimes, "heads": heads}
