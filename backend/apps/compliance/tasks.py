"""Celery wrappers over compliance services."""

from __future__ import annotations

from celery import shared_task
from django.contrib.auth import get_user_model

from apps.core import context
from apps.org.models import Company


@shared_task
def generate_form16(company_id: int, fy: int, user_id: int | None = None) -> int:
    from . import services

    company = Company.all_tenants.get(pk=company_id)  # task runs outside a request
    context.set_meta(context.RequestMeta(request_id=f"form16-{company_id}-{fy}", user_id=user_id))
    with context.tenant_context(company.tenant_id, company.pk):
        user = get_user_model().objects.filter(pk=user_id).first() if user_id else None
        filing = services.generate_form16(company, fy, user)
        return int(filing.totals.get("employees", 0))
