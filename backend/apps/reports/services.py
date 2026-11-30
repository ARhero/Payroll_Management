"""Run catalogue reports with the caller's scope, mask PII, save report definitions and
produce Excel/PDF exports in the background."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.core import audit
from apps.core.fields import mask
from apps.core.rbac import EffectivePermissions, effective_permissions
from apps.employees.selectors import employees_for
from apps.org.models import Branch, Company, Department

from . import formats
from . import sources_payroll as _sources_payroll  # noqa: F401  (registers reports)
from . import sources_people as _sources_people  # noqa: F401
from .models import ReportExport, SavedReport
from .registry import REPORTS, Column, Context, Report, totals

PREVIEW_ROWS = 500
PDF_MAX_ROWS = 3000


def catalogue(perms: EffectivePermissions) -> list[Report]:
    if not perms.has("report.view"):
        return []
    # holding a permission only for one's own record (ESS) does not open a report (D-052)
    return [r for r in REPORTS.values() if perms.at_least(r.permission, "team")]


def get_report(code: str, perms: EffectivePermissions) -> Report:
    r = REPORTS.get(code)
    if r is None or r not in catalogue(perms):
        raise ValidationError("Unknown report or no access to it.")
    return r


def parse_filters(r: Report, company: Company, raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for f in r.filters:
        value = raw.get(f.key)
        if value in (None, ""):
            if f.default is not None:
                out[f.key] = f.default
            elif f.required:
                errors[f.key] = "Required."
            continue
        text = str(value)
        try:
            if f.type == "month":
                year, month = text.split("-")[:2]
                out[f.key] = dt.date(int(year), int(month), 1)
            elif f.type == "date":
                out[f.key] = dt.date.fromisoformat(text)
            elif f.type in ("year", "fy"):
                out[f.key] = int(text)
                if not 2000 <= out[f.key] <= 2100:
                    raise ValueError
            elif f.type == "choice":
                if f.choices and text not in {c for c, _ in f.choices}:
                    raise ValueError
                out[f.key] = text
            elif f.type == "branch":
                out[f.key] = Branch.objects.get(company=company, public_id=text)
            elif f.type == "department":
                out[f.key] = Department.objects.get(company=company, public_id=text)
        except (ValueError, Branch.DoesNotExist, Department.DoesNotExist):
            errors[f.key] = "Not a valid value."
        except ValidationError:  # malformed UUID
            errors[f.key] = "Not a valid value."
    if errors:
        raise ValidationError(errors)
    return out


@dataclass
class Output:
    report: Report
    columns: list[Column]  # selected columns, in order
    all_columns: list[Column]
    rows: list[dict[str, Any]]
    totals: dict[str, Any] | None
    notes: list[str]
    unmasked: bool


def run(
    code: str,
    company: Company,
    user_id: int,
    perms: EffectivePermissions,
    raw_filters: dict[str, Any],
    column_keys: list[str] | None = None,
    today: dt.date | None = None,
) -> Output:
    r = get_report(code, perms)
    params = parse_filters(r, company, raw_filters)
    employees = employees_for(user_id, company.pk, perms, r.permission)
    if branch := params.get("branch"):
        employees = employees.filter(branch=branch)
    if department := params.get("department"):
        employees = employees.filter(department=department)
    ctx = Context(
        company=company,
        employees=employees,
        params=params,
        company_wide=perms.at_least(r.permission, "company"),
        today=today or timezone.localdate(),
    )
    result = r.build(ctx)
    all_columns = result.columns or list(r.columns)
    by_key = {c.key: c for c in all_columns}
    if column_keys:
        selected = [by_key[k] for k in column_keys if k in by_key]
        # data-driven columns (pay heads, days) are kept unless the user listed others of them
        if not selected:
            raise ValidationError({"columns": "Choose at least one column."})
    else:
        base_keys = {c.key for c in r.columns}
        selected = [c for c in all_columns if c.default or c.key not in base_keys]
    unmasked = perms.at_least("employee.view_sensitive", "company")
    sensitive = [c.key for c in selected if c.sensitive]
    rows = result.rows
    if sensitive and not unmasked:
        rows = [{**row, **{k: mask(row.get(k)) for k in sensitive}} for row in rows]
    return Output(
        report=r,
        columns=selected,
        all_columns=all_columns,
        rows=rows,
        totals=totals(selected, rows),
        notes=result.notes,
        unmasked=bool(sensitive) and unmasked,
    )


def audit_sensitive(out: Output, company: Company, action: str = "report.view_sensitive") -> None:
    if out.unmasked:
        audit.record(
            action,
            object_type="report",
            object_id=out.report.code,
            object_repr=out.report.title,
            company_id=company.pk,
            tenant_id=company.tenant_id,
            after={"rows": len(out.rows), "columns": [c.key for c in out.columns if c.sensitive]},
        )


# ---------------------------------------------------------------------------- saved reports
def save_report(
    company: Company,
    user: Any,
    perms: EffectivePermissions,
    data: dict[str, Any],
    instance: SavedReport | None = None,
) -> SavedReport:
    r = get_report(str(data.get("report_code") or (instance and instance.report_code)), perms)
    parse_filters(r, company, data.get("filters") or {})  # validate
    name = str(data.get("name") or (instance and instance.name) or "").strip()[:120]
    if not name:
        raise ValidationError({"name": "Required."})
    before = audit.snapshot(instance) if instance else None
    obj = instance or SavedReport(tenant_id=company.tenant_id, company=company, owner=user)
    obj.name = name
    obj.report_code = r.code
    obj.columns = [str(k) for k in (data.get("columns") or [])][:200]
    obj.filters = {
        str(k): str(v) for k, v in (data.get("filters") or {}).items() if v not in (None, "")
    }
    obj.is_shared = bool(data.get("is_shared", obj.is_shared))
    obj.save()
    audit.record("update" if instance else "create", obj, before=before, after=audit.snapshot(obj))
    return obj


def visible_saved(company: Company, user: Any, perms: EffectivePermissions) -> Any:
    from django.db.models import Q

    codes = [r.code for r in catalogue(perms)]
    return SavedReport.objects.filter(company=company, report_code__in=codes).filter(
        Q(owner=user) | Q(is_shared=True)
    )


# ---------------------------------------------------------------------------- exports
@transaction.atomic
def request_export(
    company: Company,
    user: Any,
    perms: EffectivePermissions,
    code: str,
    fmt: str,
    filters: dict[str, Any],
    columns: list[str],
) -> ReportExport:
    if not perms.has("report.export"):
        raise ValidationError("You cannot export reports.")
    r = get_report(code, perms)
    parse_filters(r, company, filters)
    if fmt not in ReportExport.Format.values:
        raise ValidationError({"format": "Use xlsx or pdf."})
    job = ReportExport.objects.create(
        tenant_id=company.tenant_id,
        company=company,
        report_code=code,
        title=r.title,
        format=fmt,
        columns=[str(c) for c in columns],
        filters={str(k): str(v) for k, v in filters.items() if v not in (None, "")},
        requested_by=user,
    )
    from .tasks import generate_export

    transaction.on_commit(lambda: generate_export.delay(job.pk))
    return job


def generate(job: ReportExport) -> ReportExport:
    job.status = ReportExport.Status.RUNNING
    job.save(update_fields=["status", "updated_at"])
    try:
        perms = effective_permissions(job.requested_by_id, job.company_id)
        if not perms.has("report.export"):
            raise ValidationError("Export permission was removed.")
        out = run(
            job.report_code, job.company, job.requested_by_id, perms, job.filters, job.columns
        )
        filters_text = describe_filters(out.report, job.filters, job.company)
        if job.format == ReportExport.Format.PDF:
            if len(out.rows) > PDF_MAX_ROWS:
                raise ValidationError(
                    f"{len(out.rows)} rows is too many for a PDF (limit {PDF_MAX_ROWS}); use Excel."
                )
            rendered = formats.to_pdf(
                out, (job.company.short_name or job.company.legal_name), filters_text
            )
            content, ctype, ext = rendered.content, rendered.content_type, rendered.extension
        else:
            content = formats.to_xlsx(
                out, (job.company.short_name or job.company.legal_name), filters_text
            )
            ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ext = ".xlsx"
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
        job.file.save(f"{job.report_code}-{stamp}{ext}", ContentFile(content), save=False)
        job.content_type = ctype
        job.row_count = len(out.rows)
        job.status = ReportExport.Status.DONE
        audit.record(
            "report.export",
            job,
            after={
                "report": job.report_code,
                "format": job.format,
                "rows": job.row_count,
                "filters": job.filters,
                "unmasked_pii": out.unmasked,
            },
            actor_id=job.requested_by_id,
        )
    except ValidationError as exc:
        job.status = ReportExport.Status.FAILED
        job.error = "; ".join(exc.messages)
    job.finished_at = timezone.now()
    job.save()
    return job


def describe_filters(r: Report, raw: dict[str, Any], company: Company) -> str:
    parts = []
    for f in r.filters:
        value = raw.get(f.key) or f.default
        if not value:
            continue
        if f.type in ("branch", "department"):
            model = Branch if f.type == "branch" else Department
            obj = model.objects.filter(company=company, public_id=value).first()
            value = obj.name if obj else value
        elif f.type == "choice":
            value = dict(f.choices).get(str(value), value)
        parts.append(f"{f.label}: {value}")
    return " · ".join(parts)
