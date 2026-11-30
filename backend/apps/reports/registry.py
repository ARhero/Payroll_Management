"""Report catalogue: each report declares its columns, filters and the permission whose scope
limits its rows. Reports read other apps' models read-only (D-052)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.db.models import QuerySet

ColumnType = str  # text | money | number | days | date | percent


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    type: ColumnType = "text"
    sensitive: bool = False  # PII: masked unless the caller holds employee.view_sensitive
    default: bool = True  # shown unless the user removes it in the builder
    total: bool = False  # summed in the totals row


@dataclass(frozen=True)
class FilterSpec:
    key: str
    label: str
    type: str  # month | date | year | fy | choice | branch | department
    required: bool = False
    choices: tuple[tuple[str, str], ...] = ()
    default: str | None = None


@dataclass
class Context:
    company: Any
    employees: QuerySet[Any]  # employees in the caller's scope, after branch/department filters
    params: dict[str, Any]
    company_wide: bool
    today: dt.date


@dataclass
class Result:
    rows: list[dict[str, Any]]
    columns: list[Column] | None = None  # reports with data-driven columns return them here
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Report:
    code: str
    title: str
    category: str
    description: str
    permission: str
    columns: tuple[Column, ...]
    filters: tuple[FilterSpec, ...]
    build: Callable[[Context], Result]


REPORTS: dict[str, Report] = {}


def report(
    code: str,
    title: str,
    *,
    category: str,
    description: str,
    permission: str,
    columns: tuple[Column, ...],
    filters: tuple[FilterSpec, ...] = (),
) -> Callable[[Callable[[Context], Result]], Callable[[Context], Result]]:
    def wrap(fn: Callable[[Context], Result]) -> Callable[[Context], Result]:
        REPORTS[code] = Report(code, title, category, description, permission, columns, filters, fn)
        return fn

    return wrap


# common filters
BRANCH = FilterSpec("branch", "Branch", "branch")
DEPARTMENT = FilterSpec("department", "Department", "department")
MONTH = FilterSpec("month", "Month", "month", required=True)
GROUP_BY = FilterSpec(
    "group_by",
    "Group by",
    "choice",
    choices=(
        ("department", "Department"),
        ("branch", "Branch"),
        ("designation", "Designation"),
        ("grade", "Grade"),
        ("employment_type", "Employment type"),
        ("gender", "Gender"),
    ),
    default="department",
)

# common employee columns
CODE = Column("employee_code", "Code")
NAME = Column("name", "Name")
DEPT = Column("department", "Department", default=False)
BRANCH_COL = Column("branch", "Branch", default=False)


def employee_cells(e: Any) -> dict[str, Any]:
    return {
        "employee_code": e.employee_code,
        "name": e.full_name,
        "department": e.department.name if e.department_id else "",
        "branch": e.branch.name if e.branch_id else "",
    }


def money_col(key: str, label: str, *, default: bool = True) -> Column:
    return Column(key, label, "money", default=default, total=True)


def totals(columns: list[Column], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    keys = {c.key: c.type for c in columns if c.total}
    if not keys or not rows:
        return None
    out: dict[str, Any] = {}
    for k, kind in keys.items():
        start: Any = 0 if kind == "number" else Decimal("0")  # counts stay whole numbers
        out[k] = sum((r.get(k) or 0 for r in rows), start)
    return out
