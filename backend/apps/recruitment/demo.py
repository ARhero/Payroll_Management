"""Phase 6 demo data: letters, recruitment pipeline, a joiner in onboarding, a transfer awaiting
approval, a resignation awaiting approval and an approved exit with a draft settlement."""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal
from typing import Any

from django.core.files.base import ContentFile
from django.utils import timezone

from apps.core import workflows
from apps.core.models import ApprovalRequest, RoleAssignment, User
from apps.employees import services as employees
from apps.employees.models import Employee
from apps.exit import services as exits
from apps.letters import services as letters
from apps.onboarding import services as onboarding
from apps.org.models import Branch, Company, Department, Designation
from apps.payroll.models import SalaryStructure

from . import services
from .models import Candidate, JobOpening, Stage

FIRST = [
    "Aarav",
    "Ishita",
    "Kabir",
    "Meera",
    "Rohan",
    "Sana",
    "Tanvi",
    "Vikram",
    "Neha",
    "Arjun",
    "Pooja",
    "Siddhant",
    "Ritika",
    "Aditya",
    "Kavya",
    "Nikhil",
]
LAST = ["Mohapatra", "Kulkarni", "Reddy", "Iyer", "Banerjee", "Nair", "Patnaik", "Deshmukh"]
ROUNDS = ["HR screening", "Technical", "Manager round"]


def _user_with_role(company: Company, code: str) -> User | None:
    ra = (
        RoleAssignment.objects.filter(company=company, role__code=code)
        .select_related("user")
        .first()
    )
    return ra.user if ra else None


def _approve_all(obj: Any, module: str) -> None:
    """Act on every pending step as one of its approvers (demo only)."""
    for _ in range(4):
        req = ApprovalRequest.objects.filter(
            module=module, object_id=obj.pk, status="pending"
        ).first()
        if req is None:
            return
        approver = User.objects.filter(pk__in=req.current_approver_ids).first()
        if approver is None:
            return
        workflows.act(req, actor=approver, decision="approve", comment="Demo approval")


def seed_company(company: Company, rng: random.Random) -> dict[str, int]:
    letters.ensure_defaults(company)
    onboarding.ensure_default_template(company)
    exits.settings_for(company)
    hr = _user_with_role(company, "hr_manager")
    managers = list(
        Employee.objects.filter(
            company=company, direct_reports__isnull=False, user__isnull=False
        ).distinct()[:6]
    )
    interviewer_users = [m.user for m in managers if m.user]
    structure = SalaryStructure.objects.get(company=company, name="Standard")
    branches = list(Branch.objects.filter(company=company, is_active=True))
    titles = [
        ("Senior Backend Engineer", "Engineering"),
        ("Payroll Executive", "Finance"),
        ("Sales Manager", "Sales"),
    ]
    stats = {"openings": 0, "applications": 0, "joiners": 0}
    pdf = b"%PDF-1.4 demo resume"
    for t_index, (title, dept_name) in enumerate(titles):
        dept = (
            Department.objects.filter(company=company, name__icontains=dept_name.split()[0]).first()
            or Department.objects.filter(company=company).first()
        )
        desig = Designation.objects.filter(company=company).order_by("?").first()
        if dept is None or desig is None:
            continue
        opening = JobOpening.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            title=title,
            department=dept,
            designation=desig,
            branch=branches[t_index % len(branches)],
            positions=2 if t_index == 0 else 1,
            description=f"We are hiring a {title.lower()} to join our {dept.name} team.",
            requirements="Relevant experience, good communication, ownership.",
            experience_min=2 + t_index,
            experience_max=6 + t_index,
            ctc_min=Decimal(600000 + 200000 * t_index),
            ctc_max=Decimal(1200000 + 300000 * t_index),
            hiring_manager=managers[t_index % len(managers)] if managers else None,
        )
        services.set_opening_status(opening, JobOpening.Status.OPEN)
        stats["openings"] += 1
        stages = [
            Stage.APPLIED,
            Stage.APPLIED,
            Stage.SCREENING,
            Stage.INTERVIEW,
            Stage.INTERVIEW,
            Stage.REJECTED,
        ]
        for c_index, stage in enumerate(stages):
            first = FIRST[(t_index * 6 + c_index) % len(FIRST)]
            last = rng.choice(LAST)
            app = services.add_application(
                opening,
                {
                    "first_name": first,
                    "last_name": last,
                    "email": f"{first.lower()}.{last.lower()}{t_index}{c_index}@example.com",
                    "phone": f"98{rng.randrange(10000000, 99999999)}",
                    "current_company": rng.choice(["Infotech", "TCS", "Wipro", "Startup Co"]),
                    "experience_years": Decimal(rng.randrange(2, 10)),
                    "notice_period_days": rng.choice([30, 60, 90]),
                },
                resume=ContentFile(pdf, name="resume.pdf"),
                source=rng.choice(
                    [
                        Candidate.Source.CAREERS,
                        Candidate.Source.REFERRAL,
                        Candidate.Source.JOB_BOARD,
                    ]
                ),
                consent=True,
            )
            stats["applications"] += 1
            if stage == Stage.REJECTED:
                services.move(app, Stage.REJECTED, reason="Not enough backend experience")
            elif stage == Stage.SCREENING:
                services.move(app, Stage.SCREENING)
            elif stage == Stage.INTERVIEW and interviewer_users:
                when = timezone.now() + dt.timedelta(
                    days=rng.randrange(-5, 6), hours=rng.randrange(1, 6)
                )
                iv = services.schedule_interview(
                    app,
                    {
                        "round_name": rng.choice(ROUNDS),
                        "scheduled_at": when,
                        "mode": "video",
                        "location": "https://meet.example.com/demo",
                    },
                    [rng.choice(interviewer_users)],
                )
                if when < timezone.now():
                    user = iv.interviewers.first()
                    services.submit_feedback(
                        iv,
                        user,
                        rng.randrange(3, 6),
                        rng.choice(["yes", "strong_yes", "no"]),
                        "Demo feedback",
                    )
        # first opening: one offer accepted and converted (a joiner), one offer sent
        if t_index == 0:
            for k, (first, last, accept) in enumerate(
                [("Sneha", "Pradhan", True), ("Harsh", "Vora", False)]
            ):
                app = services.add_application(
                    opening,
                    {
                        "first_name": first,
                        "last_name": last,
                        "email": f"{first.lower()}.{last.lower()}@example.com",
                        "experience_years": Decimal("5"),
                    },
                    resume=ContentFile(pdf, name="resume.pdf"),
                    source=Candidate.Source.REFERRAL,
                    consent=True,
                )
                offer = services.create_offer(
                    app,
                    {
                        "designation": opening.designation,
                        "department": opening.department,
                        "branch": opening.branch,
                        "reporting_manager": opening.hiring_manager,
                        "joining_date": timezone.localdate() + dt.timedelta(days=3 + 10 * k),
                        "annual_ctc": Decimal(1100000 + 100000 * k),
                        "structure": structure,
                        "valid_until": timezone.localdate() + dt.timedelta(days=14),
                    },
                )
                services.send_offer(offer, hr)
                if accept:
                    services.respond(offer, True)
                    joiner = services.convert(offer, {"gender": "female", "work_email": ""}, hr)
                    for task in joiner.onboarding_tasks.order_by("due_date")[:3]:
                        onboarding.update_task(task, hr, "done")
                    stats["joiners"] += 1
                stats["applications"] += 1
    return stats


def seed_lifecycle(company: Company, rng: random.Random) -> dict[str, int]:
    """A transfer awaiting approval, a resignation awaiting approval, an approved exit with a
    computed settlement (last day in the latest locked payroll month)."""
    from apps.payroll.models import PayrollRun

    admin = _user_with_role(company, "company_admin")
    staff = list(
        Employee.objects.filter(
            company=company, user__isnull=False, status="active", reporting_manager__isnull=False
        ).order_by("employee_code")
    )
    branches = list(Branch.objects.filter(company=company, is_active=True))
    out = {"transfers": 0, "exits": 0}
    if admin and len(branches) > 1 and staff:
        mover = staff[-1]
        target = next(b for b in branches if b.pk != mover.branch_id)
        employees.request_transfer(
            mover,
            {
                "to_branch": target,
                "to_department": None,
                "to_designation": None,
                "to_manager": None,
                "effective_from": timezone.localdate() + dt.timedelta(days=15),
                "reason": "Client project at the new site",
            },
            admin,
        )
        out["transfers"] += 1
    if len(staff) > 3:
        resigner = staff[-2]
        exits.submit(resigner, {"reason": "Relocating to another city"}, resigner.user)
        out["exits"] += 1
        last_month = (
            PayrollRun.objects.filter(
                company=company, run_type="regular", status__in=("locked", "paid")
            )
            .order_by("-period_start")
            .values_list("period_start", flat=True)
            .first()
        )
        if last_month:
            leaver = staff[-3]
            lwd = (last_month + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
            req = exits.submit(
                leaver,
                {
                    "resignation_date": lwd - dt.timedelta(days=24),
                    "requested_last_day": lwd,
                    "reason": "Higher studies",
                },
                leaver.user,
            )
            _approve_all(req, "exit")
            req.refresh_from_db()
            if req.status == "approved":
                for i, item in enumerate(req.clearances.all()):
                    if i < 3:
                        exits.clear(item, admin, "cleared", Decimal("0"), "")
                exits.compute_settlement(req)
            out["exits"] += 1
    return out
