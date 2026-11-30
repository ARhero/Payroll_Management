"""Notification service: in-app rows + email (SMS/WhatsApp later through the same channel
interface). Templates have code defaults; per-tenant overrides can be added without changing
call sites."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

from apps.core.models import Notification


@dataclass(frozen=True)
class Template:
    title: str
    body: str
    email: bool = True


TEMPLATES: dict[str, Template] = {
    "approval.pending": Template(
        "Approval needed: {title}", "{requester} submitted {title}. Please review it.", True
    ),
    "approval.approved": Template("Approved: {title}", "Your request {title} was approved."),
    "approval.rejected": Template(
        "Rejected: {title}", "Your request {title} was rejected. {comment}"
    ),
    "employee.welcome": Template(
        "Welcome to {company}",
        "Your employee self-service account is ready. Set your password here: {link}",
    ),
    "interview.scheduled": Template(
        "Interview: {candidate} for {opening}",
        "{round} with {candidate} on {when} ({mode}). Add your feedback after the interview.",
    ),
    "exit.submitted": Template(
        "Resignation: {employee}",
        "{employee} submitted a resignation with last working day {last_day}.",
    ),
    "policy.published": Template(
        "Policy to read: {title}",
        "Version {version} of {title} is published. Please read and acknowledge it.",
        False,
    ),
    "announcement.published": Template("Announcement: {title}", "{title}", False),
    "ticket.assigned": Template(
        "Ticket {number}: {subject}", "A helpdesk ticket is assigned to you."
    ),
    "ticket.reply": Template("Reply on {number}", "There is a new reply on {number}: {subject}."),
    "ticket.resolved": Template(
        "Resolved: {number}",
        "{subject} is resolved. Close it with a rating, or reply to reopen it.",
    ),
    "training.nominated": Template(
        "Training: {program}", "You are nominated for {program} on {when}."
    ),
    "import.finished": Template(
        "Import finished: {kind}",
        "{success} rows imported, {errors} rows with errors.",
        False,
    ),
}


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return ""


def render(code: str, ctx: dict[str, Any]) -> tuple[str, str, bool]:
    template = TEMPLATES[code]
    data = _SafeDict(ctx)
    return template.title.format_map(data), template.body.format_map(data), template.email


def notify(
    users: Iterable[Any],
    code: str,
    ctx: dict[str, Any] | None = None,
    *,
    link: str = "",
    email: bool | None = None,
) -> list[Notification]:
    """Create in-app notifications (and queue emails) for each user."""
    title, body, default_email = render(code, ctx or {})
    send_email = default_email if email is None else email
    created: list[Notification] = []
    for user in users:
        if user is None:
            continue
        created.append(
            Notification.objects.create(
                tenant_id=user.tenant_id,
                user=user,
                channel=Notification.Channel.IN_APP,
                template_code=code,
                title=title[:200],
                body=body,
                link=link,
                payload=ctx or {},
                status=Notification.Status.SENT,
            )
        )
        if send_email and user.email:
            mail = Notification.objects.create(
                tenant_id=user.tenant_id,
                user=user,
                channel=Notification.Channel.EMAIL,
                template_code=code,
                title=title[:200],
                body=body + (f"\n\n{settings.FRONTEND_URL}{link}" if link else ""),
                link=link,
                payload=ctx or {},
            )
            from apps.core.tasks import deliver_email

            transaction.on_commit(_deliver_later(mail.pk, deliver_email))
    return created


def _deliver_later(pk: int, task: Any) -> Any:
    def run() -> None:
        task.delay(pk)

    return run


def send_email_now(to: list[str], subject: str, body: str) -> None:
    """Transactional mail that must not depend on a notification row (password reset)."""
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, to, fail_silently=False)
