from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel


class SavedReport(CompanyScopedModel):
    """A report from the catalogue with the columns and filters a user picked."""

    name = models.CharField(max_length=120)
    report_code = models.CharField(max_length=40)
    columns = models.JSONField(default=list, blank=True, help_text="Column keys; empty = defaults")
    filters = models.JSONField(default=dict, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    is_shared = models.BooleanField(
        default=False, help_text="Visible to others who can run the report"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "reports_saved_report"
        ordering = ["name"]


def export_upload_to(instance: ReportExport, filename: str) -> str:
    return f"reports/{instance.tenant_id}/{instance.public_id}/{filename}"


class ReportExport(CompanyScopedModel):
    """An Excel or PDF file generated in the background for one user."""

    class Status(models.TextChoices):
        QUEUED = "queued"
        RUNNING = "running"
        DONE = "done"
        FAILED = "failed"

    class Format(models.TextChoices):
        XLSX = "xlsx", "Excel"
        PDF = "pdf", "PDF"

    report_code = models.CharField(max_length=40)
    title = models.CharField(max_length=160)
    format = models.CharField(max_length=4, choices=Format.choices)
    columns = models.JSONField(default=list, blank=True)
    filters = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    file = models.FileField(upload_to=export_upload_to, max_length=300, blank=True)
    content_type = models.CharField(max_length=80, blank=True)
    row_count = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "reports_export"
        ordering = ["-created_at"]
