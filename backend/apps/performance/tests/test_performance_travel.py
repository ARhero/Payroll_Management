"""Appraisal cycle to salary revision; travel request → advance → claim → payroll; celebrations."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.core.models import ApprovalRequest
from apps.employees.models import EmployeeDocument
from apps.payroll import services as payroll
from apps.payroll.models import PayrollAdjustment, ReimbursementClaim
from conftest import client_for, grant

pytestmark = pytest.mark.django_db


def act(module, user):
    req = ApprovalRequest.objects.get(module=module, status="pending")
    res = client_for(user).post(f"/api/v1/approvals/{req.public_id}/act/", {"decision": "approve"})
    assert res.status_code == 200, res.json()


@pytest.fixture
def finance(payroll_org):
    user = get_user_model().objects.create_user("fin@alpha.test", "x", tenant=payroll_org.tenant)
    grant(user, "finance", payroll_org.company)
    return user


# ---------------------------------------------------------------------------- performance
def test_appraisal_cycle_to_salary_revision(payroll_org):
    org = payroll_org
    hr = client_for(org.employees["hr"].user)
    res = hr.post(
        "/api/v1/performance/cycles/",
        {"name": "FY 2026-27", "period_start": "2026-04-01", "period_end": "2027-03-31"},
        format="json",
    )
    cid = res.json()["public_id"]
    assert hr.post(f"/api/v1/performance/cycles/{cid}/launch/").json()["stages"] == {"goals": 6}
    dev1 = org.employees["dev1"]
    me = client_for(dev1.user)
    mine = me.get("/api/v1/performance/appraisals/").json()["results"]
    aid = mine[0]["public_id"]
    assert mine[0]["manager"]["name"] == org.employees["mgr"].full_name
    goals = [{"title": "Ship payroll", "weightage": "60"}, {"title": "Mentor", "weightage": "30"}]
    assert (
        me.post(
            f"/api/v1/performance/appraisals/{aid}/goals/",
            {"goals": goals, "submit": True},
            format="json",
        ).status_code
        == 400
    )
    goals.append({"title": "Learn", "weightage": "10"})
    assert (
        me.post(
            f"/api/v1/performance/appraisals/{aid}/goals/",
            {"goals": goals, "submit": True},
            format="json",
        ).json()["stage"]
        == "goals_submitted"
    )
    mgr = client_for(org.employees["mgr"].user)
    assert [
        a["employee"]["name"]
        for a in mgr.get("/api/v1/performance/appraisals/", {"view": "team"}).json()["results"]
    ] == [org.employees["dev1"].full_name, org.employees["dev2"].full_name]
    assert (
        me.post(
            f"/api/v1/performance/appraisals/{aid}/goals-review/", {"approve": True}, format="json"
        ).status_code
        == 400
    )
    assert (
        mgr.post(
            f"/api/v1/performance/appraisals/{aid}/goals-review/", {"approve": True}, format="json"
        ).json()["stage"]
        == "self_review"
    )

    detail = me.get(f"/api/v1/performance/appraisals/{aid}/").json()
    ids = [g["id"] for g in detail["goals"]]
    assert (
        me.post(
            f"/api/v1/performance/appraisals/{aid}/self-review/",
            {"goals": [{"id": i, "score": 4} for i in ids]},
            format="json",
        ).status_code
        == 400
    )  # not open
    hr.post(f"/api/v1/performance/cycles/{cid}/advance/", {"status": "review"}, format="json")
    res = me.post(
        f"/api/v1/performance/appraisals/{aid}/self-review/",
        {
            "goals": [{"id": i, "score": s} for i, s in zip(ids, (5, 4, 3), strict=True)],
            "summary": "Good year",
        },
        format="json",
    )
    assert res.json()["self_score"] == "4.50" and res.json()["stage"] == "manager_review"
    res = mgr.post(
        f"/api/v1/performance/appraisals/{aid}/manager-review/",
        {"goals": [{"id": i, "score": s} for i, s in zip(ids, (4, 4, 3), strict=True)]},
        format="json",
    )
    assert (
        res.json()["manager_score"] == "3.90"
        and res.json()["final_rating"] == 4
        and res.json()["stage"] == "reviewer"
    )
    assert (
        me.get(f"/api/v1/performance/appraisals/{aid}/").json()["manager_score"] is None
    )  # hidden until completed
    boss = client_for(org.employees["boss"].user)
    assert (
        boss.post(
            f"/api/v1/performance/appraisals/{aid}/reviewer-review/", {"rating": 5}, format="json"
        ).status_code
        == 400
    )  # needs a reason
    res = boss.post(
        f"/api/v1/performance/appraisals/{aid}/reviewer-review/",
        {"rating": 5, "comments": "Exceptional delivery"},
        format="json",
    )
    assert res.json()["stage"] == "completed" and res.json()["final_rating"] == 5
    assert me.get(f"/api/v1/performance/appraisals/{aid}/").json()["final_rating"] == 5

    hr.post(f"/api/v1/performance/cycles/{cid}/advance/", {"status": "calibration"}, format="json")
    hr.patch(
        f"/api/v1/performance/cycles/{cid}/",
        {
            "increment_matrix": {"5": "15", "4": "10", "3": "6"},
            "revision_effective_from": "2027-04-01",
        },
        format="json",
    )
    props = hr.get(f"/api/v1/performance/cycles/{cid}/proposals/").json()
    row = next(p for p in props if p["employee"]["employee_code"] == dev1.employee_code)
    assert row["percent"] == "15" and D(row["new_ctc"]) == D("248400")  # 2,16,000 + 15%
    assert hr.post(f"/api/v1/performance/cycles/{cid}/apply/").status_code == 400  # not closed
    hr.post(f"/api/v1/performance/cycles/{cid}/advance/", {"status": "closed"}, format="json")
    assert hr.post(f"/api/v1/performance/cycles/{cid}/apply/").json() == {"revised": 1}
    assert payroll.salary_on(dev1, dt.date(2027, 4, 1)).annual_ctc == D("248400")
    assert EmployeeDocument.objects.filter(employee=dev1, title__startswith="Increment").exists()
    assert hr.post(f"/api/v1/performance/cycles/{cid}/apply/").json() == {
        "revised": 0
    }  # idempotent
    assert me.get("/api/v1/performance/cycles/").status_code == 403


def test_normalisation(payroll_org):
    from apps.performance import services
    from apps.performance.models import Appraisal, Cycle

    org = payroll_org
    cycle = services.create_cycle(
        org.company,
        {
            "name": "N",
            "period_start": dt.date(2026, 4, 1),
            "period_end": dt.date(2027, 3, 31),
            "normalize": True,
        },
    )
    services.launch(cycle)
    for i, a in enumerate(cycle.appraisals.order_by("employee__employee_code")):
        Appraisal.objects.filter(pk=a.pk).update(
            stage="completed", manager_score=D("3") + D(i) / 10, final_rating=3
        )
    Cycle.objects.filter(pk=cycle.pk).update(
        status="calibration", distribution={"5": "20", "4": "20", "3": "40", "2": "20"}
    )
    cycle.refresh_from_db()
    result = services.calibrate(cycle)
    assert sorted(result.values()) == [2, 3, 3, 3, 4, 5]  # 6 people at 20/20/40/20
    top = cycle.appraisals.order_by("-manager_score").first()
    assert top.normalized_rating == 5


# ---------------------------------------------------------------------------- travel
def bill() -> SimpleUploadedFile:
    return SimpleUploadedFile("bill.pdf", b"%PDF-1.4 bill", content_type="application/pdf")


def test_travel_request_advance_claim_and_payroll(payroll_org, finance):
    org = payroll_org
    dev1 = org.employees["dev1"]
    me = client_for(dev1.user)
    depart = timezone.localdate() + dt.timedelta(days=5)
    res = me.post(
        "/api/v1/me/trips/",
        {
            "purpose": "Client visit",
            "from_city": "Bhubaneswar",
            "to_city": "Pune",
            "depart_on": depart.isoformat(),
            "return_on": (depart + dt.timedelta(days=2)).isoformat(),
            "mode": "air",
            "estimated_cost": "20000",
            "advance_requested": "8000",
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    tid = res.json()["public_id"]
    assert (
        me.post(
            f"/api/v1/me/trips/{tid}/expense/lines/",
            {"kind": "fare", "spent_on": depart.isoformat(), "amount": "1"},
        ).status_code
        == 400
    )
    act("travel", org.employees["mgr"].user)
    fin = client_for(finance)
    assert (
        fin.get("/api/v1/travel/trips/", {"advance_due": 1}).json()["results"][0]["public_id"]
        == tid
    )
    res = fin.post(
        f"/api/v1/travel/trips/{tid}/advance/",
        {"amount": "8000", "paid_on": timezone.localdate().isoformat(), "reference": "NEFT1"},
        format="json",
    )
    assert res.json()["advance_paid"] == "8000.00"
    for kind, amount in (("fare", "9000"), ("hotel", "6000"), ("local", "700")):
        r = me.post(
            f"/api/v1/me/trips/{tid}/expense/lines/",
            {
                "kind": kind,
                "spent_on": depart.isoformat(),
                "amount": amount,
                **({"bill": bill()} if kind != "local" else {}),
            },
        )
        assert r.status_code == 201, r.json()
    assert (
        me.post(
            f"/api/v1/me/trips/{tid}/expense/lines/",
            {
                "kind": "meals",
                "spent_on": (depart + dt.timedelta(days=30)).isoformat(),
                "amount": "100",
            },
        ).status_code
        == 400
    )  # outside the trip
    res = me.post(f"/api/v1/me/trips/{tid}/expense/submit/")
    assert res.json()["expense"]["status"] == "submitted"
    act("travel_expense", org.employees["mgr"].user)
    act("travel_expense", finance)
    res = me.get(f"/api/v1/me/trips/{tid}/").json()
    assert res["status"] == "closed" and res["expense"]["status"] == "settled"
    claim = ReimbursementClaim.objects.get(employee=dev1, category__code="TRIP")
    assert (
        claim.approved_amount == D("7700") and claim.status == "approved"
    )  # 15,700 spent - 8,000 advance


def test_unspent_advance_is_recovered(payroll_org, finance):
    org = payroll_org
    dev2 = org.employees["dev2"]
    me = client_for(dev2.user)
    depart = timezone.localdate() + dt.timedelta(days=5)
    tid = me.post(
        "/api/v1/me/trips/",
        {
            "purpose": "Audit",
            "from_city": "Pune",
            "to_city": "Mumbai",
            "depart_on": depart.isoformat(),
            "return_on": depart.isoformat(),
            "estimated_cost": "5000",
            "advance_requested": "5000",
        },
        format="json",
    ).json()["public_id"]
    act("travel", org.employees["mgr"].user)
    client_for(finance).post(
        f"/api/v1/travel/trips/{tid}/advance/",
        {"amount": "5000", "paid_on": timezone.localdate().isoformat(), "reference": "N2"},
        format="json",
    )
    me.post(
        f"/api/v1/me/trips/{tid}/expense/lines/",
        {"kind": "fare", "spent_on": depart.isoformat(), "amount": "3200", "bill": bill()},
    )
    me.post(f"/api/v1/me/trips/{tid}/expense/submit/")
    act("travel_expense", org.employees["mgr"].user)
    act("travel_expense", finance)
    adj = PayrollAdjustment.objects.get(employee=dev2, component__code="RECOVERY")
    assert adj.amount == D("1800")


# ---------------------------------------------------------------------------- celebrations
def test_celebrations_respect_privacy(org_a):
    today = timezone.localdate()
    dev1, dev2 = org_a.employees["dev1"], org_a.employees["dev2"]
    dev1.date_of_birth = (today + dt.timedelta(days=3)).replace(year=1992)
    dev1.save()
    dev2.date_of_birth = (today + dt.timedelta(days=2)).replace(year=1990)
    dev2.show_birthday = False
    dev2.save()
    data = client_for(org_a.employees["fin1"].user).get("/api/v1/celebrations/", {"days": 7}).json()
    assert [b["name"] for b in data["birthdays"]] == [dev1.full_name]
    assert "1992" not in str(data["birthdays"])
    assert isinstance(data["anniversaries"], list)
