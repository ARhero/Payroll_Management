"""Statutory calculators. Rule values here are test fixtures, not production data."""

from decimal import Decimal as D

import pytest

from apps.statutory import engine as e

pytestmark = pytest.mark.calc

PF = e.PFRuleSnap(
    ref=e.RuleRef("pf", 1, 3),
    employee_rate=D("12"),
    employer_epf_rate=D("3.67"),
    employer_eps_rate=D("8.33"),
    edli_rate=D("0.5"),
    admin_charge_rate=D("0.5"),
    edli_admin_rate=D("0"),
    wage_ceiling=D("15000"),
    eps_wage_ceiling=D("15000"),
    eps_age_limit=58,
)
ESI = e.ESIRuleSnap(
    ref=e.RuleRef("esi", 1, 1),
    employee_rate=D("0.75"),
    employer_rate=D("3.25"),
    wage_ceiling=D("21000"),
    disabled_wage_ceiling=D("25000"),
    employee_exempt_daily_wage=D("176"),
    contribution_period_start_months=(4, 10),
)


@pytest.mark.parametrize(
    ("wage", "ee", "epf", "eps", "edli", "admin"),
    [
        ("10000", "1200", "367", "833", "50", "50"),
        (
            "15000",
            "1800",
            "550",
            "1250",
            "75",
            "75",
        ),  # exactly at the ceiling (EPS 1249.50 -> 1250)
        ("15001", "1800", "550", "1250", "75", "75"),  # above: capped
        ("40000", "1800", "550", "1250", "75", "75"),
        ("12345.50", "1481", "453", "1028", "62", "62"),  # 1481.46 -> 1481, EPS 1028.38 -> 1028
    ],
)
def test_pf_capped_at_ceiling(wage, ee, epf, eps, edli, admin):
    r = e.compute_pf(D(wage), PF, e.PFSettings(), age=30, applicable=True)
    assert (r.employee, r.employer_epf, r.employer_eps, r.edli, r.admin) == tuple(
        D(x) for x in (ee, epf, eps, edli, admin)
    )
    assert r.employer_epf + r.employer_eps == r.employer_total
    assert r.ref == PF.ref


def test_pf_on_actual_wages_keeps_eps_and_edli_capped():
    r = e.compute_pf(
        D("40000"), PF, e.PFSettings(employee_on_actual=True, employer_on_actual=True), 30, True
    )
    assert r.employee == D("4800")
    assert r.employer_total == D("4800") and r.employer_eps == D("1250")
    assert r.employer_epf == D("3550")
    assert r.edli == D("75")  # EDLI stays on the ceiling
    assert r.admin == D("200")


def test_pf_employee_actual_employer_capped():
    r = e.compute_pf(D("40000"), PF, e.PFSettings(employee_on_actual=True), 30, True)
    assert (r.employee, r.employer_total) == (D("4800"), D("1800"))


@pytest.mark.parametrize(("age", "eps"), [(57, "1250"), (58, "0"), (None, "1250")])
def test_eps_stops_at_age_limit(age, eps):
    r = e.compute_pf(D("15000"), PF, e.PFSettings(), age, True)
    assert r.employer_eps == D(eps)
    assert r.employer_total == D("1800")  # whole employer share goes to EPF after the limit


def test_pf_not_applicable_or_zero_wage():
    assert e.compute_pf(D("15000"), PF, e.PFSettings(), 30, False) == e.NO_PF
    assert e.compute_pf(D("0"), PF, e.PFSettings(), 30, True) == e.NO_PF
    no_admin = e.compute_pf(D("15000"), PF, e.PFSettings(include_admin_charges=False), 30, True)
    assert no_admin.admin == 0


@pytest.mark.parametrize(
    ("wage", "ee", "er"),
    [
        ("21000", "158", "683"),  # 157.5 -> 158 (rounded up), 682.5 -> 683
        ("10000", "75", "325"),
        ("15333", "115", "499"),  # 114.9975 -> 115, 498.3225 -> 499
    ],
)
def test_esi_rounds_up(wage, ee, er):
    r = e.compute_esi(D(wage), ESI, covered=True, paid_days=D("30"))
    assert (r.employee, r.employer) == (D(ee), D(er))


def test_esi_employee_exempt_at_low_daily_wage():
    low = e.compute_esi(D("5280"), ESI, True, D("30"))  # 176/day
    assert low.employee == 0 and low.employer == D("172") and low.employee_exempt
    just_above = e.compute_esi(D("5281"), ESI, True, D("30"))
    assert just_above.employee > 0


def test_esi_not_covered():
    assert e.compute_esi(D("15000"), ESI, covered=False, paid_days=D("30")) == e.NO_ESI


@pytest.mark.parametrize(
    ("wage", "disabled", "eligible"),
    [
        ("21000", False, True),
        ("21001", False, False),
        ("25000", True, True),
        ("25001", True, False),
    ],
)
def test_esi_eligibility_ceiling(wage, disabled, eligible):
    assert e.esi_eligible_wage(D(wage), ESI, disabled) is eligible


@pytest.mark.parametrize(
    ("year", "month", "start"),
    [
        (2026, 4, (2026, 4)),
        (2026, 9, (2026, 4)),
        (2026, 10, (2026, 10)),
        (2026, 3, (2025, 10)),
        (2027, 1, (2026, 10)),
    ],
)
def test_esi_contribution_period(year, month, start):
    assert e.contribution_period_start(year, month, ESI) == start


def slab(gender, lo, hi, amount, overrides=None, months=(), basis="monthly", sid=1):
    return e.PTSlabSnap(
        e.RuleRef("pt", sid, 1),
        gender,
        basis,
        D(lo),
        D(hi) if hi else None,
        D(amount),
        {k: D(v) for k, v in (overrides or {}).items()},
        tuple(months),
    )


MH = (
    slab("male", "0", "7500", "0"),
    slab("male", "7500.01", "10000", "175"),
    slab("male", "10000.01", None, "200", {"2": "300"}, sid=3),
    slab("female", "0", "25000", "0"),
    slab("female", "25000.01", None, "200", {"2": "300"}),
)


@pytest.mark.parametrize(
    ("wage", "gender", "month", "amount"),
    [
        ("7500", "male", 5, "0"),
        ("7500.01", "male", 5, "175"),
        ("10000", "male", 5, "175"),
        ("10001", "male", 5, "200"),
        ("10001", "male", 2, "300"),  # February
        ("20000", "female", 5, "0"),
        ("25000.01", "female", 5, "200"),
        ("30000", "other", 5, "0"),  # no gender-specific slab and no "any" slab
    ],
)
def test_pt_slabs(wage, gender, month, amount):
    r = e.compute_pt(D(wage), MH, month, gender)
    assert r.amount == D(amount)


def test_pt_records_rule_and_respects_applicability():
    assert e.compute_pt(D("20000"), MH, 2, "male").ref == e.RuleRef("pt", 3, 1)
    assert e.compute_pt(D("20000"), MH, 2, "male", applicable=False).amount == 0
    assert e.compute_pt(D("20000"), (), 2, "male").amount == 0


def test_pt_half_yearly_only_in_deduction_months():
    tn = (
        slab("any", "0", "21000", "0", basis="half_yearly", months=(9, 3)),
        slab("any", "21000.01", "30000", "180", basis="half_yearly", months=(9, 3)),
    )
    assert e.compute_pt(D("4000"), tn, 9, "male").amount == D("180")  # 4000 * 6 = 24000
    assert e.compute_pt(D("4000"), tn, 8, "male").amount == 0
    assert e.compute_pt(D("3000"), tn, 3, "male").amount == 0


def lwf(lo, hi, basis, ee, er, ee_cap=None, er_cap=None, months=()):
    return e.LWFRuleSnap(
        e.RuleRef("lwf", 1, 1),
        D(lo),
        D(hi) if hi else None,
        basis,
        D(ee),
        D(er),
        D(ee_cap) if ee_cap else None,
        D(er_cap) if er_cap else None,
        tuple(months),
    )


def test_lwf_fixed_in_deduction_months_only():
    rules = (
        lwf("0", "3000", "fixed", "6", "18", months=(6, 12)),
        lwf("3000.01", None, "fixed", "12", "36", months=(6, 12)),
    )
    assert e.compute_lwf(D("20000"), rules, 6) == e.LWFResult(
        D("12.00"), D("36.00"), e.RuleRef("lwf", 1, 1)
    )
    assert e.compute_lwf(D("2500"), rules, 12).employee == D("6.00")
    assert e.compute_lwf(D("20000"), rules, 7) == e.NO_LWF
    assert e.compute_lwf(D("20000"), rules, 6, applicable=False) == e.NO_LWF


def test_lwf_percent_with_caps():
    haryana = (lwf("0", None, "percent", "0.2", "0.4", "31", "62"),)
    assert e.compute_lwf(D("10000"), haryana, 4).employee == D("20")
    big = e.compute_lwf(D("50000"), haryana, 4)
    assert (big.employee, big.employer) == (D("31"), D("62"))


WD = e.WageDefinitionSnap(e.RuleRef("wage_definition", 1, 1), D("50"))


@pytest.mark.parametrize(
    ("total", "wages", "expected"),
    [
        ("100000", "50000", "50000"),  # exclusions exactly 50%: no add-back
        ("100000", "30000", "50000"),  # exclusions 70%: 20000 added back
        ("100000", "60000", "60000"),
        ("40000", "10000", "20000"),
    ],
)
def test_labour_code_wage(total, wages, expected):
    assert e.labour_code_wage(D(total), D(wages), WD) == D(expected)
