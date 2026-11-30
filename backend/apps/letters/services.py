"""Letter templates and generation.

Templates use a restricted Django template engine: only variable output and if/for blocks are
allowed (no load/include/extends), autoescaping is on, and the context holds plain values only
(never model instances), so a template cannot reach data it was not given (D-041).
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.template import Context, Engine, TemplateSyntaxError
from django.template.loader import render_to_string
from django.utils import timezone

from apps.core import audit, pdf
from apps.employees.models import Employee, EmployeeDocument
from apps.org.models import Company

from .models import GeneratedLetter, LetterTemplate, LetterType

ENGINE = Engine(
    debug=False,
    libraries={},
    builtins=["django.template.defaultfilters", "django.template.defaulttags"],
    autoescape=True,
)
ALLOWED_TAGS = {"if", "elif", "else", "endif", "for", "empty", "endfor"}
TAG_RE = re.compile(r"{%-?\s*(\w+)")

COMMON = [
    "company.name",
    "company.address",
    "today",
    "employee.name",
    "employee.first_name",
    "employee.code",
    "employee.designation",
    "employee.department",
    "employee.branch",
    "employee.date_of_joining",
    "employee.email",
    "employee.manager",
]
PLACEHOLDERS: dict[str, list[str]] = {
    LetterType.OFFER: [
        "company.name",
        "company.address",
        "today",
        "candidate.name",
        "offer.designation",
        "offer.department",
        "offer.branch",
        "offer.joining_date",
        "offer.annual_ctc",
        "offer.valid_until",
        "salary_lines (list: name, monthly, annual)",
    ],
    LetterType.APPOINTMENT: [*COMMON, "salary.annual_ctc", "salary_lines (list)"],
    LetterType.CONFIRMATION: [*COMMON, "confirmation_date"],
    LetterType.INCREMENT: [
        *COMMON,
        "increment.old_ctc",
        "increment.new_ctc",
        "increment.effective_from",
        "salary_lines (list)",
    ],
    LetterType.TRANSFER: [
        *COMMON,
        "transfer.from_branch",
        "transfer.to_branch",
        "transfer.from_department",
        "transfer.to_department",
        "transfer.effective_from",
    ],
    LetterType.EXPERIENCE: [*COMMON, "exit.last_working_day"],
    LetterType.RELIEVING: [*COMMON, "exit.last_working_day", "exit.resignation_date"],
    LetterType.FNF: [
        *COMMON,
        "exit.last_working_day",
        "fnf.lines (list: label, kind, amount)",
        "fnf.net_payable",
        "fnf.net_payable_words",
    ],
    LetterType.CUSTOM: COMMON,
}
VAULT_TYPES: dict[str, str] = {
    LetterType.OFFER: EmployeeDocument.DocType.OFFER_LETTER,
    LetterType.APPOINTMENT: EmployeeDocument.DocType.APPOINTMENT_LETTER,
    LetterType.EXPERIENCE: EmployeeDocument.DocType.EXPERIENCE,
}


def check_template(body: str) -> None:
    bad = set(TAG_RE.findall(body)) - ALLOWED_TAGS
    if bad:
        raise ValidationError(
            {"body": f"Only if/for blocks are allowed (found: {', '.join(sorted(bad))})."}
        )
    try:
        ENGINE.from_string(body)
    except TemplateSyntaxError as exc:
        raise ValidationError({"body": f"Template error: {exc}"}) from exc


def render_body(body: str, context: dict[str, Any]) -> str:
    check_template(body)
    return ENGINE.from_string(body).render(Context(context))


# ---------------------------------------------------------------------------- templates
@transaction.atomic
def save_template(
    company: Company, *, letter_type: str, name: str, body: str, subject: str = "", user: Any = None
) -> LetterTemplate:
    """Create a template, or a new version of an existing one (same type and name)."""
    if letter_type not in LetterType.values:
        raise ValidationError({"letter_type": "Unknown letter type."})
    check_template(body)
    current = (
        LetterTemplate.objects.select_for_update()
        .filter(company=company, letter_type=letter_type, name=name)
        .order_by("-version")
        .first()
    )
    if current is not None:
        LetterTemplate.objects.filter(company=company, letter_type=letter_type, name=name).update(
            is_active=False
        )
    tpl = LetterTemplate.objects.create(
        tenant_id=company.tenant_id,
        company=company,
        letter_type=letter_type,
        name=name,
        subject=subject,
        body=body,
        version=(current.version + 1) if current else 1,
        created_by=user,
    )
    audit.record("create", tpl, after={"type": letter_type, "name": name, "version": tpl.version})
    return tpl


def active_template(company: Company, letter_type: str) -> LetterTemplate:
    tpl = (
        LetterTemplate.objects.filter(company=company, letter_type=letter_type, is_active=True)
        .order_by("name")
        .first()
    )
    if tpl is None:
        ensure_defaults(company)
        tpl = LetterTemplate.objects.filter(
            company=company, letter_type=letter_type, is_active=True
        ).first()
    if tpl is None:
        raise ValidationError({"letter_type": f"No active {letter_type} template."})
    return tpl


# ---------------------------------------------------------------------------- context
def money(value: Decimal | int | str | None) -> str:
    """₹ with Indian digit grouping, whole rupees (letters show rounded amounts)."""
    if value is None:
        return ""
    amount = Decimal(value).quantize(Decimal("1"))
    sign = "-" if amount < 0 else ""
    digits = str(abs(int(amount)))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return f"{sign}₹{digits}"


def date(value: dt.date | None) -> str:
    return value.strftime("%d-%m-%Y") if value else ""


def company_context(company: Company) -> dict[str, Any]:
    return {
        "name": company.legal_name,
        "address": ", ".join(str(v) for v in (company.registered_address or {}).values() if v),
    }


def employee_context(employee: Employee) -> dict[str, Any]:
    manager = employee.reporting_manager
    return {
        "name": employee.full_name,
        "first_name": employee.first_name,
        "code": employee.employee_code,
        "designation": employee.designation.name if employee.designation_id else "",
        "department": employee.department.name if employee.department_id else "",
        "branch": employee.branch.name if employee.branch_id else "",
        "date_of_joining": date(employee.date_of_joining),
        "email": employee.work_email or "",
        "manager": manager.full_name if manager else "",
    }


def base_context(company: Company, employee: Employee | None = None) -> dict[str, Any]:
    ctx: dict[str, Any] = {"company": company_context(company), "today": date(timezone.localdate())}
    if employee is not None:
        ctx["employee"] = employee_context(employee)
    return ctx


# ---------------------------------------------------------------------------- generate
@transaction.atomic
def generate(
    company: Company,
    letter_type: str,
    *,
    context: dict[str, Any],
    recipient_name: str,
    employee: Employee | None = None,
    source: dict[str, Any] | None = None,
    template: LetterTemplate | None = None,
    user: Any = None,
) -> GeneratedLetter:
    tpl = template or active_template(company, letter_type)
    if tpl.company_id != company.pk:
        raise ValidationError({"template": "Unknown template."})
    full = {**base_context(company, employee), **context}
    body = render_body(tpl.body, full)
    subject = render_body(tpl.subject, full) if tpl.subject else ""
    html = render_to_string(
        "letters/letter.html",
        {"company": full["company"], "today": full["today"], "subject": subject, "body": body},
    )
    rendered = pdf.render(html)
    letter = GeneratedLetter(
        tenant_id=company.tenant_id,
        company=company,
        template=tpl,
        letter_type=tpl.letter_type,
        employee=employee,
        recipient_name=recipient_name,
        source=source or {},
        context=full,
        content_type=rendered.content_type,
        issued_on=timezone.localdate(),
        created_by=user,
    )
    slug = (employee.employee_code if employee else recipient_name.split()[0]).lower()
    letter.file.save(
        f"{tpl.letter_type}-{slug}{rendered.extension}", ContentFile(rendered.content), save=False
    )
    letter.save()
    file_name = (letter.file.name or "letter").rsplit("/", 1)[-1]
    if employee is not None:
        doc = EmployeeDocument(
            tenant_id=company.tenant_id,
            company=company,
            employee=employee,
            doc_type=VAULT_TYPES.get(tpl.letter_type, EmployeeDocument.DocType.OTHER),
            title=f"{tpl.get_letter_type_display()} letter ({date(letter.issued_on)})",
            original_name=file_name,
            content_type=rendered.content_type,
            size_bytes=len(rendered.content),
            verification_status=EmployeeDocument.Verification.VERIFIED,
            visible_to_employee=True,
        )
        doc.file.save(file_name, ContentFile(rendered.content), save=False)
        doc.save()
        letter.document = doc
        letter.save(update_fields=["document", "updated_at"])
    audit.record(
        "generate",
        letter,
        after={
            "type": tpl.letter_type,
            "template_version": tpl.version,
            "recipient": recipient_name,
        },
    )
    return letter


# ---------------------------------------------------------------------------- defaults
SIGN = "<p>For {{ company.name }}</p><p><br>Authorised signatory</p>"

DEFAULTS: dict[str, tuple[str, str, str]] = {
    LetterType.OFFER: (
        "Standard offer",
        "Offer of employment",
        "<p>Dear {{ candidate.name }},</p><p>We are pleased to offer you the position of <strong>{{ offer.designation }}</strong> "
        "in our {{ offer.department }} team at {{ offer.branch }}, joining on {{ offer.joining_date }}.</p>"
        "<p>Your annual cost to company will be {{ offer.annual_ctc }}, as below:</p>"
        '<table>{% for l in salary_lines %}<tr><td>{{ l.name }}</td><td class="n">{{ l.monthly }} a month</td><td class="n">{{ l.annual }} a year</td></tr>{% endfor %}</table>'
        "<p>Please accept this offer by {{ offer.valid_until }}.</p>" + SIGN,
    ),
    LetterType.APPOINTMENT: (
        "Standard appointment",
        "Letter of appointment",
        "<p>Dear {{ employee.name }},</p><p>You are appointed as {{ employee.designation }} ({{ employee.department }}, {{ employee.branch }}) "
        "with effect from {{ employee.date_of_joining }}, reporting to {{ employee.manager|default:'your manager' }}. Your employee code is {{ employee.code }}.</p>"
        "<p>Your annual cost to company is {{ salary.annual_ctc }}.</p><p>Your service is governed by the company's policies as amended from time to time.</p>"
        + SIGN,
    ),
    LetterType.CONFIRMATION: (
        "Standard confirmation",
        "Confirmation of employment",
        "<p>Dear {{ employee.name }},</p><p>We are pleased to confirm your employment as {{ employee.designation }} with effect from {{ confirmation_date }}.</p>"
        + SIGN,
    ),
    LetterType.INCREMENT: (
        "Standard increment",
        "Salary revision",
        "<p>Dear {{ employee.name }},</p><p>Your annual cost to company is revised from {{ increment.old_ctc }} to "
        "<strong>{{ increment.new_ctc }}</strong> with effect from {{ increment.effective_from }}.</p>"
        + SIGN,
    ),
    LetterType.TRANSFER: (
        "Standard transfer",
        "Transfer",
        "<p>Dear {{ employee.name }},</p><p>You are transferred from {{ transfer.from_branch }} ({{ transfer.from_department }}) to "
        "<strong>{{ transfer.to_branch }}</strong> ({{ transfer.to_department }}) with effect from {{ transfer.effective_from }}.</p>"
        + SIGN,
    ),
    LetterType.EXPERIENCE: (
        "Standard experience",
        "Experience certificate",
        "<p>To whom it may concern,</p><p>This is to certify that {{ employee.name }} ({{ employee.code }}) worked with us from "
        "{{ employee.date_of_joining }} to {{ exit.last_working_day }}, last as {{ employee.designation }}.</p><p>We wish them well.</p>"
        + SIGN,
    ),
    LetterType.RELIEVING: (
        "Standard relieving",
        "Relieving letter",
        "<p>Dear {{ employee.name }},</p><p>With reference to your resignation dated {{ exit.resignation_date }}, you are relieved of your duties "
        "at the close of business on {{ exit.last_working_day }}.</p>" + SIGN,
    ),
    LetterType.FNF: (
        "Standard F&F statement",
        "Full and final settlement",
        "<p>{{ employee.name }} ({{ employee.code }}), last working day {{ exit.last_working_day }}.</p>"
        '<table>{% for l in fnf.lines %}<tr><td>{{ l.label }}</td><td>{{ l.kind }}</td><td class="n">{{ l.amount }}</td></tr>{% endfor %}'
        '<tr><td><strong>Net payable</strong></td><td></td><td class="n"><strong>{{ fnf.net_payable }}</strong></td></tr></table>'
        "<p>{{ fnf.net_payable_words }}</p>" + SIGN,
    ),
}


def ensure_defaults(company: Company) -> None:
    for letter_type, (name, subject, body) in DEFAULTS.items():
        if not LetterTemplate.objects.filter(company=company, letter_type=letter_type).exists():
            LetterTemplate.objects.create(
                tenant_id=company.tenant_id,
                company=company,
                letter_type=letter_type,
                name=name,
                subject=subject,
                body=body,
            )
