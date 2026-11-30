"""Phase 4 demo data: opening balances, declarations (both regimes), proofs and FBP.

Called by the payroll demo before the demo payroll runs are processed.
"""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal

from django.core.files.base import ContentFile

from apps.employees.models import Employee
from apps.org.models import Company
from apps.payroll.models import EmployeeSalary, ReimbursementCategory

from . import services
from .models import FBPAllocation, FBPHead, InvestmentProof
from .selectors import fy_bounds, fy_of

ZERO = Decimal("0")


def _opening(employee: Employee, fy: int, first_run: dt.date) -> None:
    """Pay for the FY months before the first demo run (company went live mid-year)."""
    start, _ = fy_bounds(fy)
    joined = max(start, employee.date_of_joining.replace(day=1))
    months = (first_run.year - joined.year) * 12 + first_run.month - joined.month
    if months <= 0:
        return
    salary = (
        EmployeeSalary.objects.filter(employee=employee, effective_from__lte=first_run)
        .order_by("-effective_from")
        .first()
    )
    if salary is None:
        return
    taxable = basic = hra = ZERO
    for ln in salary.lines.select_related("component"):
        if ln.component.kind == "earning" and ln.component.is_taxable:
            taxable += ln.monthly_amount
        if ln.component.tax_head == services.TAX_HEAD_BASIC:
            basic += ln.monthly_amount
        if ln.component.tax_head == services.TAX_HEAD_HRA:
            hra += ln.monthly_amount
    services.save_opening_balance(
        employee,
        fy,
        {
            "months": months,
            "taxable_salary": taxable * months,
            "basic": basic * months,
            "hra": hra * months,
        },
    )


def seed_company(
    company: Company, rng: random.Random, first_run: dt.date, staff: list[Employee]
) -> dict[str, int]:
    fy = fy_of(first_run)
    settings = services.settings_for(company)
    settings.proofs_open = True
    settings.fbp_enabled = True
    settings.fbp_window_open = True
    settings.save()
    for e in Employee.objects.filter(company=company):
        _opening(e, fy, first_run)

    declared = verified = 0
    for i, e in enumerate(staff[:60]):
        old = i % 3 == 0  # about a third choose the old regime
        items = []
        if old:
            items = [
                {"head": "C80C", "declared_amount": Decimal(rng.randrange(50000, 150001, 10000))},
                {"head": "C80D_SELF", "declared_amount": Decimal(rng.choice([15000, 25000]))},
            ]
            if i % 2 == 0:
                items.append(
                    {
                        "head": "HRA",
                        "declared_amount": Decimal(rng.randrange(120000, 360001, 12000)),
                    }
                )
            if i % 5 == 0:
                items.append({"head": "HOME_LOAN_INT", "declared_amount": Decimal("150000")})
        decl = services.save_declaration(
            e,
            fy,
            {
                "regime": "old" if old else "new",
                "rent_metro": i % 4 == 0,
                "landlord_name": "Demo Landlord" if old and i % 2 == 0 else "",
                "items": items,
            },
            as_admin=True,
            submit=True,
        )
        declared += 1
        if not old:
            continue
        # proofs: some reviewed and verified, some waiting for review
        for item in decl.items.all():
            proof = InvestmentProof.objects.create(
                item=item,
                file=ContentFile(b"%PDF-1.4 demo proof", name=f"{item.head_code.lower()}.pdf"),
                amount=item.declared_amount,
            )
            if i % 2 == 0:
                services.review_proof(proof, None, "accepted", None, "")
        if i % 2 == 0:
            services.verify_declaration(decl, None)
            verified += 1

    heads = []
    for code, limit in (("FUEL", Decimal("24000")), ("PHONE", Decimal("12000"))):
        category = ReimbursementCategory.objects.get(company=company, code=code)
        head, _ = FBPHead.objects.get_or_create(
            company=company,
            category=category,
            defaults={"tenant_id": company.tenant_id, "annual_limit": limit},
        )
        heads.append(head)
    effective = (first_run + dt.timedelta(days=32)).replace(day=1)
    for e in staff[40:44]:
        for head in heads:
            FBPAllocation.objects.get_or_create(
                employee=e,
                fy_start_year=fy,
                head=head,
                defaults={
                    "tenant_id": company.tenant_id,
                    "company": company,
                    "annual_amount": head.annual_limit / 2,
                    "effective_from": effective,
                },
            )
    return {"declarations": declared, "verified": verified}
