"""Tax engine tests. Figures are worked by hand from FY 2025-26 style rules (fixtures only)."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from apps.tax.engine import (
    GroupSnap,
    HeadSnap,
    PreviousEmployer,
    RegimeSnap,
    SalaryFigures,
    Slab,
    SurchargeBand,
    TaxInput,
    TaxRuleError,
    compare,
    compute_tax,
    hra_exemption,
    round_to_multiple,
    slab_tax,
)

L = D("100000")  # one lakh


def slabs(*rows: tuple[str, str | None, str]) -> tuple[Slab, ...]:
    return tuple(Slab(D(a), D(b) if b else None, D(r)) for a, b, r in rows)


NEW = RegimeSnap(
    id=2,
    version=1,
    fy_start_year=2025,
    code="new",
    label="New regime",
    standard_deduction=D("75000"),
    cess_rate=D("4"),
    slabs={
        "any": slabs(
            ("0", "400000", "0"),
            ("400000", "800000", "5"),
            ("800000", "1200000", "10"),
            ("1200000", "1600000", "15"),
            ("1600000", "2000000", "20"),
            ("2000000", "2400000", "25"),
            ("2400000", None, "30"),
        )
    },
    surcharges=(
        SurchargeBand(D("5000000"), D("10000000"), D("10")),
        SurchargeBand(D("10000000"), D("20000000"), D("15")),
        SurchargeBand(D("20000000"), None, D("25")),
    ),
    rebate_income_ceiling=D("1200000"),
    rebate_max=D("60000"),
    rebate_marginal_relief=True,
    taxable_rounding_multiple=10,
    tax_rounding_multiple=10,
)

OLD = RegimeSnap(
    id=1,
    version=1,
    fy_start_year=2025,
    code="old",
    label="Old regime",
    standard_deduction=D("50000"),
    cess_rate=D("4"),
    slabs={
        "below_60": slabs(
            ("0", "250000", "0"),
            ("250000", "500000", "5"),
            ("500000", "1000000", "20"),
            ("1000000", None, "30"),
        ),
        "60_to_80": slabs(
            ("0", "300000", "0"),
            ("300000", "500000", "5"),
            ("500000", "1000000", "20"),
            ("1000000", None, "30"),
        ),
        "above_80": slabs(
            ("0", "500000", "0"), ("500000", "1000000", "20"), ("1000000", None, "30")
        ),
    },
    surcharges=(
        SurchargeBand(D("5000000"), D("10000000"), D("10")),
        SurchargeBand(D("10000000"), D("20000000"), D("15")),
        SurchargeBand(D("20000000"), D("50000000"), D("25")),
        SurchargeBand(D("50000000"), None, D("37")),
    ),
    rebate_income_ceiling=D("500000"),
    rebate_max=D("12500"),
    rebate_marginal_relief=False,
    taxable_rounding_multiple=10,
    tax_rounding_multiple=10,
    senior_age=60,
    super_senior_age=80,
)

GROUPS = (GroupSnap(1, 1, "G80C", "80C family", D("150000")),)
HEADS = (
    HeadSnap(
        1,
        1,
        "HRA",
        "House rent allowance",
        "10(13A)",
        "exemption",
        "old",
        params={"rent_excess_over_salary_rate": 10, "metro_rate": 50, "non_metro_rate": 40},
    ),
    HeadSnap(2, 1, "PF_EE", "Employee PF", "80C", "auto", "old", group="G80C"),
    HeadSnap(3, 1, "C80C", "Investments (80C)", "80C", "deduction", "old", group="G80C"),
    HeadSnap(
        4,
        1,
        "C80D_SELF",
        "Health insurance",
        "80D",
        "deduction",
        "old",
        max_amount=D("25000"),
        senior_max_amount=D("50000"),
        senior_basis="self",
    ),
    HeadSnap(
        5,
        1,
        "C80D_PARENTS",
        "Parents' health insurance",
        "80D",
        "deduction",
        "old",
        max_amount=D("25000"),
        senior_max_amount=D("50000"),
        senior_basis="parents",
    ),
    HeadSnap(6, 1, "PT", "Professional tax", "16(iii)", "auto", "old", max_amount=D("2500")),
    HeadSnap(
        7, 1, "C80CCD1B", "NPS (additional)", "80CCD(1B)", "deduction", "old", max_amount=D("50000")
    ),
)


def run(regime: RegimeSnap, gross: str, **kw: object) -> object:
    salary = kw.pop("salary", None) or SalaryFigures(gross_taxable=D(gross))
    return compute_tax(TaxInput(fy_start_year=2025, age=kw.pop("age", 35), salary=salary, **kw), regime, HEADS, GROUPS)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("gross", "taxable", "tax", "rebate", "cess", "total"),
    [
        ("1275000", "1200000", "60000", "60000", "0", "0"),  # exactly at the rebate ceiling
        ("1300000", "1225000", "63750", "38750", "1000", "26000"),  # marginal relief
        ("2000000", "1925000", "185000", "0", "7400", "192400"),
        ("400000", "325000", "0", "0", "0", "0"),
        ("70000", "0", "0", "0", "0", "0"),  # below the standard deduction
    ],
)
def test_new_regime(gross: str, taxable: str, tax: str, rebate: str, cess: str, total: str) -> None:
    r = run(NEW, gross)
    assert (r.taxable_income, r.tax_on_income, r.rebate, r.cess, r.total_tax) == (  # type: ignore[attr-defined]
        D(taxable),
        D(tax),
        D(rebate),
        D(cess),
        D(total),
    )


def test_new_regime_ignores_old_regime_deductions() -> None:
    r = run(NEW, "1300000", claims={"C80C": D("150000"), "C80D_SELF": D("25000")})
    assert r.deductions == 0 and r.taxable_income == D("1225000")  # type: ignore[attr-defined]


def test_old_regime_80c_group_cap_includes_pf_and_80d() -> None:
    salary = SalaryFigures(gross_taxable=D("1000000"), employee_pf=D("21600"))
    r = run(OLD, "", salary=salary, claims={"C80C": D("200000"), "C80D_SELF": D("40000")})
    assert r.deductions == D("175000")  # type: ignore[attr-defined]  # 1.5L group + 25k 80D
    assert r.taxable_income == D("775000")  # type: ignore[attr-defined]
    assert r.total_tax == D("70200")  # type: ignore[attr-defined]
    codes = {x.code: x.amount for x in r.lines}  # type: ignore[attr-defined]
    assert codes["PF_EE"] == D("21600") and codes["C80C"] == D("128400")


@pytest.mark.parametrize(
    ("gross", "total"),
    [
        ("550000", "0"),  # taxable 5,00,000: full rebate
        ("550010", "13000"),  # no marginal relief in the old regime; rounded to ₹10
    ],
)
def test_old_regime_rebate_edge(gross: str, total: str) -> None:
    assert run(OLD, gross).total_tax == D(total)  # type: ignore[attr-defined]


@pytest.mark.parametrize(("age", "total"), [(65, "31200"), (85, "20800"), (59, "33800")])
def test_old_regime_age_bands(age: int, total: str) -> None:
    # taxable 6,00,000
    assert run(OLD, "650000", age=age).total_tax == D(total)  # type: ignore[attr-defined]


def test_senior_80d_limit_and_parents() -> None:
    r = run(
        OLD,
        "1000000",
        age=62,
        claims={"C80D_SELF": D("60000"), "C80D_PARENTS": D("60000")},
        parents_senior=True,
    )
    assert r.deductions == D("100000")  # type: ignore[attr-defined]


def test_surcharge_marginal_relief() -> None:
    r = run(NEW, "5085000")
    assert r.taxable_income == D("5010000")  # type: ignore[attr-defined]
    assert r.tax_on_income == D("1083000")  # type: ignore[attr-defined]
    assert r.surcharge == D("7000")  # type: ignore[attr-defined]  # not 1,08,300
    assert r.total_tax == D("1133600")  # type: ignore[attr-defined]


def test_surcharge_without_relief_well_above_threshold() -> None:
    r = run(NEW, "6075000")  # taxable 60,00,000
    assert r.surcharge == r.tax_on_income * D("0.10")  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("rent", "metro", "expected"),
    [
        ("240000", True, "180000"),  # rent - 10% of salary is least
        ("480000", False, "240000"),  # 40% of salary is least
        ("900000", True, "300000"),  # HRA received is least
        ("50000", True, "0"),  # rent below 10% of salary
        ("0", True, "0"),
    ],
)
def test_hra_exemption(rent: str, metro: bool, expected: str) -> None:
    inp = TaxInput(
        fy_start_year=2025,
        age=30,
        salary=SalaryFigures(D("1500000"), basic=D("600000"), hra_received=D("300000")),
        rent_paid=D(rent),
        rent_metro=metro,
    )
    assert hra_exemption(inp, HEADS[0])[0] == D(expected)


def test_hra_rent_prorated_for_part_year() -> None:
    inp = TaxInput(
        fy_start_year=2025,
        age=30,
        salary=SalaryFigures(
            D("600000"), basic=D("300000"), hra_received=D("150000"), months_with_hra=6
        ),
        rent_paid=D("240000"),
    )
    # rent for 6 months 1,20,000 - 30,000 = 90,000
    assert hra_exemption(inp, HEADS[0])[0] == D("90000")


def test_hra_rule_missing_param() -> None:
    bad = HeadSnap(9, 1, "HRA", "HRA", "10(13A)", "exemption", "old", params={})
    inp = TaxInput(
        2025, 30, SalaryFigures(D("1"), basic=D("1"), hra_received=D("1")), rent_paid=D("1")
    )
    with pytest.raises(TaxRuleError):
        hra_exemption(inp, bad)


def test_monthly_tds_spreads_balance_including_previous_employer() -> None:
    salary = SalaryFigures(gross_taxable=D("1000000"), employee_pf=D("21600"))
    r = run(
        OLD,
        "",
        salary=salary,
        claims={"C80C": D("200000"), "C80D_SELF": D("40000")},
        tds_paid=D("20000"),
        previous=PreviousEmployer(tds=D("10000")),
        months_remaining=6,
    )
    assert r.total_tax == D("70200") and r.tds_till_date == D("30000")  # type: ignore[attr-defined]
    assert r.monthly_tds == D("6700")  # type: ignore[attr-defined]


def test_overpaid_tds_gives_zero_not_negative() -> None:
    r = run(NEW, "1300000", tds_paid=D("50000"), months_remaining=3)
    assert r.balance_tax == 0 and r.monthly_tds == 0  # type: ignore[attr-defined]


def test_previous_employer_salary_and_pf_count() -> None:
    r = run(
        OLD,
        "500000",
        previous=PreviousEmployer(
            taxable_salary=D("500000"), provident_fund=D("30000"), professional_tax=D("1250")
        ),
    )
    assert r.gross_salary == D("1000000")  # type: ignore[attr-defined]
    assert r.deductions == D("31250")  # type: ignore[attr-defined]


def test_pt_limit_and_group_missing() -> None:
    r = run(OLD, "800000", salary=SalaryFigures(D("800000"), professional_tax=D("3000")))
    assert {x.code: x.amount for x in r.lines}["PT"] == D("2500")  # type: ignore[attr-defined]
    with pytest.raises(TaxRuleError):
        compute_tax(TaxInput(2025, 30, SalaryFigures(D("1"), employee_pf=D("1"))), OLD, HEADS, ())


def test_wrong_year_and_missing_slabs() -> None:
    with pytest.raises(TaxRuleError):
        compute_tax(TaxInput(2026, 30, SalaryFigures(D("1"))), NEW, HEADS, GROUPS)
    empty = RegimeSnap(3, 1, 2025, "new", "x", D("0"), D("0"), slabs={})
    with pytest.raises(TaxRuleError):
        compute_tax(TaxInput(2025, 30, SalaryFigures(D("1"))), empty, HEADS, GROUPS)


def test_compare_and_helpers() -> None:
    both = compare(
        TaxInput(2025, 35, SalaryFigures(D("1300000"))), {"old": OLD, "new": NEW}, HEADS, GROUPS
    )
    assert both["new"].total_tax < both["old"].total_tax
    assert slab_tax(D("500000"), NEW.slabs["any"]) == D("5000")
    assert round_to_multiple(D("1234.5"), 10) == D("1230")
    assert round_to_multiple(D("1235"), 10) == D("1240")
    assert round_to_multiple(D("1234.5"), 1) == D("1235")
    assert D("1200000") == 12 * L
