from celery import shared_task

from apps.core import context

from .models import PayrollRun, Payslip


@shared_task
def process_run_task(run_id: int, user_id: int | None = None) -> str:
    from . import services

    run = PayrollRun.all_tenants.get(pk=run_id)  # task runs outside a request
    context.set_meta(context.RequestMeta(request_id=f"payroll-{run_id}", user_id=user_id))
    with context.tenant_context(run.tenant_id, run.company_id):
        return services.process_run(run).status


PAYSLIP_CHUNK = 250  # payslips per task, so several workers render a large run in parallel


@shared_task
def generate_payslips(run_id: int) -> int:
    """Fan out payslip rendering in chunks (PDF rendering dominates; D-054)."""
    run = PayrollRun.all_tenants.get(pk=run_id)  # task runs outside a request
    with context.tenant_context(run.tenant_id, run.company_id):
        ids = list(
            run.employees.filter(payslip__isnull=True).order_by("pk").values_list("pk", flat=True)
        )
    for i in range(0, len(ids), PAYSLIP_CHUNK):
        generate_payslip_chunk.delay(run_id, ids[i : i + PAYSLIP_CHUNK])
    return len(ids)


@shared_task
def generate_payslip_chunk(run_id: int, employee_row_ids: list[int]) -> int:
    from . import outputs
    from .services import settings_for

    run = PayrollRun.all_tenants.select_related("company").get(pk=run_id)
    with context.tenant_context(run.tenant_id, run.company_id):
        count = outputs.generate_payslips(run, employee_row_ids)
        if not settings_for(run.company).email_payslips:
            return count
        for slip_id in Payslip.objects.filter(
            payroll_employee_id__in=employee_row_ids, emailed_at__isnull=True
        ).values_list("pk", flat=True):
            email_payslip.delay(slip_id)
    return count


@shared_task(bind=True, max_retries=3, default_retry_delay=120)
def email_payslip(self, slip_id: int) -> None:
    from . import outputs

    slip = Payslip.objects.select_related(
        "payroll_employee__run", "payroll_employee__employee__user"
    ).get(pk=slip_id)
    with context.tenant_context(slip.payroll_employee.tenant_id, slip.payroll_employee.company_id):
        try:
            outputs.email_payslip(slip)
        except Exception as exc:
            raise self.retry(exc=exc) from exc
