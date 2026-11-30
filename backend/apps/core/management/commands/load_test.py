"""Performance test: seed an organisation with N employees (default 5,000) and time a payroll
run, payslips, a report, an Excel export and the payroll dashboard (PROMPT.md section 7: a
5,000-employee run must finish in under 2 minutes).

    uv run python manage.py load_test --employees 5000 --month 2026-10

The organisation lives in its own tenant ("loadtest") and is reused on later runs, so seeding
happens once. Runs are processed but never locked, so the command can be repeated.
"""

from __future__ import annotations

import datetime as dt
import random
import string
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core import context
from apps.core.models import Tenant

SLUG = "loadtest"
TARGET_SECONDS = 120
FIRST = [
    "Aarav",
    "Aditi",
    "Arjun",
    "Ananya",
    "Diya",
    "Ishaan",
    "Kavya",
    "Meera",
    "Neha",
    "Nikhil",
    "Pooja",
    "Rahul",
    "Riya",
    "Rohan",
    "Sanya",
    "Siddharth",
    "Sneha",
    "Tanvi",
    "Varun",
    "Vikram",
]
LAST = [
    "Agarwal",
    "Banerjee",
    "Das",
    "Gowda",
    "Iyer",
    "Joshi",
    "Khan",
    "Mishra",
    "Mohanty",
    "Nair",
    "Patel",
    "Patnaik",
    "Rao",
    "Reddy",
    "Sahoo",
    "Sharma",
    "Singh",
    "Verma",
]


class Command(BaseCommand):
    help = "Seed N employees in a load-test organisation and time payroll, reports and exports."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--employees", type=int, default=5000)
        parser.add_argument("--month", default="", help="YYYY-MM to process (default: last month)")
        parser.add_argument("--seed", type=int, default=7)

    def handle(self, *args: Any, **opts: Any) -> None:
        from django.utils import timezone

        self.rng = random.Random(opts["seed"])  # noqa: S311 (test data)
        n = opts["employees"]
        if opts["month"]:
            year, month = (int(x) for x in opts["month"].split("-"))
        else:
            first = timezone.localdate().replace(day=1) - dt.timedelta(days=1)
            year, month = first.year, first.month
        self.timings: list[tuple[str, float, str]] = []
        company = self._organisation()
        with context.tenant_context(company.tenant_id, company.pk):
            self._timed("seed employees", lambda: self._employees(company, n))
            self._timed("lock attendance", lambda: self._attendance(company, year, month))
            run = self._timed("process payroll run", lambda: self._process(company, year, month))
            self._timed("render payslips", lambda: self._payslips(run))
            self._timed("salary register report", lambda: self._report(company, year, month))
            self._timed("salary register Excel export", lambda: self._export(company, year, month))
            self._timed("payroll dashboard", lambda: self._dashboard(company))
        self._summary(run)

    # ------------------------------------------------------------------ helpers
    def _timed(self, label: str, fn: Callable[[], Any]) -> Any:
        self.stdout.write(f"{label}…")
        start = time.perf_counter()
        result = fn()
        seconds = time.perf_counter() - start
        detail = result if isinstance(result, str) else ""
        self.timings.append((label, seconds, detail))
        self.stdout.write(f"  {seconds:8.1f}s {detail}")
        return result

    def _organisation(self) -> Any:
        from apps.org.models import Branch, Company, Department, Designation

        tenant, _ = Tenant.objects.get_or_create(slug=SLUG, defaults={"name": "Load test"})
        company = Company.all_tenants.filter(tenant=tenant).first()
        if company is None:
            company = Company.all_tenants.create(
                tenant=tenant, legal_name="Load Test Pvt Ltd", employee_code_prefix="LT"
            )
            for name, code, state in (
                ("Bhubaneswar", "BBS", "OD"),
                ("Pune", "PUN", "MH"),
                ("Bengaluru", "BLR", "KA"),
            ):
                Branch.all_tenants.create(
                    tenant=tenant, company=company, name=name, code=code, state_id=state
                )
            for name in ("Engineering", "Finance", "Sales", "Operations", "People", "Support"):
                Department.all_tenants.create(
                    tenant=tenant, company=company, name=name, code=name[:3].upper()
                )
            for name in ("Associate", "Engineer", "Senior Engineer", "Manager", "Director"):
                Designation.all_tenants.create(tenant=tenant, company=company, name=name)
        return company

    @staticmethod
    def _pan(i: int) -> str:
        """Unique, well-formed PAN for the i-th employee (repeat runs never collide)."""
        up = string.ascii_uppercase
        return f"{up[i % 26]}{up[i // 26 % 26]}{up[i // 676 % 26]}PL{i % 10000:04d}Z"

    def _employees(self, company: Any, n: int) -> str:
        from apps.employees import services as employees
        from apps.employees.models import Employee
        from apps.org.models import Branch, Department, Designation
        from apps.payroll import services as payroll
        from apps.payroll.models import SalaryStructure

        have = Employee.objects.filter(company=company).count()
        if have >= n:
            return f"{have} already there"
        payroll.ensure_setup(company)
        structure = SalaryStructure.objects.get(company=company, name="Standard")
        branches = list(Branch.objects.filter(company=company))
        departments = list(Department.objects.filter(company=company))
        designations = list(Designation.objects.filter(company=company))
        managers: list[Any] = list(
            Employee.objects.filter(company=company, reporting_manager__isnull=True)[:50]
        )
        r = random.Random(self.rng.random() + have)  # noqa: S311 (test data)
        for i in range(have, n):
            with transaction.atomic():
                pan = self._pan(i) if r.random() < 0.8 else ""
                e = employees.create_employee(
                    company,
                    {
                        "first_name": r.choice(FIRST),
                        "last_name": r.choice(LAST),
                        "gender": r.choice(["female", "male"]),
                        "date_of_birth": dt.date(r.randint(1970, 2002), r.randint(1, 12), 15),
                        "date_of_joining": dt.date(2025, 4, 1)
                        + dt.timedelta(days=r.randint(0, 300)),
                        "work_email": f"lt{i:05d}@loadtest.example",
                        "branch": r.choice(branches),
                        "department": r.choice(departments),
                        "designation": r.choice(designations),
                        "reporting_manager": r.choice(managers) if managers and i >= 50 else None,
                        "pan": pan,
                        "tax_regime": r.choice(["new", "new", "old"]),
                    },
                    send_invite=False,
                )
                if i < 50:
                    managers.append(e)
                # a spread from below the ESI ceiling to well above the PF ceiling
                ctc = Decimal(r.choice([180000, 240000, 360000, 600000, 900000, 1500000, 3000000]))
                payroll.assign_salary(e, structure, ctc, e.date_of_joining, "join")
                employees.save_bank_account(
                    e,
                    {
                        "account_number": f"9{e.pk:011d}",
                        "ifsc": "HDFC0001234",
                        "is_primary": True,
                    },
                )
            if (i + 1) % 500 == 0:
                self.stdout.write(f"    {i + 1} employees")
        return f"{n - have} created"

    def _attendance(self, company: Any, year: int, month: int) -> str:
        from apps.attendance import services as attendance
        from apps.attendance.models import AttendancePeriod, AttendanceSummary

        period = AttendancePeriod.objects.filter(
            company=company, period_start=dt.date(year, month, 1)
        ).first()
        if period is None or not period.is_locked:
            period = attendance.lock_period(company, year, month, force=True)
        days = (period.period_end - period.period_start).days + 1
        AttendanceSummary.objects.filter(period=period).update(
            paid_days=Decimal(days), lop_days=Decimal("0")
        )
        ids = list(AttendanceSummary.objects.filter(period=period).values_list("pk", flat=True))
        from apps.employees.models import Employee

        staff = Employee.objects.filter(company=company).count()
        if len(ids) < staff:
            raise CommandError(
                f"{year}-{month:02d} was locked before {staff - len(ids)} employees were added; "
                "locked attendance is never edited, so choose another --month."
            )
        lop = self.rng.sample(ids, k=len(ids) // 20)  # 5% with two days' loss of pay
        AttendanceSummary.objects.filter(pk__in=lop).update(
            paid_days=Decimal(days - 2), lop_days=Decimal("2")
        )
        return f"{len(ids)} summaries"

    def _process(self, company: Any, year: int, month: int) -> Any:
        from apps.payroll import services as payroll
        from apps.payroll.models import PayrollRun

        run = PayrollRun.objects.filter(
            company=company, period_start=dt.date(year, month, 1), run_type="regular"
        ).first()
        if run is not None and run.status in (PayrollRun.Status.LOCKED, PayrollRun.Status.PAID):
            raise CommandError(f"{year}-{month:02d} is locked here; choose another --month.")
        run = run or payroll.create_run(company, year, month)
        run = payroll.process_run(run)
        if run.status != PayrollRun.Status.PROCESSED:
            raise CommandError(f"Run failed: {run.error}")
        return run

    def _payslips(self, run: Any) -> str:
        """Render every payslip (the expensive part). Files are only stored for locked runs,
        and this command leaves the run unlocked so it can be repeated."""
        from django.conf import settings

        from apps.payroll import outputs

        count = 0
        for pe in run.employees.select_related("run__company", "bank_account").prefetch_related(
            "lines"
        ):
            outputs.render_payslip(pe)
            count += 1
        return f"{count} rendered ({getattr(settings, 'PDF_BACKEND', 'weasyprint')})"

    def _payroll_admin(self, company: Any) -> Any:
        from apps.core.models import Role, RoleAssignment, User

        user = User.objects.filter(email="payroll@loadtest.example").first()
        if user is None:
            user = User.objects.create_user(
                "payroll@loadtest.example", None, tenant=company.tenant, full_name="Load test"
            )
            RoleAssignment.objects.create(
                tenant_id=company.tenant_id,
                user=user,
                role=Role.objects.get(code="payroll_admin", tenant=None),
                company=company,
                scope="company",
            )
        return user

    def _report(self, company: Any, year: int, month: int) -> str:
        from apps.core.rbac import effective_permissions
        from apps.reports import services as reports

        user = self._payroll_admin(company)
        out = reports.run(
            "salary_register",
            company,
            user.pk,
            effective_permissions(user.pk, company.pk),
            {"month": f"{year}-{month:02d}", "runs": "all"},
        )
        return f"{len(out.rows)} rows, {len(out.columns)} columns"

    def _export(self, company: Any, year: int, month: int) -> str:
        from apps.core.rbac import effective_permissions
        from apps.reports import formats
        from apps.reports import services as reports

        user = self._payroll_admin(company)
        out = reports.run(
            "salary_register",
            company,
            user.pk,
            effective_permissions(user.pk, company.pk),
            {"month": f"{year}-{month:02d}", "runs": "all"},
        )
        content = formats.to_xlsx(out, company.legal_name, "")
        return f"{len(content) // 1024} KB"

    def _dashboard(self, company: Any) -> str:
        from django.utils import timezone

        from apps.reports import dashboards

        data = dashboards.payroll(company, timezone.localdate())
        return f"{len(data['trend'])} locked months"

    def _summary(self, run: Any) -> None:
        self.stdout.write("")
        self.stdout.write(f"Employees processed: {run.processed_employees}")
        for label, seconds, detail in self.timings:
            self.stdout.write(f"  {label:32s} {seconds:8.1f}s  {detail}")
        process = next(s for label, s, _ in self.timings if label == "process payroll run")
        rate = run.processed_employees / process if process else 0
        verdict = "PASS" if process < TARGET_SECONDS else "FAIL"
        self.stdout.write(
            f"Payroll run: {process:.1f}s for {run.processed_employees} employees "
            f"({rate:.0f}/s) — target under {TARGET_SECONDS}s: {verdict}"
        )
