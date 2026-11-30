from celery import shared_task

from apps.core import context

from . import services
from .models import ReportExport


@shared_task
def generate_export(job_id: int) -> str:
    job = ReportExport.all_tenants.select_related("company").get(pk=job_id)  # task by id
    with context.tenant_context(job.tenant_id, job.company_id):
        return services.generate(job).status
