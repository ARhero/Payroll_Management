"""Phase 5 demo data: compliance settings and filings for the demo payroll months."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.employees.models import Employee
from apps.org.models import Company
from apps.payroll.models import PayrollLine, PayrollRun

from . import services
from .models import ReturnType


def _tds(company: Company, month: dt.date) -> Decimal:
    return sum(
        PayrollLine.objects.filter(
            payroll_employee__run__company=company,
            payroll_employee__run__period_start=month,
            payroll_employee__run__status__in=("locked", "paid"),
            code="TDS",
        ).values_list("amount", flat=True),
        Decimal("0"),
    )


def seed_company(company: Company, responsible: str) -> dict[str, int]:
    prefix = company.employee_code_prefix
    if not company.tan:
        company.tan = f"BBS{prefix[:1]}{12345 + len(prefix):05d}A"[:10]
    if not company.pf_establishment_code:
        company.pf_establishment_code = f"ORBBS00{prefix}12345000"[:15]
    if not company.esi_employer_code:
        company.esi_employer_code = f"440001{len(prefix)}2340001001"[:17]
    company.save()
    settings = services.settings_for(company)
    settings.responsible_person_name = responsible
    settings.responsible_person_designation = "Payroll Manager"
    settings.responsible_person_email = f"payroll@{prefix.lower()}.demo"
    settings.bonus_percent = Decimal("8.33")
    settings.form16_signatory_place = "Bhubaneswar"
    settings.save()

    months = list(
        PayrollRun.objects.filter(
            company=company, run_type="regular", status__in=("locked", "paid")
        )
        .order_by("period_start")
        .values_list("period_start", flat=True)
    )
    for branch in services.company_branches(company):
        if not branch.pt_registration:
            branch.pt_registration = f"PTRC-{branch.state_id}-{branch.pk:06d}"
            branch.save(update_fields=["pt_registration"])
    for emp in Employee.objects.filter(company=company, esi_ip_number=""):
        emp.esi_ip_number = f"31{emp.pk:08d}"
        emp.save(update_fields=["esi_ip_number"])
    states = sorted({b.state_id for b in services.company_branches(company)})
    filings = 0
    for i, month in enumerate(months):
        done = i < len(months) - 1  # earlier months are filed and paid
        generated = [services.generate_pf(company, month), services.generate_esi(company, month)]
        for state in states:
            ob = services.obligation_for(ReturnType.PT, state, month)
            if ob and ob.period_start == month and ob.period_end.month == month.month:
                generated.append(services.generate_pt(company, state, month))
        filings += len(generated)
        if not done:
            continue
        for f in generated:
            services.mark_filed(
                f, f"ACK{f.return_type[:3]}{month:%y%m}{f.pk:04d}", f.due_date or month
            )
            amount = Decimal(f.amount_due())
            if amount > 0:
                services.add_challan(
                    f,
                    challan_no=f"CRN{month:%y%m}{f.pk:05d}",
                    amount=amount,
                    paid_on=(f.due_date or month) - dt.timedelta(days=2),
                )
        tds = _tds(company, month)
        if tds > 0:
            services.record_tds_payment(
                company,
                month,
                challan_no=f"{month.month:05d}",
                bsr_code="0510308",
                amount=tds,
                paid_on=(month + dt.timedelta(days=36)).replace(day=6),
            )
    # Q2 TDS return (July was before go-live) and a gratuity provision for the latest month
    try:
        q2 = services.generate_24q(company, 2026, 2)
        services.mark_filed(q2, f"TOKEN{prefix}0000{q2.pk}", dt.date(2026, 10, 28))
        filings += 1
    except ValidationError:
        pass
    if months:
        services.gratuity_provision(company, months[-1])
        filings += 1
    return {"filings": filings}
