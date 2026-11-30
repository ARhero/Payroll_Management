"""Appraisal cycle: launch, goals, self → manager → reviewer, calibration, increments into
salary revision (with increment letters)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core import audit
from apps.employees.models import Employee
from apps.org.models import Company

from . import engine as e
from .models import DEFAULT_SCALE, Appraisal, Cycle, Goal

ACTIVE = ("active", "probation", "notice")
Stage = Appraisal.Stage


def scale_max(cycle: Cycle) -> int:
    return max(int(k) for k in (cycle.rating_scale or DEFAULT_SCALE))


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ValidationError(message)


@transaction.atomic
def create_cycle(company: Company, data: dict[str, Any]) -> Cycle:
    if data["period_end"] <= data["period_start"]:
        raise ValidationError({"period_end": "Must be after the start."})
    cycle = Cycle.objects.create(
        tenant_id=company.tenant_id,
        company=company,
        rating_scale=data.pop("rating_scale", None) or DEFAULT_SCALE,
        **data,
    )
    audit.record("create", cycle, after={"name": cycle.name})
    return cycle


@transaction.atomic
def launch(cycle: Cycle) -> int:
    _require(cycle.status == Cycle.Status.DRAFT, "Only a draft cycle can be launched.")
    created = 0
    for emp in Employee.objects.filter(
        company=cycle.company, status__in=ACTIVE, date_of_joining__lte=cycle.period_end
    ).select_related("reporting_manager"):
        manager = emp.reporting_manager
        Appraisal.objects.get_or_create(
            cycle=cycle,
            employee=emp,
            defaults={
                "tenant_id": cycle.tenant_id,
                "company_id": cycle.company_id,
                "manager": manager,
                "reviewer": manager.reporting_manager if manager else None,
            },
        )
        created += 1
    cycle.status = Cycle.Status.GOAL_SETTING
    cycle.save(update_fields=["status", "updated_at"])
    audit.record("launch", cycle, after={"appraisals": created})
    return created


def set_status(cycle: Cycle, status: str) -> Cycle:
    order: list[str] = [
        Cycle.Status.GOAL_SETTING,
        Cycle.Status.REVIEW,
        Cycle.Status.CALIBRATION,
        Cycle.Status.CLOSED,
    ]
    _require(
        cycle.status in order
        and status in order
        and order.index(status) == order.index(cycle.status) + 1,
        f"The cycle moves one step at a time (now {cycle.get_status_display()}).",
    )
    cycle.status = status
    cycle.save(update_fields=["status", "updated_at"])
    audit.record("status", cycle, after={"status": status})
    return cycle


# ---------------------------------------------------------------------------- goals
@transaction.atomic
def save_goals(a: Appraisal, goals: list[dict[str, Any]], *, submit: bool) -> Appraisal:
    _require(
        a.cycle.status in (Cycle.Status.GOAL_SETTING, Cycle.Status.REVIEW),
        "Goal setting is closed.",
    )
    _require(a.stage == Stage.GOALS, "Goals are already with the manager.")
    try:
        e.check_weights([Decimal(str(g["weightage"])) for g in goals])
    except e.AppraisalError as exc:
        if submit or not goals:
            raise ValidationError(str(exc)) from exc
    a.goals.all().delete()
    Goal.objects.bulk_create(
        Goal(
            appraisal=a,
            title=str(g["title"])[:200],
            description=str(g.get("description", ""))[:1000],
            weightage=Decimal(str(g["weightage"])),
            target=str(g.get("target", ""))[:200],
            order=i,
        )
        for i, g in enumerate(goals)
    )
    if submit:
        a.stage = Stage.GOALS_SUBMITTED
        a.save(update_fields=["stage", "updated_at"])
    return a


@transaction.atomic
def review_goals(a: Appraisal, approve: bool, comment: str = "") -> Appraisal:
    _require(a.stage == Stage.GOALS_SUBMITTED, "No goals are waiting for approval.")
    a.stage = Stage.SELF_REVIEW if approve else Stage.GOALS
    if comment:
        a.manager_comments = comment
    a.save()
    audit.record("goals_approved" if approve else "goals_returned", a)
    return a


# ---------------------------------------------------------------------------- reviews
def _scores(a: Appraisal, scores: dict[int, int], field: str) -> Decimal:
    goals = list(a.goals.all())
    for g in goals:
        if g.pk in scores:
            setattr(g, field, scores[g.pk])
    try:
        result = e.weighted_score(
            [e.GoalScore(g.weightage, getattr(g, field)) for g in goals], scale_max(a.cycle)
        )
    except e.AppraisalError as exc:
        raise ValidationError(str(exc)) from exc
    Goal.objects.bulk_update(goals, [field])
    return result


@transaction.atomic
def self_review(
    a: Appraisal, scores: dict[int, int], comments: dict[int, str], summary: str
) -> Appraisal:
    _require(a.cycle.status == Cycle.Status.REVIEW, "Reviews have not opened yet.")
    _require(a.stage == Stage.SELF_REVIEW, "Your self review is not open.")
    for g in a.goals.all():
        if g.pk in comments:
            g.self_comment = comments[g.pk][:1000]
            g.save(update_fields=["self_comment"])
    a.self_score = _scores(a, scores, "self_score")
    a.self_comments = summary
    a.stage = Stage.MANAGER_REVIEW if a.manager_id else Stage.REVIEWER
    a.save()
    return a


@transaction.atomic
def manager_review(
    a: Appraisal, scores: dict[int, int], comments: dict[int, str], summary: str
) -> Appraisal:
    _require(a.stage == Stage.MANAGER_REVIEW, "This appraisal is not waiting for the manager.")
    for g in a.goals.all():
        if g.pk in comments:
            g.manager_comment = comments[g.pk][:1000]
            g.save(update_fields=["manager_comment"])
    a.manager_score = _scores(a, scores, "manager_score")
    a.final_rating = e.to_rating(a.manager_score, scale_max(a.cycle))
    a.manager_comments = summary
    a.stage = Stage.REVIEWER if a.reviewer_id else Stage.COMPLETED
    a.save()
    return a


@transaction.atomic
def reviewer_review(a: Appraisal, rating: int, comments: str) -> Appraisal:
    _require(a.stage == Stage.REVIEWER, "This appraisal is not with the reviewer.")
    _require(1 <= rating <= scale_max(a.cycle), "Rating outside the scale.")
    if a.final_rating is not None and rating != a.final_rating and not comments.strip():
        raise ValidationError({"comments": "Explain why the rating changes."})
    a.final_rating = rating
    a.reviewer_comments = comments
    a.stage = Stage.COMPLETED
    a.save()
    audit.record("reviewed", a, after={"rating": rating})
    return a


# ---------------------------------------------------------------------------- calibration and increments
@transaction.atomic
def calibrate(cycle: Cycle) -> dict[int, int]:
    _require(cycle.status == Cycle.Status.CALIBRATION, "Move the cycle to calibration first.")
    _require(cycle.normalize, "Normalisation is off for this cycle.")
    done = list(cycle.appraisals.filter(stage=Stage.COMPLETED, manager_score__isnull=False))
    try:
        dist = {int(k): Decimal(str(v)) for k, v in cycle.distribution.items()}
        result = e.normalize(
            [(a.pk, a.manager_score) for a in done if a.manager_score is not None], dist
        )
    except e.AppraisalError as exc:
        raise ValidationError(str(exc)) from exc
    for a in done:
        a.normalized_rating = result.get(a.pk)
        a.save(update_fields=["normalized_rating", "updated_at"])
    audit.record("calibrate", cycle, after={"appraisals": len(done)})
    return result


def set_final(a: Appraisal, rating: int) -> Appraisal:
    _require(a.cycle.status == Cycle.Status.CALIBRATION, "Ratings are adjusted during calibration.")
    _require(1 <= rating <= scale_max(a.cycle), "Rating outside the scale.")
    before = a.normalized_rating or a.final_rating
    a.normalized_rating = rating
    a.save(update_fields=["normalized_rating", "updated_at"])
    audit.record("adjust", a, before={"rating": before}, after={"rating": rating})
    return a


def outcome(a: Appraisal) -> int | None:
    return a.normalized_rating or a.final_rating


def proposals(cycle: Cycle) -> list[dict[str, Any]]:
    from apps.payroll import services as payroll

    matrix = {int(k): Decimal(str(v)) for k, v in (cycle.increment_matrix or {}).items()}
    on = cycle.revision_effective_from or timezone.localdate()
    out = []
    for a in cycle.appraisals.filter(stage=Stage.COMPLETED).select_related("employee"):
        salary = payroll.salary_on(a.employee, on)
        pct = e.increment_for(outcome(a), matrix)
        out.append(
            {
                "appraisal": a,
                "rating": outcome(a),
                "percent": pct,
                "current_ctc": salary.annual_ctc if salary else None,
                "new_ctc": e.revised_ctc(salary.annual_ctc, pct) if salary and pct > 0 else None,
            }
        )
    return out


@transaction.atomic
def apply_revisions(cycle: Cycle, user: Any = None) -> int:
    """Revise salaries from the increment matrix on the cycle's effective date and issue
    increment letters. Idempotent per appraisal."""
    from apps.letters import services as letters
    from apps.payroll import services as payroll

    _require(cycle.status == Cycle.Status.CLOSED, "Close the cycle first.")
    _require(cycle.revision_effective_from is not None, "Set the revision effective date.")
    eff = cycle.revision_effective_from
    if eff is None:  # checked above; narrows the type
        raise ValidationError("Set the revision effective date.")
    count = 0
    for p in proposals(cycle):
        a: Appraisal = p["appraisal"]
        a.increment_percent = p["percent"]
        if a.revised_salary_id or p["new_ctc"] is None:
            a.save(update_fields=["increment_percent", "updated_at"])
            continue
        current = payroll.salary_on(a.employee, eff)
        if current is None:
            continue
        salary = payroll.assign_salary(
            a.employee,
            current.structure,
            p["new_ctc"],
            eff,
            "revision",
            f"{cycle.name}: rating {p['rating']}, {p['percent']}%",
        )
        a.revised_salary = salary
        a.save(update_fields=["increment_percent", "revised_salary", "updated_at"])
        letters.generate(
            a.employee.company,
            "increment",
            context={
                "increment": {
                    "old_ctc": letters.money(p["current_ctc"]),
                    "new_ctc": letters.money(p["new_ctc"]),
                    "effective_from": letters.date(eff),
                }
            },
            recipient_name=a.employee.full_name,
            employee=a.employee,
            source={"appraisal": str(a.public_id)},
            user=user,
        )
        count += 1
    cycle.revisions_applied_at = timezone.now()
    cycle.save(update_fields=["revisions_applied_at", "updated_at"])
    audit.record("revisions", cycle, after={"revised": count})
    return count
