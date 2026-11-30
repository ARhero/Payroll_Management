"""Assets (issue/return, exit clearance link, register) and policies (publish, acknowledge)."""

from __future__ import annotations

import datetime as dt

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.models import Notification
from apps.exit import services as exits
from apps.exit.models import Clearance
from conftest import client_for

pytestmark = pytest.mark.django_db


def pdf(name: str = "policy.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"%PDF-1.4 policy", content_type="application/pdf")


def test_asset_issue_return_and_exit_clearance(org_a, org_b):
    hr = client_for(org_a.employees["hr"].user)
    cats = hr.get("/api/v1/assets/categories/").json()
    laptop = next(c for c in cats if c["code"] == "LAPTOP")
    res = hr.post(
        "/api/v1/assets/",
        {
            "category": laptop["public_id"],
            "asset_tag": "LT-001",
            "name": "ThinkPad",
            "serial_no": "SN1",
            "cost": "85000",
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    asset_id = res.json()["public_id"]
    assert (
        hr.post(
            "/api/v1/assets/",
            {"category": laptop["public_id"], "asset_tag": "LT-001", "name": "Dup"},
            format="json",
        ).status_code
        == 400
    )
    dev1 = org_a.employees["dev1"]
    res = hr.post(
        f"/api/v1/assets/{asset_id}/issue/",
        {"employee": str(dev1.public_id), "issued_on": "2026-04-02"},
        format="json",
    )
    assert (
        res.status_code == 200
        and res.json()["status"] == "assigned"
        and res.json()["holder"]["employee"]["employee_code"] == dev1.employee_code
    )
    assert (
        hr.post(
            f"/api/v1/assets/{asset_id}/issue/",
            {"employee": str(dev1.public_id), "issued_on": "2026-04-03"},
            format="json",
        ).status_code
        == 400
    )
    mine = client_for(dev1.user).get("/api/v1/me/assets/").json()
    assert [m["asset_tag"] for m in mine] == ["LT-001"]

    # an approved exit gets a clearance row for the laptop; returning it clears that row
    req = exits.submit(
        dev1,
        {
            "exit_type": "termination",
            "resignation_date": dt.date(2026, 11, 1),
            "requested_last_day": dt.date(2026, 11, 15),
        },
        org_a.admin,
        by_hr=True,
    )
    row = Clearance.objects.get(exit_request=req, title__startswith="Return LT-001")
    assert row.status == "pending" and row.owner == "it"
    res = hr.post(
        f"/api/v1/assets/{asset_id}/return/",
        {
            "returned_on": "2026-11-10",
            "condition": "damaged",
            "recovery_amount": "2500",
            "remarks": "Cracked screen",
        },
        format="json",
    )
    assert res.status_code == 200 and res.json()["status"] == "in_repair"
    row.refresh_from_db()
    assert row.status == "cleared" and row.recovery_amount == 2500
    assert len(res.json()["history"]) == 1
    reg = hr.get("/api/v1/assets/register/")
    assert reg.status_code == 200 and reg["Content-Type"].startswith("application/vnd.openxml")

    assert client_for(dev1.user).get("/api/v1/assets/").status_code == 403
    assert client_for(org_b.admin).get(f"/api/v1/assets/{asset_id}/").status_code == 404


def test_policy_publish_acknowledge_and_report(org_a, org_b):
    hr = client_for(org_a.employees["hr"].user)
    res = hr.post(
        "/api/v1/policies/", {"title": "Code of conduct", "category": "Conduct"}, format="json"
    )
    assert res.status_code == 201
    pid = res.json()["public_id"]
    bad = hr.post(
        f"/api/v1/policies/{pid}/publish/",
        {"effective_from": "2026-11-01", "file": SimpleUploadedFile("x.pdf", b"nope")},
    )
    assert bad.status_code == 400
    res = hr.post(
        f"/api/v1/policies/{pid}/publish/",
        {"effective_from": "2026-11-01", "summary": "Be kind.", "file": pdf()},
    )
    assert res.status_code == 201, res.json()
    dev1 = org_a.employees["dev1"]
    assert Notification.objects.filter(user=dev1.user, template_code="policy.published").exists()
    me = client_for(dev1.user)
    rows = me.get("/api/v1/me/policies/").json()
    assert rows[0]["acknowledged"] is False
    v1 = rows[0]["version"]["public_id"]
    assert me.get(f"/api/v1/me/policies/{v1}/file/").status_code == 200
    assert me.post(f"/api/v1/me/policies/{v1}/acknowledge/").status_code == 200
    assert me.get("/api/v1/me/policies/").json()[0]["acknowledged"] is True
    report = hr.get(f"/api/v1/policies/{pid}/report/").json()
    assert report["acknowledged"] == 1 and report["total"] == 6 and len(report["pending"]) == 5

    # a new version needs a fresh acknowledgement; the old one can no longer be acknowledged
    hr.post(
        f"/api/v1/policies/{pid}/publish/", {"effective_from": "2026-12-01", "summary": "Updated."}
    )
    rows = me.get("/api/v1/me/policies/").json()
    assert rows[0]["version"]["version"] == 2 and rows[0]["acknowledged"] is False
    mgr = client_for(org_a.employees["mgr"].user)
    assert mgr.post(f"/api/v1/me/policies/{v1}/acknowledge/").status_code == 400
    assert me.post("/api/v1/policies/", {"title": "x"}, format="json").status_code == 403
    assert client_for(org_b.admin).get(f"/api/v1/me/policies/{v1}/file/").status_code == 404
    assert client_for(org_b.admin).get("/api/v1/policies/").json()["results"] == []
