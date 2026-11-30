"""Demo data: one organisation, 2 companies, 3 branches (one in Odisha), 6 departments,
~150 employees with a reporting tree, and a login for every role.

Grows each phase (attendance, leave, salaries, loans ... are added by later phases).
Idempotent: if the demo organisation exists, it only prints the logins.
"""

from __future__ import annotations

import datetime as dt
import random
import string
from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.core import context
from apps.core.models import Role, RoleAssignment, Tenant, User

DEMO_SLUG = "kalinga-group-demo"
PASSWORD = "Demo@Pass2026"  # noqa: S105 - documented demo credential, never used in production

MALE = [
    "Aarav",
    "Rohan",
    "Subham",
    "Debasish",
    "Sourav",
    "Arjun",
    "Karthik",
    "Vikram",
    "Rahul",
    "Siddharth",
    "Abhishek",
    "Manoj",
    "Pradeep",
    "Satyajit",
    "Bikash",
    "Ramesh",
    "Suresh",
    "Anil",
    "Amit",
    "Rajesh",
    "Nikhil",
    "Pranav",
    "Harish",
    "Gaurav",
    "Tapan",
    "Chinmay",
]
FEMALE = [
    "Ananya",
    "Priyanka",
    "Sneha",
    "Ipsita",
    "Lipika",
    "Swati",
    "Kavya",
    "Divya",
    "Pooja",
    "Neha",
    "Shreya",
    "Madhusmita",
    "Sasmita",
    "Lakshmi",
    "Meera",
    "Aishwarya",
    "Ritika",
    "Sunita",
    "Deepa",
    "Anjali",
    "Bhavna",
    "Rashmi",
    "Smruti",
    "Nandini",
]
SURNAMES = [
    "Mohanty",
    "Das",
    "Patnaik",
    "Mishra",
    "Sahoo",
    "Panda",
    "Nayak",
    "Behera",
    "Rout",
    "Sharma",
    "Verma",
    "Kulkarni",
    "Deshpande",
    "Patil",
    "Joshi",
    "Iyer",
    "Reddy",
    "Rao",
    "Gowda",
    "Hegde",
    "Menon",
    "Nair",
    "Banerjee",
    "Chatterjee",
    "Singh",
    "Gupta",
    "Mehta",
]

COMPANIES: list[dict[str, Any]] = [
    {
        "legal_name": "Kalinga Tech Solutions Private Limited",
        "short_name": "Kalinga Tech",
        "prefix": "KTS",
        "domain": "kalingatech.demo",
        "state": "OD",
        "tan": "BBNK01234E",
        "pf": "ORBBS0012345000",
        "esi": "44000123450001001",
        "branches": [("Bhubaneswar HQ", "BBS", "OD", "Bhubaneswar"), ("Pune", "PUN", "MH", "Pune")],
        "departments": [
            ("Engineering", "ENG"),
            ("Human Resources", "HR"),
            ("Finance", "FIN"),
            ("Sales", "SAL"),
        ],
        "employees": 110,
    },
    {
        "legal_name": "Utkal Precision Manufacturing Limited",
        "short_name": "Utkal Precision",
        "prefix": "UPM",
        "domain": "utkalprecision.demo",
        "state": "KA",
        "tan": "BLRU05678F",
        "pf": "KNBNG0067890000",
        "esi": "53000678900001099",
        "branches": [("Bengaluru Plant", "BLR", "KA", "Bengaluru")],
        "departments": [("Production", "PRD"), ("Quality", "QA")],
        "employees": 40,
    },
]

DESIGNATIONS = {
    "ENG": ["Engineering Manager", "Senior Software Engineer", "Software Engineer", "QA Engineer"],
    "HR": ["HR Manager", "HR Executive", "Recruiter"],
    "FIN": ["Finance Manager", "Payroll Specialist", "Accountant"],
    "SAL": ["Sales Manager", "Account Executive", "Sales Associate"],
    "PRD": ["Plant Manager", "Production Supervisor", "Machine Operator", "Technician"],
    "QA": ["Quality Manager", "Quality Inspector", "Lab Technician"],
}
GRADES = [
    ("G1", "Associate", 1),
    ("G2", "Senior", 2),
    ("G3", "Lead", 3),
    ("G4", "Manager", 4),
    ("G5", "Head", 5),
]


class Command(BaseCommand):
    help = "Create demo organisation, companies, employees and role logins."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--seed", type=int, default=2026)
        parser.add_argument(
            "--open-last-month",
            action="store_true",
            help="Leave the last completed month unlocked and without payroll (end-to-end tests).",
        )

    def handle(self, *args: Any, **opts: Any) -> None:
        context.set_tenant(context.UNSET)
        self.rng = random.Random(opts["seed"])
        self.open_months = 1 if opts["open_last_month"] else 0
        if Tenant.objects.filter(slug=DEMO_SLUG).exists():
            self.stdout.write(self.style.WARNING("Demo organisation already exists."))
        else:
            with transaction.atomic():
                self._seed()
            self.stdout.write(self.style.SUCCESS("Demo data created."))
        self._seed_phase2()
        self._print_logins()

    def _seed_phase2(self) -> None:
        """Time & leave data (Phase 2). Skipped per company once present, so the command
        also upgrades an organisation seeded by an earlier phase."""
        from apps.attendance import demo
        from apps.org.models import Company

        start = (timezone.localdate().replace(day=1) - dt.timedelta(days=62)).replace(day=1)
        for company in Company.all_tenants.filter(tenant__slug=DEMO_SLUG).order_by("id"):
            with transaction.atomic(), context.tenant_context(company.tenant_id, company.pk):
                stats = demo.seed_company(company, self.rng, start, self.open_months)
            if stats:
                self.stdout.write(f"  {company}: attendance from {start:%d-%m-%Y}, {stats}")
        self._seed_phase3()

    def _seed_phase3(self) -> None:
        """Salaries, loans, claims and payroll runs for the locked months (Phase 3)."""
        from apps.org.models import Company
        from apps.payroll import demo

        for company in Company.all_tenants.filter(tenant__slug=DEMO_SLUG).order_by("id"):
            with transaction.atomic(), context.tenant_context(company.tenant_id, company.pk):
                stats = demo.seed_company(company, self.rng)
            if stats:
                self.stdout.write(f"  {company}: payroll {stats}")
        self._seed_phase5()

    def _seed_phase5(self) -> None:
        """Compliance settings and filings for the demo payroll months (Phase 5)."""
        from apps.compliance import demo
        from apps.compliance.models import Filing
        from apps.org.models import Company

        for company in Company.all_tenants.filter(tenant__slug=DEMO_SLUG).order_by("id"):
            with transaction.atomic(), context.tenant_context(company.tenant_id, company.pk):
                if Filing.objects.filter(company=company).exists():
                    continue
                stats = demo.seed_company(company, "A. Mishra (demo signatory)")
            self.stdout.write(f"  {company}: compliance {stats}")
        self._seed_phase6()

    def _seed_phase6(self) -> None:
        """Letters, recruitment, onboarding, a transfer and exits (Phase 6)."""
        from apps.org.models import Company
        from apps.recruitment import demo
        from apps.recruitment.models import JobOpening

        for company in Company.all_tenants.filter(tenant__slug=DEMO_SLUG).order_by("id"):
            with transaction.atomic(), context.tenant_context(company.tenant_id, company.pk):
                if JobOpening.objects.filter(company=company).exists():
                    continue
                stats = demo.seed_company(company, self.rng)
                stats.update(demo.seed_lifecycle(company, self.rng))
            self.stdout.write(f"  {company}: lifecycle {stats}")
        self._seed_phase7()
        self._seed_phase8()

    def _seed_phase7(self) -> None:
        """Assets, policies, helpdesk, training, travel and an appraisal cycle (Phase 7)."""
        from apps.org.models import Company
        from apps.policies import demo
        from apps.policies.models import Policy

        for company in Company.all_tenants.filter(tenant__slug=DEMO_SLUG).order_by("id"):
            with transaction.atomic(), context.tenant_context(company.tenant_id, company.pk):
                if Policy.objects.filter(company=company).exists():
                    continue
                stats = demo.seed_company(company, self.rng)
            self.stdout.write(f"  {company}: engagement {stats}")

    def _seed_phase8(self) -> None:
        """Announcements and a shared saved report (Phase 8)."""
        import datetime as dt

        from django.utils import timezone

        from apps.core.models import RoleAssignment
        from apps.org.models import Company
        from apps.policies import services as policies
        from apps.policies.models import Announcement
        from apps.reports.models import SavedReport

        today = timezone.localdate()
        for company in Company.all_tenants.filter(tenant__slug=DEMO_SLUG).order_by("id"):
            with transaction.atomic(), context.tenant_context(company.tenant_id, company.pk):
                if Announcement.objects.filter(company=company).exists():
                    continue
                hr = (
                    RoleAssignment.objects.filter(company=company, role__code="hr_manager")
                    .select_related("user")
                    .first()
                )
                user = hr.user if hr else None
                for title, body, pinned in (
                    (
                        "Diwali holiday schedule",
                        "Offices are closed on the festival days listed in the holiday calendar. "
                        "Plan your leave early.",
                        True,
                    ),
                    (
                        "Declare your investments",
                        "Submit investment proofs in My tax before the deadline so your TDS is "
                        "not over-deducted.",
                        False,
                    ),
                ):
                    policies.save_announcement(
                        company,
                        {
                            "title": title,
                            "body": body,
                            "is_pinned": pinned,
                            "published_on": today - dt.timedelta(days=3),
                            "expires_on": today + dt.timedelta(days=30),
                        },
                        user,
                    )
                if user is not None:
                    SavedReport.objects.create(
                        tenant_id=company.tenant_id,
                        company=company,
                        name="Headcount by branch",
                        report_code="headcount",
                        filters={"group_by": "branch"},
                        owner=user,
                        is_shared=True,
                    )
            self.stdout.write(f"  {company}: announcements and a saved report")

    # ------------------------------------------------------------------------ helpers
    def _pan(self) -> str:
        r = self.rng
        letters = "".join(r.choices(string.ascii_uppercase, k=3))
        return f"{letters}P{r.choice(string.ascii_uppercase)}{r.randint(1000, 9999)}{r.choice(string.ascii_uppercase)}"

    def _user(self, email: str, name: str, tenant: Tenant | None, **extra: Any) -> User:
        user = User.objects.create_user(email, PASSWORD, tenant=tenant, full_name=name, **extra)
        return user

    def _grant(self, user: User, role: str, company: Any, scope: str = "company") -> None:
        RoleAssignment.all_tenants.get_or_create(
            tenant_id=company.tenant_id,
            user=user,
            role=Role.objects.get(code=role, tenant=None),
            company=company,
            scope=scope,
        )

    # ------------------------------------------------------------------------ seed
    def _seed(self) -> None:
        from apps.employees import services
        from apps.org.models import Branch, Company, CostCentre, Department, Designation, Grade

        r = self.rng
        if not User.objects.filter(email="superadmin@payrolls.demo").exists():
            User.objects.create_superuser(
                "superadmin@payrolls.demo", PASSWORD, full_name="Platform Admin"
            )
        tenant = Tenant.objects.create(name="Kalinga Group (Demo)", slug=DEMO_SLUG)
        self.logins: list[tuple[str, str, str]] = []
        used_emails: set[str] = set()

        for spec in COMPANIES:
            company = Company.all_tenants.create(
                tenant=tenant,
                legal_name=spec["legal_name"],
                short_name=spec["short_name"],
                employee_code_prefix=spec["prefix"],
                state_id=spec["state"],
                tan=spec["tan"],
                pan=self._pan(),
                pf_establishment_code=spec["pf"],
                esi_employer_code=spec["esi"],
            )
            branches = [
                Branch.objects.create(
                    tenant=tenant, company=company, name=n, code=c, state_id=s, city=city
                )
                for n, c, s, city in spec["branches"]
            ]
            depts = {
                code: Department.objects.create(tenant=tenant, company=company, name=n, code=code)
                for n, code in spec["departments"]
            }
            grades = [
                Grade.objects.create(tenant=tenant, company=company, code=c, name=n, level=lv)
                for c, n, lv in GRADES
            ]
            for code, dept in depts.items():
                CostCentre.objects.create(
                    tenant=tenant, company=company, code=f"CC-{code}", name=dept.name
                )
            designations = {
                name: Designation.objects.create(tenant=tenant, company=company, name=name)
                for code in depts
                for name in DESIGNATIONS[code]
            }
            cost_centres = {c.code: c for c in CostCentre.objects.filter(company=company)}

            def make(
                dept_code: str, designation: str, grade: int, manager: Any, branch: Any
            ) -> Any:
                female = r.random() < 0.45
                first = r.choice(FEMALE if female else MALE)
                last = r.choice(SURNAMES)
                email = f"{first}.{last}".lower()
                n = 1
                while f"{email}@{spec['domain']}" in used_emails:
                    n += 1
                    email = f"{first}.{last}{n}".lower()
                email = f"{email}@{spec['domain']}"
                used_emails.add(email)
                doj = dt.date(2026, 4, 1) - dt.timedelta(days=r.randint(30, 3650))
                return services.create_employee(
                    company,
                    {
                        "first_name": first,
                        "last_name": last,
                        "gender": "female" if female else "male",
                        "date_of_birth": dt.date(
                            r.randint(1972, 2002), r.randint(1, 12), r.randint(1, 28)
                        ),
                        "date_of_joining": doj,
                        "work_email": email,
                        "mobile": f"9{r.randint(100000000, 999999999)}",
                        "branch": branch,
                        "department": depts[dept_code],
                        "designation": designations[designation],
                        "grade": grades[grade],
                        "cost_centre": cost_centres[f"CC-{dept_code}"],
                        "reporting_manager": manager,
                        "pan": self._pan(),
                        "uan": f"10{r.randint(1000000000, 9999999999)}",
                        "aadhaar_last4": f"{r.randint(0, 9999):04d}",
                        "tax_regime": "old" if r.random() < 0.3 else "new",
                        "status": "probation" if doj > dt.date(2025, 12, 1) else "active",
                    },
                    login_email=email,
                    send_invite=False,
                )

            total = spec["employees"]
            dept_codes = list(depts)
            head = make(dept_codes[0], DESIGNATIONS[dept_codes[0]][0], 4, None, branches[0])
            everyone = [head]
            managers: dict[str, Any] = {}
            for code in dept_codes:
                mgr = make(code, DESIGNATIONS[code][0], 3, head, branches[0])
                managers[code] = mgr
                everyone.append(mgr)
            while len(everyone) < total:
                code = r.choice(dept_codes)
                pool = DESIGNATIONS[code][1:]
                leads = [
                    e
                    for e in everyone
                    if e.department_id == depts[code].pk and e.grade_id == grades[2].pk
                ]
                manager = (
                    r.choice([managers[code], *leads])
                    if leads and r.random() < 0.6
                    else managers[code]
                )
                grade = r.choice([0, 0, 1, 1, 2])
                everyone.append(make(code, r.choice(pool), grade, manager, r.choice(branches)))
            for emp in everyone:
                services.save_bank_account(
                    emp,
                    {
                        "account_number": str(r.randint(10**11, 10**12 - 1)),
                        "ifsc": r.choice(
                            ["SBIN0001234", "HDFC0000456", "ICIC0000789", "UTIB0000321"]
                        ),
                        "bank_name": "Demo Bank",
                        "account_holder_name": emp.full_name,
                        "is_primary": True,
                    },
                )
            # Give every employee login the demo password (one hash computation).
            pw_holder = User(email="x@x")
            pw_holder.set_password(PASSWORD)
            User.objects.filter(employee__company=company).update(password=pw_holder.password)

            # Role logins
            prefix = spec["prefix"].lower()
            admin = self._user(f"admin@{spec['domain']}", f"{spec['short_name']} Admin", tenant)
            self._grant(admin, "company_admin", company)
            self.logins.append(("Company Admin", admin.email, spec["short_name"]))
            hr = next(
                (e for e in everyone if e.department.code in ("HR", "PRD") and e != head),
                everyone[1],
            )
            self._grant(hr.user, "hr_manager", company)
            self.logins.append(("HR Manager", hr.user.email, spec["short_name"]))
            if prefix == "kts":
                payroll = next(e for e in everyone if e.designation.name == "Payroll Specialist")
                self._grant(payroll.user, "payroll_admin", company)
                self.logins.append(("Payroll Admin", payroll.user.email, spec["short_name"]))
                fin = managers["FIN"]
                self._grant(fin.user, "finance", company)
                self.logins.append(("Finance", fin.user.email, spec["short_name"]))
                self.logins.append(
                    ("Reporting Manager", managers["ENG"].user.email, spec["short_name"])
                )
                plain = next(
                    e
                    for e in everyone
                    if not e.direct_reports.exists() and e.department.code == "ENG"
                )
                self.logins.append(("Employee", plain.user.email, spec["short_name"]))
                rec = next((e for e in everyone if e.designation.name == "Recruiter"), None)
                if rec:
                    self._grant(rec.user, "recruiter", company)
                    self.logins.append(("Recruiter", rec.user.email, spec["short_name"]))

    def _print_logins(self) -> None:
        self.stdout.write("")
        self.stdout.write(f"Demo password for every login: {PASSWORD}")
        self.stdout.write(f"  {'Super Admin (platform)':<24} superadmin@payrolls.demo")
        logins = getattr(self, "logins", None)
        if logins is None:
            logins = []
            for ra in (
                RoleAssignment.all_tenants.filter(tenant__slug=DEMO_SLUG, scope="company")
                .select_related("role", "user", "company")
                .order_by("company_id", "role_id")
            ):
                logins.append((ra.role.name, ra.user.email, str(ra.company)))
            team = (
                RoleAssignment.all_tenants.filter(
                    tenant__slug=DEMO_SLUG, role__code="reporting_manager"
                )
                .select_related("user", "company")
                .first()
            )
            if team:
                logins.append(("Reporting Manager", team.user.email, str(team.company)))
        for role, email, company in logins:
            self.stdout.write(f"  {role:<24} {email:<45} {company}")
        self.stdout.write("Every employee can also sign in to ESS with their work email.")
