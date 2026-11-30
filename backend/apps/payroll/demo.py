"""Phase 3 demo data: salaries, loans, claims, adjustments and three months of payroll runs.

Called by `seed_demo` after the attendance demo (which locks completed months).
"""

from __future__ import annotations

import datetime as dt
import random
import time
from decimal import Decimal

from django.core.files.base import ContentFile
from django.utils import timezone

from apps.attendance.models import AttendancePeriod
from apps.employees.models import Employee
from apps.org.models import Company
from apps.tax import demo as tax_demo

from . import inputs, loans, services
from .models import (
    EmployeeSalary,
    Loan,
    PayrollRun,
    ReimbursementCategory,
    ReimbursementClaim,
    SalaryComponent,
    SalaryStructure,
)

# annual CTC range by grade level (G1..G5); G1 includes salaries under the ESI ceiling
CTC_BY_LEVEL = {
    1: (216_000, 360_000),
    2: (420_000, 720_000),
    3: (800_000, 1_400_000),
    4: (1_500_000, 2_500_000),
    5: (2_800_000, 4_000_000),
}


def _ctc(rng: random.Random, level: int) -> Decimal:
    lo, hi = CTC_BY_LEVEL.get(level, CTC_BY_LEVEL[2])
    return Decimal(rng.randrange(lo, hi, 6000))


def seed_company(company: Company, rng: random.Random) -> dict[str, object]:
    if EmployeeSalary.objects.filter(company=company).exists():
        return {}
    services.ensure_setup(company)
    settings = services.settings_for(company)
    settings.email_payslips = False  # demo: don't send hundreds of emails to Mailpit
    settings.debit_account_number = (
        "50200012345678" if company.employee_code_prefix == "KTS" else "912020045678901"
    )
    settings.debit_ifsc = "HDFC0000456" if company.employee_code_prefix == "KTS" else "UTIB0000321"
    settings.payslip_note = "For payroll questions, raise a request with HR."
    settings.save()
    structure = SalaryStructure.objects.get(company=company, name="Standard")
    employees = list(Employee.objects.filter(company=company).select_related("grade", "user"))
    for e in employees:
        level = e.grade.level if e.grade else 1
        services.assign_salary(e, structure, _ctc(rng, level), e.date_of_joining, "join")

    periods = list(
        AttendancePeriod.objects.filter(company=company, is_locked=True).order_by("period_start")
    )
    if not periods:
        return {"salaries": len(employees)}
    first = periods[0].period_start

    # loans and an advance, recovered from the first demo month
    staff = [e for e in employees if e.user is not None]
    for e, kind, amount, months, rate in [
        (staff[5], Loan.LoanType.LOAN, Decimal("150000"), 12, Decimal("9")),
        (staff[17], Loan.LoanType.LOAN, Decimal("60000"), 6, Decimal("0")),
        (staff[23], Loan.LoanType.ADVANCE, Decimal("20000"), 2, Decimal("0")),
    ]:
        loan = Loan.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            employee=e,
            loan_type=kind,
            principal=amount,
            tenure_months=months,
            purpose="Demo",
            status="approved",
        )
        loans.disburse(loan, first - dt.timedelta(days=5), first, rate)

    fuel = ReimbursementCategory.objects.get(company=company, code="FUEL")
    phone = ReimbursementCategory.objects.get(company=company, code="PHONE")
    incentive = SalaryComponent.objects.get(company=company, code="INCENTIVE")
    bonus = SalaryComponent.objects.get(company=company, code="BONUS")
    tax_stats = tax_demo.seed_company(company, rng, first, staff)
    times: dict[str, float] = {}
    revised = 0
    for index, period in enumerate(periods):
        start = period.period_start
        for e in rng.sample(staff, min(12, len(staff))):
            ReimbursementClaim.objects.create(
                tenant_id=company.tenant_id,
                company=company,
                employee=e,
                category=rng.choice([fuel, phone]),
                bill_date=start + dt.timedelta(days=rng.randint(1, 25)),
                amount=Decimal(rng.randrange(300, 2500, 50)),
                status="approved",
                description="Demo claim",
            )
        for e in rng.sample(staff, min(8, len(staff))):
            inputs.add_adjustment(
                e, start, incentive, Decimal(rng.randrange(2000, 15000, 500)), "Monthly incentive"
            )
        if start.month == 10:  # Diwali bonus
            for e in staff[:40]:
                inputs.add_adjustment(e, start, bonus, Decimal("5000"), "Diwali bonus")
        if index == len(periods) - 1 and index > 0:
            # back-dated raise into the previous (already paid) month -> arrears in this run
            for e in staff[2:4]:
                current = services.salary_on(e, start)
                if current:
                    services.assign_salary(
                        e,
                        structure,
                        current.annual_ctc * Decimal("1.10"),
                        periods[index - 1].period_start,
                        "revision",
                        "Appraisal (back-dated)",
                    )
                    revised += 1
        began = time.perf_counter()
        run = services.create_run(company, start.year, start.month)
        run = services.process_run(run)
        times[f"{start:%b}"] = round(time.perf_counter() - began, 2)
        if run.status != "processed":
            raise RuntimeError(f"Demo payroll for {start:%b %Y} failed: {run.error}")
        errors = run.employees.filter(status="error")
        if errors.exists():
            raise RuntimeError(f"Demo payroll for {start:%b %Y} has employees with errors")
        run = services.lock_run(services.review_run(run))
        if index < len(periods) - 1:
            services.mark_paid(
                run, period.period_end + dt.timedelta(days=1), f"DEMO-UTR-{start:%Y%m}"
            )
    # a pending claim and loan request for managers to approve
    e = staff[30]
    other = staff[31]
    if e.user is None or other.user is None:  # staff all have logins
        return {}
    bill = ContentFile(b"%PDF-1.4 demo bill", name="fuel-bill.pdf")
    inputs.submit_claim(
        e,
        e.user,
        fuel,
        timezone.localdate() - dt.timedelta(days=3),
        Decimal("950"),
        "Client visit",
        bill,
    )
    loans.apply(other, other.user, Loan.LoanType.ADVANCE, Decimal("15000"), 3, "Medical emergency")
    return {
        "salaries": len(employees),
        "runs": PayrollRun.objects.filter(company=company).count(),
        "revisions_with_arrears": revised,
        "process_seconds": times,
        **tax_stats,
    }
