"""Training: enrol / nominate within capacity, attendance, feedback, history."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core import audit
from apps.employees.models import Employee

from .models import Enrollment, Session

LIVE = (Enrollment.Status.NOMINATED, Enrollment.Status.ENROLLED, Enrollment.Status.ATTENDED)


def seats_taken(session: Session) -> int:
    return session.enrollments.filter(status__in=LIVE).count()


@transaction.atomic
def enroll(session: Session, employee: Employee, user: Any, *, nominated: bool) -> Enrollment:
    session = Session.objects.select_for_update().get(pk=session.pk)
    if session.status != Session.Status.SCHEDULED or session.starts_at <= timezone.now():
        raise ValidationError("This session is not open for enrolment.")
    if not nominated and not session.program.self_enrol:
        raise ValidationError("Your manager or HR nominates people for this programme.")
    if employee.company_id != session.company_id:
        raise ValidationError({"employee": "Unknown employee."})
    existing = Enrollment.objects.filter(session=session, employee=employee).first()
    if existing and existing.status in LIVE:
        raise ValidationError(f"{employee.full_name} is already on this session.")
    if seats_taken(session) >= session.capacity:
        raise ValidationError("This session is full.")
    status = Enrollment.Status.NOMINATED if nominated else Enrollment.Status.ENROLLED
    if existing:
        existing.status, existing.nominated_by = status, user if nominated else None
        existing.save()
        e = existing
    else:
        e = Enrollment.objects.create(
            tenant_id=session.tenant_id,
            company_id=session.company_id,
            session=session,
            employee=employee,
            status=status,
            nominated_by=user if nominated else None,
        )
    audit.record("enroll", session, after={"employee": employee.employee_code, "status": status})
    return e


def cancel(e: Enrollment) -> Enrollment:
    if e.status not in (Enrollment.Status.NOMINATED, Enrollment.Status.ENROLLED):
        raise ValidationError("Only an upcoming enrolment can be cancelled.")
    e.status = Enrollment.Status.CANCELLED
    e.save(update_fields=["status", "updated_at"])
    return e


@transaction.atomic
def mark_attendance(session: Session, attended: set[int]) -> Session:
    """`attended` holds employee ids present; the other live enrolments are marked absent."""
    if session.status == Session.Status.CANCELLED:
        raise ValidationError("This session was cancelled.")
    if session.starts_at > timezone.now():
        raise ValidationError("Attendance is marked once the session has started.")
    for e in session.enrollments.filter(status__in=LIVE):
        e.status = (
            Enrollment.Status.ATTENDED if e.employee_id in attended else Enrollment.Status.ABSENT
        )
        e.save(update_fields=["status", "updated_at"])
    session.status = Session.Status.COMPLETED
    session.save(update_fields=["status", "updated_at"])
    audit.record("attendance", session, after={"attended": len(attended)})
    return session


def give_feedback(e: Enrollment, rating: int, text: str) -> Enrollment:
    if e.status != Enrollment.Status.ATTENDED:
        raise ValidationError("Feedback is for sessions you attended.")
    if not 1 <= rating <= 5:
        raise ValidationError({"rating": "Rate 1 to 5."})
    e.rating, e.feedback = rating, text[:1000]
    e.save(update_fields=["rating", "feedback", "updated_at"])
    return e
