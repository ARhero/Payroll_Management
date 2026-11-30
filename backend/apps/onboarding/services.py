"""Onboarding: default checklist, starting a joiner's tasks, completing them."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core import audit
from apps.employees.models import Employee
from apps.org.models import Company

from .models import Category, OnboardingTask, OnboardingTemplate, Owner, TemplateTask

DEFAULT_TASKS = [
    ("Collect PAN, Aadhaar, bank proof and photo", Category.DOCUMENTS, Owner.EMPLOYEE, -3),
    ("Upload education and previous-employment documents", Category.DOCUMENTS, Owner.EMPLOYEE, 0),
    ("Verify documents", Category.DOCUMENTS, Owner.HR, 3),
    ("Issue laptop and ID card", Category.ASSETS, Owner.IT, 0),
    ("Create email and system accounts", Category.ACCOUNTS, Owner.IT, -1),
    ("Add bank account, PF/ESI details and tax declaration", Category.PAYROLL, Owner.PAYROLL, 7),
    ("Induction and policy walkthrough", Category.INDUCTION, Owner.HR, 1),
    ("Introduce the team and set 30-day goals", Category.INDUCTION, Owner.MANAGER, 2),
]


def ensure_default_template(company: Company) -> OnboardingTemplate:
    tpl = OnboardingTemplate.objects.filter(
        company=company, is_default=True, is_active=True
    ).first()
    if tpl is not None:
        return tpl
    tpl = OnboardingTemplate.objects.create(
        tenant_id=company.tenant_id, company=company, name="Standard onboarding", is_default=True
    )
    TemplateTask.objects.bulk_create(
        TemplateTask(template=tpl, title=t, category=c, owner=o, due_offset_days=d, order=i)
        for i, (t, c, o, d) in enumerate(DEFAULT_TASKS)
    )
    return tpl


@transaction.atomic
def start(employee: Employee, template: OnboardingTemplate | None = None) -> list[OnboardingTask]:
    if OnboardingTask.objects.filter(employee=employee).exists():
        raise ValidationError("Onboarding has already started for this employee.")
    tpl = template or ensure_default_template(employee.company)
    if tpl.company_id != employee.company_id:
        raise ValidationError({"template": "Unknown template."})
    tasks = OnboardingTask.objects.bulk_create(
        OnboardingTask(
            tenant_id=employee.tenant_id,
            company_id=employee.company_id,
            employee=employee,
            title=t.title,
            description=t.description,
            category=t.category,
            owner=t.owner,
            due_date=employee.date_of_joining + dt.timedelta(days=t.due_offset_days),
            order=t.order,
        )
        for t in tpl.tasks.all()
    )
    audit.record("onboarding_started", employee, after={"template": tpl.name, "tasks": len(tasks)})
    return tasks


def can_complete(task: OnboardingTask, user: Any, *, is_admin: bool) -> bool:
    if is_admin:
        return True
    employee = task.employee
    if task.owner == Owner.EMPLOYEE:
        return employee.user_id == user.pk
    if task.owner == Owner.MANAGER:
        manager = employee.reporting_manager
        return manager is not None and manager.user_id == user.pk
    return False


@transaction.atomic
def update_task(task: OnboardingTask, user: Any, status: str, notes: str = "") -> OnboardingTask:
    if status not in OnboardingTask.Status.values:
        raise ValidationError({"status": "Unknown status."})
    before = audit.snapshot(task)
    task.status = status
    task.notes = notes[:500]
    if status == OnboardingTask.Status.PENDING:
        task.completed_at, task.completed_by = None, None
    else:
        task.completed_at, task.completed_by = timezone.now(), user
    task.save()
    audit.record("update", task, before=before, after=audit.snapshot(task))
    return task


def progress(employee: Employee) -> dict[str, int]:
    tasks = list(OnboardingTask.objects.filter(employee=employee).values_list("status", flat=True))
    done = sum(1 for s in tasks if s != OnboardingTask.Status.PENDING)
    return {"total": len(tasks), "done": done}
