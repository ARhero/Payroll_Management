"""Global search across employees (scope-limited), candidates and helpdesk tickets."""

from __future__ import annotations

from typing import Any

from django.db.models import Q

from apps.core.rbac import EffectivePermissions
from apps.employees.selectors import employees_for
from apps.org.models import Company

LIMIT = 8


def search(company: Company, user_id: int, perms: EffectivePermissions, q: str) -> dict[str, Any]:
    q = q.strip()[:80]
    out: dict[str, list[dict[str, Any]]] = {"employees": [], "candidates": [], "tickets": []}
    if len(q) < 2:
        return out
    tokens = q.split()[:4]
    if perms.has("employee.view"):
        cond = Q()
        for t in tokens:
            cond &= (
                Q(first_name__icontains=t)
                | Q(middle_name__icontains=t)
                | Q(last_name__icontains=t)
                | Q(employee_code__icontains=t)
                | Q(work_email__icontains=t)
            )
        emps = (
            employees_for(user_id, company.pk, perms, "employee.view")
            .filter(cond)
            .select_related("designation", "department")
            .order_by("status", "first_name")[:LIMIT]
        )
        out["employees"] = [
            {
                "public_id": str(e.public_id),
                "name": e.full_name,
                "employee_code": e.employee_code,
                "designation": e.designation.name,
                "department": e.department.name,
                "status": e.status,
            }
            for e in emps
        ]
    if perms.at_least("recruitment.view", "company"):
        from apps.recruitment.models import Candidate

        cond = Q()
        for t in tokens:
            cond &= Q(first_name__icontains=t) | Q(last_name__icontains=t) | Q(email__icontains=t)
        out["candidates"] = [
            {
                "public_id": str(c.public_id),
                "name": f"{c.first_name} {c.last_name}".strip(),
                "email": c.email,
            }
            for c in Candidate.objects.filter(company=company).filter(cond)[:LIMIT]
        ]
    if perms.at_least("helpdesk.view", "company"):
        from apps.helpdesk.models import Ticket

        tickets = Ticket.objects.filter(company=company).filter(
            Q(number__iexact=q) | Q(subject__icontains=q)
        )
        out["tickets"] = [
            {
                "public_id": str(t.public_id),
                "number": t.number,
                "subject": t.subject,
                "status": t.status,
            }
            for t in tickets.order_by("-created_at")[:LIMIT]
        ]
    return out
