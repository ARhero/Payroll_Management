"""Excel and PDF renderings of a report output."""

from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from apps.core import pdf

if TYPE_CHECKING:
    from .services import Output

# Indian digit grouping (12,34,567.00)
INR_FORMAT = "[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00"
DATE_FORMAT = "DD-MM-YYYY"
RIGHT = ("money", "number", "days", "percent")


def cell_text(value: Any, kind: str) -> str:
    """Display text for PDF/preview: ₹ with lakh grouping, DD-MM-YYYY dates."""
    if value is None or value == "":
        return ""
    if isinstance(value, dt.date):
        return value.strftime("%d-%m-%Y")
    if kind == "money" and isinstance(value, Decimal):
        return inr(value)
    if kind == "percent" and isinstance(value, Decimal):
        return f"{value}%"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value == value.to_integral() else str(value)
    return str(value)


def inr(value: Decimal) -> str:
    sign = "-" if value < 0 else ""
    whole, _, paise = f"{abs(value):.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{sign}₹{whole}.{paise}"


def to_xlsx(out: Output, company: str, filters: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = out.report.title[:31]
    ws.append([f"{out.report.title} — {company}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([filters])
    ws.append([f"Generated {timezone.localtime():%d-%m-%Y %H:%M}"])
    ws.append([])
    header_row = ws.max_row + 1
    ws.append([c.label for c in out.columns])
    for cell in ws[header_row]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="E0E7FF")
    for row in out.rows:
        ws.append([_xl(row.get(c.key)) for c in out.columns])
    if out.totals:
        ws.append(
            [out.totals.get(c.key, "Total" if i == 0 else None) for i, c in enumerate(out.columns)]
        )
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
    for i, c in enumerate(out.columns, start=1):
        letter = get_column_letter(i)
        for cell in ws[letter][header_row:]:
            if c.type == "money":
                cell.number_format = INR_FORMAT
            elif c.type == "date":
                cell.number_format = DATE_FORMAT
        ws.column_dimensions[letter].width = max(8, min(40, len(c.label) + 4))
    ws.freeze_panes = ws.cell(row=header_row + 1, column=min(3, len(out.columns)) or 1)
    for note in out.notes:
        ws.append([note])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _xl(value: Any) -> Any:
    return value if isinstance(value, (Decimal, int, dt.date, str)) or value is None else str(value)


def to_pdf(out: Output, company: str, filters: str) -> pdf.Rendered:
    html = render_to_string(
        "reports/report.html",
        {
            "title": out.report.title,
            "company": company,
            "filters": filters,
            "generated": timezone.localtime(),
            "columns": [
                {"label": c.label, "right": c.type in ("money", "number", "days", "percent")}
                for c in out.columns
            ],
            "rows": [
                [
                    {"v": cell_text(row.get(c.key), c.type), "r": c.type in RIGHT}
                    for c in out.columns
                ]
                for row in out.rows
            ],
            "totals": (
                [
                    cell_text(out.totals.get(c.key), c.type) if c.key in out.totals else ""
                    for c in out.columns
                ]
                if out.totals
                else None
            ),
            "notes": out.notes,
            "landscape": len(out.columns) > 8,
        },
    )
    return pdf.render(html)
