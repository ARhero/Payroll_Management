"""Onboarding checklists: company templates and the tasks created for each joiner."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models import CompanyScopedModel


class Category(models.TextChoices):
    DOCUMENTS = "documents"
    ASSETS = "assets"
    ACCOUNTS = "accounts"
    INDUCTION = "induction"
    PAYROLL = "payroll"
    OTHER = "other"


class Owner(models.TextChoices):
    HR = "hr", "HR"
    IT = "it", "IT"
    MANAGER = "manager", "Reporting manager"
    EMPLOYEE = "employee", "Employee"
    PAYROLL = "payroll", "Payroll"


class OnboardingTemplate(CompanyScopedModel):
    name = models.CharField(max_length=120)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return self.name


class TemplateTask(models.Model):
    template = models.ForeignKey(OnboardingTemplate, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=500, blank=True)
    category = models.CharField(max_length=12, choices=Category.choices, default=Category.OTHER)
    owner = models.CharField(max_length=10, choices=Owner.choices, default=Owner.HR)
    due_offset_days = models.SmallIntegerField(
        default=0, help_text="Days from joining (negative = before)"
    )
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]


class OnboardingTask(CompanyScopedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        DONE = "done"
        SKIPPED = "skipped"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="onboarding_tasks"
    )
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=500, blank=True)
    category = models.CharField(max_length=12, choices=Category.choices, default=Category.OTHER)
    owner = models.CharField(max_length=10, choices=Owner.choices, default=Owner.HR)
    due_date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    notes = models.CharField(max_length=500, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    order = models.PositiveSmallIntegerField(default=0)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["due_date", "order"]
