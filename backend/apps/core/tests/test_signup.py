"""Self-service sign-up (D-057) and the create_organisation command."""

import re
from datetime import timedelta
from io import StringIO

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import AuditLog, RoleAssignment, SignupRequest, Tenant, User
from apps.org.models import Company
from apps.payroll.models import SalaryStructure

pytestmark = pytest.mark.django_db

SIGNUP = "/api/v1/auth/signup/"
VERIFY = "/api/v1/auth/signup/verify/"
NEW_PASSWORD = "Sunrise-Ledger-2026"


def sign_up(client: APIClient, email: str = "owner@newco.example", **extra: str):
    body = {
        "company_name": "Newco Private Limited",
        "full_name": "Asha Owner",
        "email": email,
        "password": NEW_PASSWORD,
        **extra,
    }
    return client.post(SIGNUP, body, format="json")


def link_token() -> str:
    match = re.search(r"/signup/verify\?token=([\w-]+)", mail.outbox[-1].body)
    assert match, mail.outbox[-1].body
    return match.group(1)


def test_status_reports_whether_signup_is_on(settings):
    client = APIClient()
    assert client.get(SIGNUP).json() == {"enabled": True}
    settings.SIGNUP_ENABLED = False
    assert client.get(SIGNUP).json() == {"enabled": False}


def test_signup_creates_nothing_until_the_email_is_verified():
    client = APIClient()
    res = sign_up(client, email="Owner@Newco.example")
    assert res.status_code == 202
    assert not Tenant.objects.filter(name="Newco Private Limited").exists()
    assert not User.objects.filter(email="owner@newco.example").exists()
    pending = SignupRequest.objects.get()
    assert pending.email == "owner@newco.example"
    assert pending.password_hash != NEW_PASSWORD  # hashed
    token = link_token()
    assert pending.token_hash != token  # only a hash of the token is stored
    assert mail.outbox[-1].to == ["owner@newco.example"]


def test_verifying_creates_the_organisation_and_signs_the_admin_in():
    client = APIClient()
    sign_up(client)
    res = client.post(VERIFY, {"token": link_token()}, format="json")
    assert res.status_code == 201, res.content
    assert "pr_refresh" in res.cookies

    tenant = Tenant.objects.get(name="Newco Private Limited")
    company = Company.all_tenants.get(tenant=tenant)
    admin = User.objects.get(email="owner@newco.example")
    assert admin.tenant_id == tenant.pk and admin.full_name == "Asha Owner"
    assert admin.check_password(NEW_PASSWORD)
    assignment = RoleAssignment.all_tenants.get(user=admin)
    assert (assignment.role.code, assignment.company_id, assignment.scope) == (
        "company_admin",
        company.pk,
        "company",
    )
    # starter configuration is in place
    assert SalaryStructure.all_tenants.filter(company=company, name="Standard").exists()
    assert AuditLog.objects.filter(tenant_id=tenant.pk, action="create").exists()
    pending = SignupRequest.objects.get()
    assert pending.completed_at is not None and pending.password_hash == ""

    me = client.get("/api/v1/auth/me/", HTTP_AUTHORIZATION=f"Bearer {res.json()['access']}")
    assert me.status_code == 200
    assert me.json()["company"]["public_id"] == str(company.public_id)
    assert "company" in me.json()["permissions"]["org.edit"]

    # the new admin can sign in normally afterwards
    login = APIClient().post(
        "/api/v1/auth/login/",
        {"email": "owner@newco.example", "password": NEW_PASSWORD},
        format="json",
    )
    assert login.status_code == 200


def test_new_organisation_cannot_see_other_tenants(org_a):
    client = APIClient()
    sign_up(client)
    access = client.post(VERIFY, {"token": link_token()}, format="json").json()["access"]
    auth = {"HTTP_AUTHORIZATION": f"Bearer {access}"}
    employees = client.get("/api/v1/employees/", **auth).json()
    assert employees["count"] == 0
    companies = client.get("/api/v1/companies/", **auth).json()
    names = [c["legal_name"] for c in companies.get("results", companies)]
    assert names == ["Newco Private Limited"]
    assert org_a.company.legal_name not in str(companies)


def test_link_works_once():
    client = APIClient()
    sign_up(client)
    token = link_token()
    assert client.post(VERIFY, {"token": token}, format="json").status_code == 201
    again = APIClient().post(VERIFY, {"token": token}, format="json")
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_link"
    assert Tenant.objects.filter(name="Newco Private Limited").count() == 1


@pytest.mark.parametrize("token", ["", "not-a-real-token"])
def test_bad_tokens_are_refused(token):
    res = APIClient().post(VERIFY, {"token": token}, format="json")
    assert res.status_code == 400


def test_expired_link_is_refused():
    client = APIClient()
    sign_up(client)
    SignupRequest.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    res = client.post(VERIFY, {"token": link_token()}, format="json")
    assert res.status_code == 400
    assert not Tenant.objects.filter(name="Newco Private Limited").exists()


def test_existing_email_gets_the_same_response_and_a_different_email(org_a):
    res = sign_up(APIClient(), email=org_a.admin.email.upper())
    assert res.status_code == 202
    assert not SignupRequest.objects.exists()
    assert "already have" in mail.outbox[-1].subject
    assert "/signup/verify" not in mail.outbox[-1].body


def test_email_taken_between_signup_and_verify():
    client = APIClient()
    sign_up(client)
    token = link_token()
    sign_up(client)  # second pending sign-up for the same email
    client.post(VERIFY, {"token": link_token()}, format="json")
    res = client.post(VERIFY, {"token": token}, format="json")
    assert res.status_code == 409
    assert Tenant.objects.filter(name="Newco Private Limited").count() == 1


def test_weak_password_is_refused():
    res = sign_up(APIClient(), password="password")
    assert res.status_code == 400
    assert "password" in res.json()["error"]["fields"]
    assert not SignupRequest.objects.exists()


def test_signup_can_be_turned_off(settings):
    settings.SIGNUP_ENABLED = False
    client = APIClient()
    assert sign_up(client).status_code == 403
    assert client.post(VERIFY, {"token": "x"}, format="json").status_code == 403
    assert not mail.outbox


def test_create_organisation_command():
    out = StringIO()
    call_command(
        "create_organisation",
        company="Own Co Private Limited",
        admin_email="admin@ownco.example",
        admin_name="Ravi Admin",
        no_email=True,
        stdout=out,
    )
    assert "/reset-password?uid=" in out.getvalue()
    company = Company.all_tenants.get(legal_name="Own Co Private Limited")
    assert company.tenant.name == "Own Co Private Limited"
    admin = User.objects.get(email="admin@ownco.example")
    assert not admin.has_usable_password()
    assert not mail.outbox
    with pytest.raises(CommandError):
        call_command(
            "create_organisation",
            company="Another",
            admin_email="admin@ownco.example",
            admin_name="X",
            no_email=True,
            stdout=StringIO(),
        )
