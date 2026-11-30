"""Recruitment to onboarding: openings, careers page, pipeline, interviews, offers, conversion."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Notification
from apps.employees.models import EmployeeDocument
from apps.onboarding.models import OnboardingTask
from apps.payroll.models import EmployeeSalary, SalaryStructure
from apps.recruitment.models import Application, JobOpening, Offer
from conftest import client_for, grant

pytestmark = pytest.mark.django_db


def pdf(name: str = "cv.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"%PDF-1.4 resume", content_type="application/pdf")


@pytest.fixture
def recruiter(payroll_org):
    user = get_user_model().objects.create_user(
        "rec@alpha.test", "x", tenant=payroll_org.tenant, full_name="Rita Recruiter"
    )
    grant(user, "recruiter", payroll_org.company)
    return user


@pytest.fixture
def opening(payroll_org, recruiter):
    org = payroll_org
    res = client_for(recruiter).post(
        "/api/v1/recruitment/openings/",
        {
            "title": "Backend Engineer",
            "department": str(org.dept.public_id),
            "designation": str(org.designation.public_id),
            "branch": str(org.branch.public_id),
            "positions": 1,
            "description": "Build payroll",
            "ctc_min": "600000",
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    return JobOpening.objects.get(public_id=res.json()["public_id"])


def test_careers_page_and_public_apply(payroll_org, recruiter, opening):
    anon = APIClient()
    url = f"/api/v1/public/careers/{payroll_org.company.public_id}/"
    assert anon.get(url).json()["openings"] == []  # still a draft
    client_for(recruiter).post(
        f"/api/v1/recruitment/openings/{opening.public_id}/status/",
        {"status": "open"},
        format="json",
    )
    data = anon.get(url).json()
    assert [o["title"] for o in data["openings"]] == ["Backend Engineer"]
    assert "ctc_min" not in data["openings"][0]  # budget stays internal
    apply = f"{url}openings/{opening.public_id}/apply/"
    body = {
        "first_name": "Asha",
        "last_name": "Nayak",
        "email": "Asha@Example.com",
        "phone": "9000000001",
    }
    assert anon.post(apply, {**body, "resume": pdf()}).status_code == 400  # consent missing
    assert (
        anon.post(
            apply, {**body, "consent": "true", "resume": SimpleUploadedFile("cv.pdf", b"not a pdf")}
        ).status_code
        == 400
    )
    res = anon.post(apply, {**body, "consent": "true", "resume": pdf()})
    assert res.status_code == 201, res.json()
    assert (
        anon.post(apply, {**body, "consent": "true", "resume": pdf()}).status_code == 400
    )  # duplicate
    app = Application.objects.get()
    assert (
        app.candidate.email == "asha@example.com"
        and app.candidate.source == "careers"
        and app.candidate.consent_at
    )
    assert anon.get(f"/api/v1/public/careers/{uuid.uuid4()}/").status_code == 404


def test_pipeline_interview_offer_and_conversion(
    payroll_org, recruiter, opening, django_capture_on_commit_callbacks
):
    org = payroll_org
    rec = client_for(recruiter)
    rec.post(
        f"/api/v1/recruitment/openings/{opening.public_id}/status/",
        {"status": "open"},
        format="json",
    )
    res = rec.post(
        "/api/v1/recruitment/applications/",
        {
            "opening": str(opening.public_id),
            "first_name": "Kiran",
            "last_name": "Rao",
            "email": "kiran@example.com",
            "resume": pdf(),
        },
    )
    assert res.status_code == 201, res.json()
    app_id = res.json()["public_id"]
    assert (
        rec.post(
            f"/api/v1/recruitment/applications/{app_id}/move/", {"stage": "rejected"}, format="json"
        ).status_code
        == 400
    )
    assert (
        rec.post(
            f"/api/v1/recruitment/applications/{app_id}/move/", {"stage": "hired"}, format="json"
        ).status_code
        == 400
    )
    rec.post(
        f"/api/v1/recruitment/applications/{app_id}/move/", {"stage": "screening"}, format="json"
    )

    interviewer = org.employees["mgr"].user
    when = (timezone.now() + dt.timedelta(days=2)).replace(microsecond=0).isoformat()
    res = rec.post(
        f"/api/v1/recruitment/applications/{app_id}/interviews/",
        {"round_name": "Technical", "scheduled_at": when, "interviewers": [interviewer.pk]},
        format="json",
    )
    assert res.status_code == 201, res.json()
    iv_id = res.json()["public_id"]
    assert Notification.objects.filter(
        user=interviewer, template_code="interview.scheduled"
    ).exists()
    assert Application.objects.get(public_id=app_id).stage == "interview"

    me = client_for(interviewer)
    mine = me.get("/api/v1/recruitment/interviews/").json()["results"]
    assert [m["candidate"] for m in mine] == ["Kiran Rao"]
    assert me.get(f"/api/v1/recruitment/interviews/{iv_id}/resume/").status_code == 200
    other = client_for(org.employees["dev1"].user)
    assert (
        other.post(
            f"/api/v1/recruitment/interviews/{iv_id}/feedback/",
            {"rating": 4, "recommendation": "yes"},
            format="json",
        ).status_code
        == 404
    )
    res = me.post(
        f"/api/v1/recruitment/interviews/{iv_id}/feedback/",
        {"rating": 4, "recommendation": "yes", "comments": "Good"},
        format="json",
    )
    assert res.status_code == 200 and res.json()["status"] == "completed"
    detail = rec.get(f"/api/v1/recruitment/applications/{app_id}/").json()
    assert (
        detail["avg_rating"] == 4 and detail["interviews"][0]["feedback"][0]["comments"] == "Good"
    )

    structure = SalaryStructure.objects.get(company=org.company, name="Standard")
    joining = timezone.localdate() + dt.timedelta(days=20)
    res = rec.post(
        f"/api/v1/recruitment/applications/{app_id}/offer/",
        {
            "designation": str(org.designation.public_id),
            "department": str(org.dept.public_id),
            "branch": str(org.branch.public_id),
            "reporting_manager": str(org.employees["mgr"].public_id),
            "joining_date": joining.isoformat(),
            "annual_ctc": "720000",
            "structure": str(structure.public_id),
            "valid_until": (timezone.localdate() + dt.timedelta(days=7)).isoformat(),
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    # convert needs an accepted offer; sending is a recruiter (edit) action
    assert (
        rec.post(
            f"/api/v1/recruitment/applications/{app_id}/offer/convert/",
            {"gender": "male"},
            format="json",
        ).status_code
        == 403
    )
    with django_capture_on_commit_callbacks(execute=True):
        res = rec.post(f"/api/v1/recruitment/applications/{app_id}/offer/send/", format="json")
    assert res.json()["status"] == "sent" and res.json()["has_letter"]
    assert any("kiran@example.com" in m.to for m in mail.outbox)
    offer = Offer.objects.get()

    anon = APIClient()
    public = anon.get(f"/api/v1/public/offers/{offer.response_token}/").json()
    assert public["designation"] == org.designation.name and public["status"] == "sent"
    assert anon.post(
        f"/api/v1/public/offers/{offer.response_token}/", {"accept": True}, format="json"
    ).json() == {"status": "accepted"}
    assert (
        anon.post(
            f"/api/v1/public/offers/{offer.response_token}/", {"accept": True}, format="json"
        ).status_code
        == 400
    )

    hr = client_for(org.employees["hr"].user)
    res = hr.post(
        f"/api/v1/recruitment/applications/{app_id}/offer/convert/",
        {"gender": "male", "date_of_birth": "1995-06-01", "work_email": "kiran.rao@alpha.test"},
        format="json",
    )
    assert res.status_code == 201, res.json()
    offer.refresh_from_db()
    employee = offer.employee
    assert (
        employee.date_of_joining == joining
        and employee.status == "probation"
        and employee.user.email == "kiran.rao@alpha.test"
    )
    assert EmployeeSalary.objects.get(employee=employee).annual_ctc == 720000
    assert OnboardingTask.objects.filter(employee=employee).count() == 8
    docs = set(
        EmployeeDocument.objects.filter(employee=employee).values_list("doc_type", flat=True)
    )
    assert {"resume", "appointment_letter"} <= docs
    assert Application.objects.get(public_id=app_id).stage == "hired"
    assert JobOpening.objects.get(pk=opening.pk).status == "closed"  # one position filled
    assert (
        hr.post(
            f"/api/v1/recruitment/applications/{app_id}/offer/convert/",
            {"gender": "male"},
            format="json",
        ).status_code
        == 400
    )


def test_onboarding_tasks_by_owner(payroll_org):
    from apps.onboarding import services as onboarding

    org = payroll_org
    emp = org.employees["dev1"]
    onboarding.start(emp)
    me = client_for(emp.user)
    data = me.get("/api/v1/me/onboarding/").json()
    assert data["progress"] == {"total": 8, "done": 0}
    mine = next(t for t in data["tasks"] if t["owner"] == "employee")
    it = next(t for t in data["tasks"] if t["owner"] == "it")
    assert (
        me.post(
            f"/api/v1/me/onboarding/{mine['public_id']}/", {"status": "done"}, format="json"
        ).status_code
        == 200
    )
    assert (
        me.post(
            f"/api/v1/me/onboarding/{it['public_id']}/", {"status": "done"}, format="json"
        ).status_code
        == 404
    )
    manager = client_for(org.employees["mgr"].user)
    tasks = manager.get("/api/v1/onboarding/tasks/", {"employee": str(emp.public_id)}).json()[
        "results"
    ]
    mgr_task = next(t for t in tasks if t["owner"] == "manager")
    assert (
        manager.post(
            f"/api/v1/onboarding/tasks/{mgr_task['public_id']}/update/",
            {"status": "done"},
            format="json",
        ).status_code
        == 200
    )
    assert (
        manager.post(
            f"/api/v1/onboarding/tasks/{it['public_id']}/update/", {"status": "done"}, format="json"
        ).status_code
        == 400
    )
    hr = client_for(org.employees["hr"].user)
    assert (
        hr.post(
            f"/api/v1/onboarding/tasks/{it['public_id']}/update/",
            {"status": "skipped", "notes": "Laptop later"},
            format="json",
        ).status_code
        == 200
    )
    assert me.get("/api/v1/me/onboarding/").json()["progress"]["done"] == 3
    assert (
        hr.post(
            "/api/v1/onboarding/tasks/start/", {"employee": str(emp.public_id)}, format="json"
        ).status_code
        == 400
    )


def test_permissions_and_isolation(payroll_org, org_b, recruiter, opening):
    dev = client_for(payroll_org.employees["dev1"].user)
    assert dev.get("/api/v1/recruitment/openings/").status_code == 403
    other = client_for(org_b.admin)
    assert other.get(f"/api/v1/recruitment/openings/{opening.public_id}/").status_code == 404
    assert other.get("/api/v1/recruitment/openings/").json()["results"] == []
    anon = APIClient()
    assert anon.get(f"/api/v1/public/careers/{org_b.company.public_id}/").json()["openings"] == []
