"""Recruitment use cases: openings, applications and pipeline, interviews and feedback, offers,
public careers applications, converting an accepted offer into an employee."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.core import audit, notifications
from apps.employees import services as employees
from apps.employees.models import Employee
from apps.letters import services as letters
from apps.org.models import Company

from .models import (
    PIPELINE,
    Application,
    Candidate,
    Feedback,
    Interview,
    JobOpening,
    Offer,
    Stage,
)

RESUME_TYPES = {".pdf": b"%PDF", ".docx": b"PK\x03\x04", ".doc": b"\xd0\xcf\x11\xe0"}
MAX_RESUME_BYTES = 5 * 1024 * 1024


def check_resume(upload: Any) -> None:
    name = (upload.name or "").lower()
    ext = name[name.rfind(".") :] if "." in name else ""
    if ext not in RESUME_TYPES:
        raise ValidationError({"resume": "Upload a PDF or Word file."})
    if (upload.size or 0) > MAX_RESUME_BYTES:
        raise ValidationError({"resume": "The file must be 5 MB or smaller."})
    head = upload.read(8)
    upload.seek(0)
    if not head.startswith(RESUME_TYPES[ext]):
        raise ValidationError({"resume": "The file content does not match its type."})


# ============================================================================ openings
@transaction.atomic
def set_opening_status(opening: JobOpening, status: str) -> JobOpening:
    if status not in JobOpening.Status.values:
        raise ValidationError({"status": "Unknown status."})
    before = audit.snapshot(opening)
    opening.status = status
    if status == JobOpening.Status.OPEN and opening.opened_at is None:
        opening.opened_at = timezone.now()
    opening.save()
    audit.record("update", opening, before=before, after=audit.snapshot(opening))
    return opening


def hired_count(opening: JobOpening) -> int:
    return opening.applications.filter(stage=Stage.HIRED).count()


# ============================================================================ candidates and applications
@transaction.atomic
def add_application(
    opening: JobOpening,
    data: dict[str, Any],
    *,
    resume: Any = None,
    source: str = Candidate.Source.DIRECT,
    consent: bool = False,
) -> Application:
    """Create or reuse the candidate (same email in the company) and apply to the opening."""
    email = str(data.get("email", "")).strip().lower()
    if not email or not data.get("first_name"):
        raise ValidationError({"email": "Name and email are required."})
    if resume is not None:
        check_resume(resume)
    candidate = Candidate.objects.filter(company=opening.company, email__iexact=email).first()
    fields = {
        k: data[k]
        for k in (
            "first_name",
            "last_name",
            "phone",
            "current_company",
            "experience_years",
            "current_ctc",
            "expected_ctc",
            "notice_period_days",
            "location",
            "referred_by",
        )
        if k in data and data[k] not in (None, "")
    }
    if candidate is None:
        candidate = Candidate(
            tenant_id=opening.tenant_id,
            company_id=opening.company_id,
            email=email,
            source=source,
            **fields,
        )
    else:
        for k, v in fields.items():
            setattr(candidate, k, v)
    if consent:
        candidate.consent_at = timezone.now()
    if resume is not None:
        candidate.resume.save(resume.name, resume, save=False)
    candidate.save()
    if Application.objects.filter(opening=opening, candidate=candidate).exists():
        raise ValidationError({"email": "This candidate has already applied for this opening."})
    app = Application.objects.create(
        tenant_id=opening.tenant_id,
        company_id=opening.company_id,
        opening=opening,
        candidate=candidate,
    )
    audit.record(
        "create",
        app,
        after={"opening": opening.title, "candidate": candidate.full_name, "source": source},
    )
    return app


def public_apply(
    opening: JobOpening, data: dict[str, Any], resume: Any, consent: bool
) -> Application:
    if opening.status != JobOpening.Status.OPEN or not opening.is_public:
        raise ValidationError("This opening is not accepting applications.")
    if opening.closes_on and opening.closes_on < timezone.localdate():
        raise ValidationError("This opening has closed.")
    if not consent:
        raise ValidationError({"consent": "Please agree to the processing of your data."})
    if resume is None:
        raise ValidationError({"resume": "Attach your resume."})
    clean = {
        k: data.get(k, "")
        for k in ("first_name", "last_name", "email", "phone", "current_company", "location")
    }
    for k in ("experience_years",):
        if data.get(k) not in (None, ""):
            try:
                clean[k] = Decimal(str(data[k]))
            except Exception as exc:
                raise ValidationError({k: "Enter a number."}) from exc
    return add_application(
        opening, clean, resume=resume, source=Candidate.Source.CAREERS, consent=True
    )


@transaction.atomic
def move(app: Application, stage: str, *, reason: str = "") -> Application:
    if stage not in Stage.values:
        raise ValidationError({"stage": "Unknown stage."})
    if stage == Stage.HIRED:
        raise ValidationError(
            {"stage": "Candidates become hired when their accepted offer is converted."}
        )
    if app.stage == Stage.HIRED:
        raise ValidationError({"stage": "This candidate has already joined."})
    if stage == Stage.REJECTED and not reason.strip():
        raise ValidationError({"reason": "Give a reason for rejecting."})
    before = app.stage
    app.stage = stage
    app.stage_changed_at = timezone.now()
    if stage == Stage.REJECTED:
        app.rejection_reason = reason[:300]
    app.save()
    audit.record("stage", app, before={"stage": before}, after={"stage": stage, "reason": reason})
    return app


# ============================================================================ interviews
@transaction.atomic
def schedule_interview(
    app: Application, data: dict[str, Any], interviewers: list[Any]
) -> Interview:
    if not interviewers:
        raise ValidationError({"interviewers": "Choose at least one interviewer."})
    if app.stage in (Stage.REJECTED, Stage.WITHDRAWN, Stage.HIRED):
        raise ValidationError("This application is closed.")
    iv = Interview.objects.create(
        tenant_id=app.tenant_id,
        company_id=app.company_id,
        application=app,
        round_name=data["round_name"],
        scheduled_at=data["scheduled_at"],
        duration_minutes=data.get("duration_minutes") or 45,
        mode=data.get("mode") or Interview.Mode.VIDEO,
        location=data.get("location", ""),
    )
    iv.interviewers.set(interviewers)
    if app.stage in (Stage.APPLIED, Stage.SCREENING):
        move(app, Stage.INTERVIEW)
    when = timezone.localtime(iv.scheduled_at).strftime("%d-%m-%Y %H:%M")
    notifications.notify(
        interviewers,
        "interview.scheduled",
        {
            "candidate": app.candidate.full_name,
            "opening": app.opening.title,
            "round": iv.round_name,
            "when": when,
            "mode": iv.get_mode_display(),
        },
        link=f"/recruitment/applications/{app.public_id}",
    )
    audit.record("create", iv, after={"round": iv.round_name, "when": when})
    return iv


@transaction.atomic
def submit_feedback(
    iv: Interview, user: Any, rating: int, recommendation: str, comments: str
) -> Feedback:
    if not iv.interviewers.filter(pk=user.pk).exists():
        raise ValidationError("Only the interviewers can give feedback.")
    if not 1 <= rating <= 5:
        raise ValidationError({"rating": "Rate 1 to 5."})
    if recommendation not in Feedback.Recommendation.values:
        raise ValidationError({"recommendation": "Choose a recommendation."})
    fb, _ = Feedback.objects.update_or_create(
        interview=iv,
        interviewer=user,
        defaults={"rating": rating, "recommendation": recommendation, "comments": comments[:4000]},
    )
    if iv.status == Interview.Status.SCHEDULED:
        iv.status = Interview.Status.COMPLETED
        iv.save(update_fields=["status", "updated_at"])
    audit.record("feedback", iv, after={"rating": rating, "recommendation": recommendation})
    return fb


# ============================================================================ offers
def salary_lines(structure: Any, ctc: Decimal, on: dt.date) -> list[dict[str, str]]:
    from apps.payroll import services as payroll

    breakup = payroll.breakup_for(structure, ctc, on)
    return [
        {
            "name": x.component.name,
            "monthly": letters.money(x.monthly),
            "annual": letters.money(x.annual),
        }
        for x in breakup.lines
        if x.component.kind == "earning"
    ]


@transaction.atomic
def create_offer(app: Application, data: dict[str, Any], user: Any = None) -> Offer:
    if hasattr(app, "offer") and app.offer.status not in (
        Offer.Status.DECLINED,
        Offer.Status.WITHDRAWN,
    ):
        raise ValidationError("This application already has an open offer.")
    if hasattr(app, "offer"):
        app.offer.delete()
    for key in ("designation", "department", "branch", "reporting_manager", "grade", "structure"):
        obj = data.get(key)
        if obj is not None and getattr(obj, "company_id", app.company_id) != app.company_id:
            raise ValidationError({key: "Unknown."})
    if data["annual_ctc"] <= 0:
        raise ValidationError({"annual_ctc": "Must be more than zero."})
    offer = Offer.objects.create(
        tenant_id=app.tenant_id, company_id=app.company_id, application=app, **data
    )
    salary_lines(offer.structure, offer.annual_ctc, offer.joining_date)  # validates the structure
    if app.stage != Stage.OFFER:
        move(app, Stage.OFFER)
    audit.record(
        "create", offer, after={"ctc": str(offer.annual_ctc), "joining": str(offer.joining_date)}
    )
    return offer


def offer_context(offer: Offer) -> dict[str, Any]:
    cand = offer.application.candidate
    return {
        "candidate": {"name": cand.full_name, "email": cand.email},
        "offer": {
            "designation": offer.designation.name,
            "department": offer.department.name,
            "branch": offer.branch.name,
            "joining_date": letters.date(offer.joining_date),
            "annual_ctc": letters.money(offer.annual_ctc),
            "valid_until": letters.date(offer.valid_until),
        },
        "salary_lines": salary_lines(offer.structure, offer.annual_ctc, offer.joining_date),
    }


@transaction.atomic
def send_offer(offer: Offer, user: Any = None) -> Offer:
    if offer.status not in (Offer.Status.DRAFT, Offer.Status.SENT):
        raise ValidationError("Only draft offers can be sent.")
    if offer.valid_until < timezone.localdate():
        raise ValidationError({"valid_until": "The offer validity date has passed."})
    cand = offer.application.candidate
    letter = letters.generate(
        offer.company,
        "offer",
        context=offer_context(offer),
        recipient_name=cand.full_name,
        source={"offer": str(offer.public_id)},
        user=user,
    )
    offer.letter = letter
    offer.status = Offer.Status.SENT
    offer.sent_at = timezone.now()
    offer.save()
    link = f"{settings.FRONTEND_URL}/offer/{offer.response_token}"
    transaction.on_commit(
        lambda: send_mail(
            f"Offer from {offer.company.legal_name}",
            f"Dear {cand.first_name},\n\nPlease find your offer for {offer.designation.name}. "
            f"View and respond here: {link}\n",
            settings.DEFAULT_FROM_EMAIL,
            [cand.email],
            fail_silently=True,
        )
    )
    audit.record("send", offer, after={"letter": str(letter.public_id)})
    return offer


@transaction.atomic
def respond(offer: Offer, accept: bool, reason: str = "") -> Offer:
    if offer.status != Offer.Status.SENT:
        raise ValidationError("This offer is not open for a response.")
    if accept and offer.valid_until < timezone.localdate():
        raise ValidationError("This offer has expired.")
    offer.status = Offer.Status.ACCEPTED if accept else Offer.Status.DECLINED
    offer.responded_at = timezone.now()
    offer.decline_reason = "" if accept else reason[:300]
    offer.save()
    if not accept:
        move(offer.application, Stage.REJECTED, reason=f"Declined the offer. {reason}".strip())
    audit.record("respond", offer, after={"accepted": accept})
    return offer


@transaction.atomic
def withdraw_offer(offer: Offer, reason: str) -> Offer:
    if (
        offer.status not in (Offer.Status.DRAFT, Offer.Status.SENT, Offer.Status.ACCEPTED)
        or offer.employee_id
    ):
        raise ValidationError("This offer cannot be withdrawn.")
    offer.status = Offer.Status.WITHDRAWN
    offer.decline_reason = reason[:300]
    offer.save()
    audit.record("withdraw", offer, after={"reason": reason})
    return offer


@transaction.atomic
def convert(offer: Offer, data: dict[str, Any], user: Any = None) -> Employee:
    """Accepted offer -> employee with salary, onboarding checklist and appointment letter."""
    from apps.onboarding import services as onboarding
    from apps.payroll import services as payroll

    if offer.status != Offer.Status.ACCEPTED:
        raise ValidationError("Only an accepted offer can be converted.")
    if offer.employee_id:
        raise ValidationError("This offer was already converted.")
    cand = offer.application.candidate
    work_email = str(data.get("work_email") or "").strip().lower()
    employee = employees.create_employee(
        offer.company,
        {
            "first_name": cand.first_name,
            "last_name": cand.last_name,
            "gender": data["gender"],
            "date_of_birth": data.get("date_of_birth"),
            "mobile": cand.phone,
            "personal_email": cand.email,
            "work_email": work_email,
            "date_of_joining": offer.joining_date,
            "branch": offer.branch,
            "department": offer.department,
            "designation": offer.designation,
            "grade": offer.grade,
            "reporting_manager": offer.reporting_manager,
            "employment_type": offer.employment_type,
            "status": "probation",
        },
        login_email=work_email or None,
        send_invite=bool(work_email),
    )
    payroll.ensure_setup(offer.company)
    payroll.assign_salary(
        employee, offer.structure, offer.annual_ctc, offer.joining_date, "join", "From offer"
    )
    onboarding.start(employee)
    if cand.resume:
        from django.core.files.base import ContentFile

        from apps.employees.models import EmployeeDocument

        cand.resume.open("rb")
        try:
            content = cand.resume.read()
        finally:
            cand.resume.close()
        doc = EmployeeDocument(
            tenant_id=employee.tenant_id,
            company_id=employee.company_id,
            employee=employee,
            doc_type=EmployeeDocument.DocType.RESUME,
            title="Resume",
            original_name=(cand.resume.name or "resume").rsplit("/", 1)[-1],
            size_bytes=len(content),
            visible_to_employee=True,
        )
        doc.file.save(doc.original_name, ContentFile(content), save=False)
        doc.save()
    letters.generate(
        offer.company,
        "appointment",
        context={
            "salary": {"annual_ctc": letters.money(offer.annual_ctc)},
            "salary_lines": salary_lines(offer.structure, offer.annual_ctc, offer.joining_date),
        },
        recipient_name=employee.full_name,
        employee=employee,
        source={"offer": str(offer.public_id)},
        user=user,
    )
    offer.employee = employee
    offer.save(update_fields=["employee", "updated_at"])
    app = offer.application
    app.stage = Stage.HIRED
    app.stage_changed_at = timezone.now()
    app.save(update_fields=["stage", "stage_changed_at", "updated_at"])
    opening = app.opening
    if hired_count(opening) >= opening.positions and opening.status == JobOpening.Status.OPEN:
        set_opening_status(opening, JobOpening.Status.CLOSED)
    audit.record("convert", offer, after={"employee": employee.employee_code})
    return employee


def pipeline_counts(opening: JobOpening) -> dict[str, int]:
    counts: dict[str, int] = dict.fromkeys(
        [str(s) for s in (*PIPELINE, Stage.REJECTED, Stage.WITHDRAWN)], 0
    )
    for stage in opening.applications.values_list("stage", flat=True):
        counts[stage] = counts.get(stage, 0) + 1
    return counts


def company_for_careers(public_id: str) -> Company | None:
    # Public, unauthenticated lookup: no tenant context exists yet, so this one query is
    # across tenants by an unguessable UUID; everything after is scoped to that company.
    return Company.all_tenants.filter(public_id=public_id, is_active=True).first()
