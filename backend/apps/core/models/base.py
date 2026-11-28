"""Abstract base models and the tenant-scoped manager. See ARCHITECTURE.md section 3."""

from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.db import models

from apps.core import context


class TenantQuerySet(models.QuerySet):
    pass


class TenantManager(models.Manager):
    """Default manager for tenant-owned models: filters by the tenant in context."""

    def get_queryset(self) -> models.QuerySet:
        qs = super().get_queryset()
        tenant = context.get_tenant()
        if tenant is context.UNSET:
            return qs
        if tenant is None:
            return qs.none()
        return qs.filter(tenant_id=tenant)


class BaseModel(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
    )

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        user_id = context.get_meta().user_id
        if user_id:
            if self._state.adding and self.created_by_id is None:
                self.created_by_id = user_id
            self.updated_by_id = user_id
        super().save(*args, **kwargs)


class TenantScopedModel(BaseModel):
    tenant = models.ForeignKey("core.Tenant", on_delete=models.PROTECT, related_name="+")

    objects = TenantManager()
    # Unfiltered access. Only for platform-admin code; justify every use in a comment.
    all_tenants = models.Manager()  # noqa: DJ012 - managers grouped with the default

    class Meta:
        abstract = True
        base_manager_name = "all_tenants"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.tenant_id is None:
            tenant = context.get_tenant()
            if isinstance(tenant, int):
                self.tenant_id = tenant
        super().save(*args, **kwargs)


class CompanyScopedModel(TenantScopedModel):
    company = models.ForeignKey("org.Company", on_delete=models.PROTECT, related_name="+")

    class Meta(TenantScopedModel.Meta):
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.tenant_id is None and self.company_id is not None:
            self.tenant_id = self.company.tenant_id
        super().save(*args, **kwargs)
