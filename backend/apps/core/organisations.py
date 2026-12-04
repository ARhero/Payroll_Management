"""Creating an organisation (tenant) with its first company and Company Admin (D-057).

Used by self-service sign-up, the platform admin API and the `create_organisation` command,
so every path produces the same starting point.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.text import slugify

from apps.core import audit, context
from apps.core.models import Role, RoleAssignment, Tenant, User

if TYPE_CHECKING:
    from apps.org.models import Company


@dataclass(frozen=True)
class NewOrganisation:
    tenant: Tenant
    company: Company
    admin: User


def _unique_slug(name: str) -> str:
    base = slugify(name)[:50] or "org"
    slug, n = base, 1
    while Tenant.objects.filter(slug=slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


def apply_company_defaults(company: Company) -> None:
    """Starter configuration every new company gets: pay heads and a 'Standard' salary
    structure, a general shift and weekly-off policy, Leave without pay, letter templates
    and an onboarding checklist. All idempotent; admins change them afterwards."""
    from apps.attendance import services as attendance
    from apps.leave import services as leave
    from apps.letters import services as letters
    from apps.onboarding import services as onboarding
    from apps.payroll import services as payroll

    payroll.ensure_setup(company)
    attendance.ensure_defaults(company)
    leave.ensure_defaults(company)
    letters.ensure_defaults(company)
    onboarding.ensure_default_template(company)


@transaction.atomic
def create_organisation(
    *,
    name: str,
    company_name: str,
    admin_email: str,
    admin_name: str,
    password_hash: str | None = None,
    actor_id: int | None = None,
) -> NewOrganisation:
    """Create tenant + company + Company Admin. `password_hash` is an already hashed password
    (sign-up); without it the admin gets an unusable password and must use a set-password link.
    Raises ValueError if the email already has an account."""
    from apps.org.models import Company

    email = admin_email.strip().lower()
    if User.objects.filter(email__iexact=email).exists():
        raise ValueError("An account with this email already exists.")
    tenant = Tenant.objects.create(name=name.strip(), slug=_unique_slug(name))
    # all_tenants: the new tenant is not the request's tenant (there may be no request tenant)
    company = Company.all_tenants.create(tenant=tenant, legal_name=company_name.strip())
    admin = User.objects.create_user(email, None, tenant=tenant, full_name=admin_name.strip())
    if password_hash:
        admin.password = password_hash
        admin.save(update_fields=["password"])
    RoleAssignment.all_tenants.create(
        tenant=tenant,
        user=admin,
        role=Role.objects.get(code="company_admin", tenant=None),
        company=company,
        scope="company",
    )
    # defaults are created as the new tenant, whoever is calling (anonymous sign-up, platform
    # admin of another tenant, or a management command)
    with context.tenant_context(tenant.pk, company.pk):
        apply_company_defaults(company)
    audit.record(
        "create",
        tenant,
        tenant_id=tenant.pk,
        actor_id=actor_id,
        after={"name": tenant.name, "company": company.legal_name, "admin": email},
    )
    return NewOrganisation(tenant=tenant, company=company, admin=admin)
