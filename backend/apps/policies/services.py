"""Policies: publish versions, collect acknowledgements, report who is pending."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core import audit, notifications
from apps.employees.models import Employee
from apps.org.models import Company

from .models import Acknowledgement, Announcement, Policy, PolicyVersion

ACTIVE = ("active", "probation", "notice")
POLICY_TYPES = {".pdf": b"%PDF"}
MAX_BYTES = 10 * 1024 * 1024


def check_file(upload: Any) -> None:
    name = (upload.name or "").lower()
    if not name.endswith(".pdf"):
        raise ValidationError({"file": "Upload the policy as a PDF."})
    if (upload.size or 0) > MAX_BYTES:
        raise ValidationError({"file": "The file must be 10 MB or smaller."})
    head = upload.read(4)
    upload.seek(0)
    if head != b"%PDF":
        raise ValidationError({"file": "The file is not a PDF."})


def current(policy: Policy) -> PolicyVersion | None:
    return policy.versions.order_by("-version").first()


@transaction.atomic
def publish(
    policy: Policy, *, summary: str, file: Any, effective_from: dt.date, user: Any
) -> PolicyVersion:
    if not summary.strip() and file is None:
        raise ValidationError({"summary": "Add a summary or attach the policy document."})
    if file is not None:
        check_file(file)
    latest = policy.versions.select_for_update().order_by("-version").first()
    v = PolicyVersion(
        policy=policy,
        version=(latest.version + 1) if latest else 1,
        summary=summary,
        effective_from=effective_from,
        published_by=user,
    )
    if file is not None:
        v.file.save(file.name, file, save=False)
    v.save()
    if policy.requires_acknowledgement and policy.is_active:
        users = [
            e.user
            for e in Employee.objects.filter(
                company=policy.company, status__in=ACTIVE, user__isnull=False
            ).select_related("user")
        ]
        notifications.notify(
            users,
            "policy.published",
            {"title": policy.title, "version": v.version},
            link="/me/policies",
            email=False,
        )
    audit.record("publish", policy, after={"version": v.version})
    return v


def acknowledge(version: PolicyVersion, employee: Employee, ip: str | None) -> Acknowledgement:
    if version.policy.company_id != employee.company_id:
        raise ValidationError("Unknown policy.")
    newest = current(version.policy)
    if newest is None or newest.pk != version.pk:
        raise ValidationError("A newer version has been published; acknowledge that one.")
    ack, created = Acknowledgement.objects.get_or_create(
        version=version, employee=employee, defaults={"ip_address": ip}
    )
    if created:
        audit.record(
            "acknowledge",
            version.policy,
            after={"version": version.version, "employee": employee.employee_code},
        )
    return ack


def report(version: PolicyVersion) -> dict[str, Any]:
    company = version.policy.company
    employees = list(
        Employee.objects.filter(company=company, status__in=ACTIVE).order_by("employee_code")
    )
    acked = dict(version.acknowledgements.values_list("employee_id", "acknowledged_at"))
    return {
        "total": len(employees),
        "acknowledged": sum(1 for e in employees if e.pk in acked),
        "pending": [
            {"employee_code": e.employee_code, "name": e.full_name}
            for e in employees
            if e.pk not in acked
        ],
    }


def for_employee(employee: Employee) -> list[dict[str, Any]]:
    rows = []
    acks = set(
        Acknowledgement.objects.filter(employee=employee).values_list("version_id", flat=True)
    )
    for p in Policy.objects.filter(company=employee.company, is_active=True).order_by("title"):
        v = current(p)
        if v is None or v.effective_from > timezone.localdate() + dt.timedelta(days=60):
            continue
        rows.append({"policy": p, "version": v, "acknowledged": v.pk in acks})
    return rows


def ensure_policy(company: Company, title: str, category: str = "") -> Policy:
    p, _ = Policy.objects.get_or_create(
        company=company,
        title=title,
        defaults={"tenant_id": company.tenant_id, "category": category},
    )
    return p


# ---------------------------------------------------------------------------- announcements
ANNOUNCEMENT_FIELDS = ("title", "body", "branch", "published_on", "expires_on", "is_pinned")


def announcements_for(company: Company, today: dt.date, branch_id: int | None) -> Any:
    from django.db.models import Q

    return Announcement.objects.filter(company=company, published_on__lte=today).filter(
        Q(expires_on__isnull=True) | Q(expires_on__gte=today),
        Q(branch__isnull=True) | Q(branch_id=branch_id),
    )


@transaction.atomic
def save_announcement(
    company: Company, data: dict[str, Any], user: Any, instance: Announcement | None = None
) -> Announcement:
    before = audit.snapshot(instance) if instance else None
    a = instance or Announcement(tenant_id=company.tenant_id, company=company)
    for key in ANNOUNCEMENT_FIELDS:
        if key in data:
            setattr(a, key, data[key])
    if not a.published_on:
        a.published_on = timezone.localdate()
    if a.expires_on and a.expires_on < a.published_on:
        raise ValidationError({"expires_on": "Must be on or after the publish date."})
    a.save()
    audit.record("update" if instance else "create", a, before=before, after=audit.snapshot(a))
    if instance is None and a.published_on <= timezone.localdate():
        people = Employee.objects.filter(
            company=company, status__in=["active", "probation", "notice"], user__isnull=False
        )
        if a.branch_id:
            people = people.filter(branch_id=a.branch_id)
        notifications.notify(
            [e.user for e in people.select_related("user")],
            "announcement.published",
            {"title": a.title},
            link="/",
            email=False,
        )
    return a


def delete_announcement(a: Announcement) -> None:
    audit.record("delete", a, before=audit.snapshot(a))
    a.delete()
