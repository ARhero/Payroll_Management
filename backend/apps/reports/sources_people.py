"""People, time, asset and training reports."""

from __future__ import annotations

import calendar
import datetime as dt
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db.models import Q

from apps.assets.models import Asset, AssetAssignment
from apps.attendance.models import AttendanceDay, DayStatus
from apps.employees.models import Employee
from apps.exit.models import ExitRequest
from apps.leave.models import LeaveBalance
from apps.training.models import Enrollment, Program

from .registry import (
    BRANCH,
    BRANCH_COL,
    CODE,
    DEPARTMENT,
    DEPT,
    GROUP_BY,
    MONTH,
    NAME,
    Column,
    Context,
    FilterSpec,
    Result,
    employee_cells,
    report,
)

ZERO = Decimal("0")
HUNDRED = Decimal("100")


# ---------------------------------------------------------------------------- attendance muster
@report(
    "attendance_muster",
    "Attendance muster",
    category="Time",
    description="Day-by-day attendance status for the month with totals.",
    permission="attendance.view",
    columns=(
        CODE,
        NAME,
        DEPT,
        Column("present", "Present", "number", total=True),
        Column("half_days", "Half days", "number", total=True),
        Column("absent", "Absent", "number", total=True),
        Column("leave_days", "Leave days", "days", total=True),
        Column("weekly_offs", "Weekly offs", "number", total=True),
        Column("holidays", "Holidays", "number", total=True),
        Column("lop_days", "LOP days", "days", total=True),
        Column("paid_days", "Paid days", "days", total=True),
    ),
    filters=(MONTH, BRANCH, DEPARTMENT),
)
def attendance_muster(ctx: Context) -> Result:
    from .registry import REPORTS

    start: dt.date = ctx.params["month"]
    last = calendar.monthrange(start.year, start.month)[1]
    end = start.replace(day=last)
    days = (
        AttendanceDay.objects.filter(
            employee__in=ctx.employees, work_date__gte=start, work_date__lte=end
        )
        .select_related("employee__department", "employee__branch")
        .order_by("employee__employee_code", "work_date")
    )
    rows: dict[int, dict[str, Any]] = {}
    for d in days:
        row = rows.setdefault(
            d.employee_id,
            {
                **employee_cells(d.employee),
                "present": 0,
                "half_days": 0,
                "absent": 0,
                "leave_days": ZERO,
                "weekly_offs": 0,
                "holidays": 0,
                "lop_days": ZERO,
                "paid_days": ZERO,
            },
        )
        row[f"d{d.work_date.day:02d}"] = d.status
        row["present"] += d.status == DayStatus.PRESENT
        row["half_days"] += d.status == DayStatus.HALF_DAY
        row["absent"] += d.status == DayStatus.ABSENT
        row["weekly_offs"] += d.status == DayStatus.WEEKLY_OFF
        row["holidays"] += d.status == DayStatus.HOLIDAY
        row["leave_days"] += d.leave_days
        row["lop_days"] += d.lop_days
        row["paid_days"] += d.paid_days
    base = list(REPORTS["attendance_muster"].columns)
    day_cols = [Column(f"d{n:02d}", f"{n}") for n in range(1, last + 1)]
    notes = ["Codes: " + ", ".join(f"{c.value} {c.label.lower()}" for c in DayStatus)]
    return Result(list(rows.values()), columns=base[:3] + day_cols + base[3:], notes=notes)


# ---------------------------------------------------------------------------- leave register
@report(
    "leave_register",
    "Leave register",
    category="Time",
    description="Leave balances for the leave year: opening, credits, availed and closing.",
    permission="leave.view",
    columns=(
        CODE,
        NAME,
        DEPT,
        Column("leave_type", "Leave type"),
        Column("opening", "Opening", "days", total=True),
        Column("accrued", "Accrued", "days", total=True),
        Column("adjusted", "Adjusted", "days", total=True, default=False),
        Column("availed", "Availed", "days", total=True),
        Column("encashed", "Encashed", "days", total=True, default=False),
        Column("lapsed", "Lapsed", "days", total=True, default=False),
        Column("closing", "Closing", "days", total=True),
    ),
    filters=(
        FilterSpec("year", "Leave year", "year", required=True),
        FilterSpec("leave_type", "Leave type code", "choice", choices=()),
        BRANCH,
        DEPARTMENT,
    ),
)
def leave_register(ctx: Context) -> Result:
    qs = LeaveBalance.objects.filter(
        employee__in=ctx.employees, leave_year=ctx.params["year"]
    ).select_related("employee__department", "employee__branch", "leave_type")
    if code := ctx.params.get("leave_type"):
        qs = qs.filter(leave_type__code=code)
    rows = []
    for b in qs.order_by("employee__employee_code", "leave_type__code"):
        closing = b.opening + b.accrued + b.adjusted - b.availed - b.encashed - b.lapsed
        rows.append(
            {
                **employee_cells(b.employee),
                "leave_type": b.leave_type.name,
                "opening": b.opening,
                "accrued": b.accrued,
                "adjusted": b.adjusted,
                "availed": b.availed,
                "encashed": b.encashed,
                "lapsed": b.lapsed,
                "closing": closing,
            }
        )
    return Result(rows)


# ---------------------------------------------------------------------------- headcount / attrition
def _employed_on(qs: Any, day: dt.date) -> Any:
    return qs.filter(date_of_joining__lte=day).filter(
        Q(date_of_leaving__isnull=True) | Q(date_of_leaving__gte=day)
    )


def _group_key(e: Employee, by: str) -> str:
    if by == "employment_type":
        return e.get_employment_type_display()
    if by == "gender":
        return e.get_gender_display()
    related = getattr(e, by, None)
    return related.name if related is not None else "(none)"


GROUPED = ("branch", "department", "designation", "grade")


@report(
    "headcount",
    "Headcount",
    category="People",
    description="Employees on the rolls on a date, grouped by the dimension you choose. Uses each "
    "employee's current department, branch and grade.",
    permission="employee.view",
    columns=(
        Column("group", "Group"),
        Column("headcount", "Headcount", "number", total=True),
        Column("female", "Women", "number", total=True),
        Column("male", "Men", "number", total=True),
        Column("other", "Other", "number", total=True, default=False),
        Column("on_notice", "On notice", "number", total=True),
        Column("share", "Share %", "percent"),
    ),
    filters=(FilterSpec("as_of", "As of", "date"), GROUP_BY, BRANCH, DEPARTMENT),
)
def headcount(ctx: Context) -> Result:
    day = ctx.params.get("as_of") or ctx.today
    by = ctx.params.get("group_by") or "department"
    emps = list(_employed_on(ctx.employees, day).select_related(*GROUPED))
    groups: dict[str, dict[str, Any]] = {}
    for e in emps:
        g = groups.setdefault(
            _group_key(e, by),
            {"headcount": 0, "female": 0, "male": 0, "other": 0, "on_notice": 0},
        )
        g["headcount"] += 1
        g[e.gender if e.gender in ("female", "male") else "other"] += 1
        g["on_notice"] += e.status == "notice"
    total = len(emps)
    rows = [
        {
            "group": name,
            **g,
            "share": _pct(Decimal(g["headcount"]), Decimal(total)),
        }
        for name, g in sorted(groups.items())
    ]
    return Result(rows)


def _pct(part: Decimal, whole: Decimal) -> Decimal | None:
    if whole == 0:
        return None
    return (part * HUNDRED / whole).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def fy_start(day: dt.date) -> dt.date:
    return dt.date(day.year if day.month >= 4 else day.year - 1, 4, 1)


@report(
    "attrition",
    "Attrition",
    category="People",
    description="Joiners, leavers and attrition % for a period: leavers ÷ average of opening and "
    "closing headcount.",
    permission="employee.view",
    columns=(
        Column("group", "Group"),
        Column("opening", "Opening", "number", total=True),
        Column("joiners", "Joiners", "number", total=True),
        Column("leavers", "Leavers", "number", total=True),
        Column("voluntary", "Resignations", "number", total=True),
        Column("closing", "Closing", "number", total=True),
        Column("attrition", "Attrition %", "percent"),
    ),
    filters=(
        FilterSpec("from", "From", "date"),
        FilterSpec("to", "To", "date"),
        GROUP_BY,
        BRANCH,
        DEPARTMENT,
    ),
)
def attrition(ctx: Context) -> Result:
    end: dt.date = ctx.params.get("to") or ctx.today
    start: dt.date = ctx.params.get("from") or fy_start(end)
    by = ctx.params.get("group_by") or "department"
    emps = list(
        ctx.employees.filter(date_of_joining__lte=end)
        .filter(Q(date_of_leaving__isnull=True) | Q(date_of_leaving__gte=start))
        .select_related(*GROUPED)
    )
    resigned = set(
        ExitRequest.objects.filter(
            employee__in=[e.pk for e in emps if e.date_of_leaving],
            exit_type=ExitRequest.ExitType.RESIGNATION,
        ).values_list("employee_id", flat=True)
    )
    groups: dict[str, dict[str, int]] = defaultdict(
        lambda: {"opening": 0, "joiners": 0, "leavers": 0, "voluntary": 0, "closing": 0}
    )
    before = start - dt.timedelta(days=1)
    for e in emps:
        g = groups[_group_key(e, by)]
        left = e.date_of_leaving
        if e.date_of_joining <= before and (left is None or left >= start):
            g["opening"] += 1
        if start <= e.date_of_joining <= end:
            g["joiners"] += 1
        if left is not None and start <= left <= end:
            g["leavers"] += 1
            g["voluntary"] += e.pk in resigned
        if left is None or left > end:
            g["closing"] += 1
    rows = []
    for name, g in sorted(groups.items()):
        average = Decimal(g["opening"] + g["closing"]) / 2
        rows.append({"group": name, **g, "attrition": _pct(Decimal(g["leavers"]), average)})
    return Result(rows, notes=[f"Period {start:%d-%m-%Y} to {end:%d-%m-%Y}."])


# ---------------------------------------------------------------------------- assets
@report(
    "asset_register",
    "Asset register",
    category="Assets",
    description="Company assets, their status and who holds them.",
    permission="asset.view",
    columns=(
        Column("asset_tag", "Tag"),
        Column("asset", "Asset"),
        Column("category", "Category"),
        Column("serial_no", "Serial no.", default=False),
        Column("status", "Status"),
        Column("holder_code", "Held by (code)", default=False),
        Column("holder", "Held by"),
        Column("issued_on", "Issued on", "date"),
        Column("asset_branch", "Branch", default=False),
        Column("cost", "Cost", "money", total=True),
    ),
    filters=(
        FilterSpec(
            "status",
            "Status",
            "choice",
            choices=tuple((s.value, s.label) for s in Asset.Status),
        ),
    ),
)
def asset_register(ctx: Context) -> Result:
    qs = Asset.objects.filter(company=ctx.company).select_related("category", "branch")
    if status := ctx.params.get("status"):
        qs = qs.filter(status=status)
    open_ = {
        a.asset_id: a
        for a in AssetAssignment.objects.filter(
            asset__company=ctx.company, returned_on__isnull=True
        ).select_related("employee")
    }
    in_scope = set(ctx.employees.values_list("pk", flat=True))
    rows = []
    for a in qs.order_by("asset_tag"):
        held = open_.get(a.pk)
        if not ctx.company_wide and (held is None or held.employee_id not in in_scope):
            continue
        rows.append(
            {
                "asset_tag": a.asset_tag,
                "asset": a.name,
                "category": a.category.name,
                "serial_no": a.serial_no,
                "status": a.get_status_display(),
                "holder_code": held.employee.employee_code if held else "",
                "holder": held.employee.full_name if held else "",
                "issued_on": held.issued_on if held else None,
                "asset_branch": a.branch.name if a.branch else "",
                "cost": a.cost,
            }
        )
    return Result(rows)


# ---------------------------------------------------------------------------- mandatory training
@report(
    "mandatory_training",
    "Mandatory training",
    category="People",
    description="Who has attended each mandatory programme.",
    permission="training.view",
    columns=(
        CODE,
        NAME,
        DEPT,
        BRANCH_COL,
        Column("program", "Programme"),
        Column("status", "Status"),
        Column("attended_on", "Attended on", "date"),
    ),
    filters=(
        FilterSpec(
            "show",
            "Show",
            "choice",
            choices=(("pending", "Not yet attended"), ("all", "Everyone")),
            default="pending",
        ),
        BRANCH,
        DEPARTMENT,
    ),
)
def mandatory_training(ctx: Context) -> Result:
    programs = list(Program.objects.filter(company=ctx.company, is_mandatory=True, is_active=True))
    emps = list(
        ctx.employees.filter(status__in=["active", "probation", "notice"]).select_related(
            "department", "branch"
        )
    )
    attended: dict[tuple[int, int], dt.date] = {}
    enrolled: set[tuple[int, int]] = set()
    for en in Enrollment.objects.filter(
        session__program__in=programs, employee__in=emps
    ).select_related("session"):
        key = (en.employee_id, en.session.program_id)
        if en.status == "attended":
            attended[key] = timezone_date(en.session.starts_at)
        elif en.status in ("enrolled", "nominated"):
            enrolled.add(key)
    pending_only = (ctx.params.get("show") or "pending") == "pending"
    rows = []
    for e in sorted(emps, key=lambda x: x.employee_code):
        for p in programs:
            key = (e.pk, p.pk)
            done = attended.get(key)
            if pending_only and done:
                continue
            rows.append(
                {
                    **employee_cells(e),
                    "program": p.title,
                    "status": (
                        "attended" if done else "enrolled" if key in enrolled else "not enrolled"
                    ),
                    "attended_on": done,
                }
            )
    return Result(rows)


def timezone_date(value: dt.datetime) -> dt.date:
    from django.utils import timezone

    return timezone.localtime(value).date()
