"""Read-side helpers for employees, including RBAC scope resolution."""

from __future__ import annotations

from django.db import connection
from django.db.models import Q, QuerySet

from apps.core.rbac import EffectivePermissions

from .models import Employee


def subordinate_ids(employee_id: int) -> set[int]:
    """All direct and indirect reports (recursive; UNION guards against cycles)."""
    sql = """
        WITH RECURSIVE tree AS (
            SELECT id FROM employees_employee WHERE reporting_manager_id = %s
            UNION
            SELECT e.id FROM employees_employee e JOIN tree t ON e.reporting_manager_id = t.id
        )
        SELECT id FROM tree
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, [employee_id])
        return {row[0] for row in cursor.fetchall()}


def scope_q(user_id: int, perms: EffectivePermissions, code: str) -> Q | None:
    """Q restricting employees to what `code` grants. None = whole company; Q(pk__in=[]) = none."""
    grants = perms.for_code(code)
    if not grants:
        return Q(pk__in=[])
    cond = Q(pk__in=[])
    for grant in grants:
        if grant.scope == "company":
            return None
        if grant.scope == "branch":
            cond |= Q(branch_id=grant.branch_id)
        elif grant.scope == "department":
            cond |= Q(department_id=grant.department_id)
        elif grant.scope == "team":
            me = Employee.all_tenants.filter(user_id=user_id).values_list("id", flat=True).first()
            if me is not None:
                cond |= Q(pk__in=subordinate_ids(me))
        elif grant.scope == "own":
            cond |= Q(user_id=user_id)
    return cond


def employees_for(
    user_id: int, company_id: int, perms: EffectivePermissions, code: str
) -> QuerySet[Employee]:
    qs = Employee.objects.filter(company_id=company_id)
    cond = scope_q(user_id, perms, code)
    return qs if cond is None else qs.filter(cond)


def is_in_scope(employee: Employee, user_id: int, perms: EffectivePermissions, code: str) -> bool:
    return employees_for(user_id, employee.company_id, perms, code).filter(pk=employee.pk).exists()
