"""Tax use cases: declarations and proofs, TDS for payroll runs, ESS projection, FBP."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core import audit
from apps.core.money import Rounding, round_money
from apps.employees.models import Employee

from . import engine as e
from .models import (
    DeclarationItem,
    FBPAllocation,
    FBPHead,
    InvestmentProof,
    OpeningTaxBalance,
    PreviousEmployment,
    TaxComputation,
    TaxDeclaration,
    TaxSettings,
)
from .selectors import (
    TaxBook,
    fy_bounds,
    fy_label,
    fy_of,
    month_index,
    months_remaining,
    ytd_lines,
)

if TYPE_CHECKING:
    from apps.org.models import Company
    from apps.payroll.engine.monthly import MonthInput, MonthResult
    from apps.payroll.engine.types import ComponentDef
    from apps.payroll.models import PayrollEmployee, PayrollRun

ZERO = Decimal("0")
TAX_HEAD_BASIC = "basic"  # component.tax_head values the tax engine reads
TAX_HEAD_HRA = "hra"
OPENING_TAXABLE = "_OPENING_TAXABLE"  # pseudo codes for go-live opening balances
OPENING_BASIC = "_OPENING_BASIC"
OPENING_HRA = "_OPENING_HRA"


def today() -> dt.date:
    """The current date (a seam for tests)."""
    return timezone.localdate()


# ============================================================================ settings
def settings_for(company: Company) -> TaxSettings:
    obj, _ = TaxSettings.objects.get_or_create(
        company=company, defaults={"tenant_id": company.tenant_id}
    )
    return obj


def age_on(employee: Employee, day: dt.date) -> int | None:
    dob = employee.date_of_birth
    if dob is None:
        return None
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


# ============================================================================ declarations
def declaration_for(employee: Employee, fy: int) -> TaxDeclaration:
    decl = TaxDeclaration.objects.filter(employee=employee, fy_start_year=fy).first()
    if decl is not None:
        return decl
    book = TaxBook.load(fy)
    return TaxDeclaration.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        fy_start_year=fy,
        regime=book.default_regime,
    )


@transaction.atomic
def save_declaration(
    employee: Employee,
    fy: int,
    data: dict[str, Any],
    *,
    as_admin: bool = False,
    submit: bool = False,
) -> TaxDeclaration:
    """Save regime choice and declared amounts. Employees can edit while the window is open and
    the declaration is not verified; admins (payroll/HR) can always edit."""
    settings = settings_for(employee.company)
    decl = TaxDeclaration.objects.select_for_update().get(pk=declaration_for(employee, fy).pk)
    if not as_admin:
        if decl.status == TaxDeclaration.Status.VERIFIED:
            raise ValidationError("Your declaration has been verified; ask payroll to change it.")
        if not settings.declarations_open:
            raise ValidationError("The declaration window is closed.")
    book = TaxBook.load(fy)
    heads = {h.code: h for h in book.heads if h.kind != "auto" and not h.params.get("system")}
    before = audit.snapshot(decl)
    if "regime" in data:
        if data["regime"] not in book.regimes:
            raise ValidationError({"regime": "Unknown regime."})
        decl.regime = data["regime"]
    for key in ("rent_metro", "landlord_name", "landlord_pan"):
        if key in data:
            setattr(decl, key, data[key] or ("" if key != "rent_metro" else False))
    for row in data.get("items", []):
        code = row.get("head")
        if code not in heads:
            raise ValidationError({"items": f"Unknown deduction head {code}."})
        amount = Decimal(str(row.get("declared_amount") or "0"))
        if amount < 0:
            raise ValidationError({"items": f"{heads[code].name}: amount cannot be negative."})
        item, _ = DeclarationItem.objects.get_or_create(declaration=decl, head_code=code)
        item.declared_amount = amount
        item.details = row.get("details") or {}
        item.save()
    if submit and decl.status == TaxDeclaration.Status.DRAFT:
        decl.status = TaxDeclaration.Status.SUBMITTED
        decl.submitted_at = timezone.now()
    decl.save()
    audit.record("update", decl, before=before, after=audit.snapshot(decl))
    return decl


def upload_proof(item: DeclarationItem, file: Any, amount: Decimal) -> InvestmentProof:
    settings = settings_for(item.declaration.company)
    if not settings.proofs_open:
        raise ValidationError("The proof submission window is closed.")
    if amount <= 0:
        raise ValidationError({"amount": "Must be more than zero."})
    from apps.payroll.inputs import check_bill

    check_bill(file)
    proof = InvestmentProof.objects.create(item=item, file=file, amount=amount)
    audit.record("create", item.declaration, after={"proof": str(proof.public_id)})
    return proof


@transaction.atomic
def review_proof(
    proof: InvestmentProof, user: Any, status: str, accepted_amount: Decimal | None, remarks: str
) -> InvestmentProof:
    if status not in (InvestmentProof.Status.ACCEPTED, InvestmentProof.Status.REJECTED):
        raise ValidationError({"status": "Accept or reject the proof."})
    if status == InvestmentProof.Status.ACCEPTED:
        accepted = proof.amount if accepted_amount is None else accepted_amount
        if accepted < 0 or accepted > proof.amount:
            raise ValidationError({"accepted_amount": "Between zero and the proof amount."})
    else:
        accepted = ZERO
        if not remarks.strip():
            raise ValidationError({"remarks": "Say why the proof is rejected."})
    proof.status, proof.accepted_amount, proof.remarks = status, accepted, remarks
    proof.reviewed_by, proof.reviewed_at = user, timezone.now()
    proof.save()
    item = proof.item
    item.verified_amount = (
        item.proofs.filter(status="accepted").aggregate(t=Sum("accepted_amount"))["t"] or ZERO
    )
    item.save(update_fields=["verified_amount"])
    audit.record(
        "review_proof",
        item.declaration,
        after={"proof": str(proof.public_id), "status": status, "accepted": str(accepted)},
    )
    return proof


@transaction.atomic
def verify_declaration(decl: TaxDeclaration, user: Any) -> TaxDeclaration:
    """Close proof review: items without accepted proofs count as zero (unless no proof is
    required, in which case the declared amount stands)."""
    from .models import DeductionHead

    no_proof = set(
        DeductionHead.objects.filter(
            fy_start_year=decl.fy_start_year, requires_proof=False
        ).values_list("code", flat=True)
    )
    for item in decl.items.all():
        if item.head_code in no_proof:
            item.verified_amount = item.declared_amount
        elif item.verified_amount is None:
            item.verified_amount = ZERO
        item.save(update_fields=["verified_amount"])
    decl.status = TaxDeclaration.Status.VERIFIED
    decl.verified_by, decl.verified_at = user, timezone.now()
    decl.save()
    audit.record("verify", decl, after={"status": decl.status})
    return decl


def save_previous_employment(employee: Employee, fy: int, data: dict[str, Any]) -> Any:
    obj, _ = PreviousEmployment.objects.get_or_create(
        employee=employee,
        fy_start_year=fy,
        defaults={
            "tenant_id": employee.tenant_id,
            "company_id": employee.company_id,
            "employer_name": "",
        },
    )
    before = audit.snapshot(obj)
    for key in ("employer_name", "taxable_salary", "provident_fund", "professional_tax", "tds"):
        if key in data:
            setattr(obj, key, data[key])
    for key in ("taxable_salary", "provident_fund", "professional_tax", "tds"):
        if Decimal(getattr(obj, key)) < 0:
            raise ValidationError({key: "Cannot be negative."})
    obj.save()
    audit.record("update", obj, before=before, after=audit.snapshot(obj))
    return obj


def with_opening(
    ytd: dict[int, dict[str, Decimal]], employee_ids: list[int], fy: int
) -> dict[int, dict[str, Decimal]]:
    """Add go-live opening balances to the year-to-date maps under pseudo codes."""
    for o in OpeningTaxBalance.objects.filter(employee_id__in=employee_ids, fy_start_year=fy):
        row = ytd.setdefault(o.employee_id, {})
        for code, value in (
            (OPENING_TAXABLE, o.taxable_salary),
            (OPENING_BASIC, o.basic),
            (OPENING_HRA, o.hra),
        ):
            row[code] = row.get(code, ZERO) + value
        row["PF_EE"] = row.get("PF_EE", ZERO) + o.provident_fund
        row["PT"] = row.get("PT", ZERO) + o.professional_tax
        row["TDS"] = row.get("TDS", ZERO) + o.tds
    return ytd


def save_opening_balance(employee: Employee, fy: int, data: dict[str, Any]) -> OpeningTaxBalance:
    obj, _ = OpeningTaxBalance.objects.get_or_create(
        employee=employee,
        fy_start_year=fy,
        defaults={"tenant_id": employee.tenant_id, "company_id": employee.company_id, "months": 0},
    )
    before = audit.snapshot(obj)
    for key, value in data.items():
        setattr(obj, key, value)
    obj.save()
    audit.record("update", obj, before=before, after=audit.snapshot(obj))
    return obj


# ============================================================================ claims used for TDS
def claims_from(
    decl: TaxDeclaration | None, use_verified: bool
) -> tuple[dict[str, Decimal], Decimal, bool]:
    """(head -> amount, rent paid, parents senior) from a declaration."""
    if decl is None:
        return {}, ZERO, False
    verified = use_verified or decl.status == TaxDeclaration.Status.VERIFIED
    claims: dict[str, Decimal] = {}
    rent = ZERO
    parents_senior = False
    for item in decl.items.all():
        amount = item.declared_amount
        if verified:
            amount = item.verified_amount if item.verified_amount is not None else ZERO
        if item.head_code == "HRA":
            rent = amount
        else:
            claims[item.head_code] = amount
        if item.head_code == "C80D_PARENTS":
            parents_senior = bool(item.details.get("parents_senior"))
    return claims, rent, parents_senior


def use_verified_for(settings: TaxSettings, period_start: dt.date) -> bool:
    cutoff = dt.date(2000, settings.verified_only_from_month, 1)
    return month_index(period_start) >= month_index(cutoff)


# ============================================================================ TDS for payroll
@dataclass
class TDSContext:
    """Everything the payroll run needs to compute TDS, loaded once per run."""

    run: PayrollRun
    book: TaxBook
    settings: TaxSettings
    defs: dict[str, ComponentDef]
    tax_heads: dict[str, str]  # component code -> tax_head
    declarations: dict[int, TaxDeclaration]
    previous: dict[int, PreviousEmployment]
    ytd: dict[int, dict[str, Decimal]]
    results: dict[int, e.TaxResult] = field(default_factory=dict)
    warnings: dict[int, str] = field(default_factory=dict)

    @classmethod
    def load(
        cls, run: PayrollRun, employee_ids: list[int], defs: dict[str, ComponentDef]
    ) -> TDSContext:
        from apps.payroll.models import SalaryComponent

        fy = fy_of(run.period_start)
        book = TaxBook.load(fy)
        decls = {
            d.employee_id: d
            for d in TaxDeclaration.objects.filter(
                employee_id__in=employee_ids, fy_start_year=fy
            ).prefetch_related("items")
        }
        prev = {
            p.employee_id: p
            for p in PreviousEmployment.objects.filter(
                employee_id__in=employee_ids, fy_start_year=fy
            )
        }
        tax_heads = dict(
            SalaryComponent.objects.filter(company=run.company)
            .exclude(tax_head="")
            .values_list("code", "tax_head")
        )
        return cls(
            run=run,
            book=book,
            settings=settings_for(run.company),
            defs=defs,
            tax_heads=tax_heads,
            declarations=decls,
            previous=prev,
            ytd=with_opening(
                ytd_lines(run.company_id, employee_ids, fy, run.period_start), employee_ids, fy
            ),
        )

    def _taxable(self, code: str, kind: str) -> bool:
        d = self.defs.get(code)
        return kind == "earning" and (d.is_taxable if d else True)

    def compute(self, employee: Employee, inp: MonthInput, result: MonthResult) -> e.TaxResult:
        run = self.run
        fy = self.book.fy
        left = months_remaining(run.period_start, employee.date_of_leaving)
        future = left - 1
        ytd = self.ytd.get(employee.pk, {})
        fy_start, _ = fy_bounds(fy)
        if not ytd and month_index(run.period_start) > 1 and employee.date_of_joining < fy_start:
            self.warnings[employee.pk] = (
                "No pay recorded for earlier months of this financial year: add an opening "
                "tax balance so TDS is not understated."
            )

        def head_total(codes: dict[str, Decimal], tax_head: str) -> Decimal:
            return sum((v for c, v in codes.items() if self.tax_heads.get(c) == tax_head), ZERO)

        ytd_taxable = ytd.get(OPENING_TAXABLE, ZERO) + sum(
            (v for c, v in ytd.items() if self.defs.get(c) and self._taxable(c, self.defs[c].kind)),
            ZERO,
        )
        now: dict[str, Decimal] = defaultdict(lambda: ZERO)
        now_taxable = ZERO
        for line in result.lines:
            now[line.code] += line.amount
            if self._taxable(line.code, line.kind):
                now_taxable += line.amount
        recurring: dict[str, Decimal] = {}
        if inp.segments:
            for a in inp.segments[-1].amounts:
                if a.component.kind == "earning":
                    recurring[a.component.code] = a.monthly
        recurring_taxable = sum(
            (v for c, v in recurring.items() if self._taxable(c, "earning")), ZERO
        )
        salary = e.SalaryFigures(
            gross_taxable=ytd_taxable + now_taxable + recurring_taxable * future,
            basic=ytd.get(OPENING_BASIC, ZERO)
            + head_total(ytd, TAX_HEAD_BASIC)
            + head_total(now, TAX_HEAD_BASIC)
            + head_total(recurring, TAX_HEAD_BASIC) * future,
            hra_received=ytd.get(OPENING_HRA, ZERO)
            + head_total(ytd, TAX_HEAD_HRA)
            + head_total(now, TAX_HEAD_HRA)
            + head_total(recurring, TAX_HEAD_HRA) * future,
            months_with_hra=_months_employed(employee, fy),
            employee_pf=ytd.get("PF_EE", ZERO) + now["PF_EE"] * left,
            professional_tax=ytd.get("PT", ZERO) + now["PT"] * left,
        )
        decl = self.declarations.get(employee.pk)
        claims, rent, parents_senior = claims_from(
            decl, use_verified_for(self.settings, run.period_start)
        )
        prev = self.previous.get(employee.pk)
        regime = self.book.regime(decl.regime if decl else self.book.default_regime)
        _, fy_end = fy_bounds(fy)
        tax = e.compute_tax(
            e.TaxInput(
                fy_start_year=fy,
                age=age_on(employee, fy_end),
                salary=salary,
                claims=claims,
                rent_paid=rent,
                rent_metro=bool(decl and decl.rent_metro),
                parents_senior=parents_senior,
                previous=_previous(prev),
                tds_paid=ytd.get("TDS", ZERO),
                months_remaining=left,
            ),
            regime,
            self.book.heads,
            self.book.groups,
        )
        self.results[employee.pk] = tax
        return tax

    def save(self, pe: PayrollEmployee) -> TaxComputation | None:
        tax = self.results.get(pe.employee_id)
        if tax is None:
            return None
        return computation_row(pe.employee, self.book.fy, tax, pe)


def _previous(prev: PreviousEmployment | None) -> e.PreviousEmployer:
    if prev is None:
        return e.PreviousEmployer()
    return e.PreviousEmployer(
        taxable_salary=prev.taxable_salary,
        provident_fund=prev.provident_fund,
        professional_tax=prev.professional_tax,
        tds=prev.tds,
    )


def _months_employed(employee: Employee, fy: int) -> int:
    start, end = fy_bounds(fy)
    first = max(start, employee.date_of_joining)
    last = min(end, employee.date_of_leaving) if employee.date_of_leaving else end
    if last < first:
        return 0
    return (last.year - first.year) * 12 + last.month - first.month + 1


def computation_row(
    employee: Employee, fy: int, tax: e.TaxResult, pe: PayrollEmployee | None
) -> TaxComputation:
    return TaxComputation(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        fy_start_year=fy,
        payroll_employee=pe,
        regime=tax.regime,
        gross_salary=tax.gross_salary,
        exemptions=tax.exemptions,
        standard_deduction=tax.standard_deduction,
        deductions=tax.deductions,
        taxable_income=tax.taxable_income,
        tax_on_income=tax.tax_on_income,
        rebate=tax.rebate,
        surcharge=tax.surcharge,
        cess=tax.cess,
        total_tax=tax.total_tax,
        tds_till_date=tax.tds_till_date,
        months_remaining=tax.months_remaining,
        monthly_tds=tax.monthly_tds,
        lines=e.to_json(tax)["lines"],
        rule_versions=tax.rule_versions,
    )


# ============================================================================ ESS projection
def project(
    employee: Employee,
    on: dt.date | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Old vs new regime for the FY from paid months + the current salary for the rest.

    `overrides` lets the ESS calculator try other amounts without saving them:
    {"claims": {head: amount}, "rent_paid": x, "rent_metro": bool, "parents_senior": bool}."""
    from apps.payroll import services as payroll

    on = on or timezone.localdate()
    fy = fy_of(on)
    book = TaxBook.load(fy)
    month_start = on.replace(day=1)
    paid_through = _last_paid_period(employee, fy)  # months up to this one are actuals
    next_month = (
        (paid_through + dt.timedelta(days=32)).replace(day=1) if paid_through else month_start
    )
    if fy_of(next_month) != fy:
        next_month = fy_bounds(fy)[1].replace(day=1)
    ytd = with_opening(
        ytd_lines(employee.company_id, [employee.pk], fy, next_month), [employee.pk], fy
    ).get(employee.pk, {})
    left = months_remaining(next_month, employee.date_of_leaving)
    salary = payroll.salary_on(employee, max(next_month, employee.date_of_joining))
    defs = {c.code: c for c in _components(employee.company)}
    monthly: dict[str, Decimal] = {}
    if salary is not None:
        for ln in salary.lines.select_related("component"):
            if ln.component.kind == "earning":
                monthly[ln.component.code] = ln.monthly_amount

    def taxable(code: str) -> bool:
        c = defs.get(code)
        return bool(c and c.kind == "earning" and c.is_taxable)

    def by_head(values: dict[str, Decimal], head: str) -> Decimal:
        return sum((v for k, v in values.items() if defs.get(k) and defs[k].tax_head == head), ZERO)

    pf_monthly, pt_monthly = _statutory_estimate(employee)
    figures = e.SalaryFigures(
        gross_taxable=ytd.get(OPENING_TAXABLE, ZERO)
        + sum((v for k, v in ytd.items() if taxable(k)), ZERO)
        + sum((v for k, v in monthly.items() if taxable(k)), ZERO) * left,
        basic=ytd.get(OPENING_BASIC, ZERO)
        + by_head(ytd, TAX_HEAD_BASIC)
        + by_head(monthly, TAX_HEAD_BASIC) * left,
        hra_received=ytd.get(OPENING_HRA, ZERO)
        + by_head(ytd, TAX_HEAD_HRA)
        + by_head(monthly, TAX_HEAD_HRA) * left,
        months_with_hra=_months_employed(employee, fy),
        employee_pf=ytd.get("PF_EE", ZERO) + pf_monthly * left,
        professional_tax=ytd.get("PT", ZERO) + pt_monthly * left,
    )
    decl = TaxDeclaration.objects.filter(employee=employee, fy_start_year=fy).first()
    settings = settings_for(employee.company)
    claims, rent, parents_senior = claims_from(decl, use_verified_for(settings, next_month))
    metro = bool(decl and decl.rent_metro)
    if overrides:
        claims.update({k: Decimal(str(v or 0)) for k, v in (overrides.get("claims") or {}).items()})
        rent = Decimal(str(overrides.get("rent_paid", rent) or 0))
        metro = bool(overrides.get("rent_metro", metro))
        parents_senior = bool(overrides.get("parents_senior", parents_senior))
    prev = PreviousEmployment.objects.filter(employee=employee, fy_start_year=fy).first()
    inp = e.TaxInput(
        fy_start_year=fy,
        age=age_on(employee, fy_bounds(fy)[1]),
        salary=figures,
        claims=claims,
        rent_paid=rent,
        rent_metro=metro,
        parents_senior=parents_senior,
        previous=_previous(prev),
        tds_paid=ytd.get("TDS", ZERO),
        months_remaining=left,
    )
    results = e.compare(inp, book.regimes, book.heads, book.groups)
    return {
        "fy": fy,
        "fy_label": fy_label(fy),
        "chosen": decl.regime if decl else book.default_regime,
        "default_regime": book.default_regime,
        "months_remaining": left,
        "results": {k: e.to_json(v) for k, v in results.items()},
    }


def _components(company: Company) -> list[Any]:
    from apps.payroll.models import SalaryComponent

    return list(SalaryComponent.objects.filter(company=company))


def _last_paid_period(employee: Employee, fy: int) -> dt.date | None:
    from apps.payroll.models import PayrollEmployee

    start, end = fy_bounds(fy)
    pe = (
        PayrollEmployee.objects.filter(
            employee=employee,
            run__run_type="regular",
            run__status__in=["locked", "paid"],
            run__period_start__range=(start, end),
        )
        .order_by("-run__period_start")
        .select_related("run")
        .first()
    )
    return pe.run.period_start if pe else None


def _statutory_estimate(employee: Employee) -> tuple[Decimal, Decimal]:
    """Employee PF and PT for a full month, from the latest locked payslip when there is one."""
    from apps.payroll.models import PayrollLine

    found: dict[str, Decimal] = {}
    rows = (
        PayrollLine.objects.filter(
            payroll_employee__employee=employee,
            payroll_employee__run__status__in=["locked", "paid"],
            payroll_employee__run__run_type="regular",
            code__in=["PF_EE", "PT"],
            is_arrear=False,
        )
        .order_by("-payroll_employee__run__period_start")
        .values_list("code", "amount")[:4]
    )
    for code, amount in rows:
        found.setdefault(code, amount)
    return found.get("PF_EE", ZERO), found.get("PT", ZERO)


def latest_computation(employee: Employee) -> TaxComputation | None:
    return (
        TaxComputation.objects.filter(
            employee=employee,
            payroll_employee__run__status__in=["processed", "reviewed", "locked", "paid"],
            payroll_employee__run__run_type="regular",
        )
        .order_by("-payroll_employee__run__period_start")
        .first()
    )


# ============================================================================ FBP
def fbp_monthly(employee_ids: list[int], fy: int) -> dict[int, list[FBPAllocation]]:
    out: dict[int, list[FBPAllocation]] = defaultdict(list)
    for a in FBPAllocation.objects.filter(
        employee_id__in=employee_ids, fy_start_year=fy, head__is_active=True
    ).select_related("head"):
        out[a.employee_id].append(a)
    return out


def allocation_monthly(a: FBPAllocation) -> Decimal:
    months = months_remaining(a.effective_from)
    return round_money(a.annual_amount / months, Rounding.NEAREST_RUPEE)


@transaction.atomic
def allocate_fbp(
    employee: Employee, fy: int, amounts: dict[str, Decimal], *, as_admin: bool = False
) -> list[FBPAllocation]:
    """Set the employee's FBP split for the FY (category code -> amount for the rest of the FY).
    Applies from next month and comes out of the salary structure's balancing component."""
    from apps.payroll import services as payroll

    settings = settings_for(employee.company)
    if not settings.fbp_enabled:
        raise ValidationError("Flexible benefits are not enabled.")
    if not as_admin and not settings.fbp_window_open:
        raise ValidationError("The flexible benefit window is closed.")
    today_ = today()
    effective = (today_.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    if fy_of(effective) != fy:
        raise ValidationError(f"FY {fy_label(fy)} is over; allocate for the new year.")
    heads = {
        h.category.code: h
        for h in FBPHead.objects.filter(company=employee.company, is_active=True).select_related(
            "category"
        )
    }
    salary = payroll.salary_on(employee, effective)
    if salary is None:
        raise ValidationError("No salary for next month.")
    balancing = payroll.balancing_component(salary.structure)
    pool_monthly = (
        next(
            (ln.monthly_amount for ln in salary.lines.all() if ln.component_id == balancing.pk),
            ZERO,
        )
        if balancing
        else ZERO
    )
    left = months_remaining(effective, employee.date_of_leaving)
    total_monthly = ZERO
    for code, amount in amounts.items():
        head = heads.get(code)
        if head is None:
            raise ValidationError({"amounts": f"{code} is not a flexible benefit."})
        if amount < 0 or amount > head.annual_limit:
            raise ValidationError(
                {"amounts": f"{head.category.name}: up to ₹{head.annual_limit} a year."}
            )
        total_monthly += amount / left
    if total_monthly > pool_monthly:
        raise ValidationError(
            {
                "amounts": f"Total is more than the ₹{pool_monthly}/month available "
                f"in {balancing.name if balancing else 'the balancing allowance'}."
            }
        )
    saved = []
    for code, amount in amounts.items():
        head = heads[code]
        existing = FBPAllocation.objects.filter(
            employee=employee, fy_start_year=fy, head=head
        ).first()
        if existing and existing.effective_from <= today_:
            raise ValidationError(
                {"amounts": f"{head.category.name} is already in use this year; ask payroll."}
            )
        if amount == 0:
            if existing:
                existing.delete()
            continue
        obj, _ = FBPAllocation.objects.update_or_create(
            employee=employee,
            fy_start_year=fy,
            head=head,
            defaults={
                "tenant_id": employee.tenant_id,
                "company_id": employee.company_id,
                "annual_amount": amount,
                "effective_from": effective,
            },
        )
        saved.append(obj)
    audit.record(
        "fbp_allocate",
        employee,
        after={"fy": fy, "amounts": {k: str(v) for k, v in amounts.items()}},
    )
    return saved


def fbp_balance(employee: Employee, category_id: int, on: dt.date) -> Decimal | None:
    """Allocation left for claims in the FY of `on`; None when the employee has no FBP
    allocation for this category (ordinary reimbursement rules apply then)."""
    from apps.payroll.models import ReimbursementClaim

    head = FBPHead.objects.filter(category_id=category_id, is_active=True).first()
    if head is None:
        return None
    fy = fy_of(on)
    alloc = FBPAllocation.objects.filter(employee=employee, fy_start_year=fy, head=head).first()
    if alloc is None:
        return None
    start, end = fy_bounds(fy)
    used = (
        ReimbursementClaim.objects.filter(
            employee=employee,
            category_id=category_id,
            bill_date__range=(start, end),
            status__in=["pending", "approved", "paid"],
        ).aggregate(t=Sum("amount"))["t"]
        or ZERO
    )
    return alloc.annual_amount - used


@transaction.atomic
def settle_fbp(company: Company, fy: int) -> list[dict[str, str]]:
    """Year end: pay unclaimed FBP as a taxable earning in the last month of the FY."""
    from apps.payroll import inputs
    from apps.payroll.models import ReimbursementClaim, SalaryComponent

    start, end = fy_bounds(fy)
    last_month = end.replace(day=1)
    component = SalaryComponent.objects.get(company=company, code="FBP_TAXABLE")
    done = []
    for a in FBPAllocation.objects.filter(
        company=company, fy_start_year=fy, settled_in_adjustment__isnull=True
    ).select_related("head__category", "employee"):
        paid = (
            ReimbursementClaim.objects.filter(
                employee=a.employee,
                category=a.head.category,
                bill_date__range=(start, end),
                status="paid",
            ).aggregate(t=Sum("approved_amount"))["t"]
            or ZERO
        )
        unclaimed = a.annual_amount - paid
        if unclaimed <= 0:
            continue
        adj = inputs.add_adjustment(
            a.employee,
            last_month,
            component,
            unclaimed,
            f"Unclaimed {a.head.category.name} (FY {fy_label(fy)})",
            allow_system=True,
        )
        a.settled_in_adjustment = adj
        a.save(update_fields=["settled_in_adjustment"])
        done.append(
            {
                "employee": a.employee.employee_code,
                "head": a.head.category.code,
                "amount": str(unclaimed),
            }
        )
    audit.record("fbp_settle", company, after={"fy": fy, "count": len(done)})
    return done


# ============================================================================ final settlement
def final_tax(
    employee: Employee,
    on: dt.date,
    extra_taxable: Decimal,
    extra_claims: dict[str, Decimal],
) -> e.TaxResult:
    """Tax for an employee who is leaving: everything paid this FY plus `extra_taxable`
    (settlement earnings), no further months. The balance is the TDS due in the settlement."""
    from apps.payroll.models import SalaryComponent

    fy = fy_of(on)
    book = TaxBook.load(fy)
    _, fy_end = fy_bounds(fy)
    ytd = with_opening(
        ytd_lines(employee.company_id, [employee.pk], fy, fy_end + dt.timedelta(days=1)),
        [employee.pk],
        fy,
    ).get(employee.pk, {})
    comps = {c.code: c for c in SalaryComponent.objects.filter(company_id=employee.company_id)}

    def heads(tax_head: str) -> Decimal:
        return sum(
            (v for k, v in ytd.items() if k in comps and comps[k].tax_head == tax_head), ZERO
        )

    taxable = ytd.get(OPENING_TAXABLE, ZERO) + sum(
        (
            v
            for k, v in ytd.items()
            if k in comps and comps[k].kind == "earning" and comps[k].is_taxable
        ),
        ZERO,
    )
    decl = TaxDeclaration.objects.filter(employee=employee, fy_start_year=fy).first()
    claims, rent, parents_senior = claims_from(decl, True)
    claims.update(extra_claims)
    prev = PreviousEmployment.objects.filter(employee=employee, fy_start_year=fy).first()
    return e.compute_tax(
        e.TaxInput(
            fy_start_year=fy,
            age=age_on(employee, fy_end),
            salary=e.SalaryFigures(
                gross_taxable=taxable + extra_taxable,
                basic=ytd.get(OPENING_BASIC, ZERO) + heads(TAX_HEAD_BASIC),
                hra_received=ytd.get(OPENING_HRA, ZERO) + heads(TAX_HEAD_HRA),
                months_with_hra=_months_employed(employee, fy),
                employee_pf=ytd.get("PF_EE", ZERO),
                professional_tax=ytd.get("PT", ZERO),
            ),
            claims=claims,
            rent_paid=rent,
            rent_metro=bool(decl and decl.rent_metro),
            parents_senior=parents_senior,
            previous=_previous(prev),
            tds_paid=ytd.get("TDS", ZERO),
            months_remaining=1,
        ),
        book.regime(decl.regime if decl else book.default_regime),
        book.heads,
        book.groups,
    )
