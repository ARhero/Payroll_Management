"""Role dashboards: HR, payroll, compliance and the employee's own home (D-053)."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.core.models import ApprovalRequest
from apps.core.rbac import EffectivePermissions
from apps.employees.models import Employee
from apps.employees.selectors import employees_for
from apps.org.models import Company

ZERO = Decimal("0")
ACTIVE = ("active", "probation", "notice")


def month_start(day: dt.date, back: int = 0) -> dt.date:
    index = day.year * 12 + day.month - 1 - back
    return dt.date(index // 12, index % 12 + 1, 1)


def month_end(start: dt.date) -> dt.date:
    return month_start(start, -1) - dt.timedelta(days=1)


def _employed_on(qs: Any, day: dt.date) -> Any:
    return qs.filter(date_of_joining__lte=day).filter(
        Q(date_of_leaving__isnull=True) | Q(date_of_leaving__gte=day)
    )


def _pct(part: int | Decimal, whole: Decimal) -> Decimal | None:
    if whole == 0:
        return None
    return (Decimal(part) * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------- HR
def hr(
    company: Company, user_id: int, perms: EffectivePermissions, today: dt.date
) -> dict[str, Any]:
    from apps.employees.services import celebrations

    scope = employees_for(user_id, company.pk, perms, "employee.view")
    current = scope.filter(status__in=ACTIVE)
    by_status = dict(current.values_list("status").annotate(n=Count("pk")))
    this_month = month_start(today)
    trend = []
    for back in range(11, -1, -1):
        start = month_start(today, back)
        end = min(month_end(start), today)
        trend.append(
            {
                "month": start,
                "joiners": scope.filter(date_of_joining__range=(start, end)).count(),
                "leavers": scope.filter(date_of_leaving__range=(start, end)).count(),
                "headcount": _employed_on(scope, end).count(),
            }
        )
    year_ago = month_start(today, 11) - dt.timedelta(days=1)
    leavers_12m = sum(t["leavers"] for t in trend)
    average = (
        Decimal(_employed_on(scope, year_ago).count() + _employed_on(scope, today).count()) / 2
    )
    departments = list(
        current.values("department__name")
        .annotate(n=Count("pk"))
        .order_by("-n", "department__name")
    )
    confirmations = list(
        current.filter(status="probation", date_of_confirmation__lte=today + dt.timedelta(days=30))
        .select_related("designation")
        .order_by("date_of_confirmation")[:10]
    )
    company_wide = perms.at_least("employee.view", "company")
    pending = ApprovalRequest.objects.filter(company=company, status="pending")
    if not company_wide:
        pending = pending.filter(current_approver_ids__contains=[user_id])
    out: dict[str, Any] = {
        "headcount": sum(by_status.values()),
        "by_status": {s: by_status.get(s, 0) for s in ACTIVE},
        "joiners_this_month": scope.filter(date_of_joining__range=(this_month, today)).count(),
        "leavers_this_month": scope.filter(date_of_leaving__range=(this_month, today)).count(),
        "attrition_12m": _pct(leavers_12m, average),
        "trend": trend,
        "departments": [
            {"name": d["department__name"] or "(none)", "count": d["n"]} for d in departments
        ],
        "confirmations_due": [
            {
                "public_id": str(e.public_id),
                "name": e.full_name,
                "employee_code": e.employee_code,
                "designation": e.designation.name,
                "date": e.date_of_confirmation,
            }
            for e in confirmations
        ],
        "pending_approvals": [
            {"module": m, "count": n}
            for m, n in pending.values_list("module").annotate(n=Count("pk")).order_by("-n")
        ],
        "celebrations": celebrations(company, today, 7),
    }
    if perms.at_least("helpdesk.view", "company"):
        from apps.helpdesk.models import Ticket

        open_ = Ticket.objects.filter(
            company=company, status__in=["open", "in_progress", "waiting"]
        )
        now = timezone.now()
        out["helpdesk"] = {
            "open": open_.count(),
            "unassigned": open_.filter(assignee__isnull=True).count(),
            "overdue": open_.filter(resolution_due__lt=now).count(),
        }
    return out


# ---------------------------------------------------------------------------- payroll
def payroll(company: Company, today: dt.date) -> dict[str, Any]:
    from apps.payroll.models import PayrollEmployee, PayrollLine, PayrollRun

    final = PayrollRun.objects.filter(
        company=company,
        run_type=PayrollRun.RunType.REGULAR,
        status__in=[PayrollRun.Status.LOCKED, PayrollRun.Status.PAID],
        period_start__gte=month_start(today, 12),
    )
    by_month: dict[dt.date, dict[str, Any]] = defaultdict(
        lambda: {"gross": ZERO, "deductions": ZERO, "net": ZERO, "employer": ZERO, "employees": 0}
    )
    for r in final:
        m = by_month[r.period_start]
        m["gross"] += r.total_gross
        m["deductions"] += r.total_deductions
        m["net"] += r.total_net
        m["employer"] += r.total_employer
        m["employees"] += r.total_employees
    months = sorted(by_month)
    trend = [
        {"month": m, **v, "cost": v["gross"] + v["employer"]} for m, v in sorted(by_month.items())
    ]
    latest = months[-1] if months else None
    previous = months[-2] if len(months) > 1 else None

    def heads(month: dt.date | None) -> dict[str, dict[str, Any]]:
        if month is None:
            return {}
        rows = (
            PayrollLine.objects.filter(payroll_employee__run__in=final.filter(period_start=month))
            .values("code", "name", "kind")
            .annotate(total=Sum("amount"))
        )
        return {r["code"]: dict(r) for r in rows}

    now_heads, before_heads = heads(latest), heads(previous)
    breakup = sorted(
        (
            {
                "code": code,
                "name": h["name"],
                "kind": h["kind"],
                "amount": h["total"],
                "previous": before_heads.get(code, {}).get("total"),
            }
            for code, h in now_heads.items()
            if h["total"]
        ),
        key=lambda r: (r["kind"], -abs(r["amount"])),
    )
    movers = []
    if latest and previous:
        now_net = dict(
            PayrollEmployee.objects.filter(run__in=final.filter(period_start=latest))
            .values_list("employee_id")
            .annotate(s=Sum("net_pay"))
        )
        before_net = dict(
            PayrollEmployee.objects.filter(run__in=final.filter(period_start=previous))
            .values_list("employee_id")
            .annotate(s=Sum("net_pay"))
        )
        changes = sorted(
            (
                (emp, now_net.get(emp, ZERO), before_net.get(emp, ZERO))
                for emp in set(now_net) | set(before_net)
            ),
            key=lambda c: -abs(c[1] - c[2]),
        )[:10]
        names = {e.pk: e for e in Employee.objects.filter(pk__in=[c[0] for c in changes])}
        movers = [
            {
                "public_id": str(names[emp].public_id),
                "name": names[emp].full_name,
                "employee_code": names[emp].employee_code,
                "net": now,
                "previous": before,
                "change": now - before,
                "reason": "joined" if before == 0 else "left" if now == 0 else "",
            }
            for emp, now, before in changes
            if emp in names and now != before
        ]
    open_run = (
        PayrollRun.objects.filter(company=company)
        .exclude(status__in=[PayrollRun.Status.PAID, PayrollRun.Status.REVERSED])
        .order_by("-period_start", "-pk")
        .first()
    )
    return {
        "trend": trend,
        "latest_month": latest,
        "previous_month": previous,
        "breakup": breakup,
        "movers": movers,
        "open_run": (
            {
                "public_id": str(open_run.public_id),
                "period_start": open_run.period_start,
                "status": open_run.status,
                "processed": open_run.processed_employees,
                "total": open_run.total_employees,
            }
            if open_run
            else None
        ),
    }


# ---------------------------------------------------------------------------- compliance
def compliance(company: Company, today: dt.date) -> dict[str, Any]:
    from apps.compliance.services import calendar

    fy = today.year if today.month >= 4 else today.year - 1
    rows = calendar(company, fy, today)
    if today.month <= 6:  # last year's annual returns are still due in the first quarter
        rows = calendar(company, fy - 1, today) + rows
    horizon = today + dt.timedelta(days=30)
    open_ = [r for r in rows if r["status"] in ("due", "overdue", "not_due", "generated")]
    upcoming = sorted(
        (r for r in open_ if r["status"] == "overdue" or r["due_date"] <= horizon),
        key=lambda r: r["due_date"],
    )
    counts: dict[str, int] = defaultdict(int)
    for r in rows:
        counts[r["status"]] += 1
    return {
        "counts": dict(counts),
        "items": [
            {
                "return_type": r["return_type"],
                "label": r["label"],
                "period_start": r["period_start"],
                "period_end": r["period_end"],
                "due_date": r["due_date"],
                "status": r["status"],
                "filing": r["filing"],
                "amount_due": r["amount_due"],
            }
            for r in upcoming
        ],
    }


# ---------------------------------------------------------------------------- employee
def me(employee: Employee, user_id: int, today: dt.date) -> dict[str, Any]:
    from apps.leave import services as leave
    from apps.payroll.models import PayrollRun, Payslip
    from apps.policies import services as policies

    year = leave.leave_year_of(employee.company, today)
    balances = [
        {
            "code": b["leave_type"].code,
            "name": b["leave_type"].name,
            "color": b["leave_type"].color,
            "closing": b["closing"],
            "pending": b["pending"],
            "tracked": b["balance_tracked"],
        }
        for b in leave.summary(employee, year)
    ]
    slip = (
        Payslip.objects.filter(
            payroll_employee__employee=employee,
            payroll_employee__run__status__in=[PayrollRun.Status.LOCKED, PayrollRun.Status.PAID],
        )
        .select_related("payroll_employee__run")
        .order_by("-payroll_employee__run__period_start", "-pk")
        .first()
    )
    pending = ApprovalRequest.objects.filter(
        company_id=employee.company_id, requester_id=user_id, status="pending"
    ).order_by("-created_at")[:10]
    return {
        "leave": balances,
        "payslip": (
            {
                "public_id": str(slip.public_id),
                "month": slip.payroll_employee.run.period_start,
                "net_pay": slip.payroll_employee.net_pay,
            }
            if slip
            else None
        ),
        "pending_requests": [
            {"module": r.module, "title": r.title, "created_at": r.created_at} for r in pending
        ],
        "policies_to_acknowledge": sum(
            1
            for p in policies.for_employee(employee)
            if p["policy"].requires_acknowledgement and not p["acknowledged"]
        ),
        "announcements": [
            {
                "public_id": str(a.public_id),
                "title": a.title,
                "body": a.body,
                "published_on": a.published_on,
                "is_pinned": a.is_pinned,
            }
            for a in policies.announcements_for(employee.company, today, employee.branch_id)[:5]
        ],
    }
