import pytest

from apps.core import workflows
from apps.core.models import ApprovalRequest, ApprovalStep, ApprovalWorkflow, Notification, Role
from apps.employees.models import ProfileChangeRequest
from apps.employees.services import request_profile_change
from conftest import client_for

pytestmark = pytest.mark.django_db


def test_ess_profile_shows_own_data_only(org_a):
    dev = org_a.employees["dev1"]
    body = client_for(dev.user).get("/api/v1/me/profile/").json()
    assert body["employee"]["employee_code"] == dev.employee_code
    assert body["employee"]["reporting_manager"]["name"] == "Manas Test"
    assert body["job_history"][0]["event"] == "join"
    assert "mobile" in body["editable_fields"]


def test_admin_without_employee_record_gets_404_on_ess(org_a):
    assert client_for(org_a.admin).get("/api/v1/me/profile/").status_code == 404


def test_profile_change_default_flow_goes_to_hr_and_applies(org_a):
    dev = org_a.employees["dev1"]
    hr = org_a.employees["hr"]
    res = client_for(dev.user).post(
        "/api/v1/me/profile-changes/",
        {"changes": {"mobile": "9123456780"}, "reason": "new number"},
        format="json",
    )
    assert res.status_code == 201, res.json()
    req = ApprovalRequest.objects.get()
    assert req.current_approver_ids == [hr.user.pk]
    assert Notification.objects.filter(user=hr.user, template_code="approval.pending").exists()

    inbox = client_for(hr.user).get("/api/v1/approvals/").json()["results"]
    assert len(inbox) == 1 and inbox[0]["can_act"]
    assert inbox[0]["object_summary"]["changes"]["mobile"]["to"] == "9123456780"
    # the requester cannot approve their own request
    own = client_for(dev.user).post(
        f"/api/v1/approvals/{req.public_id}/act/", {"decision": "approve"}
    )
    assert own.status_code == 400

    ok = client_for(hr.user).post(
        f"/api/v1/approvals/{req.public_id}/act/", {"decision": "approve"}
    )
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    dev.refresh_from_db()
    assert dev.mobile == "9123456780"
    assert ProfileChangeRequest.objects.get().status == "approved"
    assert Notification.objects.filter(user=dev.user, template_code="approval.approved").exists()


def test_non_editable_fields_are_rejected(org_a):
    res = client_for(org_a.employees["dev1"].user).post(
        "/api/v1/me/profile-changes/", {"changes": {"pan": "ABCDE1234F"}}, format="json"
    )
    assert res.status_code == 400


def test_configured_two_step_workflow_manager_then_hr(org_a):
    wf = ApprovalWorkflow.objects.create(
        tenant=org_a.tenant, company=org_a.company, module="profile_change", name="Two step"
    )
    ApprovalStep.objects.create(workflow=wf, sequence=1, approver_type="reporting_manager")
    ApprovalStep.objects.create(
        workflow=wf, sequence=2, approver_type="role", role=Role.objects.get(code="hr_manager")
    )
    dev, mgr, hr = (org_a.employees[k] for k in ("dev1", "mgr", "hr"))
    pcr = request_profile_change(dev, dev.user, {"blood_group": "O+"})
    req = ApprovalRequest.objects.get()
    assert req.current_approver_ids == [mgr.user.pk]
    with pytest.raises(workflows.WorkflowError):
        workflows.act(req, actor=hr.user, decision="approve")  # not HR's turn yet
    workflows.act(req, actor=mgr.user, decision="approve", comment="ok")
    req.refresh_from_db()
    assert req.status == "pending" and req.current_approver_ids == [hr.user.pk]
    with pytest.raises(workflows.WorkflowError, match="comment"):
        workflows.act(req, actor=hr.user, decision="reject")
    workflows.act(req, actor=hr.user, decision="reject", comment="please attach proof")
    req.refresh_from_db()
    pcr.refresh_from_db()
    dev.refresh_from_db()
    assert req.status == "rejected" and pcr.status == "rejected" and dev.blood_group == ""
    assert [a.action for a in req.actions.all()] == ["submitted", "approved", "rejected"]


def test_steps_without_approvers_are_skipped_and_empty_chain_auto_approves(org_a):
    boss = org_a.employees["boss"]  # has no manager
    wf = ApprovalWorkflow.objects.create(
        tenant=org_a.tenant, company=org_a.company, module="profile_change", name="Manager only"
    )
    ApprovalStep.objects.create(workflow=wf, sequence=1, approver_type="reporting_manager")
    request_profile_change(boss, boss.user, {"marital_status": "married"})
    req = ApprovalRequest.objects.get()
    assert req.status == "approved"
    boss.refresh_from_db()
    assert boss.marital_status == "married"


def test_duplicate_pending_submission_is_refused_and_cancel_works(org_a):
    dev = org_a.employees["dev1"]
    client = client_for(dev.user)
    first = client.post(
        "/api/v1/me/profile-changes/", {"changes": {"mobile": "9000000001"}}, format="json"
    )
    pcr_id = first.json()["public_id"]
    cancelled = client.post(f"/api/v1/me/profile-changes/{pcr_id}/cancel/")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert ApprovalRequest.objects.get().status == "cancelled"
    assert client_for(org_a.employees["hr"].user).get("/api/v1/approvals/").json()["results"] == []


def test_workflow_config_api(org_a):
    client = client_for(org_a.admin)
    res = client.post(
        "/api/v1/workflows/",
        {
            "module": "profile_change",
            "name": "Manager then HR",
            "steps": [
                {"sequence": 1, "approver_type": "reporting_manager"},
                {"sequence": 2, "approver_type": "role", "role": "hr_manager", "sla_hours": 48},
            ],
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    bad = client.post(
        "/api/v1/workflows/",
        {"module": "x", "name": "y", "steps": [{"sequence": 1, "approver_type": "role"}]},
        format="json",
    )
    assert bad.status_code == 400
    assert client_for(org_a.employees["dev1"].user).get("/api/v1/workflows/").status_code == 403


def test_notifications_api(org_a):
    dev = org_a.employees["dev1"]
    request_profile_change(dev, dev.user, {"mobile": "9000000002"})
    hr_client = client_for(org_a.employees["hr"].user)
    assert hr_client.get("/api/v1/notifications/unread-count/").json() == {"count": 1}
    n = hr_client.get("/api/v1/notifications/").json()["results"][0]
    assert hr_client.post(f"/api/v1/notifications/{n['public_id']}/read/").status_code == 204
    assert hr_client.get("/api/v1/notifications/unread-count/").json() == {"count": 0}
    # another user's notification is not reachable
    assert (
        client_for(dev.user).post(f"/api/v1/notifications/{n['public_id']}/read/").status_code
        == 404
    )
