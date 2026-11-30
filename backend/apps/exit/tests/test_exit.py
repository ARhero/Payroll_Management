"""Transfers, resignation and approval, clearance, full & final settlement end to end."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest
from django.utils import timezone

from apps.core.models import ApprovalRequest
from apps.employees.models import EmployeeDocument, JobHistory
from apps.exit import services as exit_services
from apps.leave.models import LeaveBalance, LeaveLedger, LeaveType
from apps.leave.services import leave_year_of
from apps.payroll import loans
from apps.payroll import services as payroll
from apps.payroll.models import Loan, ReimbursementCategory, ReimbursementClaim
from apps.payroll.tests.conftest import close_month
from apps.tax import services as tax
from conftest import client_for

pytestmark = pytest.mark.django_db


def act(module, user, decision="approve"):
    req = ApprovalRequest.objects.get(module=module, status="pending")
    res = client_for(user).post(
        f"/api/v1/approvals/{req.public_id}/act/", {"decision": decision, "comment": "ok"}
    )
    assert res.status_code == 200, res.json()


def lock(org, year, month):
    close_month(org, year, month)
    run = payroll.process_run(payroll.create_run(org.company, year, month))
    assert run.status == "processed", run.error
    return payroll.lock_run(payroll.review_run(run))


# ---------------------------------------------------------------------------- transfers
def test_transfer_approved_changes_job_and_issues_letter(payroll_org):
    org = payroll_org
    admin = client_for(org.admin)
    dev1 = org.employees["dev1"]
    body = {
        "employee": str(dev1.public_id),
        "to_branch": str(org.branch2.public_id),
        "effective_from": timezone.localdate().isoformat(),
        "reason": "Pune project",
    }
    res = admin.post("/api/v1/transfers/", body, format="json")
    assert res.status_code == 201, res.json()
    assert admin.post("/api/v1/transfers/", body, format="json").status_code == 400  # one at a time
    act("transfer", org.employees["mgr"].user)
    act("transfer", org.employees["hr"].user)
    dev1.refresh_from_db()
    assert dev1.branch == org.branch2
    row = JobHistory.objects.filter(employee=dev1).order_by("-effective_from").first()
    assert row.event == "transfer" and row.branch == org.branch2
    assert admin.get("/api/v1/transfers/").json()["results"][0]["status"] == "approved"
    assert EmployeeDocument.objects.filter(employee=dev1, title__startswith="Transfer").exists()
    same = {
        **body,
        "to_branch": str(org.branch2.public_id),
        "effective_from": (timezone.localdate() + dt.timedelta(days=5)).isoformat(),
    }
    assert (
        admin.post("/api/v1/transfers/", same, format="json").status_code == 400
    )  # nothing changes


def test_transfer_rejected_and_permissions(payroll_org, org_b):
    org = payroll_org
    dev2 = org.employees["dev2"]
    res = client_for(org.admin).post(
        "/api/v1/transfers/",
        {
            "employee": str(dev2.public_id),
            "to_branch": str(org.branch.public_id),
            "effective_from": timezone.localdate().isoformat(),
            "reason": "Back home",
        },
        format="json",
    )
    assert res.status_code == 201
    act("transfer", org.employees["mgr"].user, "reject")
    dev2.refresh_from_db()
    assert dev2.branch == org.branch2
    assert client_for(dev2.user).post("/api/v1/transfers/", {}, format="json").status_code == 403
    assert client_for(org_b.admin).get("/api/v1/transfers/").json()["results"] == []


# ---------------------------------------------------------------------------- exit + F&F
@pytest.fixture
def leaver(payroll_org):
    """fin1 resigns on 1 Oct with a 20 Oct last day (30 days' notice: 10 short)."""
    org = payroll_org
    fin1 = org.employees["fin1"]
    el = LeaveType.objects.create(
        tenant_id=org.tenant.pk, company=org.company, code="EL", name="Earned", is_encashable=True
    )
    LeaveBalance.objects.create(
        tenant_id=org.tenant.pk,
        company=org.company,
        employee=fin1,
        leave_type=el,
        leave_year=leave_year_of(org.company, dt.date(2026, 10, 20)),
        opening=D("12"),
    )
    loan = Loan.objects.create(
        tenant_id=org.tenant.pk,
        company=org.company,
        employee=fin1,
        loan_type="loan",
        principal=D("20000"),
        tenure_months=10,
        purpose="Test",
        status="approved",
    )
    loans.disburse(loan, dt.date(2026, 9, 25), dt.date(2026, 12, 1), D("0"))
    fuel = ReimbursementCategory.objects.get(company=org.company, code="FUEL")
    ReimbursementClaim.objects.create(
        tenant_id=org.tenant.pk,
        company=org.company,
        employee=fin1,
        category=fuel,
        bill_date=dt.date(2026, 10, 5),
        amount=D("1500"),
        approved_amount=D("1500"),
        status="approved",
        description="Fuel",
    )
    me = client_for(fin1.user)
    assert me.get("/api/v1/me/exit/").json()["notice_days"] == 30
    # resigned on 1 Oct (the ESS endpoint always uses today's date)
    exit_services.submit(
        fin1,
        {
            "resignation_date": dt.date(2026, 10, 1),
            "requested_last_day": dt.date(2026, 10, 20),
            "reason": "Higher studies",
        },
        fin1.user,
    )
    assert me.post("/api/v1/me/exit/", {"reason": "again"}, format="json").status_code == 400
    act("exit", org.employees["boss"].user)
    act("exit", org.employees["hr"].user)
    return fin1


def test_resignation_clearance_and_settlement(payroll_org, leaver):
    org = payroll_org
    fin1 = leaver
    fin1.refresh_from_db()
    assert fin1.status == "notice" and fin1.date_of_leaving == dt.date(2026, 10, 20)
    hr = client_for(org.employees["hr"].user)
    exit_id = hr.get("/api/v1/exits/").json()["results"][0]["public_id"]
    detail = hr.get(f"/api/v1/exits/{exit_id}/").json()
    assert detail["status"] == "approved" and len(detail["clearances"]) == 5
    # the manager can see the team's exit but not compute settlements
    boss = client_for(org.employees["boss"].user)
    assert boss.get(f"/api/v1/exits/{exit_id}/").status_code == 200
    assert boss.post(f"/api/v1/exits/{exit_id}/compute/", {}, format="json").status_code == 403

    res = hr.post(
        f"/api/v1/exits/{exit_id}/compute/",
        {
            "manual": [
                {"label": "Pending incentive", "kind": "earning", "amount": "2000", "taxable": True}
            ]
        },
        format="json",
    )
    assert res.status_code == 200, res.json()
    s = res.json()["settlement"]
    lines = {ln["code"]: D(ln["amount"]) for ln in s["lines"]}
    salary = payroll.salary_on(fin1, dt.date(2026, 10, 20))
    gross = sum(
        (
            ln.monthly_amount
            for ln in salary.lines.select_related("component")
            if ln.component.kind == "earning"
        ),
        D("0"),
    )
    basic = next(
        ln.monthly_amount
        for ln in salary.lines.select_related("component")
        if ln.component.code == "BASIC"
    )
    assert lines["NOTICE_RECOVERY"] == (gross / 30 * 10).quantize(D("1"))
    assert lines["LEAVE_ENCASH"] == (basic / 30 * 12).quantize(D("1"))
    assert (
        lines["LOAN"] == D("20000")
        and lines["REIMBURSEMENT"] == D("1500")
        and lines["MANUAL1"] == D("2000")
    )
    assert "GRATUITY" not in lines  # 2.5 years of service
    assert s["rule_versions"]["gratuity"]["table"] == "gratuity_rule"
    assert s["rule_versions"]["tax"]["regime"]["table"] == "tax_regime"
    assert any("Clearance" in w for w in s["warnings"])

    # approval needs clearance and the last month's payroll
    assert hr.post(f"/api/v1/exits/{exit_id}/settlement/approve/", format="json").status_code == 400
    items = hr.get(f"/api/v1/exits/{exit_id}/").json()["clearances"]
    for i, item in enumerate(items):
        hr.post(
            f"/api/v1/exits/{exit_id}/clearance/",
            {"id": item["id"], "status": "cleared", "recovery_amount": "3000" if i == 1 else "0"},
            format="json",
        )
    res = hr.post(f"/api/v1/exits/{exit_id}/settlement/approve/", format="json")
    assert res.status_code == 400 and "Lock payroll" in str(res.json())
    lock(org, 2026, 10)
    res = hr.post(f"/api/v1/exits/{exit_id}/settlement/approve/", format="json")
    assert res.status_code == 200, res.json()
    s = res.json()["settlement"]
    assert s["status"] == "approved" and "CLEARANCE" in {ln["code"] for ln in s["lines"]}
    assert "MANUAL1" in {ln["code"] for ln in s["lines"]}  # manual items survive recomputation
    net = D(s["net_payable"])
    assert net == D(s["gross_earnings"]) - D(s["total_deductions"])

    res = hr.post(
        f"/api/v1/exits/{exit_id}/settlement/pay/",
        {"paid_on": "2026-11-05", "payment_reference": "UTR123"},
        format="json",
    )
    assert res.status_code == 200, res.json()
    assert res.json()["status"] == "completed" and set(res.json()["settlement"]["letters"]) == {
        "fnf",
        "experience",
        "relieving",
    }
    fin1.refresh_from_db()
    fin1.user.refresh_from_db()
    assert fin1.status == "separated" and not fin1.user.is_active
    assert JobHistory.objects.get(
        employee=fin1, effective_to__isnull=False
    ).effective_to == dt.date(2026, 10, 20)
    assert Loan.objects.get(employee=fin1).status == "closed"
    assert ReimbursementClaim.objects.get(employee=fin1).status == "paid"
    assert LeaveLedger.objects.filter(balance__employee=fin1, kind="encashed").exists()
    assert EmployeeDocument.objects.filter(employee=fin1, doc_type="experience").exists()


def test_withdraw_and_termination(payroll_org):
    org = payroll_org
    dev2 = org.employees["dev2"]
    me = client_for(dev2.user)
    me.post("/api/v1/me/exit/", {"reason": "Moving"}, format="json")
    assert me.post("/api/v1/me/exit/withdraw/", format="json").json()["status"] == "withdrawn"
    assert ApprovalRequest.objects.get(module="exit").status == "cancelled"
    assert (
        me.post(
            "/api/v1/me/exit/", {"reason": "x", "exit_type": "termination"}, format="json"
        ).status_code
        == 201
    )  # type ignored: resignation
    hr = client_for(org.employees["hr"].user)
    dev1 = org.employees["dev1"]
    res = hr.post(
        "/api/v1/exits/",
        {
            "employee": str(dev1.public_id),
            "exit_type": "termination",
            "resignation_date": "2026-11-01",
            "requested_last_day": "2026-11-01",
            "reason": "Misconduct",
        },
        format="json",
    )
    assert res.status_code == 201 and res.json()["status"] == "approved"
    res = hr.post(f"/api/v1/exits/{res.json()['public_id']}/compute/", {}, format="json")
    codes = {ln["code"] for ln in res.json()["settlement"]["lines"]}
    assert "NOTICE_RECOVERY" not in codes  # not recovered on termination


def test_final_tds_for_high_earner(payroll_org):
    org = payroll_org
    boss = org.employees["boss"]
    tax.save_opening_balance(boss, 2026, {"months": 6, "taxable_salary": D("1200000")})
    result = tax.final_tax(
        boss, dt.date(2026, 10, 31), D("500000"), {"LEAVE_ENCASH_EXEMPT": D("300000")}
    )
    assert result.total_tax > 0 and result.balance_tax == result.total_tax  # nothing deducted yet
    codes = {ln.code: ln.amount for ln in result.lines}
    assert codes["LEAVE_ENCASH_EXEMPT"] == D("300000")


def test_exit_settings_and_isolation(payroll_org, org_b):
    hr = client_for(payroll_org.employees["hr"].user)
    res = hr.patch(
        "/api/v1/exit/settings/",
        {"notice_days_by_grade": {}, "clearance_items": [{"title": "Return badge", "owner": "it"}]},
        format="json",
    )
    assert res.status_code == 200 and res.json()["clearance_items"][0]["title"] == "Return badge"
    assert (
        hr.patch("/api/v1/exit/settings/", {"clearance_items": "x"}, format="json").status_code
        == 400
    )
    assert (
        client_for(payroll_org.employees["dev1"].user).get("/api/v1/exits/").json()["results"] == []
    )
    assert client_for(org_b.admin).get("/api/v1/exits/").json()["results"] == []
