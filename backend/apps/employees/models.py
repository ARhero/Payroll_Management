from __future__ import annotations

from pathlib import PurePath
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.fields import EncryptedTextField
from apps.core.models import CompanyScopedModel


class Gender(models.TextChoices):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"


class EmployeeStatus(models.TextChoices):
    ACTIVE = "active"
    PROBATION = "probation"
    NOTICE = "notice"
    SEPARATED = "separated"
    INACTIVE = "inactive"


class EmploymentType(models.TextChoices):
    PERMANENT = "permanent"
    CONTRACT = "contract"
    FIXED_TERM = "fixed_term"
    INTERN = "intern"
    CONSULTANT = "consultant"


class TaxRegime(models.TextChoices):
    OLD = "old"
    NEW = "new"


class Employee(CompanyScopedModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="employee",
    )
    employee_code = models.CharField(max_length=30)
    first_name = models.CharField(max_length=80)
    middle_name = models.CharField(max_length=80, blank=True)
    last_name = models.CharField(max_length=80, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices)
    marital_status = models.CharField(max_length=20, blank=True)
    blood_group = models.CharField(max_length=5, blank=True)
    nationality = models.CharField(max_length=40, default="Indian")
    work_email = models.EmailField(blank=True)
    personal_email = models.EmailField(blank=True)
    mobile = models.CharField(max_length=15, blank=True)

    date_of_joining = models.DateField()
    probation_end_date = models.DateField(null=True, blank=True)
    date_of_confirmation = models.DateField(null=True, blank=True)
    date_of_leaving = models.DateField(null=True, blank=True)
    notice_period_days = models.PositiveSmallIntegerField(default=30)
    show_birthday = models.BooleanField(
        default=True, help_text="Show the birthday (day and month only) to colleagues"
    )
    status = models.CharField(
        max_length=20, choices=EmployeeStatus.choices, default=EmployeeStatus.ACTIVE
    )
    employment_type = models.CharField(
        max_length=20, choices=EmploymentType.choices, default=EmploymentType.PERMANENT
    )

    # Current assignment: denormalised from the open JobHistory row (kept in sync by services).
    reporting_manager = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="direct_reports"
    )
    branch = models.ForeignKey("org.Branch", on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey("org.Department", on_delete=models.PROTECT, related_name="+")
    designation = models.ForeignKey("org.Designation", on_delete=models.PROTECT, related_name="+")
    grade = models.ForeignKey(
        "org.Grade", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cost_centre = models.ForeignKey(
        "org.CostCentre", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    # Statutory identifiers (encrypted; *_hash = blind index for lookups/uniqueness)
    pan = EncryptedTextField(blank=True)
    pan_hash = models.CharField(  # noqa: DJ001 - NULL keeps the partial unique index simple
        max_length=64, null=True, blank=True, editable=False
    )
    aadhaar_last4 = models.CharField(max_length=4, blank=True)
    uan = EncryptedTextField(blank=True)
    esi_ip_number = EncryptedTextField(blank=True)
    tax_regime = models.CharField(max_length=5, choices=TaxRegime.choices, default=TaxRegime.NEW)

    is_pf_applicable = models.BooleanField(default=True)
    is_esi_applicable = models.BooleanField(default=True)
    is_pt_applicable = models.BooleanField(default=True)
    is_lwf_applicable = models.BooleanField(default=True)
    is_international_worker = models.BooleanField(default=False)
    is_disabled_person = models.BooleanField(default=False)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_employee"
        constraints = [
            models.UniqueConstraint(fields=["company", "employee_code"], name="uniq_employee_code"),
            models.UniqueConstraint(
                fields=["tenant", "pan_hash"],
                condition=Q(pan_hash__isnull=False),
                name="uniq_employee_pan_per_tenant",
            ),
            models.CheckConstraint(
                condition=~Q(reporting_manager=models.F("id")), name="employee_not_own_manager"
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "branch"]),
            models.Index(fields=["company", "department"]),
        ]
        ordering = ["employee_code"]

    def __str__(self) -> str:
        return f"{self.employee_code} {self.full_name}"

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.middle_name, self.last_name) if p)


class JobHistory(CompanyScopedModel):
    """Effective-dated assignment. `effective_to` is the inclusive last day; NULL = open.
    Overlaps for one employee are rejected by a database trigger (see migration)."""

    class Event(models.TextChoices):
        JOIN = "join"
        TRANSFER = "transfer"
        PROMOTION = "promotion"
        REDESIGNATION = "redesignation"
        MANAGER_CHANGE = "manager_change"
        CONFIRMATION = "confirmation"
        REVISION = "revision"
        CORRECTION = "correction"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="job_history")
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    event = models.CharField(max_length=20, choices=Event.choices)
    branch = models.ForeignKey("org.Branch", on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey("org.Department", on_delete=models.PROTECT, related_name="+")
    designation = models.ForeignKey("org.Designation", on_delete=models.PROTECT, related_name="+")
    grade = models.ForeignKey(
        "org.Grade", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cost_centre = models.ForeignKey(
        "org.CostCentre", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reporting_manager = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    remarks = models.TextField(blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_job_history"
        ordering = ["employee", "-effective_from"]
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True)
                | Q(effective_to__gte=models.F("effective_from")),
                name="job_history_valid_range",
            )
        ]


class EmployeeAddress(CompanyScopedModel):
    class Kind(models.TextChoices):
        CURRENT = "current"
        PERMANENT = "permanent"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="addresses")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    line1 = models.CharField(max_length=200)
    line2 = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=80)
    state = models.ForeignKey("org.State", on_delete=models.PROTECT)
    pincode = models.CharField(max_length=6)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_address"


class EmergencyContact(CompanyScopedModel):
    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, related_name="emergency_contacts"
    )
    name = models.CharField(max_length=120)
    relation = models.CharField(max_length=40)
    phone = models.CharField(max_length=15)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_emergency_contact"


class Education(CompanyScopedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="education")
    qualification = models.CharField(max_length=120)
    institution = models.CharField(max_length=200)
    year_of_passing = models.PositiveSmallIntegerField(null=True, blank=True)
    score = models.CharField(max_length=20, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_education"


class Experience(CompanyScopedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="experience")
    employer = models.CharField(max_length=200)
    designation = models.CharField(max_length=120, blank=True)
    from_date = models.DateField()
    to_date = models.DateField(null=True, blank=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_experience"


class FamilyMember(CompanyScopedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="family")
    name = models.CharField(max_length=120)
    relation = models.CharField(max_length=40)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    is_dependent = models.BooleanField(default=False)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_family_member"


class Nomination(CompanyScopedModel):
    class Scheme(models.TextChoices):
        PF = "pf"
        GRATUITY = "gratuity"
        ESI = "esi"
        INSURANCE = "insurance"

    family_member = models.ForeignKey(
        FamilyMember, on_delete=models.CASCADE, related_name="nominations"
    )
    scheme = models.CharField(max_length=20, choices=Scheme.choices)
    share_percent = models.DecimalField(max_digits=5, decimal_places=2)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_nomination"


class BankAccount(CompanyScopedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="bank_accounts")
    account_number = EncryptedTextField()
    account_number_hash = models.CharField(max_length=64, editable=False)
    ifsc = models.CharField(max_length=11)
    bank_name = models.CharField(max_length=120, blank=True)
    account_holder_name = models.CharField(max_length=150, blank=True)
    is_primary = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_bank_account"
        constraints = [
            models.UniqueConstraint(
                fields=["employee"],
                condition=Q(is_primary=True),
                name="one_primary_bank_account",
            )
        ]


def document_upload_to(instance: EmployeeDocument, filename: str) -> str:
    ext = PurePath(filename).suffix.lower()
    return (
        f"tenant/{instance.tenant_id}/company/{instance.company_id}/employees/"
        f"{instance.employee_id}/documents/{uuid4().hex}{ext}"
    )


class EmployeeDocument(CompanyScopedModel):
    class DocType(models.TextChoices):
        PAN = "pan"
        AADHAAR = "aadhaar"
        PASSPORT = "passport"
        PHOTO = "photo"
        RESUME = "resume"
        EDUCATION = "education"
        EXPERIENCE = "experience"
        OFFER_LETTER = "offer_letter"
        APPOINTMENT_LETTER = "appointment_letter"
        BANK_PROOF = "bank_proof"
        OTHER = "other"

    class Verification(models.TextChoices):
        PENDING = "pending"
        VERIFIED = "verified"
        REJECTED = "rejected"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="documents")
    doc_type = models.CharField(max_length=30, choices=DocType.choices)
    title = models.CharField(max_length=150)
    file = models.FileField(upload_to=document_upload_to, max_length=300)
    original_name = models.CharField(max_length=200, blank=True)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    expiry_date = models.DateField(null=True, blank=True)
    verification_status = models.CharField(
        max_length=20, choices=Verification.choices, default=Verification.PENDING
    )
    visible_to_employee = models.BooleanField(default=True)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_document"
        ordering = ["-created_at"]


class ProfileChangeRequest(CompanyScopedModel):
    """ESS: employee-proposed change to personal fields, applied after HR approval."""

    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"

    EDITABLE_FIELDS: tuple[str, ...] = (
        "personal_email",
        "mobile",
        "marital_status",
        "blood_group",
    )

    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, related_name="profile_change_requests"
    )
    changes = models.JSONField()
    previous = models.JSONField(default=dict)
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_profile_change_request"
        ordering = ["-created_at"]

    def approval_summary(self) -> dict[str, Any]:
        return {
            "employee": self.employee.full_name,
            "employee_code": self.employee.employee_code,
            "reason": self.reason,
            "changes": {
                k: {"from": self.previous.get(k), "to": v} for k, v in self.changes.items()
            },
        }

    def save(self, *args: Any, **kwargs: Any) -> None:
        unknown = set(self.changes) - set(self.EDITABLE_FIELDS)
        if unknown:
            raise ValueError(f"fields not editable via ESS: {sorted(unknown)}")
        super().save(*args, **kwargs)


class TransferRequest(CompanyScopedModel):
    """A branch / department / manager move, approved before it changes job history."""

    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="transfers")
    to_branch = models.ForeignKey("org.Branch", on_delete=models.PROTECT, related_name="+")
    to_department = models.ForeignKey(
        "org.Department", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    to_designation = models.ForeignKey(
        "org.Designation", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    to_manager = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    effective_from = models.DateField()
    reason = models.CharField(max_length=500)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    job_history = models.ForeignKey(
        JobHistory, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    letter_id = models.UUIDField(null=True, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(CompanyScopedModel.Meta):
        db_table = "employees_transfer_request"
        ordering = ["-created_at"]
