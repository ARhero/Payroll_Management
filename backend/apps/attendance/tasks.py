import datetime as dt

from celery import shared_task
from django.utils import timezone

from apps.core import context
from apps.org.models import Company

from . import services


@shared_task
def process_recent_days() -> int:
    """Nightly: recompute yesterday and today for every company (missing punches -> absent)."""
    today = timezone.localdate()
    total = 0
    for company in Company.all_tenants.filter(is_active=True):  # system job across tenants
        with context.tenant_context(company.tenant_id, company.pk):
            total += services.process_range(company, today - dt.timedelta(days=1), today)
    return total
