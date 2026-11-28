from celery import shared_task

from . import services


@shared_task
def sync_job_assignments() -> int:
    """Daily (beat): apply future-dated transfers/promotions whose date has arrived."""
    return services.sync_current_assignments()
