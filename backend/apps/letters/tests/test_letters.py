"""Letter templates: restricted rendering, versions, generation into the document vault."""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError

from apps.employees.models import EmployeeDocument
from apps.letters import services
from apps.letters.models import GeneratedLetter, LetterTemplate
from conftest import client_for

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "body",
    [
        "{% load static %}hi",
        "{% include 'letters/letter.html' %}",
        "{% extends 'x.html' %}",
        "{% if x %}unclosed",
        "{% now 'Y' %}",
    ],
)
def test_template_rules(body: str) -> None:
    with pytest.raises(ValidationError):
        services.check_template(body)


def test_render_escapes_and_loops() -> None:
    html = services.render_body(
        "<p>{{ employee.name }}</p>{% for l in salary_lines %}<i>{{ l.name }}</i>{% empty %}none{% endfor %}",
        {"employee": {"name": "<script>x</script>"}, "salary_lines": [{"name": "Basic"}]},
    )
    assert "&lt;script&gt;" in html and "<i>Basic</i>" in html


def test_money_and_date_formats() -> None:
    assert services.money("1234567.4") == "₹12,34,567"
    assert services.money(999) == "₹999"
    assert services.money(-150000) == "-₹1,50,000"
    assert services.money(None) == ""


def test_versions_and_generation(org_a) -> None:
    company = org_a.company
    services.ensure_defaults(company)
    v1 = LetterTemplate.objects.get(company=company, letter_type="confirmation")
    v2 = services.save_template(
        company,
        letter_type="confirmation",
        name=v1.name,
        subject="Confirmed",
        body="<p>{{ employee.name }} confirmed on {{ confirmation_date }}.</p>",
    )
    v1.refresh_from_db()
    assert (v1.is_active, v2.is_active, v2.version) == (False, True, 2)
    emp = org_a.employees["dev1"]
    letter = services.generate(
        company,
        "confirmation",
        context={"confirmation_date": "01-10-2026"},
        recipient_name=emp.full_name,
        employee=emp,
    )
    assert letter.template == v2 and letter.context["confirmation_date"] == "01-10-2026"
    letter.file.open("rb")
    content = letter.file.read().decode()
    letter.file.close()
    assert "Devi Test confirmed on 01-10-2026" in content and org_a.company.legal_name in content
    doc = EmployeeDocument.objects.get(pk=letter.document_id)
    assert doc.employee == emp and doc.visible_to_employee


def test_letters_api(org_a, org_b) -> None:
    hr = client_for(org_a.employees["hr"].user)
    res = hr.get("/api/v1/letters/templates/")
    assert res.status_code == 200 and {t["letter_type"] for t in res.json()} >= {
        "offer",
        "relieving",
        "transfer",
    }
    assert "employee.name" in hr.get("/api/v1/letters/templates/placeholders/").json()["experience"]
    res = hr.post(
        "/api/v1/letters/templates/preview/", {"body": "Hi {{ candidate.name }}"}, format="json"
    )
    assert res.json()["html"] == "Hi Asha Nayak"
    res = hr.post(
        "/api/v1/letters/templates/",
        {"letter_type": "custom", "name": "Note", "body": "{% load x %}"},
        format="json",
    )
    assert res.status_code == 400
    emp = org_a.employees["dev2"]
    res = hr.post(
        "/api/v1/letters/generate/",
        {"letter_type": "confirmation", "employee": str(emp.public_id)},
        format="json",
    )
    assert res.status_code == 400  # no confirmation date anywhere
    res = hr.post(
        "/api/v1/letters/generate/",
        {
            "letter_type": "confirmation",
            "employee": str(emp.public_id),
            "confirmation_date": "2026-10-01",
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    letter_id = res.json()["public_id"]
    assert hr.get(f"/api/v1/letters/{letter_id}/download/").status_code == 200
    assert client_for(org_a.employees["dev1"].user).get("/api/v1/letters/").status_code == 403
    other = client_for(org_b.admin)
    assert other.get(f"/api/v1/letters/{letter_id}/download/").status_code == 404
    assert other.get("/api/v1/letters/").json()["results"] == []
    assert GeneratedLetter.objects.count() == 1
