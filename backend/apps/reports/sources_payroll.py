"""Payroll, statutory, tax and loan reports (read-only over locked payroll data)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.db.models import Count, Q

from apps.employees.models import BankAccount
from apps.payroll.models import (
    EmployeeSalary,
    Loan,
    LoanEMI,
    PayrollEmployee,
    PayrollLine,
    PayrollRun,
)
from apps.tax.models import TaxComputation

from .registry import (
    BRANCH,
    BRANCH_COL,
    CODE,
    DEPARTMENT,
    DEPT,
    MONTH,
    NAME,
    Column,
    Context,
    FilterSpec,
    Result,
    employee_cells,
    money_col,
    report,
)

ZERO = Decimal("0")
RUN_STATUS = FilterSpec(
    "runs",
    "Payroll runs",
    "choice",
    choices=(("final", "Locked and paid only"), ("all", "Include processed, not yet locked")),
    default="final",
)


def _runs(ctx: Context) -> Any:
    """Runs for the month. Reversed runs and their reversals cancel out, so both are left out."""
    statuses = [PayrollRun.Status.LOCKED, PayrollRun.Status.PAID]
    if ctx.params.get("runs") == "all":
        statuses += [PayrollRun.Status.PROCESSED, PayrollRun.Status.REVIEWED]
    return PayrollRun.objects.filter(
        company=ctx.company,
        period_start=ctx.params["month"],
        status__in=statuses,
        run_type=PayrollRun.RunType.REGULAR,
    )


def _payroll_rows(ctx: Context) -> Any:
    return (
        PayrollEmployee.objects.filter(run__in=_runs(ctx), employee__in=ctx.employees)
        .select_related("employee__department", "employee__branch__state", "run")
        .order_by("employee__employee_code", "run__period_start", "pk")
    )


# ---------------------------------------------------------------------------- salary register
@report(
    "salary_register",
    "Salary register",
    category="Payroll",
    description="One row per employee with every pay head for the month.",
    permission="payroll.view",
    columns=(
        CODE,
        NAME,
        DEPT,
        BRANCH_COL,
        Column("paid_days", "Paid days", "days", total=True),
        Column("lop_days", "LOP days", "days", total=True),
        money_col("gross", "Gross"),
        money_col("deductions", "Deductions"),
        money_col("net", "Net pay"),
        money_col("employer", "Employer cost"),
    ),
    filters=(MONTH, BRANCH, DEPARTMENT, RUN_STATUS),
)
def salary_register(ctx: Context) -> Result:
    from .registry import REPORTS

    pes = list(_payroll_rows(ctx).prefetch_related("lines"))
    heads: dict[str, tuple[int, str]] = {}
    for pe in pes:
        for ln in pe.lines.all():
            heads.setdefault(ln.code, (ln.order, ln.name))
    head_cols = [
        money_col(f"c_{code}", name)
        for code, (_, name) in sorted(heads.items(), key=lambda kv: kv[1])
    ]
    rows: dict[int, dict[str, Any]] = {}
    for pe in pes:
        row = rows.setdefault(
            pe.employee_id,
            {
                **employee_cells(pe.employee),
                "paid_days": ZERO,
                "lop_days": ZERO,
                "gross": ZERO,
                "deductions": ZERO,
                "net": ZERO,
                "employer": ZERO,
            },
        )
        row["paid_days"] += pe.paid_days
        row["lop_days"] += pe.lop_days
        row["gross"] += pe.gross_earnings
        row["deductions"] += pe.total_deductions
        row["net"] += pe.net_pay
        row["employer"] += pe.employer_contributions
        for ln in pe.lines.all():
            row[f"c_{ln.code}"] = row.get(f"c_{ln.code}", ZERO) + ln.amount
    base = list(REPORTS["salary_register"].columns)
    columns = base[:6] + head_cols + base[6:]
    return Result(list(rows.values()), columns=columns)


# ---------------------------------------------------------------------------- bank statement
@report(
    "bank_statement",
    "Bank statement",
    category="Payroll",
    description="Net pay by employee and bank account for locked runs; held salaries are excluded.",
    permission="payroll.view",
    columns=(
        CODE,
        NAME,
        Column("bank_name", "Bank"),
        Column("ifsc", "IFSC"),
        Column("account_number", "Account number", sensitive=True),
        Column("account_holder", "Account holder", default=False),
        money_col("net", "Net pay"),
        Column("paid_on", "Paid on", "date"),
        Column("reference", "Payment reference", default=False),
    ),
    filters=(MONTH, BRANCH, DEPARTMENT),
)
def bank_statement(ctx: Context) -> Result:
    ctx.params["runs"] = "final"
    pes = list(_payroll_rows(ctx).select_related("bank_account").filter(net_pay__gt=0))
    primary = {
        b.employee_id: b
        for b in BankAccount.objects.filter(
            employee_id__in=[pe.employee_id for pe in pes], is_primary=True
        )
    }
    rows = []
    notes = []
    held = 0
    for pe in pes:
        if pe.is_on_hold and not pe.hold_released:
            held += 1
            continue
        acct = pe.bank_account or primary.get(pe.employee_id)
        rows.append(
            {
                "employee_code": pe.employee.employee_code,
                "name": pe.employee.full_name,
                "bank_name": acct.bank_name if acct else "",
                "ifsc": acct.ifsc if acct else "",
                "account_number": acct.account_number if acct else "",
                "account_holder": acct.account_holder_name if acct else "",
                "net": pe.net_pay,
                "paid_on": pe.run.paid_on,
                "reference": pe.run.payment_reference,
            }
        )
    if held:
        notes.append(f"{held} held salar{'y' if held == 1 else 'ies'} not included.")
    return Result(rows, notes=notes)


# ---------------------------------------------------------------------------- statutory registers
def _lines_by_employee(
    ctx: Context, codes: tuple[str, ...]
) -> tuple[list[Any], dict[int, dict[str, tuple[Decimal, Decimal]]]]:
    """Payroll rows plus, per employee, code -> (amount, wage base) summed over the month."""
    pes = list(_payroll_rows(ctx))
    out: dict[int, dict[str, tuple[Decimal, Decimal]]] = defaultdict(dict)
    for ln in PayrollLine.objects.filter(payroll_employee__in=pes, code__in=codes).values(
        "payroll_employee__employee_id", "code", "amount", "basis"
    ):
        emp = ln["payroll_employee__employee_id"]
        amt, base = out[emp].get(ln["code"], (ZERO, ZERO))
        out[emp][ln["code"]] = (amt + ln["amount"], base + (ln["basis"] or ZERO))
    seen: set[int] = set()
    unique = []
    for pe in pes:
        if pe.employee_id not in seen:
            seen.add(pe.employee_id)
            unique.append(pe)
    return unique, out


PF_CODES = ("PF_EE", "PF_EPF_ER", "PF_EPS_ER", "PF_EDLI_ER", "PF_ADMIN_ER")


@report(
    "pf_register",
    "PF register",
    category="Statutory",
    description="Provident Fund wages and contributions by employee for the month.",
    permission="payroll.view",
    columns=(
        CODE,
        NAME,
        Column("uan", "UAN", sensitive=True),
        money_col("pf_wage", "PF wage"),
        money_col("eps_wage", "EPS wage"),
        money_col("pf_ee", "Employee PF"),
        money_col("epf_er", "Employer EPF"),
        money_col("eps_er", "Employer EPS"),
        money_col("edli", "EDLI", default=False),
        money_col("admin", "Admin charges", default=False),
        money_col("total", "Total remittance"),
    ),
    filters=(MONTH, BRANCH, DEPARTMENT, RUN_STATUS),
)
def pf_register(ctx: Context) -> Result:
    pes, lines = _lines_by_employee(ctx, PF_CODES)
    rows = []
    for pe in pes:
        ln = lines.get(pe.employee_id, {})
        if not ln or all(a == 0 for a, _ in ln.values()):
            continue

        def amt(code: str, ln: dict[str, tuple[Decimal, Decimal]] = ln) -> Decimal:
            return ln.get(code, (ZERO, ZERO))[0]

        rows.append(
            {
                "employee_code": pe.employee.employee_code,
                "name": pe.employee.full_name,
                "uan": pe.employee.uan,
                "pf_wage": ln.get("PF_EE", (ZERO, ZERO))[1],
                "eps_wage": ln.get("PF_EPS_ER", (ZERO, ZERO))[1],
                "pf_ee": amt("PF_EE"),
                "epf_er": amt("PF_EPF_ER"),
                "eps_er": amt("PF_EPS_ER"),
                "edli": amt("PF_EDLI_ER"),
                "admin": amt("PF_ADMIN_ER"),
                "total": sum((amt(c) for c in PF_CODES), ZERO),
            }
        )
    return Result(rows)


@report(
    "esi_register",
    "ESI register",
    category="Statutory",
    description="ESI wages and contributions for covered employees.",
    permission="payroll.view",
    columns=(
        CODE,
        NAME,
        Column("ip_number", "IP number", sensitive=True),
        Column("paid_days", "Paid days", "days"),
        money_col("esi_wage", "ESI wage"),
        money_col("esi_ee", "Employee ESI"),
        money_col("esi_er", "Employer ESI"),
        money_col("total", "Total"),
    ),
    filters=(MONTH, BRANCH, DEPARTMENT, RUN_STATUS),
)
def esi_register(ctx: Context) -> Result:
    pes, lines = _lines_by_employee(ctx, ("ESI_EE", "ESI_ER"))
    rows = []
    for pe in pes:
        ln = lines.get(pe.employee_id, {})
        ee, wage = ln.get("ESI_EE", (ZERO, ZERO))
        er, wage_er = ln.get("ESI_ER", (ZERO, ZERO))
        if ee == 0 and er == 0:
            continue
        rows.append(
            {
                "employee_code": pe.employee.employee_code,
                "name": pe.employee.full_name,
                "ip_number": pe.employee.esi_ip_number,
                "paid_days": pe.paid_days,
                "esi_wage": wage or wage_er,
                "esi_ee": ee,
                "esi_er": er,
                "total": ee + er,
            }
        )
    return Result(rows)


@report(
    "pt_register",
    "Professional tax register",
    category="Statutory",
    description="Professional tax deducted by state of the employee's branch.",
    permission="payroll.view",
    columns=(
        CODE,
        NAME,
        Column("state", "State"),
        money_col("pt_wage", "PT wage"),
        money_col("professional_tax", "Professional tax"),
    ),
    filters=(MONTH, BRANCH, DEPARTMENT, RUN_STATUS),
)
def pt_register(ctx: Context) -> Result:
    pes, lines = _lines_by_employee(ctx, ("PT",))
    rows = []
    for pe in pes:
        amount, wage = lines.get(pe.employee_id, {}).get("PT", (ZERO, ZERO))
        if amount == 0:
            continue
        rows.append(
            {
                "employee_code": pe.employee.employee_code,
                "name": pe.employee.full_name,
                "state": pe.employee.branch.state.name if pe.employee.branch_id else "",
                "pt_wage": wage,
                "professional_tax": amount,
            }
        )
    rows.sort(key=lambda r: (r["state"], r["employee_code"]))
    return Result(rows)


@report(
    "lwf_register",
    "Labour welfare fund register",
    category="Statutory",
    description="Labour welfare fund contributions by state for the month.",
    permission="payroll.view",
    columns=(
        CODE,
        NAME,
        Column("state", "State"),
        money_col("lwf_wage", "LWF wage", default=False),
        money_col("lwf_ee", "Employee LWF"),
        money_col("lwf_er", "Employer LWF"),
        money_col("total", "Total"),
    ),
    filters=(MONTH, BRANCH, DEPARTMENT, RUN_STATUS),
)
def lwf_register(ctx: Context) -> Result:
    pes, lines = _lines_by_employee(ctx, ("LWF_EE", "LWF_ER"))
    rows = []
    for pe in pes:
        ln = lines.get(pe.employee_id, {})
        ee, wage = ln.get("LWF_EE", (ZERO, ZERO))
        er, _ = ln.get("LWF_ER", (ZERO, ZERO))
        if ee == 0 and er == 0:
            continue
        rows.append(
            {
                "employee_code": pe.employee.employee_code,
                "name": pe.employee.full_name,
                "state": pe.employee.branch.state.name if pe.employee.branch_id else "",
                "lwf_wage": wage,
                "lwf_ee": ee,
                "lwf_er": er,
                "total": ee + er,
            }
        )
    rows.sort(key=lambda r: (r["state"], r["employee_code"]))
    return Result(rows)


# ---------------------------------------------------------------------------- CTC
@report(
    "ctc",
    "CTC report",
    category="Payroll",
    description="Annual CTC and its breakup for everyone employed on the date.",
    permission="payroll.view",
    columns=(
        CODE,
        NAME,
        DEPT,
        Column("grade", "Grade", default=False),
        Column("structure", "Salary structure"),
        Column("effective_from", "Effective from", "date"),
        money_col("monthly_gross", "Monthly gross"),
        money_col("annual_ctc", "Annual CTC"),
    ),
    filters=(
        FilterSpec("as_of", "As of", "date"),
        BRANCH,
        DEPARTMENT,
        FilterSpec(
            "breakup",
            "Breakup",
            "choice",
            choices=(("no", "Totals only"), ("yes", "One column per pay head (annual)")),
            default="no",
        ),
    ),
)
def ctc(ctx: Context) -> Result:
    from .registry import REPORTS

    day = ctx.params.get("as_of") or ctx.today
    salaries = list(
        EmployeeSalary.objects.filter(
            employee__in=ctx.employees.filter(date_of_joining__lte=day).filter(
                Q(date_of_leaving__isnull=True) | Q(date_of_leaving__gte=day)
            ),
            effective_from__lte=day,
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=day))
        .select_related("employee__department", "employee__branch", "employee__grade", "structure")
        .prefetch_related("lines__component")
        .order_by("employee__employee_code")
    )
    breakup = ctx.params.get("breakup") == "yes"
    heads: dict[str, tuple[int, str]] = {}
    rows = []
    for s in salaries:
        e = s.employee
        row = {
            **employee_cells(e),
            "grade": e.grade.name if e.grade else "",
            "structure": s.structure.name,
            "effective_from": s.effective_from,
            "monthly_gross": s.monthly_gross,
            "annual_ctc": s.annual_ctc,
        }
        if breakup:
            for ln in s.lines.all():
                heads.setdefault(ln.component.code, (ln.component.payslip_order, ln.component.name))
                row[f"c_{ln.component.code}"] = ln.annual_amount
        rows.append(row)
    columns = list(REPORTS["ctc"].columns)
    if breakup:
        columns += [
            money_col(f"c_{code}", name)
            for code, (_, name) in sorted(heads.items(), key=lambda kv: kv[1])
        ]
    return Result(rows, columns=columns)


# ---------------------------------------------------------------------------- TDS projection
@report(
    "tds_projection",
    "TDS projection",
    category="Tax",
    description="Projected tax for the year and what is left to deduct, from the latest payroll.",
    permission="tax.view",
    columns=(
        CODE,
        NAME,
        Column("pan", "PAN", sensitive=True, default=False),
        Column("regime", "Regime"),
        Column("as_of", "As of payroll", "date", default=False),
        money_col("gross_salary", "Gross salary"),
        money_col("exemptions", "Exemptions", default=False),
        money_col("standard_deduction", "Standard deduction", default=False),
        money_col("deductions", "Deductions"),
        money_col("taxable_income", "Taxable income"),
        money_col("total_tax", "Tax for the year"),
        money_col("tds_till_date", "TDS till date"),
        money_col("balance", "Balance to deduct"),
        Column("months_remaining", "Months left", "number"),
        money_col("monthly_tds", "Monthly TDS"),
    ),
    filters=(FilterSpec("fy", "Financial year", "fy", required=True), BRANCH, DEPARTMENT),
)
def tds_projection(ctx: Context) -> Result:
    latest = (
        TaxComputation.objects.filter(
            company=ctx.company, fy_start_year=ctx.params["fy"], employee__in=ctx.employees
        )
        .select_related("employee", "payroll_employee__run")
        .order_by("employee__employee_code", "employee_id", "-created_at", "-pk")
        .distinct("employee__employee_code", "employee_id")
    )
    rows = []
    for t in latest:
        rows.append(
            {
                "employee_code": t.employee.employee_code,
                "name": t.employee.full_name,
                "pan": t.employee.pan,
                "regime": t.get_regime_display(),
                "as_of": t.payroll_employee.run.period_start if t.payroll_employee else None,
                "gross_salary": t.gross_salary,
                "exemptions": t.exemptions,
                "standard_deduction": t.standard_deduction,
                "deductions": t.deductions,
                "taxable_income": t.taxable_income,
                "total_tax": t.total_tax,
                "tds_till_date": t.tds_till_date,
                "balance": t.total_tax - t.tds_till_date,
                "months_remaining": t.months_remaining,
                "monthly_tds": t.monthly_tds,
            }
        )
    return Result(rows)


# ---------------------------------------------------------------------------- loans
@report(
    "loan_outstanding",
    "Loan outstanding",
    category="Payroll",
    description="Loans and salary advances with what is still to be recovered.",
    permission="loan.view",
    columns=(
        CODE,
        NAME,
        Column("loan_type", "Type"),
        Column("status", "Status", default=False),
        money_col("principal", "Principal"),
        Column("interest_rate", "Interest %", "number", default=False),
        money_col("emi", "EMI"),
        Column("disbursed_on", "Disbursed on", "date"),
        Column("emis_recovered", "EMIs recovered", "number"),
        Column("emis_left", "EMIs left", "number"),
        money_col("outstanding", "Outstanding principal"),
        Column("next_emi", "Next EMI month", "date"),
    ),
    filters=(
        FilterSpec(
            "status",
            "Status",
            "choice",
            choices=(("disbursed", "Running"), ("closed", "Closed"), ("all", "All disbursed")),
            default="disbursed",
        ),
        BRANCH,
        DEPARTMENT,
    ),
)
def loan_outstanding(ctx: Context) -> Result:
    status = ctx.params.get("status") or "disbursed"
    qs = Loan.objects.filter(company=ctx.company, employee__in=ctx.employees)
    qs = (
        qs.filter(status__in=[Loan.Status.DISBURSED, Loan.Status.CLOSED])
        if status == "all"
        else qs.filter(status=status)
    )
    qs = (
        qs.select_related("employee")
        .annotate(
            recovered=Count(
                "emis",
                filter=Q(emis__status__in=[LoanEMI.Status.DEDUCTED, LoanEMI.Status.PREPAID]),
            ),
            left=Count("emis", filter=Q(emis__status=LoanEMI.Status.DUE)),
        )
        .order_by("employee__employee_code", "disbursed_on")
    )
    next_due: dict[int, Any] = {}
    for emi in LoanEMI.objects.filter(loan__in=qs, status=LoanEMI.Status.DUE).order_by("due_month"):
        next_due.setdefault(emi.loan_id, emi.due_month)
    rows = [
        {
            "employee_code": ln.employee.employee_code,
            "name": ln.employee.full_name,
            "loan_type": ln.get_loan_type_display(),
            "status": ln.get_status_display(),
            "principal": ln.principal,
            "interest_rate": ln.interest_rate,
            "emi": ln.emi_amount,
            "disbursed_on": ln.disbursed_on,
            "emis_recovered": ln.recovered,
            "emis_left": ln.left,
            "outstanding": ln.outstanding_principal,
            "next_emi": next_due.get(ln.pk),
        }
        for ln in qs
    ]
    return Result(rows)
