import datetime as dt

from celery import shared_task
from django.utils import timezone

from apps.core import context
from apps.org.models import Company

from . import services


@shared_task
def run_due_accruals() -> int:
    """On the 1st: monthly/quarterly credits for last month, yearly grants for a new leave
    year. Idempotent, so running it on other days does nothing harmful."""
    today = timezone.localdate()
    if today.day != 1:
        return 0
    last = today - dt.timedelta(days=1)
    total = 0
    for company in Company.all_tenants.filter(is_active=True):  # system job across tenants
        with context.tenant_context(company.tenant_id, company.pk):
            total += services.run_accruals(company, last.year, last.month, ("monthly", "quarterly"))
            total += services.run_accruals(company, today.year, today.month, ("yearly",))
    return total
