"""Security sweep over every parameter-free GET endpoint in /api/v1/ (Phase 8 hardening):

- anonymous callers are refused (except the few public endpoints listed below);
- an admin of another tenant never sees this tenant's employees;
- an employee with self-service rights never sees another employee's identifiers, except on the
  company directory endpoints listed below (by design: org chart, celebrations, approvals);
- API responses are not cacheable.
"""

from __future__ import annotations

import re
from decimal import Decimal

import pytest
from django.urls import URLPattern, URLResolver, get_resolver

from apps.helpdesk import services as helpdesk
from apps.helpdesk.models import Category
from apps.payroll import services as payroll
from apps.payroll.tests.conftest import close_month, payroll_org  # noqa: F401
from conftest import client_for

pytestmark = pytest.mark.django_db

# API documentation (generating it runs fake views) is covered by its own settings, not here
SKIP = ("/api/v1/schema", "/api/v1/docs", "/api/v1/redoc")
PUBLIC = {
    "/api/v1/",
    "/api/v1/health/",
    "/api/v1/schema/",
    "/api/v1/docs/",
    "/api/v1/auth/csrf/",
}
# endpoints that list colleagues by design for any member of the company
DIRECTORY = {
    "/api/v1/org-chart/",
    "/api/v1/celebrations/",
    "/api/v1/employees/directory/",
}


def api_paths() -> list[str]:
    out: list[str] = []

    def walk(patterns: list, prefix: str) -> None:
        for p in patterns:
            route = str(p.pattern)
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + route)
            elif isinstance(p, URLPattern):
                full = prefix + route
                if "<" in full or "(?P" in full or "format" in full:
                    continue
                path = "/" + re.sub(r"[\^\$]|\\Z", "", full).replace("\\.", ".")
                if path.startswith("/api/v1/") and not path.startswith(SKIP):
                    out.append(path)

    walk(get_resolver().url_patterns, "")
    return sorted(set(out))


@pytest.fixture
def data(payroll_org):  # noqa: F811
    org = payroll_org
    close_month(org, 2026, 8)
    run = payroll.process_run(payroll.create_run(org.company, 2026, 8))
    payroll.lock_run(payroll.review_run(run))
    helpdesk.ensure_categories(org.company)
    dev2 = org.employees["dev2"]
    helpdesk.raise_ticket(
        dev2,
        dev2.user,
        category=Category.objects.filter(company=org.company).first(),
        subject="Salary question",
        description="x",
        priority="low",
    )
    return org


def test_every_endpoint_is_enumerated():
    paths = api_paths()
    assert len(paths) > 100
    assert "/api/v1/reports/" in paths and "/api/v1/dashboards/hr/" in paths


def test_anonymous_is_refused_everywhere(client, data):
    allowed_statuses = {401, 403, 405}
    leaks = []
    for path in api_paths():
        if path in PUBLIC or path.startswith("/api/v1/public/") or path.startswith("/api/v1/auth/"):
            continue
        res = client.get(path)
        if res.status_code not in allowed_statuses:
            leaks.append((path, res.status_code))
    assert leaks == []


def test_other_tenant_sees_nothing(data, org_b):
    org = data
    outsider = client_for(org_b.admin)
    secrets = {str(e.public_id) for e in org.employees.values()} | {
        e.employee_code for e in org.employees.values()
    }
    leaks = []
    for path in api_paths():
        res = outsider.get(path)
        if res.status_code != 200 or not res.get("Content-Type", "").startswith("application/json"):
            continue
        body = res.content.decode()
        found = [s for s in secrets if s in body]
        if found:
            leaks.append((path, found[:2]))
    assert leaks == []


def test_employee_sees_only_themselves(data):
    org = data
    me = org.employees["dev1"]
    client = client_for(me.user)
    others = [e for k, e in org.employees.items() if k != "dev1" and k != "mgr"]
    # their manager's name/id appears on their own profile by design; check everyone else
    secrets = {str(e.public_id) for e in others}
    leaks = []
    for path in api_paths():
        if path in DIRECTORY:
            continue
        res = client.get(path)
        if res.status_code != 200 or not res.get("Content-Type", "").startswith("application/json"):
            continue
        body = res.content.decode()
        found = [s for s in secrets if s in body]
        if found:
            leaks.append(path)
    assert leaks == []


def test_api_responses_are_not_cached(data):
    client = client_for(data.employees["hr"].user)
    res = client.get("/api/v1/employees/")
    assert res["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in res["Content-Security-Policy"]
    assert res["X-Content-Type-Options"] == "nosniff"


def test_money_is_never_a_float_in_reports(data):
    from django.contrib.auth import get_user_model

    from conftest import grant

    user = get_user_model().objects.create_user("pay@alpha.test", "x", tenant=data.tenant)
    grant(user, "payroll_admin", data.company)
    client = client_for(user)
    body = client.post(
        "/api/v1/reports/salary_register/run/", {"filters": {"month": "2026-08"}}, format="json"
    ).json()
    assert _floats(body) == []
    assert Decimal(body["totals"]["net"]) > 0


def _floats(value, path="$"):
    out = []
    if isinstance(value, float):
        out.append(path)
    elif isinstance(value, dict):
        for k, v in value.items():
            out += _floats(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            out += _floats(v, f"{path}[{i}]")
    return out
