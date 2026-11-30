"""Reports: catalogue by permission, scope, masking, totals against payroll, exports, saved
reports, dashboards, announcements and search."""

from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from openpyxl import load_workbook

from apps.core.models import AuditLog
from apps.employees.selectors import employees_for
from apps.payroll import services as payroll
from apps.payroll.models import PayrollLine
from apps.payroll.tests.conftest import close_month
from apps.reports.models import ReportExport
from conftest import client_for, grant

pytestmark = pytest.mark.django_db
User = get_user_model()


def lock(org, year, month):
    close_month(org, year, month)
    run = payroll.process_run(payroll.create_run(org.company, year, month))
    assert run.status == "processed", run.error
    return payroll.lock_run(payroll.review_run(run))


def user_with(org, email, role):
    u = User.objects.create_user(email, "x", tenant=org.tenant)
    grant(u, role, org.company)
    return u


def run_report(client, code, filters=None, columns=None):
    return client.post(
        f"/api/v1/reports/{code}/run/",
        {"filters": filters or {}, "columns": columns or []},
        format="json",
    )


def test_catalogue_follows_permissions(payroll_org):
    org = payroll_org
    hr = client_for(org.employees["hr"].user)
    codes = {r["code"] for r in hr.get("/api/v1/reports/").json()["reports"]}
    assert {"headcount", "attrition", "attendance_muster", "leave_register"} <= codes
    assert "salary_register" not in codes  # HR has no payroll permission
    pay = client_for(user_with(org, "pay@alpha.test", "payroll_admin"))
    codes = {r["code"] for r in pay.get("/api/v1/reports/").json()["reports"]}
    assert {"salary_register", "pf_register", "bank_statement", "tds_projection"} <= codes
    me = client_for(org.employees["dev1"].user)
    assert me.get("/api/v1/reports/").status_code == 403
    assert run_report(me, "headcount").status_code == 403


def test_salary_and_statutory_registers_match_payroll(payroll_org):
    org = payroll_org
    run = lock(org, 2026, 8)
    pay = client_for(user_with(org, "pay@alpha.test", "payroll_admin"))
    res = run_report(pay, "salary_register", {"month": "2026-08"})
    assert res.status_code == 200, res.json()
    body = res.json()
    keys = [c["key"] for c in body["columns"]]
    assert "c_BASIC" in keys and "c_PF_EE" in keys and keys[-1] == "employer"
    assert body["total_rows"] == run.employees.count()
    assert Decimal(body["totals"]["net"]) == run.total_net
    assert Decimal(body["totals"]["gross"]) == run.total_gross
    for row in body["rows"]:
        assert isinstance(row["net"], str)  # money never as float

    pf = run_report(pay, "pf_register", {"month": "2026-08"}).json()
    pf_ee = sum(
        PayrollLine.objects.filter(payroll_employee__run=run, code="PF_EE").values_list(
            "amount", flat=True
        ),
        Decimal("0"),
    )
    assert Decimal(pf["totals"]["pf_ee"]) == pf_ee
    esi = run_report(pay, "esi_register", {"month": "2026-08"}).json()
    assert [r["employee_code"] for r in esi["rows"]] == [org.employees["dev1"].employee_code]
    pt = run_report(pay, "pt_register", {"month": "2026-08"}).json()
    assert {r["state"] for r in pt["rows"]} <= {"Odisha", "Maharashtra"}

    # nothing for a month that has no locked run; a processed-only run shows with runs=all
    assert run_report(pay, "salary_register", {"month": "2026-09"}).json()["total_rows"] == 0
    close_month(org, 2026, 9)
    payroll.process_run(payroll.create_run(org.company, 2026, 9))
    assert run_report(pay, "salary_register", {"month": "2026-09"}).json()["total_rows"] == 0
    assert (
        run_report(pay, "salary_register", {"month": "2026-09", "runs": "all"}).json()["total_rows"]
        == run.employees.count()
    )


def test_bank_statement_masks_unless_view_sensitive_and_audits(payroll_org):
    org = payroll_org
    lock(org, 2026, 8)
    fin = client_for(user_with(org, "fin@alpha.test", "finance"))
    rows = run_report(fin, "bank_statement", {"month": "2026-08"}).json()["rows"]
    assert rows and all(r["account_number"].startswith("XXXX") for r in rows)
    assert not AuditLog.objects.filter(action="report.view_sensitive").exists()

    pay = client_for(user_with(org, "pay@alpha.test", "payroll_admin"))
    rows = run_report(pay, "bank_statement", {"month": "2026-08"}).json()["rows"]
    dev1 = org.employees["dev1"]
    row = next(r for r in rows if r["employee_code"] == dev1.employee_code)
    assert row["account_number"] == f"5000{dev1.pk:08d}"
    assert AuditLog.objects.filter(
        action="report.view_sensitive", object_id="bank_statement"
    ).exists()
    # a column list without the sensitive column does not count as viewing PII
    before = AuditLog.objects.filter(action="report.view_sensitive").count()
    run_report(pay, "bank_statement", {"month": "2026-08"}, ["employee_code", "net"])
    assert AuditLog.objects.filter(action="report.view_sensitive").count() == before


def test_filters_are_validated(payroll_org):
    pay = client_for(user_with(payroll_org, "pay@alpha.test", "payroll_admin"))
    res = run_report(pay, "salary_register", {})
    assert res.status_code == 400 and "month" in str(res.json())
    assert run_report(pay, "salary_register", {"month": "2026-13"}).status_code == 400
    assert run_report(pay, "headcount", {"group_by": "salary"}).status_code == 400
    assert run_report(pay, "headcount", {"branch": "not-a-uuid"}).status_code == 400
    assert run_report(pay, "nope", {}).status_code in (400, 404)


def test_manager_sees_only_their_team(payroll_org):
    org = payroll_org
    mgr = org.employees["mgr"]
    grant(mgr.user, "reporting_manager", org.company, scope="team")
    client = client_for(mgr.user)
    body = run_report(client, "headcount", {"group_by": "branch"}).json()
    from apps.core.rbac import effective_permissions

    expected = employees_for(
        mgr.user.pk,
        org.company.pk,
        effective_permissions(mgr.user.pk, org.company.pk),
        "employee.view",
    ).count()
    assert body["totals"]["headcount"] == expected < 6
    codes = {r["code"] for r in client.get("/api/v1/reports/").json()["reports"]}
    assert "salary_register" not in codes and "attendance_muster" in codes


def test_headcount_and_attrition(payroll_org):
    org = payroll_org
    hr = client_for(org.employees["hr"].user)
    fin1 = org.employees["fin1"]
    fin1.date_of_leaving = dt.date(2026, 6, 30)
    fin1.status = "separated"
    fin1.save()
    body = run_report(hr, "headcount", {"as_of": "2026-07-01", "group_by": "department"}).json()
    by = {r["group"]: r for r in body["rows"]}
    assert by["Engineering"]["headcount"] == 5 and "Finance" not in by
    assert by["Engineering"]["share"] == "100.00"

    body = run_report(
        hr, "attrition", {"from": "2026-04-01", "to": "2027-03-31", "group_by": "department"}
    ).json()
    fin = {r["group"]: r for r in body["rows"]}["Finance"]
    assert (fin["opening"], fin["leavers"], fin["closing"]) == (1, 1, 0)
    assert fin["attrition"] == "200.00"  # 1 leaver / average(1, 0)
    assert body["totals"]["leavers"] == 1


def test_ctc_tds_and_loans(payroll_org):
    org = payroll_org
    lock(org, 2026, 8)
    pay = client_for(user_with(org, "pay@alpha.test", "payroll_admin"))
    body = run_report(pay, "ctc", {"as_of": "2026-08-15", "breakup": "yes"}).json()
    boss = next(
        r for r in body["rows"] if r["employee_code"] == org.employees["boss"].employee_code
    )
    assert boss["annual_ctc"] == "2400000.00" and "c_BASIC" in boss
    tds = run_report(pay, "tds_projection", {"fy": "2026"}).json()
    assert tds["total_rows"] == 6
    row = next(r for r in tds["rows"] if r["employee_code"] == org.employees["boss"].employee_code)
    assert Decimal(row["balance"]) == Decimal(row["total_tax"]) - Decimal(row["tds_till_date"])
    assert run_report(pay, "loan_outstanding", {}).json()["total_rows"] == 0


@pytest.mark.parametrize("fmt", ["xlsx", "pdf"])
def test_export_runs_in_background_and_audits(payroll_org, django_capture_on_commit_callbacks, fmt):
    org = payroll_org
    run = lock(org, 2026, 8)
    user = user_with(org, "pay@alpha.test", "payroll_admin")
    pay = client_for(user)
    with django_capture_on_commit_callbacks(execute=True):
        res = pay.post(
            "/api/v1/reports/exports/",
            {"report": "salary_register", "format": fmt, "filters": {"month": "2026-08"}},
            format="json",
        )
    assert res.status_code == 202, res.json()
    job = ReportExport.objects.get(public_id=res.json()["public_id"])
    assert job.status == "done", job.error
    assert job.row_count == 6
    assert pay.get(f"/api/v1/reports/exports/{job.public_id}/").json()["status"] == "done"
    assert pay.get(f"/api/v1/reports/exports/{job.public_id}/file/").json()["url"]
    content = job.file.read()
    if fmt == "xlsx":
        ws = load_workbook(io.BytesIO(content)).active
        assert "Salary register" in ws["A1"].value
        header = [c.value for c in ws[5]]
        assert header[:2] == ["Code", "Name"] and "Net pay" in header
        net_col = header.index("Net pay")
        values = [r[net_col].value for r in ws.iter_rows(min_row=6, max_row=11)]
        assert sum(Decimal(str(v)) for v in values) == run.total_net
        assert Decimal(str(ws.cell(row=12, column=net_col + 1).value)) == run.total_net  # totals
    else:
        text = content.decode("utf-8")
        assert "Salary register" in text and "₹" in text and "Total" in text
    assert AuditLog.objects.filter(action="report.export", object_id=str(job.public_id)).exists()
    # someone else cannot see the job or its file
    other = client_for(user_with(org, "pay2@alpha.test", "payroll_admin"))
    assert other.get(f"/api/v1/reports/exports/{job.public_id}/file/").status_code == 404


def test_pdf_export_refuses_huge_reports(
    payroll_org, django_capture_on_commit_callbacks, monkeypatch
):
    from apps.reports import services

    monkeypatch.setattr(services, "PDF_MAX_ROWS", 2)
    lock(payroll_org, 2026, 8)
    pay = client_for(user_with(payroll_org, "pay@alpha.test", "payroll_admin"))
    with django_capture_on_commit_callbacks(execute=True):
        res = pay.post(
            "/api/v1/reports/exports/",
            {"report": "salary_register", "format": "pdf", "filters": {"month": "2026-08"}},
            format="json",
        )
    job = ReportExport.objects.get(public_id=res.json()["public_id"])
    assert job.status == "failed" and "use Excel" in job.error


def test_export_needs_export_permission(payroll_org):
    org = payroll_org
    from apps.core.models import Permission, Role, RoleAssignment

    # a custom role that can view reports but not export them

    role = Role.objects.create(
        tenant=org.tenant, code="viewer", name="Viewer", default_scope="company"
    )
    role.permissions.set(
        Permission.objects.filter(module__in=["report", "employee"], action="view")
    )
    u = User.objects.create_user("viewer@alpha.test", "x", tenant=org.tenant)
    RoleAssignment.all_tenants.create(
        tenant=org.tenant, user=u, role=role, company=org.company, scope="company"
    )
    c = client_for(u)
    assert run_report(c, "headcount").status_code == 200
    res = c.post(
        "/api/v1/reports/exports/", {"report": "headcount", "format": "xlsx"}, format="json"
    )
    assert res.status_code == 403


def test_saved_reports_owner_and_sharing(payroll_org, org_b):
    org = payroll_org
    hr_user = org.employees["hr"].user
    hr = client_for(hr_user)
    res = hr.post(
        "/api/v1/reports/saved/",
        {
            "name": "Engineering headcount",
            "report_code": "headcount",
            "columns": ["group", "headcount"],
            "filters": {"group_by": "branch", "department": str(org.dept.public_id)},
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    sid = res.json()["public_id"]
    other = client_for(user_with(org, "hr2@alpha.test", "hr_manager"))
    assert other.get("/api/v1/reports/saved/").json()["count"] == 0
    hr.patch(f"/api/v1/reports/saved/{sid}/", {"is_shared": True}, format="json")
    listed = other.get("/api/v1/reports/saved/").json()["results"]
    assert [s["name"] for s in listed] == ["Engineering headcount"] and not listed[0]["mine"]
    assert (
        other.patch(f"/api/v1/reports/saved/{sid}/", {"name": "x"}, format="json").status_code
        == 403
    )
    assert other.delete(f"/api/v1/reports/saved/{sid}/").status_code == 403
    # a saved report needs a valid filter set and a report the user can run
    bad = hr.post(
        "/api/v1/reports/saved/",
        {"name": "x", "report_code": "salary_register", "filters": {}},
        format="json",
    )
    assert bad.status_code == 400
    # other tenants never see it
    outsider = client_for(org_b.admin)
    assert outsider.get("/api/v1/reports/saved/").json()["count"] == 0
    assert outsider.delete(f"/api/v1/reports/saved/{sid}/").status_code == 404
    assert hr.delete(f"/api/v1/reports/saved/{sid}/").status_code == 204


def test_cross_tenant_reports_do_not_leak(payroll_org, org_b):
    lock(payroll_org, 2026, 8)
    outsider = client_for(org_b.admin)
    body = run_report(outsider, "salary_register", {"month": "2026-08"}).json()
    assert body["total_rows"] == 0
    body = run_report(outsider, "headcount").json()
    assert body["totals"]["headcount"] == 6  # org_b's own six employees only
    found = outsider.get("/api/v1/search/?q=Devi").json()["employees"]
    assert [e["employee_code"] for e in found] == [org_b.employees["dev1"].employee_code]


def test_dashboards(payroll_org):
    org = payroll_org
    lock(org, 2026, 7)
    lock(org, 2026, 8)
    hr = client_for(org.employees["hr"].user)
    body = hr.get("/api/v1/dashboards/hr/").json()
    assert body["headcount"] == 6 and len(body["trend"]) == 12
    assert "celebrations" in body and "pending_approvals" in body
    assert hr.get("/api/v1/dashboards/payroll/").status_code == 403

    pay = client_for(user_with(org, "pay@alpha.test", "payroll_admin"))
    body = pay.get("/api/v1/dashboards/payroll/").json()
    assert [t["month"] for t in body["trend"]][-2:] == ["2026-07-01", "2026-08-01"]
    assert body["latest_month"] == "2026-08-01"
    assert any(b["code"] == "BASIC" for b in body["breakup"])
    assert pay.get("/api/v1/dashboards/compliance/").status_code == 200

    me = client_for(org.employees["dev1"].user)
    assert me.get("/api/v1/dashboards/hr/").status_code in (200, 403)
    assert me.get("/api/v1/dashboards/payroll/").status_code == 403
    mine = me.get("/api/v1/dashboards/me/").json()
    assert mine["payslip"] is None or mine["payslip"]["month"] == "2026-08-01"
    assert isinstance(mine["leave"], list)


def test_announcements(payroll_org, org_b):
    org = payroll_org
    hr = client_for(org.employees["hr"].user)
    res = hr.post(
        "/api/v1/announcements/",
        {"title": "Office closed Friday", "body": "Maintenance work."},
        format="json",
    )
    assert res.status_code == 201, res.json()
    hr.post(
        "/api/v1/announcements/",
        {"title": "Pune town hall", "body": "Pune only", "branch": str(org.branch2.public_id)},
        format="json",
    )
    hr.post(
        "/api/v1/announcements/",
        {
            "title": "Old news",
            "body": "x",
            "published_on": "2020-01-01",
            "expires_on": "2020-01-31",
        },
        format="json",
    )
    dev1 = client_for(org.employees["dev1"].user)  # Bhubaneswar
    titles = [a["title"] for a in dev1.get("/api/v1/dashboards/me/").json()["announcements"]]
    assert titles == ["Office closed Friday"]
    dev2 = client_for(org.employees["dev2"].user)  # Pune
    titles = {a["title"] for a in dev2.get("/api/v1/dashboards/me/").json()["announcements"]}
    assert titles == {"Office closed Friday", "Pune town hall"}
    assert (
        dev1.post("/api/v1/announcements/", {"title": "x", "body": "y"}, format="json").status_code
        == 403
    )
    assert client_for(org_b.admin).get("/api/v1/announcements/").json()["count"] == 0
    bad = hr.post(
        "/api/v1/announcements/",
        {"title": "x", "body": "y", "published_on": "2026-05-02", "expires_on": "2026-05-01"},
        format="json",
    )
    assert bad.status_code == 400


def test_search_respects_scope(payroll_org):
    org = payroll_org
    hr = client_for(org.employees["hr"].user)
    found = hr.get("/api/v1/search/?q=dinesh").json()["employees"]
    assert [e["employee_code"] for e in found] == [org.employees["dev2"].employee_code]
    assert hr.get("/api/v1/search/?q=d").json()["employees"] == []  # too short
    me = client_for(org.employees["dev1"].user)
    assert me.get("/api/v1/search/?q=dinesh").json()["employees"] == []
    assert [e["name"] for e in me.get("/api/v1/search/?q=devi").json()["employees"]] == [
        "Devi Test"
    ]
