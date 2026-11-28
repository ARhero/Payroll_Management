import re

import pytest
from django.core import mail
from django_otp.oath import TOTP
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.test import APIClient

from apps.core.models import AuditLog, UserSession
from conftest import PASSWORD, client_for

pytestmark = pytest.mark.django_db

LOGIN = "/api/v1/auth/login/"
REFRESH = "/api/v1/auth/refresh/"
ME = "/api/v1/auth/me/"


def login(client, email, password=PASSWORD, **extra):
    return client.post(LOGIN, {"email": email, "password": password, **extra}, format="json")


def refresh(client):
    return client.post(REFRESH, HTTP_X_REFRESH="1")


def test_login_returns_access_and_sets_httponly_refresh_cookie(org_a):
    client = APIClient()
    res = login(client, org_a.admin.email)
    assert res.status_code == 200
    assert "access" in res.json()
    cookie = res.cookies["pr_refresh"]
    assert cookie["httponly"] and cookie["samesite"] == "Strict"
    assert cookie["path"] == "/api/v1/auth/"
    me = client.get(ME, HTTP_AUTHORIZATION=f"Bearer {res.json()['access']}")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["email"] == org_a.admin.email
    assert body["company"]["public_id"] == str(org_a.company.public_id)
    assert "company" in body["permissions"]["employee.view"]
    assert AuditLog.objects.filter(action="login", actor=org_a.admin).exists()


def test_login_email_is_case_insensitive(org_a):
    assert login(APIClient(), org_a.admin.email.upper()).status_code == 200


def test_wrong_password_and_unknown_email_look_the_same(org_a):
    bad = login(APIClient(), org_a.admin.email, "nope-nope-nope")
    unknown = login(APIClient(), "ghost@nowhere.test", "nope-nope-nope")
    assert bad.status_code == unknown.status_code == 401
    assert bad.json()["error"]["code"] == unknown.json()["error"]["code"] == "invalid_credentials"


def test_account_locks_after_repeated_failures(org_a, settings):
    settings.AUTH_MAX_FAILED_LOGINS = 3
    client = APIClient()
    for _ in range(3):
        assert login(client, org_a.admin.email, "wrong-password-x").status_code == 401
    res = login(client, org_a.admin.email)  # correct password, but locked
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "account_locked"


def test_refresh_rotates_and_replay_of_old_token_ends_session(org_a):
    client = APIClient()
    login(client, org_a.admin.email)
    old_cookie = client.cookies["pr_refresh"].value
    first = refresh(client)
    assert first.status_code == 200
    assert client.cookies["pr_refresh"].value != old_cookie
    # attacker replays the old refresh token
    attacker = APIClient()
    attacker.cookies["pr_refresh"] = old_cookie
    assert refresh(attacker).status_code == 401
    # ... which revokes the whole session, so the legitimate client is signed out too
    assert refresh(client).status_code == 401
    assert UserSession.objects.get(user=org_a.admin).revoked_at is not None


def test_refresh_requires_custom_header(org_a):
    client = APIClient()
    login(client, org_a.admin.email)
    assert client.post(REFRESH).status_code == 401


def test_logout_revokes_session_and_access_token(org_a):
    client = APIClient()
    access = login(client, org_a.admin.email).json()["access"]
    assert client.post("/api/v1/auth/logout/", HTTP_X_REFRESH="1").status_code == 204
    assert client.get(ME, HTTP_AUTHORIZATION=f"Bearer {access}").status_code == 401
    assert refresh(client).status_code == 401


def test_sessions_list_and_revoke_other_device(org_a):
    phone, laptop = APIClient(), APIClient()
    phone_access = login(phone, org_a.admin.email).json()["access"]
    laptop_access = login(laptop, org_a.admin.email).json()["access"]
    sessions = laptop.get(
        "/api/v1/auth/sessions/", HTTP_AUTHORIZATION=f"Bearer {laptop_access}"
    ).json()
    assert len(sessions) == 2
    other = next(s for s in sessions if not s["current"])
    res = laptop.delete(
        f"/api/v1/auth/sessions/{other['public_id']}/", HTTP_AUTHORIZATION=f"Bearer {laptop_access}"
    )
    assert res.status_code == 204
    assert phone.get(ME, HTTP_AUTHORIZATION=f"Bearer {phone_access}").status_code == 401


def test_password_change_validates_and_signs_out_other_sessions(org_a):
    other = APIClient()
    other_access = login(other, org_a.admin.email).json()["access"]
    client = client_for(org_a.admin)
    weak = client.post(
        "/api/v1/auth/password/change/",
        {"current_password": PASSWORD, "new_password": "password"},
        format="json",
    )
    assert weak.status_code == 400
    ok = client.post(
        "/api/v1/auth/password/change/",
        {"current_password": PASSWORD, "new_password": "An0ther-Strong-One"},
        format="json",
    )
    assert ok.status_code == 204
    assert other.get(ME, HTTP_AUTHORIZATION=f"Bearer {other_access}").status_code == 401
    assert client.get(ME).status_code == 200  # current session kept


def test_password_reset_flow(org_a):
    res = APIClient().post(
        "/api/v1/auth/password/reset/", {"email": org_a.admin.email}, format="json"
    )
    assert res.status_code == 202
    assert (
        APIClient()
        .post("/api/v1/auth/password/reset/", {"email": "nobody@x.test"}, format="json")
        .status_code
        == 202
    )
    assert len(mail.outbox) == 1
    uid, token = re.search(r"uid=([^&]+)&token=(\S+)", mail.outbox[0].body).groups()
    confirm = APIClient().post(
        "/api/v1/auth/password/reset/confirm/",
        {"uid": uid, "token": token, "new_password": "Brand-New-Pass-77"},
        format="json",
    )
    assert confirm.status_code == 204
    assert login(APIClient(), org_a.admin.email, "Brand-New-Pass-77").status_code == 200
    # link is single-use: password hash changed, token no longer valid
    again = APIClient().post(
        "/api/v1/auth/password/reset/confirm/",
        {"uid": uid, "token": token, "new_password": "Yet-Another-Pass-88"},
        format="json",
    )
    assert again.status_code == 400


def _totp_code(device: TOTPDevice) -> str:
    totp = TOTP(device.bin_key, device.step, device.t0, device.digits, device.drift)
    return f"{totp.token():0{device.digits}d}"


def test_totp_setup_then_login_requires_code(org_a):
    client = client_for(org_a.admin)
    setup = client.post("/api/v1/auth/totp/setup/").json()
    assert setup["otpauth_url"].startswith("otpauth://totp/")
    device = TOTPDevice.objects.get(user=org_a.admin)
    assert client.post("/api/v1/auth/totp/confirm/", {"code": "000000"}).status_code == 400
    device.refresh_from_db()
    device.throttle_reset()  # a failed attempt throttles the next one (brute-force protection)
    assert (
        client.post("/api/v1/auth/totp/confirm/", {"code": _totp_code(device)}).status_code == 204
    )

    res = login(APIClient(), org_a.admin.email)
    assert res.status_code == 401 and res.json()["error"]["code"] == "otp_required"
    res = login(APIClient(), org_a.admin.email, otp="123456")
    assert res.json()["error"]["code"] == "invalid_otp"
    device.refresh_from_db()
    device.throttle_reset(commit=False)
    device.last_t = -1  # allow reuse of the current window in tests
    device.save()
    assert login(APIClient(), org_a.admin.email, otp=_totp_code(device)).status_code == 200


def test_suspended_tenant_cannot_use_api(org_a):
    client = client_for(org_a.admin)
    org_a.tenant.status = "suspended"
    org_a.tenant.save()
    assert client.get(ME).status_code == 401


def test_anonymous_gets_error_envelope():
    res = APIClient().get("/api/v1/employees/")
    assert res.status_code == 401
    assert set(res.json()["error"]) == {"code", "message", "fields"}
