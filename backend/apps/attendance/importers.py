from __future__ import annotations

import datetime as dt

from django.utils import timezone

from apps.core.imports import Column, Importer, RowError, register
from apps.employees.importers import parse_date
from apps.employees.models import Employee

from . import services
from .models import AttendanceDay, Punch

TIME_FORMATS = ("%H:%M", "%H:%M:%S", "%I:%M %p")


def parse_time(value: str, field: str) -> dt.time | None:
    if not value:
        return None
    for fmt in TIME_FORMATS:
        try:
            return dt.datetime.strptime(value.strip().upper(), fmt).time()  # noqa: DTZ007
        except ValueError:
            continue
    raise RowError(f"{field}: use HH:MM (got {value!r})")


@register
class AttendanceImporter(Importer):
    """Either in/out times (stored as punches and computed by the shift rules) or a status
    (P, A, HD, WO, H) that is set as an imported override."""

    kind = "attendance"
    title = "Attendance"
    columns = [
        Column("employee_code", True, example="KTS0001"),
        Column("date", True, "DD-MM-YYYY", "03-11-2026"),
        Column("in_time", help="HH:MM (24-hour)", example="09:28"),
        Column("out_time", help="HH:MM; earlier than in_time means the next day", example="18:41"),
        Column("status", help="Instead of times: P, A, HD, WO or H"),
        Column("remarks"),
    ]

    def prepare(self) -> None:
        self.employees = {
            e.employee_code.upper(): e for e in Employee.objects.filter(company=self.company)
        }

    def import_row(self, row: dict[str, str], line: int) -> None:
        employee = self.employees.get(row.get("employee_code", "").upper())
        if employee is None:
            raise RowError(f"employee_code: {row.get('employee_code')!r} not found")
        day = parse_date(row.get("date", ""), "date", required=True)
        if day is None:  # parse_date(required=True) never returns None
            raise RowError("date is required")
        in_time = parse_time(row.get("in_time", ""), "in_time")
        out_time = parse_time(row.get("out_time", ""), "out_time")
        status = row.get("status", "").strip().upper()
        if status and (in_time or out_time):
            raise RowError("give either in/out times or a status, not both")
        if status:
            services.set_day_manually(
                employee,
                day,
                status,
                row.get("remarks") or "imported",
                source=AttendanceDay.Source.IMPORT,
            )
            return
        if not in_time:
            raise RowError("in_time (or status) is required")
        services.assert_unlocked(employee.company_id, day, day)
        entries = [
            services.PunchIn(
                employee,
                timezone.make_aware(dt.datetime.combine(day, in_time)),
                Punch.Direction.IN,
                Punch.Source.IMPORT,
            )
        ]
        if out_time:
            out_day = day + dt.timedelta(days=1) if out_time <= in_time else day
            entries.append(
                services.PunchIn(
                    employee,
                    timezone.make_aware(dt.datetime.combine(out_day, out_time)),
                    Punch.Direction.OUT,
                    Punch.Source.IMPORT,
                )
            )
        services.record_punches(self.company, entries)
