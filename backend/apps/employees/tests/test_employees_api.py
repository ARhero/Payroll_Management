import datetime as dt

import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.models import AuditLog, RoleAssignment
from apps.employees import services
from apps.employees.models import Employee, JobHistory
from apps.org.models import Branch
from conftest import client_for

pytestmark = pytest.mark.django_db


def payload(org, **extra):
    return {
        "first_name": "Ipsita",
        "last_name": "Sahoo",
        "gender": "female",
        "date_of_joining": "2026-04-01",
        "date_of_birth": "1995-02-14",
        "branch": str(org.branch.public_id),
        "department": str(org.dept.public_id),
        "designation": str(org.designation.public_id),
        "reporting_manager": str(org.employees["mgr"].public_id),
        "pan": "abcde1234f",
        "uan": "100200300400",
        **extra,
    }


def test_hr_creates_employee_with_login_job_history_and_audit(org_a):
    res = client_for(org_a.employees["hr"].user).post(
        "/api/v1/employees/",
        payload(org_a, login_email="ipsita@alpha.test", work_email="ipsita@alpha.test"),
        format="json",
    )
    assert res.status_code == 201, res.json()
    body = res.json()
    assert body["employee_code"] == "ALP0007"  # auto-numbered after the 6 fixture employees
    assert body["pan_masked"] == "XXXXXX234F"
    assert "pan" not in body
    emp = Employee.objects.get(public_id=body["public_id"])
    assert emp.pan == "ABCDE1234F" and emp.pan_hash
    row = JobHistory.objects.get(employee=emp)
    assert row.event == "join" and row.effective_from == dt.date(2026, 4, 1)
    assert row.effective_to is None
    assert RoleAssignment.all_tenants.filter(
        user=emp.user, role__code="employee", scope="own"
    ).exists()
    assert AuditLog.objects.filter(object_id=str(emp.public_id), action="create").exists()


def test_invite_email_is_sent_on_commit(org_a, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        res = client_for(org_a.admin).post(
            "/api/v1/employees/", payload(org_a, login_email="new@alpha.test"), format="json"
        )
    assert res.status_code == 201
    assert mail.outbox and "reset-password?uid=" in mail.outbox[-1].body


@pytest.mark.parametrize(
    ("field", "value"),
    [("pan", "1234"), ("uan", "12"), ("date_of_birth", "2020-01-01")],
)
def test_invalid_identifiers_are_rejected(org_a, field, value):
    res = client_for(org_a.admin).post(
        "/api/v1/employees/", payload(org_a, **{field: value}), format="json"
    )
    assert res.status_code == 400
    assert field in res.json()["error"]["fields"]


def test_duplicate_pan_in_same_tenant_conflicts_but_other_tenant_is_fine(org_a, org_b):
    assert (
        client_for(org_a.admin)
        .post("/api/v1/employees/", payload(org_a), format="json")
        .status_code
        == 201
    )
    dup = client_for(org_a.admin).post("/api/v1/employees/", payload(org_a), format="json")
    assert dup.status_code == 409
    other = client_for(org_b.admin).post(
        "/api/v1/employees/",
        {**payload(org_b), "reporting_manager": str(org_b.employees["mgr"].public_id)},
        format="json",
    )
    assert other.status_code == 201


def test_cannot_reference_another_companys_branch(org_a, org_b):
    res = client_for(org_a.admin).post(
        "/api/v1/employees/", payload(org_a, branch=str(org_b.branch.public_id)), format="json"
    )
    assert res.status_code == 400 and "branch" in res.json()["error"]["fields"]


def test_update_blocks_job_fields_and_audits_diff(org_a):
    emp = org_a.employees["dev1"]
    client = client_for(org_a.admin)
    url = f"/api/v1/employees/{emp.public_id}/"
    assert client.patch(url, {"mobile": "9876543210"}, format="json").status_code == 200
    entry = AuditLog.objects.filter(object_id=str(emp.public_id), action="update").latest("at")
    assert entry.after == {"mobile": "9876543210"}
    # job fields are not in the update serializer, so they're ignored -> unchanged
    client.patch(url, {"branch": str(org_a.branch2.public_id)}, format="json")
    emp.refresh_from_db()
    assert emp.branch_id == org_a.branch.pk
    with pytest.raises(Exception, match="job change"):
        services.update_employee(emp, {"branch": org_a.branch2})


def test_transfer_closes_previous_row_and_updates_current_assignment(org_a):
    emp = org_a.employees["dev1"]
    today = timezone.localdate()
    res = client_for(org_a.employees["hr"].user).post(
        f"/api/v1/employees/{emp.public_id}/job-history/",
        {
            "effective_from": today.isoformat(),
            "event": "transfer",
            "branch": str(org_a.branch2.public_id),
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    rows = list(JobHistory.objects.filter(employee=emp).order_by("effective_from"))
    assert len(rows) == 2
    assert rows[0].effective_to == today - dt.timedelta(days=1)
    assert rows[1].branch_id == org_a.branch2.pk and rows[1].department_id == org_a.dept.pk
    emp.refresh_from_db()
    assert emp.branch_id == org_a.branch2.pk


def test_future_dated_change_applies_only_when_synced(org_a):
    emp = org_a.employees["dev1"]
    future = timezone.localdate() + dt.timedelta(days=10)
    services.change_job(
        emp, effective_from=future, event="promotion", changes={"department": org_a.dept2}
    )
    emp.refresh_from_db()
    assert emp.department_id == org_a.dept.pk
    assert services.sync_current_assignments(future) == 1
    emp.refresh_from_db()
    assert emp.department_id == org_a.dept2.pk


def test_job_change_must_be_after_latest_change(org_a):
    emp = org_a.employees["dev1"]
    with pytest.raises(Exception, match="Must be after"):
        services.change_job(
            emp,
            effective_from=dt.date(2024, 4, 1),
            event="transfer",
            changes={"branch": org_a.branch2},
        )


def test_database_rejects_overlapping_job_history(org_a):
    emp = org_a.employees["dev1"]
    with pytest.raises(DatabaseError, match="overlaps"), transaction.atomic():
        JobHistory.objects.create(
            tenant=org_a.tenant,
            company=org_a.company,
            employee=emp,
            effective_from=dt.date(2025, 1, 1),
            event="correction",
            branch=org_a.branch,
            department=org_a.dept,
            designation=org_a.designation,
        )


def test_reporting_loop_is_prevented(org_a):
    boss = org_a.employees["boss"]
    with pytest.raises(Exception, match="loop"):
        services.change_job(
            boss,
            effective_from=timezone.localdate(),
            event="manager_change",
            changes={"reporting_manager": org_a.employees["dev1"]},
        )


def test_new_manager_gets_reporting_manager_role(org_a):
    dev = org_a.employees["dev1"]
    assert not RoleAssignment.all_tenants.filter(
        user=dev.user, role__code="reporting_manager"
    ).exists()
    services.change_job(
        org_a.employees["fin1"],
        effective_from=timezone.localdate(),
        event="manager_change",
        changes={"reporting_manager": dev},
    )
    assert RoleAssignment.all_tenants.filter(
        user=dev.user, role__code="reporting_manager", scope="team"
    ).exists()


def test_sensitive_reveal_requires_permission_and_is_audited(org_a):
    emp = org_a.employees["dev2"]
    services.update_employee(emp, {"pan": "PQRST6789Z"})
    url = f"/api/v1/employees/{emp.public_id}/sensitive/"
    # the manager holds view_sensitive only for their own record (Employee role), so a
    # report's record is out of scope and indistinguishable from a missing one
    assert client_for(org_a.employees["mgr"].user).get(url).status_code == 404
    assert client_for(org_a.employees["fin1"].user).get(url).status_code == 404
    res = client_for(org_a.employees["hr"].user).get(url)
    assert res.status_code == 200 and res.json()["pan"] == "PQRST6789Z"
    assert AuditLog.objects.filter(action="view_sensitive", object_id=str(emp.public_id)).exists()
    # employees may reveal their own
    assert client_for(emp.user).get(url).status_code == 200


def test_bank_accounts_masked_and_single_primary(org_a):
    emp = org_a.employees["dev1"]
    client = client_for(org_a.admin)
    url = f"/api/v1/employees/{emp.public_id}/bank-accounts/"
    first = client.post(
        url,
        {"account_number": "123456789012", "ifsc": "hdfc0001234", "is_primary": True},
        format="json",
    )
    assert first.status_code == 201, first.json()
    assert first.json()["account_number_masked"] == "XXXXXXXX9012"
    bad = client.post(url, {"account_number": "12", "ifsc": "BAD"}, format="json")
    assert bad.status_code == 400
    client.post(
        url,
        {"account_number": "999988887777", "ifsc": "SBIN0001234", "is_primary": True},
        format="json",
    )
    accounts = client.get(url).json()
    assert [a["is_primary"] for a in accounts].count(True) == 1


def test_document_upload_validates_type_and_content(org_a):
    emp = org_a.employees["dev1"]
    client = client_for(emp.user)  # employees upload their own documents
    url = f"/api/v1/employees/{emp.public_id}/documents/"
    fake = SimpleUploadedFile("pan.pdf", b"MZ-not-a-pdf", content_type="application/pdf")
    res = client.post(url, {"doc_type": "pan", "title": "PAN", "file": fake}, format="multipart")
    assert res.status_code == 400
    exe = SimpleUploadedFile("x.exe", b"MZ", content_type="application/octet-stream")
    assert (
        client.post(
            url, {"doc_type": "other", "title": "x", "file": exe}, format="multipart"
        ).status_code
        == 400
    )
    good = SimpleUploadedFile("pan.pdf", b"%PDF-1.7 test", content_type="application/pdf")
    res = client.post(
        url, {"doc_type": "pan", "title": "PAN card", "file": good}, format="multipart"
    )
    assert res.status_code == 201, res.json()
    doc_id = res.json()["public_id"]
    dl = client.get(f"{url}{doc_id}/download/")
    assert dl.status_code == 200, dl.json()
    assert dl.json()["url"]
    # another employee cannot see them
    other = client_for(org_a.employees["dev2"].user)
    assert other.get(url).status_code == 404
    # employee cannot verify their own document
    assert client.post(f"{url}{doc_id}/verify/", {"status": "verified"}).status_code == 403
    assert (
        client_for(org_a.employees["hr"].user)
        .post(f"{url}{doc_id}/verify/", {"status": "verified"}, format="json")
        .json()["verification_status"]
        == "verified"
    )


def test_employee_list_filters(org_a):
    client = client_for(org_a.admin)
    res = client.get(f"/api/v1/employees/?branch={org_a.branch2.public_id}")
    assert [r["first_name"] for r in res.json()["results"]] == ["Dinesh"]
    res = client.get("/api/v1/employees/?q=farah")
    assert [r["first_name"] for r in res.json()["results"]] == ["Farah"]


def test_org_chart_returns_flat_tree(org_a, org_b):
    nodes = client_for(org_a.employees["dev1"].user).get("/api/v1/org-chart/").json()
    by_name = {n["name"]: n for n in nodes}
    assert len(nodes) == 6
    assert by_name["Bina Test"]["manager_id"] is None
    assert by_name["Manas Test"]["direct_reports"] == 2
    assert by_name["Devi Test"]["manager_id"] == by_name["Manas Test"]["id"]


def test_branch_crud_and_delete_in_use(org_a):
    client = client_for(org_a.admin)
    res = client.post(
        "/api/v1/branches/", {"name": "Kolkata", "code": "CCU", "state": "WB"}, format="json"
    )
    assert res.status_code == 201
    assert Branch.objects.get(public_id=res.json()["public_id"]).company_id == org_a.company.pk
    dup = client.post(
        "/api/v1/branches/", {"name": "Kolkata 2", "code": "CCU", "state": "WB"}, format="json"
    )
    assert dup.status_code == 409
    in_use = client.delete(f"/api/v1/branches/{org_a.branch.public_id}/")
    assert in_use.status_code == 409 and in_use.json()["error"]["code"] == "in_use"
    assert client.delete(f"/api/v1/branches/{res.json()['public_id']}/").status_code == 204


def test_department_cannot_be_its_own_ancestor(org_a):
    client = client_for(org_a.admin)
    child = client.post(
        "/api/v1/departments/",
        {"name": "Platform", "code": "PLT", "parent": str(org_a.dept.public_id)},
        format="json",
    ).json()
    res = client.patch(
        f"/api/v1/departments/{org_a.dept.public_id}/",
        {"parent": child["public_id"]},
        format="json",
    )
    assert res.status_code == 400


def test_any_company_member_can_read_org_masters_but_not_write(org_a, org_b):
    dev = client_for(org_a.employees["dev1"].user)
    names = {b["name"] for b in dev.get("/api/v1/branches/", {"all": "true"}).json()}
    assert names == {"Bhubaneswar", "Pune"}
    assert (
        dev.post(
            "/api/v1/branches/", {"name": "X", "code": "X", "state": "OD"}, format="json"
        ).status_code
        == 403
    )
    assert dev.get(f"/api/v1/branches/{org_b.branch.public_id}/").status_code == 404
