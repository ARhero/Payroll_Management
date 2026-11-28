import pytest
from django.db import connection

from apps.core import context
from apps.core.models import Permission, Role
from apps.core.rbac import CATALOGUE, SYSTEM_ROLES
from apps.employees.models import Employee
from apps.org.models import Branch
from conftest import client_for, grant

pytestmark = pytest.mark.django_db


def codes(res):
    return {row["employee_code"] for row in res.json()["results"]}


def test_catalogue_and_system_roles_are_synced():
    assert Permission.objects.count() == sum(len(a) for a in CATALOGUE.values())
    assert set(Role.objects.filter(is_system=True).values_list("code", flat=True)) == {
        r.code for r in SYSTEM_ROLES
    }


def test_tenant_manager_filters_by_context(org_a, org_b):
    context.set_tenant(org_a.tenant.pk)
    assert set(Branch.objects.values_list("tenant_id", flat=True)) == {org_a.tenant.pk}
    context.set_tenant(None)
    assert Branch.objects.count() == 0
    context.set_tenant(context.UNSET)
    assert Branch.objects.count() == 4


def test_other_tenant_data_is_invisible_through_the_api(org_a, org_b):
    client = client_for(org_a.admin)
    listed = client.get("/api/v1/employees/")
    assert listed.status_code == 200
    assert codes(listed) and all(c.startswith("ALP") for c in codes(listed))
    b_emp = org_b.employees["dev1"]
    assert client.get(f"/api/v1/employees/{b_emp.public_id}/").status_code == 404
    assert client.get(f"/api/v1/branches/{org_b.branch.public_id}/").status_code == 404
    patch = client.patch(
        f"/api/v1/employees/{b_emp.public_id}/", {"mobile": "9999999999"}, format="json"
    )
    assert patch.status_code == 404


def test_selecting_another_tenants_company_is_forbidden(org_a, org_b):
    client = client_for(org_a.admin, org_b.company)
    assert client.get("/api/v1/employees/").status_code == 403


def test_employee_own_scope_sees_only_self(org_a):
    dev = org_a.employees["dev1"]
    res = client_for(dev.user).get("/api/v1/employees/")
    assert codes(res) == {dev.employee_code}
    other = org_a.employees["dev2"]
    assert client_for(dev.user).get(f"/api/v1/employees/{other.public_id}/").status_code == 404


def test_manager_team_scope_is_recursive(org_a):
    boss = org_a.employees["boss"]
    res = client_for(boss.user).get("/api/v1/employees/")
    expected = {e.employee_code for k, e in org_a.employees.items()}  # everyone reports up to boss
    assert codes(res) == expected
    mgr = org_a.employees["mgr"]
    res = client_for(mgr.user).get("/api/v1/employees/")
    assert codes(res) == {
        mgr.employee_code,
        org_a.employees["dev1"].employee_code,
        org_a.employees["dev2"].employee_code,
    }


def test_branch_scoped_hr_sees_only_that_branch(org_a):
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.create_user("branchhr@alpha.test", "x", tenant=org_a.tenant)
    grant(user, "hr_manager", org_a.company, scope="branch", branch=org_a.branch2)
    res = client_for(user).get("/api/v1/employees/")
    assert codes(res) == {org_a.employees["dev2"].employee_code}


def test_employee_cannot_create_employees_or_edit_branches(org_a):
    client = client_for(org_a.employees["dev1"].user)
    assert client.post("/api/v1/employees/", {}, format="json").status_code == 403
    res = client.patch(f"/api/v1/branches/{org_a.branch.public_id}/", {"name": "X"}, format="json")
    assert res.status_code == 403


def test_me_lists_effective_permissions(org_a):
    me = client_for(org_a.employees["mgr"].user).get("/api/v1/auth/me/").json()
    assert me["employee"]["employee_code"] == org_a.employees["mgr"].employee_code
    assert set(me["permissions"]["employee.view"]) == {"team", "own"}
    assert "employee.create" not in me["permissions"]


def test_role_assignment_api(org_a):
    client = client_for(org_a.admin)
    dev = org_a.employees["dev1"]
    res = client.post(
        "/api/v1/role-assignments/",
        {"user": str(dev.user.public_id), "role": "finance", "scope": "company"},
        format="json",
    )
    assert res.status_code == 201, res.json()
    assert client_for(dev.user).get("/api/v1/auth/me/").json()["permissions"]["loan.approve"]
    # branch scope needs a branch
    bad = client.post(
        "/api/v1/role-assignments/",
        {"user": str(dev.user.public_id), "role": "hr_manager", "scope": "branch"},
        format="json",
    )
    assert bad.status_code == 400


def test_rls_style_raw_sql_has_no_hidden_cross_tenant_rows(org_a, org_b):
    # sanity: both tenants really exist in the same tables (shared schema)
    with connection.cursor() as cur:
        cur.execute("SELECT count(DISTINCT tenant_id) FROM employees_employee")
        assert cur.fetchone()[0] == 2
    context.set_tenant(org_b.tenant.pk)
    assert not Employee.objects.filter(tenant=org_a.tenant).exists()
