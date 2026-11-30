from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from decimal import Decimal

from django.db.models import Sum

from apps.attendance.engine import LeaveOnDay

from .models import LeaveRequest


def approved_leave_days(
    employee_ids: Iterable[int], start: dt.date, end: dt.date
) -> dict[tuple[int, dt.date], LeaveOnDay]:
    """(employee_id, date) -> leave charged that day, from approved requests' day breakdown.
    Two half-day requests on one date add up (capped at a full day)."""
    result: dict[tuple[int, dt.date], LeaveOnDay] = {}
    for req in LeaveRequest.objects.filter(
        employee_id__in=list(employee_ids),
        status=LeaveRequest.Status.APPROVED,
        from_date__lte=end,
        to_date__gte=start,
    ).select_related("leave_type"):
        for item in req.day_breakdown:
            day = dt.date.fromisoformat(item["date"])
            if not start <= day <= end:
                continue
            key = (req.employee_id, day)
            fraction = Decimal(str(item["days"]))
            prior = result.get(key)
            if prior:
                fraction = min(Decimal("1"), prior.fraction + fraction)
            result[key] = LeaveOnDay(fraction, req.leave_type.is_paid, req.leave_type_id)
    return result


def requested_days(
    employee_id: int,
    leave_type_id: int,
    start: dt.date,
    end: dt.date,
    statuses: Iterable[str],
    exclude_id: int | None = None,
) -> Decimal:
    qs = LeaveRequest.objects.filter(
        employee_id=employee_id,
        leave_type_id=leave_type_id,
        status__in=list(statuses),
        from_date__gte=start,
        from_date__lte=end,
    )
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    return qs.aggregate(total=Sum("days"))["total"] or Decimal("0")
