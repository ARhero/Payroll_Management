"""Compliance use cases: generate returns and registers, record filing and challans, calendar,
Form 16. Every generated file is a `Filing` with its totals, lines and the rule versions used."""

from __future__ import annotations

import datetime as dt
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q, Sum
from django.template.loader import render_to_string
from django.utils import timezone

from apps.core import audit, pdf
from apps.core.fields import blind_index
from apps.employees.models import Employee
from apps.org.models import Company
from apps.statutory import selectors as statutory
from apps.tax.models import OpeningTaxBalance, PreviousEmployment, TaxComputation, TaxRegime
from apps.tax.selectors import fy_bounds, fy_label, fy_of

from . import collect, formats, signing
from . import engine as e
from .models import Challan, ComplianceSettings, Filing, FilingLine, Form16, ReturnType

ZERO = Decimal("0")
ACTIVE_STATUSES = ("active", "probation", "notice")


def settings_for(company: Company) -> ComplianceSettings:
    obj, _ = ComplianceSettings.objects.get_or_create(
        company=company, defaults={"tenant_id": company.tenant_id}
    )
    return obj


# ============================================================================ periods and due dates
def obligation_for(return_type: str, state: str | None, day: dt.date) -> e.Obligation | None:
    """The configured obligation (period + due date) containing `day`, if any."""
    for rule in statutory.due_dates(day):
        if rule.return_type != return_type or (rule.state_id or None) != (state or None):
            continue
        for fy in (fy_of(day) - 1, fy_of(day)):
            for ob in e.obligations(rule.frequency, rule.rule, fy):
                if ob.period_start <= day <= ob.period_end:
                    return ob
    return None


def _month(year: int, month: int) -> tuple[dt.date, dt.date]:
    start = dt.date(year, month, 1)
    end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    return start, end


def _period(
    return_type: str, state: str | None, start: dt.date, monthly: bool = True
) -> tuple[dt.date, dt.date, dt.date | None]:
    ob = obligation_for(return_type, state, start)
    if ob is not None:
        return ob.period_start, ob.period_end, ob.due
    if not monthly:
        raise ValidationError(f"No due-date rule for {return_type} {state or ''}.".strip())
    s, end = _month(start.year, start.month)
    return s, end, None


# ============================================================================ saving
@transaction.atomic
def _save(
    company: Company,
    return_type: str,
    state: str | None,
    start: dt.date,
    end: dt.date,
    due: dt.date | None,
    *,
    content: bytes,
    filename: str,
    totals: dict[str, Any],
    lines: Sequence[tuple[Employee | None, Mapping[str, Any]]],
    rule_versions: dict[str, Any],
    runs: list[Any],
    warnings: list[str],
    user: Any,
    revise: bool,
    params: dict[str, Any] | None = None,
) -> Filing:
    current = (
        Filing.objects.select_for_update()
        .filter(company=company, return_type=return_type, state_id=state, period_start=start)
        .exclude(status=Filing.Status.SUPERSEDED)
        .first()
    )
    revises = None
    version = 1
    if current is not None:
        if current.status == Filing.Status.GENERATED:
            # not filed yet: regenerate in place (keeps the link to anything it revises)
            revises, version = current.revises, current.version
            current.lines.all().delete()
            current.delete()
        elif not revise:
            raise ValidationError("This return has been filed. Generate a revised return instead.")
        else:
            current.status = Filing.Status.SUPERSEDED
            current.save(update_fields=["status", "updated_at"])
            revises, version = current, current.version + 1
    filing = Filing(
        tenant_id=company.tenant_id,
        company=company,
        return_type=return_type,
        state_id=state,
        period_start=start,
        period_end=end,
        due_date=due,
        version=version,
        revises=revises,
        totals={k: str(v) if isinstance(v, Decimal) else v for k, v in totals.items()},
        params=params or {},
        rule_versions=rule_versions,
        source_runs=[r.pk for r in runs],
        warnings=warnings,
        generated_by=user,
        file_name=filename,
    )
    filing.file.save(filename, ContentFile(content), save=False)
    filing.save()
    FilingLine.objects.bulk_create(
        [FilingLine(filing=filing, employee=emp, values=_jsonable(v)) for emp, v in lines]
    )
    audit.record(
        "generate",
        filing,
        after={"return_type": return_type, "period": f"{start}", "version": version},
    )
    return filing


def _jsonable(values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: str(v) if isinstance(v, Decimal) else v for k, v in values.items()}


def _uan(emp: Employee) -> str:
    return emp.uan or ""


# ============================================================================ PF
def generate_pf(company: Company, start: dt.date, user: Any = None, revise: bool = False) -> Filing:
    start, end, due = _period(ReturnType.PF_ECR, None, start)
    runs = collect.require_final(company, start, end)
    rows = collect.month_data(company, start, end)
    ecr, lines, warnings = [], [], []
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for row in sorted(rows.values(), key=lambda r: r.employee.employee_code):
        a = row.amounts
        if not any(a.get(c) for c in ("PF_EE", "PF_EPF_ER", "PF_EPS_ER")):
            continue
        emp = row.employee
        values: dict[str, Any] = {
            "uan": _uan(emp),
            "name": emp.full_name,
            "gross": row.gross,
            "epf_wages": row.bases.get("PF_EE", ZERO),
            "eps_wages": row.bases.get("PF_EPS_ER", ZERO),
            "edli_wages": row.bases.get("PF_EDLI_ER", ZERO),
            "ee_share": a["PF_EE"],
            "eps_share": a["PF_EPS_ER"],
            "er_share": a["PF_EPF_ER"],
            "edli": a["PF_EDLI_ER"],
            "admin": a["PF_ADMIN_ER"],
            "ncp_days": max(row.lop_days, ZERO),
        }
        if not values["uan"]:
            warnings.append(f"{emp.employee_code} {emp.full_name}: no UAN, left out of the ECR.")
        else:
            ecr.append(
                [
                    values["uan"],
                    emp.full_name,
                    row.gross,
                    values["epf_wages"],
                    values["eps_wages"],
                    values["edli_wages"],
                    a["PF_EE"],
                    a["PF_EPS_ER"],
                    a["PF_EPF_ER"],
                    values["ncp_days"],
                    ZERO,
                ]
            )
        for k in (
            "gross",
            "epf_wages",
            "eps_wages",
            "edli_wages",
            "ee_share",
            "eps_share",
            "er_share",
            "edli",
            "admin",
        ):
            totals[k] += values[k]
        totals["members"] += 1
        lines.append((emp, {**values, "uan": values["uan"][-4:] if values["uan"] else ""}))
    # challan accounts: A/c 1 (EE + ER EPF), 2 (admin), 10 (EPS), 21 (EDLI)
    totals["ac1"] = totals["ee_share"] + totals["er_share"]
    totals["ac2"] = totals["admin"]
    totals["ac10"] = totals["eps_share"]
    totals["ac21"] = totals["edli"]
    totals["amount_due"] = totals["ac1"] + totals["ac2"] + totals["ac10"] + totals["ac21"]
    return _save(
        company,
        ReturnType.PF_ECR,
        None,
        start,
        end,
        due,
        content=formats.ecr_text(ecr),
        filename=f"ECR-{company.pf_establishment_code or company.pk}-{start:%Y-%m}.txt",
        totals=dict(totals),
        lines=lines,
        rule_versions=collect.rule_versions(rows, ("PF_EE",)),
        runs=runs,
        warnings=warnings,
        user=user,
        revise=revise,
        params={"format": formats.ECR_VERSION},
    )


# ============================================================================ ESI
def generate_esi(
    company: Company, start: dt.date, user: Any = None, revise: bool = False
) -> Filing:
    start, end, due = _period(ReturnType.ESI, None, start)
    runs = collect.require_final(company, start, end)
    rows = collect.month_data(company, start, end)
    sheet, lines, warnings = [], [], []
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for row in sorted(rows.values(), key=lambda r: r.employee.employee_code):
        a = row.amounts
        if not (a.get("ESI_EE") or a.get("ESI_ER") or "ESI_EE" in row.bases):
            continue
        emp = row.employee
        days = max(row.paid_days, ZERO)
        left = (
            emp.date_of_leaving
            if emp.date_of_leaving and start <= emp.date_of_leaving <= end
            else None
        )
        reason = formats.ESI_REASON_NONE
        if days == 0:
            reason = formats.ESI_REASON_LEFT_SERVICE if left else formats.ESI_REASON_ON_LEAVE
        wages = row.bases.get("ESI_EE", row.bases.get("ESI_ER", ZERO))
        ip = emp.esi_ip_number or ""
        if not ip:
            warnings.append(f"{emp.employee_code} {emp.full_name}: no ESI IP number.")
        sheet.append(
            [
                ip,
                emp.full_name,
                float(days),
                formats.rupees(wages),
                reason,
                left.strftime("%d/%m/%Y") if left else "",
            ]
        )
        values = {
            "ip_last4": ip[-4:],
            "name": emp.full_name,
            "days": days,
            "wages": wages,
            "employee": a["ESI_EE"],
            "employer": a["ESI_ER"],
            "reason": reason,
        }
        lines.append((emp, values))
        totals["wages"] += wages
        totals["employee"] += a["ESI_EE"]
        totals["employer"] += a["ESI_ER"]
        totals["members"] += 1
    totals["amount_due"] = totals["employee"] + totals["employer"]
    return _save(
        company,
        ReturnType.ESI,
        None,
        start,
        end,
        due,
        content=formats.workbook([("Contribution", formats.ESI_HEAD, sheet)]),
        filename=f"ESI-{company.esi_employer_code or company.pk}-{start:%Y-%m}.xlsx",
        totals=dict(totals),
        lines=lines,
        rule_versions=collect.rule_versions(rows, ("ESI_EE",)),
        runs=runs,
        warnings=warnings,
        user=user,
        revise=revise,
        params={"format": formats.ESI_VERSION},
    )


# ============================================================================ PT / LWF
def _state_rows(rows: dict[int, collect.EmployeeMonth], state: str) -> list[collect.EmployeeMonth]:
    return sorted(
        (r for r in rows.values() if r.state == state), key=lambda r: r.employee.employee_code
    )


def generate_pt(
    company: Company, state: str, start: dt.date, user: Any = None, revise: bool = False
) -> Filing:
    start, end, due = _period(ReturnType.PT, state, start, monthly=False)
    runs = collect.require_final(company, start, end)
    rows = collect.month_data(company, start, end)
    detail, lines = [], []
    slabs: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    total = ZERO
    for row in _state_rows(rows, state):
        amount = row.amounts.get("PT", ZERO)
        wage = row.bases.get("PT", ZERO)
        emp = row.employee
        detail.append([emp.employee_code, emp.full_name, wage, amount])
        lines.append((emp, {"name": emp.full_name, "wage": wage, "amount": amount}))
        bucket = slabs[str(amount)]
        bucket[0] += 1
        bucket[1] += amount
        total += amount
    summary = [
        [k, int(v[0]), v[1]] for k, v in sorted(slabs.items(), key=lambda kv: Decimal(kv[0]))
    ]
    reg = next(
        (
            b.pt_registration
            for b in company_branches(company)
            if b.state_id == state and b.pt_registration
        ),
        "",
    )
    return _save(
        company,
        ReturnType.PT,
        state,
        start,
        end,
        due,
        content=formats.workbook(
            [
                ("Summary", ["PT per employee (₹)", "Employees", "Amount"], summary),
                ("Employees", ["Code", "Name", "PT wage", "PT"], detail),
            ]
        ),
        filename=f"PT-{state}-{start:%Y-%m}.xlsx",
        totals={"amount_due": total, "employees": len(detail), "registration": reg},
        lines=lines,
        rule_versions=collect.rule_versions(rows, ("PT",)),
        runs=runs,
        warnings=[] if reg else [f"No PT registration number on a {state} branch."],
        user=user,
        revise=revise,
    )


def generate_lwf(
    company: Company, state: str, start: dt.date, user: Any = None, revise: bool = False
) -> Filing:
    start, end, due = _period(ReturnType.LWF, state, start, monthly=False)
    runs = collect.require_final(company, start, end)
    rows = collect.month_data(company, start, end)
    detail, lines = [], []
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for row in _state_rows(rows, state):
        ee, er = row.amounts.get("LWF_EE", ZERO), row.amounts.get("LWF_ER", ZERO)
        if not (ee or er):
            continue
        emp = row.employee
        detail.append([emp.employee_code, emp.full_name, ee, er])
        lines.append((emp, {"name": emp.full_name, "employee": ee, "employer": er}))
        totals["employee"] += ee
        totals["employer"] += er
        totals["members"] += 1
    totals["amount_due"] = totals["employee"] + totals["employer"]
    reg = settings_for(company).lwf_registrations.get(state, "")
    return _save(
        company,
        ReturnType.LWF,
        state,
        start,
        end,
        due,
        content=formats.workbook([("LWF", ["Code", "Name", "Employee", "Employer"], detail)]),
        filename=f"LWF-{state}-{start:%Y-%m}.xlsx",
        totals={**totals, "registration": reg},
        lines=lines,
        rule_versions=collect.rule_versions(rows, ("LWF_EE",)),
        runs=runs,
        warnings=[] if reg else [f"No LWF registration number for {state}."],
        user=user,
        revise=revise,
    )


def company_branches(company: Company) -> list[Any]:
    from apps.org.models import Branch

    return list(Branch.objects.filter(company=company, is_active=True))


# ============================================================================ TDS
@transaction.atomic
def record_tds_payment(
    company: Company,
    start: dt.date,
    *,
    challan_no: str,
    bsr_code: str,
    amount: Decimal,
    paid_on: dt.date,
    user: Any = None,
) -> Filing:
    """A TDS deposit for a month's salary TDS (needed before the quarterly return)."""
    start, end, due = _period(ReturnType.TDS_PAYMENT, None, start)
    runs = collect.require_final(company, start, end)
    rows = collect.month_data(company, start, end)
    deducted = sum((r.amounts.get("TDS", ZERO) for r in rows.values()), ZERO)
    filing = (
        Filing.objects.filter(
            company=company, return_type=ReturnType.TDS_PAYMENT, period_start=start
        )
        .exclude(status=Filing.Status.SUPERSEDED)
        .first()
    )
    if filing is None:
        filing = Filing.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            return_type=ReturnType.TDS_PAYMENT,
            period_start=start,
            period_end=end,
            due_date=due,
            totals={"amount_due": str(deducted)},
            source_runs=[r.pk for r in runs],
            generated_by=user,
        )
    add_challan(
        filing, challan_no=challan_no, bsr_code=bsr_code, amount=amount, paid_on=paid_on, user=user
    )
    filing.refresh_from_db()
    return filing


def _tds_section(fy: int) -> str:
    regime = TaxRegime.objects.filter(fy_start_year=fy, is_default=True).first()
    return regime.tds_section_label if regime else ""


def generate_24q(
    company: Company, fy: int, quarter: int, user: Any = None, revise: bool = False
) -> Filing:
    if quarter not in (1, 2, 3, 4):
        raise ValidationError({"quarter": "Quarter 1 to 4."})
    first = dt.date(fy, 4, 1)
    q_start = (first + dt.timedelta(days=32 * 3 * (quarter - 1))).replace(day=1)
    start, end, due = _period(ReturnType.TDS_24Q, None, q_start, monthly=False)
    runs = collect.runs_between(company, start, end)
    if not any(r.period_start == end.replace(day=1) for r in runs):
        collect.require_final(company, end.replace(day=1), end)  # the quarter's last month
    warnings: list[str] = []
    month = start
    while month <= end:
        if not any(r.period_start == month and r.run_type == "regular" for r in runs):
            warnings.append(
                f"{month:%b %Y}: no payroll on this system (before go-live?); add its deductee "
                "rows from the previous system in the return utility."
            )
        month = (month + dt.timedelta(days=32)).replace(day=1)
    settings = settings_for(company)
    section = _tds_section(fy)
    challan_rows: list[list[Any]] = []
    deductee_rows: list[list[Any]] = []
    lines: list[tuple[Employee | None, dict[str, Any]]] = []
    month = start
    serial = 0
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    while month <= end:
        m_start, m_end = _month(month.year, month.month)
        rows = collect.month_data(company, m_start, m_end)
        deducted = sum((r.amounts.get("TDS", ZERO) for r in rows.values()), ZERO)
        pay = (
            Filing.objects.filter(
                company=company, return_type=ReturnType.TDS_PAYMENT, period_start=m_start
            )
            .exclude(status=Filing.Status.SUPERSEDED)
            .first()
        )
        challans = list(pay.challans.order_by("paid_on")) if pay else []
        deposited = sum((c.amount for c in challans), ZERO)
        if deducted and not challans:
            warnings.append(f"{m_start:%b %Y}: no TDS challan recorded.")
        elif deposited < deducted:
            warnings.append(
                f"{m_start:%b %Y}: deposited ₹{deposited} is less than deducted ₹{deducted}."
            )
        serial += 1
        c = challans[0] if challans else None
        challan_rows.append(
            [
                serial,
                f"{m_start:%b %Y}",
                c.bsr_code if c else "",
                c.paid_on.strftime("%d/%m/%Y") if c else "",
                c.challan_no if c else "",
                deposited,
                deducted,
                0,
            ]
        )
        count = 0
        run = next(
            (
                r
                for r in runs
                if r.period_start == m_start
                and r.run_type == "regular"
                and r.status in ("locked", "paid")
            ),
            None,
        )
        paid = (run.paid_on if run and run.paid_on else m_end).strftime("%d/%m/%Y")
        for row in sorted(rows.values(), key=lambda r: r.employee.employee_code):
            tds = row.amounts.get("TDS", ZERO)
            taxable = row.gross
            if not tds and not taxable:
                continue
            emp = row.employee
            count += 1
            pan = emp.pan or ""
            remark = "" if pan else "PAN not available"
            if not pan and tds:
                warnings.append(f"{emp.employee_code} {emp.full_name}: no PAN.")
            deductee_rows.append(
                [
                    len(deductee_rows) + 1,
                    serial,
                    emp.employee_code,
                    pan or "PANNOTAVBL",
                    emp.full_name,
                    section,
                    paid,
                    taxable,
                    tds,
                    paid,
                    remark,
                ]
            )
            totals["amount_paid"] += taxable
            totals["tds"] += tds
        challan_rows[-1][-1] = count
        totals["deposited"] += deposited
        month = (month + dt.timedelta(days=32)).replace(day=1)
    sheets: list[tuple[str, list[str], Any]] = []
    original = None
    current = (
        Filing.objects.filter(company=company, return_type=ReturnType.TDS_24Q, period_start=start)
        .exclude(status=Filing.Status.SUPERSEDED)
        .first()
    )
    if current is not None and current.status != Filing.Status.GENERATED:
        original = current.acknowledgement_no or (
            current.revises.acknowledgement_no if current.revises else ""
        )
    elif current is not None and current.revises is not None:
        original = current.revises.acknowledgement_no
    deductor = [
        ["Form", "24Q"],
        ["Financial year", fy_label(fy)],
        ["Quarter", f"Q{quarter}"],
        ["Return type", "Correction" if original is not None else "Regular"],
        ["Original token number", original or ""],
        ["TAN", company.tan],
        ["PAN of deductor", company.pan or ""],
        ["Name", company.legal_name],
        ["Address", ", ".join(str(v) for v in (company.registered_address or {}).values() if v)],
        ["Deductor category", settings.deductor_category],
        ["Responsible person", settings.responsible_person_name],
        ["Designation", settings.responsible_person_designation],
        ["Responsible person PAN", settings.responsible_person_pan or ""],
        ["Email", settings.responsible_person_email],
        ["Phone", settings.responsible_person_phone],
    ]
    if not company.tan:
        warnings.append("Company TAN is missing.")
    sheets += [
        ("Deductor", formats.TDS_DEDUCTOR_HEAD, deductor),
        ("Challans", formats.TDS_CHALLAN_HEAD, challan_rows),
        ("Annexure I", formats.TDS_DEDUCTEE_HEAD, deductee_rows),
    ]
    if quarter == 4:
        salary_rows = _annexure_ii(company, fy, warnings)
        sheets.append(("Annexure II", formats.TDS_SALARY_HEAD, salary_rows))
        totals["annexure_ii"] = Decimal(len(salary_rows))
    for r in deductee_rows:
        lines.append((None, {"code": r[2], "month_serial": r[1], "amount_paid": r[7], "tds": r[8]}))
    totals["amount_due"] = totals["tds"]
    return _save(
        company,
        ReturnType.TDS_24Q,
        None,
        start,
        end,
        due,
        content=formats.workbook(sheets),
        filename=f"24Q-{company.tan or company.pk}-{fy_label(fy)}-Q{quarter}.xlsx",
        totals=dict(totals),
        lines=lines,
        rule_versions={"tds_section": section},
        runs=runs,
        warnings=warnings,
        user=user,
        revise=revise,
        params={"fy": fy, "quarter": quarter},
    )


def final_computation(employee_id: int, fy: int) -> TaxComputation | None:
    start, end = fy_bounds(fy)
    return (
        TaxComputation.objects.filter(
            employee_id=employee_id,
            fy_start_year=fy,
            payroll_employee__run__status__in=("locked", "paid"),
            payroll_employee__run__run_type="regular",
            payroll_employee__run__period_start__range=(start, end),
        )
        .order_by("-payroll_employee__run__period_start")
        .first()
    )


def _annexure_ii(company: Company, fy: int, warnings: list[str]) -> list[list[Any]]:
    start, end = fy_bounds(fy)
    rows = []
    ids = set(
        TaxComputation.objects.filter(company=company, fy_start_year=fy).values_list(
            "employee_id", flat=True
        )
    )
    tds_paid = _tds_by_employee(company, list(ids), start, end)
    for emp in Employee.objects.filter(pk__in=ids).order_by("employee_code"):
        comp = final_computation(emp.pk, fy)
        if comp is None:
            continue
        prev = PreviousEmployment.objects.filter(employee=emp, fy_start_year=fy).first()
        first = max(start, emp.date_of_joining)
        last = min(end, emp.date_of_leaving) if emp.date_of_leaving else end
        rows.append(
            [
                emp.employee_code,
                emp.pan or "PANNOTAVBL",
                emp.full_name,
                "Y" if comp.regime == "new" else "N",
                first.strftime("%d/%m/%Y"),
                last.strftime("%d/%m/%Y"),
                comp.gross_salary - (prev.taxable_salary if prev else ZERO),
                prev.taxable_salary if prev else ZERO,
                comp.exemptions,
                comp.standard_deduction,
                comp.deductions,
                comp.taxable_income,
                comp.tax_on_income,
                comp.rebate,
                comp.surcharge,
                comp.cess,
                comp.total_tax,
                tds_paid.get(emp.pk, ZERO),
                prev.tds if prev else ZERO,
            ]
        )
        if comp.months_remaining > 1:
            warnings.append(
                f"{emp.employee_code}: last computation is not for March; figures are projected."
            )
    return rows


def _tds_by_employee(
    company: Company, ids: list[int], start: dt.date, end: dt.date
) -> dict[int, Decimal]:
    from apps.payroll.models import PayrollLine

    out: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for r in (
        PayrollLine.objects.filter(
            payroll_employee__run__company=company,
            payroll_employee__run__status__in=collect.FINAL,
            payroll_employee__run__period_start__range=(start, end),
            payroll_employee__employee_id__in=ids,
            code="TDS",
        )
        .values("payroll_employee__employee_id")
        .annotate(t=Sum("amount"))
    ):
        out[r["payroll_employee__employee_id"]] = r["t"]
    for o in OpeningTaxBalance.objects.filter(employee_id__in=ids, fy_start_year=fy_of(start)):
        out[o.employee_id] += o.tds
    return out


# ============================================================================ filing and challans
@transaction.atomic
def mark_filed(filing: Filing, acknowledgement_no: str, filed_on: dt.date) -> Filing:
    if filing.status == Filing.Status.SUPERSEDED:
        raise ValidationError("This version was replaced by a revised return.")
    if not acknowledgement_no.strip():
        raise ValidationError({"acknowledgement_no": "Enter the acknowledgement / token number."})
    before = audit.snapshot(filing)
    filing.acknowledgement_no = acknowledgement_no.strip()
    filing.filed_on = filed_on
    if filing.status == Filing.Status.GENERATED:
        filing.status = Filing.Status.FILED
    filing.save()
    audit.record("filed", filing, before=before, after=audit.snapshot(filing))
    return filing


@transaction.atomic
def add_challan(
    filing: Filing,
    *,
    challan_no: str,
    bsr_code: str = "",
    amount: Decimal,
    paid_on: dt.date,
    user: Any = None,
    file: Any = None,
) -> Challan:
    if amount <= 0:
        raise ValidationError({"amount": "Must be more than zero."})
    if not challan_no.strip():
        raise ValidationError({"challan_no": "Enter the challan / CRN number."})
    challan = Challan.objects.create(
        filing=filing,
        challan_no=challan_no.strip(),
        bsr_code=bsr_code.strip(),
        amount=amount,
        paid_on=paid_on,
        created_by=user,
    )
    if file is not None:
        challan.file.save(file.name, file)
    paid = filing.challans.aggregate(t=Sum("amount"))["t"] or ZERO
    if paid >= Decimal(filing.amount_due()) and filing.status != Filing.Status.SUPERSEDED:
        filing.status = Filing.Status.PAID
        filing.save(update_fields=["status", "updated_at"])
    audit.record("challan", filing, after={"challan": challan.challan_no, "amount": str(amount)})
    return challan


# ============================================================================ bonus
def generate_bonus(
    company: Company, fy: int, percent: Decimal, user: Any = None, revise: bool = False
) -> Filing:
    start, end = fy_bounds(fy)
    rule = statutory.bonus_rule(end)
    snap = e.BonusRuleSnap(
        rule.pk,
        rule.version,
        rule.eligibility_wage_ceiling,
        rule.calculation_wage_ceiling,
        rule.min_percent,
        rule.max_percent,
        rule.min_days_worked,
    )
    from apps.payroll.models import SalaryComponent

    codes = set(
        SalaryComponent.objects.filter(company=company, in_bonus_wage=True).values_list(
            "code", flat=True
        )
    )
    runs = collect.runs_between(company, start, end)
    if not runs:
        raise ValidationError(f"No locked payroll in FY {fy_label(fy)}.")
    ids = sorted({pe for r in runs for pe in r.employees.values_list("employee_id", flat=True)})
    wages = collect.monthly_component_totals(company, ids, start, end, codes)
    days = collect.paid_days_by_month(company, ids, start, end)
    minimum = settings_for(company).bonus_minimum_wage
    rows, lines = [], []
    total = ZERO
    eligible = 0
    for emp in (
        Employee.objects.filter(pk__in=ids).select_related("designation").order_by("employee_code")
    ):
        months = []
        for year, month in e.fy_months(fy):
            key = f"{year}-{month:02d}"
            if key not in days[emp.pk]:
                continue
            _, m_end = _month(year, month)
            months.append(
                e.BonusMonth(
                    key,
                    wages[emp.pk][key],
                    collect.monthly_rate(emp, m_end, "in_bonus_wage"),
                    days[emp.pk][key],
                )
            )
        try:
            result = e.compute_bonus(tuple(months), snap, percent, minimum)
        except e.RuleError as exc:
            raise ValidationError({"percent": str(exc)}) from exc
        rows.append(
            [
                emp.employee_code,
                emp.full_name,
                emp.designation.name,
                float(result.days_worked),
                result.bonus_wages,
                float(percent),
                result.amount,
                "Yes" if result.eligible else "No",
                result.reason,
            ]
        )
        lines.append(
            (
                emp,
                {
                    "name": emp.full_name,
                    "days": result.days_worked,
                    "bonus_wages": result.bonus_wages,
                    "amount": result.amount,
                    "eligible": result.eligible,
                    "reason": result.reason,
                    "months": list(result.months),
                },
            )
        )
        total += result.amount
        eligible += 1 if result.eligible else 0
    return _save(
        company,
        ReturnType.BONUS,
        None,
        start,
        end,
        statutory_due(ReturnType.BONUS, end),
        content=formats.workbook(
            [
                (
                    "Bonus register",
                    [
                        "Code",
                        "Name",
                        "Designation",
                        "Days worked",
                        "Bonus wages",
                        "Bonus %",
                        "Bonus",
                        "Eligible",
                        "Reason",
                    ],
                    rows,
                )
            ]
        ),
        filename=f"bonus-register-{fy_label(fy)}.xlsx",
        totals={"amount_due": total, "eligible": eligible, "employees": len(rows)},
        lines=lines,
        rule_versions={"bonus": snap.ref()},
        runs=runs,
        warnings=[],
        user=user,
        revise=revise,
        params={"fy": fy, "percent": str(percent)},
    )


def statutory_due(return_type: str, day: dt.date) -> dt.date | None:
    ob = obligation_for(return_type, None, day)
    return ob.due if ob else None


@transaction.atomic
def post_bonus(filing: Filing, month: dt.date, user: Any = None) -> int:
    """Pay the bonus register in a payroll month as the system STAT_BONUS earning."""
    from apps.payroll import inputs
    from apps.payroll import services as payroll
    from apps.payroll.models import SalaryComponent

    if filing.return_type != ReturnType.BONUS or filing.status == Filing.Status.SUPERSEDED:
        raise ValidationError("Choose a current bonus register.")
    if filing.params.get("posted_month"):
        raise ValidationError(f"Already added to payroll for {filing.params['posted_month']}.")
    payroll.ensure_setup(filing.company)
    component = SalaryComponent.objects.get(company=filing.company, code="STAT_BONUS")
    count = 0
    for line in filing.lines.select_related("employee"):
        amount = Decimal(line.values.get("amount", "0"))
        if line.employee and line.values.get("eligible") and amount > 0:
            inputs.add_adjustment(
                line.employee,
                month,
                component,
                amount,
                f"Statutory bonus FY {fy_label(filing.params['fy'])}",
                allow_system=True,
            )
            count += 1
    filing.params = {**filing.params, "posted_month": f"{month:%Y-%m}"}
    filing.save(update_fields=["params", "updated_at"])
    audit.record("post_bonus", filing, after={"month": f"{month:%Y-%m}", "employees": count})
    return count


# ============================================================================ gratuity
def gratuity_provision(company: Company, start: dt.date, user: Any = None) -> Filing:
    start, end = _month(start.year, start.month)
    rule = statutory.gratuity_rule(end)
    snap = e.GratuityRuleSnap(
        rule.pk,
        rule.version,
        rule.min_years,
        rule.min_years_fixed_term,
        rule.days_numerator,
        rule.days_denominator,
        rule.max_amount,
        rule.round_up_after_months,
    )
    previous = (
        Filing.objects.filter(
            company=company, return_type=ReturnType.GRATUITY, period_start__lt=start
        )
        .exclude(status=Filing.Status.SUPERSEDED)
        .order_by("-period_start")
        .first()
    )
    before = (
        {ln.employee_id: Decimal(ln.values.get("liability", "0")) for ln in previous.lines.all()}
        if previous
        else {}
    )
    rows, lines = [], []
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    employees = (
        Employee.objects.filter(company=company, date_of_joining__lte=end)
        .filter(Q(date_of_leaving__isnull=True) | Q(date_of_leaving__gt=end))
        .select_related("designation")
        .order_by("employee_code")
    )
    for emp in employees:
        wage = collect.monthly_rate(emp, end, "in_gratuity_wage")
        r = e.compute_gratuity(
            emp.date_of_joining, end, wage, snap, emp.employment_type == "fixed_term"
        )
        change = r.liability - before.get(emp.pk, ZERO)
        rows.append(
            [
                emp.employee_code,
                emp.full_name,
                emp.date_of_joining.strftime("%d/%m/%Y"),
                float(r.service_years),
                r.counted_years,
                "Yes" if r.eligible else "No",
                wage,
                r.liability,
                change,
                "Yes" if r.capped else "",
            ]
        )
        lines.append(
            (
                emp,
                {
                    "name": emp.full_name,
                    "service_years": r.service_years,
                    "counted_years": r.counted_years,
                    "eligible": r.eligible,
                    "wage": wage,
                    "liability": r.liability,
                    "change": change,
                },
            )
        )
        totals["liability"] += r.liability
        totals["eligible_liability"] += r.amount
        totals["change"] += change
        totals["employees"] += 1
    return _save(
        company,
        ReturnType.GRATUITY,
        None,
        start,
        end,
        None,
        content=formats.workbook(
            [
                (
                    "Gratuity provision",
                    [
                        "Code",
                        "Name",
                        "Joined",
                        "Service (years)",
                        "Years counted",
                        "Eligible today",
                        "Monthly wage",
                        "Liability",
                        "Change",
                        "Capped",
                    ],
                    rows,
                )
            ]
        ),
        filename=f"gratuity-provision-{start:%Y-%m}.xlsx",
        totals=dict(totals),
        lines=lines,
        rule_versions={"gratuity": snap.ref()},
        runs=[],
        warnings=[],
        user=user,
        revise=True,
    )


# ============================================================================ calendar
def calendar(company: Company, fy: int, today: dt.date | None = None) -> list[dict[str, Any]]:
    today = today or timezone.localdate()
    states = {b.state_id for b in company_branches(company)}
    _, end = fy_bounds(fy)
    filings = {
        (f.return_type, f.state_id, f.period_start): f
        for f in Filing.objects.filter(company=company, period_start__lte=end).exclude(
            status=Filing.Status.SUPERSEDED
        )
    }
    from apps.payroll.models import PayrollRun

    first_run = (
        PayrollRun.objects.filter(company=company, run_type="regular")
        .order_by("period_start")
        .values_list("period_start", flat=True)
        .first()
    )
    out = []
    for rule in statutory.due_dates(end):
        if rule.state_id and rule.state_id not in states:
            continue
        for ob in e.obligations(rule.frequency, rule.rule, fy):
            f = filings.get((rule.return_type, rule.state_id, ob.period_start))
            if rule.return_type == ReturnType.FORM16:
                f = filings.get((rule.return_type, None, ob.period_start))
            out.append(
                {
                    "return_type": rule.return_type,
                    "label": rule.label,
                    "state": rule.state_id,
                    "period_start": ob.period_start,
                    "period_end": ob.period_end,
                    "due_date": ob.due,
                    "status": (
                        "before_go_live"
                        if f is None and (first_run is None or ob.period_end < first_run)
                        else e.status_of(ob, f.status if f else None, today)
                    ),
                    "filing": str(f.public_id) if f else None,
                    "amount_due": f.amount_due() if f else None,
                    "rule": {
                        "id": rule.pk,
                        "version": rule.version,
                        "verified": rule.verified_on is not None,
                    },
                }
            )
    out.sort(key=lambda x: (x["due_date"], x["return_type"], x["state"] or ""))
    return out


# ============================================================================ Form 16
def part_b_context(company: Company, emp: Employee, fy: int) -> dict[str, Any] | None:
    from apps.payroll.models import PayrollLine

    comp = final_computation(emp.pk, fy)
    if comp is None:
        return None
    start, end = fy_bounds(fy)
    earnings: dict[str, Decimal] = defaultdict(lambda: ZERO)
    quarters = [ZERO, ZERO, ZERO, ZERO]
    for ln in PayrollLine.objects.filter(
        payroll_employee__employee=emp,
        payroll_employee__run__status__in=collect.FINAL,
        payroll_employee__run__period_start__range=(start, end),
    ).select_related("payroll_employee__run", "component"):
        if ln.code == "TDS":
            q = (ln.payroll_employee.run.period_start.month - 4) % 12 // 3
            quarters[q] += ln.amount
        elif ln.kind == "earning" and (ln.component is None or ln.component.is_taxable):
            earnings[ln.name] += ln.amount
    opening = OpeningTaxBalance.objects.filter(employee=emp, fy_start_year=fy).first()
    if opening and opening.taxable_salary:
        earnings["Salary before go-live (this employer)"] += opening.taxable_salary
        quarters[0] += opening.tds
    prev = PreviousEmployment.objects.filter(employee=emp, fy_start_year=fy).first()
    regime = TaxRegime.objects.filter(fy_start_year=fy, code=comp.regime).first()
    signer = settings_for(company)
    return {
        "company": company,
        "address": ", ".join(str(v) for v in (company.registered_address or {}).values() if v),
        "employee": emp,
        "fy": fy_label(fy),
        "assessment_label": regime.act_label if regime else "",
        "period_from": max(start, emp.date_of_joining),
        "period_to": min(end, emp.date_of_leaving) if emp.date_of_leaving else end,
        "regime": regime.label if regime else comp.regime,
        "earnings": sorted(earnings.items()),
        "comp": comp,
        "lines": comp.lines,
        "previous": prev,
        "quarters": [(f"Q{i + 1}", q) for i, q in enumerate(quarters)],
        "tds_total": sum(quarters, ZERO),
        "signatory": signer,
        "generated_on": timezone.localdate(),
    }


@transaction.atomic
def generate_form16(company: Company, fy: int, user: Any = None) -> Filing:
    start, end = fy_bounds(fy)
    ids = set(
        TaxComputation.objects.filter(
            company=company, fy_start_year=fy, payroll_employee__isnull=False
        ).values_list("employee_id", flat=True)
    )
    count = signed = 0
    for emp in Employee.objects.filter(pk__in=ids).order_by("employee_code"):
        ctx = part_b_context(company, emp, fy)
        if ctx is None:
            continue
        rendered = pdf.render(render_to_string("compliance/form16_part_b.html", ctx))
        content, status = signing.sign(rendered.content, rendered.content_type)
        f16, _ = Form16.objects.get_or_create(
            employee=emp,
            fy_start_year=fy,
            defaults={"tenant_id": company.tenant_id, "company": company},
        )
        if f16.part_b:
            f16.part_b.delete(save=False)
        f16.part_b.save(
            f"form16-partB-{emp.employee_code}-{fy_label(fy)}{rendered.extension}",
            ContentFile(content),
            save=False,
        )
        f16.part_b_data = {
            "total_tax": str(ctx["comp"].total_tax),
            "tds": str(ctx["tds_total"]),
            "taxable_income": str(ctx["comp"].taxable_income),
            "regime": ctx["comp"].regime,
        }
        f16.signature_status = status
        f16.generated_at = timezone.now()
        f16.save()
        count += 1
        signed += 1 if status == Form16.Signature.SIGNED else 0
    filing = (
        Filing.objects.filter(company=company, return_type=ReturnType.FORM16, period_start=start)
        .exclude(status=Filing.Status.SUPERSEDED)
        .first()
    )
    totals = {"employees": count, "signed": signed, "amount_due": "0"}
    if filing is None:
        filing = Filing.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            return_type=ReturnType.FORM16,
            period_start=start,
            period_end=end,
            due_date=statutory_due(ReturnType.FORM16, end),
            totals=totals,
            params={"fy": fy},
            generated_by=user,
        )
    else:
        filing.totals = totals
        filing.save(update_fields=["totals", "updated_at"])
    audit.record("form16_generated", filing, after=totals)
    return filing


def upload_part_a(company: Company, fy: int, archive: Any) -> dict[str, Any]:
    """A zip of TRACES Part A PDFs named by PAN (e.g. ABCDE1234F_2026-27.pdf)."""
    try:
        zf = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise ValidationError({"file": "Upload a .zip of PDFs named by PAN."}) from exc
    matched, unmatched = 0, []
    for info in zf.infolist():
        name = info.filename.rsplit("/", 1)[-1]
        if info.is_dir() or not name.lower().endswith(".pdf"):
            continue
        data = zf.read(info)
        if not data.startswith(b"%PDF"):
            unmatched.append(f"{name} (not a PDF)")
            continue
        pan = name[:10].upper()
        emp = Employee.objects.filter(company=company, pan_hash=blind_index(pan, "pan")).first()
        if emp is None:
            unmatched.append(name)
            continue
        f16, _ = Form16.objects.get_or_create(
            employee=emp,
            fy_start_year=fy,
            defaults={"tenant_id": company.tenant_id, "company": company},
        )
        if f16.part_a:
            f16.part_a.delete(save=False)
        f16.part_a.save(
            f"form16-partA-{emp.employee_code}-{fy_label(fy)}.pdf", ContentFile(data), save=True
        )
        matched += 1
    audit.record(
        "form16_part_a", company, after={"fy": fy, "matched": matched, "unmatched": len(unmatched)}
    )
    return {"matched": matched, "unmatched": unmatched}


@transaction.atomic
def publish_form16(company: Company, fy: int) -> int:
    count = (
        Form16.objects.filter(company=company, fy_start_year=fy)
        .exclude(part_b="")
        .update(published=True)
    )
    start, _ = fy_bounds(fy)
    filing = (
        Filing.objects.filter(company=company, return_type=ReturnType.FORM16, period_start=start)
        .exclude(status=Filing.Status.SUPERSEDED)
        .first()
    )
    if filing and filing.status == Filing.Status.GENERATED:
        filing.status = Filing.Status.FILED
        filing.filed_on = timezone.localdate()
        filing.save(update_fields=["status", "filed_on", "updated_at"])
    audit.record("form16_published", company, after={"fy": fy, "count": count})
    return count


def generate(
    company: Company,
    return_type: str,
    *,
    start: dt.date,
    state: str | None = None,
    user: Any = None,
    revise: bool = False,
    **params: Any,
) -> Filing:
    if return_type == ReturnType.PF_ECR:
        return generate_pf(company, start, user, revise)
    if return_type == ReturnType.ESI:
        return generate_esi(company, start, user, revise)
    if return_type in (ReturnType.PT, ReturnType.LWF):
        if not state:
            raise ValidationError({"state": "Choose the state."})
        fn = generate_pt if return_type == ReturnType.PT else generate_lwf
        return fn(company, state, start, user, revise)
    if return_type == ReturnType.TDS_24Q:
        return generate_24q(company, fy_of(start), (start.month - 4) % 12 // 3 + 1, user, revise)
    if return_type == ReturnType.BONUS:
        raw = params.get("percent") or settings_for(company).bonus_percent
        if raw in (None, ""):
            raise ValidationError({"percent": "Enter the bonus percentage."})
        percent = Decimal(str(raw))
        return generate_bonus(company, fy_of(start), percent, user, revise)
    if return_type == ReturnType.GRATUITY:
        return gratuity_provision(company, start, user)
    if return_type == ReturnType.FORM16:
        return generate_form16(company, fy_of(start), user)
    raise ValidationError({"return_type": "This return cannot be generated here."})
