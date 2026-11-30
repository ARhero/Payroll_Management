"""Shared engine data types and JSON (de)serialisation for input snapshots."""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from typing import Any

EARNING = "earning"
DEDUCTION = "deduction"
EMPLOYER = "employer_contribution"
REIMBURSEMENT = "reimbursement"
ROUNDING = "rounding"


@dataclasses.dataclass(frozen=True)
class ComponentDef:
    code: str
    name: str
    kind: str
    rounding: str = "nearest_rupee"
    is_prorated: bool = True
    is_taxable: bool = True
    in_pf_wage: bool = False
    in_esi_wage: bool = False
    in_pt_wage: bool = False
    in_lwf_wage: bool = False
    in_labour_code_wage: bool = False
    in_overtime_wage: bool = False
    order: int = 100


def to_jsonable(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, list | tuple):
        return [to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    return value


def decimal(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def component_from(data: dict[str, Any]) -> ComponentDef:
    return ComponentDef(**data)
