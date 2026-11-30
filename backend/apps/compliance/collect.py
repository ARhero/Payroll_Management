"""Read payroll results for compliance outputs (tenant-scoped through the company filter)."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum

from apps.employees.models import Employee
from apps.org.models import Company
from apps.payroll.models import EmployeeSalary, PayrollEmployee, PayrollLine, PayrollRun

ZERO = Decimal("0")
FINAL = ("locked", "paid", "reversed")  # reversal runs (locked) net reversed runs out


@dataclass
class EmployeeMonth:
    employee: Employee
    gross: Decimal = ZERO
    paid_days: Decimal = ZERO
    lop_days: Decimal = ZERO
    days_in_period: int = 0
    amounts: dict[str, Decimal] = field(default_factory=lambda: defaultdict(lambda: ZERO))
    bases: dict[str, Decimal] = field(default_factory=dict)
    rules: dict[str, dict[str, object]] = field(default_factory=dict)
    state: str = ""


def runs_between(company: Company, start: dt.date, end: dt.date) -> list[PayrollRun]:
    return list(
        PayrollRun.objects.filter(
            company=company, period_start__range=(start, end), status__in=FINAL
        ).order_by("period_start", "pk")
    )


def require_final(company: Company, start: dt.date, end: dt.date) -> list[PayrollRun]:
    """Every month in [start, end] needs a locked regular run (paid or not)."""
    runs = runs_between(company, start, end)
    have = {
        r.period_start for r in runs if r.run_type == "regular" and r.status in ("locked", "paid")
    }
    month = start
    missing = []
    while month <= end:
        if month not in have:
            missing.append(f"{month:%b %Y}")
        month = (month + dt.timedelta(days=32)).replace(day=1)
    if missing:
        raise ValidationError(f"Lock payroll first for: {', '.join(missing)}.")
    return runs


def month_data(company: Company, start: dt.date, end: dt.date) -> dict[int, EmployeeMonth]:
    """Per employee: gross, days and line amounts (with the statutory wage bases) across the
    final runs whose period starts in [start, end]."""
    runs = runs_between(company, start, end)
    out: dict[int, EmployeeMonth] = {}
    for pe in PayrollEmployee.objects.filter(run__in=runs).select_related("employee", "run"):
        row = out.setdefault(pe.employee_id, EmployeeMonth(pe.employee))
        # reversal runs store negated amounts and days, so plain sums net them out
        row.gross += pe.gross_earnings
        row.paid_days += pe.paid_days
        row.lop_days += pe.lop_days
        if pe.run.run_type != "reversal":
            row.state = pe.input_snapshot.get("employee", {}).get("state", row.state)
            row.days_in_period = max(row.days_in_period, pe.days_in_period)
    for ln in PayrollLine.objects.filter(payroll_employee__run__in=runs).select_related(
        "payroll_employee"
    ):
        row = out[ln.payroll_employee.employee_id]
        row.amounts[ln.code] += ln.amount
        if ln.basis is not None and not ln.is_arrear:
            sign = -1 if ln.amount < 0 else 1
            row.bases[ln.code] = row.bases.get(ln.code, ZERO) + ln.basis * sign
        if ln.rule:
            row.rules[ln.code] = ln.rule
    return out


def rule_versions(rows: dict[int, EmployeeMonth], codes: tuple[str, ...]) -> dict[str, object]:
    found: dict[str, object] = {}
    for row in rows.values():
        for code in codes:
            if code in row.rules:
                found.setdefault(code, row.rules[code])
    return found


def monthly_component_totals(
    company: Company, employee_ids: list[int], start: dt.date, end: dt.date, codes: set[str]
) -> dict[int, dict[str, Decimal]]:
    """employee -> YYYY-MM -> amount of the given component codes (final runs, incl. arrears)."""
    rows = (
        PayrollLine.objects.filter(
            payroll_employee__run__company=company,
            payroll_employee__run__status__in=FINAL,
            payroll_employee__run__period_start__range=(start, end),
            payroll_employee__employee_id__in=employee_ids,
            code__in=codes,
        )
        .values("payroll_employee__employee_id", "payroll_employee__run__period_start")
        .annotate(total=Sum("amount"))
    )
    out: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for r in rows:
        key = f"{r['payroll_employee__run__period_start']:%Y-%m}"
        out[r["payroll_employee__employee_id"]][key] += r["total"]
    return out


def monthly_rate(employee: Employee, on: dt.date, flag: str) -> Decimal:
    """Monthly rate of the employee's salary heads carrying a wage flag (e.g. in_bonus_wage)."""
    salary = (
        EmployeeSalary.objects.filter(employee=employee, effective_from__lte=on)
        .order_by("-effective_from")
        .first()
    )
    if salary is None:
        return ZERO
    return sum(
        (
            ln.monthly_amount
            for ln in salary.lines.select_related("component")
            if getattr(ln.component, flag) and ln.component.kind == "earning"
        ),
        ZERO,
    )


def paid_days_by_month(
    company: Company, employee_ids: list[int], start: dt.date, end: dt.date
) -> dict[int, dict[str, Decimal]]:
    out: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for pe in PayrollEmployee.objects.filter(
        run__company=company,
        run__status__in=FINAL,
        run__period_start__range=(start, end),
        employee_id__in=employee_ids,
    ).select_related("run"):
        out[pe.employee_id][f"{pe.run.period_start:%Y-%m}"] += pe.paid_days
    return out
