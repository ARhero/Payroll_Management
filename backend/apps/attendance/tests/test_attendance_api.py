import datetime as dt
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.utils import timezone
from openpyxl import Workbook
from rest_framework.test import APIClient

from apps.attendance import services
from apps.attendance.models import (
    AttendanceDay,
    AttendancePeriod,
    AttendanceSummary,
    Holiday,
    HolidayCalendar,
    Punch,
    ShiftAssignment,
)
from apps.core.models import ApprovalRequest, AuditLog
from conftest import client_for

pytestmark = pytest.mark.django_db


def working_day(days_back: int) -> dt.date:
    """A recent date that is not a Sunday (default weekly off)."""
    day = timezone.localdate() - dt.timedelta(days=days_back)
    return day - dt.timedelta(days=1) if day.weekday() == 6 else day


def aware(day: dt.date, h: int, m: int = 0) -> dt.datetime:
    return timezone.make_aware(dt.datetime.combine(day, dt.time(h, m)))


def last_month() -> tuple[int, int]:
    first = timezone.localdate().replace(day=1) - dt.timedelta(days=1)
    return first.year, first.month


def day_of(employee, day):
    return AttendanceDay.objects.get(employee=employee, work_date=day)


# ---------------------------------------------------------------------------- devices
def test_device_key_ingests_punches_and_computes_days(org_a, org_b):
    hr = client_for(org_a.employees["hr"].user)
    res = hr.post(
        "/api/v1/attendance/devices/",
        {"name": "Gate 1", "branch": str(org_a.branch.public_id)},
        format="json",
    )
    assert res.status_code == 201, res.json()
    key = res.json()["api_key"]
    day = working_day(3)
    dev = org_a.employees["dev1"]
    device = APIClient()
    payload = [
        {
            "employee_code": dev.employee_code,
            "timestamp": aware(day, 9, 25).isoformat(),
            "direction": "in",
        },
        {
            "employee_code": dev.employee_code,
            "timestamp": aware(day, 18, 40).isoformat(),
            "direction": "out",
        },
        {
            "employee_code": org_b.employees["dev1"].employee_code,
            "timestamp": aware(day, 9).isoformat(),
        },
        {"employee_code": "NOPE", "timestamp": aware(day, 9).isoformat()},
    ]
    out = device.post(
        "/api/v1/attendance/device/punches/", payload, format="json", HTTP_X_DEVICE_KEY=key
    )
    assert out.status_code == 200, out.json()
    assert out.json()["stored"] == 2
    assert set(out.json()["unknown_employee_codes"]) == {
        "NOPE",
        org_b.employees["dev1"].employee_code,
    }
    assert day_of(dev, day).status == "P"
    # resending the same batch is harmless
    again = device.post(
        "/api/v1/attendance/device/punches/", payload[:2], format="json", HTTP_X_DEVICE_KEY=key
    )
    assert again.json()["stored"] == 0
    assert Punch.objects.filter(employee=dev).count() == 2
    bad = device.post(
        "/api/v1/attendance/device/punches/",
        payload[:1],
        format="json",
        HTTP_X_DEVICE_KEY="dev_wrong-key-123456789",
    )
    assert bad.status_code == 401
    # employees cannot manage devices
    assert client_for(dev.user).get("/api/v1/attendance/devices/").status_code == 403


def test_rotating_device_key_invalidates_old_one(org_a):
    hr = client_for(org_a.employees["hr"].user)
    created = hr.post(
        "/api/v1/attendance/devices/",
        {"name": "Gate", "branch": str(org_a.branch.public_id)},
        format="json",
    ).json()
    new_key = hr.post(f"/api/v1/attendance/devices/{created['public_id']}/rotate-key/").json()[
        "api_key"
    ]
    row = [
        {
            "employee_code": org_a.employees["dev1"].employee_code,
            "timestamp": aware(working_day(2), 9).isoformat(),
        }
    ]
    url = "/api/v1/attendance/device/punches/"
    assert (
        APIClient().post(url, row, format="json", HTTP_X_DEVICE_KEY=created["api_key"]).status_code
        == 401
    )
    assert APIClient().post(url, row, format="json", HTTP_X_DEVICE_KEY=new_key).status_code == 200


# ---------------------------------------------------------------------------- processing
def test_processing_marks_absence_weekly_off_and_branch_holidays(org_a):
    company = org_a.company
    start = timezone.localdate() - dt.timedelta(days=13)
    end = timezone.localdate() - dt.timedelta(days=1)
    sunday = next(d for d in services.daterange(start, end) if d.weekday() == 6)
    holiday = next(
        d for d in services.daterange(start, end) if d.weekday() not in (6,) and d != sunday
    )
    cal = HolidayCalendar.objects.create(
        tenant=org_a.tenant, company=company, name="Pune", year=holiday.year
    )
    cal.branches.set([org_a.branch2])
    Holiday.objects.create(calendar=cal, date=holiday, name="Local festival")
    services.process_range(company, start, end)
    dev1, dev2 = org_a.employees["dev1"], org_a.employees["dev2"]  # dev2 is in Pune
    assert day_of(dev1, sunday).status == "WO" and day_of(dev1, sunday).paid_days == 1
    assert day_of(dev2, holiday).status == "H"
    assert day_of(dev1, holiday).status == "A" and day_of(dev1, holiday).lop_days == 1
    assert not AttendanceDay.objects.filter(work_date__gt=timezone.localdate()).exists()


def test_shift_assignment_uses_night_rules_and_blocks_overlap(org_a):
    hr = client_for(org_a.employees["hr"].user)
    night = hr.post(
        "/api/v1/attendance/shifts/",
        {
            "code": "NGT",
            "name": "Night",
            "start_time": "22:00",
            "end_time": "06:00",
            "half_day_min_minutes": 240,
            "full_day_min_minutes": 420,
        },
        format="json",
    )
    assert night.status_code == 201, night.json()
    assert night.json()["crosses_midnight"] is True
    policies = hr.get("/api/v1/attendance/weekly-off-policies/").json()
    dev = org_a.employees["dev1"]
    day = working_day(4)
    res = hr.post(
        "/api/v1/attendance/shift-assignments/assign/",
        {
            "employees": [str(dev.public_id)],
            "shift": night.json()["public_id"],
            "weekly_off_policy": policies[0]["public_id"],
            "effective_from": (day - dt.timedelta(days=1)).isoformat(),
        },
        format="json",
    )
    assert res.status_code == 200, res.json()
    services.record_punches(
        org_a.company,
        [
            services.PunchIn(dev, aware(day, 22, 0)),
            services.PunchIn(dev, aware(day + dt.timedelta(days=1), 6, 5)),
        ],
    )
    assert day_of(dev, day).status == "P"
    assert day_of(dev, day).shift.code == "NGT"
    current = ShiftAssignment.objects.get(employee=dev)
    with pytest.raises(DatabaseError, match="overlaps"), transaction.atomic():
        ShiftAssignment.objects.create(
            tenant=org_a.tenant,
            company=org_a.company,
            employee=dev,
            shift=current.shift,
            weekly_off_policy=current.weekly_off_policy,
            effective_from=day + dt.timedelta(days=3),
        )


# ---------------------------------------------------------------------------- regularisation
def test_regularization_goes_to_manager_and_fixes_the_day(org_a):
    dev, mgr = org_a.employees["dev1"], org_a.employees["mgr"]
    day = working_day(3)
    services.record_punches(
        org_a.company, [services.PunchIn(dev, aware(day, 9, 30))]
    )  # forgot to punch out
    assert day_of(dev, day).status == "A" and day_of(dev, day).remarks == "missing punch"
    res = client_for(dev.user).post(
        "/api/v1/me/regularizations/",
        {
            "work_date": day.isoformat(),
            "in_time": "09:30",
            "out_time": "18:30",
            "reason": "Forgot to punch out",
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    approval = ApprovalRequest.objects.get(module="attendance_regularization")
    assert approval.current_approver_ids == [mgr.user.pk]
    dup = client_for(dev.user).post(
        "/api/v1/me/regularizations/",
        {
            "work_date": day.isoformat(),
            "in_time": "09:30",
            "out_time": "18:30",
            "reason": "again",
        },
        format="json",
    )
    assert dup.status_code == 400
    ok = client_for(mgr.user).post(
        f"/api/v1/approvals/{approval.public_id}/act/", {"decision": "approve"}
    )
    assert ok.status_code == 200, ok.json()
    d = day_of(dev, day)
    assert (d.status, d.source, d.worked_minutes) == ("P", "regularized", 480)


def test_regularization_window_and_future(org_a):
    dev = org_a.employees["dev1"]
    client = client_for(dev.user)
    old = timezone.localdate() - dt.timedelta(days=45)
    future = timezone.localdate() + dt.timedelta(days=2)
    for day in (old, future):
        res = client.post(
            "/api/v1/me/regularizations/",
            {
                "work_date": day.isoformat(),
                "in_time": "09:30",
                "out_time": "18:30",
                "reason": "x",
            },
            format="json",
        )
        assert res.status_code == 400


def test_top_of_org_regularization_falls_back_to_hr(org_a):
    boss, hr = org_a.employees["boss"], org_a.employees["hr"]
    services.request_regularization(
        boss, boss.user, working_day(2), dt.time(9), dt.time(18), "client visit"
    )
    assert ApprovalRequest.objects.get().current_approver_ids == [hr.user.pk]


# ---------------------------------------------------------------------------- manual edits
def test_hr_sets_day_manually_with_reason_and_audit(org_a):
    dev = org_a.employees["dev1"]
    day = working_day(2)
    hr = client_for(org_a.employees["hr"].user)
    no_reason = hr.post(
        "/api/v1/attendance/days/",
        {"employee": str(dev.public_id), "work_date": day.isoformat(), "status": "P"},
        format="json",
    )
    assert no_reason.status_code == 400
    res = hr.post(
        "/api/v1/attendance/days/",
        {
            "employee": str(dev.public_id),
            "work_date": day.isoformat(),
            "status": "P",
            "remarks": "on client site",
        },
        format="json",
    )
    assert res.status_code == 200 and res.json()["source"] == "manual"
    services.process_range(org_a.company, day, day)  # recompute keeps the override
    assert day_of(dev, day).status == "P"
    assert AuditLog.objects.filter(object_type="attendance.attendanceday").exists()
    back = hr.post(
        "/api/v1/attendance/days/",
        {"employee": str(dev.public_id), "work_date": day.isoformat(), "status": "auto"},
        format="json",
    )
    assert back.json()["status"] == "A" and back.json()["source"] == "computed"
    forbidden = client_for(dev.user).post(
        "/api/v1/attendance/days/",
        {
            "employee": str(dev.public_id),
            "work_date": day.isoformat(),
            "status": "P",
            "remarks": "me",
        },
        format="json",
    )
    assert forbidden.status_code == 403


# ---------------------------------------------------------------------------- lock
def test_month_lock_summaries_db_guard_and_unlock(org_a):
    year, month = last_month()
    start, end = services.month_bounds(year, month)
    dev = org_a.employees["dev1"]
    hr = client_for(org_a.employees["hr"].user)
    (
        services.request_regularization(
            dev,
            dev.user,
            end if end.weekday() != 6 else end - dt.timedelta(days=1),
            dt.time(9),
            dt.time(18),
            "late entry",
        )
        if (timezone.localdate() - end).days <= 30
        else None
    )
    pending = hr.get("/api/v1/attendance/periods/status/", {"month": f"{year}-{month:02d}"}).json()
    blocked = hr.post(
        "/api/v1/attendance/periods/lock/", {"month": f"{year}-{month:02d}"}, format="json"
    )
    if pending["pending"]["regularizations"]:
        assert blocked.status_code == 400
        res = hr.post(
            "/api/v1/attendance/periods/lock/",
            {"month": f"{year}-{month:02d}", "force": True},
            format="json",
        )
    else:
        res = blocked
    assert res.status_code == 200, res.json()
    period = AttendancePeriod.objects.get(company=org_a.company, period_start=start)
    assert period.is_locked
    summary = AttendanceSummary.objects.get(period=period, employee=dev)
    assert summary.paid_days + summary.lop_days == summary.employed_days == (end - start).days + 1
    day = AttendanceDay.objects.filter(employee=dev, work_date=start).get()
    with pytest.raises(DatabaseError, match="locked"), transaction.atomic():
        AttendanceDay.objects.filter(pk=day.pk).update(status="P")
    # locked months reject changes through services too
    with pytest.raises(Exception, match="locked"):
        services.set_day_manually(dev, start, "P", "x")
    rows = hr.get(f"/api/v1/attendance/periods/{period.public_id}/summaries/").json()
    assert len(rows) == 6
    assert (
        client_for(org_a.employees["mgr"].user)
        .post(
            f"/api/v1/attendance/periods/{period.public_id}/unlock/", {"reason": "x"}, format="json"
        )
        .status_code
        == 403
    )
    assert (
        hr.post(
            f"/api/v1/attendance/periods/{period.public_id}/unlock/", {}, format="json"
        ).status_code
        == 400
    )
    ok = hr.post(
        f"/api/v1/attendance/periods/{period.public_id}/unlock/",
        {"reason": "late approvals"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["is_locked"] is False
    assert not AttendanceSummary.objects.filter(period=period).exists()
    period.refresh_from_db()
    period.is_locked, period.consumed_by_payroll = True, True
    period.save()
    with pytest.raises(Exception, match="Payroll"):
        services.unlock_period(period, "x")


def test_current_month_cannot_be_locked(org_a):
    today = timezone.localdate()
    res = client_for(org_a.employees["hr"].user).post(
        "/api/v1/attendance/periods/lock/", {"month": f"{today:%Y-%m}"}, format="json"
    )
    assert res.status_code == 400


# ---------------------------------------------------------------------------- views & scope
def test_register_is_scoped_and_isolated(org_a, org_b):
    services.process_range(org_a.company, working_day(3), working_day(1))
    month = f"{timezone.localdate():%Y-%m}"
    mgr = (
        client_for(org_a.employees["mgr"].user)
        .get("/api/v1/attendance/register/", {"month": month})
        .json()
    )
    assert {r["employee"]["name"] for r in mgr["rows"]} == {
        "Manas Test",
        "Devi Test",
        "Dinesh Test",
    }
    hr = (
        client_for(org_a.employees["hr"].user)
        .get("/api/v1/attendance/register/", {"month": month})
        .json()
    )
    assert hr["count"] == 6 and len(hr["dates"]) >= 28
    other = client_for(org_b.admin).get("/api/v1/attendance/register/", {"month": month}).json()
    assert all(r["employee"]["employee_code"].startswith("BRA") for r in other["rows"])
    dev_b = org_b.employees["dev1"]
    assert (
        client_for(org_a.admin)
        .get("/api/v1/attendance/days/", {"employee": str(dev_b.public_id)})
        .status_code
        == 404
    )


def test_ess_month_view_and_web_punch(org_a):
    dev = org_a.employees["dev1"]
    client = client_for(dev.user)
    res = client.post("/api/v1/me/attendance/punch/")
    assert res.status_code == 201
    view = client.get("/api/v1/me/attendance/").json()
    assert view["shift"]["code"] == "GEN"
    assert len(view["today_punches"]) == 1
    assert any(d["work_date"] == timezone.localdate().isoformat() for d in view["days"])


def test_attendance_import(org_a, django_capture_on_commit_callbacks):
    dev, dev2 = org_a.employees["dev1"], org_a.employees["dev2"]
    day = working_day(5)
    wb = Workbook()
    ws = wb.active
    ws.title = "data"
    ws.append(["employee_code*", "date*", "in_time", "out_time", "status", "remarks"])
    ws.append([dev.employee_code, day.strftime("%d-%m-%Y"), "09:20", "18:45", "", ""])
    ws.append([dev2.employee_code, day.strftime("%d-%m-%Y"), "", "", "HD", "medical"])
    ws.append(["NOPE", day.strftime("%d-%m-%Y"), "09:00", "18:00", "", ""])
    ws.append([dev.employee_code, day.strftime("%d-%m-%Y"), "09:00", "", "P", ""])
    buf = io.BytesIO()
    wb.save(buf)
    upload = SimpleUploadedFile("att.xlsx", buf.getvalue())
    with django_capture_on_commit_callbacks(execute=True):
        res = client_for(org_a.employees["hr"].user).post(
            "/api/v1/imports/", {"kind": "attendance", "file": upload}, format="multipart"
        )
    assert res.status_code == 202
    from apps.core.models import ImportJob

    job = ImportJob.objects.get()
    assert (job.success_rows, job.error_rows) == (2, 2), job.errors
    assert day_of(dev, day).status == "P"
    assert (day_of(dev2, day).status, day_of(dev2, day).source) == ("HD", "import")


def test_hr_enters_in_out_times_and_shift_rules_decide(org_a):
    dev = org_a.employees["dev1"]
    day = working_day(2)
    hr = client_for(org_a.employees["hr"].user)
    url = "/api/v1/attendance/days/"
    base = {"employee": str(dev.public_id), "work_date": day.isoformat()}
    # A wrong punch is replaced by the HR-entered times.
    services.record_punches(
        org_a.company, [services.PunchIn(dev, aware(day, 8), source=Punch.Source.WEB)]
    )
    services.set_day_manually(dev, day, "A", "marked absent earlier")
    missing_out = hr.post(url, {**base, "in_time": "09:00", "remarks": "x"}, format="json")
    assert missing_out.status_code == 400
    assert "out_time" in missing_out.json()["error"]["fields"]
    both = hr.post(
        url,
        {**base, "status": "P", "in_time": "09:00", "out_time": "18:00", "remarks": "x"},
        format="json",
    )
    assert both.status_code == 400
    no_reason = hr.post(url, {**base, "in_time": "09:00", "out_time": "18:00"}, format="json")
    assert "remarks" in no_reason.json()["error"]["fields"]
    res = hr.post(
        url,
        {**base, "in_time": "09:00", "out_time": "18:00", "remarks": "forgot to punch"},
        format="json",
    )
    assert res.status_code == 200, res.json()
    body = res.json()
    assert body["status"] == "P" and body["source"] == "regularized"
    assert timezone.localtime(dt.datetime.fromisoformat(body["first_in"])).hour == 9
    # A later correction for the same day wins; a short day is not a full Present.
    short = hr.post(
        url,
        {**base, "in_time": "09:00", "out_time": "10:00", "remarks": "left early"},
        format="json",
    )
    assert short.json()["status"] != "P"
    services.process_range(org_a.company, day, day)
    assert day_of(dev, day).status == short.json()["status"]
    assert AuditLog.objects.filter(object_type="attendance.regularizationrequest").exists()


def test_bulk_mark_skips_offs_and_leave_and_is_scoped(org_a, org_b):
    hr = client_for(org_a.employees["hr"].user)
    dev1, dev2 = org_a.employees["dev1"], org_a.employees["dev2"]
    end = timezone.localdate() - dt.timedelta(days=1)
    start = end - dt.timedelta(days=6)  # a full week: includes one Sunday
    body = {
        "employees": [str(dev1.public_id), str(dev2.public_id)],
        "from_date": start.isoformat(),
        "to": end.isoformat(),
        "status": "P",
        "remarks": "device was down",
    }
    res = hr.post("/api/v1/attendance/days/bulk/", body, format="json")
    assert res.status_code == 200, res.json()
    assert res.json() == {"updated": 12, "skipped": 2}
    sunday = next(d for d in services.daterange(start, end) if d.weekday() == 6)
    assert day_of(dev1, sunday).status == "WO"
    weekday = next(d for d in services.daterange(start, end) if d.weekday() != 6)
    assert day_of(dev2, weekday).status == "P" and day_of(dev2, weekday).source == "manual"
    every_day = hr.post(
        "/api/v1/attendance/days/bulk/",
        {**body, "status": "A", "only_working_days": False},
        format="json",
    )
    assert every_day.json() == {"updated": 14, "skipped": 0}
    future = hr.post(
        "/api/v1/attendance/days/bulk/",
        {**body, "to": (timezone.localdate() + dt.timedelta(days=1)).isoformat()},
        format="json",
    )
    assert future.status_code == 400
    no_reason = hr.post("/api/v1/attendance/days/bulk/", {**body, "remarks": ""}, format="json")
    assert "remarks" in no_reason.json()["error"]["fields"]
    # Another organisation's employee is not found, and nothing is written.
    other = org_b.employees["dev1"]
    leak = hr.post(
        "/api/v1/attendance/days/bulk/",
        {**body, "employees": [str(dev1.public_id), str(other.public_id)]},
        format="json",
    )
    assert leak.status_code == 404
    assert not AttendanceDay.objects.filter(employee=other).exists()
    forbidden = client_for(dev1.user).post("/api/v1/attendance/days/bulk/", body, format="json")
    assert forbidden.status_code == 403
