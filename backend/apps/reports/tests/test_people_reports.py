"""Attendance muster, leave register, asset register and mandatory training reports."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.assets import services as assets
from apps.assets.models import Asset, AssetCategory
from apps.attendance.models import AttendanceDay
from apps.leave.models import LeaveBalance, LeaveType
from apps.training import services as training
from apps.training.models import Program, Session
from conftest import client_for, grant

pytestmark = pytest.mark.django_db


def run(client, code, filters=None):
    res = client.post(f"/api/v1/reports/{code}/run/", {"filters": filters or {}}, format="json")
    assert res.status_code == 200, res.json()
    return res.json()


def test_attendance_muster_days_and_totals(org_a):
    dev1 = org_a.employees["dev1"]
    statuses = {1: ("P", "1", "0", "0"), 2: ("HD", "0.5", "0.5", "0"), 3: ("A", "0", "0", "0")}
    statuses |= {4: ("WO", "1", "0", "0"), 5: ("L", "1", "0", "1"), 6: ("LOP", "0", "1", "0")}
    for day, (status, paid, lop, leave) in statuses.items():
        AttendanceDay.objects.create(
            tenant_id=org_a.tenant.pk,
            company=org_a.company,
            employee=dev1,
            work_date=dt.date(2026, 2, day),
            status=status,
            paid_days=Decimal(paid),
            lop_days=Decimal(lop),
            leave_days=Decimal(leave),
        )
    body = run(client_for(org_a.employees["hr"].user), "attendance_muster", {"month": "2026-02"})
    keys = [c["key"] for c in body["columns"]]
    assert "d28" in keys and "d29" not in keys  # February 2026 has 28 days
    row = body["rows"][0]
    assert row["d01"] == "P" and row["d02"] == "HD" and row["d06"] == "LOP"
    assert (row["present"], row["half_days"], row["absent"], row["weekly_offs"]) == (1, 1, 1, 1)
    assert [Decimal(row[k]) for k in ("paid_days", "lop_days", "leave_days")] == [
        Decimal("3.5"),
        Decimal("1.5"),
        Decimal("1"),
    ]
    assert any("LOP" in n for n in body["notes"])


def test_leave_register_closing(org_a):
    lt = LeaveType.objects.create(
        tenant_id=org_a.tenant.pk, company=org_a.company, code="EL", name="Earned leave"
    )
    LeaveBalance.objects.create(
        tenant_id=org_a.tenant.pk,
        company=org_a.company,
        employee=org_a.employees["dev1"],
        leave_type=lt,
        leave_year=2026,
        opening=Decimal("5"),
        accrued=Decimal("7.5"),
        availed=Decimal("3"),
        lapsed=Decimal("1"),
    )
    body = run(client_for(org_a.employees["hr"].user), "leave_register", {"year": "2026"})
    assert Decimal(body["rows"][0]["closing"]) == Decimal("8.5")
    assert (
        run(client_for(org_a.employees["hr"].user), "leave_register", {"year": "2025"})[
            "total_rows"
        ]
        == 0
    )


def test_asset_register_scope(org_a):
    assets.ensure_categories(org_a.company)
    cat = AssetCategory.objects.filter(company=org_a.company).first()
    a1 = Asset.objects.create(
        tenant_id=org_a.tenant.pk,
        company=org_a.company,
        category=cat,
        asset_tag="L1",
        name="Laptop",
        cost=Decimal("60000"),
    )
    Asset.objects.create(
        tenant_id=org_a.tenant.pk, company=org_a.company, category=cat, asset_tag="L2", name="Spare"
    )
    assets.issue(a1, org_a.employees["dev1"], issued_on=dt.date(2026, 1, 5), user=None)
    hr = client_for(org_a.employees["hr"].user)
    body = run(hr, "asset_register")
    assert [r["asset_tag"] for r in body["rows"]] == ["L1", "L2"]
    assert body["rows"][0]["holder"] == "Devi Test" and body["totals"]["cost"] == "60000.00"
    assert [r["asset_tag"] for r in run(hr, "asset_register", {"status": "in_stock"})["rows"]] == [
        "L2"
    ]
    mgr = org_a.employees["mgr"]
    grant(mgr.user, "reporting_manager", org_a.company, scope="team")
    rows = run(client_for(mgr.user), "asset_register")["rows"]
    assert [r["asset_tag"] for r in rows] == ["L1"]  # team member's asset, not the spare


def test_mandatory_training(org_a):
    prog = Program.objects.create(
        tenant_id=org_a.tenant.pk, company=org_a.company, title="POSH", is_mandatory=True
    )
    now = timezone.now()
    s = Session.objects.create(
        tenant_id=org_a.tenant.pk,
        company=org_a.company,
        program=prog,
        starts_at=now + dt.timedelta(hours=1),
        ends_at=now + dt.timedelta(hours=2),
        capacity=10,
    )
    for key in ("dev1", "dev2"):
        training.enroll(s, org_a.employees[key], None, nominated=True)
    Session.objects.filter(pk=s.pk).update(
        starts_at=now - dt.timedelta(days=1), ends_at=now - dt.timedelta(days=1, hours=-1)
    )
    s.refresh_from_db()
    training.mark_attendance(s, {org_a.employees["dev1"].pk})
    hr = client_for(org_a.employees["hr"].user)
    pending = run(hr, "mandatory_training")
    names = {r["name"]: r["status"] for r in pending["rows"]}
    assert "Devi Test" not in names and names["Dinesh Test"] == "not enrolled"  # marked absent
    assert len(pending["rows"]) == 5
    everyone = run(hr, "mandatory_training", {"show": "all"})
    assert {r["name"]: r["status"] for r in everyone["rows"]}["Devi Test"] == "attended"
