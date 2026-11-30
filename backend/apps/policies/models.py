"""Company policies, their versions and employee acknowledgements."""

from __future__ import annotations

from pathlib import PurePath
from uuid import uuid4

from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel


class Policy(CompanyScopedModel):
    title = models.CharField(max_length=150)
    category = models.CharField(max_length=60, blank=True)
    requires_acknowledgement = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["title"]


def policy_path(instance: PolicyVersion, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    p = instance.policy
    return f"tenant/{p.tenant_id}/company/{p.company_id}/policies/{uuid4().hex}{ext}"


class PolicyVersion(models.Model):
    public_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    policy = models.ForeignKey(Policy, on_delete=models.CASCADE, related_name="versions")
    version = models.PositiveIntegerField()
    summary = models.TextField(blank=True, help_text="Plain text shown above the document")
    file = models.FileField(upload_to=policy_path, blank=True)
    effective_from = models.DateField()
    published_at = models.DateTimeField(auto_now_add=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["policy", "version"], name="policy_version_unique")
        ]


class Acknowledgement(models.Model):
    version = models.ForeignKey(
        PolicyVersion, on_delete=models.CASCADE, related_name="acknowledgements"
    )
    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="+")
    acknowledged_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["version", "employee"], name="policy_ack_once")
        ]


class Announcement(CompanyScopedModel):
    """A short notice on employees' Home, optionally for one branch, until it expires."""

    title = models.CharField(max_length=160)
    body = models.TextField(max_length=4000)
    branch = models.ForeignKey(
        "org.Branch", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    published_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True)
    is_pinned = models.BooleanField(default=False)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-is_pinned", "-published_on", "-pk"]
