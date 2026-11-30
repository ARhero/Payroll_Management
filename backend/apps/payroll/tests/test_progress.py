"""Run progress is visible while the run is still being computed (one open transaction)."""

from __future__ import annotations

import pytest
from django.core.cache import cache

from apps.payroll import services
from apps.payroll.models import PayrollRun
from apps.payroll.tests.conftest import close_month
from conftest import client_for, grant

pytestmark = pytest.mark.django_db


def test_progress_is_published_while_processing(payroll_org, monkeypatch):
    org = payroll_org
    close_month(org, 2026, 8)
    run = services.create_run(org.company, 2026, 8)
    seen: list[tuple[int, int]] = []
    original = services._set_progress

    def spy(run_id: int, processed: int, total: int) -> None:
        original(run_id, processed, total)
        seen.append(cache.get(services._progress_key(run_id)))

    monkeypatch.setattr(services, "_set_progress", spy)
    run = services.process_run(run)
    assert seen[0] == (0, 6)  # total known before the first employee is computed
    assert cache.get(services._progress_key(run.pk)) is None  # cleared when done
    assert services.progress(run) == (6, 6)


def test_api_reports_live_progress(payroll_org):
    org = payroll_org
    close_month(org, 2026, 8)
    run = services.create_run(org.company, 2026, 8)
    PayrollRun.objects.filter(pk=run.pk).update(status=PayrollRun.Status.PROCESSING)
    services._set_progress(run.pk, 250, 5000)
    user = org.admin
    grant(user, "payroll_admin", org.company)
    body = client_for(user).get(f"/api/v1/payroll/runs/{run.public_id}/").json()
    assert (body["processed_employees"], body["total_employees"]) == (250, 5000)
    PayrollRun.objects.filter(pk=run.pk).update(status=PayrollRun.Status.DRAFT)
    body = client_for(user).get(f"/api/v1/payroll/runs/{run.public_id}/").json()
    assert body["processed_employees"] == 0


def test_payslips_are_generated_in_chunks(payroll_org, monkeypatch):
    from apps.payroll import tasks
    from apps.payroll.models import Payslip

    org = payroll_org
    close_month(org, 2026, 8)
    run = services.lock_run(
        services.review_run(services.process_run(services.create_run(org.company, 2026, 8)))
    )
    Payslip.objects.filter(payroll_employee__run=run).delete()
    monkeypatch.setattr(tasks, "PAYSLIP_CHUNK", 4)
    chunks: list[int] = []
    original = tasks.generate_payslip_chunk.run

    def spy(run_id: int, ids: list[int]) -> int:
        chunks.append(len(ids))
        return original(run_id, ids)

    monkeypatch.setattr(tasks.generate_payslip_chunk, "run", spy)
    assert tasks.generate_payslips.delay(run.pk).get() == 6
    assert chunks == [4, 2]
    assert Payslip.objects.filter(payroll_employee__run=run).count() == 6
    assert tasks.generate_payslips.delay(run.pk).get() == 0  # nothing left to do


@pytest.mark.django_db(transaction=True)
def test_process_endpoint_result_is_not_overwritten(payroll_org):
    """With an eager worker the task finishes inside the request; the view must not then
    reset the run to 'processing'."""
    org = payroll_org
    close_month(org, 2026, 8)
    run = services.create_run(org.company, 2026, 8)
    grant(org.admin, "payroll_admin", org.company)
    res = client_for(org.admin).post(f"/api/v1/payroll/runs/{run.public_id}/process/")
    assert res.status_code == 202
    run.refresh_from_db()
    assert run.status == PayrollRun.Status.PROCESSED
    assert run.processed_employees == 6
