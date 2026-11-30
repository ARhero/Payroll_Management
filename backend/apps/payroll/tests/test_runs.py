import datetime as dt
import io
from decimal import Decimal as D

import pytest
from django.core import mail
from django.db import DatabaseError, transaction
from openpyxl import load_workbook

from apps.attendance.models import AttendancePeriod
from apps.payroll import inputs, loans, outputs, services
from apps.payroll.models import (
    Arrear,
    BankFileFormat,
    EmployeeSalary,
    Loan,
    LoanEMI,
    PayrollLine,
    Payslip,
    ReimbursementCategory,
    ReimbursementClaim,
    SalaryComponent,
)

from .conftest import close_month

pytestmark = pytest.mark.django_db


def lines(run, key, org):
    pe = run.employees.get(employee=org.employees[key])
    return pe, {ln.code + ("*" if ln.is_arrear else ""): ln.amount for ln in pe.lines.all()}


def full_cycle(run):
    run = services.process_run(run)
    assert run.status == "processed", run.error
    run = services.review_run(run)
    return services.lock_run(run)


def test_setup_creates_system_heads_structure_and_categories(org_a):
    services.ensure_setup(org_a.company)
    services.ensure_setup(org_a.company)  # idempotent
    codes = set(
        SalaryComponent.objects.filter(company=org_a.company).values_list("code", flat=True)
    )
    assert {"BASIC", "HRA", "SPL", "PF_EE", "ESI_ER", "PT", "LOAN", "OT", "REIMB"} <= codes
    assert ReimbursementCategory.objects.filter(company=org_a.company).count() == 5


def test_salary_breakup_and_revision_closes_previous(payroll_org):
    dev = payroll_org.employees["mgr"]
    current = EmployeeSalary.objects.get(employee=dev)
    amounts = {ln.component.code: ln.monthly_amount for ln in current.lines.all()}
    assert amounts["BASIC"] == D("40000") and amounts["HRA"] == D("20000")
    assert current.monthly_gross + D("1800") == D("100000")
    new = services.assign_salary(dev, payroll_org.structure, D("1500000"), dt.date(2026, 7, 1))
    current.refresh_from_db()
    assert current.effective_to == dt.date(2026, 6, 30) and new.effective_to is None
    with pytest.raises(Exception, match="later salary"):
        services.assign_salary(dev, payroll_org.structure, D("1600000"), dt.date(2026, 5, 1))


def test_processing_requires_locked_attendance_and_is_repeatable(payroll_org):
    run = services.create_run(payroll_org.company, 2026, 10)
    with pytest.raises(Exception, match="Lock attendance"):
        services.process_run(run)
    close_month(payroll_org, 2026, 10)
    run = services.process_run(run)
    assert run.status == "processed" and run.employees.count() == 6
    first_net = run.total_net
    run = services.process_run(run)  # re-run before lock replaces the results
    assert run.employees.count() == 6 and run.total_net == first_net
    with pytest.raises(Exception, match="already exists"):
        services.create_run(payroll_org.company, 2026, 10)


def test_full_month_amounts_statutory_and_rule_versions(payroll_org):
    close_month(payroll_org, 2026, 10)
    run = services.process_run(services.create_run(payroll_org.company, 2026, 10))
    pe, mgr = lines(run, "mgr", payroll_org)
    assert mgr["BASIC"] == D("40000") and mgr["PF_EE"] == D("1800")
    assert mgr["PF_EPF_ER"] == D("550") and mgr["PF_EPS_ER"] == D("1250")
    assert mgr["PT"] == D("200")  # Odisha branch: 200 above 25,000 a month
    assert pe.rule_versions["pf"]["table"] == "pf"
    _, dev = lines(run, "dev1", payroll_org)  # 18,000 CTC/month -> ESI covered
    assert dev["ESI_EE"] > 0 and dev["ESI_ER"] > 0
    assert PayrollLine.objects.filter(code="PF_EE", rule__table="pf").count() == 6
    assert run.total_net == sum(p.net_pay for p in run.employees.all())


def test_lop_and_mid_month_joiner(payroll_org):
    fin = payroll_org.employees["fin1"]
    fin.date_of_joining = dt.date(2026, 10, 16)
    fin.save()
    EmployeeSalary.objects.filter(employee=fin).update(effective_from=dt.date(2026, 10, 16))
    close_month(payroll_org, 2026, 10, lop=D("3"))
    from apps.attendance.models import AttendanceSummary

    AttendanceSummary.objects.filter(
        employee=fin, period__period_start=dt.date(2026, 10, 1)
    ).update(paid_days=D("16"), lop_days=D("0"))
    run = services.process_run(services.create_run(payroll_org.company, 2026, 10))
    _, mgr = lines(run, "mgr", payroll_org)
    assert mgr["BASIC"] == (D("40000") * 28 / 31).quantize(D("1"))
    _, joiner = lines(run, "fin1", payroll_org)
    assert joiner["BASIC"] == (D("16000") * 16 / 31).quantize(D("1"))


def test_lock_freezes_run_consumes_inputs_and_generates_payslips(
    payroll_org, django_capture_on_commit_callbacks
):
    company = payroll_org.company
    dev = payroll_org.employees["dev2"]
    bonus = SalaryComponent.objects.get(company=company, code="INCENTIVE")
    inputs.add_adjustment(dev, dt.date(2026, 10, 1), bonus, D("5000"), "Q3 incentive")
    category = ReimbursementCategory.objects.get(company=company, code="FUEL")
    claim = ReimbursementClaim.objects.create(
        tenant=payroll_org.tenant,
        company=company,
        employee=dev,
        category=category,
        bill_date=dt.date(2026, 10, 5),
        amount=D("1200"),
        status="approved",
        approved_amount=D("1200"),
    )
    inputs.add_overtime(dev, dt.date(2026, 10, 1), D("4"), "release weekend")
    close_month(payroll_org, 2026, 10)
    run = services.process_run(services.create_run(company, 2026, 10))
    _, d = lines(run, "dev2", payroll_org)
    assert d["INCENTIVE"] == D("5000") and d["REIMB"] == D("1200") and d["OT"] > 0
    with django_capture_on_commit_callbacks(execute=True):
        run = services.lock_run(services.review_run(run))
    assert run.status == "locked"
    claim.refresh_from_db()
    assert claim.status == "paid" and claim.paid_in_run == run
    assert AttendancePeriod.objects.get(
        company=company, period_start=dt.date(2026, 10, 1)
    ).consumed_by_payroll
    assert Payslip.objects.filter(payroll_employee__run=run).count() == 6
    slip = Payslip.objects.get(payroll_employee__employee=dev)
    html = slip.file.read().decode()
    assert "Payslip for October 2026" in html and "Rupees" in html and "Incentive" in html
    assert len(mail.outbox) == 6
    with pytest.raises(Exception, match="already locked"):
        inputs.add_adjustment(dev, dt.date(2026, 10, 1), bonus, D("1"), "late")
    pe = run.employees.get(employee=dev)
    with pytest.raises(DatabaseError, match="locked"), transaction.atomic():
        PayrollLine.objects.filter(payroll_employee=pe).update(amount=D("1"))
    with pytest.raises(DatabaseError, match="locked"), transaction.atomic():
        type(pe).objects.filter(pk=pe.pk).update(net_pay=D("1"))
    from apps.attendance import services as attendance

    with pytest.raises(Exception, match="Payroll has used"):
        attendance.unlock_period(
            AttendancePeriod.objects.get(company=company, period_start=dt.date(2026, 10, 1)), "x"
        )


def test_reverse_run_restores_inputs_and_allows_rerun(payroll_org):
    company = payroll_org.company
    dev = payroll_org.employees["dev2"]
    loan = Loan.objects.create(
        tenant=payroll_org.tenant,
        company=company,
        employee=dev,
        principal=D("12000"),
        tenure_months=6,
        status="approved",
    )
    loans.disburse(loan, dt.date(2026, 9, 20), dt.date(2026, 10, 1), D("0"))
    close_month(payroll_org, 2026, 10)
    run = full_cycle(services.create_run(company, 2026, 10))
    loan.refresh_from_db()
    assert loan.outstanding_principal == D("10000")
    reversal = services.reverse_run(run, "wrong attendance")
    run.refresh_from_db()
    loan.refresh_from_db()
    assert (
        run.status == "reversed"
        and reversal.status == "locked"
        and reversal.total_net == -run.total_net
    )
    assert loan.outstanding_principal == D("12000")
    assert LoanEMI.objects.filter(loan=loan, status="due").count() == 6
    assert not AttendancePeriod.objects.get(
        company=company, period_start=dt.date(2026, 10, 1)
    ).consumed_by_payroll
    again = full_cycle(services.create_run(company, 2026, 10))
    assert again.total_net == run.total_net
    with pytest.raises(Exception, match="reason"):
        services.reverse_run(again, " ")
    services.mark_paid(again, dt.date(2026, 11, 1), "UTR123")
    with pytest.raises(Exception, match="Cannot reverse"):
        services.reverse_run(again, "late")


def test_back_dated_revision_pays_arrears_once(payroll_org):
    company = payroll_org.company
    mgr = payroll_org.employees["mgr"]
    close_month(payroll_org, 2026, 9)
    full_cycle(services.create_run(company, 2026, 9))
    close_month(payroll_org, 2026, 10)
    # raise from Sep 1 (already paid): CTC 12 L -> 15 L, basic 40,000 -> 50,000
    services.assign_salary(mgr, payroll_org.structure, D("1500000"), dt.date(2026, 9, 1))
    oct_run = full_cycle(services.create_run(company, 2026, 10))
    _, ln = lines(oct_run, "mgr", payroll_org)
    assert ln["BASIC"] == D("50000")
    assert ln["BASIC*"] == D("10000") and ln["HRA*"] == D("5000")
    assert "PF_EE*" not in ln  # PF capped both before and after
    assert Arrear.objects.filter(employee=mgr, for_period_start=dt.date(2026, 9, 1)).count() == 1
    # processing the same month again (after a reversal) must not double the arrears
    services.reverse_run(oct_run, "redo")
    redo = services.process_run(services.create_run(company, 2026, 10))
    _, again = lines(redo, "mgr", payroll_org)
    assert again["BASIC*"] == D("10000")


def test_esi_coverage_stays_for_contribution_period(payroll_org):
    company = payroll_org.company
    dev = payroll_org.employees["dev1"]  # 18,000 gross: covered from October (period start)
    close_month(payroll_org, 2026, 10)
    oct_run = full_cycle(services.create_run(company, 2026, 10))
    assert lines(oct_run, "dev1", payroll_org)[1]["ESI_EE"] > 0
    services.assign_salary(
        dev, payroll_org.structure, D("360000"), dt.date(2026, 11, 1)
    )  # 30,000/month
    from apps.attendance import services as attendance
    from apps.attendance.models import AttendanceSummary

    period = attendance.get_period(company, 2026, 11)
    period.is_locked = True
    period.save()
    for e in payroll_org.employees.values():
        AttendanceSummary.objects.create(
            tenant=payroll_org.tenant,
            company=company,
            period=period,
            employee=e,
            days_in_period=30,
            employed_days=30,
            present_days=D("22"),
            weekly_offs=8,
            holidays=0,
            paid_leave_days=0,
            unpaid_leave_days=0,
            absent_days=0,
            late_marks=0,
            late_deduction_days=0,
            lop_days=0,
            paid_days=D("30"),
            ot_minutes=0,
        )
    nov = services.process_run(services.create_run(company, 2026, 11))
    _, ln = lines(nov, "dev1", payroll_org)
    # gross 28,560 (30,000 CTC less 1,440 employer PF) is above the ceiling but stays covered
    # until the contribution period ends: 0.75% = 214.20, rounded up
    assert ln["ESI_EE"] == D("215")
    assert nov.employees.get(employee=dev).input_snapshot["input"]["profile"]["esi_covered"] is True


def test_loan_emi_skipped_when_pay_too_low_and_holds_and_bank_file(payroll_org):
    company = payroll_org.company
    dev, fin = payroll_org.employees["dev1"], payroll_org.employees["fin1"]
    loan = Loan.objects.create(
        tenant=payroll_org.tenant,
        company=company,
        employee=dev,
        principal=D("90000"),
        tenure_months=3,
        status="approved",
    )
    loans.disburse(loan, dt.date(2026, 9, 1), dt.date(2026, 10, 1), D("0"))
    close_month(payroll_org, 2026, 10)
    run = services.process_run(services.create_run(company, 2026, 10))
    pe = run.employees.get(employee=dev)
    assert pe.status == "warning" and any("not recovered" in msg for msg in pe.messages)
    services.set_hold(run, fin, "pending exit clearance")
    run = services.lock_run(services.review_run(run))
    fmt = BankFileFormat.objects.get(code="generic_csv")
    bank_file, problems = outputs.generate_bank_file(run, fmt, dt.date(2026, 11, 1))
    content = bank_file.file.read().decode()
    assert fin.employee_code not in content and dev.employee_code in content
    assert bank_file.record_count == 5 and problems == []
    assert bank_file.total_amount == sum(p.net_pay for p in run.employees.filter(is_on_hold=False))
    services.release_hold(run, fin)
    released, _ = outputs.generate_bank_file(run, fmt, dt.date(2026, 11, 5), released_holds=True)
    assert released.record_count == 1 and fin.employee_code in released.file.read().decode()
    pipe = BankFileFormat.objects.get(code="neft_bulk_pipe")
    piped, _ = outputs.generate_bank_file(run, pipe, dt.date(2026, 11, 1))
    first = piped.file.read().decode().splitlines()[0]
    assert first.startswith("NEFT|") and "|01/11/2026|" in first


def test_register_workbook(payroll_org):
    close_month(payroll_org, 2026, 10)
    run = services.process_run(services.create_run(payroll_org.company, 2026, 10))
    ws = load_workbook(io.BytesIO(outputs.register_workbook(run))).active
    headers = [c.value for c in ws[1]]
    assert (
        headers[:4] == ["Code", "Name", "Paid days", "LOP days"]
        and "Basic" in headers
        and "Net pay" in headers
    )
    assert ws.max_row == 7


def test_missing_statutory_rule_fails_run_cleanly(payroll_org):
    from apps.statutory.models import PFRule

    close_month(payroll_org, 2026, 10)
    PFRule.objects.update(effective_to=dt.date(2020, 1, 1))
    run = services.process_run(services.create_run(payroll_org.company, 2026, 10))
    assert run.status == "failed" and "No PF rule" in run.error


def test_rupees_in_words():
    from apps.core.pdf import rupees_in_words

    assert rupees_in_words(D("12345678.50")) == (
        "Rupees One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight and Fifty Paise Only"
    )
    assert rupees_in_words(0) == "Rupees Zero Only"
    assert rupees_in_words(D("100000")) == "Rupees One Lakh Only"
