from __future__ import annotations

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import models

from .base import CompanyScopedModel


class ApprovalWorkflow(CompanyScopedModel):
    """Configured approval chain for a module in a company. The active workflow with the
    highest `min_amount` not above the request amount wins; none -> module default steps."""

    module = models.CharField(max_length=40)
    name = models.CharField(max_length=100)
    min_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "core_approval_workflow"


class ApproverType(models.TextChoices):
    REPORTING_MANAGER = "reporting_manager"
    SKIP_LEVEL_MANAGER = "skip_level_manager"
    ROLE = "role"
    USER = "user"


class ApprovalStep(models.Model):
    workflow = models.ForeignKey(ApprovalWorkflow, on_delete=models.CASCADE, related_name="steps")
    sequence = models.PositiveSmallIntegerField()
    approver_type = models.CharField(max_length=30, choices=ApproverType.choices)
    role = models.ForeignKey("core.Role", null=True, blank=True, on_delete=models.PROTECT)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    sla_hours = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        db_table = "core_approval_step"
        ordering = ["sequence"]
        constraints = [
            models.UniqueConstraint(fields=["workflow", "sequence"], name="uniq_workflow_step")
        ]


class ApprovalRequest(CompanyScopedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"

    module = models.CharField(max_length=40)
    workflow = models.ForeignKey(ApprovalWorkflow, null=True, blank=True, on_delete=models.PROTECT)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT)
    object_id = models.BigIntegerField()
    title = models.CharField(max_length=200)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    requester_employee_id = models.BigIntegerField(null=True, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # Resolved chain: [{"sequence": 1, "approver_type": "...", "approver_ids": [..], "sla_hours": n}]
    steps = models.JSONField(default=list)
    current_step = models.PositiveSmallIntegerField(default=0)  # index into `steps`
    current_approver_ids = models.JSONField(default=list)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    due_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "core_approval_request"
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
            models.Index(fields=["tenant", "status"]),
        ]
        ordering = ["-created_at"]


class ApprovalAction(models.Model):
    request = models.ForeignKey(ApprovalRequest, on_delete=models.CASCADE, related_name="actions")
    step_index = models.PositiveSmallIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=20)  # submitted | approved | rejected | cancelled
    comment = models.TextField(blank=True)
    acted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "core_approval_action"
        ordering = ["acted_at", "id"]
