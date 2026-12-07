import datetime as dt
from decimal import Decimal as D

import pytest
from django.utils import timezone

from apps.attendance import services as attendance
from apps.attendance.models import AttendanceDay
from apps.core.models import ApprovalRequest
from apps.leave import services
from apps.leave.models import LeaveBalance, LeaveLedger, LeavePolicy, LeaveRequest, LeaveType
from conftest import client_for

pytestmark = pytest.mark.django_db

TODAY = timezone.localdate()


def make_type(org, code="EL", paid=True, **policy):
    lt = LeaveType.objects.create(
        tenant=org.tenant, company=org.company, code=code, name=f"{code} leave", is_paid=paid
    )
    defaults = {
        "effective_from": dt.date(2020, 1, 1),
        "accrual_frequency": "monthly",
        "accrual_amount": D("1.25"),
    }
    defaults.update(policy)
    LeavePolicy.objects.create(tenant=org.tenant, company=org.company, leave_type=lt, **defaults)
    return lt


def weekday_ahead(n: int) -> dt.date:
    day = TODAY + dt.timedelta(days=n)
    while day.weekday() == 6:
        day += dt.timedelta(days=1)
    return day


def weekday_back(n: int) -> dt.date:
    day = TODAY - dt.timedelta(days=n)
    while day.weekday() == 6:
        day -= dt.timedelta(days=1)
    return day


def apply(client, lt, start, end=None, **kw):
    body = {
        "leave_type": str(lt.public_id),
        "from_date": start.isoformat(),
        "to_date": (end or start).isoformat(),
        **kw,
    }
    return client.post("/api/v1/me/leave/requests/", body, format="json")


def year_of(org, day):
    return services.leave_year_of(org.company, day)


# ---------------------------------------------------------------------------- accruals
def test_monthly_accrual_is_idempotent_prorated_and_capped(org_a):
    lt = make_type(org_a, max_balance=D("2"))
    new = org_a.employees["fin1"]
    new.date_of_joining = dt.date(2026, 10, 16)
    new.save()
    assert services.run_accruals(org_a.company, 2026, 10) == 6
    assert services.run_accruals(org_a.company, 2026, 10) == 0  # same month again: nothing
    bal = lambda e: LeaveBalance.objects.get(employee=e, leave_type=lt).closing  # noqa: E731
    assert bal(org_a.employees["dev1"]) == D("1.25")
    assert bal(new) == D("0.5")  # 16/31 * 1.25 = 0.645 -> 0.5
    services.run_accruals(org_a.company, 2026, 9)
    assert bal(org_a.employees["dev1"]) == D("2")  # capped at max_balance


def test_gender_restricted_type_is_not_accrued_or_shown(org_a):
    make_type(org_a, "PAT", gender="male", accrual_amount=D("5"), accrual_frequency="yearly")
    assert services.run_accruals(org_a.company, 2026, 1) == 0  # every fixture employee is female
    rows = (
        client_for(org_a.employees["dev1"].user)
        .get("/api/v1/me/leave/balances/")
        .json()["balances"]
    )
    assert "PAT" not in {r["leave_type"]["code"] for r in rows}


# ---------------------------------------------------------------------------- apply / approve
def test_apply_preview_approve_and_cancel_flow(org_a):
    lt = make_type(org_a)
    dev, mgr = org_a.employees["dev1"], org_a.employees["mgr"]
    start = weekday_ahead(10)
    client = client_for(dev.user)
    preview = client.post(
        "/api/v1/me/leave/preview/",
        {
            "leave_type": str(lt.public_id),
            "from_date": start.isoformat(),
            "to_date": start.isoformat(),
        },
        format="json",
    ).json()
    assert D(preview["days"]) == 1
    assert any("Not enough balance" in e for e in preview["errors"])
    assert apply(client, lt, start).status_code == 400

    services.adjust(dev, lt, year_of(org_a, start), D("3"), "opening from old HRMS")
    res = apply(client, lt, start, reason="family function")
    assert res.status_code == 201, res.json()
    approval = ApprovalRequest.objects.get(module="leave")
    assert approval.current_approver_ids == [mgr.user.pk]
    # pending days reduce what is available
    bal = client.get("/api/v1/me/leave/balances/").json()["balances"][0]
    assert D(bal["available"]) == D("2") and D(bal["pending"]) == D("1")
    overlap = apply(client, lt, start)
    assert overlap.status_code == 400 and "already have leave" in str(overlap.json())

    act = client_for(mgr.user).post(
        f"/api/v1/approvals/{approval.public_id}/act/", {"decision": "approve"}
    )
    assert act.status_code == 200, act.json()
    req = LeaveRequest.objects.get()
    assert req.status == "approved"
    balance = LeaveBalance.objects.get(employee=dev, leave_type=lt)
    assert balance.availed == 1 and balance.closing == 2

    cancel = client.post(f"/api/v1/me/leave/requests/{req.public_id}/cancel/")
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    balance.refresh_from_db()
    assert balance.availed == 0 and balance.closing == 3
    kinds = list(
        LeaveLedger.objects.filter(balance=balance).order_by("id").values_list("kind", flat=True)
    )
    assert kinds == ["adjustment", "availed", "cancelled"]


def test_approved_past_leave_marks_attendance_and_cancel_restores(org_a):
    lt = make_type(org_a)
    dev = org_a.employees["dev1"]
    day = weekday_back(4)
    services.adjust(dev, lt, year_of(org_a, day), D("5"), "credit")
    req = services.apply(dev, dev.user, lt, day, day)
    services._approved(req, None)
    d = AttendanceDay.objects.get(employee=dev, work_date=day)
    assert (d.status, d.paid_days, d.leave_days, d.leave_type_id) == ("L", 1, 1, lt.pk)
    hr = client_for(org_a.employees["hr"].user)
    res = hr.post(f"/api/v1/leave/requests/{req.public_id}/cancel/")
    assert res.status_code == 200
    assert AttendanceDay.objects.get(employee=dev, work_date=day).status == "A"


def test_half_day_leave_with_half_day_work(org_a):
    lt = make_type(org_a)
    dev = org_a.employees["dev1"]
    day = weekday_back(3)
    services.adjust(dev, lt, year_of(org_a, day), D("5"), "credit")
    req = services.apply(dev, dev.user, lt, day, day, "second_half", "second_half")
    assert req.days == D("0.5")
    services._approved(req, None)
    tz = timezone.get_current_timezone()
    attendance.record_punches(
        org_a.company,
        [
            attendance.PunchIn(dev, dt.datetime.combine(day, dt.time(9, 30), tz)),
            attendance.PunchIn(dev, dt.datetime.combine(day, dt.time(14, 0), tz)),
        ],
    )
    d = AttendanceDay.objects.get(employee=dev, work_date=day)
    assert (d.status, d.paid_days, d.lop_days) == ("L", 1, 0)


def test_unpaid_leave_without_balance_marks_lop(org_a):
    services.ensure_defaults(org_a.company)
    lop = LeaveType.objects.get(company=org_a.company, code="LOP")
    dev = org_a.employees["dev1"]
    day = weekday_back(2)
    req = services.apply(dev, dev.user, lop, day, day)
    services._approved(req, None)
    d = AttendanceDay.objects.get(employee=dev, work_date=day)
    assert (d.status, d.paid_days, d.lop_days) == ("LOP", 0, 1)
    assert not LeaveLedger.objects.exists()


def test_sandwich_rule_charges_sunday_between_leave_days(org_a):
    lt = make_type(org_a, sandwich_rule=True)
    dev = org_a.employees["dev1"]
    sat = TODAY + dt.timedelta(days=(5 - TODAY.weekday()) % 7 + 7)
    services.adjust(dev, lt, year_of(org_a, sat), D("10"), "credit")
    p = services.preview(dev, lt, sat, sat + dt.timedelta(days=2))  # Sat, Sun, Mon
    assert p.days == 3
    no_sandwich = make_type(org_a, "CL", sandwich_rule=False)
    services.adjust(dev, no_sandwich, year_of(org_a, sat), D("10"), "credit")
    assert services.preview(dev, no_sandwich, sat, sat + dt.timedelta(days=2)).days == 2


def test_policy_limits_and_probation(org_a):
    lt = make_type(org_a, max_days_per_request=D("2"), notice_days=3, allowed_in_probation=False)
    dev = org_a.employees["dev1"]
    services.adjust(dev, lt, year_of(org_a, TODAY), D("10"), "credit")
    p = services.preview(dev, lt, weekday_ahead(1), weekday_ahead(1))
    assert any("in advance" in e for e in p.errors)
    start = weekday_ahead(5)
    if (start + dt.timedelta(days=4)).year != start.year:  # late December: stay in one leave year
        start = weekday_ahead((dt.date(start.year + 1, 1, 5) - TODAY).days)
    p = services.preview(dev, lt, start, start + dt.timedelta(days=4))
    assert any("At most 2" in e for e in p.errors)
    dev.status = "probation"
    dev.save()
    assert any("probation" in e for e in services.preview(dev, lt, start, start).errors)


def test_top_employee_leave_goes_to_hr_and_nobody_self_approves(org_a):
    lt = make_type(org_a)
    boss, hr = org_a.employees["boss"], org_a.employees["hr"]
    services.adjust(boss, lt, year_of(org_a, TODAY), D("5"), "credit")
    services.apply(boss, boss.user, lt, weekday_ahead(12), weekday_ahead(12))
    assert ApprovalRequest.objects.get().current_approver_ids == [hr.user.pk]


def test_leave_in_locked_month_is_rejected(org_a):
    lt = make_type(org_a)
    dev = org_a.employees["dev1"]
    first = TODAY.replace(day=1) - dt.timedelta(days=1)
    attendance.lock_period(org_a.company, first.year, first.month, force=True)
    day = first if first.weekday() != 6 else first - dt.timedelta(days=1)
    services.adjust(dev, lt, year_of(org_a, day), D("5"), "credit")
    p = services.preview(dev, lt, day, day)
    assert any("locked" in e for e in p.errors)


# ---------------------------------------------------------------------------- year end
def test_year_end_carry_encash_lapse_is_idempotent(org_a):
    lt = make_type(org_a, carry_forward_cap=D("10"), encash_cap=D("3"))
    dev = org_a.employees["dev1"]
    services.adjust(dev, lt, 2025, D("15"), "closing 2025")
    assert services.run_year_end(org_a.company, 2025) == {"carried": 1, "encashed": 1, "lapsed": 1}
    assert services.run_year_end(org_a.company, 2025) == {"carried": 0, "encashed": 0, "lapsed": 0}
    old = LeaveBalance.objects.get(employee=dev, leave_type=lt, leave_year=2025)
    new = LeaveBalance.objects.get(employee=dev, leave_type=lt, leave_year=2026)
    assert (old.encashed, old.lapsed, old.closing) == (D("3"), D("2"), D("10"))
    assert new.opening == D("10")
    with pytest.raises(Exception, match="not ended"):
        services.run_year_end(org_a.company, TODAY.year)


# ---------------------------------------------------------------------------- admin & scope
def test_admin_config_and_balance_api_are_scoped(org_a, org_b):
    hr = client_for(org_a.employees["hr"].user)
    t = hr.post(
        "/api/v1/leave/types/",
        {"code": "SL", "name": "Sick leave", "color": "#ef4444"},
        format="json",
    )
    assert t.status_code == 201, t.json()
    pol = hr.post(
        "/api/v1/leave/policies/",
        {
            "leave_type": t.json()["public_id"],
            "effective_from": "2026-01-01",
            "accrual_frequency": "monthly",
            "accrual_amount": "1",
        },
        format="json",
    )
    assert pol.status_code == 201, pol.json()
    overlap = hr.post(
        "/api/v1/leave/policies/",
        {
            "leave_type": t.json()["public_id"],
            "effective_from": "2026-06-01",
            "accrual_frequency": "monthly",
            "accrual_amount": "1",
        },
        format="json",
    )
    assert overlap.status_code in (400, 409, 500) or overlap.status_code >= 400
    dev = org_a.employees["dev1"]
    adj = hr.post(
        "/api/v1/leave/balances/",
        {
            "employee": str(dev.public_id),
            "leave_type": t.json()["public_id"],
            "leave_year": 2026,
            "days": "2",
            "remarks": "joining bonus",
        },
        format="json",
    )
    assert adj.status_code == 201
    got = hr.get("/api/v1/leave/balances/", {"employee": str(dev.public_id), "year": 2026}).json()
    assert got["balances"][0]["closing"] == "2.00"
    assert (
        client_for(dev.user)
        .post("/api/v1/leave/types/", {"code": "X", "name": "x"}, format="json")
        .status_code
        == 403
    )
    assert (
        client_for(org_b.admin)
        .get("/api/v1/leave/balances/", {"employee": str(dev.public_id)})
        .status_code
        == 404
    )
    jobs = hr.post("/api/v1/leave/jobs/", {"job": "accrual", "month": "2026-10"}, format="json")
    assert jobs.status_code == 200 and jobs.json()["credited"] == 6


def test_team_calendar_and_requests_visible_to_manager_only_for_team(org_a):
    lt = make_type(org_a)
    for key in ("dev1", "fin1"):
        e = org_a.employees[key]
        services.adjust(e, lt, year_of(org_a, TODAY), D("5"), "credit")
        services.apply(e, e.user, lt, weekday_ahead(15), weekday_ahead(15))
    month = f"{weekday_ahead(15):%Y-%m}"
    mgr = client_for(org_a.employees["mgr"].user)
    assert [
        r["employee"]["name"] for r in mgr.get("/api/v1/leave/calendar/", {"month": month}).json()
    ] == ["Devi Test"]
    assert len(mgr.get("/api/v1/leave/requests/").json()["results"]) == 1
    assert (
        len(client_for(org_a.employees["hr"].user).get("/api/v1/leave/requests/").json()["results"])
        == 2
    )


def test_opening_balance_import(org_a, django_capture_on_commit_callbacks):
    import io

    from django.core.files.uploadedfile import SimpleUploadedFile
    from openpyxl import Workbook

    from apps.core.models import ImportJob

    make_type(org_a)
    wb = Workbook()
    ws = wb.active
    ws.title = "data"
    ws.append(["employee_code*", "leave_type_code*", "leave_year*", "opening_days*"])
    ws.append([org_a.employees["dev1"].employee_code, "EL", 2026, "7.5"])
    ws.append([org_a.employees["dev1"].employee_code, "EL", 2026, "2"])  # second opening refused
    ws.append(["NOPE", "EL", 2026, "1"])
    buf = io.BytesIO()
    wb.save(buf)
    with django_capture_on_commit_callbacks(execute=True):
        client_for(org_a.admin).post(
            "/api/v1/imports/",
            {
                "kind": "leave_opening_balances",
                "file": SimpleUploadedFile("o.xlsx", buf.getvalue()),
            },
            format="multipart",
        )
    job = ImportJob.objects.get()
    assert (job.success_rows, job.error_rows) == (1, 2)
    assert LeaveBalance.objects.get(employee=org_a.employees["dev1"]).opening == D("7.5")
