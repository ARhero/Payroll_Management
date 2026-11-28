"""Bulk import framework: Excel/CSV templates, row-by-row validation in savepoints,
downloadable error report. Concrete importers live in their apps and `register` here."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Any, ClassVar

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from apps.core import context, notifications
from apps.core.models import ImportJob

MAX_ROWS = 10_000
MAX_STORED_ERRORS = 200


class RowError(Exception):
    """Raise from `import_row` with a message the user can act on."""


@dataclass(frozen=True)
class Column:
    name: str
    required: bool = False
    help: str = ""
    example: str = ""


class Importer:
    kind: ClassVar[str]
    title: ClassVar[str]
    columns: ClassVar[list[Column]]

    def __init__(self, job: ImportJob) -> None:
        self.job = job
        self.company = job.company

    def prepare(self) -> None:
        """Load lookups once per job (branches, departments, ...)."""

    def import_row(self, row: dict[str, str], line: int) -> None:
        raise NotImplementedError


_registry: dict[str, type[Importer]] = {}


def register(importer: type[Importer]) -> type[Importer]:
    _registry[importer.kind] = importer
    return importer


def get_importer(kind: str) -> type[Importer]:
    if kind not in _registry:
        raise KeyError(kind)
    return _registry[kind]


def available() -> list[dict[str, str]]:
    return [{"kind": k, "title": v.title} for k, v in sorted(_registry.items())]


def _norm(header: Any) -> str:
    return str(header or "").strip().lower().replace(" ", "_").rstrip("*")


def template_workbook(kind: str) -> bytes:
    importer = get_importer(kind)
    wb = Workbook()
    ws = wb.active
    ws.title = "data"
    bold = Font(bold=True)
    required_fill = PatternFill("solid", fgColor="FDE68A")
    for idx, col in enumerate(importer.columns, start=1):
        cell = ws.cell(row=1, column=idx, value=col.name + ("*" if col.required else ""))
        cell.font = bold
        if col.required:
            cell.fill = required_fill
        ws.cell(row=2, column=idx, value=col.example or None)
        ws.column_dimensions[cell.column_letter].width = max(14, len(col.name) + 4)
    help_ws = wb.create_sheet("instructions")
    help_ws.append(["column", "required", "notes"])
    for col in importer.columns:
        help_ws.append([col.name, "yes" if col.required else "no", col.help])
    help_ws.append([])
    help_ws.append(
        ["Row 2 of the data sheet is an example: replace or delete it before uploading."]
    )
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _read_rows(job: ImportJob) -> tuple[list[str], list[list[Any]]]:
    job.file.open("rb")
    try:
        raw = job.file.read()
    finally:
        job.file.close()
    name = (job.original_name or job.file.name or "").lower()
    if name.endswith(".csv"):
        text = raw.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
    else:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb["data"] if "data" in wb.sheetnames else wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
    if not rows:
        return [], []
    return [_norm(h) for h in rows[0]], rows[1:]


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "date") and hasattr(value, "hour"):  # datetime from Excel
        return value.date().isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _error_text(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        if hasattr(exc, "error_dict"):
            return "; ".join(f"{k}: {' '.join(v)}" for k, v in exc.message_dict.items())
        return "; ".join(exc.messages)
    if isinstance(exc, IntegrityError):
        return "duplicate or conflicting record"
    return str(exc)


def execute_import(job_id: int) -> ImportJob:
    job = ImportJob.all_tenants.select_related("company").get(pk=job_id)
    context.set_meta(context.RequestMeta(request_id=f"import-{job.pk}", user_id=job.created_by_id))
    with context.tenant_context(job.tenant_id, job.company_id):
        job.status = ImportJob.Status.RUNNING
        job.save(update_fields=["status"])
        try:
            _run(job)
        except Exception as exc:  # file-level failure: unreadable file, missing headers
            job.status = ImportJob.Status.FAILED
            job.message = str(exc)[:1000]
            job.finished_at = timezone.now()
            job.save()
        if job.created_by_id:
            from apps.core.models import User

            notifications.notify(
                [User.objects.get(pk=job.created_by_id)],
                "import.finished",
                {"kind": job.kind, "success": job.success_rows, "errors": job.error_rows},
                link="/admin/imports",
            )
    return job


def _run(job: ImportJob) -> None:
    importer = get_importer(job.kind)(job)
    headers, rows = _read_rows(job)
    expected = {c.name for c in importer.columns}
    missing = [c.name for c in importer.columns if c.required and c.name not in headers]
    if missing:
        raise RowError(f"missing required columns: {', '.join(missing)}")
    unknown = [h for h in headers if h and h not in expected]
    if len(rows) > MAX_ROWS:
        raise RowError(f"too many rows ({len(rows)}); the limit is {MAX_ROWS}")
    importer.prepare()
    errors: list[dict[str, Any]] = []
    failed_rows: list[tuple[list[Any], str]] = []
    total = success = 0
    for offset, values in enumerate(rows):
        line = offset + 2
        row = {h: _cell(v) for h, v in zip(headers, values, strict=False) if h in expected}
        if not any(row.values()):
            continue
        total += 1
        try:
            with transaction.atomic():
                importer.import_row(row, line)
            success += 1
        except (RowError, ValidationError, IntegrityError, ValueError, KeyError) as exc:
            message = _error_text(exc)
            failed_rows.append((list(values), message))
            if len(errors) < MAX_STORED_ERRORS:
                errors.append({"line": line, "error": message})
    job.total_rows, job.success_rows, job.error_rows = total, success, len(failed_rows)
    job.errors = errors
    if unknown:
        job.message = f"ignored unknown columns: {', '.join(unknown)}"
    if failed_rows:
        wb = Workbook()
        ws = wb.active
        ws.title = "errors"
        ws.append([*headers, "error"])
        for values, message in failed_rows:
            ws.append([*[_cell(v) for v in values], message])
        buffer = io.BytesIO()
        wb.save(buffer)
        job.error_file.save(
            f"{job.kind}-errors-{job.pk}.xlsx", ContentFile(buffer.getvalue()), save=False
        )
    job.status = (
        ImportJob.Status.COMPLETED_WITH_ERRORS if failed_rows else ImportJob.Status.COMPLETED
    )
    job.finished_at = timezone.now()
    job.save()
