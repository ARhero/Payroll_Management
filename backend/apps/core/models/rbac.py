from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q

from .base import TenantScopedModel


class Permission(models.Model):
    """Global catalogue entry: module x action. Synced from apps.core.rbac.CATALOGUE."""

    module = models.CharField(max_length=40)
    action = models.CharField(max_length=40)
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = "core_permission"
        constraints = [models.UniqueConstraint(fields=["module", "action"], name="uniq_permission")]
        ordering = ["module", "action"]

    def __str__(self) -> str:
        return self.code

    @property
    def code(self) -> str:
        return f"{self.module}.{self.action}"


class Role(models.Model):
    """System roles have tenant=NULL and are shared; tenants may add custom roles."""

    tenant = models.ForeignKey(
        "core.Tenant", null=True, blank=True, on_delete=models.CASCADE, related_name="roles"
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=300, blank=True)
    is_system = models.BooleanField(default=False)
    default_scope = models.CharField(max_length=20, default="company")
    permissions = models.ManyToManyField(Permission, blank=True, related_name="roles")

    class Meta:
        db_table = "core_role"
        constraints = [
            models.UniqueConstraint(
                fields=["code"], condition=Q(tenant__isnull=True), name="uniq_system_role_code"
            ),
            models.UniqueConstraint(
                fields=["tenant", "code"],
                condition=Q(tenant__isnull=False),
                name="uniq_tenant_role_code",
            ),
        ]
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Scope(models.TextChoices):
    COMPANY = "company"
    BRANCH = "branch"
    DEPARTMENT = "department"
    TEAM = "team"
    OWN = "own"


class RoleAssignment(TenantScopedModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="role_assignments"
    )
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="assignments")
    company = models.ForeignKey("org.Company", on_delete=models.CASCADE, related_name="+")
    scope = models.CharField(max_length=20, choices=Scope.choices, default=Scope.COMPANY)
    branch = models.ForeignKey(
        "org.Branch", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    department = models.ForeignKey(
        "org.Department", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        db_table = "core_role_assignment"
        constraints = [
            models.CheckConstraint(
                condition=~Q(scope="branch") | Q(branch__isnull=False),
                name="role_assignment_branch_scope_needs_branch",
            ),
            models.CheckConstraint(
                condition=~Q(scope="department") | Q(department__isnull=False),
                name="role_assignment_department_scope_needs_department",
            ),
        ]
