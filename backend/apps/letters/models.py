"""HR letter templates (versioned) and the letters generated from them."""

from __future__ import annotations

from pathlib import PurePath
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import CompanyScopedModel


class LetterType(models.TextChoices):
    OFFER = "offer"
    APPOINTMENT = "appointment"
    CONFIRMATION = "confirmation"
    INCREMENT = "increment"
    TRANSFER = "transfer"
    EXPERIENCE = "experience"
    RELIEVING = "relieving"
    FNF = "fnf", "Full & final statement"
    CUSTOM = "custom"


class LetterTemplate(CompanyScopedModel):
    """Editing a template saves a new version; the newest active version is used."""

    letter_type = models.CharField(max_length=20, choices=LetterType.choices)
    name = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    subject = models.CharField(max_length=200, blank=True)
    body = models.TextField(help_text="HTML with {{ placeholders }}")
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        ordering = ["letter_type", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "letter_type", "name", "version"], name="letter_template_version"
            ),
            models.UniqueConstraint(
                fields=["company", "letter_type", "name"],
                condition=Q(is_active=True),
                name="letter_template_one_active",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} v{self.version}"


def letter_path(instance: GeneratedLetter, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    return f"tenant/{instance.tenant_id}/company/{instance.company_id}/letters/{uuid4().hex}{ext}"


class GeneratedLetter(CompanyScopedModel):
    template = models.ForeignKey(LetterTemplate, on_delete=models.PROTECT, related_name="letters")
    letter_type = models.CharField(max_length=20, choices=LetterType.choices)
    employee = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    recipient_name = models.CharField(max_length=160)
    source = models.JSONField(default=dict, blank=True, help_text='e.g. {"offer": "<uuid>"}')
    context = models.JSONField(default=dict, help_text="Values the letter was rendered with")
    file = models.FileField(upload_to=letter_path)
    content_type = models.CharField(max_length=60, default="application/pdf")
    document = models.ForeignKey(
        "employees.EmployeeDocument",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    issued_on = models.DateField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-created_at"]
