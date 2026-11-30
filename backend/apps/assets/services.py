"""Asset register: issue, return, lost/repair, and the link to exit clearance."""

from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font

from apps.core import audit
from apps.employees.models import Employee
from apps.org.models import Company

from .models import Asset, AssetAssignment

DEFAULT_CATEGORIES = [
    ("LAPTOP", "Laptop"),
    ("PHONE", "Mobile phone"),
    ("ID", "ID / access card"),
    ("MONITOR", "Monitor"),
    ("OTHER", "Other"),
]


def ensure_categories(company: Company) -> None:
    from .models import AssetCategory

    if AssetCategory.objects.filter(company=company).exists():
        return
    AssetCategory.objects.bulk_create(
        AssetCategory(tenant_id=company.tenant_id, company=company, code=c, name=n)
        for c, n in DEFAULT_CATEGORIES
    )


def clearance_title(asset: Asset) -> str:
    return f"Return {asset.asset_tag} ({asset.name})"


@transaction.atomic
def issue(
    asset: Asset,
    employee: Employee,
    *,
    issued_on: dt.date,
    condition: str = "good",
    expected_return: dt.date | None = None,
    user: Any = None,
) -> AssetAssignment:
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status != Asset.Status.IN_STOCK:
        raise ValidationError(f"{asset.asset_tag} is not in stock ({asset.get_status_display()}).")
    if employee.company_id != asset.company_id or employee.status in ("separated", "inactive"):
        raise ValidationError({"employee": "Choose an active employee of this company."})
    a = AssetAssignment.objects.create(
        tenant_id=asset.tenant_id,
        company_id=asset.company_id,
        asset=asset,
        employee=employee,
        issued_on=issued_on,
        condition_out=condition,
        expected_return=expected_return,
        issued_by=user,
    )
    asset.status = Asset.Status.ASSIGNED
    asset.save(update_fields=["status", "updated_at"])
    _add_clearance_if_exiting(a)
    audit.record("issue", asset, after={"employee": employee.employee_code, "on": str(issued_on)})
    return a


@transaction.atomic
def return_asset(
    a: AssetAssignment,
    *,
    returned_on: dt.date,
    condition: str,
    recovery: Decimal = Decimal("0"),
    remarks: str = "",
    lost: bool = False,
    user: Any = None,
) -> AssetAssignment:
    if a.returned_on is not None:
        raise ValidationError("This asset was already returned.")
    if returned_on < a.issued_on:
        raise ValidationError({"returned_on": "Before the issue date."})
    if recovery < 0:
        raise ValidationError({"recovery_amount": "Cannot be negative."})
    a.returned_on, a.condition_in, a.recovery_amount = returned_on, condition, recovery
    a.remarks, a.received_by = remarks[:300], user
    a.save()
    asset = a.asset
    asset.status = (
        Asset.Status.LOST
        if lost
        else (
            Asset.Status.IN_REPAIR
            if condition == AssetAssignment.Condition.DAMAGED
            else Asset.Status.IN_STOCK
        )
    )
    asset.save(update_fields=["status", "updated_at"])
    _clear_on_return(a, user)
    audit.record(
        "return",
        asset,
        after={
            "employee": a.employee.employee_code,
            "condition": condition,
            "recovery": str(recovery),
            "lost": lost,
        },
    )
    return a


@transaction.atomic
def set_status(asset: Asset, status: str) -> Asset:
    if status not in (Asset.Status.IN_STOCK, Asset.Status.IN_REPAIR, Asset.Status.RETIRED):
        raise ValidationError({"status": "Use issue/return for assignments."})
    if asset.assignments.filter(returned_on__isnull=True).exists():
        raise ValidationError("Return the asset first.")
    before = asset.status
    asset.status = status
    asset.save(update_fields=["status", "updated_at"])
    audit.record("status", asset, before={"status": before}, after={"status": status})
    return asset


def open_assignments(employee: Employee) -> list[AssetAssignment]:
    return list(
        AssetAssignment.objects.filter(employee=employee, returned_on__isnull=True).select_related(
            "asset"
        )
    )


# ---------------------------------------------------------------------------- exit clearance
def clearance_items(employee: Employee) -> list[dict[str, str]]:
    """Extra clearance rows for an approved exit: one per asset still with the employee."""
    return [{"title": clearance_title(a.asset), "owner": "it"} for a in open_assignments(employee)]


def _exit_request(employee: Employee) -> Any:
    from apps.exit.models import ExitRequest

    return ExitRequest.objects.filter(employee=employee, status="approved").first()


def _add_clearance_if_exiting(a: AssetAssignment) -> None:
    from apps.exit.models import Clearance

    req = _exit_request(a.employee)
    if req is not None:
        Clearance.objects.create(
            exit_request=req,
            title=clearance_title(a.asset),
            owner="it",
            order=req.clearances.count(),
        )


def _clear_on_return(a: AssetAssignment, user: Any) -> None:
    from apps.exit.models import Clearance

    req = _exit_request(a.employee)
    if req is None:
        return
    Clearance.objects.filter(
        exit_request=req, title=clearance_title(a.asset), status="pending"
    ).update(
        status="cleared",
        recovery_amount=a.recovery_amount,
        cleared_by=user,
        cleared_at=timezone.now(),
        remarks=f"Returned {a.returned_on:%d-%m-%Y} ({a.condition_in})",
    )


# ---------------------------------------------------------------------------- register
def register_workbook(company: Company) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Asset register"
    ws.append(
        [
            "Tag",
            "Name",
            "Category",
            "Make",
            "Model",
            "Serial",
            "Status",
            "Held by",
            "Issued on",
            "Purchase date",
            "Cost",
            "Location",
        ]
    )
    for c in ws[1]:
        c.font = Font(bold=True)
    for asset in (
        Asset.objects.filter(company=company)
        .select_related("category", "branch")
        .order_by("asset_tag")
    ):
        a = asset.assignments.filter(returned_on__isnull=True).select_related("employee").first()
        ws.append(
            [
                asset.asset_tag,
                asset.name,
                asset.category.name,
                asset.make,
                asset.model,
                asset.serial_no,
                asset.get_status_display(),
                f"{a.employee.employee_code} {a.employee.full_name}" if a else "",
                a.issued_on if a else None,
                asset.purchase_date,
                float(asset.cost) if asset.cost is not None else None,
                asset.branch.name if asset.branch else "",
            ]
        )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
