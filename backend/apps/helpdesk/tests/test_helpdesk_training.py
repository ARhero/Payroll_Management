"""Helpdesk (SLA, replies, internal notes, CSAT) and training (enrol, nominate, attendance)."""

from __future__ import annotations

import datetime as dt

import pytest
from django.utils import timezone

from apps.core.models import Notification
from apps.helpdesk.models import Ticket
from apps.training.models import Session
from conftest import client_for

pytestmark = pytest.mark.django_db


def test_ticket_lifecycle(org_a, org_b):
    dev1 = org_a.employees["dev1"]
    hr_user = org_a.employees["hr"].user
    me = client_for(dev1.user)
    hr = client_for(hr_user)
    cats = me.get("/api/v1/me/tickets/categories/").json()
    payroll_cat = next(c for c in cats if c["name"].startswith("Payroll"))
    hr.patch(
        f"/api/v1/helpdesk/categories/{payroll_cat['public_id']}/",
        {"default_assignee": hr_user.pk},
        format="json",
    )
    before = timezone.now()
    res = me.post(
        "/api/v1/me/tickets/",
        {
            "category": payroll_cat["public_id"],
            "subject": "Payslip wrong",
            "description": "My HRA is missing",
            "priority": "high",
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    t = res.json()
    assert t["number"] == "HD-00001" and t["assignee"]["id"] == hr_user.pk
    ticket = Ticket.objects.get(public_id=t["public_id"])
    assert (
        dt.timedelta(hours=7, minutes=59)
        < ticket.response_due - before
        <= dt.timedelta(hours=8, seconds=5)
    )
    assert Notification.objects.filter(user=hr_user, template_code="ticket.assigned").exists()

    hr.post(
        f"/api/v1/helpdesk/tickets/{t['public_id']}/comment/",
        {"body": "Check the arrears sheet", "is_internal": "true"},
    )
    res = hr.post(
        f"/api/v1/helpdesk/tickets/{t['public_id']}/comment/", {"body": "Looking into it"}
    )
    assert res.json()["status"] == "in_progress" and res.json()["first_responded_at"]
    mine = me.get(f"/api/v1/me/tickets/{t['public_id']}/").json()
    assert [c["body"] for c in mine["comments"]] == ["Looking into it"]  # internal note hidden
    assert len(hr.get(f"/api/v1/helpdesk/tickets/{t['public_id']}/").json()["comments"]) == 2
    assert (
        me.post(
            f"/api/v1/me/tickets/{t['public_id']}/close/", {"csat": 5}, format="json"
        ).status_code
        == 400
    )  # not resolved
    assert (
        hr.post(
            f"/api/v1/helpdesk/tickets/{t['public_id']}/status/",
            {"status": "closed"},
            format="json",
        ).status_code
        == 400
    )
    hr.post(
        f"/api/v1/helpdesk/tickets/{t['public_id']}/status/", {"status": "resolved"}, format="json"
    )
    assert me.post(f"/api/v1/me/tickets/{t['public_id']}/reopen/").json()["status"] == "in_progress"
    hr.post(
        f"/api/v1/helpdesk/tickets/{t['public_id']}/status/", {"status": "resolved"}, format="json"
    )
    res = me.post(
        f"/api/v1/me/tickets/{t['public_id']}/close/",
        {"csat": 4, "comment": "Thanks"},
        format="json",
    )
    assert res.json()["status"] == "closed" and res.json()["csat"] == 4
    assert (
        me.post(f"/api/v1/me/tickets/{t['public_id']}/comment/", {"body": "one more"}).status_code
        == 400
    )

    # breached filter, privacy, permissions, isolation
    Ticket.objects.filter(pk=ticket.pk).update(
        response_due=ticket.created_at - dt.timedelta(hours=1)
    )
    assert [
        x["number"] for x in hr.get("/api/v1/helpdesk/tickets/", {"breached": 1}).json()["results"]
    ] == ["HD-00001"]
    other = client_for(org_a.employees["dev2"].user)
    assert other.get(f"/api/v1/me/tickets/{t['public_id']}/").status_code == 404
    assert me.get("/api/v1/helpdesk/tickets/").status_code == 403
    assert client_for(org_b.admin).get("/api/v1/helpdesk/tickets/").json()["results"] == []
    assert me.post(
        "/api/v1/helpdesk/tickets/x/comment/", {"body": "x", "is_internal": "true"}
    ).status_code in (403, 404)


def test_training_enrol_nominate_attend(org_a):
    hr = client_for(org_a.employees["hr"].user)
    res = hr.post(
        "/api/v1/training/programs/",
        {"title": "POSH awareness", "is_mandatory": True},
        format="json",
    )
    program = res.json()["public_id"]
    start = (timezone.now() + dt.timedelta(days=3)).replace(microsecond=0)
    res = hr.post(
        "/api/v1/training/sessions/",
        {
            "program": program,
            "starts_at": start.isoformat(),
            "ends_at": (start + dt.timedelta(hours=2)).isoformat(),
            "capacity": 2,
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    sid = res.json()["public_id"]
    dev1, dev2, fin1 = (org_a.employees[k] for k in ("dev1", "dev2", "fin1"))
    me = client_for(dev1.user)
    assert [s["public_id"] for s in me.get("/api/v1/me/training/").json()["open"]] == [sid]
    assert (
        me.post(f"/api/v1/me/training/{sid}/", {"action": "enrol"}, format="json").status_code
        == 200
    )
    assert (
        me.post(f"/api/v1/me/training/{sid}/", {"action": "enrol"}, format="json").status_code
        == 400
    )  # twice
    mgr = client_for(org_a.employees["mgr"].user)
    res = mgr.post(
        f"/api/v1/training/sessions/{sid}/nominate/",
        {"employees": [str(dev2.public_id)]},
        format="json",
    )
    assert res.status_code == 200, res.json()
    assert Notification.objects.filter(user=dev2.user, template_code="training.nominated").exists()
    # full now; and fin1 is not in the manager's team
    assert (
        hr.post(
            f"/api/v1/training/sessions/{sid}/nominate/",
            {"employees": [str(fin1.public_id)]},
            format="json",
        ).status_code
        == 400
    )
    assert (
        mgr.post(
            f"/api/v1/training/sessions/{sid}/nominate/",
            {"employees": [str(fin1.public_id)]},
            format="json",
        ).status_code
        == 404
    )
    assert (
        mgr.post(
            f"/api/v1/training/sessions/{sid}/attendance/", {"attended": []}, format="json"
        ).status_code
        == 403
    )
    assert (
        hr.post(
            f"/api/v1/training/sessions/{sid}/attendance/",
            {"attended": [str(dev1.public_id)]},
            format="json",
        ).status_code
        == 400
    )  # not started
    Session.objects.filter(public_id=sid).update(starts_at=timezone.now() - dt.timedelta(hours=1))
    roster = hr.post(
        f"/api/v1/training/sessions/{sid}/attendance/",
        {"attended": [str(dev1.public_id)]},
        format="json",
    ).json()
    statuses = {e["employee"]["employee_code"]: e["status"] for e in roster["enrollments"]}
    assert statuses == {dev1.employee_code: "attended", dev2.employee_code: "absent"}
    assert (
        me.post(
            f"/api/v1/me/training/{sid}/",
            {"action": "feedback", "rating": 5, "feedback": "Useful"},
            format="json",
        ).status_code
        == 200
    )
    other = client_for(dev2.user)
    assert (
        other.post(
            f"/api/v1/me/training/{sid}/", {"action": "feedback", "rating": 3}, format="json"
        ).status_code
        == 400
    )


def test_auto_close_task_closes_only_old_resolved_tickets(org_a):
    from apps.helpdesk import services as helpdesk
    from apps.helpdesk.tasks import auto_close_resolved

    dev1 = org_a.employees["dev1"]
    hr_user = org_a.employees["hr"].user
    from apps.helpdesk.models import Category

    helpdesk.ensure_categories(org_a.company)
    cat = Category.objects.filter(company=org_a.company).first()
    old, fresh = (
        helpdesk.raise_ticket(
            dev1, dev1.user, category=cat, subject=s, description=s, priority="low"
        )
        for s in ("old", "fresh")
    )
    for t in (old, fresh):
        helpdesk.set_status(t, "resolved", hr_user)
    days = helpdesk.settings_for(org_a.company).auto_close_days
    Ticket.objects.filter(pk=old.pk).update(
        resolved_at=timezone.now() - dt.timedelta(days=days, hours=1)
    )
    assert auto_close_resolved() == 1
    old.refresh_from_db()
    fresh.refresh_from_db()
    assert old.status == "closed" and old.closed_at is not None
    assert fresh.status == "resolved"
    assert auto_close_resolved() == 0
