import datetime as dt
from decimal import Decimal as D

import pytest

from apps.payroll.engine import formula, loans
from apps.payroll.engine import monthly as m
from apps.payroll.engine.structure import (
    BreakupContext,
    StructureError,
    StructureLine,
    compute_breakup,
)
from apps.payroll.engine.types import ComponentDef
from apps.statutory import engine as stat
from apps.statutory.tests.test_engine import ESI, MH, PF, WD, lwf

pytestmark = pytest.mark.calc

BASIC = ComponentDef(
    "BASIC",
    "Basic",
    "earning",
    in_pf_wage=True,
    in_esi_wage=True,
    in_pt_wage=True,
    in_lwf_wage=True,
    in_labour_code_wage=True,
    in_overtime_wage=True,
    order=1,
)
HRA = ComponentDef(
    "HRA", "HRA", "earning", in_esi_wage=True, in_pt_wage=True, in_lwf_wage=True, order=2
)
SPL = ComponentDef(
    "SPL",
    "Special allowance",
    "earning",
    in_esi_wage=True,
    in_pt_wage=True,
    in_lwf_wage=True,
    order=3,
)
CONV = ComponentDef(
    "CONV", "Conveyance", "earning", is_prorated=False, in_esi_wage=True, in_pt_wage=True, order=4
)
FUEL = ComponentDef("FUEL", "Fuel reimbursement", "reimbursement", is_taxable=False, order=5)
CANTEEN = ComponentDef("CANTEEN", "Canteen", "deduction", is_prorated=False, order=6)
OT = ComponentDef("OT", "Overtime", "earning", in_esi_wage=True, in_pt_wage=True, order=50)
BONUS = ComponentDef(
    "INCENTIVE", "Incentive", "earning", in_esi_wage=True, in_pt_wage=True, order=60
)
RECOVERY = ComponentDef("RECOVERY", "Recovery", "deduction", order=61)
CLAIM = ComponentDef("REIMB", "Reimbursement", "reimbursement", is_taxable=False, order=62)


# ============================================================================ formula
@pytest.mark.parametrize(
    ("expr", "names", "expected"),
    [
        ("CTC * 0.4", {"CTC": D("50000")}, "20000"),
        ("min(BASIC * 0.5, 25000)", {"BASIC": D("60000")}, "25000"),
        ("1600 if CTC > 30000 else 800", {"CTC": D("30000")}, "800"),
        ("round_to(BASIC / 3, 100)", {"BASIC": D("10000")}, "3300"),
        ("max(0, CTC - BASIC - HRA)", {"CTC": D("100"), "BASIC": D("70"), "HRA": D("50")}, "0"),
        ("(BASIC >= 15000 and BASIC <= 20000) * 1", {"BASIC": D("16000")}, "1"),
        ("-BASIC + abs(-5)", {"BASIC": D("2")}, "3"),
    ],
)
def test_formula(expr, names, expected):
    assert formula.evaluate(expr, names) == D(expected)


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os')",
        "BASIC.real",
        "open('x')",
        "[1, 2]",
        "'a'",
        "lambda: 1",
        "BASIC[0]",
        "eval('1')",
    ],
)
def test_formula_rejects_unsafe_expressions(expr):
    with pytest.raises(formula.FormulaError):
        formula.evaluate(expr, {"BASIC": D("1")})


def test_formula_errors():
    with pytest.raises(formula.FormulaError, match="Unknown name"):
        formula.evaluate("NOPE * 2", {})
    with pytest.raises(formula.FormulaError, match="Division by zero"):
        formula.evaluate("1 / 0", {})
    with pytest.raises(formula.FormulaError, match="Invalid"):
        formula.evaluate("1 +", {})
    assert formula.variables("min(BASIC, HRA) + CTC") == {"BASIC", "HRA", "CTC"}


# ============================================================================ breakup
STD = [
    StructureLine(BASIC, "percent_of_ctc", D("40")),
    StructureLine(HRA, "percent_of_component", D("50"), base_code="BASIC"),
    StructureLine(CONV, "formula", formula="1600 if CTC >= 20000 else 800"),
    StructureLine(SPL, "balancing"),
]
CTX = BreakupContext(pf_rule=PF, esi_rule=ESI, age=30)


def test_breakup_balances_to_ctc_with_employer_pf():
    b = compute_breakup(STD, D("1200000"), CTX)  # 1,00,000 / month
    amounts = {line.component.code: line.monthly for line in b.lines}
    assert (
        amounts["BASIC"] == D("40000")
        and amounts["HRA"] == D("20000")
        and amounts["CONV"] == D("1600")
    )
    assert {e.code: e.monthly for e in b.employer} == {"PF_ER": D("1800")}  # capped at the ceiling
    assert amounts["SPL"] == D("100000") - 40000 - 20000 - 1600 - 1800
    assert sum(amounts.values()) + D("1800") == b.monthly_ctc
    assert sum(line.annual for line in b.lines) + D("1800") * 12 == D("1200000")
    assert b.warnings == ()


def test_breakup_with_esi_converges_and_balances():
    b = compute_breakup(STD, D("240000"), CTX)  # 20,000 / month: under the ESI ceiling
    employer = {e.code: e.monthly for e in b.employer}
    assert "ESI_ER" in employer
    gross = b.monthly_gross
    assert gross + sum(employer.values()) == D("20000")
    assert employer["ESI_ER"] == stat.compute_esi(gross, ESI, True, D("30")).employer
    assert employer["PF_ER"] == D("960")  # 12% of 8000 basic


def test_breakup_warns_when_ctc_too_low_and_validates_structure():
    low = compute_breakup(
        [StructureLine(BASIC, "fixed", D("30000")), StructureLine(SPL, "balancing")],
        D("120000"),
        CTX,
    )
    assert any("too low" in w for w in low.warnings)
    with pytest.raises(StructureError, match="Circular"):
        compute_breakup(
            [
                StructureLine(BASIC, "formula", formula="HRA"),
                StructureLine(HRA, "formula", formula="BASIC"),
            ],
            D("100000"),
            CTX,
        )
    with pytest.raises(StructureError, match="balancing component"):
        compute_breakup(
            [StructureLine(BASIC, "formula", formula="SPL * 2"), StructureLine(SPL, "balancing")],
            D("100000"),
            CTX,
        )
    with pytest.raises(StructureError, match="unknown component"):
        compute_breakup(
            [StructureLine(HRA, "percent_of_component", D("50"), base_code="BASIC")],
            D("100000"),
            CTX,
        )
    with pytest.raises(StructureError, match="more than zero"):
        compute_breakup(STD, D("0"), CTX)


def test_breakup_without_balancing_reports_gap_and_reimbursement_counts_in_ctc():
    b = compute_breakup(
        [StructureLine(BASIC, "fixed", D("20000")), StructureLine(FUEL, "fixed", D("2000"))],
        D("300000"),
        CTX,
    )
    assert any("less than CTC" in w for w in b.warnings)
    assert {line.component.code for line in b.lines} == {"BASIC", "FUEL"}


def test_breakup_labour_code_raises_pf_wage():
    lines = [StructureLine(BASIC, "percent_of_ctc", D("10")), StructureLine(SPL, "balancing")]
    plain = compute_breakup(lines, D("120000"), CTX)  # basic 1000 -> PF 120
    coded = compute_breakup(
        lines,
        D("120000"),
        BreakupContext(PF, ESI, age=30, wage_rule=WD, apply_labour_code_wage=True),
    )
    plain_pf = {e.code: e.monthly for e in plain.employer}["PF_ER"]
    coded_pf = {e.code: e.monthly for e in coded.employer}["PF_ER"]
    assert plain_pf == D("120") and coded_pf > plain_pf


# ============================================================================ month
RULES = m.Rules(
    pf=PF,
    esi=ESI,
    pt=MH,
    lwf=(lwf("0", None, "fixed", "12", "36", months=(6, 12)),),
    wage_definition=WD,
)
OPTS = m.Options()


def month_input(**kw):
    seg = m.SalarySegment(
        1,
        kw.pop("covered", 30),
        (
            m.SalaryAmount(BASIC, D("20000")),
            m.SalaryAmount(HRA, D("10000")),
            m.SalaryAmount(SPL, D("8000")),
            m.SalaryAmount(CONV, D("1600")),
            m.SalaryAmount(FUEL, D("2000")),
            m.SalaryAmount(CANTEEN, D("500")),
        ),
    )
    defaults = {
        "employee_id": 1,
        "period": "2026-11",
        "days_in_period": 30,
        "paid_days": D("30"),
        "lop_days": D("0"),
        "segments": (seg,),
        "profile": m.Profile(age=30, gender="male", state="MH"),
        "overtime_component": OT,
    }
    defaults.update(kw)
    return m.MonthInput(**defaults)


def amounts(result):
    return result.amounts()


def test_full_month():
    r = m.compute_month(month_input(), OPTS, RULES)
    a = amounts(r)
    assert a["BASIC"] == D("20000") and a["SPL"] == D("8000") and "FUEL" not in a
    assert a["PF_EE"] == D("1800") and a["PT"] == D("200") and "ESI_EE" not in a
    assert a["CANTEEN"] == D("500")
    assert r.gross_earnings == D("39600")
    assert r.total_deductions == D("1800") + D("200") + D("500")
    assert r.net_pay == r.gross_earnings - r.total_deductions
    assert r.rule_versions["pf"] == {"table": "pf", "id": 1, "version": 3}
    assert next(ln for ln in r.lines if ln.code == "PF_EE").rule == {
        "table": "pf",
        "id": 1,
        "version": 3,
    }
    assert r.status == "ok"


def test_lop_prorates_only_prorated_components():
    r = m.compute_month(month_input(paid_days=D("27"), lop_days=D("3")), OPTS, RULES)
    a = amounts(r)
    assert a["BASIC"] == D("18000") and a["HRA"] == D("9000")
    assert a["CONV"] == D("1600")  # not prorated for LOP
    assert a["PF_EE"] == D("1800")  # PF wage 18000 still above the ceiling


def test_mid_month_joiner_prorates_everything_once():
    r = m.compute_month(month_input(paid_days=D("15"), covered=15), OPTS, RULES)
    a = amounts(r)
    assert a["BASIC"] == D("10000")
    assert a["CONV"] == D("800")  # only for the days employed
    assert a["CANTEEN"] == D("250")


def test_fixed_divisor_proration():
    opts = m.Options(proration="fixed", fixed_divisor_days=30)
    r = m.compute_month(
        month_input(days_in_period=31, paid_days=D("29"), lop_days=D("2"), covered=31), opts, RULES
    )
    assert amounts(r)["BASIC"] == D("18667")  # 20000 * 28/30


def test_mid_month_revision_blends_two_salaries():
    old = m.SalarySegment(1, 10, (m.SalaryAmount(BASIC, D("15000")),))
    new = m.SalarySegment(2, 20, (m.SalaryAmount(BASIC, D("30000")),))
    r = m.compute_month(month_input(segments=(old, new)), OPTS, RULES)
    assert amounts(r)["BASIC"] == D("25000")


def test_esi_and_feb_pt_for_low_wage_employee():
    seg = m.SalarySegment(
        1,
        28,
        (
            m.SalaryAmount(BASIC, D("9000")),
            m.SalaryAmount(HRA, D("4500")),
            m.SalaryAmount(SPL, D("4000")),
        ),
    )
    inp = month_input(
        period="2026-02",
        days_in_period=28,
        paid_days=D("28"),
        segments=(seg,),
        profile=m.Profile(esi_covered=True, age=25, gender="male", state="MH"),
    )
    a = amounts(m.compute_month(inp, OPTS, RULES))
    assert a["ESI_EE"] == D("132") and a["ESI_ER"] == D("569")  # 17500 * 0.75% = 131.25 -> 132
    assert a["PT"] == D("300")
    assert a["PF_EE"] == D("1080")


def test_lwf_in_june_and_pf_not_applicable():
    a = amounts(
        m.compute_month(
            month_input(period="2026-06", profile=m.Profile(pf_applicable=False, gender="male")),
            OPTS,
            RULES,
        )
    )
    assert a["LWF_EE"] == D("12") and a["LWF_ER"] == D("36")
    assert "PF_EE" not in a


def test_overtime_uses_overtime_wage_base():
    r = m.compute_month(month_input(overtime_hours=D("10")), OPTS, RULES)
    # 20000 basic / 26 days / 8 hours * 2 * 10 h = 1923.08 -> 1923
    assert amounts(r)["OT"] == D("1923")
    assert r.wages["esi"] == D("20000") + 10000 + 8000 + 1600 + 1923


def test_one_time_items_and_reimbursement_claims():
    inp = month_input(
        one_time=(
            m.OneTime(BONUS, D("5000"), "adjustment:1"),
            m.OneTime(RECOVERY, D("700"), "adjustment:2"),
            m.OneTime(CLAIM, D("1500"), "claim:9"),
        )
    )
    r = m.compute_month(inp, OPTS, RULES)
    a = amounts(r)
    assert a["INCENTIVE"] == D("5000") and a["RECOVERY"] == D("700") and a["REIMB"] == D("1500")
    assert r.gross_earnings == D("39600") + 5000 + 1500
    assert r.wages["pt"] == D("39600") + 5000  # claims are not wages


def test_loans_skipped_when_net_too_low_and_errors_flagged():
    seg = m.SalarySegment(1, 30, (m.SalaryAmount(BASIC, D("5000")),))
    inp = month_input(
        segments=(seg,), loans=(m.LoanDue(11, 1, D("2000")), m.LoanDue(12, 2, D("4000")))
    )
    r = m.compute_month(inp, OPTS, RULES)
    assert r.loans_deducted == (11,) and r.status == "warning"
    assert any("not recovered" in msg for msg in r.messages)
    broke = m.compute_month(
        month_input(segments=(seg,), one_time=(m.OneTime(RECOVERY, D("9000"), "x"),)), OPTS, RULES
    )
    assert broke.status == "error"


def test_net_rounding_line():
    seg = m.SalarySegment(
        1,
        30,
        (
            m.SalaryAmount(
                ComponentDef("BASIC", "Basic", "earning", rounding="paise"), D("10000.40")
            ),
        ),
    )
    r = m.compute_month(
        month_input(segments=(seg,), profile=m.Profile(pf_applicable=False, pt_applicable=False)),
        OPTS,
        RULES,
    )
    assert r.net_pay == D("10000.00")
    assert amounts(r)["NET_ROUND"] == D("-0.40")


def test_tds_line_and_zero_paid_days():
    r = m.compute_month(month_input(tds=D("2500.4")), OPTS, RULES)
    assert amounts(r)["TDS"] == D("2500")
    zero = m.compute_month(month_input(paid_days=D("0"), lop_days=D("30")), OPTS, RULES)
    assert zero.status == "warning" and zero.gross_earnings == D("1600")


def test_snapshot_round_trip_reproduces_result():
    inp = month_input(
        overtime_hours=D("3.5"),
        loans=(m.LoanDue(1, 1, D("1000")),),
        one_time=(m.OneTime(BONUS, D("100"), "a:1"),),
        arrears=(m.ArrearItem("BASIC", "Basic", "earning", D("500"), "2026-10"),),
    )
    restored = m.MonthInput.from_json(inp.to_json())
    assert restored == inp
    assert m.compute_month(restored, OPTS, RULES) == m.compute_month(inp, OPTS, RULES)


def test_arrears_for_back_dated_revision():
    paid = m.compute_month(month_input(), OPTS, RULES)
    revised_seg = m.SalarySegment(
        2,
        30,
        (
            m.SalaryAmount(BASIC, D("22000")),
            m.SalaryAmount(HRA, D("11000")),
            m.SalaryAmount(SPL, D("8000")),
        ),
    )
    redo = m.compute_month(m.salary_only(month_input(segments=(revised_seg,))), OPTS, RULES)
    names = {
        "BASIC": ("Basic", "earning"),
        "HRA": ("HRA", "earning"),
        "SPL": ("Special", "earning"),
        "CONV": ("Conveyance", "earning"),
    }
    items = {i.code: i.amount for i in m.arrear_items(paid.amounts(), names, redo, "2026-10")}
    assert items == {
        "BASIC": D("2000"),
        "HRA": D("1000"),
        "CONV": D("-1600"),
    }  # PF unchanged: capped
    current = m.compute_month(
        month_input(
            arrears=tuple(m.ArrearItem(c, c, "earning", a, "2026-10") for c, a in items.items())
        ),
        OPTS,
        RULES,
    )
    arrear_lines = [ln for ln in current.lines if ln.is_arrear]
    assert {ln.code for ln in arrear_lines} == {"BASIC", "HRA", "CONV"}
    assert current.gross_earnings == D("39600") + 2000 + 1000 - 1600
    assert amounts(current)["PF_EE"] == D("1800")  # arrears stay out of this month's PF base


def test_arrears_include_pf_difference_below_ceiling():
    low = m.SalarySegment(1, 30, (m.SalaryAmount(BASIC, D("10000")),))
    high = m.SalarySegment(2, 30, (m.SalaryAmount(BASIC, D("12000")),))
    paid = m.compute_month(month_input(segments=(low,)), OPTS, RULES)
    redo = m.compute_month(m.salary_only(month_input(segments=(high,))), OPTS, RULES)
    items = {
        i.code: i.amount
        for i in m.arrear_items(paid.amounts(), {"BASIC": ("Basic", "earning")}, redo, "2026-10")
    }
    assert items["BASIC"] == D("2000") and items["PF_EE"] == D("240")
    assert items["PF_EPF_ER"] + items["PF_EPS_ER"] == D("240")


# ============================================================================ loans
def test_emi_and_schedule_reducing_balance():
    emi = loans.emi_amount(D("100000"), D("12"), 12)
    assert emi == D("8885")  # 8884.88 rounded up
    rows = loans.schedule(D("100000"), D("12"), 12, dt.date(2026, 12, 15))
    assert rows[0].due_month == dt.date(2026, 12, 1) and rows[0].interest == D("1000")
    assert rows[-1].closing == 0 and len(rows) == 12
    assert sum(r.principal for r in rows) == D("100000")
    assert rows[1].due_month == dt.date(2027, 1, 1)


def test_zero_interest_advance_and_prepayment_shortens_tenure():
    rows = loans.schedule(D("10000"), D("0"), 3, dt.date(2026, 12, 1))
    assert [r.amount for r in rows] == [D("3334"), D("3334"), D("3332")]
    shorter = loans.schedule(D("6000"), D("0"), 3, dt.date(2027, 1, 1), emi=D("3334"))
    assert len(shorter) == 2
    with pytest.raises(ValueError, match="positive"):
        loans.emi_amount(D("0"), D("10"), 3)
    with pytest.raises(ValueError, match="interest"):
        loans.schedule(D("100000"), D("24"), 12, dt.date(2026, 12, 1), emi=D("100"))


def test_arrears_ignore_one_time_items_but_keep_them_in_esi_wages():
    low = m.SalarySegment(1, 30, (m.SalaryAmount(BASIC, D("9000")), m.SalaryAmount(HRA, D("4000"))))
    high = m.SalarySegment(
        2, 30, (m.SalaryAmount(BASIC, D("10000")), m.SalaryAmount(HRA, D("4000")))
    )
    extra = (m.OneTime(BONUS, D("3000"), "adjustment:7"),)
    profile = m.Profile(esi_covered=True, age=30, gender="male", state="MH")
    paid_month = m.compute_month(
        month_input(segments=(low,), one_time=extra, profile=profile), OPTS, RULES
    )
    paid = {ln.code: ln.amount for ln in paid_month.lines if "source" not in ln.meta}
    redo = m.compute_month(
        m.salary_only(month_input(segments=(high,), one_time=extra, profile=profile)), OPTS, RULES
    )
    names = {"BASIC": ("Basic", "earning"), "HRA": ("HRA", "earning")}
    items = {i.code: i.amount for i in m.arrear_items(paid, names, redo, "2026-10")}
    assert "INCENTIVE" not in items
    assert items["BASIC"] == D("1000")
    # ESI wage 16,000 -> 17,000 (incentive counted both times): 0.75% of the 1,000 increase
    assert items["ESI_EE"] == D("8")
