"""Payroll outputs: payslips (PDF via apps.core.pdf), bank transfer files, salary register."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font

from apps.core import audit, pdf
from apps.core.money import ZERO
from apps.org.models import Company

from .models import BankFile, BankFileFormat, PayrollEmployee, PayrollLine, PayrollRun, Payslip
from .services import settings_for

FINAL = ("locked", "paid")


def fy_start(day: Any) -> Any:
    from datetime import date

    return date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def ytd(pe: PayrollEmployee) -> dict[str, Decimal]:
    """Totals per code from April of the financial year up to this month (locked runs)."""
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for code, amount in PayrollLine.objects.filter(
        payroll_employee__employee_id=pe.employee_id,
        payroll_employee__run__status__in=FINAL,
        payroll_employee__run__run_type="regular",
        payroll_employee__run__period_start__gte=fy_start(pe.run.period_start),
        payroll_employee__run__period_start__lte=pe.run.period_start,
    ).values_list("code", "amount"):
        totals[code] += amount
    return totals


def payslip_context(pe: PayrollEmployee) -> dict[str, Any]:
    lines = list(pe.lines.all())
    totals = ytd(pe)
    company: Company = pe.run.company
    settings = settings_for(company)

    def rows(*kinds: str) -> list[dict[str, Any]]:
        return [
            {
                "name": ln.name,
                "amount": ln.amount,
                "ytd": totals.get(ln.code),
                "arrear": ln.is_arrear,
            }
            for ln in lines
            if ln.kind in kinds
        ]

    emp = pe.input_snapshot.get("employee", {})
    bank = pe.bank_account
    return {
        "company": company,
        "period": pe.run.period_start,
        "employee": emp,
        "pe": pe,
        "earnings": rows("earning", "reimbursement"),
        "deductions": rows("deduction"),
        "employer": rows("employer_contribution"),
        "rounding": sum((ln.amount for ln in lines if ln.kind == "rounding"), ZERO),
        "net_words": pdf.rupees_in_words(pe.net_pay),
        "bank": {"masked": f"XXXX{bank.account_number[-4:]}", "ifsc": bank.ifsc} if bank else None,
        "note": settings.payslip_note,
        "messages": [msg for msg in pe.messages if "bank" not in msg.lower()],
        "generated": timezone.localtime(),
    }


def render_payslip(pe: PayrollEmployee) -> pdf.Rendered:
    return pdf.render(render_to_string("payroll/payslip.html", payslip_context(pe)))


def generate_payslips(run: PayrollRun, employee_row_ids: list[int] | None = None) -> int:
    """Payslips for the run (or only the given PayrollEmployee rows); existing ones are kept."""
    if run.status not in FINAL or run.run_type != "regular":
        return 0
    count = 0
    rows = run.employees.all()
    if employee_row_ids is not None:
        rows = rows.filter(pk__in=employee_row_ids)
    for pe in rows.select_related("run__company", "bank_account").prefetch_related("lines"):
        if hasattr(pe, "payslip"):
            continue
        rendered = render_payslip(pe)
        code = pe.input_snapshot.get("employee", {}).get("code", pe.employee_id)
        slip = Payslip(payroll_employee=pe, content_type=rendered.content_type)
        slip.file.save(
            f"payslip-{code}-{run.period_start:%Y-%m}{rendered.extension}",
            ContentFile(rendered.content),
            save=False,
        )
        slip.save()
        count += 1
    audit.record("payslips_generated", run, after={"count": count})
    return count


def email_payslip(slip: Payslip) -> None:
    pe = slip.payroll_employee
    employee = pe.employee
    to = employee.work_email or (employee.user.email if employee.user else "")
    if not to:
        return
    message = EmailMessage(
        subject=f"Payslip for {pe.run.period_start:%B %Y}",
        body=f"Dear {employee.first_name},\n\nYour payslip for {pe.run.period_start:%B %Y} is attached "
        "and is also available in self-service.\n",
        to=[to],
    )
    slip.file.open("rb")
    try:
        message.attach(
            (slip.file.name or "payslip").rsplit("/", 1)[-1],
            slip.file.read(),
            slip.content_type.split(";")[0],
        )
    finally:
        slip.file.close()
    message.send()
    slip.emailed_at = timezone.now()
    slip.save(update_fields=["emailed_at"])


# ============================================================================ bank files
def available_formats(company: Company) -> list[BankFileFormat]:
    from django.db.models import Q

    return list(
        BankFileFormat.objects.filter(Q(tenant__isnull=True) | Q(tenant_id=company.tenant_id))
    )


def _value(field: str, pe: PayrollEmployee, fmt: BankFileFormat, ctx: dict[str, Any]) -> str:
    bank = pe.bank_account
    emp = pe.employee
    values = {
        "employee_code": emp.employee_code,
        "name": (bank.account_holder_name if bank and bank.account_holder_name else emp.full_name),
        "account_number": bank.account_number if bank else "",
        "ifsc": bank.ifsc if bank else "",
        "bank_name": bank.bank_name if bank else "",
        "amount": f"{pe.net_pay:.{fmt.amount_decimals}f}",
        "narration": ctx["narration"],
        "payment_date": ctx["payment_date"].strftime(fmt.date_format),
        "debit_account_number": ctx["debit_account"],
        "debit_ifsc": ctx["debit_ifsc"],
        "email": emp.work_email,
    }
    return values.get(field, "")


@transaction.atomic
def generate_bank_file(
    run: PayrollRun, fmt: BankFileFormat, payment_date: Any, released_holds: bool = False
) -> tuple[BankFile, list[str]]:
    """CSV for the bank's bulk upload. Normal file: everyone not on hold. `released_holds`:
    only salaries that were held and have since been released."""
    if run.status not in FINAL or run.run_type != "regular":
        raise ValidationError("Lock the run before generating a bank file.")
    if fmt.tenant_id not in (None, run.tenant_id):
        raise ValidationError("Unknown bank file format.")
    settings = settings_for(run.company)
    qs = (
        run.employees.filter(net_pay__gt=0)
        .select_related("employee", "bank_account")
        .order_by("employee__employee_code")
    )
    qs = (
        qs.filter(is_on_hold=True, hold_released=True)
        if released_holds
        else qs.filter(is_on_hold=False)
    )
    ctx = {
        "narration": f"Salary {run.period_start:%b %Y}",
        "payment_date": payment_date,
        "debit_account": settings.debit_account_number,
        "debit_ifsc": settings.debit_ifsc,
    }
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=fmt.delimiter, lineterminator="\r\n")
    if fmt.include_header:
        writer.writerow([c["header"] for c in fmt.columns])
    problems: list[str] = []
    count, total = 0, ZERO
    for pe in qs:
        if pe.bank_account is None:
            problems.append(f"{pe.employee.employee_code} {pe.employee.full_name}: no bank account")
            continue
        writer.writerow(
            [c.get("value") or _value(c.get("field", ""), pe, fmt, ctx) for c in fmt.columns]
        )
        count += 1
        total += pe.net_pay
    if count == 0:
        raise ValidationError("Nobody to pay in this file.")
    bank_file = BankFile(
        tenant_id=run.tenant_id,
        company_id=run.company_id,
        run=run,
        format=fmt,
        record_count=count,
        total_amount=total,
        held_released=released_holds,
    )
    name = f"salary-{run.period_start:%Y-%m}{'-released' if released_holds else ''}-{fmt.code}.{fmt.file_extension}"
    bank_file.file.save(name, ContentFile(buffer.getvalue().encode("utf-8")), save=False)
    bank_file.save()
    audit.record(
        "bank_file",
        run,
        after={"format": fmt.code, "records": count, "total": str(total), "skipped": len(problems)},
    )
    return bank_file, problems


# ============================================================================ register
def register_workbook(run: PayrollRun) -> bytes:
    """Salary register: one row per employee, one column per pay head."""
    pes = list(
        run.employees.select_related("employee")
        .prefetch_related("lines")
        .order_by("employee__employee_code")
    )
    columns: dict[str, tuple[int, str, str]] = {}
    for pe in pes:
        for ln in pe.lines.all():
            key = f"{ln.code}{' (arrears)' if ln.is_arrear else ''}"
            columns.setdefault(
                key,
                (
                    ln.order + (1 if ln.is_arrear else 0),
                    ln.name if not ln.is_arrear else key,
                    ln.kind,
                ),
            )
    ordered = sorted(columns.items(), key=lambda kv: kv[1][0])
    wb = Workbook()
    ws = wb.active
    ws.title = f"{run.period_start:%b %Y}"
    head = [
        "Code",
        "Name",
        "Paid days",
        "LOP days",
        *[v[1] for _, v in ordered],
        "Gross",
        "Deductions",
        "Net pay",
        "Employer cost",
        "On hold",
        "Status",
    ]
    ws.append(head)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for pe in pes:
        amounts: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for ln in pe.lines.all():
            amounts[f"{ln.code}{' (arrears)' if ln.is_arrear else ''}"] += ln.amount
        ws.append(
            [
                pe.employee.employee_code,
                pe.employee.full_name,
                float(pe.paid_days),
                float(pe.lop_days),
                *[float(amounts.get(k, ZERO)) for k, _ in ordered],
                float(pe.gross_earnings),
                float(pe.total_deductions),
                float(pe.net_pay),
                float(pe.employer_contributions),
                "yes" if pe.is_on_hold else "",
                pe.status,
            ]
        )
    ws.freeze_panes = "C2"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
