"""HR helpdesk: categories, tickets with SLA timers, comments (public and internal), CSAT."""

from __future__ import annotations

from pathlib import PurePath
from uuid import uuid4

from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel

DEFAULT_SLA = {  # hours; company policy, editable in helpdesk settings
    "low": {"response": 48, "resolution": 120},
    "medium": {"response": 24, "resolution": 72},
    "high": {"response": 8, "resolution": 24},
    "urgent": {"response": 2, "resolution": 8},
}


class HelpdeskSettings(CompanyScopedModel):
    sla_hours = models.JSONField(default=dict, help_text="priority -> {response, resolution} hours")
    auto_close_days = models.PositiveSmallIntegerField(
        default=5, help_text="Close resolved tickets after"
    )
    next_number = models.PositiveIntegerField(default=1)

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["company"], name="helpdesk_settings_company")
        ]


class Category(CompanyScopedModel):
    name = models.CharField(max_length=80)
    default_assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["name"]


class Priority(models.TextChoices):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class Ticket(CompanyScopedModel):
    class Status(models.TextChoices):
        OPEN = "open"
        IN_PROGRESS = "in_progress", "In progress"
        WAITING = "waiting", "Waiting on employee"
        RESOLVED = "resolved"
        CLOSED = "closed"

    number = models.CharField(max_length=20)
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="tickets"
    )
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="tickets")
    subject = models.CharField(max_length=200)
    description = models.TextField()
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    response_due = models.DateTimeField()
    resolution_due = models.DateTimeField()
    first_responded_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    csat = models.PositiveSmallIntegerField(null=True, blank=True)
    csat_comment = models.CharField(max_length=500, blank=True)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="ticket_number_unique")
        ]


def attachment_path(instance: Comment, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    t = instance.ticket
    return f"tenant/{t.tenant_id}/company/{t.company_id}/helpdesk/{uuid4().hex}{ext}"


class Comment(models.Model):
    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    body = models.TextField()
    is_internal = models.BooleanField(default=False, help_text="HR-only note")
    attachment = models.FileField(upload_to=attachment_path, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
