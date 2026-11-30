"""Helpdesk tickets: SLA due times, assignment, public replies and internal notes, resolution,
employee confirmation with CSAT, auto-close."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core import audit, notifications
from apps.employees.models import Employee
from apps.org.models import Company

from .models import DEFAULT_SLA, Category, Comment, HelpdeskSettings, Priority, Ticket

DEFAULT_CATEGORIES = [
    "Payroll and payslips",
    "Leave and attendance",
    "Tax and declarations",
    "IT and access",
    "Policies and benefits",
    "Other",
]
ATTACH_TYPES = {
    ".pdf": b"%PDF",
    ".png": b"\x89PNG",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
}


def settings_for(company: Company) -> HelpdeskSettings:
    obj, _ = HelpdeskSettings.objects.get_or_create(
        company=company, defaults={"tenant_id": company.tenant_id, "sla_hours": DEFAULT_SLA}
    )
    return obj


def ensure_categories(company: Company) -> None:
    if not Category.objects.filter(company=company).exists():
        Category.objects.bulk_create(
            Category(tenant_id=company.tenant_id, company=company, name=n)
            for n in DEFAULT_CATEGORIES
        )


def sla_hours(settings: HelpdeskSettings, priority: str) -> tuple[int, int]:
    table = {**DEFAULT_SLA, **(settings.sla_hours or {})}
    row = table.get(priority) or DEFAULT_SLA[Priority.MEDIUM]
    return int(row["response"]), int(row["resolution"])


def check_attachment(upload: Any) -> None:
    name = (upload.name or "").lower()
    ext = name[name.rfind(".") :] if "." in name else ""
    if ext not in ATTACH_TYPES:
        raise ValidationError({"attachment": "Attach a PDF, PNG or JPG."})
    if (upload.size or 0) > 5 * 1024 * 1024:
        raise ValidationError({"attachment": "The file must be 5 MB or smaller."})
    head = upload.read(4)
    upload.seek(0)
    if not head.startswith(ATTACH_TYPES[ext][:4]):
        raise ValidationError({"attachment": "The file content does not match its type."})


@transaction.atomic
def raise_ticket(
    employee: Employee,
    user: Any,
    *,
    category: Category,
    subject: str,
    description: str,
    priority: str = Priority.MEDIUM,
    attachment: Any = None,
) -> Ticket:
    if category.company_id != employee.company_id or not category.is_active:
        raise ValidationError({"category": "Choose a category."})
    if priority not in Priority.values:
        raise ValidationError({"priority": "Unknown priority."})
    if not subject.strip() or not description.strip():
        raise ValidationError({"subject": "Add a subject and a description."})
    settings = HelpdeskSettings.objects.select_for_update().get(
        pk=settings_for(employee.company).pk
    )
    number = f"HD-{settings.next_number:05d}"
    settings.next_number += 1
    settings.save(update_fields=["next_number", "updated_at"])
    now = timezone.now()
    response, resolution = sla_hours(settings, priority)
    ticket = Ticket.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        number=number,
        employee=employee,
        category=category,
        subject=subject[:200],
        description=description,
        priority=priority,
        assignee=category.default_assignee,
        response_due=now + dt.timedelta(hours=response),
        resolution_due=now + dt.timedelta(hours=resolution),
    )
    if attachment is not None:
        add_comment(ticket, user, "Attachment", attachment=attachment, internal=False, staff=False)
    if ticket.assignee:
        notifications.notify(
            [ticket.assignee],
            "ticket.assigned",
            {"number": number, "subject": ticket.subject},
            link=f"/helpdesk/{ticket.public_id}",
        )
    audit.record("create", ticket, after={"number": number, "priority": priority})
    return ticket


@transaction.atomic
def add_comment(
    ticket: Ticket, user: Any, body: str, *, internal: bool, staff: bool, attachment: Any = None
) -> Comment:
    if ticket.status == Ticket.Status.CLOSED:
        raise ValidationError("This ticket is closed.")
    if internal and not staff:
        raise ValidationError("Only HR can add internal notes.")
    if not body.strip() and attachment is None:
        raise ValidationError({"body": "Write a message."})
    if attachment is not None:
        check_attachment(attachment)
    c = Comment(ticket=ticket, author=user, body=body, is_internal=internal)
    if attachment is not None:
        c.attachment.save(attachment.name, attachment, save=False)
    c.save()
    now = timezone.now()
    if staff and not internal:
        if ticket.first_responded_at is None:
            ticket.first_responded_at = now
        if ticket.status == Ticket.Status.OPEN:
            ticket.status = Ticket.Status.IN_PROGRESS
        if ticket.employee.user:
            notifications.notify(
                [ticket.employee.user],
                "ticket.reply",
                {"number": ticket.number, "subject": ticket.subject},
                link=f"/me/helpdesk/{ticket.public_id}",
            )
    elif not staff:
        if ticket.status in (Ticket.Status.WAITING, Ticket.Status.RESOLVED):
            ticket.status = Ticket.Status.IN_PROGRESS  # the employee replied: back to HR
            ticket.resolved_at = None
        if ticket.assignee:
            notifications.notify(
                [ticket.assignee],
                "ticket.reply",
                {"number": ticket.number, "subject": ticket.subject},
                link=f"/helpdesk/{ticket.public_id}",
                email=False,
            )
    ticket.save()
    return c


@transaction.atomic
def assign(ticket: Ticket, user: Any, assignee: Any) -> Ticket:
    if ticket.status == Ticket.Status.CLOSED:
        raise ValidationError("This ticket is closed.")
    before = ticket.assignee_id
    ticket.assignee = assignee
    ticket.save(update_fields=["assignee", "updated_at"])
    if assignee:
        notifications.notify(
            [assignee],
            "ticket.assigned",
            {"number": ticket.number, "subject": ticket.subject},
            link=f"/helpdesk/{ticket.public_id}",
        )
    audit.record(
        "assign",
        ticket,
        before={"assignee": before},
        after={"assignee": getattr(assignee, "pk", None)},
    )
    return ticket


STAFF_MOVES: dict[str, set[str]] = {
    Ticket.Status.OPEN: {Ticket.Status.IN_PROGRESS, Ticket.Status.WAITING, Ticket.Status.RESOLVED},
    Ticket.Status.IN_PROGRESS: {Ticket.Status.WAITING, Ticket.Status.RESOLVED},
    Ticket.Status.WAITING: {Ticket.Status.IN_PROGRESS, Ticket.Status.RESOLVED},
    Ticket.Status.RESOLVED: {Ticket.Status.IN_PROGRESS, Ticket.Status.CLOSED},
}


@transaction.atomic
def set_status(ticket: Ticket, status: str, user: Any) -> Ticket:
    if status not in STAFF_MOVES.get(ticket.status, set()):
        raise ValidationError(
            {"status": f"Cannot move a {ticket.get_status_display().lower()} ticket to {status}."}
        )
    before = ticket.status
    ticket.status = status
    now = timezone.now()
    if status == Ticket.Status.RESOLVED:
        ticket.resolved_at = now
        ticket.first_responded_at = ticket.first_responded_at or now
        if ticket.employee.user:
            notifications.notify(
                [ticket.employee.user],
                "ticket.resolved",
                {"number": ticket.number, "subject": ticket.subject},
                link=f"/me/helpdesk/{ticket.public_id}",
            )
    if status == Ticket.Status.CLOSED:
        ticket.closed_at = now
    ticket.save()
    audit.record("status", ticket, before={"status": before}, after={"status": status})
    return ticket


@transaction.atomic
def confirm(ticket: Ticket, rating: int, comment: str) -> Ticket:
    """Employee closes a resolved ticket with a satisfaction rating (1-5)."""
    if ticket.status != Ticket.Status.RESOLVED:
        raise ValidationError("Only a resolved ticket can be closed.")
    if not 1 <= rating <= 5:
        raise ValidationError({"csat": "Rate 1 to 5."})
    ticket.status = Ticket.Status.CLOSED
    ticket.closed_at = timezone.now()
    ticket.csat, ticket.csat_comment = rating, comment[:500]
    ticket.save()
    audit.record("close", ticket, after={"csat": rating})
    return ticket


def reopen(ticket: Ticket) -> Ticket:
    if ticket.status != Ticket.Status.RESOLVED:
        raise ValidationError("Only a resolved ticket can be reopened.")
    ticket.status = Ticket.Status.IN_PROGRESS
    ticket.resolved_at = None
    ticket.save(update_fields=["status", "resolved_at", "updated_at"])
    return ticket


def sla_state(ticket: Ticket, now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or timezone.now()
    responded = ticket.first_responded_at
    resolved = ticket.resolved_at
    return {
        "response_breached": (responded or now) > ticket.response_due,
        "resolution_breached": (resolved or now) > ticket.resolution_due,
    }


def auto_close(company: Company, now: dt.datetime | None = None) -> int:
    now = now or timezone.now()
    days = settings_for(company).auto_close_days
    qs = Ticket.objects.filter(
        company=company,
        status=Ticket.Status.RESOLVED,
        resolved_at__lt=now - dt.timedelta(days=days),
    )
    return qs.update(status=Ticket.Status.CLOSED, closed_at=now)
