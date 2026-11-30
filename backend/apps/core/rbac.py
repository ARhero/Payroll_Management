"""Role-based access control: permission catalogue, system roles, effective permissions.

Permission = module x action. A RoleAssignment grants a role's permissions to a user in one
company with a scope (company > branch > department > team > own). See ARCHITECTURE.md s5.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

if TYPE_CHECKING:
    from apps.core.models import RoleAssignment

CRUD = ("view", "create", "edit", "delete")
CRUDE = (*CRUD, "export")

# module -> actions. Modules of later phases are listed now so roles are stable.
CATALOGUE: dict[str, tuple[str, ...]] = {
    "org": CRUDE,
    "employee": (*CRUDE, "view_sensitive"),
    "document": (*CRUD, "verify"),
    "job_history": ("view", "create"),
    "import": ("view", "create"),
    "org_chart": ("view", "export"),
    "workflow": CRUD,
    "approval": ("view", "approve"),
    "audit": ("view", "export"),
    "role": CRUD,
    "user": (*CRUD, "reset_password"),
    "attendance": (*CRUDE, "approve", "lock"),
    "leave": (*CRUDE, "approve"),
    "payroll": (*CRUDE, "approve", "lock", "reverse"),
    "reimbursement": (*CRUDE, "approve"),
    "loan": (*CRUDE, "approve"),
    "tax": (*CRUDE, "approve"),
    "compliance": (*CRUDE, "approve"),
    "statutory_rule": CRUD,
    "recruitment": (*CRUDE, "approve"),
    "onboarding": CRUD,
    "exit": (*CRUDE, "approve"),
    "performance": (*CRUDE, "approve"),
    "training": CRUDE,
    "travel": (*CRUDE, "approve"),
    "asset": CRUDE,
    "helpdesk": (*CRUDE, "assign"),
    "policy": CRUDE,
    "letter": CRUDE,
    "report": ("view", "export"),
}


def _all(*modules: str) -> list[str]:
    return [f"{m}.{a}" for m in modules for a in CATALOGUE[m]]


def _pick(module: str, *actions: str) -> list[str]:
    return [f"{module}.{a}" for a in actions]


HR_MODULES = (
    "org",
    "employee",
    "document",
    "job_history",
    "import",
    "org_chart",
    "attendance",
    "leave",
    "recruitment",
    "onboarding",
    "exit",
    "performance",
    "training",
    "travel",
    "asset",
    "helpdesk",
    "policy",
    "letter",
)
PAYROLL_MODULES = ("payroll", "reimbursement", "loan", "tax", "compliance")

ESS_SELF = [
    *_pick("employee", "view", "view_sensitive"),
    *_pick("document", "view", "create"),
    "job_history.view",
    "org_chart.view",
    *_pick("attendance", "view", "create"),
    *_pick("leave", "view", "create"),
    *_pick("reimbursement", "view", "create"),
    *_pick("loan", "view", "create"),
    *_pick("tax", "view", "create", "edit"),
    *_pick("exit", "view", "create"),
    *_pick("onboarding", "view", "edit"),
    *_pick("travel", "view", "create"),
    *_pick("helpdesk", "view", "create"),
    *_pick("training", "view", "create"),
    "asset.view",
    "policy.view",
    "payroll.view",
    "performance.view",
    "performance.edit",
]


@dataclass(frozen=True)
class SystemRole:
    code: str
    name: str
    default_scope: str
    permissions: list[str] = field(default_factory=list)
    description: str = ""


SYSTEM_ROLES: list[SystemRole] = [
    SystemRole(
        "company_admin",
        "Company Admin",
        "company",
        [f"{m}.{a}" for m, actions in CATALOGUE.items() if m != "statutory_rule" for a in actions]
        + ["statutory_rule.view"],
        "Everything within the company.",
    ),
    SystemRole(
        "hr_manager",
        "HR Manager",
        "company",
        _all(*HR_MODULES)
        + _pick("approval", "view", "approve")
        + _pick("audit", "view")
        + _pick("workflow", "view")
        + _pick("report", "view", "export")
        + _pick("user", "view", "reset_password"),
        "All HRMS modules, letters, exits and reports.",
    ),
    SystemRole(
        "payroll_admin",
        "Payroll Admin",
        "company",
        _all(*PAYROLL_MODULES)
        + _pick("employee", "view", "view_sensitive", "export")
        + _pick("attendance", "view", "lock")
        + _pick("leave", "view")
        + _pick("exit", "view", "edit")
        + _pick("approval", "view", "approve")
        + _pick("report", "view", "export")
        + ["statutory_rule.view", "org.view", "import.view", "import.create"],
        "Salary structures, payroll runs, F&F and compliance outputs.",
    ),
    SystemRole(
        "finance",
        "Finance / Accounts",
        "company",
        _pick("payroll", "view", "export", "approve")
        + _pick("reimbursement", "view", "approve", "export")
        + _pick("loan", "view", "approve", "export")
        + _pick("compliance", "view", "export")
        + _pick("exit", "view", "approve")
        + _pick("travel", "view", "edit", "approve")
        + _pick("approval", "view", "approve")
        + _pick("report", "view", "export")
        + ["employee.view", "org.view"],
        "Approves reimbursements and loans; payroll reports and bank files.",
    ),
    SystemRole(
        "reporting_manager",
        "Reporting Manager",
        "team",
        [
            *_pick("employee", "view"),
            "org_chart.view",
            "job_history.view",
            *_pick("attendance", "view", "approve"),
            *_pick("leave", "view", "approve"),
            *_pick("reimbursement", "view", "approve"),
            *_pick("travel", "view", "approve"),
            *_pick("performance", "view", "edit", "approve"),
            *_pick("approval", "view", "approve"),
            "exit.view",
            *_pick("onboarding", "view", "edit"),
            *_pick("training", "view", "create"),
            "asset.view",
            *_pick("report", "view", "export"),
        ],
        "Team attendance and leave, approvals, appraisals and team reports.",
    ),
    SystemRole("employee", "Employee", "own", ESS_SELF, "Self-service on own data."),
    SystemRole(
        "recruiter",
        "Recruiter / Interviewer",
        "company",
        [*_pick("recruitment", "view", "create", "edit", "export"), "org.view"],
        "Recruitment pipeline and interview feedback.",
    ),
]

SCOPE_RANK = {"company": 5, "branch": 4, "department": 3, "team": 2, "own": 1}


def sync_catalogue() -> None:
    """Idempotently create permissions and system roles. Runs after every migrate."""
    from apps.core.models import Permission, Role

    with transaction.atomic():
        existing = {(p.module, p.action): p for p in Permission.objects.all()}
        for module, actions in CATALOGUE.items():
            for action in actions:
                if (module, action) not in existing:
                    existing[(module, action)] = Permission.objects.create(
                        module=module, action=action
                    )
        by_code = {f"{m}.{a}": p for (m, a), p in existing.items()}
        for spec in SYSTEM_ROLES:
            role, _ = Role.objects.update_or_create(
                tenant=None,
                code=spec.code,
                defaults={
                    "name": spec.name,
                    "description": spec.description,
                    "is_system": True,
                    "default_scope": spec.default_scope,
                },
            )
            role.permissions.set([by_code[c] for c in spec.permissions])


@dataclass(frozen=True)
class Grant:
    scope: str
    branch_id: int | None = None
    department_id: int | None = None


@dataclass
class EffectivePermissions:
    company_id: int | None
    grants: dict[str, set[Grant]]

    def has(self, code: str) -> bool:
        return bool(self.grants.get(code))

    def for_code(self, code: str) -> set[Grant]:
        return self.grants.get(code, set())

    def best_scope(self, code: str) -> str | None:
        grants = self.grants.get(code)
        if not grants:
            return None
        return max(grants, key=lambda g: SCOPE_RANK[g.scope]).scope

    def at_least(self, code: str, scope: str) -> bool:
        """Holds `code` with at least `scope` (e.g. company-wide)."""
        best = self.best_scope(code)
        return best is not None and SCOPE_RANK[best] >= SCOPE_RANK[scope]

    def as_dict(self) -> dict[str, list[str]]:
        return {
            code: sorted({g.scope for g in grants}, key=lambda s: -SCOPE_RANK[s])
            for code, grants in sorted(self.grants.items())
        }


def active_assignments(user_id: int, company_id: int | None = None) -> QuerySet[RoleAssignment]:

    from apps.core.models import RoleAssignment

    today = timezone.localdate()
    qs = RoleAssignment.all_tenants.filter(user_id=user_id).filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=today),
        Q(valid_to__isnull=True) | Q(valid_to__gte=today),
    )
    if company_id is not None:
        qs = qs.filter(company_id=company_id)
    return qs


def effective_permissions(user_id: int, company_id: int | None) -> EffectivePermissions:
    from apps.core.models import Permission

    grants: dict[str, set[Grant]] = defaultdict(set)
    if company_id is None:
        return EffectivePermissions(None, {})
    assignments = list(active_assignments(user_id, company_id).select_related("role"))
    if not assignments:
        return EffectivePermissions(company_id, {})
    role_ids = {a.role_id for a in assignments}
    perms_by_role: dict[int, list[str]] = defaultdict(list)
    for role_id, module, action in Permission.objects.filter(roles__id__in=role_ids).values_list(
        "roles__id", "module", "action"
    ):
        perms_by_role[role_id].append(f"{module}.{action}")
    for a in assignments:
        grant = Grant(a.scope, a.branch_id, a.department_id)
        for code in perms_by_role[a.role_id]:
            grants[code].add(grant)
    return EffectivePermissions(company_id, dict(grants))
