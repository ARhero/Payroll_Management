"""Phase 7 demo data: assets, policies, helpdesk, training, travel and an appraisal cycle."""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal
from typing import Any

from django.core.files.base import ContentFile
from django.utils import timezone

from apps.assets import services as assets
from apps.assets.models import Asset, AssetCategory
from apps.core import workflows
from apps.core.models import ApprovalRequest, RoleAssignment, User
from apps.employees.models import Employee
from apps.helpdesk import services as helpdesk
from apps.helpdesk.models import Category as TicketCategory
from apps.org.models import Company
from apps.performance import services as performance
from apps.training import services as training
from apps.training.models import Program, Session
from apps.travel import services as travel

from . import services as policies

POLICIES = [
    (
        "Code of conduct",
        "Conduct",
        "Treat colleagues with respect; avoid conflicts of interest; report concerns.",
    ),
    ("Leave policy", "Time off", "Leave types, accrual and how to apply."),
    (
        "Prevention of sexual harassment (POSH)",
        "Conduct",
        "Our commitment and the Internal Committee process.",
    ),
    (
        "Travel and expenses",
        "Finance",
        "How to request travel and claim expenses, with per-day limits.",
    ),
]
TICKETS = [
    ("Payroll and payslips", "Payslip shows wrong bank account", "high"),
    ("Tax and declarations", "How do I declare HRA without rent receipts?", "medium"),
    ("Leave and attendance", "Missed punch on 12th not regularised", "medium"),
    ("IT and access", "VPN access for remote work", "low"),
    ("Policies and benefits", "Is the gym membership reimbursable?", "low"),
    ("Payroll and payslips", "Arrears for September revision", "urgent"),
]


def _user(company: Company, role: str) -> User | None:
    ra = (
        RoleAssignment.objects.filter(company=company, role__code=role)
        .select_related("user")
        .first()
    )
    return ra.user if ra else None


def _approve(obj: Any, module: str) -> None:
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
    hr = _user(company, "hr_manager")
    staff = list(
        Employee.objects.filter(
            company=company, user__isnull=False, status__in=("active", "probation")
        )
        .select_related("reporting_manager")
        .order_by("employee_code")
    )
    stats: dict[str, int] = {}
    pdf = b"%PDF-1.4 demo"

    # assets
    assets.ensure_categories(company)
    cats = {c.code: c for c in AssetCategory.objects.filter(company=company)}
    issued = 0
    for i, emp in enumerate(staff[:40]):
        laptop = Asset.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            category=cats["LAPTOP"],
            asset_tag=f"{company.employee_code_prefix}-LT-{i + 1:03d}",
            name=rng.choice(["ThinkPad T14", "Latitude 5440", "MacBook Air"]),
            serial_no=f"SN{rng.randrange(10**7, 10**8)}",
            cost=Decimal(rng.randrange(55000, 120000, 500)),
            purchase_date=emp.date_of_joining,
            branch=emp.branch,
        )
        assets.issue(
            laptop,
            emp,
            issued_on=max(emp.date_of_joining, timezone.localdate() - dt.timedelta(days=400)),
            user=hr,
        )
        issued += 1
    for j in range(6):
        Asset.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            category=cats["MONITOR"],
            asset_tag=f"{company.employee_code_prefix}-MN-{j + 1:03d}",
            name="24-inch monitor",
        )
    stats["assets_issued"] = issued

    # policies
    for title, category, summary in POLICIES:
        p = policies.ensure_policy(company, title, category)
        v = policies.publish(
            p,
            summary=summary,
            file=ContentFile(pdf, name="policy.pdf"),
            effective_from=timezone.localdate() - dt.timedelta(days=30),
            user=hr,
        )
        for emp in rng.sample(staff, k=int(len(staff) * 0.6)):
            policies.acknowledge(v, emp, None)
    stats["policies"] = len(POLICIES)

    # helpdesk
    helpdesk.ensure_categories(company)
    cats_hd = {c.name: c for c in TicketCategory.objects.filter(company=company)}
    for name in cats_hd:
        if name.startswith("Payroll") or name.startswith("Tax"):
            cats_hd[name].default_assignee = _user(company, "payroll_admin")
            cats_hd[name].save()
    tickets = 0
    for i, (cat, subject, priority) in enumerate(TICKETS):
        emp = staff[10 + i]
        t = helpdesk.raise_ticket(
            emp,
            emp.user,
            category=cats_hd[cat],
            subject=subject,
            description=f"{subject}. Please help.",
            priority=priority,
        )
        if hr and i % 3 != 2:
            helpdesk.add_comment(
                t, hr, "Thanks, we are looking into it.", internal=False, staff=True
            )
        if hr and i in (0, 3):
            helpdesk.set_status(t, "resolved", hr)
        if hr and i == 3:
            helpdesk.confirm(t, 5, "Quick fix, thanks")
        tickets += 1
    stats["tickets"] = tickets

    # training
    programs = [
        Program.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            title="POSH awareness",
            is_mandatory=True,
            mode="online",
            duration_hours=Decimal("1.5"),
            self_enrol=False,
        ),
        Program.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            title="Effective feedback for managers",
            duration_hours=Decimal("3"),
        ),
        Program.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            title="Excel for finance",
            mode="classroom",
            duration_hours=Decimal("4"),
        ),
    ]
    now = timezone.now()
    past = Session.objects.create(
        tenant_id=company.tenant_id,
        company=company,
        program=programs[0],
        starts_at=now + dt.timedelta(hours=1),
        ends_at=now + dt.timedelta(hours=3),
        location="https://meet.example.com/posh",
        trainer="External trainer",
        capacity=60,
    )
    for emp in staff[:25]:
        training.enroll(past, emp, hr, nominated=True)
    Session.objects.filter(pk=past.pk).update(
        starts_at=now - dt.timedelta(days=7), ends_at=now - dt.timedelta(days=7, hours=-2)
    )
    past.refresh_from_db()
    training.mark_attendance(past, {e.pk for e in staff[:20]})
    for prog in programs[1:]:
        s = Session.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            program=prog,
            starts_at=now + dt.timedelta(days=rng.randrange(5, 20)),
            ends_at=now + dt.timedelta(days=20, hours=3),
            location="Training room 2",
            trainer="L&D team",
            capacity=15,
        )
        for emp in rng.sample(staff, 6):
            training.enroll(s, emp, None, nominated=False)
    stats["training_sessions"] = 3

    # travel: one pending, one approved with advance, one claim waiting for finance
    trips = 0
    for i, emp in enumerate(staff[30:33]):
        depart = timezone.localdate() + dt.timedelta(days=-12 + i * 8)
        trip = travel.request_trip(
            emp,
            {
                "purpose": rng.choice(["Client visit", "Plant audit", "Vendor meeting"]),
                "from_city": emp.branch.city or "Bhubaneswar",
                "to_city": rng.choice(["Mumbai", "Bengaluru", "Delhi"]),
                "depart_on": depart,
                "return_on": depart + dt.timedelta(days=2),
                "mode": "air",
                "estimated_cost": Decimal("18000"),
                "advance_requested": Decimal("6000"),
            },
            emp.user,
        )
        trips += 1
        if i == 2:
            continue
        _approve(trip, "travel")
        trip.refresh_from_db()
        travel.pay_advance(
            trip,
            Decimal("6000"),
            timezone.localdate() - dt.timedelta(days=14),
            f"NEFT{trip.pk:05d}",
        )
        if i == 0:
            exp = travel.expense_for(trip)
            for kind, amount in (
                ("fare", "8400"),
                ("hotel", "7000"),
                ("meals", "2100"),
                ("local", "900"),
            ):
                travel.add_line(
                    exp,
                    {
                        "kind": kind,
                        "spent_on": depart,
                        "amount": Decimal(amount),
                        "description": kind.title(),
                    },
                    ContentFile(pdf, name="bill.pdf") if kind != "local" else None,
                )
            travel.submit_expense(exp, emp.user)
            req = ApprovalRequest.objects.filter(
                module="travel_expense", object_id=exp.pk, status="pending"
            ).first()
            approver = User.objects.filter(pk__in=req.current_approver_ids).first() if req else None
            if req and approver:
                workflows.act(
                    req, actor=approver, decision="approve", comment="OK"
                )  # leaves it with finance
    stats["trips"] = trips

    # appraisal cycle in review
    cycle = performance.create_cycle(
        company,
        {
            "name": f"FY {timezone.localdate().year}-{(timezone.localdate().year + 1) % 100:02d} appraisal",
            "period_start": dt.date(timezone.localdate().year, 4, 1),
            "period_end": dt.date(timezone.localdate().year + 1, 3, 31),
            "normalize": True,
        },
    )
    cycle.distribution = {"5": "10", "4": "20", "3": "40", "2": "20", "1": "10"}
    cycle.increment_matrix = {"5": "15", "4": "10", "3": "7", "2": "3", "1": "0"}
    cycle.save()
    performance.launch(cycle)
    goals = [
        {"title": "Deliver the quarterly plan", "weightage": "50"},
        {"title": "Improve quality", "weightage": "30"},
        {"title": "Learning and growth", "weightage": "20"},
    ]
    done = 0
    for a in cycle.appraisals.select_related("employee").order_by("employee__employee_code")[:30]:
        performance.save_goals(a, goals, submit=True)
        if a.manager_id:
            performance.review_goals(a, True)
        done += 1
    performance.set_status(cycle, "review")
    for a in cycle.appraisals.filter(stage="self_review").order_by("employee__employee_code")[:12]:
        ids = list(a.goals.values_list("pk", flat=True))
        performance.self_review(
            a, {gid: rng.randrange(3, 6) for gid in ids}, {}, "Demo self review"
        )
    stats["appraisals_with_goals"] = done
    return stats
