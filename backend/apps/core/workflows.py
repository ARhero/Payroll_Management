"""Configurable multi-level approval engine.

Modules register a handler (what to do on approve/reject) and default steps used when the
company has not configured a workflow:

    workflows.register("profile_change", on_approved=..., on_rejected=..., default_steps=[...])
    workflows.submit(obj, module="profile_change", requester=user, requester_employee=emp)
    workflows.act(request_obj, actor=user, decision="approve", comment="ok")
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core import audit, notifications
from apps.core.models import (
    ApprovalAction,
    ApprovalRequest,
    ApprovalWorkflow,
    ApproverType,
    RoleAssignment,
    User,
)


class WorkflowError(Exception):
    pass


@dataclass(frozen=True)
class StepSpec:
    approver_type: str
    role_code: str | None = None
    user_id: int | None = None
    sla_hours: int | None = None
    # When nobody else can approve this step (e.g. no manager), ask holders of this role.
    fallback_role_code: str | None = None


@dataclass
class Handler:
    on_approved: Callable[[models.Model, ApprovalRequest], None]
    on_rejected: Callable[[models.Model, ApprovalRequest], None] | None = None
    default_steps: list[StepSpec] = field(default_factory=list)
    link: Callable[[models.Model], str] | None = None


_registry: dict[str, Handler] = {}


def register(module: str, handler: Handler) -> None:
    _registry[module] = handler


def handler_for(module: str) -> Handler:
    try:
        return _registry[module]
    except KeyError as exc:
        raise WorkflowError(f"no workflow handler registered for {module!r}") from exc


# ----------------------------------------------------------------------------- resolution
def _manager_user_id(employee_id: int | None, levels: int) -> int | None:
    from apps.employees.models import Employee

    if employee_id is None:
        return None
    current = Employee.all_tenants.filter(pk=employee_id).only("reporting_manager_id").first()
    for _ in range(levels):
        if current is None or current.reporting_manager_id is None:
            return None
        current = (
            Employee.all_tenants.filter(pk=current.reporting_manager_id)
            .only("reporting_manager_id", "user_id", "status")
            .first()
        )
    if current is None or current.status in ("separated", "inactive"):
        return None
    return current.user_id


def _role_holder_ids(role_code: str | None, role_id: int | None, company_id: int) -> list[int]:
    qs = active_assignments_for_company(company_id)
    qs = qs.filter(role_id=role_id) if role_id else qs.filter(role__code=role_code)
    return sorted(set(qs.values_list("user_id", flat=True)))


def active_assignments_for_company(company_id: int) -> models.QuerySet[RoleAssignment]:
    today = timezone.localdate()
    return RoleAssignment.all_tenants.filter(company_id=company_id).filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=today),
        Q(valid_to__isnull=True) | Q(valid_to__gte=today),
    )


def resolve_approvers(
    approver_type: str,
    *,
    company_id: int,
    requester_employee_id: int | None,
    role_code: str | None = None,
    role_id: int | None = None,
    user_id: int | None = None,
) -> list[int]:
    if approver_type == ApproverType.REPORTING_MANAGER:
        uid = _manager_user_id(requester_employee_id, 1)
        return [uid] if uid else []
    if approver_type == ApproverType.SKIP_LEVEL_MANAGER:
        uid = _manager_user_id(requester_employee_id, 2)
        return [uid] if uid else []
    if approver_type == ApproverType.ROLE:
        return _role_holder_ids(role_code, role_id, company_id)
    if approver_type == ApproverType.USER:
        return [user_id] if user_id else []
    raise WorkflowError(f"unknown approver type {approver_type}")


def _pick_workflow(module: str, company_id: int, amount: Decimal | None) -> ApprovalWorkflow | None:
    qs = ApprovalWorkflow.all_tenants.filter(company_id=company_id, module=module, is_active=True)
    if amount is not None:
        qs = qs.filter(Q(min_amount__isnull=True) | Q(min_amount__lte=amount))
    return qs.order_by(models.F("min_amount").desc(nulls_last=True), "-id").first()


def _build_steps(
    module: str,
    company_id: int,
    requester_employee_id: int | None,
    amount: Decimal | None,
    requester_id: int | None = None,
) -> tuple[ApprovalWorkflow | None, list[dict[str, Any]]]:
    workflow = _pick_workflow(module, company_id, amount)
    specs: list[dict[str, Any]] = []
    if workflow is not None:
        for step in workflow.steps.all():
            specs.append(
                {
                    "approver_type": step.approver_type,
                    "role_id": step.role_id,
                    "user_id": step.user_id,
                    "sla_hours": step.sla_hours,
                }
            )
    else:
        for default in handler_for(module).default_steps:
            specs.append(
                {
                    "approver_type": default.approver_type,
                    "role_code": default.role_code,
                    "user_id": default.user_id,
                    "sla_hours": default.sla_hours,
                    "fallback_role_code": default.fallback_role_code,
                }
            )
    steps: list[dict[str, Any]] = []
    for spec in specs:
        ids = resolve_approvers(
            spec["approver_type"],
            company_id=company_id,
            requester_employee_id=requester_employee_id,
            role_code=spec.get("role_code"),
            role_id=spec.get("role_id"),
            user_id=spec.get("user_id"),
        )
        ids = [i for i in ids if i != requester_id]  # nobody approves their own request
        if not ids and spec.get("fallback_role_code"):
            ids = [
                i
                for i in _role_holder_ids(spec["fallback_role_code"], None, company_id)
                if i != requester_id
            ]
        if not ids:
            continue  # e.g. no manager: step is skipped rather than blocking forever
        steps.append({**spec, "sequence": len(steps) + 1, "approver_ids": ids})
    return workflow, steps


# ----------------------------------------------------------------------------- operations
def _users(ids: list[int]) -> list[User]:
    return list(User.objects.filter(id__in=ids, is_active=True))


def _enter_step(req: ApprovalRequest, index: int) -> None:
    step = req.steps[index]
    req.current_step = index
    req.current_approver_ids = step["approver_ids"]
    sla = step.get("sla_hours")
    req.due_at = timezone.now() + timedelta(hours=sla) if sla else None


@transaction.atomic
def submit(
    obj: models.Model,
    *,
    module: str,
    company_id: int,
    requester: User,
    title: str,
    requester_employee_id: int | None = None,
    amount: Decimal | None = None,
) -> ApprovalRequest:
    handler = handler_for(module)
    content_type = ContentType.objects.get_for_model(obj)
    if ApprovalRequest.all_tenants.filter(
        content_type=content_type, object_id=obj.pk, status=ApprovalRequest.Status.PENDING
    ).exists():
        raise WorkflowError("this item is already awaiting approval")
    workflow, steps = _build_steps(
        module, company_id, requester_employee_id, amount, requester_id=requester.pk
    )
    req = ApprovalRequest.objects.create(
        tenant_id=requester.tenant_id or obj.tenant_id,  # type: ignore[attr-defined]
        company_id=company_id,
        module=module,
        workflow=workflow,
        content_type=content_type,
        object_id=obj.pk,
        title=title[:200],
        requester=requester,
        requester_employee_id=requester_employee_id,
        amount=amount,
        steps=steps,
    )
    ApprovalAction.objects.create(request=req, step_index=0, actor=requester, action="submitted")
    audit.record("submit", req, after={"module": module, "title": title})
    if not steps:
        # Nobody to ask (no workflow, no resolvable approver): auto-approve, recorded as such.
        _finish(req, approved=True, actor=requester, comment="auto-approved: no approvers")
        return req
    _enter_step(req, 0)
    req.save()
    link = handler.link(obj) if handler.link else "/approvals"
    notifications.notify(
        _users(req.current_approver_ids),
        "approval.pending",
        {"title": req.title, "requester": requester.full_name or requester.email},
        link=link,
    )
    return req


def can_act(req: ApprovalRequest, user: User) -> bool:
    return req.status == ApprovalRequest.Status.PENDING and user.pk in req.current_approver_ids


@transaction.atomic
def act(req: ApprovalRequest, *, actor: User, decision: str, comment: str = "") -> ApprovalRequest:
    req = ApprovalRequest.all_tenants.select_for_update().get(pk=req.pk)
    if decision not in ("approve", "reject"):
        raise WorkflowError("decision must be approve or reject")
    if not can_act(req, actor):
        raise WorkflowError("you are not an approver for the current step")
    if decision == "reject" and not comment.strip():
        raise WorkflowError("a comment is required when rejecting")
    ApprovalAction.objects.create(
        request=req,
        step_index=req.current_step,
        actor=actor,
        action="approved" if decision == "approve" else "rejected",
        comment=comment,
    )
    if decision == "reject":
        _finish(req, approved=False, actor=actor, comment=comment)
    elif req.current_step + 1 < len(req.steps):
        _enter_step(req, req.current_step + 1)
        req.save()
        audit.record("approve_step", req, after={"step": req.current_step})
        notifications.notify(
            _users(req.current_approver_ids),
            "approval.pending",
            {"title": req.title, "requester": req.requester.full_name or req.requester.email},
            link="/approvals",
        )
    else:
        _finish(req, approved=True, actor=actor, comment=comment)
    return req


@transaction.atomic
def cancel(req: ApprovalRequest, *, actor: User) -> ApprovalRequest:
    if req.status != ApprovalRequest.Status.PENDING:
        raise WorkflowError("only pending requests can be cancelled")
    if actor.pk != req.requester_id:
        raise WorkflowError("only the requester can cancel")
    req.status = ApprovalRequest.Status.CANCELLED
    req.current_approver_ids = []
    req.decided_at = timezone.now()
    req.save()
    ApprovalAction.objects.create(
        request=req, step_index=req.current_step, actor=actor, action="cancelled"
    )
    audit.record("cancel", req)
    return req


def _finish(req: ApprovalRequest, *, approved: bool, actor: User, comment: str) -> None:
    handler = handler_for(req.module)
    req.status = ApprovalRequest.Status.APPROVED if approved else ApprovalRequest.Status.REJECTED
    req.current_approver_ids = []
    req.decided_at = timezone.now()
    req.due_at = None
    req.save()
    obj = req.content_type.model_class()._base_manager.get(pk=req.object_id)  # type: ignore[union-attr]
    if approved:
        handler.on_approved(obj, req)
    elif handler.on_rejected:
        handler.on_rejected(obj, req)
    audit.record("approved" if approved else "rejected", req, after={"comment": comment})
    notifications.notify(
        [req.requester],
        "approval.approved" if approved else "approval.rejected",
        {"title": req.title, "comment": comment},
        link="/me",
    )


def pending_for(user: User) -> models.QuerySet[ApprovalRequest]:
    return ApprovalRequest.objects.filter(
        status=ApprovalRequest.Status.PENDING, current_approver_ids__contains=[user.pk]
    )
