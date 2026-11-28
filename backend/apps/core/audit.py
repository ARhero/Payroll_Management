"""Audit trail service. Services call `record()` for every create/update/delete of HR, payroll
and compliance data, and for every view of unmasked sensitive data."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from django.db import models
from django.db.models.fields.files import FieldFile

from apps.core import context
from apps.core.fields import EncryptedTextField
from apps.core.models import AuditLog

REDACTED = "«encrypted»"
SKIP_FIELDS = {"password", "created_at", "updated_at", "created_by", "updated_by"}


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dt.date | dt.datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, FieldFile):
        return value.name or None
    if isinstance(value, dict | list):
        return value
    return str(value)


def snapshot(instance: models.Model) -> dict[str, Any]:
    """JSON-safe dict of concrete fields. Encrypted values are never written to the log."""
    data: dict[str, Any] = {}
    for field in instance._meta.concrete_fields:
        if field.name in SKIP_FIELDS or field.name.endswith("_hash"):
            continue
        if isinstance(field, EncryptedTextField):
            data[field.name] = REDACTED if getattr(instance, field.attname) else ""
            continue
        data[field.attname] = _jsonable(getattr(instance, field.attname))
    return data


def diff(before: dict[str, Any] | None, after: dict[str, Any] | None) -> tuple[dict, dict]:
    """Keep only changed keys, so update entries stay small and readable."""
    if not before or not after:
        return before or {}, after or {}
    keys = {k for k in after if before.get(k) != after.get(k)}
    return {k: before.get(k) for k in keys}, {k: after[k] for k in keys}


def record(
    action: str,
    instance: models.Model | None = None,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
    object_repr: str | None = None,
    actor_id: int | None = None,
    tenant_id: int | None = None,
    company_id: int | None = None,
) -> AuditLog:
    meta = context.get_meta()
    if instance is not None:
        object_type = object_type or instance._meta.label_lower
        object_id = object_id or str(getattr(instance, "public_id", instance.pk))
        object_repr = object_repr or str(instance)[:200]
        tenant_id = tenant_id or getattr(instance, "tenant_id", None)
        company_id = company_id or getattr(instance, "company_id", None)
    if action == "update":
        before, after = diff(before, after)
    if tenant_id is None:
        ctx_tenant = context.get_tenant()
        tenant_id = ctx_tenant if isinstance(ctx_tenant, int) else None
    return AuditLog.objects.create(
        tenant_id=tenant_id,
        company_id=company_id or context.get_company(),
        actor_id=actor_id or meta.user_id,
        object_type=object_type or "",
        object_id=object_id or "",
        object_repr=object_repr or "",
        action=action,
        before=before,
        after=after,
        ip=meta.ip,
        user_agent=meta.user_agent[:300],
        request_id=meta.request_id,
    )
