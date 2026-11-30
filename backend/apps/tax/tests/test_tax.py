"""Tax services and API: TDS in payroll runs, declarations, proofs, projection, FBP, isolation."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.payroll import services as payroll
from apps.payroll.models import (
    PayrollAdjustment,
    PayrollLine,
    ReimbursementCategory,
)
from apps.payroll.tests.conftest import close_month
from apps.tax import services
from apps.tax.models import FBPHead, TaxComputation
from conftest import client_for, grant

pytestmark = pytest.mark.django_db

FY = 2026


@pytest.fixture
def payroll_admin(payroll_org):
    user = get_user_model().objects.create_user("tax@alpha.test", "x", tenant=payroll_org.tenant)
    grant(user, "payroll_admin", payroll_org.company)
    return user


def process(org, year, month):
    close_month(org, year, month)
    run = payroll.create_run(org.company, year, month)
    run = payroll.process_run(run)
    assert run.status == "processed", run.error
    return run


def line(run, key, org, code="TDS"):
    return (
        PayrollLine.objects.filter(
            payroll_employee__run=run, payroll_employee__employee=org.employees[key], code=code
        )
        .values_list("amount", flat=True)
        .first()
    )


def pdf(name="proof.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4 proof", content_type="application/pdf")


# ---------------------------------------------------------------------------- TDS in runs
def opening(org, key="boss", months=6, taxable="1200000", tds="0"):
    services.save_opening_balance(
        org.employees[key], FY, {"months": months, "taxable_salary": D(taxable), "tds": D(tds)}
    )


def test_tds_is_deducted_with_rule_version_and_computation(payroll_org):
    opening(payroll_org)
    run = process(payroll_org, 2026, 10)
    tds = line(run, "boss", payroll_org)
    assert tds and tds > 0
    pl = PayrollLine.objects.get(
        payroll_employee__run=run,
        code="TDS",
        payroll_employee__employee=payroll_org.employees["boss"],
    )
    assert pl.rule["table"] == "tax_regime" and pl.rule["version"] >= 1
    comp = TaxComputation.objects.get(payroll_employee=pl.payroll_employee)
    assert comp.fy_start_year == FY and comp.regime == "new"
    assert comp.monthly_tds == tds and comp.months_remaining == 6
    assert comp.rule_versions["regime"]["table"] == "tax_regime"
    assert line(run, "dev1", payroll_org) is None  # below the rebate ceiling
    # employees without an opening balance get a warning (mid-year go-live)
    mgr = pl.payroll_employee.run.employees.get(employee=payroll_org.employees["mgr"])
    assert any("opening tax balance" in m for m in mgr.messages)
    assert not any("opening" in m for m in pl.payroll_employee.messages)


def test_old_regime_declaration_changes_tds(payroll_org):
    run = process(payroll_org, 2026, 10)
    new_tds = line(run, "mgr", payroll_org) or D("0")
    services.save_declaration(
        payroll_org.employees["mgr"],
        FY,
        {"regime": "old", "items": [{"head": "C80C", "declared_amount": D("150000")}]},
        as_admin=True,
    )
    run = payroll.process_run(run)
    old_tds = line(run, "mgr", payroll_org)
    comp = TaxComputation.objects.get(
        payroll_employee__run=run, employee=payroll_org.employees["mgr"]
    )
    assert comp.regime == "old"
    codes = {x["code"]: D(x["amount"]) for x in comp.lines}
    assert codes["C80C"] + codes["PF_EE"] == D("150000")  # PF fills the 80C group first
    assert old_tds != new_tds


def test_next_month_counts_tds_already_paid_and_opening_balance(payroll_org):
    boss = payroll_org.employees["boss"]
    opening(payroll_org, months=4, taxable="800000", tds="40000")
    august = process(payroll_org, 2026, 8)
    aug_tds = line(august, "boss", payroll_org)
    payroll.lock_run(payroll.review_run(august))
    september = process(payroll_org, 2026, 9)
    comp = TaxComputation.objects.get(payroll_employee__run=september, employee=boss)
    assert comp.tds_till_date == aug_tds + D("40000")
    assert comp.months_remaining == 7
    expected = max(D("0"), comp.total_tax - comp.tds_till_date) / 7
    assert abs(comp.monthly_tds - expected) <= D("1")


def test_reversed_month_does_not_count_twice(payroll_org):
    october = process(payroll_org, 2026, 10)
    payroll.lock_run(payroll.review_run(october))
    payroll.reverse_run(october, "Wrong attendance")
    again = payroll.create_run(payroll_org.company, 2026, 10)
    again = payroll.process_run(again)
    comp = TaxComputation.objects.get(
        payroll_employee__run=again, employee=payroll_org.employees["boss"]
    )
    assert comp.tds_till_date == 0 and comp.months_remaining == 6


# ---------------------------------------------------------------------------- ESS + admin API
def test_declaration_proof_and_verification_flow(payroll_org, payroll_admin):
    emp = payroll_org.employees["dev2"]
    me = client_for(emp.user)
    admin = client_for(payroll_admin)
    res = me.get("/api/v1/me/tax/declaration/")
    assert res.status_code == 200 and res.json()["regime"] == "new"
    body = {
        "regime": "old",
        "rent_metro": True,
        "landlord_name": "R. Sahu",
        "landlord_pan": "ABCPS1234K",
        "items": [
            {"head": "HRA", "declared_amount": "180000"},
            {"head": "C80C", "declared_amount": "100000"},
            {
                "head": "C80D_PARENTS",
                "declared_amount": "30000",
                "details": {"parents_senior": True},
            },
        ],
        "submit": True,
    }
    res = me.put("/api/v1/me/tax/declaration/", body, format="json")
    assert res.status_code == 200, res.json()
    assert res.json()["status"] == "submitted"
    assert res.json()["landlord_pan"] == "ABCPS1234K"  # own data, unmasked for the owner
    bad = me.put(
        "/api/v1/me/tax/declaration/",
        {"items": [{"head": "NOPE", "declared_amount": "1"}]},
        format="json",
    )
    assert bad.status_code == 400

    # proofs closed by default
    res = me.post("/api/v1/me/tax/proofs/", {"head": "C80C", "amount": "100000", "file": pdf()})
    assert res.status_code == 400
    assert (
        admin.patch("/api/v1/tax/settings/", {"proofs_open": True}, format="json").status_code
        == 200
    )
    res = me.post("/api/v1/me/tax/proofs/", {"head": "C80C", "amount": "100000", "file": pdf()})
    assert res.status_code == 201, res.json()
    me.post("/api/v1/me/tax/proofs/", {"head": "HRA", "amount": "180000", "file": pdf()})

    rows = admin.get("/api/v1/tax/declarations/", {"fy": FY, "pending_proofs": 1}).json()["results"]
    assert [r["employee"]["employee_code"] for r in rows] == [emp.employee_code]
    assert rows[0]["pending_proofs"] == 2
    decl_id = rows[0]["public_id"]
    detail = admin.get(f"/api/v1/tax/declarations/{decl_id}/").json()
    assert detail["landlord_pan"] != "ABCPS1234K"  # masked for admins
    proofs = {i["head"]: i["proofs"][0]["public_id"] for i in detail["items"] if i["proofs"]}
    assert (
        admin.get(
            f"/api/v1/tax/declarations/{decl_id}/proof/", {"proof": proofs["C80C"]}
        ).status_code
        == 200
    )
    res = admin.post(
        f"/api/v1/tax/declarations/{decl_id}/review/",
        {"proof": proofs["C80C"], "status": "accepted", "accepted_amount": "80000"},
        format="json",
    )
    assert res.status_code == 200, res.json()
    res = admin.post(
        f"/api/v1/tax/declarations/{decl_id}/review/",
        {"proof": proofs["HRA"], "status": "rejected"},
        format="json",
    )
    assert res.status_code == 400  # a rejection needs remarks
    res = admin.post(f"/api/v1/tax/declarations/{decl_id}/verify/", format="json")
    items = {i["head"]: i for i in res.json()["items"]}
    assert res.json()["status"] == "verified"
    assert items["C80C"]["verified_amount"] == "80000.00"
    assert items["HRA"]["verified_amount"] == "0.00"  # no accepted proof
    # employees cannot change a verified declaration
    res = me.put("/api/v1/me/tax/declaration/", {"regime": "new"}, format="json")
    assert res.status_code == 400


def test_declaration_window_and_previous_employment(payroll_org, payroll_admin):
    me = client_for(payroll_org.employees["dev2"].user)
    res = me.put(
        "/api/v1/me/tax/previous-employment/",
        {"employer_name": "Old Co", "taxable_salary": "300000", "tds": "5000"},
        format="json",
    )
    assert res.status_code == 200 and res.json()["previous_employment"]["tds"] == "5000.00"
    client_for(payroll_admin).patch(
        "/api/v1/tax/settings/", {"declarations_open": False}, format="json"
    )
    assert (
        me.put("/api/v1/me/tax/declaration/", {"regime": "old"}, format="json").status_code == 400
    )
    # admins can still correct it
    decl = services.declaration_for(payroll_org.employees["dev2"], FY)
    res = client_for(payroll_admin).patch(
        f"/api/v1/tax/declarations/{decl.public_id}/", {"regime": "old"}, format="json"
    )
    assert res.status_code == 200 and res.json()["regime"] == "old"


def test_projection_and_what_if(payroll_org):
    opening(payroll_org, months=7, taxable="1400000")
    me = client_for(payroll_org.employees["boss"].user)
    res = me.get("/api/v1/me/tax/projection/")
    assert res.status_code == 200
    data = res.json()
    assert set(data["results"]) == {"old", "new"} and data["chosen"] == "new"
    base_old = D(data["results"]["old"]["total_tax"])
    res = me.post(
        "/api/v1/me/tax/projection/",
        {
            "claims": {"C80C": "150000", "C80D_SELF": "25000"},
            "rent_paid": "240000",
            "rent_metro": True,
        },
        format="json",
    )
    assert D(res.json()["results"]["old"]["total_tax"]) < base_old
    assert res.json()["results"]["new"]["total_tax"] == data["results"]["new"]["total_tax"]


def test_rules_endpoint_and_permissions(payroll_org, payroll_admin):
    dev = client_for(payroll_org.employees["dev1"].user)
    rules = dev.get("/api/v1/tax/rules/", {"fy": FY}).json()
    assert {r["code"] for r in rules["regimes"]} == {"old", "new"}
    assert rules["unverified"]["regimes"] >= 2
    for url in ("/api/v1/tax/declarations/", "/api/v1/tax/settings/", "/api/v1/tax/fbp-heads/"):
        assert dev.get(url).status_code == 403
    assert client_for(payroll_admin).get("/api/v1/tax/declarations/").status_code == 200


def test_other_tenant_cannot_see_declarations(payroll_org, org_b, payroll_admin):
    decl = services.declaration_for(payroll_org.employees["dev2"], FY)
    other = client_for(org_b.admin)
    assert other.get(f"/api/v1/tax/declarations/{decl.public_id}/").status_code == 404
    assert other.get("/api/v1/tax/declarations/").json()["results"] == []


# ---------------------------------------------------------------------------- FBP
@pytest.fixture
def fbp(payroll_org, payroll_admin, monkeypatch):
    admin = client_for(payroll_admin)
    admin.patch(
        "/api/v1/tax/settings/", {"fbp_enabled": True, "fbp_window_open": True}, format="json"
    )
    res = admin.post(
        "/api/v1/tax/fbp-heads/", {"category": "FUEL", "annual_limit": "48000"}, format="json"
    )
    assert res.status_code == 201, res.json()
    bad = admin.post(
        "/api/v1/tax/fbp-heads/", {"category": "MEDICAL", "annual_limit": "1"}, format="json"
    )
    assert bad.status_code == 400  # taxable category
    monkeypatch.setattr("apps.tax.services.today", lambda: dt.date(2026, 7, 15))
    return admin


def test_fbp_allocation_moves_pay_out_of_special_allowance(payroll_org, fbp):
    emp = payroll_org.employees["dev2"]
    me = client_for(emp.user)
    res = me.put("/api/v1/me/tax/fbp/", {"amounts": {"FUEL": "60000"}}, format="json")
    assert res.status_code == 400  # above the head's limit
    res = me.put("/api/v1/me/tax/fbp/", {"amounts": {"FUEL": "24000"}}, format="json")
    assert res.status_code == 200, res.json()
    head = res.json()["heads"][0]
    assert head["allocated"] == "24000.00" and head["effective_from"] == "2026-08-01"

    july = process(payroll_org, 2026, 7)
    august = process(payroll_org, 2026, 8)
    spl_jul = line(july, "dev2", payroll_org, "SPL")
    spl_aug = line(august, "dev2", payroll_org, "SPL")
    assert spl_jul - spl_aug == D("3000")  # 24,000 over Aug-Mar

    category = ReimbursementCategory.objects.get(company=payroll_org.company, code="FUEL")
    from apps.payroll import inputs

    with pytest.raises(Exception, match="allocation"):
        inputs.submit_claim(
            emp, emp.user, category, dt.date(2026, 8, 10), D("30000"), "Fuel", pdf()
        )
    services.settle_fbp(payroll_org.company, FY)
    adj = PayrollAdjustment.objects.get(employee=emp, component__code="FBP_TAXABLE")
    assert adj.amount == D("24000") and adj.period_start == dt.date(2027, 3, 1)
    assert services.settle_fbp(payroll_org.company, FY) == []  # idempotent


def test_fbp_closed_window_and_pool(payroll_org, fbp):
    me = client_for(payroll_org.employees["dev1"].user)  # low CTC: small special allowance
    res = me.put("/api/v1/me/tax/fbp/", {"amounts": {"FUEL": "48000"}}, format="json")
    assert res.status_code == 400
    fbp.patch("/api/v1/tax/settings/", {"fbp_window_open": False}, format="json")
    res = client_for(payroll_org.employees["dev2"].user).put(
        "/api/v1/me/tax/fbp/", {"amounts": {"FUEL": "100"}}, format="json"
    )
    assert res.status_code == 400
    assert FBPHead.objects.count() == 1
