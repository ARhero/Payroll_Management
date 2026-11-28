"""Shared fixtures. `world` builds two tenants so every API test can assert isolation."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

import pytest
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.core import context
from apps.core.models import Role, RoleAssignment, Tenant, User, UserSession

PASSWORD = "Str0ng-Test-Passw0rd"


@pytest.fixture(autouse=True)
def _system_context():
    """Tests start in system context (as management commands do)."""
    context.set_tenant(context.UNSET)
    context.set_company(None)
    context.set_meta(context.RequestMeta())
    yield
    context.set_tenant(context.UNSET)


@pytest.fixture(autouse=True)
def _celery_eager(settings):
    settings.CELERY_TASK_ALWAYS_EAGER = True


def grant(
    user: User, role_code: str, company: Any, scope: str = "company", **kw: Any
) -> RoleAssignment:
    return RoleAssignment.all_tenants.create(
        tenant_id=company.tenant_id,
        user=user,
        role=Role.objects.get(code=role_code, tenant=None),
        company=company,
        scope=scope,
        **kw,
    )


def token_for(user: User) -> str:
    session = UserSession.objects.create(
        user=user, refresh_jti="", expires_at=timezone.now() + dt.timedelta(days=1)
    )
    refresh = RefreshToken.for_user(user)
    refresh["sid"] = str(session.public_id)
    session.refresh_jti = refresh["jti"]
    session.save()
    return str(refresh.access_token)


def client_for(user: User, company: Any | None = None) -> APIClient:
    client = APIClient()
    headers = {"HTTP_AUTHORIZATION": f"Bearer {token_for(user)}"}
    if company is not None:
        headers["HTTP_X_COMPANY_ID"] = str(company.public_id)
    client.credentials(**headers)
    return client


@dataclass
class Org:
    tenant: Tenant
    company: Any
    branch: Any
    branch2: Any
    dept: Any
    dept2: Any
    designation: Any
    admin: User
    employees: dict[str, Any] = field(default_factory=dict)


def build_org(slug: str) -> Org:
    from apps.employees import services
    from apps.org.models import Branch, Company, Department, Designation

    tenant = Tenant.objects.create(name=slug.title(), slug=slug)
    company = Company.all_tenants.create(
        tenant=tenant, legal_name=f"{slug} Pvt Ltd", employee_code_prefix=slug[:3].upper()
    )
    branch = Branch.all_tenants.create(
        tenant=tenant, company=company, name="Bhubaneswar", code="BBS", state_id="OD"
    )
    branch2 = Branch.all_tenants.create(
        tenant=tenant, company=company, name="Pune", code="PUN", state_id="MH"
    )
    dept = Department.all_tenants.create(
        tenant=tenant, company=company, name="Engineering", code="ENG"
    )
    dept2 = Department.all_tenants.create(
        tenant=tenant, company=company, name="Finance", code="FIN"
    )
    designation = Designation.all_tenants.create(tenant=tenant, company=company, name="Engineer")
    admin = User.objects.create_user(
        f"admin@{slug}.test", PASSWORD, tenant=tenant, full_name="Admin"
    )
    grant(admin, "company_admin", company)
    org = Org(tenant, company, branch, branch2, dept, dept2, designation, admin)

    def emp(
        key: str, first: str, manager: Any = None, branch: Any = branch, dept: Any = dept, **kw: Any
    ) -> Any:
        e = services.create_employee(
            company,
            {
                "first_name": first,
                "last_name": "Test",
                "gender": "female",
                "date_of_joining": dt.date(2024, 4, 1),
                "work_email": f"{key}@{slug}.test",
                "branch": branch,
                "department": dept,
                "designation": designation,
                "reporting_manager": manager,
                **kw,
            },
            login_email=f"{key}@{slug}.test",
            send_invite=False,
        )
        e.user.set_password(PASSWORD)
        e.user.save()
        org.employees[key] = e
        return e

    boss = emp("boss", "Bina")
    mgr = emp("mgr", "Manas", manager=boss)
    emp("dev1", "Devi", manager=mgr)
    emp("dev2", "Dinesh", manager=mgr, branch=branch2)
    emp("fin1", "Farah", manager=boss, dept=dept2)
    hr = emp("hr", "Hema", manager=boss)
    grant(hr.user, "hr_manager", company)
    return org


@pytest.fixture
def org_a(db) -> Org:
    return build_org("alpha")


@pytest.fixture
def org_b(db) -> Org:
    return build_org("bravo")
