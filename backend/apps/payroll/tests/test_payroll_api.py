import datetime as dt
from decimal import Decimal as D

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.models import ApprovalRequest
from apps.payroll.models import Loan, LoanEMI, PayrollRun, ReimbursementClaim
from conftest import client_for, grant

from .conftest import close_month

pytestmark = pytest.mark.django_db


@pytest.fixture
def finance(payroll_org):
    user = get_user_model().objects.create_user(
        "finance@alpha.test", "x", tenant=payroll_org.tenant
    )
    grant(user, "finance", payroll_org.company)
    return user


@pytest.fixture
def payroll_admin(payroll_org):
    user = get_user_model().objects.create_user(
        "payroll@alpha.test", "x", tenant=payroll_org.tenant
    )
    grant(user, "payroll_admin", payroll_org.company)
    return user


def approve_all(module, *users):
    for user in users:
        req = ApprovalRequest.objects.get(module=module, status="pending")
        res = client_for(user).post(
            f"/api/v1/approvals/{req.public_id}/act/", {"decision": "approve"}
        )
        assert res.status_code == 200, res.json()


def test_permissions_on_payroll_endpoints(payroll_org, finance):
    dev = client_for(payroll_org.employees["dev1"].user)
    for url in (
        "/api/v1/payroll/runs/",
        "/api/v1/payroll/components/",
        "/api/v1/payroll/settings/",
    ):
        assert dev.get(url).status_code == 403
    fin = client_for(finance)
    assert fin.get("/api/v1/payroll/runs/").status_code == 200
    assert fin.post("/api/v1/payroll/runs/", {"month": "2026-10"}, format="json").status_code == 403
    assert (
        fin.post(
            "/api/v1/payroll/components/",
            {"code": "X", "name": "X", "kind": "earning"},
            format="json",
        ).status_code
        == 403
    )


def test_structure_with_formula_and_preview(payroll_org, payroll_admin):
    client = client_for(payroll_admin)
    comps = {c["code"] for c in client.get("/api/v1/payroll/components/").json()}
    assert {"BASIC", "HRA", "SPL", "PF_EE"} <= comps
    bad = client.post(
        "/api/v1/payroll/structures/",
        {
            "name": "Bad",
            "components": [
                {"component": "BASIC", "calc_type": "formula", "formula": "__import__('os')"}
            ],
        },
        format="json",
    )
    assert bad.status_code == 400
    res = client.post(
        "/api/v1/payroll/structures/",
        {
            "name": "Sales",
            "components": [
                {"component": "BASIC", "calc_type": "percent_of_ctc", "value": "50"},
                {"component": "HRA", "calc_type": "formula", "formula": "min(BASIC * 0.4, 20000)"},
                {"component": "SPL", "calc_type": "balancing"},
            ],
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    preview = client.post(
        f"/api/v1/payroll/structures/{res.json()['public_id']}/preview/",
        {"annual_ctc": "1200000"},
        format="json",
    ).json()
    lines = {x["code"]: D(x["monthly"]) for x in preview["lines"]}
    assert lines["BASIC"] == D("50000") and lines["HRA"] == D("20000")
    assert sum(lines.values()) + sum(D(e["monthly"]) for e in preview["employer"]) == D("100000")
    system = next(
        c for c in client.get("/api/v1/payroll/components/").json() if c["code"] == "PF_EE"
    )
    assert (
        client.patch(
            f"/api/v1/payroll/components/{system['public_id']}/", {"name": "x"}, format="json"
        ).status_code
        == 400
    )


def test_assign_salary_and_ess_view(payroll_org, payroll_admin):
    dev = payroll_org.employees["dev2"]
    client = client_for(payroll_admin)
    res = client.post(
        "/api/v1/payroll/salaries/",
        {
            "employee": str(dev.public_id),
            "structure": str(payroll_org.structure.public_id),
            "annual_ctc": "720000",
            "effective_from": "2026-11-01",
            "reason": "revision",
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    history = client.get("/api/v1/payroll/salaries/", {"employee": str(dev.public_id)}).json()
    assert [h["annual_ctc"] for h in history] == ["720000.00", "600000.00"]
    mine = client_for(dev.user).get("/api/v1/me/salary/").json()
    assert mine["current"]["annual_ctc"] == "720000.00"
    assert any(e["code"] == "PF_ER" for e in mine["employer"])
    assert (
        client_for(dev.user)
        .get("/api/v1/payroll/salaries/", {"employee": str(dev.public_id)})
        .status_code
        == 403
    )


def test_run_lifecycle_through_api(
    payroll_org, payroll_admin, finance, django_capture_on_commit_callbacks
):
    close_month(payroll_org, 2026, 10)
    client = client_for(payroll_admin)
    run = client.post("/api/v1/payroll/runs/", {"month": "2026-10"}, format="json").json()
    url = f"/api/v1/payroll/runs/{run['public_id']}"
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(f"{url}/process/").status_code == 202
    detail = client.get(f"{url}/").json()
    assert detail["status"] == "processed" and detail["processed_employees"] == 6
    rows = client.get(f"{url}/employees/").json()["results"]
    assert len(rows) == 6
    dev = payroll_org.employees["dev1"]
    one = client.get(f"{url}/employee/", {"employee": str(dev.public_id)}).json()
    assert any(ln["code"] == "ESI_EE" and ln["rule"]["table"] == "esi" for ln in one["lines"])
    draft = client.get(f"{url}/payslip/", {"employee": str(dev.public_id)})
    assert draft.status_code == 200 and b"Payslip" in draft.content  # preview before lock
    hold = client.post(
        f"{url}/hold/",
        {"employee": str(payroll_org.employees["fin1"].public_id), "reason": "exit"},
        format="json",
    )
    assert hold.json()["is_on_hold"] is True
    assert client.post(f"{url}/lock/").status_code == 400  # must be reviewed first
    assert client_for(finance).post(f"{url}/review/").status_code == 200
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(f"{url}/lock/").json()["status"] == "locked"
    assert client.post(f"{url}/process/").status_code == 400
    bank = client_for(finance).post(
        f"{url}/bank-files/", {"format": "generic_csv", "payment_date": "2026-11-01"}, format="json"
    )
    assert bank.status_code == 201 and bank.json()["record_count"] == 5
    reg = client_for(finance).get(f"{url}/register/")
    assert reg.status_code == 200 and reg["Content-Type"].startswith("application/vnd.openxml")
    assert (
        client_for(finance)
        .post(f"{url}/pay/", {"paid_on": "2026-11-01", "reference": "UTR1"}, format="json")
        .json()["status"]
        == "paid"
    )
    # ESS payslips: own only
    mine = client_for(dev.user).get("/api/v1/me/payslips/").json()
    assert len(mine) == 1 and mine[0]["available"]
    assert client_for(dev.user).get(f"/api/v1/me/payslips/{mine[0]['public_id']}/").json()["url"]
    other = client_for(payroll_org.employees["dev2"].user)
    assert other.get(f"/api/v1/me/payslips/{mine[0]['public_id']}/").status_code == 404


def test_other_tenant_cannot_see_runs(payroll_org, org_b, payroll_admin):
    close_month(payroll_org, 2026, 10)
    run = (
        client_for(payroll_admin)
        .post("/api/v1/payroll/runs/", {"month": "2026-10"}, format="json")
        .json()
    )
    assert (
        client_for(org_b.admin).get(f"/api/v1/payroll/runs/{run['public_id']}/").status_code == 404
    )
    assert client_for(org_b.admin).get("/api/v1/payroll/runs/").json()["results"] == []


def test_reimbursement_claim_flow_into_payroll(payroll_org, finance, payroll_admin):
    dev, mgr = payroll_org.employees["dev2"], payroll_org.employees["mgr"]
    client = client_for(dev.user)
    cats = {c["code"]: c for c in client.get("/api/v1/me/reimbursements/categories/").json()}
    no_bill = client.post(
        "/api/v1/me/reimbursements/",
        {"category": "FUEL", "bill_date": "2026-10-10", "amount": "800"},
        format="multipart",
    )
    assert no_bill.status_code == 400
    bill = SimpleUploadedFile("fuel.pdf", b"%PDF-1.4 bill", content_type="application/pdf")
    res = client.post(
        "/api/v1/me/reimbursements/",
        {
            "category": "FUEL",
            "bill_date": "2026-10-10",
            "amount": "800",
            "description": "client visit",
            "bill": bill,
        },
        format="multipart",
    )
    assert res.status_code == 201, res.json()
    assert cats["FUEL"]["is_taxable"] is False
    approve_all("reimbursement", mgr.user, finance)
    claim = ReimbursementClaim.objects.get()
    assert claim.status == "approved"
    assert (
        client_for(finance).get("/api/v1/payroll/reimbursements/").json()["results"][0]["status"]
        == "approved"
    )
    close_month(payroll_org, 2026, 10)
    from apps.payroll import services

    run = services.process_run(services.create_run(payroll_org.company, 2026, 10))
    run = services.lock_run(services.review_run(run))
    claim.refresh_from_db()
    assert claim.status == "paid"
    line = run.employees.get(employee=dev).lines.get(code="REIMB")
    assert line.amount == D("800") and "Fuel" in line.name


def test_loan_apply_approve_disburse_and_recover(payroll_org, finance, payroll_admin):
    dev, mgr = payroll_org.employees["dev2"], payroll_org.employees["mgr"]
    client = client_for(dev.user)
    res = client.post(
        "/api/v1/me/loans/",
        {"loan_type": "loan", "principal": "60000", "tenure_months": 6, "purpose": "medical"},
        format="json",
    )
    assert res.status_code == 201, res.json()
    assert (
        client.post(
            "/api/v1/me/loans/",
            {"loan_type": "loan", "principal": "1000", "tenure_months": 2},
            format="json",
        ).status_code
        == 400
    )
    approve_all("loan", mgr.user, finance)
    loan = Loan.objects.get()
    assert loan.status == "approved"
    admin = client_for(payroll_admin)
    out = admin.post(
        f"/api/v1/payroll/loans/{loan.public_id}/disburse/",
        {"disbursed_on": "2026-09-25", "first_emi_month": "2026-10", "interest_rate": "10"},
        format="json",
    )
    assert out.status_code == 200, out.json()
    assert len(out.json()["schedule"]) == 6 and out.json()["emi_amount"] == "10294.00"
    close_month(payroll_org, 2026, 10)
    from apps.payroll import services

    run = services.lock_run(
        services.review_run(
            services.process_run(services.create_run(payroll_org.company, 2026, 10))
        )
    )
    assert run.employees.get(employee=dev).lines.get(code="LOAN").amount == D("10294")
    loan.refresh_from_db()
    assert (
        loan.outstanding_principal
        == D("60000") - LoanEMI.objects.get(loan=loan, status="deducted").principal_part
    )
    pre = admin.post(
        f"/api/v1/payroll/loans/{loan.public_id}/prepay/",
        {"amount": "20000", "paid_on": "2026-11-10"},
        format="json",
    )
    assert (
        pre.status_code == 200
        and len([r for r in pre.json()["schedule"] if r["status"] == "due"]) < 5
    )
    fc = admin.post(f"/api/v1/payroll/loans/{loan.public_id}/foreclose/")
    due = [r for r in fc.json()["schedule"] if r["status"] == "due"]
    assert len(due) == 1 and D(due[0]["amount"]) == D(fc.json()["outstanding_principal"])
    mine = client.get("/api/v1/me/loans/").json()["results"]
    assert mine[0]["schedule"]


def test_adjustments_overtime_and_settings_api(payroll_org, payroll_admin):
    client = client_for(payroll_admin)
    dev = payroll_org.employees["dev2"]
    adj = client.post(
        "/api/v1/payroll/adjustments/",
        {
            "employee": str(dev.public_id),
            "month": "2026-10",
            "component": "INCENTIVE",
            "amount": "2500",
            "remarks": "Diwali",
        },
        format="json",
    )
    assert adj.status_code == 201, adj.json()
    sys_adj = client.post(
        "/api/v1/payroll/adjustments/",
        {
            "employee": str(dev.public_id),
            "month": "2026-10",
            "component": "PF_EE",
            "amount": "1",
            "remarks": "x",
        },
        format="json",
    )
    assert sys_adj.status_code == 400
    ot = client.post(
        "/api/v1/payroll/overtime/",
        {"employee": str(dev.public_id), "month": "2026-10", "hours": "6", "remarks": "audit"},
        format="json",
    )
    assert ot.status_code == 201
    assert (
        client.patch(
            "/api/v1/payroll/settings/",
            {"proration": "fixed", "debit_account_number": "123456789"},
            format="json",
        ).json()["debit_account_masked"]
        == "XXXXX6789"
    )
    rules = client.get("/api/v1/payroll/statutory-rules/").json()
    assert rules["unverified"]["pf"] == 1 and rules["pf"][0]["wage_ceiling"] == "15000.00"
    assert {r["state"] for r in rules["pt"]} >= {"MH", "KA", "OD", "WB", "TN"}
    assert (
        client.delete(f"/api/v1/payroll/adjustments/{adj.json()['public_id']}/").status_code == 204
    )


def test_run_listed_as_failed_when_rule_missing_then_retried(payroll_org, payroll_admin):
    from apps.statutory.models import ESIRule

    close_month(payroll_org, 2026, 10)
    ESIRule.objects.update(effective_from=dt.date(2030, 1, 1))
    from apps.payroll import services

    run = services.process_run(services.create_run(payroll_org.company, 2026, 10))
    assert run.status == "failed" and "ESI" in run.error
    ESIRule.objects.update(effective_from=dt.date(2019, 7, 1))
    assert services.process_run(run).status == "processed"
    assert PayrollRun.objects.count() == 1
