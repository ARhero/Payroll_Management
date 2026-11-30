"""File layouts for compliance outputs.

Layouts (column order, separators, reason codes) are portal file formats, not statutory rates.
They are versioned here; check them against the current portal specification before filing
(D-038). Amounts in the PF ECR are whole rupees as the portal expects.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font

ECR_VERSION = "ECR 2.0 (11 fields, #~# separated)"
ECR_SEPARATOR = "#~#"
ESI_VERSION = "ESIC monthly contribution upload (6 columns)"
# ESIC reason codes for zero working days (portal list)
ESI_REASON_NONE = 0
ESI_REASON_ON_LEAVE = 1
ESI_REASON_LEFT_SERVICE = 2


def rupees(value: Decimal | int | str) -> int:
    return int(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def ecr_text(rows: Iterable[Sequence[Any]]) -> bytes:
    """rows: UAN, name, gross, EPF wages, EPS wages, EDLI wages, EE share, EPS share,
    ER share (EPF minus EPS), NCP days, refund of advances."""
    lines = []
    for r in rows:
        uan, name, *money, ncp, refund = r
        lines.append(
            ECR_SEPARATOR.join(
                [
                    str(uan),
                    str(name).upper(),
                    *(str(rupees(m)) for m in money),
                    str(rupees(ncp)),
                    str(rupees(refund)),
                ]
            )
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


def workbook(sheets: list[tuple[str, list[str], Iterable[Sequence[Any]]]]) -> bytes:
    wb = Workbook()
    first = True
    for title, head, rows in sheets:
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = title[:31]
        ws.append(head)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([float(v) if isinstance(v, Decimal) else v for v in row])
        for column in ws.columns:
            width = max(len(str(c.value or "")) for c in column)
            ws.column_dimensions[column[0].column_letter].width = min(max(10, width + 2), 45)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


ESI_HEAD = [
    "IP Number",
    "IP Name",
    "No of Days for which wages paid/payable during the month",
    "Total Monthly Wages",
    "Reason Code for Zero workings days",
    "Last Working Day",
]

PF_SUMMARY_HEAD = ["Account", "Description", "Wages", "Amount"]

TDS_DEDUCTOR_HEAD = ["Field", "Value"]
TDS_CHALLAN_HEAD = [
    "Challan serial",
    "Month",
    "BSR code",
    "Date of deposit",
    "Challan serial no.",
    "TDS deposited",
    "TDS deducted (deductees)",
    "Deductee rows",
]
TDS_DEDUCTEE_HEAD = [
    "Serial",
    "Challan serial",
    "Employee code",
    "PAN",
    "Name",
    "Section",
    "Date of payment",
    "Amount paid",
    "TDS deducted",
    "Date of deduction",
    "Remarks",
]
TDS_SALARY_HEAD = [
    "Employee code",
    "PAN",
    "Name",
    "Opted new regime",
    "Period from",
    "Period to",
    "Gross salary",
    "Salary from previous employer",
    "Exemptions",
    "Standard deduction",
    "Deductions",
    "Taxable income",
    "Tax on income",
    "Rebate",
    "Surcharge",
    "Cess",
    "Total tax",
    "TDS (this employer)",
    "TDS (previous employer)",
]
