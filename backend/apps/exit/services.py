"""Exit use cases: resignation / separation with approval, clearance, full & final settlement."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core import audit, notifications, workflows
from apps.core.models import ApprovalRequest, ApproverType
from apps.core.pdf import rupees_in_words
from apps.employees.models import Employee, EmployeeStatus, JobHistory
from apps.org.models import Company

from . import engine as e
from .models import (
    DEFAULT_CLEARANCE,
    Clearance,
    ExitRequest,
    ExitSettings,
    Settlement,
    SettlementLine,
)

ZERO = Decimal("0")
OPEN = (ExitRequest.Status.PENDING, ExitRequest.Status.APPROVED)


def settings_for(company: Company) -> ExitSettings:
    obj, _ = ExitSettings.objects.get_or_create(
        company=company,
        defaults={"tenant_id": company.tenant_id, "clearance_items": DEFAULT_CLEARANCE},
    )
    return obj


def notice_days_for(employee: Employee) -> int:
    settings = settings_for(employee.company)
    grade = employee.grade
    if grade is not None and grade.code in settings.notice_days_by_grade:
        return int(settings.notice_days_by_grade[grade.code])
    return employee.notice_period_days or settings.default_notice_days


# ============================================================================ requests
@transaction.atomic
def submit(
    employee: Employee, data: dict[str, Any], user: Any, *, by_hr: bool = False
) -> ExitRequest:
    if ExitRequest.objects.filter(employee=employee, status__in=OPEN).exists():
        raise ValidationError("An exit is already in progress for this employee.")
    if employee.status in (EmployeeStatus.SEPARATED, EmployeeStatus.INACTIVE):
        raise ValidationError("This employee has already left.")
    exit_type = data.get("exit_type") or ExitRequest.ExitType.RESIGNATION
    if not by_hr and exit_type != ExitRequest.ExitType.RESIGNATION:
        raise ValidationError({"exit_type": "Employees can only resign."})
    resignation = data.get("resignation_date") or timezone.localdate()
    notice = notice_days_for(employee)
    last_day = data.get("requested_last_day") or resignation + dt.timedelta(days=notice - 1)
    if last_day < resignation:
        raise ValidationError({"requested_last_day": "Must be on or after the resignation date."})
    if last_day < employee.date_of_joining:
        raise ValidationError({"requested_last_day": "Before the date of joining."})
    req = ExitRequest.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        exit_type=exit_type,
        resignation_date=resignation,
        requested_last_day=last_day,
        notice_days=notice,
        reason=str(data.get("reason", ""))[:500],
        initiated_by=user,
    )
    audit.record(
        "create", req, after={"type": exit_type, "last_day": str(last_day), "by_hr": by_hr}
    )
    if by_hr:
        _approve(req, last_day)
    else:
        workflows.submit(
            req,
            module="exit",
            company_id=employee.company_id,
            requester=user,
            title=f"Resignation: {employee.full_name}",
            requester_employee_id=employee.pk,
        )
        manager = employee.reporting_manager
        if manager and manager.user:
            notifications.notify(
                [manager.user],
                "exit.submitted",
                {"employee": employee.full_name, "last_day": last_day.strftime("%d-%m-%Y")},
                link=f"/exits/{req.public_id}",
            )
    return req


def _approve(req: ExitRequest, last_day: dt.date) -> None:
    req.status = ExitRequest.Status.APPROVED
    req.approved_last_day = req.approved_last_day or last_day
    req.approved_at = timezone.now()
    req.save()
    employee = req.employee
    employee.date_of_leaving = req.approved_last_day
    employee.status = EmployeeStatus.NOTICE
    employee.save(update_fields=["date_of_leaving", "status", "updated_at"])
    from apps.assets.services import clearance_items as asset_items

    items = list(settings_for(req.employee.company).clearance_items or DEFAULT_CLEARANCE)
    items += asset_items(employee)  # one row per asset still with the employee
    Clearance.objects.bulk_create(
        Clearance(exit_request=req, title=i["title"], owner=i.get("owner", "hr"), order=n)
        for n, i in enumerate(items)
    )
    audit.record("approve", req, after={"last_working_day": str(req.approved_last_day)})


def _on_approved(req: ExitRequest, approval: ApprovalRequest) -> None:
    _approve(req, req.requested_last_day)


def _on_rejected(req: ExitRequest, approval: ApprovalRequest) -> None:
    req.status = ExitRequest.Status.REJECTED
    req.save(update_fields=["status", "updated_at"])


def register_workflows() -> None:
    workflows.register(
        "exit",
        workflows.Handler(
            on_approved=_on_approved,  # type: ignore[arg-type]
            on_rejected=_on_rejected,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager"),
                workflows.StepSpec(ApproverType.ROLE, role_code="hr_manager"),
            ],
        ),
    )


@transaction.atomic
def withdraw(req: ExitRequest, user: Any) -> ExitRequest:
    if req.status != ExitRequest.Status.PENDING:
        raise ValidationError("Only a resignation awaiting approval can be withdrawn.")
    pending = ApprovalRequest.objects.filter(
        object_id=req.pk, module="exit", status="pending"
    ).first()
    if pending is not None:
        try:
            workflows.cancel(pending, actor=user)
        except workflows.WorkflowError as exc:
            raise ValidationError(str(exc)) from exc
    req.status = ExitRequest.Status.WITHDRAWN
    req.save(update_fields=["status", "updated_at"])
    audit.record("withdraw", req)
    return req


@transaction.atomic
def update(req: ExitRequest, data: dict[str, Any]) -> ExitRequest:
    """HR adjusts the last working day, notice waiver or notes."""
    if req.status not in OPEN:
        raise ValidationError("This exit is closed.")
    if hasattr(req, "settlement") and req.settlement.status != Settlement.Status.DRAFT:
        raise ValidationError("The settlement is approved; reopen it first.")
    before = audit.snapshot(req)
    if data.get("approved_last_day"):
        day = data["approved_last_day"]
        if day < req.resignation_date:
            raise ValidationError(
                {"approved_last_day": "Must be on or after the resignation date."}
            )
        req.approved_last_day = day
        if req.status == ExitRequest.Status.APPROVED:
            Employee.objects.filter(pk=req.employee_id).update(date_of_leaving=day)
    for key in ("notice_waived", "remarks", "exit_interview_notes"):
        if key in data:
            setattr(req, key, data[key])
    req.save()
    audit.record("update", req, before=before, after=audit.snapshot(req))
    return req


@transaction.atomic
def clear(item: Clearance, user: Any, status: str, recovery: Decimal, remarks: str) -> Clearance:
    if item.exit_request.status != ExitRequest.Status.APPROVED:
        raise ValidationError("Clearance is open only for approved exits.")
    if status not in Clearance.Status.values:
        raise ValidationError({"status": "Unknown status."})
    if recovery < 0:
        raise ValidationError({"recovery_amount": "Cannot be negative."})
    item.status, item.recovery_amount, item.remarks = status, recovery, remarks[:300]
    item.cleared_by = user if status != Clearance.Status.PENDING else None
    item.cleared_at = timezone.now() if status != Clearance.Status.PENDING else None
    item.save()
    audit.record(
        "clearance",
        item.exit_request,
        after={"item": item.title, "status": status, "recovery": str(recovery)},
    )
    return item


# ============================================================================ settlement
def _salary_rate(employee: Employee, on: dt.date, basis: str) -> Decimal:
    from apps.payroll.models import EmployeeSalary

    salary = (
        EmployeeSalary.objects.filter(employee=employee, effective_from__lte=on)
        .order_by("-effective_from")
        .first()
    )
    if salary is None:
        return ZERO
    total = ZERO
    for ln in salary.lines.select_related("component"):
        if ln.component.kind != "earning":
            continue
        if basis == ExitSettings.Basis.BASIC and ln.component.tax_head != "basic":
            continue
        total += ln.monthly_amount
    return total


def _encashable_days(employee: Employee, on: dt.date) -> tuple[Decimal, list[Any]]:
    from apps.leave.models import LeaveBalance
    from apps.leave.services import leave_year_of

    year = leave_year_of(employee.company, on)
    balances = [
        b
        for b in LeaveBalance.objects.filter(
            employee=employee, leave_year=year, leave_type__is_encashable=True
        ).select_related("leave_type")
        if b.closing > 0
    ]
    return sum((b.closing for b in balances), ZERO), balances


def _bonus(employee: Employee, on: dt.date) -> tuple[Decimal, dict[str, Any]]:
    from apps.compliance import collect
    from apps.compliance import engine as ce
    from apps.compliance import services as compliance
    from apps.statutory import selectors as statutory
    from apps.tax.selectors import fy_bounds, fy_of

    percent = compliance.settings_for(employee.company).bonus_percent
    if not percent:
        return ZERO, {}
    fy = fy_of(on)
    start, end = fy_bounds(fy)
    rule = statutory.bonus_rule(on)
    snap = ce.BonusRuleSnap(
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
        SalaryComponent.objects.filter(company=employee.company, in_bonus_wage=True).values_list(
            "code", flat=True
        )
    )
    wages = collect.monthly_component_totals(employee.company, [employee.pk], start, end, codes)[
        employee.pk
    ]
    days = collect.paid_days_by_month(employee.company, [employee.pk], start, end)[employee.pk]
    months = tuple(
        ce.BonusMonth(
            k,
            wages[k],
            collect.monthly_rate(employee, dt.date(int(k[:4]), int(k[5:]), 1), "in_bonus_wage"),
            days[k],
        )
        for k in sorted(days)
    )
    result = ce.compute_bonus(
        months, snap, Decimal(percent), compliance.settings_for(employee.company).bonus_minimum_wage
    )
    return result.amount, result.rule


def _gratuity(employee: Employee, on: dt.date) -> tuple[Decimal, dict[str, Any]]:
    from apps.compliance import collect
    from apps.compliance import engine as ce
    from apps.statutory import selectors as statutory

    rule = statutory.gratuity_rule(on)
    snap = ce.GratuityRuleSnap(
        rule.pk,
        rule.version,
        rule.min_years,
        rule.min_years_fixed_term,
        rule.days_numerator,
        rule.days_denominator,
        rule.max_amount,
        rule.round_up_after_months,
    )
    wage = collect.monthly_rate(employee, on, "in_gratuity_wage")
    r = ce.compute_gratuity(
        employee.date_of_joining, on, wage, snap, employee.employment_type == "fixed_term"
    )
    return r.amount, {
        **r.rule,
        "service_years": str(r.service_years),
        "counted_years": r.counted_years,
        "wage": str(wage),
    }


@transaction.atomic
def compute_settlement(
    req: ExitRequest, manual: list[dict[str, Any]] | None = None, user: Any = None
) -> Settlement:
    from apps.payroll.models import Loan, PayrollRun, ReimbursementClaim
    from apps.tax import services as tax

    if req.status != ExitRequest.Status.APPROVED:
        raise ValidationError("Approve the exit first.")
    existing = getattr(req, "settlement", None)
    if existing is not None and existing.status != Settlement.Status.DRAFT:
        raise ValidationError("This settlement is already approved.")
    employee = req.employee
    lwd = req.last_working_day
    cfg = settings_for(employee.company)
    if manual is None and existing is not None:
        manual = [
            {
                "code": ln.code,
                "label": ln.label,
                "kind": ln.kind,
                "amount": str(ln.amount),
                "taxable": ln.taxable,
            }
            for ln in existing.lines.filter(is_manual=True)
        ]
    manual_items = tuple(
        e.ManualItem(
            m.get("code") or f"MANUAL{i + 1}",
            str(m["label"])[:150],
            m["kind"],
            Decimal(str(m["amount"])),
            bool(m.get("taxable")),
        )
        for i, m in enumerate(manual or [])
    )
    days, balances = _encashable_days(employee, lwd)
    gratuity, gratuity_rule = _gratuity(employee, lwd)
    bonus, bonus_rule = _bonus(employee, lwd) if cfg.include_bonus_in_fnf else (ZERO, {})
    claims = ReimbursementClaim.objects.filter(
        employee=employee, status="approved", paid_in_run__isnull=True
    )
    reimbursements = claims.aggregate(t=Sum("approved_amount"))["t"] or ZERO
    loans = Loan.objects.filter(employee=employee, status=Loan.Status.DISBURSED)
    loan_total = loans.aggregate(t=Sum("outstanding_principal"))["t"] or ZERO
    clearance_total = req.clearances.aggregate(t=Sum("recovery_amount"))["t"] or ZERO
    inp = e.FnFInput(
        resignation_date=req.resignation_date,
        last_working_day=lwd,
        notice_required_days=req.notice_days,
        notice_waived=req.notice_waived,
        recover_shortfall=cfg.recover_notice_shortfall
        and req.exit_type == ExitRequest.ExitType.RESIGNATION,
        notice_monthly_wage=_salary_rate(employee, lwd, cfg.notice_pay_basis),
        notice_divisor_days=cfg.notice_divisor_days,
        encashable_leave_days=days,
        encash_monthly_wage=_salary_rate(employee, lwd, cfg.encashment_basis),
        encash_divisor_days=cfg.encashment_divisor_days,
        gratuity=gratuity,
        bonus=bonus,
        reimbursements=reimbursements,
        loan_outstanding=loan_total,
        clearance_recovery=clearance_total,
        manual=manual_items,
    )
    try:
        result = e.compute(inp)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    encash = next((ln.amount for ln in result.lines if ln.code == "LEAVE_ENCASH"), ZERO)
    tax_result = tax.final_tax(
        employee,
        lwd,
        result.taxable_earnings,
        {"GRATUITY_EXEMPT": gratuity, "LEAVE_ENCASH_EXEMPT": encash},
    )
    tds = tax_result.balance_tax
    warnings = []
    if req.clearances.filter(status=Clearance.Status.PENDING).exists():
        warnings.append("Clearance is not complete.")
    month = lwd.replace(day=1)
    if not PayrollRun.objects.filter(
        company=employee.company,
        period_start=month,
        run_type="regular",
        status__in=("locked", "paid"),
    ).exists():
        warnings.append(f"Payroll for {month:%b %Y} (last month's salary) is not locked yet.")
    s = existing or Settlement(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        exit_request=req,
        last_working_day=lwd,
    )
    s.last_working_day = lwd
    s.inputs = {
        "notice_required_days": inp.notice_required_days,
        "notice_served_days": result.notice_served_days,
        "notice_shortfall_days": result.notice_shortfall_days,
        "notice_waived": inp.notice_waived,
        "notice_monthly_wage": str(inp.notice_monthly_wage),
        "encashable_leave_days": str(days),
        "encash_monthly_wage": str(inp.encash_monthly_wage),
        "leave_balances": [{"type": b.leave_type.code, "days": str(b.closing)} for b in balances],
        "claims": [c.pk for c in claims],
        "loans": [ln.pk for ln in loans],
        "taxable_earnings": str(result.taxable_earnings),
    }
    s.gross_earnings = result.gross_earnings
    s.total_deductions = result.total_deductions + tds
    s.tds = tds
    s.net_payable = result.net_before_tds - tds
    s.rule_versions = {
        "gratuity": gratuity_rule,
        "bonus": bonus_rule,
        "tax": tax_result.rule_versions,
    }
    s.warnings = warnings
    s.computed_at = timezone.now()
    s.save()
    s.lines.all().delete()
    rows = [
        SettlementLine(
            settlement=s,
            code=ln.code,
            label=ln.label,
            kind=ln.kind,
            amount=ln.amount,
            taxable=ln.taxable,
            is_manual="manual" in ln.meta,
            meta=ln.meta,
            order=i,
        )
        for i, ln in enumerate(result.lines)
    ]
    if tds > 0:
        rows.append(
            SettlementLine(
                settlement=s,
                code="TDS",
                label="Income tax (TDS)",
                kind="deduction",
                amount=tds,
                meta={
                    "total_tax": str(tax_result.total_tax),
                    "paid": str(tax_result.tds_till_date),
                },
                order=len(rows),
            )
        )
    SettlementLine.objects.bulk_create(rows)
    audit.record("compute", s, after={"net": str(s.net_payable), "tds": str(tds)})
    return s


@transaction.atomic
def approve_settlement(s: Settlement, user: Any) -> Settlement:
    from apps.payroll.models import PayrollRun

    if s.status != Settlement.Status.DRAFT:
        raise ValidationError("Only a draft settlement can be approved.")
    req = s.exit_request
    if req.clearances.filter(status=Clearance.Status.PENDING).exists():
        raise ValidationError("Complete the clearance before approving.")
    month = s.last_working_day.replace(day=1)
    if not PayrollRun.objects.filter(
        company_id=s.company_id,
        period_start=month,
        run_type="regular",
        status__in=("locked", "paid"),
    ).exists():
        raise ValidationError(f"Lock payroll for {month:%b %Y} first, so the last salary is final.")
    s = compute_settlement(req, user=user)  # recompute against final data
    s.status = Settlement.Status.APPROVED
    s.approved_by, s.approved_at = user, timezone.now()
    s.save()
    audit.record("approve", s, after={"net": str(s.net_payable)})
    return s


@transaction.atomic
def reopen(s: Settlement) -> Settlement:
    if s.status != Settlement.Status.APPROVED:
        raise ValidationError("Only an approved, unpaid settlement can be reopened.")
    s.status = Settlement.Status.DRAFT
    s.approved_by = None
    s.approved_at = None
    s.save()
    audit.record("reopen", s)
    return s


def _letter_context(s: Settlement) -> dict[str, Any]:
    from apps.letters.services import date, money

    req = s.exit_request
    return {
        "exit": {
            "last_working_day": date(s.last_working_day),
            "resignation_date": date(req.resignation_date),
        },
        "fnf": {
            "lines": [
                {"label": ln.label, "kind": ln.kind, "amount": money(ln.amount)}
                for ln in s.lines.all()
            ],
            "net_payable": money(s.net_payable),
            "net_payable_words": rupees_in_words(s.net_payable) if s.net_payable >= 0 else "",
        },
    }


@transaction.atomic
def mark_paid(s: Settlement, paid_on: dt.date, reference: str, user: Any) -> Settlement:
    from apps.leave.models import LeaveBalance, LeaveLedger
    from apps.leave.services import post
    from apps.letters import services as letters
    from apps.payroll import loans as loan_services
    from apps.payroll.models import Loan, ReimbursementClaim

    if s.status != Settlement.Status.APPROVED:
        raise ValidationError("Approve the settlement before marking it paid.")
    if not reference.strip():
        raise ValidationError({"payment_reference": "Enter the payment reference."})
    req = s.exit_request
    employee = req.employee
    ref = f"fnf:{s.public_id}"
    for loan in Loan.objects.filter(pk__in=s.inputs.get("loans", [])):
        loan_services.close_in_settlement(loan, paid_on, ref)
    ReimbursementClaim.objects.filter(pk__in=s.inputs.get("claims", []), status="approved").update(
        status="paid"
    )
    for row in s.inputs.get("leave_balances", []):
        balance = (
            LeaveBalance.objects.filter(employee=employee, leave_type__code=row["type"])
            .order_by("-leave_year")
            .first()
        )
        if balance is not None:
            post(
                balance,
                LeaveLedger.Kind.ENCASHED,
                -Decimal(row["days"]),
                paid_on,
                ref,
                "encashed in full & final",
            )
    s.status = Settlement.Status.PAID
    s.paid_on, s.payment_reference = paid_on, reference.strip()
    s.save()
    # separation: close job history, mark separated, end the login
    JobHistory.objects.filter(employee=employee, effective_to__isnull=True).update(
        effective_to=s.last_working_day
    )
    employee.status = EmployeeStatus.SEPARATED
    employee.date_of_leaving = s.last_working_day
    employee.save(update_fields=["status", "date_of_leaving", "updated_at"])
    if employee.user_id:
        from apps.core.models import User

        User.objects.filter(pk=employee.user_id).update(is_active=False)
    req.status = ExitRequest.Status.COMPLETED
    req.save(update_fields=["status", "updated_at"])
    ctx = _letter_context(s)
    issued = {}
    kinds = ["fnf", "experience"] + (
        ["relieving"] if req.exit_type == ExitRequest.ExitType.RESIGNATION else []
    )
    for kind in kinds:
        letter = letters.generate(
            employee.company,
            kind,
            context=ctx,
            recipient_name=employee.full_name,
            employee=employee,
            source={"settlement": str(s.public_id)},
            user=user,
        )
        issued[kind] = str(letter.public_id)
    s.letters = issued
    s.save(update_fields=["letters", "updated_at"])
    audit.record("paid", s, after={"paid_on": str(paid_on), "reference": reference})
    return s
