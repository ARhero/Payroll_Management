"""Shared API building blocks: company context, module permissions, audited viewsets,
error envelope."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import ProtectedError
from rest_framework import exceptions, permissions, status, viewsets
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from apps.core import audit, context
from apps.core.rbac import (
    SCOPE_RANK,
    EffectivePermissions,
    active_assignments,
    effective_permissions,
)

COMPANY_HEADER = "X-Company-Id"

ACTION_MAP = {
    "list": "view",
    "retrieve": "view",
    "create": "create",
    "update": "edit",
    "partial_update": "edit",
    "destroy": "delete",
}
METHOD_MAP = {
    "GET": "view",
    "HEAD": "view",
    "OPTIONS": "view",
    "POST": "create",
    "PUT": "edit",
    "PATCH": "edit",
    "DELETE": "delete",
}


def resolve_company(request: Request) -> None:
    """Set request.company / request.perms from the X-Company-Id header (a company public_id)
    or the user's first company. The user must hold an active role in that company."""
    from apps.org.models import Company

    request.company = None
    request.perms = EffectivePermissions(None, {})
    user = request.user
    if not user or not user.is_authenticated:
        return
    company_ids = list(
        active_assignments(user.pk).order_by("company_id").values_list("company_id", flat=True)
    )
    if not company_ids:
        return
    wanted = request.headers.get(COMPANY_HEADER)
    qs = Company.all_tenants.filter(id__in=company_ids, is_active=True)
    if user.tenant_id is not None:
        qs = qs.filter(tenant_id=user.tenant_id)
    company: Company | None
    if wanted:
        try:
            company = qs.get(public_id=wanted)
        except (Company.DoesNotExist, DjangoValidationError) as exc:
            raise exceptions.PermissionDenied("You have no access to that company.") from exc
    else:
        company = qs.order_by("id").first()
    if company is None:
        return
    request.company = company
    request.perms = effective_permissions(user.pk, company.pk)
    context.set_company(company.pk)


class ModulePermission(permissions.BasePermission):
    """Requires `<permission_module>.<action>` in the active company."""

    message = "You do not have permission to perform this action."

    def has_permission(self, request: Request, view: Any) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        code = view.get_permission_code(request)
        if code is None:
            return True
        min_scope = getattr(view, "min_scope", None)
        if min_scope:
            # Company-level data (payroll runs, settings, ...): holding the permission for
            # one's own record is not enough (D-033).
            best = request.perms.best_scope(code)
            return best is not None and SCOPE_RANK[best] >= SCOPE_RANK[min_scope]
        return request.perms.has(code)


class CompanyContextMixin:
    """Resolve the active company before permission checks run."""

    permission_module: str | None = None
    min_scope: str | None = None
    action_permissions: dict[str, str] = {}
    permission_classes = [permissions.IsAuthenticated, ModulePermission]

    def check_permissions(self, request: Request) -> None:
        if request.user and request.user.is_authenticated:
            resolve_company(request)
        super().check_permissions(request)

    def get_permission_code(self, request: Request) -> str | None:
        if self.permission_module is None:
            return None
        action = getattr(self, "action", None)
        perm_action = self.action_permissions.get(action or "") or ACTION_MAP.get(action or "")
        if perm_action is None:
            perm_action = METHOD_MAP.get(request.method or "GET", "view")
        return f"{self.permission_module}.{perm_action}"

    def require_company(self, request: Request) -> Any:
        if getattr(self, "swagger_fake_view", False):
            # OpenAPI generation: build querysets against a placeholder so models resolve.
            from apps.org.models import Company

            request.perms = EffectivePermissions(None, {})
            return Company(pk=0, tenant_id=0)
        if request.company is None:
            raise exceptions.PermissionDenied("No company selected.")
        return request.company


class AuditedModelViewSet(CompanyContextMixin, viewsets.ModelViewSet):
    """CRUD on company-owned master data, filtered to the active company, with audit."""

    lookup_field = "public_id"
    model: type[models.Model]
    select_related: tuple[str, ...] = ()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        # A class-level queryset is built once at import time, freezing whatever tenant
        # context was active then. Tenant-scoped viewsets must build querysets per request.
        if cls.__dict__.get("queryset") is not None:
            raise TypeError(f"{cls.__name__}: set `model`, not `queryset`")

    def get_queryset(self) -> models.QuerySet:
        company = self.require_company(self.request)
        qs = self.model.objects.filter(company=company)
        return qs.select_related(*self.select_related) if self.select_related else qs

    # Savepoints: a unique/FK violation rolls back only this write, so the error handler can
    # still answer 409 inside an outer transaction.
    def perform_create(self, serializer: Any) -> None:
        company = self.require_company(self.request)
        with transaction.atomic():
            instance = serializer.save(company=company, tenant_id=company.tenant_id)
            audit.record("create", instance, after=audit.snapshot(instance))

    def perform_update(self, serializer: Any) -> None:
        before = audit.snapshot(serializer.instance)
        with transaction.atomic():
            instance = serializer.save()
            audit.record("update", instance, before=before, after=audit.snapshot(instance))

    def perform_destroy(self, instance: models.Model) -> None:
        before = audit.snapshot(instance)
        with transaction.atomic():
            audit.record("delete", instance, before=before)
            instance.delete()


def error_response(code: str, message: str, http_status: int, fields: Any = None) -> Response:
    return Response(
        {"error": {"code": code, "message": message, "fields": fields or {}}}, status=http_status
    )


def exception_handler(exc: Exception, ctx: dict[str, Any]) -> Response | None:
    """Uniform error envelope: {"error": {"code", "message", "fields"}}."""
    if isinstance(exc, ProtectedError):
        return error_response(
            "in_use", "This record is in use and cannot be deleted.", status.HTTP_409_CONFLICT
        )
    if isinstance(exc, IntegrityError):
        return error_response(
            "conflict", "This conflicts with an existing record.", status.HTTP_409_CONFLICT
        )
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(
            exc.message_dict if hasattr(exc, "error_dict") else {"non_field_errors": exc.messages}
        )
    response = drf_exception_handler(exc, ctx)
    if response is None:
        return None
    if isinstance(exc, exceptions.ValidationError):
        fields = (
            response.data
            if isinstance(response.data, dict)
            else {"non_field_errors": response.data}
        )
        response.data = {
            "error": {"code": "invalid", "message": "Please correct the errors.", "fields": fields}
        }
    else:
        detail = response.data.get("detail", "") if isinstance(response.data, dict) else ""
        code = getattr(detail, "code", None) or getattr(exc, "default_code", "error")
        extra = (
            {k: v for k, v in response.data.items() if k != "detail"}
            if isinstance(response.data, dict)
            else {}
        )
        response.data = {"error": {"code": code, "message": str(detail), "fields": extra}}
    return response
