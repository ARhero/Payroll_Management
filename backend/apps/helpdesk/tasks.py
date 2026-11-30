from celery import shared_task

from apps.core import context
from apps.org.models import Company

from . import services


@shared_task
def auto_close_resolved() -> int:
    """Close tickets resolved more than the company's auto-close days ago. Idempotent."""
    total = 0
    for company in Company.all_tenants.filter(is_active=True):  # system job across tenants
        with context.tenant_context(company.tenant_id, company.pk):
            total += services.auto_close(company)
    return total
