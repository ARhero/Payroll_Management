"""Training programmes, sessions and who attended."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel


class Program(CompanyScopedModel):
    class Mode(models.TextChoices):
        CLASSROOM = "classroom"
        ONLINE = "online"
        BLENDED = "blended"

    title = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=60, blank=True)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.CLASSROOM)
    duration_hours = models.DecimalField(max_digits=5, decimal_places=1, default=1)
    is_mandatory = models.BooleanField(default=False)
    self_enrol = models.BooleanField(default=True, help_text="Employees can sign up themselves")
    is_active = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["title"]


class Session(CompanyScopedModel):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled"
        COMPLETED = "completed"
        CANCELLED = "cancelled"

    program = models.ForeignKey(Program, on_delete=models.CASCADE, related_name="sessions")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    location = models.CharField(max_length=300, blank=True, help_text="Room or meeting link")
    trainer = models.CharField(max_length=120, blank=True)
    capacity = models.PositiveSmallIntegerField(default=20)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["starts_at"]


class Enrollment(CompanyScopedModel):
    class Status(models.TextChoices):
        NOMINATED = "nominated"
        ENROLLED = "enrolled"
        ATTENDED = "attended"
        ABSENT = "absent"
        CANCELLED = "cancelled"

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="enrollments")
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="trainings"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ENROLLED)
    nominated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    feedback = models.CharField(max_length=1000, blank=True)

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["session", "employee"], name="one_enrollment_per_session"
            )
        ]
