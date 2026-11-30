"""Recruitment: openings, candidates, applications (pipeline), interviews, feedback, offers."""

from __future__ import annotations

from pathlib import PurePath
from uuid import uuid4

from django.conf import settings
from django.db import models

from apps.core.fields import MoneyField
from apps.core.models import CompanyScopedModel


class JobOpening(CompanyScopedModel):
    class Status(models.TextChoices):
        DRAFT = "draft"
        OPEN = "open"
        ON_HOLD = "on_hold"
        CLOSED = "closed"

    title = models.CharField(max_length=150)
    department = models.ForeignKey("org.Department", on_delete=models.PROTECT, related_name="+")
    designation = models.ForeignKey("org.Designation", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("org.Branch", on_delete=models.PROTECT, related_name="+")
    employment_type = models.CharField(max_length=20, default="permanent")
    positions = models.PositiveSmallIntegerField(default=1)
    description = models.TextField(blank=True)
    requirements = models.TextField(blank=True)
    experience_min = models.PositiveSmallIntegerField(default=0)
    experience_max = models.PositiveSmallIntegerField(null=True, blank=True)
    ctc_min = MoneyField(null=True, blank=True, help_text="Internal budget; not shown publicly")
    ctc_max = MoneyField(null=True, blank=True)
    hiring_manager = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    is_public = models.BooleanField(default=True, help_text="Listed on the careers page when open")
    closes_on = models.DateField(null=True, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title


def resume_path(instance: Candidate, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()[:8]
    return f"tenant/{instance.tenant_id}/company/{instance.company_id}/resumes/{uuid4().hex}{ext}"


class Candidate(CompanyScopedModel):
    class Source(models.TextChoices):
        CAREERS = "careers", "Careers page"
        REFERRAL = "referral"
        AGENCY = "agency"
        DIRECT = "direct", "Added by HR"
        JOB_BOARD = "job_board", "Job board"

    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80, blank=True)
    email = models.EmailField()
    phone = models.CharField(max_length=20, blank=True)
    current_company = models.CharField(max_length=150, blank=True)
    experience_years = models.DecimalField(max_digits=4, decimal_places=1, default=0)
    current_ctc = MoneyField(null=True, blank=True)
    expected_ctc = MoneyField(null=True, blank=True)
    notice_period_days = models.PositiveSmallIntegerField(null=True, blank=True)
    location = models.CharField(max_length=80, blank=True)
    resume = models.FileField(upload_to=resume_path, blank=True)
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.DIRECT)
    referred_by = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    consent_at = models.DateTimeField(null=True, blank=True, help_text="Data-processing consent")

    class Meta(CompanyScopedModel.Meta):
        indexes = [models.Index(fields=["company", "email"])]

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class Stage(models.TextChoices):
    APPLIED = "applied"
    SCREENING = "screening"
    INTERVIEW = "interview"
    OFFER = "offer"
    HIRED = "hired"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


PIPELINE = [Stage.APPLIED, Stage.SCREENING, Stage.INTERVIEW, Stage.OFFER, Stage.HIRED]


class Application(CompanyScopedModel):
    opening = models.ForeignKey(JobOpening, on_delete=models.CASCADE, related_name="applications")
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="applications")
    stage = models.CharField(max_length=10, choices=Stage.choices, default=Stage.APPLIED)
    stage_changed_at = models.DateTimeField(auto_now_add=True)
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=300, blank=True)
    notes = models.TextField(blank=True)

    class Meta(CompanyScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["opening", "candidate"], name="one_application_per_opening"
            )
        ]


class Interview(CompanyScopedModel):
    class Mode(models.TextChoices):
        IN_PERSON = "in_person", "In person"
        VIDEO = "video"
        PHONE = "phone"

    class Status(models.TextChoices):
        SCHEDULED = "scheduled"
        COMPLETED = "completed"
        CANCELLED = "cancelled"

    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="interviews"
    )
    round_name = models.CharField(max_length=80)
    scheduled_at = models.DateTimeField()
    duration_minutes = models.PositiveSmallIntegerField(default=45)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.VIDEO)
    location = models.CharField(max_length=300, blank=True, help_text="Room or meeting link")
    interviewers = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED)

    class Meta(CompanyScopedModel.Meta):
        ordering = ["scheduled_at"]


class Feedback(models.Model):
    class Recommendation(models.TextChoices):
        STRONG_YES = "strong_yes", "Strong yes"
        YES = "yes"
        NO = "no"
        STRONG_NO = "strong_no", "Strong no"

    interview = models.ForeignKey(Interview, on_delete=models.CASCADE, related_name="feedback")
    interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    rating = models.PositiveSmallIntegerField()
    recommendation = models.CharField(max_length=10, choices=Recommendation.choices)
    comments = models.TextField(blank=True)
    submitted_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["interview", "interviewer"], name="one_feedback_per_interviewer"
            )
        ]


class Offer(CompanyScopedModel):
    class Status(models.TextChoices):
        DRAFT = "draft"
        SENT = "sent"
        ACCEPTED = "accepted"
        DECLINED = "declined"
        WITHDRAWN = "withdrawn"

    application = models.OneToOneField(Application, on_delete=models.CASCADE, related_name="offer")
    designation = models.ForeignKey("org.Designation", on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey("org.Department", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("org.Branch", on_delete=models.PROTECT, related_name="+")
    grade = models.ForeignKey(
        "org.Grade", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reporting_manager = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    employment_type = models.CharField(max_length=20, default="permanent")
    joining_date = models.DateField()
    annual_ctc = MoneyField()
    structure = models.ForeignKey(
        "payroll.SalaryStructure", on_delete=models.PROTECT, related_name="+"
    )
    valid_until = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    letter = models.ForeignKey(
        "letters.GeneratedLetter",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    response_token = models.UUIDField(default=uuid4, unique=True, editable=False)
    sent_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    decline_reason = models.CharField(max_length=300, blank=True)
    employee = models.OneToOneField(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="offer"
    )
