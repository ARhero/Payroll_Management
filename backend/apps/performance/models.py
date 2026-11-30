"""Performance appraisal: cycles, appraisals, goals/KRAs, and the increment matrix."""

from __future__ import annotations

from django.db import models

from apps.core.models import CompanyScopedModel

DEFAULT_SCALE = {
    "1": "Needs improvement",
    "2": "Partly meets",
    "3": "Meets",
    "4": "Exceeds",
    "5": "Outstanding",
}


class Cycle(CompanyScopedModel):
    class Status(models.TextChoices):
        DRAFT = "draft"
        GOAL_SETTING = "goal_setting", "Goal setting"
        REVIEW = "review", "Reviews"
        CALIBRATION = "calibration"
        CLOSED = "closed"

    name = models.CharField(max_length=120)
    period_start = models.DateField()
    period_end = models.DateField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    rating_scale = models.JSONField(default=dict, help_text="rating -> label")
    normalize = models.BooleanField(default=False)
    distribution = models.JSONField(
        default=dict,
        blank=True,
        help_text="Target share per rating for normalisation, e.g. {'5': 10}",
    )
    increment_matrix = models.JSONField(default=dict, blank=True, help_text="rating -> increment %")
    revision_effective_from = models.DateField(null=True, blank=True)
    revisions_applied_at = models.DateTimeField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-period_start"]


class Appraisal(CompanyScopedModel):
    class Stage(models.TextChoices):
        GOALS = "goals", "Setting goals"
        GOALS_SUBMITTED = "goals_submitted", "Goals with manager"
        SELF_REVIEW = "self_review", "Self review"
        MANAGER_REVIEW = "manager_review", "Manager review"
        REVIEWER = "reviewer", "Reviewer"
        COMPLETED = "completed"

    cycle = models.ForeignKey(Cycle, on_delete=models.CASCADE, related_name="appraisals")
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="appraisals"
    )
    manager = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reviewer = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    stage = models.CharField(max_length=16, choices=Stage.choices, default=Stage.GOALS)
    self_score = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    manager_score = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    final_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    normalized_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    self_comments = models.TextField(blank=True)
    manager_comments = models.TextField(blank=True)
    reviewer_comments = models.TextField(blank=True)
    increment_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    revised_salary = models.ForeignKey(
        "payroll.EmployeeSalary", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["cycle", "employee"], name="one_appraisal_per_cycle")
        ]


class Goal(models.Model):
    appraisal = models.ForeignKey(Appraisal, on_delete=models.CASCADE, related_name="goals")
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=1000, blank=True)
    weightage = models.DecimalField(max_digits=5, decimal_places=2)
    target = models.CharField(max_length=200, blank=True)
    self_score = models.PositiveSmallIntegerField(null=True, blank=True)
    self_comment = models.CharField(max_length=1000, blank=True)
    manager_score = models.PositiveSmallIntegerField(null=True, blank=True)
    manager_comment = models.CharField(max_length=1000, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]
