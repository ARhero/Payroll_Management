from __future__ import annotations

import datetime as dt
from typing import Any

from apps.core.imports import Column, Importer, RowError, register
from apps.org.models import Branch, CostCentre, Department, Designation, Grade

from . import services
from .models import Employee, EmployeeStatus, EmploymentType, Gender, TaxRegime

DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y")
YES = {"yes", "y", "true", "1"}


def parse_date(value: str, field: str, required: bool = False) -> dt.date | None:
    if not value:
        if required:
            raise RowError(f"{field} is required")
        return None
    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(value, fmt).date()  # noqa: DTZ007 - plain dates
        except ValueError:
            continue
    raise RowError(f"{field}: use DD-MM-YYYY (got {value!r})")


def choice(value: str, choices: type, field: str, default: str | None = None) -> str:
    v = value.strip().lower().replace(" ", "_")
    if not v:
        if default is None:
            raise RowError(f"{field} is required")
        return default
    valid = {c for c, _ in choices.choices}  # type: ignore[attr-defined]
    if v not in valid:
        raise RowError(f"{field}: must be one of {', '.join(sorted(valid))}")
    return v


@register
class EmployeeImporter(Importer):
    kind = "employees"
    title = "Employees"
    columns = [
        Column("employee_code", help="Leave blank to auto-number", example="EMP0101"),
        Column("first_name", True, example="Ananya"),
        Column("middle_name"),
        Column("last_name", example="Mohanty"),
        Column("gender", True, "male / female / other", "female"),
        Column("date_of_birth", help="DD-MM-YYYY", example="14-02-1994"),
        Column("date_of_joining", True, "DD-MM-YYYY", "01-04-2025"),
        Column("work_email", example="ananya.mohanty@example.com"),
        Column("personal_email"),
        Column("mobile", example="9876543210"),
        Column("branch_code", True, "Code of an existing branch", "BBS"),
        Column("department_code", True, "Code of an existing department", "FIN"),
        Column("designation", True, "Name of an existing designation", "Accountant"),
        Column("grade_code"),
        Column("cost_centre_code"),
        Column(
            "manager_employee_code",
            help="Must already exist or appear in an earlier row",
            example="EMP0001",
        ),
        Column("employment_type", help="permanent / contract / fixed_term / intern / consultant"),
        Column("status", help="active / probation (default active)"),
        Column("pan", example="ABCDE1234F"),
        Column("aadhaar_last4"),
        Column("uan"),
        Column("esi_ip_number"),
        Column("tax_regime", help="old / new (default new)"),
        Column("bank_account_number"),
        Column("bank_ifsc"),
        Column("bank_name"),
        Column("create_login", help="yes to create an ESS login using work_email and send invite"),
    ]

    def prepare(self) -> None:
        c = self.company
        self.branches = {b.code.upper(): b for b in Branch.objects.filter(company=c)}
        self.departments = {d.code.upper(): d for d in Department.objects.filter(company=c)}
        self.designations = {d.name.lower(): d for d in Designation.objects.filter(company=c)}
        self.grades = {g.code.upper(): g for g in Grade.objects.filter(company=c)}
        self.cost_centres = {x.code.upper(): x for x in CostCentre.objects.filter(company=c)}

    def _lookup(self, table: dict[str, Any], key: str, field: str, required: bool) -> Any:
        if not key:
            if required:
                raise RowError(f"{field} is required")
            return None
        found = table.get(key)
        if found is None:
            raise RowError(f"{field}: {key!r} not found")
        return found

    def import_row(self, row: dict[str, str], line: int) -> None:
        manager = None
        if code := row.get("manager_employee_code"):
            manager = Employee.objects.filter(company=self.company, employee_code=code).first()
            if manager is None:
                raise RowError(f"manager_employee_code: {code!r} not found")
        data: dict[str, Any] = {
            "employee_code": row.get("employee_code", ""),
            "first_name": row.get("first_name") or "",
            "middle_name": row.get("middle_name", ""),
            "last_name": row.get("last_name", ""),
            "gender": choice(row.get("gender", ""), Gender, "gender"),
            "date_of_birth": parse_date(row.get("date_of_birth", ""), "date_of_birth"),
            "date_of_joining": parse_date(
                row.get("date_of_joining", ""), "date_of_joining", required=True
            ),
            "work_email": row.get("work_email", ""),
            "personal_email": row.get("personal_email", ""),
            "mobile": row.get("mobile", ""),
            "branch": self._lookup(
                self.branches, row.get("branch_code", "").upper(), "branch_code", True
            ),
            "department": self._lookup(
                self.departments, row.get("department_code", "").upper(), "department_code", True
            ),
            "designation": self._lookup(
                self.designations, row.get("designation", "").lower(), "designation", True
            ),
            "grade": self._lookup(
                self.grades, row.get("grade_code", "").upper(), "grade_code", False
            ),
            "cost_centre": self._lookup(
                self.cost_centres,
                row.get("cost_centre_code", "").upper(),
                "cost_centre_code",
                False,
            ),
            "reporting_manager": manager,
            "employment_type": choice(
                row.get("employment_type", ""), EmploymentType, "employment_type", "permanent"
            ),
            "status": choice(row.get("status", ""), EmployeeStatus, "status", "active"),
            "pan": row.get("pan", ""),
            "aadhaar_last4": row.get("aadhaar_last4", ""),
            "uan": row.get("uan", ""),
            "esi_ip_number": row.get("esi_ip_number", ""),
            "tax_regime": choice(row.get("tax_regime", ""), TaxRegime, "tax_regime", "new"),
        }
        if not data["first_name"]:
            raise RowError("first_name is required")
        login = data["work_email"] if row.get("create_login", "").lower() in YES else None
        if row.get("create_login", "").lower() in YES and not login:
            raise RowError("create_login needs work_email")
        employee = services.create_employee(self.company, data, login_email=login)
        if row.get("bank_account_number"):
            services.save_bank_account(
                employee,
                {
                    "account_number": row["bank_account_number"],
                    "ifsc": row.get("bank_ifsc", ""),
                    "bank_name": row.get("bank_name", ""),
                    "account_holder_name": employee.full_name,
                    "is_primary": True,
                },
            )
