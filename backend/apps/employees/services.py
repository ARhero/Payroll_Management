"""Employee use cases. All writes go through here so audit, job history and ESS accounts stay
consistent."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core import audit, notifications, workflows
from apps.core.fields import blind_index, normalize_identifier
from apps.core.models import ApprovalRequest, ApproverType, Role, RoleAssignment, User
from apps.org.models import Company

from .models import BankAccount, Employee, JobHistory, ProfileChangeRequest, TransferRequest

JOB_FIELDS = ("branch", "department", "designation", "grade", "cost_centre", "reporting_manager")
PAN_RE = r"^[A-Z]{5}[0-9]{4}[A-Z]$"
IFSC_RE = r"^[A-Z]{4}0[A-Z0-9]{6}$"
UAN_RE = r"^[0-9]{12}$"
ESI_IP_RE = r"^[0-9]{10}$"


# ----------------------------------------------------------------------------- validation
def _check(value: str, pattern: str, field: str, label: str) -> None:
    import re

    if value and not re.match(pattern, value):
        raise ValidationError({field: f"Enter a valid {label}."})


def clean_identifiers(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    for key in ("pan", "uan", "esi_ip_number"):
        if key in out and out[key] is not None:
            out[key] = normalize_identifier(str(out[key]))
    if out.get("aadhaar_last4"):
        digits = "".join(c for c in str(out["aadhaar_last4"]) if c.isdigit())
        out["aadhaar_last4"] = digits[-4:]
    _check(out.get("pan", ""), PAN_RE, "pan", "PAN (e.g. ABCDE1234F)")
    _check(out.get("uan", ""), UAN_RE, "uan", "12-digit UAN")
    _check(out.get("esi_ip_number", ""), ESI_IP_RE, "esi_ip_number", "10-digit ESI IP number")
    return out


def _check_same_company(company: Company, values: dict[str, Any]) -> None:
    for field in JOB_FIELDS:
        obj = values.get(field)
        if obj is not None and obj.company_id != company.pk:
            raise ValidationError({field: "Must belong to the same company."})


def _check_manager(employee: Employee | None, manager: Employee | None) -> None:
    if manager is None:
        return
    if employee is not None and manager.pk == employee.pk:
        raise ValidationError({"reporting_manager": "An employee cannot report to themselves."})
    if manager.status in ("separated", "inactive"):
        raise ValidationError({"reporting_manager": "Manager is not an active employee."})
    node: Employee | None = manager
    seen: set[int] = set()
    while node is not None and employee is not None:
        if node.pk == employee.pk:
            raise ValidationError({"reporting_manager": "This would create a reporting loop."})
        if node.pk in seen:
            break
        seen.add(node.pk)
        node = node.reporting_manager


# ----------------------------------------------------------------------------- ESS accounts
def _employee_role() -> Role:
    return Role.objects.get(code="employee", tenant=None)


def ensure_manager_role(manager: Employee | None) -> None:
    """Anyone with direct reports gets the Reporting Manager role (team scope)."""
    if manager is None or manager.user_id is None:
        return
    role = Role.objects.get(code="reporting_manager", tenant=None)
    RoleAssignment.all_tenants.get_or_create(
        tenant_id=manager.tenant_id,
        user_id=manager.user_id,
        role=role,
        company_id=manager.company_id,
        scope="team",
    )


def create_login(employee: Employee, email: str, *, send_invite: bool = True) -> User:
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationError({"login_email": "A user with this email already exists."})
    user = User.objects.create_user(
        email, None, tenant_id=employee.tenant_id, full_name=employee.full_name
    )
    employee.user = user
    employee.save(update_fields=["user"])
    RoleAssignment.all_tenants.get_or_create(
        tenant_id=employee.tenant_id,
        user=user,
        role=_employee_role(),
        company_id=employee.company_id,
        scope="own",
    )
    if send_invite:
        from apps.core.api.auth import password_set_link

        link = password_set_link(user)
        company = employee.company
        transaction.on_commit(
            lambda: notifications.send_email_now(
                [user.email],
                f"Welcome to {company}",
                f"Your employee self-service account is ready.\n\nSet your password: {link}",
            )
        )
    audit.record("create_login", employee, after={"email": email})
    return user


# ----------------------------------------------------------------------------- employees
def next_employee_code(company: Company) -> str:
    locked = Company.all_tenants.select_for_update().get(pk=company.pk)
    code = f"{locked.employee_code_prefix}{locked.next_employee_number:04d}"
    while Employee.all_tenants.filter(company=company, employee_code=code).exists():
        locked.next_employee_number += 1
        code = f"{locked.employee_code_prefix}{locked.next_employee_number:04d}"
    locked.next_employee_number += 1
    locked.save(update_fields=["next_employee_number"])
    return code


@transaction.atomic
def create_employee(
    company: Company,
    data: dict[str, Any],
    *,
    login_email: str | None = None,
    send_invite: bool = True,
) -> Employee:
    data = clean_identifiers(data)
    _check_same_company(company, data)
    _check_manager(None, data.get("reporting_manager"))
    if not data.get("employee_code"):
        data["employee_code"] = next_employee_code(company)
    pan = data.get("pan") or ""
    employee = Employee(tenant_id=company.tenant_id, company=company, **data)
    employee.pan_hash = blind_index(pan, "pan")
    employee.full_clean(exclude=["user", "tenant", "company"])
    employee.save()
    JobHistory.objects.create(
        tenant_id=company.tenant_id,
        company=company,
        employee=employee,
        effective_from=employee.date_of_joining,
        event=JobHistory.Event.JOIN,
        **{f: getattr(employee, f) for f in JOB_FIELDS},
    )
    audit.record("create", employee, after=audit.snapshot(employee))
    ensure_manager_role(employee.reporting_manager)
    if login_email:
        create_login(employee, login_email, send_invite=send_invite)
    return employee


@transaction.atomic
def update_employee(employee: Employee, data: dict[str, Any]) -> Employee:
    blocked = [f for f in JOB_FIELDS if f in data]
    if blocked:
        raise ValidationError(
            dict.fromkeys(blocked, "Change this through a job change (transfer/promotion).")
        )
    data = clean_identifiers(data)
    before = audit.snapshot(employee)
    for key, value in data.items():
        setattr(employee, key, value)
    if "pan" in data:
        employee.pan_hash = blind_index(employee.pan, "pan")
    employee.full_clean(exclude=["user", "tenant", "company"])
    employee.save()
    audit.record("update", employee, before=before, after=audit.snapshot(employee))
    if employee.user_id and {"first_name", "middle_name", "last_name"} & set(data):
        User.objects.filter(pk=employee.user_id).update(full_name=employee.full_name)
    return employee


def current_job(employee: Employee, on: dt.date | None = None) -> JobHistory | None:
    on = on or timezone.localdate()
    return (
        JobHistory.objects.filter(employee=employee, effective_from__lte=on)
        .filter(models_q_open_on(on))
        .order_by("-effective_from")
        .first()
    )


def models_q_open_on(on: dt.date) -> Q:
    return Q(effective_to__isnull=True) | Q(effective_to__gte=on)


def _apply_assignment(employee: Employee, row: JobHistory) -> None:
    changed = [f for f in JOB_FIELDS if getattr(employee, f"{f}_id") != getattr(row, f"{f}_id")]
    if not changed:
        return
    for f in changed:
        setattr(employee, f"{f}_id", getattr(row, f"{f}_id"))
    employee.save(update_fields=[*changed, "updated_at"])
    if "reporting_manager" in changed:
        ensure_manager_role(employee.reporting_manager)


@transaction.atomic
def change_job(
    employee: Employee,
    *,
    effective_from: dt.date,
    event: str,
    changes: dict[str, Any],
    remarks: str = "",
) -> JobHistory:
    """Close the latest open row the day before `effective_from` and open a new one."""
    unknown = set(changes) - set(JOB_FIELDS)
    if unknown:
        raise ValidationError({"changes": f"Unknown fields: {sorted(unknown)}"})
    if not changes:
        raise ValidationError({"changes": "Nothing to change."})
    _check_same_company(employee.company, changes)
    if "reporting_manager" in changes:
        _check_manager(employee, changes["reporting_manager"])
    latest = (
        JobHistory.objects.select_for_update()
        .filter(employee=employee)
        .order_by("-effective_from")
        .first()
    )
    if latest is None:
        raise ValidationError("Employee has no job history.")
    if latest.effective_to is not None:
        raise ValidationError("Employee's job history is closed (separated).")
    if effective_from <= latest.effective_from:
        raise ValidationError(
            {"effective_from": f"Must be after {latest.effective_from:%d-%m-%Y} (latest change)."}
        )
    if effective_from < employee.date_of_joining:
        raise ValidationError({"effective_from": "Cannot be before the date of joining."})
    latest.effective_to = effective_from - dt.timedelta(days=1)
    latest.save(update_fields=["effective_to", "updated_at"])
    values = {f: getattr(latest, f) for f in JOB_FIELDS}
    values.update(changes)
    row = JobHistory.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        effective_from=effective_from,
        event=event,
        remarks=remarks,
        **values,
    )
    audit.record(
        "job_change",
        employee,
        before={f: str(getattr(latest, f"{f}_id")) for f in changes},
        after={
            **{f: str(getattr(row, f"{f}_id")) for f in changes},
            "event": event,
            "effective_from": effective_from.isoformat(),
        },
    )
    if effective_from <= timezone.localdate():
        _apply_assignment(employee, row)
    return row


def sync_current_assignments(on: dt.date | None = None) -> int:
    """Daily job: apply future-dated job changes whose date has arrived. Returns updates."""
    on = on or timezone.localdate()
    updated = 0
    rows = JobHistory.all_tenants.filter(effective_from=on).select_related("employee")
    for row in rows:
        before = {f: getattr(row.employee, f"{f}_id") for f in JOB_FIELDS}
        _apply_assignment(row.employee, row)
        if before != {f: getattr(row.employee, f"{f}_id") for f in JOB_FIELDS}:
            updated += 1
    return updated


def reveal_sensitive(employee: Employee) -> dict[str, Any]:
    data = {
        "pan": employee.pan,
        "uan": employee.uan,
        "esi_ip_number": employee.esi_ip_number,
        "aadhaar_last4": employee.aadhaar_last4,
        "bank_accounts": [
            {
                "public_id": str(b.public_id),
                "account_number": b.account_number,
                "ifsc": b.ifsc,
                "bank_name": b.bank_name,
            }
            for b in employee.bank_accounts.all()
        ],
    }
    audit.record("view_sensitive", employee, after={"fields": sorted(data)})
    return data


# ----------------------------------------------------------------------------- bank
@transaction.atomic
def save_bank_account(
    employee: Employee, data: dict[str, Any], instance: BankAccount | None = None
) -> BankAccount:
    data = dict(data)
    if "ifsc" in data:
        data["ifsc"] = normalize_identifier(data["ifsc"])
        _check(data["ifsc"], IFSC_RE, "ifsc", "IFSC (e.g. HDFC0001234)")
    if "account_number" in data:
        data["account_number"] = normalize_identifier(data["account_number"])
        if not data["account_number"].isdigit() or not 6 <= len(data["account_number"]) <= 20:
            raise ValidationError({"account_number": "Enter 6 to 20 digits."})
    before = audit.snapshot(instance) if instance else None
    account = instance or BankAccount(
        tenant_id=employee.tenant_id, company_id=employee.company_id, employee=employee
    )
    for key, value in data.items():
        setattr(account, key, value)
    account.account_number_hash = blind_index(account.account_number, "bank_account") or ""
    if account.is_primary:
        employee.bank_accounts.exclude(pk=account.pk).filter(is_primary=True).update(
            is_primary=False
        )
    account.save()
    audit.record(
        "update" if before else "create", account, before=before, after=audit.snapshot(account)
    )
    return account


# ----------------------------------------------------------------------------- ESS changes
@transaction.atomic
def request_profile_change(
    employee: Employee, user: User, changes: dict[str, Any], reason: str = ""
) -> ProfileChangeRequest:
    changes = {k: v for k, v in changes.items() if getattr(employee, k, None) != v}
    if not changes:
        raise ValidationError("Nothing has changed.")
    pcr = ProfileChangeRequest.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        changes=changes,
        previous={k: getattr(employee, k) for k in changes},
        reason=reason,
    )
    workflows.submit(
        pcr,
        module="profile_change",
        company_id=employee.company_id,
        requester=user,
        requester_employee_id=employee.pk,
        title=f"Profile update for {employee.full_name}",
    )
    return pcr


def _apply_profile_change(pcr: ProfileChangeRequest, req: ApprovalRequest) -> None:
    pcr.status = ProfileChangeRequest.Status.APPROVED
    pcr.save(update_fields=["status", "updated_at"])
    update_employee(pcr.employee, dict(pcr.changes))


def _reject_profile_change(pcr: ProfileChangeRequest, req: ApprovalRequest) -> None:
    pcr.status = ProfileChangeRequest.Status.REJECTED
    pcr.save(update_fields=["status", "updated_at"])


def register_workflows() -> None:
    workflows.register(
        "profile_change",
        workflows.Handler(
            on_approved=_apply_profile_change,  # type: ignore[arg-type]
            on_rejected=_reject_profile_change,  # type: ignore[arg-type]
            default_steps=[workflows.StepSpec(ApproverType.ROLE, role_code="hr_manager")],
        ),
    )
    workflows.register(
        "transfer",
        workflows.Handler(
            on_approved=_apply_transfer,  # type: ignore[arg-type]
            on_rejected=_reject_transfer,  # type: ignore[arg-type]
            default_steps=[
                workflows.StepSpec(ApproverType.REPORTING_MANAGER, fallback_role_code="hr_manager"),
                workflows.StepSpec(ApproverType.ROLE, role_code="hr_manager"),
            ],
        ),
    )


# ---------------------------------------------------------------------------- transfers
@transaction.atomic
def request_transfer(employee: Employee, data: dict[str, Any], user: User) -> TransferRequest:
    """HR proposes a move; the current manager and HR approve before job history changes."""
    _check_same_company(
        employee.company, {k: v for k, v in data.items() if k.startswith("to_") and v}
    )
    if employee.status in ("separated", "inactive"):
        raise ValidationError("This employee has left.")
    if data["effective_from"] <= timezone.localdate() - dt.timedelta(days=31):
        raise ValidationError(
            {"effective_from": "A transfer cannot be back-dated by more than a month."}
        )
    same = (
        data["to_branch"] == employee.branch
        and data.get("to_department") in (None, employee.department)
        and data.get("to_designation") in (None, employee.designation)
        and data.get("to_manager") in (None, employee.reporting_manager)
    )
    if same:
        raise ValidationError("Nothing changes with this transfer.")
    if TransferRequest.objects.filter(
        employee=employee, status=TransferRequest.Status.PENDING
    ).exists():
        raise ValidationError("A transfer for this employee is already awaiting approval.")
    if data.get("to_manager") is not None:
        _check_manager(employee, data["to_manager"])
    tr = TransferRequest.objects.create(
        tenant_id=employee.tenant_id,
        company_id=employee.company_id,
        employee=employee,
        requested_by=user,
        **data,
    )
    workflows.submit(
        tr,
        module="transfer",
        company_id=employee.company_id,
        requester=user,
        title=f"Transfer: {employee.full_name} to {tr.to_branch.name}",
        # approvers are resolved for the employee being moved (their manager, then HR);
        # the requesting user is still excluded from approving their own request
        requester_employee_id=employee.pk,
    )
    audit.record(
        "create",
        tr,
        after={"to_branch": tr.to_branch.name, "effective_from": str(tr.effective_from)},
    )
    return tr


def _apply_transfer(tr: TransferRequest, req: ApprovalRequest) -> None:
    from apps.letters import services as letters

    employee = tr.employee
    before = {"branch": employee.branch.name, "department": employee.department.name}
    changes: dict[str, Any] = {"branch": tr.to_branch}
    if tr.to_department_id:
        changes["department"] = tr.to_department
    if tr.to_designation_id:
        changes["designation"] = tr.to_designation
    if tr.to_manager_id:
        changes["reporting_manager"] = tr.to_manager
    changes = {k: v for k, v in changes.items() if getattr(employee, f"{k}_id") != v.pk}
    tr.job_history = change_job(
        employee,
        effective_from=tr.effective_from,
        event=JobHistory.Event.TRANSFER,
        changes=changes,
        remarks=tr.reason[:200],
    )
    tr.status = TransferRequest.Status.APPROVED
    letter = letters.generate(
        employee.company,
        "transfer",
        context={
            "transfer": {
                "from_branch": before["branch"],
                "to_branch": tr.to_branch.name,
                "from_department": before["department"],
                "to_department": (tr.to_department or employee.department).name,
                "effective_from": tr.effective_from.strftime("%d-%m-%Y"),
            }
        },
        recipient_name=employee.full_name,
        employee=employee,
        source={"transfer": str(tr.public_id)},
    )
    tr.letter_id = letter.public_id
    tr.save()


def _reject_transfer(tr: TransferRequest, req: ApprovalRequest) -> None:
    tr.status = TransferRequest.Status.REJECTED
    tr.save(update_fields=["status", "updated_at"])


# ---------------------------------------------------------------------------- celebrations
def _next_occurrence(month: int, day: int, today: dt.date) -> dt.date:
    for year in (today.year, today.year + 1):
        try:
            d = dt.date(year, month, day)
        except ValueError:  # 29 February in a non-leap year: celebrate on 28 February
            d = dt.date(year, 2, 28)
        if d >= today:
            return d
    return dt.date(today.year + 1, month, min(day, 28))


def celebrations(company: Company, today: dt.date, days: int) -> dict[str, list[dict[str, Any]]]:
    end = today + dt.timedelta(days=days)
    birthdays, anniversaries = [], []
    for e in Employee.objects.filter(
        company=company, status__in=("active", "probation", "notice")
    ).select_related("designation", "department"):
        person = {
            "public_id": str(e.public_id),
            "name": e.full_name,
            "designation": e.designation.name,
            "department": e.department.name,
        }
        if e.date_of_birth and e.show_birthday:
            when = _next_occurrence(e.date_of_birth.month, e.date_of_birth.day, today)
            if when <= end:
                birthdays.append({**person, "date": when.isoformat()})
        when = _next_occurrence(e.date_of_joining.month, e.date_of_joining.day, today)
        years = when.year - e.date_of_joining.year
        if years >= 1 and when <= end:
            anniversaries.append({**person, "date": when.isoformat(), "years": years})
    return {
        "birthdays": sorted(birthdays, key=lambda x: x["date"]),
        "anniversaries": sorted(anniversaries, key=lambda x: x["date"]),
    }
