"""Payroll use cases: setup, salary assignment, and the run lifecycle
(draft -> processing -> processed -> reviewed -> locked -> paid; reversal; arrears)."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.attendance.models import AttendancePeriod, AttendanceSummary
from apps.core import audit, context
from apps.core.money import ZERO
from apps.employees.models import BankAccount, Employee
from apps.leave.engine import month_bounds
from apps.org.models import Company
from apps.statutory import engine as stat
from apps.statutory.selectors import MissingRule, RuleBook
from apps.tax import selectors as tax_selectors
from apps.tax import services as tax_services
from apps.tax.engine import TaxRuleError
from apps.tax.models import FBPAllocation, TaxComputation

from .engine import monthly as m
from .engine.structure import (
    Breakup,
    BreakupContext,
    StructureError,
    StructureLine,
    compute_breakup,
)
from .engine.types import ComponentDef
from .models import (
    Arrear,
    ComponentKind,
    EmployeeSalary,
    EmployeeSalaryLine,
    LoanEMI,
    OvertimeEntry,
    PayrollAdjustment,
    PayrollEmployee,
    PayrollLine,
    PayrollRun,
    PayrollSettings,
    ReimbursementCategory,
    ReimbursementClaim,
    SalaryComponent,
    SalaryHold,
    SalaryStructure,
    StructureComponent,
)

Status = PayrollRun.Status
ARREAR_WINDOW_MONTHS = 24

# code, name, kind, order, flags. Statutory heads exist so payslip lines link to components.
SYSTEM_COMPONENTS: list[tuple[str, str, str, int, dict[str, bool]]] = [
    (
        "OT",
        "Overtime",
        ComponentKind.EARNING,
        50,
        {"in_esi_wage": True, "in_pt_wage": True, "in_lwf_wage": True, "is_prorated": False},
    ),
    (
        "REIMB",
        "Reimbursement",
        ComponentKind.REIMBURSEMENT,
        80,
        {"is_taxable": False, "is_prorated": False},
    ),
    ("REIMB_TAX", "Taxable reimbursement", ComponentKind.EARNING, 81, {"is_prorated": False}),
    (
        "FBP",
        "Flexible benefits (paid as claims)",
        ComponentKind.REIMBURSEMENT,
        82,
        {"is_taxable": False},
    ),
    (
        "FBP_TAXABLE",
        "Unclaimed flexible benefits",
        ComponentKind.EARNING,
        83,
        {"is_prorated": False},
    ),
    ("STAT_BONUS", "Statutory bonus", ComponentKind.EARNING, 84, {"is_prorated": False}),
    ("PF_EE", "Provident Fund", ComponentKind.DEDUCTION, 500, {"is_taxable": False}),
    ("ESI_EE", "ESI", ComponentKind.DEDUCTION, 510, {"is_taxable": False}),
    ("PT", "Professional Tax", ComponentKind.DEDUCTION, 520, {"is_taxable": False}),
    ("LWF_EE", "Labour Welfare Fund", ComponentKind.DEDUCTION, 530, {"is_taxable": False}),
    ("TDS", "Income Tax (TDS)", ComponentKind.DEDUCTION, 540, {"is_taxable": False}),
    ("LOAN", "Loan / advance recovery", ComponentKind.DEDUCTION, 600, {"is_taxable": False}),
    ("PF_EPF_ER", "Employer EPF", ComponentKind.EMPLOYER, 700, {}),
    ("PF_EPS_ER", "Employer EPS (pension)", ComponentKind.EMPLOYER, 710, {}),
    ("PF_EDLI_ER", "EDLI", ComponentKind.EMPLOYER, 720, {}),
    ("PF_ADMIN_ER", "PF admin charges", ComponentKind.EMPLOYER, 730, {}),
    ("ESI_ER", "Employer ESI", ComponentKind.EMPLOYER, 740, {}),
    ("LWF_ER", "Employer LWF", ComponentKind.EMPLOYER, 750, {}),
]

# component.tax_head values read by the tax engine (HRA exemption needs basic and HRA)
TAX_HEADS = {"BASIC": "basic", "HRA": "hra"}

STARTER_COMPONENTS: list[tuple[str, str, str, int, dict[str, bool]]] = [
    (
        "BASIC",
        "Basic",
        ComponentKind.EARNING,
        1,
        {
            "in_pf_wage": True,
            "in_esi_wage": True,
            "in_pt_wage": True,
            "in_lwf_wage": True,
            "in_gratuity_wage": True,
            "in_bonus_wage": True,
            "in_labour_code_wage": True,
            "in_overtime_wage": True,
        },
    ),
    (
        "HRA",
        "House rent allowance",
        ComponentKind.EARNING,
        2,
        {"in_esi_wage": True, "in_pt_wage": True, "in_lwf_wage": True},
    ),
    (
        "CONV",
        "Conveyance allowance",
        ComponentKind.EARNING,
        3,
        {"in_esi_wage": True, "in_pt_wage": True, "in_lwf_wage": True},
    ),
    (
        "SPL",
        "Special allowance",
        ComponentKind.EARNING,
        4,
        {"in_esi_wage": True, "in_pt_wage": True, "in_lwf_wage": True},
    ),
    (
        "INCENTIVE",
        "Incentive",
        ComponentKind.EARNING,
        60,
        {"in_esi_wage": True, "in_pt_wage": True, "is_prorated": False},
    ),
    ("BONUS", "Bonus", ComponentKind.EARNING, 61, {"in_pt_wage": True, "is_prorated": False}),
    ("RECOVERY", "Other recovery", ComponentKind.DEDUCTION, 610, {"is_prorated": False}),
]

STARTER_CATEGORIES = [
    ("FUEL", "Fuel", False),
    ("PHONE", "Mobile & internet", False),
    ("MEDICAL", "Medical", True),
    ("TRAVEL", "Local travel", False),
    ("OTHER", "Other", True),
]


# ============================================================================ setup
def settings_for(company: Company) -> PayrollSettings:
    s, _ = PayrollSettings.objects.get_or_create(
        company=company, defaults={"tenant_id": company.tenant_id}
    )
    return s


@transaction.atomic
def ensure_setup(company: Company) -> None:
    """System pay heads, a starter structure and reimbursement categories (idempotent)."""
    settings_for(company)
    for code, name, kind, order, flags in SYSTEM_COMPONENTS:
        SalaryComponent.objects.get_or_create(
            company=company,
            code=code,
            defaults={
                "tenant_id": company.tenant_id,
                "name": name,
                "kind": kind,
                "is_system": True,
                "payslip_order": order,
                **{"is_taxable": True, **flags},
            },
        )
    for code, head in TAX_HEADS.items():
        SalaryComponent.objects.filter(company=company, code=code, tax_head="").update(
            tax_head=head
        )
    if not SalaryComponent.objects.filter(company=company, is_system=False).exists():
        comps = {}
        for code, name, kind, order, flags in STARTER_COMPONENTS:
            comps[code] = SalaryComponent.objects.create(
                tenant_id=company.tenant_id,
                company=company,
                code=code,
                name=name,
                kind=kind,
                payslip_order=order,
                tax_head=TAX_HEADS.get(code, ""),
                **flags,
            )
        structure = SalaryStructure.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            name="Standard",
            description="Basic 40% of CTC, HRA 50% of basic, conveyance, special allowance balances",
        )
        for order, (code, calc, value, base, formula_text) in enumerate(
            [
                ("BASIC", "percent_of_ctc", Decimal("40"), None, ""),
                ("HRA", "percent_of_component", Decimal("50"), "BASIC", ""),
                ("CONV", "formula", ZERO, None, "1600 if CTC >= 20000 else 800"),
                ("SPL", "balancing", ZERO, None, ""),
            ]
        ):
            StructureComponent.objects.create(
                structure=structure,
                component=comps[code],
                calc_type=calc,
                value=value,
                base_component=comps[base] if base else None,
                formula=formula_text,
                order=order,
            )
    if not ReimbursementCategory.objects.filter(company=company).exists():
        for code, name, taxable in STARTER_CATEGORIES:
            ReimbursementCategory.objects.create(
                tenant_id=company.tenant_id,
                company=company,
                code=code,
                name=name,
                is_taxable=taxable,
            )


def component_def(c: SalaryComponent) -> ComponentDef:
    return ComponentDef(
        code=c.code,
        name=c.name,
        kind=c.kind,
        rounding=c.rounding,
        is_prorated=c.is_prorated,
        is_taxable=c.is_taxable,
        in_pf_wage=c.in_pf_wage,
        in_esi_wage=c.in_esi_wage,
        in_pt_wage=c.in_pt_wage,
        in_lwf_wage=c.in_lwf_wage,
        in_labour_code_wage=c.in_labour_code_wage,
        in_overtime_wage=c.in_overtime_wage,
        order=c.payslip_order,
    )


def options_for(s: PayrollSettings) -> m.Options:
    return m.Options(
        pf=stat.PFSettings(
            s.pf_employee_on_actual, s.pf_employer_on_actual, s.pf_include_admin_charges
        ),
        pf_enabled=s.pf_enabled,
        esi_enabled=s.esi_enabled,
        pt_enabled=s.pt_enabled,
        lwf_enabled=s.lwf_enabled,
        apply_labour_code_wage=s.apply_labour_code_wage,
        proration=s.proration,
        fixed_divisor_days=s.fixed_divisor_days,
        net_rounding=s.net_pay_rounding,
        overtime_multiplier=s.overtime_multiplier,
        overtime_divisor_days=s.overtime_divisor_days,
        overtime_hours_per_day=s.overtime_hours_per_day,
    )


def rules_for(book: RuleBook, state: str) -> m.Rules:
    return m.Rules(
        pf=book.pf,
        esi=book.esi,
        pt=tuple(book.pt.get(state, ())),
        lwf=tuple(book.lwf.get(state, ())),
        wage_definition=book.wage_definition,
    )


def age_on(employee: Employee, day: dt.date) -> int | None:
    dob = employee.date_of_birth
    if dob is None:
        return None
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


# ============================================================================ salary
def structure_lines(structure: SalaryStructure) -> list[StructureLine]:
    return [
        StructureLine(
            component=component_def(sc.component),
            calc_type=sc.calc_type,
            value=sc.value,
            base_code=sc.base_component.code if sc.base_component else None,
            formula=sc.formula,
        )
        for sc in structure.lines.select_related("component", "base_component")
    ]


def balancing_component(structure: SalaryStructure) -> SalaryComponent | None:
    line = (
        structure.lines.filter(calc_type=StructureComponent.CalcType.BALANCING)
        .select_related("component")
        .first()
    )
    return line.component if line else None


def breakup_for(
    structure: SalaryStructure, annual_ctc: Decimal, on: dt.date, employee: Employee | None = None
) -> Breakup:
    s = settings_for(structure.company)
    book = RuleBook.load(on)
    ctx = BreakupContext(
        pf_rule=book.pf if s.pf_enabled else None,
        esi_rule=book.esi if s.esi_enabled else None,
        pf_settings=options_for(s).pf,
        pf_applicable=employee.is_pf_applicable if employee else True,
        esi_enabled=s.esi_enabled and (employee.is_esi_applicable if employee else True),
        esi_disabled_person=employee.is_disabled_person if employee else False,
        age=age_on(employee, on) if employee else None,
        wage_rule=book.wage_definition,
        apply_labour_code_wage=s.apply_labour_code_wage,
    )
    try:
        return compute_breakup(structure_lines(structure), annual_ctc, ctx)
    except StructureError as exc:
        raise ValidationError(str(exc)) from exc


def salary_on(employee: Employee, day: dt.date) -> EmployeeSalary | None:
    return (
        EmployeeSalary.objects.filter(employee=employee, effective_from__lte=day)
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=day))
        .first()
    )


@transaction.atomic
def assign_salary(
    employee: Employee,
    structure: SalaryStructure,
    annual_ctc: Decimal,
    effective_from: dt.date,
    reason: str = "revision",
    remarks: str = "",
) -> EmployeeSalary:
    """New CTC from a date. The current salary ends the day before. A back-dated revision
    into months already paid creates arrears in the next payroll run."""
    if structure.company_id != employee.company_id:
        raise ValidationError({"structure": "Structure belongs to another company."})
    if effective_from < employee.date_of_joining:
        raise ValidationError({"effective_from": "Cannot be before the date of joining."})
    later = EmployeeSalary.objects.filter(employee=employee, effective_from__gt=effective_from)
    if later.exists():
        raise ValidationError({"effective_from": "A later salary revision already exists."})
    breakup = breakup_for(structure, annual_ctc, effective_from, employee)
    same_day = EmployeeSalary.objects.filter(
        employee=employee, effective_from=effective_from
    ).first()
    if same_day is not None:  # correction of a revision: replace it
        audit.record("delete", same_day, before=audit.snapshot(same_day))
        same_day.delete()
    current = (
        EmployeeSalary.objects.select_for_update()
        .filter(employee=employee, effective_to__isnull=True)
        .first()
    )
    if current is not None:
        current.effective_to = effective_from - dt.timedelta(days=1)
        current.save(update_fields=["effective_to", "updated_at"])
    salary = EmployeeSalary.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        structure=structure,
        effective_from=effective_from,
        annual_ctc=annual_ctc,
        monthly_gross=breakup.monthly_gross,
        reason=reason,
        remarks=remarks,
        warnings=list(breakup.warnings),
    )
    components = {c.code: c for c in SalaryComponent.objects.filter(company=employee.company)}
    EmployeeSalaryLine.objects.bulk_create(
        [
            EmployeeSalaryLine(
                salary=salary,
                component=components[b.component.code],
                monthly_amount=b.monthly,
                annual_amount=b.annual,
            )
            for b in breakup.lines
        ]
    )
    audit.record(
        "create", salary, after={**audit.snapshot(salary), "warnings": list(breakup.warnings)}
    )
    return salary


# ============================================================================ runs
def _transition(run: PayrollRun, allowed: tuple[str, ...], action: str) -> None:
    if run.status not in allowed:
        raise ValidationError(f"Cannot {action} a run that is {run.status}.")


@transaction.atomic
def create_run(company: Company, year: int, month: int) -> PayrollRun:
    start, end = month_bounds(year, month)
    if (
        PayrollRun.objects.filter(company=company, period_start=start, run_type="regular")
        .exclude(status__in=[Status.REVERSED, Status.FAILED])
        .exists()
    ):
        raise ValidationError("A payroll run for this month already exists.")
    run = PayrollRun.objects.create(
        tenant_id=company.tenant_id, company=company, period_start=start, period_end=end
    )
    audit.record("create", run, after={"month": f"{year}-{month:02d}"})
    return run


@dataclass
class _Shared:
    """Everything loaded once per run (no per-employee queries for these)."""

    company: Company
    run: PayrollRun
    settings: PayrollSettings
    options: m.Options
    book: RuleBook
    components: dict[str, SalaryComponent]
    defs: dict[str, ComponentDef]
    salary_lines: dict[int, list[EmployeeSalaryLine]]
    locked_runs: dict[dt.date, PayrollRun]
    fbp: dict[int, list[Any]] = field(default_factory=dict)  # employee -> FBP allocations
    balancing: dict[int, str] = field(default_factory=dict)  # structure id -> component code


def _segments(
    salaries: list[EmployeeSalary],
    shared: _Shared,
    start: dt.date,
    end: dt.date,
    employee: Employee,
) -> tuple[m.SalarySegment, ...]:
    first = max(start, employee.date_of_joining)
    last = min(end, employee.date_of_leaving) if employee.date_of_leaving else end
    segments = []
    for s in salaries:
        lo = max(first, s.effective_from)
        hi = min(last, s.effective_to or last)
        if hi < lo:
            continue
        amounts = tuple(
            m.SalaryAmount(shared.defs[line.component.code], line.monthly_amount)
            for line in shared.salary_lines.get(s.pk, [])
        )
        amounts = _apply_fbp(amounts, shared, employee, s, lo)
        segments.append(m.SalarySegment(s.pk, (hi - lo).days + 1, amounts))
    return tuple(segments)


def _apply_fbp(
    amounts: tuple[m.SalaryAmount, ...],
    shared: _Shared,
    employee: Employee,
    salary: EmployeeSalary,
    day: dt.date,
) -> tuple[m.SalaryAmount, ...]:
    """Move the employee's FBP allocation out of the balancing pay head into the (claim-paid,
    non-taxable) FBP head, from the allocation's effective month within its FY (D-036)."""
    allocations = [
        a
        for a in shared.fbp.get(employee.pk, [])
        if a.effective_from <= day and tax_selectors.fy_of(day) == a.fy_start_year
    ]
    code = shared.balancing.get(salary.structure_id)
    if not allocations or code is None or "FBP" not in shared.defs:
        return amounts
    monthly = sum((tax_services.allocation_monthly(a) for a in allocations), ZERO)
    out = []
    for a in amounts:
        if a.component.code == code:
            monthly = min(monthly, a.monthly)
            out.append(m.SalaryAmount(a.component, a.monthly - monthly))
        else:
            out.append(a)
    out.append(m.SalaryAmount(shared.defs["FBP"], monthly))
    return tuple(out)


def _esi_covered(
    employee: Employee,
    segments: tuple[m.SalarySegment, ...],
    shared: _Shared,
    previous: dict[tuple[int, dt.date], bool],
) -> bool:
    """ESI coverage is fixed for a contribution period: whatever applied at its start (or on
    joining during it) holds until the period ends."""
    rule = shared.book.esi
    if rule is None or not shared.settings.esi_enabled or not employee.is_esi_applicable:
        return False
    run = shared.run
    cp_year, cp_month = stat.contribution_period_start(
        run.period_start.year, run.period_start.month, rule
    )
    cp_start = dt.date(cp_year, cp_month, 1)
    if cp_start < run.period_start:
        for (emp_id, period), covered in sorted(previous.items(), key=lambda kv: kv[0][1]):
            if emp_id == employee.pk and cp_start <= period < run.period_start:
                return covered
    rate = segments[-1].amounts if segments else ()
    esi_rate = sum(
        (a.monthly for a in rate if a.component.in_esi_wage and a.component.kind == "earning"), ZERO
    )
    return esi_rate > 0 and stat.esi_eligible_wage(esi_rate, rule, employee.is_disabled_person)


def _arrears(
    employee: Employee,
    salaries: list[EmployeeSalary],
    shared: _Shared,
    past: list[PayrollEmployee],
    settled: dict[dt.date, list[Arrear]],
) -> tuple[list[m.ArrearItem], dict[str, Any]]:
    items: list[m.ArrearItem] = []
    signatures: dict[str, Any] = {}
    for pe in past:
        period_start = pe.run.period_start
        period_end = pe.run.period_end
        new_segments = _segments(salaries, shared, period_start, period_end, employee)
        new_sig = [[s.salary_id, s.days] for s in new_segments]
        previous = settled.get(period_start, [])
        old_sig = previous[-1].salary_signature if previous else pe.input_snapshot.get("signature")
        if new_sig == old_sig or not new_segments:
            continue
        snapshot = m.MonthInput.from_json(pe.input_snapshot["input"])
        redo_input = m.salary_only(snapshot)
        redo_input = m.MonthInput(**{**redo_input.__dict__, "segments": new_segments})
        book = RuleBook.load(period_end)
        redo = m.compute_month(redo_input, shared.options, rules_for(book, snapshot.profile.state))
        paid: dict[str, Decimal] = defaultdict(lambda: ZERO)
        names: dict[str, tuple[str, str]] = {}
        for line in pe.lines.all():
            if not line.is_arrear and "source" not in line.meta:  # salary heads only
                paid[line.code] += line.amount
                names[line.code] = (line.name, line.kind)
        for arrear in previous:
            for code, amount in arrear.amounts.items():
                paid[code] += Decimal(amount)
        label = period_start.strftime("%Y-%m")
        found = m.arrear_items(dict(paid), names, redo, label)
        if found:
            items.extend(found)
            signatures[label] = new_sig
    return items, signatures


def _employee_input(
    employee: Employee,
    shared: _Shared,
    summary: AttendanceSummary,
    salaries: list[EmployeeSalary],
    extras: dict[str, Any],
) -> tuple[m.MonthInput, dict[str, Any]]:
    run = shared.run
    segments = _segments(salaries, shared, run.period_start, run.period_end, employee)
    one_time: list[m.OneTime] = []
    for adj in extras["adjustments"].get(employee.pk, []):
        one_time.append(
            m.OneTime(shared.defs[adj.component.code], adj.amount, f"adjustment:{adj.pk}")
        )
    for claim in extras["claims"].get(employee.pk, []):
        code = "REIMB_TAX" if claim.category.is_taxable else "REIMB"
        comp = shared.defs[code]
        one_time.append(
            m.OneTime(
                ComponentDef(**{**comp.__dict__, "name": f"{comp.name}: {claim.category.name}"}),
                claim.approved_amount or claim.amount,
                f"claim:{claim.pk}",
            )
        )
    hours = sum((o.hours for o in extras["overtime"].get(employee.pk, [])), ZERO)
    if shared.settings.overtime_from_attendance:
        hours += Decimal(summary.ot_minutes) / 60
    loans = tuple(m.LoanDue(e.pk, e.loan_id, e.amount) for e in extras["emis"].get(employee.pk, []))
    arrears, signatures = _arrears(
        employee,
        salaries,
        shared,
        extras["past"].get(employee.pk, []),
        extras["settled"].get(employee.pk, {}),
    )
    profile = m.Profile(
        pf_applicable=employee.is_pf_applicable,
        esi_covered=_esi_covered(employee, segments, shared, extras["esi_history"]),
        pt_applicable=employee.is_pt_applicable,
        lwf_applicable=employee.is_lwf_applicable,
        age=age_on(employee, run.period_end),
        gender=employee.gender,
        state=employee.branch.state_id,
    )
    inp = m.MonthInput(
        employee_id=employee.pk,
        period=run.period_start.strftime("%Y-%m"),
        days_in_period=summary.days_in_period,
        paid_days=summary.paid_days,
        lop_days=summary.lop_days,
        segments=segments,
        profile=profile,
        one_time=tuple(one_time),
        overtime_hours=hours.quantize(Decimal("0.01")),
        overtime_component=shared.defs.get("OT"),
        loans=loans,
        arrears=tuple(arrears),
    )
    meta = {
        "signature": [[s.salary_id, s.days] for s in segments],
        "arrear_signatures": signatures,
        "employee": {
            "code": employee.employee_code,
            "name": employee.full_name,
            "designation": employee.designation.name,
            "department": employee.department.name,
            "branch": employee.branch.name,
            "state": employee.branch.state_id,
            "date_of_joining": employee.date_of_joining.isoformat(),
        },
    }
    return inp, meta


def _load_extras(run: PayrollRun, employee_ids: list[int], shared: _Shared) -> dict[str, Any]:
    by_emp: dict[str, dict[int, list[Any]]] = {
        k: defaultdict(list) for k in ("adjustments", "claims", "overtime", "emis")
    }
    for adj in (
        PayrollAdjustment.objects.filter(
            employee_id__in=employee_ids, period_start=run.period_start
        )
        .filter(Q(consumed_in_run__isnull=True) | Q(consumed_in_run=run))
        .select_related("component")
    ):
        by_emp["adjustments"][adj.employee_id].append(adj)
    for claim in ReimbursementClaim.objects.filter(
        employee_id__in=employee_ids, status="approved", bill_date__lte=run.period_end
    ).select_related("category"):
        by_emp["claims"][claim.employee_id].append(claim)
    for ot in OvertimeEntry.objects.filter(
        employee_id__in=employee_ids, period_start=run.period_start, status="approved"
    ).filter(Q(paid_in_run__isnull=True) | Q(paid_in_run=run)):
        by_emp["overtime"][ot.employee_id].append(ot)
    for emi in (
        LoanEMI.objects.filter(
            loan__employee_id__in=employee_ids,
            loan__status="disbursed",
            status="due",
            due_month__lte=run.period_start,
        )
        .select_related("loan")
        .order_by("due_month", "id")
    ):
        by_emp["emis"][emi.loan.employee_id].append(emi)

    # back-dated revisions: only employees with a salary created after the run that paid
    # the month it starts in can have arrears
    window = run.period_start - dt.timedelta(days=31 * ARREAR_WINDOW_MONTHS)
    candidates: set[int] = set()
    for s in EmployeeSalary.objects.filter(
        employee_id__in=employee_ids,
        effective_from__lt=run.period_start,
        effective_from__gte=window,
    ):
        paid_run = shared.locked_runs.get(s.effective_from.replace(day=1))
        if paid_run and paid_run.locked_at and s.created_at > paid_run.locked_at:
            candidates.add(s.employee_id)
    past: dict[int, list[PayrollEmployee]] = defaultdict(list)
    settled: dict[int, dict[dt.date, list[Arrear]]] = defaultdict(lambda: defaultdict(list))
    if candidates:
        for pe in (
            PayrollEmployee.objects.filter(
                employee_id__in=candidates,
                run__run_type="regular",
                run__status__in=[Status.LOCKED, Status.PAID],
                run__period_start__gte=window,
                run__period_start__lt=run.period_start,
            )
            .select_related("run")
            .prefetch_related("lines")
            .order_by("run__period_start")
        ):
            past[pe.employee_id].append(pe)
        for arrear in Arrear.objects.filter(
            employee_id__in=candidates, paid_in_run__status__in=[Status.LOCKED, Status.PAID]
        ).order_by("paid_in_run__period_start"):
            settled[arrear.employee_id][arrear.for_period_start].append(arrear)

    esi_history: dict[tuple[int, dt.date], bool] = {}
    if shared.book.esi is not None:
        cp_y, cp_m = stat.contribution_period_start(
            run.period_start.year, run.period_start.month, shared.book.esi
        )
        for emp_id, period, snap in PayrollEmployee.objects.filter(
            employee_id__in=employee_ids,
            run__run_type="regular",
            run__status__in=[Status.LOCKED, Status.PAID],
            run__period_start__gte=dt.date(cp_y, cp_m, 1),
            run__period_start__lt=run.period_start,
        ).values_list("employee_id", "run__period_start", "input_snapshot"):
            esi_history[(emp_id, period)] = bool(
                snap.get("input", {}).get("profile", {}).get("esi_covered")
            )
    return {**by_emp, "past": past, "settled": settled, "esi_history": esi_history}


def process_run(run: PayrollRun) -> PayrollRun:
    """Compute every employee for the month. Safe to repeat until the run is locked."""
    with transaction.atomic():
        run = PayrollRun.objects.select_for_update().get(pk=run.pk)
        _transition(
            run,
            # PROCESSING: the API marks the run before it queues this task
            (Status.DRAFT, Status.PROCESSING, Status.PROCESSED, Status.REVIEWED, Status.FAILED),
            "process",
        )
        attendance = AttendancePeriod.objects.filter(
            company_id=run.company_id, period_start=run.period_start
        ).first()
        if attendance is None or not attendance.is_locked:
            raise ValidationError("Lock attendance for this month before processing payroll.")
        run.employees.all().delete()
        run.status = Status.PROCESSING
        run.error = ""
        run.save(update_fields=["status", "error", "updated_at"])
    try:
        _compute(run)
    except (MissingRule, ValidationError, TaxRuleError) as exc:
        run.status = Status.FAILED
        run.error = "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        run.save(update_fields=["status", "error", "updated_at"])
        audit.record("process_failed", run, after={"error": run.error})
        return run
    return run


def _progress_key(run_id: int) -> str:
    return f"payroll-run:{run_id}:progress"


def _set_progress(run_id: int, processed: int, total: int) -> None:
    # The run is computed inside one transaction, so the row's counters are invisible until it
    # commits; progress goes through the shared cache instead (D-054).
    cache.set(_progress_key(run_id), (processed, total), 60 * 60)


def progress(run: PayrollRun) -> tuple[int, int]:
    """(processed, total) employees, live while the run is processing."""
    if run.status == Status.PROCESSING:
        live = cache.get(_progress_key(run.pk))
        if live:
            return int(live[0]), int(live[1])
    return run.processed_employees, run.total_employees


def _fbp_for(employee_ids: list[int]) -> dict[int, list[FBPAllocation]]:
    out: dict[int, list[FBPAllocation]] = defaultdict(list)
    for a in FBPAllocation.objects.filter(
        employee_id__in=employee_ids, head__is_active=True
    ).select_related("head"):
        out[a.employee_id].append(a)
    return out


def _balancing_codes(company: Company) -> dict[int, str]:
    return dict(
        StructureComponent.objects.filter(
            structure__company=company, calc_type=StructureComponent.CalcType.BALANCING
        ).values_list("structure_id", "component__code")
    )


@transaction.atomic
def _compute(run: PayrollRun) -> None:
    company = run.company
    ensure_setup(company)
    settings = settings_for(company)
    book = RuleBook.load(run.period_end)
    if settings.pf_enabled:
        book.require_pf()
    if settings.esi_enabled:
        book.require_esi()
    components = {c.code: c for c in SalaryComponent.objects.filter(company=company)}
    summaries = {
        s.employee_id: s
        for s in AttendanceSummary.objects.filter(
            period__company=company, period__period_start=run.period_start
        )
    }
    employees = list(
        Employee.objects.filter(pk__in=list(summaries))
        .select_related("branch", "designation", "department")
        .order_by("employee_code")
    )
    ids = [e.pk for e in employees]
    salaries: dict[int, list[EmployeeSalary]] = defaultdict(list)
    for s in EmployeeSalary.objects.filter(employee_id__in=ids).order_by("effective_from"):
        salaries[s.employee_id].append(s)
    salary_lines: dict[int, list[EmployeeSalaryLine]] = defaultdict(list)
    for salary_line in EmployeeSalaryLine.objects.filter(
        salary__employee_id__in=ids
    ).select_related("component"):
        salary_lines[salary_line.salary_id].append(salary_line)
    locked_runs = {
        r.period_start: r
        for r in PayrollRun.objects.filter(
            company=company, run_type="regular", status__in=[Status.LOCKED, Status.PAID]
        )
    }
    shared = _Shared(
        company,
        run,
        settings,
        options_for(settings),
        book,
        components,
        {c: component_def(x) for c, x in components.items()},
        salary_lines,
        locked_runs,
        fbp=_fbp_for(ids),
        balancing=_balancing_codes(company),
    )
    extras = _load_extras(run, ids, shared)
    tds = tax_services.TDSContext.load(run, ids, shared.defs)
    computations = []
    holds = set(
        SalaryHold.objects.filter(
            employee_id__in=ids, period_start=run.period_start, released_at__isnull=True
        ).values_list("employee_id", flat=True)
    )
    banks = {
        b.employee_id: b for b in BankAccount.objects.filter(employee_id__in=ids, is_primary=True)
    }
    skipped: list[dict[str, str]] = []
    created_lines: list[PayrollLine] = []
    totals: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    count = 0
    _set_progress(run.pk, 0, len(employees))
    for employee in employees:
        own = salaries.get(employee.pk, [])
        if not any(
            s.effective_from <= run.period_end
            and (s.effective_to is None or s.effective_to >= run.period_start)
            for s in own
        ):
            skipped.append(
                {
                    "employee_code": employee.employee_code,
                    "name": employee.full_name,
                    "reason": "No salary assigned for this month.",
                }
            )
            continue
        inp, meta = _employee_input(employee, shared, summaries[employee.pk], own, extras)
        rules = rules_for(book, inp.profile.state)
        result = m.compute_month(inp, shared.options, rules)
        tax = tds.compute(employee, inp, result)
        if tax.monthly_tds > 0:  # second pass with TDS (pure and cheap)
            inp = replace(inp, tds=tax.monthly_tds, tds_rule=tds.book.regime(tax.regime).ref())
            result = m.compute_month(inp, shared.options, rules)
        messages = list(result.messages)
        if employee.pk in tds.warnings:
            messages.append(tds.warnings[employee.pk])
        if employee.pk not in banks and result.net_pay > 0:
            messages.append("No primary bank account: excluded from the bank file.")
        pe = PayrollEmployee.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            run=run,
            employee=employee,
            days_in_period=inp.days_in_period,
            paid_days=inp.paid_days,
            lop_days=inp.lop_days,
            gross_earnings=result.gross_earnings,
            total_deductions=result.total_deductions,
            employer_contributions=result.employer_contributions,
            net_pay=result.net_pay,
            is_on_hold=employee.pk in holds,
            status="warning" if result.status == "ok" and messages else result.status,
            messages=messages,
            input_snapshot={"input": inp.to_json(), **meta},
            rule_versions=result.rule_versions,
            bank_account=banks.get(employee.pk),
        )
        computation = tds.save(pe)
        if computation is not None:
            computations.append(computation)
        for line in result.lines:
            comp = components.get(line.code)
            created_lines.append(
                PayrollLine(
                    payroll_employee=pe,
                    component=comp,
                    code=line.code,
                    name=line.name,
                    kind=line.kind,
                    amount=line.amount,
                    is_arrear=line.is_arrear,
                    basis=line.basis,
                    rule=line.rule,
                    meta={
                        **line.meta,
                        **(
                            {"loans_deducted": list(result.loans_deducted)}
                            if line.code == "LOAN"
                            else {}
                        ),
                    },
                    order=line.order,
                )
            )
        totals["gross"] += result.gross_earnings
        totals["deductions"] += result.total_deductions
        totals["employer"] += result.employer_contributions
        totals["net"] += result.net_pay
        count += 1
        if count % 250 == 0:
            PayrollLine.objects.bulk_create(created_lines)
            created_lines = []
            _set_progress(run.pk, count, len(employees))
    PayrollLine.objects.bulk_create(created_lines)
    TaxComputation.objects.bulk_create(computations)
    run.total_employees = len(employees)
    run.processed_employees = count
    run.total_gross, run.total_deductions = totals["gross"], totals["deductions"]
    run.total_employer, run.total_net = totals["employer"], totals["net"]
    run.skipped = skipped
    run.status = Status.PROCESSED
    run.processed_at = timezone.now()
    run.save()
    cache.delete(_progress_key(run.pk))
    audit.record(
        "process",
        run,
        after={"employees": count, "skipped": len(skipped), "net": str(run.total_net)},
    )


@transaction.atomic
def review_run(run: PayrollRun) -> PayrollRun:
    _transition(run, (Status.PROCESSED,), "review")
    if run.employees.filter(status="error").exists():
        raise ValidationError("Fix the employees with errors and process again before review.")
    run.status = Status.REVIEWED
    run.reviewed_at = timezone.now()
    run.reviewed_by_id = context.get_meta().user_id
    run.save()
    audit.record("review", run)
    return run


@transaction.atomic
def lock_run(run: PayrollRun) -> PayrollRun:
    """Freeze the run and consume its inputs (EMIs, claims, overtime, adjustments, arrears)."""
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    _transition(run, (Status.REVIEWED,), "lock")
    pes = list(run.employees.prefetch_related("lines"))
    emi_ids: list[int] = []
    adjustment_ids: list[int] = []
    claim_ids: list[int] = []
    arrears: list[Arrear] = []
    for pe in pes:
        for line in pe.lines.all():
            source = line.meta.get("source", "")
            if source.startswith("adjustment:"):
                adjustment_ids.append(int(source.split(":")[1]))
            elif source.startswith("claim:"):
                claim_ids.append(int(source.split(":")[1]))
            elif line.code == "LOAN" and "emi_id" in line.meta:
                emi_ids.append(line.meta["emi_id"])
        by_period: dict[str, dict[str, str]] = defaultdict(dict)
        for line in pe.lines.all():
            if line.is_arrear:
                period = line.meta["for_period"]
                by_period[period][line.code] = str(
                    Decimal(by_period[period].get(line.code, "0")) + line.amount
                )
        for period, amounts in by_period.items():
            arrears.append(
                Arrear(
                    tenant_id=run.tenant_id,
                    company_id=run.company_id,
                    employee_id=pe.employee_id,
                    for_period_start=dt.date.fromisoformat(f"{period}-01"),
                    paid_in_run=run,
                    salary_signature=pe.input_snapshot.get("arrear_signatures", {}).get(period, []),
                    amounts=amounts,
                )
            )
    PayrollAdjustment.objects.filter(pk__in=adjustment_ids).update(consumed_in_run=run)
    ReimbursementClaim.objects.filter(pk__in=claim_ids).update(status="paid", paid_in_run=run)
    OvertimeEntry.objects.filter(
        employee_id__in=[pe.employee_id for pe in pes],
        period_start=run.period_start,
        status="approved",
    ).update(paid_in_run=run)
    from .loans import record_deductions

    record_deductions(emi_ids, run)
    Arrear.objects.bulk_create(arrears)
    AttendancePeriod.objects.filter(
        company_id=run.company_id, period_start=run.period_start
    ).update(consumed_by_payroll=True)
    run.status = Status.LOCKED
    run.locked_at = timezone.now()
    run.locked_by_id = context.get_meta().user_id
    run.save()
    audit.record("lock", run, after={"employees": len(pes), "net": str(run.total_net)})
    from .tasks import generate_payslips

    transaction.on_commit(lambda: generate_payslips.delay(run.pk))
    return run


@transaction.atomic
def mark_paid(run: PayrollRun, paid_on: dt.date, reference: str) -> PayrollRun:
    _transition(run, (Status.LOCKED,), "mark as paid")
    run.status = Status.PAID
    run.paid_on = paid_on
    run.payment_reference = reference[:100]
    run.save()
    audit.record("paid", run, after={"paid_on": paid_on.isoformat(), "reference": reference})
    return run


@transaction.atomic
def reverse_run(run: PayrollRun, reason: str) -> PayrollRun:
    """Undo a locked (not yet paid) run with a mirror-image reversal run and give back what it
    consumed. A new regular run can then be processed for the month."""
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    _transition(run, (Status.LOCKED,), "reverse")
    if not reason.strip():
        raise ValidationError({"reason": "Give a reason for the reversal."})
    reversal = PayrollRun.objects.create(
        tenant_id=run.tenant_id,
        company_id=run.company_id,
        period_start=run.period_start,
        period_end=run.period_end,
        run_type=PayrollRun.RunType.REVERSAL,
        reverses=run,
        notes=reason[:300],
        total_employees=run.total_employees,
        processed_employees=run.processed_employees,
        total_gross=-run.total_gross,
        total_deductions=-run.total_deductions,
        total_employer=-run.total_employer,
        total_net=-run.total_net,
    )
    lines: list[PayrollLine] = []
    for pe in run.employees.prefetch_related("lines"):
        mirror = PayrollEmployee.objects.create(
            tenant_id=pe.tenant_id,
            company_id=pe.company_id,
            run=reversal,
            employee_id=pe.employee_id,
            days_in_period=pe.days_in_period,
            paid_days=-pe.paid_days,
            lop_days=-pe.lop_days,
            gross_earnings=-pe.gross_earnings,
            total_deductions=-pe.total_deductions,
            employer_contributions=-pe.employer_contributions,
            net_pay=-pe.net_pay,
            input_snapshot={"reverses": pe.pk},
            rule_versions=pe.rule_versions,
        )
        for line in pe.lines.all():
            lines.append(
                PayrollLine(
                    payroll_employee=mirror,
                    component_id=line.component_id,
                    code=line.code,
                    name=line.name,
                    kind=line.kind,
                    amount=-line.amount,
                    is_arrear=line.is_arrear,
                    basis=line.basis,
                    rule=line.rule,
                    meta=line.meta,
                    order=line.order,
                )
            )
    PayrollLine.objects.bulk_create(lines)
    PayrollAdjustment.objects.filter(consumed_in_run=run).update(consumed_in_run=None)
    ReimbursementClaim.objects.filter(paid_in_run=run).update(status="approved", paid_in_run=None)
    OvertimeEntry.objects.filter(paid_in_run=run).update(paid_in_run=None)
    from .loans import undo_deductions

    undo_deductions(run)
    run.arrears.all().delete()
    AttendancePeriod.objects.filter(
        company_id=run.company_id, period_start=run.period_start
    ).update(consumed_by_payroll=False)
    reversal.status = Status.LOCKED
    reversal.locked_at = timezone.now()
    reversal.locked_by_id = context.get_meta().user_id
    reversal.save()
    run.status = Status.REVERSED
    run.save(update_fields=["status", "updated_at"])
    audit.record("reverse", run, after={"reason": reason, "reversal_run": str(reversal.public_id)})
    return reversal


@transaction.atomic
def set_hold(run: PayrollRun, employee: Employee, reason: str) -> PayrollEmployee:
    _transition(run, (Status.PROCESSED, Status.REVIEWED), "hold salaries in")
    pe = run.employees.get(employee=employee)
    SalaryHold.objects.update_or_create(
        employee=employee,
        period_start=run.period_start,
        defaults={
            "tenant_id": run.tenant_id,
            "company_id": run.company_id,
            "reason": reason,
            "released_at": None,
        },
    )
    pe.is_on_hold = True
    pe.save(update_fields=["is_on_hold", "updated_at"])
    audit.record("hold", pe, after={"reason": reason})
    return pe


@transaction.atomic
def release_hold(run: PayrollRun, employee: Employee) -> PayrollEmployee:
    pe = run.employees.get(employee=employee)
    hold = SalaryHold.objects.filter(
        employee=employee, period_start=run.period_start, released_at__isnull=True
    ).first()
    if hold is None:
        raise ValidationError("This salary is not on hold.")
    hold.released_at = timezone.now()
    hold.released_by_id = context.get_meta().user_id
    hold.save()
    if run.is_final:
        pe.hold_released = True  # only this flag may change on a locked run
        pe.save(update_fields=["hold_released", "updated_at"])
    else:
        pe.is_on_hold = False
        pe.save(update_fields=["is_on_hold", "updated_at"])
    audit.record("release_hold", pe)
    return pe
