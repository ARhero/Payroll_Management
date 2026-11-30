from __future__ import annotations

from decimal import Decimal, InvalidOperation

from apps.core.imports import Column, Importer, RowError, register
from apps.employees.models import Employee

from . import services
from .models import LeaveType


@register
class LeaveOpeningImporter(Importer):
    """Opening balances when moving from another system (once per employee/type/year)."""

    kind = "leave_opening_balances"
    title = "Opening leave balances"
    columns = [
        Column("employee_code", True, example="KTS0001"),
        Column("leave_type_code", True, example="EL"),
        Column("leave_year", True, "Year the leave year starts in", "2026"),
        Column("opening_days", True, "May be negative", "7.5"),
    ]

    def prepare(self) -> None:
        self.employees = {
            e.employee_code.upper(): e for e in Employee.objects.filter(company=self.company)
        }
        self.types = {t.code.upper(): t for t in LeaveType.objects.filter(company=self.company)}

    def import_row(self, row: dict[str, str], line: int) -> None:
        employee = self.employees.get(row.get("employee_code", "").upper())
        if employee is None:
            raise RowError(f"employee_code: {row.get('employee_code')!r} not found")
        leave_type = self.types.get(row.get("leave_type_code", "").upper())
        if leave_type is None:
            raise RowError(f"leave_type_code: {row.get('leave_type_code')!r} not found")
        try:
            year = int(row.get("leave_year", ""))
            days = Decimal(row.get("opening_days", ""))
        except (ValueError, InvalidOperation) as exc:
            raise RowError("leave_year must be a year and opening_days a number") from exc
        services.set_opening(
            employee, leave_type, year, days, reference=f"opening:import:{self.job.pk}"
        )
