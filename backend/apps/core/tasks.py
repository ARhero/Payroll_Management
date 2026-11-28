from __future__ import annotations

from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from apps.core.models import Notification


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def deliver_email(self, notification_id: int) -> None:
    # Email rows are delivered by a system worker across tenants.
    notification = Notification.all_tenants.select_related("user").get(pk=notification_id)
    if notification.status == Notification.Status.SENT:
        return
    try:
        send_mail(
            notification.title,
            notification.body,
            settings.DEFAULT_FROM_EMAIL,
            [notification.user.email],
        )
    except Exception as exc:
        notification.status = Notification.Status.FAILED
        notification.error = str(exc)[:1000]
        notification.save(update_fields=["status", "error"])
        raise self.retry(exc=exc) from exc
    notification.status = Notification.Status.SENT
    notification.sent_at = timezone.now()
    notification.save(update_fields=["status", "sent_at"])


@shared_task
def run_import(job_id: int) -> None:
    from apps.core.imports import execute_import

    execute_import(job_id)
