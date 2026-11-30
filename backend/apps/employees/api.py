from __future__ import annotations

import datetime as dt
from pathlib import PurePath
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit, workflows
from apps.core.api.base import CompanyContextMixin, error_response
from apps.core.fields import mask
from apps.org.api import CompanyFKMixin
from apps.org.models import Branch, CostCentre, Department, Designation, Grade, State

from . import services
from .models import (
    BankAccount,
    Education,
    EmergencyContact,
    Employee,
    EmployeeAddress,
    EmployeeDocument,
    Experience,
    FamilyMember,
    JobHistory,
    ProfileChangeRequest,
    TransferRequest,
)
from .selectors import employees_for

# ============================================================================ serializers


class Ref(serializers.Serializer):
    public_id = serializers.UUIDField()
    name = serializers.CharField()


def ref(obj: Any, attr: str = "name") -> dict[str, Any] | None:
    if obj is None:
        return None
    label = obj.full_name if isinstance(obj, Employee) else getattr(obj, attr, str(obj))
    return {"public_id": str(obj.public_id), "name": label or str(obj)}


class EmployeeListSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    branch = serializers.SerializerMethodField()
    department = serializers.SerializerMethodField()
    designation = serializers.SerializerMethodField()
    reporting_manager = serializers.SerializerMethodField()
    has_login = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = [
            "public_id",
            "employee_code",
            "full_name",
            "first_name",
            "last_name",
            "work_email",
            "mobile",
            "status",
            "employment_type",
            "date_of_joining",
            "branch",
            "department",
            "designation",
            "reporting_manager",
            "has_login",
        ]

    def get_branch(self, obj: Employee) -> dict[str, Any] | None:
        return ref(obj.branch)

    def get_department(self, obj: Employee) -> dict[str, Any] | None:
        return ref(obj.department)

    def get_designation(self, obj: Employee) -> dict[str, Any] | None:
        return ref(obj.designation)

    def get_reporting_manager(self, obj: Employee) -> dict[str, Any] | None:
        return ref(obj.reporting_manager)

    def get_has_login(self, obj: Employee) -> bool:
        return obj.user_id is not None


class EmployeeDetailSerializer(EmployeeListSerializer):
    grade = serializers.SerializerMethodField()
    cost_centre = serializers.SerializerMethodField()
    pan_masked = serializers.SerializerMethodField()
    uan_masked = serializers.SerializerMethodField()
    esi_ip_number_masked = serializers.SerializerMethodField()
    aadhaar_masked = serializers.SerializerMethodField()
    login_email = serializers.SerializerMethodField()

    class Meta(EmployeeListSerializer.Meta):
        fields = [
            *EmployeeListSerializer.Meta.fields,
            "middle_name",
            "date_of_birth",
            "gender",
            "marital_status",
            "blood_group",
            "nationality",
            "personal_email",
            "probation_end_date",
            "date_of_confirmation",
            "date_of_leaving",
            "notice_period_days",
            "grade",
            "cost_centre",
            "pan_masked",
            "uan_masked",
            "esi_ip_number_masked",
            "aadhaar_masked",
            "tax_regime",
            "is_pf_applicable",
            "is_esi_applicable",
            "is_pt_applicable",
            "is_lwf_applicable",
            "is_international_worker",
            "is_disabled_person",
            "login_email",
            "created_at",
            "updated_at",
        ]

    def get_grade(self, obj: Employee) -> dict[str, Any] | None:
        return ref(obj.grade, "code")

    def get_cost_centre(self, obj: Employee) -> dict[str, Any] | None:
        return ref(obj.cost_centre)

    def get_pan_masked(self, obj: Employee) -> str | None:
        return mask(obj.pan)

    def get_uan_masked(self, obj: Employee) -> str | None:
        return mask(obj.uan)

    def get_esi_ip_number_masked(self, obj: Employee) -> str | None:
        return mask(obj.esi_ip_number)

    def get_aadhaar_masked(self, obj: Employee) -> str | None:
        return f"XXXX XXXX {obj.aadhaar_last4}" if obj.aadhaar_last4 else None

    def get_login_email(self, obj: Employee) -> str | None:
        return obj.user.email if obj.user_id else None


def _fk(model: type, **kw: Any) -> serializers.SlugRelatedField:
    return serializers.SlugRelatedField(slug_field="public_id", queryset=model.objects.none(), **kw)


class EmployeeWriteSerializer(CompanyFKMixin, serializers.ModelSerializer):
    branch = _fk(Branch)
    department = _fk(Department)
    designation = _fk(Designation)
    grade = _fk(Grade, required=False, allow_null=True)
    cost_centre = _fk(CostCentre, required=False, allow_null=True)
    reporting_manager = _fk(Employee, required=False, allow_null=True)
    pan = serializers.CharField(required=False, allow_blank=True, write_only=True, max_length=10)
    uan = serializers.CharField(required=False, allow_blank=True, write_only=True, max_length=12)
    esi_ip_number = serializers.CharField(
        required=False, allow_blank=True, write_only=True, max_length=10
    )
    employee_code = serializers.CharField(required=False, allow_blank=True, max_length=30)
    login_email = serializers.EmailField(required=False, allow_blank=True, write_only=True)
    send_invite = serializers.BooleanField(required=False, default=True, write_only=True)

    company_fk_fields = {
        "branch": Branch,
        "department": Department,
        "designation": Designation,
        "grade": Grade,
        "cost_centre": CostCentre,
        "reporting_manager": Employee,
    }

    class Meta:
        model = Employee
        fields = [
            "employee_code",
            "first_name",
            "middle_name",
            "last_name",
            "date_of_birth",
            "gender",
            "marital_status",
            "blood_group",
            "nationality",
            "work_email",
            "personal_email",
            "mobile",
            "date_of_joining",
            "probation_end_date",
            "date_of_confirmation",
            "notice_period_days",
            "status",
            "employment_type",
            "branch",
            "department",
            "designation",
            "grade",
            "cost_centre",
            "reporting_manager",
            "pan",
            "aadhaar_last4",
            "uan",
            "esi_ip_number",
            "tax_regime",
            "is_pf_applicable",
            "is_esi_applicable",
            "is_pt_applicable",
            "is_lwf_applicable",
            "is_international_worker",
            "is_disabled_person",
            "login_email",
            "send_invite",
        ]

    def validate_date_of_birth(self, value: dt.date | None) -> dt.date | None:
        if value and value > timezone.localdate() - dt.timedelta(days=365 * 14):
            raise serializers.ValidationError("Employee must be at least 14 years old.")
        return value


class EmployeeUpdateSerializer(EmployeeWriteSerializer):
    class Meta(EmployeeWriteSerializer.Meta):
        fields = [
            f
            for f in EmployeeWriteSerializer.Meta.fields
            if f not in (*services.JOB_FIELDS, "employee_code", "login_email", "send_invite")
        ]


class JobHistorySerializer(serializers.ModelSerializer):
    branch = serializers.SerializerMethodField()
    department = serializers.SerializerMethodField()
    designation = serializers.SerializerMethodField()
    grade = serializers.SerializerMethodField()
    cost_centre = serializers.SerializerMethodField()
    reporting_manager = serializers.SerializerMethodField()

    class Meta:
        model = JobHistory
        fields = [
            "public_id",
            "effective_from",
            "effective_to",
            "event",
            "branch",
            "department",
            "designation",
            "grade",
            "cost_centre",
            "reporting_manager",
            "remarks",
            "created_at",
        ]

    def get_branch(self, o: JobHistory) -> dict[str, Any] | None:
        return ref(o.branch)

    def get_department(self, o: JobHistory) -> dict[str, Any] | None:
        return ref(o.department)

    def get_designation(self, o: JobHistory) -> dict[str, Any] | None:
        return ref(o.designation)

    def get_grade(self, o: JobHistory) -> dict[str, Any] | None:
        return ref(o.grade, "code")

    def get_cost_centre(self, o: JobHistory) -> dict[str, Any] | None:
        return ref(o.cost_centre)

    def get_reporting_manager(self, o: JobHistory) -> dict[str, Any] | None:
        return ref(o.reporting_manager)


class JobChangeSerializer(CompanyFKMixin, serializers.Serializer):
    effective_from = serializers.DateField()
    event = serializers.ChoiceField(
        choices=[c for c in JobHistory.Event.choices if c[0] != JobHistory.Event.JOIN]
    )
    branch = _fk(Branch, required=False)
    department = _fk(Department, required=False)
    designation = _fk(Designation, required=False)
    grade = _fk(Grade, required=False, allow_null=True)
    cost_centre = _fk(CostCentre, required=False, allow_null=True)
    reporting_manager = _fk(Employee, required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True, default="")
    company_fk_fields = EmployeeWriteSerializer.company_fk_fields


# ---------------------------------------------------------------------------- children


class AddressSerializer(serializers.ModelSerializer):
    state = serializers.SlugRelatedField(slug_field="code", queryset=State.objects.all())

    class Meta:
        model = EmployeeAddress
        fields = ["public_id", "kind", "line1", "line2", "city", "state", "pincode"]

    def validate_pincode(self, value: str) -> str:
        if not (value.isdigit() and len(value) == 6):
            raise serializers.ValidationError("Enter a 6-digit PIN code.")
        return value


class EmergencyContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmergencyContact
        fields = ["public_id", "name", "relation", "phone"]


class EducationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Education
        fields = ["public_id", "qualification", "institution", "year_of_passing", "score"]


class ExperienceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Experience
        fields = ["public_id", "employer", "designation", "from_date", "to_date"]

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs.get("to_date") and attrs["to_date"] < attrs.get("from_date", attrs["to_date"]):
            raise serializers.ValidationError({"to_date": "Must be after the start date."})
        return attrs


class FamilyMemberSerializer(serializers.ModelSerializer):
    class Meta:
        model = FamilyMember
        fields = ["public_id", "name", "relation", "date_of_birth", "gender", "is_dependent"]


class BankAccountSerializer(serializers.ModelSerializer):
    account_number = serializers.CharField(write_only=True, max_length=20)
    account_number_masked = serializers.SerializerMethodField()

    class Meta:
        model = BankAccount
        fields = [
            "public_id",
            "account_number",
            "account_number_masked",
            "ifsc",
            "bank_name",
            "account_holder_name",
            "is_primary",
        ]

    def get_account_number_masked(self, obj: BankAccount) -> str | None:
        return mask(obj.account_number)


ALLOWED_DOC_TYPES = {
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".docx": (b"PK\x03\x04",),
}
MAX_DOC_BYTES = 10 * 1024 * 1024


class DocumentSerializer(serializers.ModelSerializer):
    file = serializers.FileField(write_only=True)

    class Meta:
        model = EmployeeDocument
        fields = [
            "public_id",
            "doc_type",
            "title",
            "file",
            "original_name",
            "content_type",
            "size_bytes",
            "expiry_date",
            "verification_status",
            "visible_to_employee",
            "created_at",
        ]
        read_only_fields = ["original_name", "content_type", "size_bytes", "verification_status"]

    def validate_file(self, upload: Any) -> Any:
        ext = PurePath(upload.name).suffix.lower()
        if ext not in ALLOWED_DOC_TYPES:
            raise serializers.ValidationError("Allowed types: PDF, PNG, JPG, DOCX.")
        if upload.size > MAX_DOC_BYTES:
            raise serializers.ValidationError("File must be 10 MB or smaller.")
        head = upload.read(8)
        upload.seek(0)
        if not any(head.startswith(sig) for sig in ALLOWED_DOC_TYPES[ext]):
            raise serializers.ValidationError("File content does not match its extension.")
        return upload


# ============================================================================ views


class EmployeeViewSet(
    CompanyContextMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_module = "employee"
    lookup_field = "public_id"
    http_method_names = ["get", "post", "patch"]

    def get_permission_code(self, request: Request) -> str | None:
        if self.action == "job_history":
            return "job_history.view" if request.method == "GET" else "job_history.create"
        if self.action == "sensitive":
            return "employee.view_sensitive"
        if self.action == "create_login":
            return "employee.edit"
        return super().get_permission_code(request)

    def get_queryset(self) -> QuerySet[Employee]:
        req = self.request
        company = self.require_company(req)
        code = self.get_permission_code(req) or "employee.view"
        qs = employees_for(req.user.pk, company.pk, req.perms, code)
        qs = qs.select_related(
            "branch",
            "department",
            "designation",
            "grade",
            "cost_centre",
            "reporting_manager",
            "user",
        )
        if self.action != "list":
            return qs
        p = req.query_params
        if q := p.get("q"):
            qs = qs.filter(
                Q(employee_code__icontains=q)
                | Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(work_email__icontains=q)
            )
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        for field in ("branch", "department", "designation", "reporting_manager"):
            if p.get(field):
                qs = qs.filter(**{f"{field}__public_id": p[field]})
        ordering = p.get("ordering", "employee_code")
        allowed = {
            "employee_code",
            "first_name",
            "date_of_joining",
            "-date_of_joining",
            "-employee_code",
            "-first_name",
        }
        return qs.order_by(ordering if ordering in allowed else "employee_code")

    def get_serializer_class(self) -> type[serializers.BaseSerializer]:
        if self.action == "list":
            return EmployeeListSerializer
        if self.action == "create":
            return EmployeeWriteSerializer
        if self.action in ("update", "partial_update"):
            return EmployeeUpdateSerializer
        return EmployeeDetailSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("status", str, description="comma-separated"),
            OpenApiParameter("branch", str),
            OpenApiParameter("department", str),
            OpenApiParameter("designation", str),
            OpenApiParameter("reporting_manager", str),
            OpenApiParameter("ordering", str),
        ]
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @extend_schema(request=EmployeeWriteSerializer, responses={201: EmployeeDetailSerializer})
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        s = EmployeeWriteSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        data = dict(s.validated_data)
        login_email = data.pop("login_email", "") or None
        send_invite = data.pop("send_invite", True)
        employee = services.create_employee(
            self.require_company(request), data, login_email=login_email, send_invite=send_invite
        )
        return Response(EmployeeDetailSerializer(employee).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=EmployeeUpdateSerializer, responses=EmployeeDetailSerializer)
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        employee = self.get_object()
        s = EmployeeUpdateSerializer(
            employee, data=request.data, partial=True, context=self.get_serializer_context()
        )
        s.is_valid(raise_exception=True)
        employee = services.update_employee(employee, dict(s.validated_data))
        return Response(EmployeeDetailSerializer(employee).data)

    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self.partial_update(request, *args, **kwargs)

    @extend_schema(methods=["GET"], responses=JobHistorySerializer(many=True))
    @extend_schema(
        methods=["POST"], request=JobChangeSerializer, responses={201: JobHistorySerializer}
    )
    @action(detail=True, methods=["get", "post"], url_path="job-history")
    def job_history(self, request: Request, public_id: str | None = None) -> Response:
        employee = self.get_object()
        if request.method == "GET":
            rows = JobHistory.objects.filter(employee=employee).select_related(
                "branch", "department", "designation", "grade", "cost_centre", "reporting_manager"
            )
            return Response(JobHistorySerializer(rows, many=True).data)
        s = JobChangeSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        data = dict(s.validated_data)
        row = services.change_job(
            employee,
            effective_from=data.pop("effective_from"),
            event=data.pop("event"),
            remarks=data.pop("remarks", ""),
            changes=data,
        )
        return Response(JobHistorySerializer(row).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def sensitive(self, request: Request, public_id: str | None = None) -> Response:
        return Response(services.reveal_sensitive(self.get_object()))

    @extend_schema(
        request=inline_serializer(
            "CreateLogin",
            {
                "email": serializers.EmailField(),
                "send_invite": serializers.BooleanField(default=True),
            },
        ),
        responses=EmployeeDetailSerializer,
    )
    @action(detail=True, methods=["post"], url_path="create-login")
    def create_login(self, request: Request, public_id: str | None = None) -> Response:
        employee = self.get_object()
        if employee.user_id:
            return error_response("conflict", "Employee already has a login.", 409)
        email = str(request.data.get("email") or employee.work_email or "")
        if not email:
            return error_response("invalid", "Email is required.", 400, {"email": ["Required."]})
        with transaction.atomic():
            services.create_login(
                employee, email, send_invite=bool(request.data.get("send_invite", True))
            )
        return Response(EmployeeDetailSerializer(employee).data)


class EmployeeChildViewSet(CompanyContextMixin, viewsets.ModelViewSet):
    """Base for /employees/{employee_id}/<child>/ resources."""

    permission_module = "employee"
    action_permissions = {
        "create": "edit",
        "update": "edit",
        "partial_update": "edit",
        "destroy": "edit",
    }
    lookup_field = "public_id"
    pagination_class = None
    model: type

    def get_employee(self) -> Employee:
        if not hasattr(self, "_employee"):
            req = self.request
            company = self.require_company(req)
            code = self.get_permission_code(req) or f"{self.permission_module}.view"
            qs = employees_for(req.user.pk, company.pk, req.perms, code)
            employee = qs.filter(public_id=self.kwargs["employee_id"]).first()
            if employee is None:
                raise Http404
            self._employee = employee
        return self._employee

    def get_queryset(self) -> QuerySet:
        return self.model.objects.filter(employee=self.get_employee())

    def perform_create(self, serializer: Any) -> None:
        emp = self.get_employee()
        obj = serializer.save(employee=emp, tenant_id=emp.tenant_id, company_id=emp.company_id)
        audit.record("create", obj, after=audit.snapshot(obj))

    def perform_update(self, serializer: Any) -> None:
        before = audit.snapshot(serializer.instance)
        obj = serializer.save()
        audit.record("update", obj, before=before, after=audit.snapshot(obj))

    def perform_destroy(self, instance: Any) -> None:
        audit.record("delete", instance, before=audit.snapshot(instance))
        instance.delete()


class AddressViewSet(EmployeeChildViewSet):
    model = EmployeeAddress
    serializer_class = AddressSerializer


class EmergencyContactViewSet(EmployeeChildViewSet):
    model = EmergencyContact
    serializer_class = EmergencyContactSerializer


class EducationViewSet(EmployeeChildViewSet):
    model = Education
    serializer_class = EducationSerializer


class ExperienceViewSet(EmployeeChildViewSet):
    model = Experience
    serializer_class = ExperienceSerializer


class FamilyMemberViewSet(EmployeeChildViewSet):
    model = FamilyMember
    serializer_class = FamilyMemberSerializer


class BankAccountViewSet(EmployeeChildViewSet):
    model = BankAccount
    serializer_class = BankAccountSerializer

    def perform_create(self, serializer: Any) -> None:
        serializer.instance = services.save_bank_account(
            self.get_employee(), dict(serializer.validated_data)
        )

    def perform_update(self, serializer: Any) -> None:
        serializer.instance = services.save_bank_account(
            self.get_employee(), dict(serializer.validated_data), instance=serializer.instance
        )


class DocumentViewSet(EmployeeChildViewSet):
    model = EmployeeDocument
    serializer_class = DocumentSerializer
    permission_module = "document"
    action_permissions = {
        "update": "edit",
        "partial_update": "edit",
        "destroy": "delete",
        "download": "view",
        "verify": "verify",
    }
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    http_method_names = ["get", "post", "patch", "delete"]

    def get_queryset(self) -> QuerySet[EmployeeDocument]:
        qs = super().get_queryset()
        if self.get_employee().user_id == self.request.user.pk:
            qs = qs.filter(visible_to_employee=True)
        return qs

    def perform_create(self, serializer: Any) -> None:
        upload = serializer.validated_data["file"]
        emp = self.get_employee()
        # Multipart forms drop unchecked booleans (DRF reads them as False): default to
        # visible, and an employee's own uploads are always visible to them.
        visible = "visible_to_employee" not in self.request.data or serializer.validated_data.get(
            "visible_to_employee", True
        )
        obj = serializer.save(
            visible_to_employee=visible or emp.user_id == self.request.user.pk,
            employee=emp,
            tenant_id=emp.tenant_id,
            company_id=emp.company_id,
            original_name=upload.name[:200],
            content_type=getattr(upload, "content_type", "") or "",
            size_bytes=upload.size,
        )
        audit.record("create", obj, after=audit.snapshot(obj))

    @extend_schema(responses=inline_serializer("DocUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def download(self, request: Request, employee_id: str, public_id: str) -> Response:
        doc = self.get_object()
        audit.record("download", doc)
        return Response({"url": doc.file.url})

    @extend_schema(
        request=inline_serializer(
            "VerifyDoc", {"status": serializers.ChoiceField(choices=["verified", "rejected"])}
        ),
        responses=DocumentSerializer,
    )
    @action(detail=True, methods=["post"])
    def verify(self, request: Request, employee_id: str, public_id: str) -> Response:
        doc = self.get_object()
        value = request.data.get("status")
        if value not in ("verified", "rejected"):
            return error_response("invalid", "Status must be verified or rejected.", 400)
        before = audit.snapshot(doc)
        doc.verification_status = value
        doc.save(update_fields=["verification_status", "updated_at"])
        audit.record("update", doc, before=before, after=audit.snapshot(doc))
        return Response(DocumentSerializer(doc).data)


# ---------------------------------------------------------------------------- org chart


class OrgChartView(CompanyContextMixin, APIView):
    """Flat node list (the client builds the tree): cheap for thousands of employees."""

    permission_module = "org_chart"

    @extend_schema(
        responses=inline_serializer(
            "OrgChartNode",
            {
                "id": serializers.UUIDField(),
                "manager_id": serializers.UUIDField(allow_null=True),
                "name": serializers.CharField(),
                "employee_code": serializers.CharField(),
                "designation": serializers.CharField(),
                "department": serializers.CharField(),
                "branch": serializers.CharField(),
                "direct_reports": serializers.IntegerField(),
            },
            many=True,
        )
    )
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        active = ("active", "probation", "notice")
        rows = (
            Employee.objects.filter(company=company, status__in=active)
            .annotate(reports=Count("direct_reports", filter=Q(direct_reports__status__in=active)))
            .values(
                "public_id",
                "reporting_manager__public_id",
                "first_name",
                "middle_name",
                "last_name",
                "employee_code",
                "designation__name",
                "department__name",
                "branch__name",
                "reports",
            )
        )
        nodes = [
            {
                "id": r["public_id"],
                "manager_id": r["reporting_manager__public_id"],
                "name": " ".join(
                    p for p in (r["first_name"], r["middle_name"], r["last_name"]) if p
                ),
                "employee_code": r["employee_code"],
                "designation": r["designation__name"],
                "department": r["department__name"],
                "branch": r["branch__name"],
                "direct_reports": r["reports"],
            }
            for r in rows
        ]
        return Response(nodes)


# ---------------------------------------------------------------------------- ESS


class ProfileChangeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProfileChangeRequest
        fields = ["public_id", "changes", "previous", "reason", "status", "created_at"]
        read_only_fields = ["previous", "status", "created_at"]

    def validate_changes(self, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict) or not value:
            raise serializers.ValidationError("Provide at least one field to change.")
        unknown = set(value) - set(ProfileChangeRequest.EDITABLE_FIELDS)
        if unknown:
            raise serializers.ValidationError(f"Not editable here: {', '.join(sorted(unknown))}")
        if value.get("personal_email"):
            serializers.EmailField().run_validation(value["personal_email"])
        if value.get("mobile"):
            digits = str(value["mobile"]).replace("+91", "").replace(" ", "")
            if not (digits.isdigit() and len(digits) == 10):
                raise serializers.ValidationError({"mobile": "Enter a 10-digit mobile number."})
        return value


def _my_employee(request: Request) -> Employee:
    employee = (
        Employee.objects.filter(user=request.user)
        .select_related(
            "branch",
            "department",
            "designation",
            "grade",
            "cost_centre",
            "reporting_manager",
            "user",
        )
        .first()
    )
    if employee is None:
        raise Http404("No employee profile is linked to this login.")
    return employee


class MyProfileView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        emp = _my_employee(request)
        return Response(
            {
                "employee": EmployeeDetailSerializer(emp).data,
                "addresses": AddressSerializer(emp.addresses.all(), many=True).data,
                "emergency_contacts": EmergencyContactSerializer(
                    emp.emergency_contacts.all(), many=True
                ).data,
                "family": FamilyMemberSerializer(emp.family.all(), many=True).data,
                "education": EducationSerializer(emp.education.all(), many=True).data,
                "experience": ExperienceSerializer(emp.experience.all(), many=True).data,
                "bank_accounts": BankAccountSerializer(emp.bank_accounts.all(), many=True).data,
                "documents": DocumentSerializer(
                    emp.documents.filter(visible_to_employee=True), many=True
                ).data,
                "job_history": JobHistorySerializer(
                    emp.job_history.select_related(
                        "branch",
                        "department",
                        "designation",
                        "grade",
                        "cost_centre",
                        "reporting_manager",
                    ),
                    many=True,
                ).data,
                "ctc": None,  # salary structure arrives in Phase 3
                "editable_fields": list(ProfileChangeRequest.EDITABLE_FIELDS),
            }
        )


class MyProfileChangeViewSet(
    CompanyContextMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = ProfileChangeSerializer
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[ProfileChangeRequest]:
        return ProfileChangeRequest.objects.filter(employee__user=self.request.user)

    def perform_create(self, serializer: Any) -> None:
        employee = _my_employee(self.request)
        try:
            serializer.instance = services.request_profile_change(
                employee,
                self.request.user,
                serializer.validated_data["changes"],
                serializer.validated_data.get("reason", ""),
            )
        except workflows.WorkflowError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    @extend_schema(request=None, responses=ProfileChangeSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        pcr = self.get_object()
        from django.contrib.contenttypes.models import ContentType

        from apps.core.models import ApprovalRequest

        req = ApprovalRequest.objects.filter(
            content_type=ContentType.objects.get_for_model(pcr),
            object_id=pcr.pk,
            status=ApprovalRequest.Status.PENDING,
        ).first()
        if req is None:
            return error_response("invalid", "Only pending requests can be cancelled.", 400)
        try:
            workflows.cancel(req, actor=request.user)
        except (workflows.WorkflowError, DjangoValidationError) as exc:
            return error_response("workflow", str(exc), 400)
        pcr.status = ProfileChangeRequest.Status.CANCELLED
        pcr.save(update_fields=["status", "updated_at"])
        return Response(ProfileChangeSerializer(pcr).data)


# ============================================================================ transfers
def transfer_json(t: TransferRequest) -> dict[str, Any]:
    e = t.employee
    return {
        "public_id": str(t.public_id),
        "employee": {
            "public_id": str(e.public_id),
            "name": e.full_name,
            "employee_code": e.employee_code,
        },
        "from_branch": e.branch.name if t.status == "pending" else None,
        "to_branch": {"public_id": str(t.to_branch.public_id), "name": t.to_branch.name},
        "to_department": (
            {"public_id": str(t.to_department.public_id), "name": t.to_department.name}
            if t.to_department
            else None
        ),
        "to_designation": (
            {"public_id": str(t.to_designation.public_id), "name": t.to_designation.name}
            if t.to_designation
            else None
        ),
        "to_manager": (
            {"public_id": str(t.to_manager.public_id), "name": t.to_manager.full_name}
            if t.to_manager
            else None
        ),
        "effective_from": t.effective_from,
        "reason": t.reason,
        "status": t.status,
        "letter_id": str(t.letter_id) if t.letter_id else None,
        "created_at": t.created_at,
    }


class TransferViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "job_history"
    lookup_field = "public_id"
    action_permissions = {"create": "create"}

    def get_queryset(self) -> QuerySet[TransferRequest]:
        company = self.require_company(self.request)
        allowed = employees_for(
            self.request.user.pk, company.pk, self.request.perms, "job_history.view"
        )
        qs = TransferRequest.objects.filter(company=company, employee__in=allowed).select_related(
            "employee__branch", "to_branch", "to_department", "to_designation", "to_manager"
        )
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status__in=s.split(","))
        if emp := self.request.query_params.get("employee"):
            qs = qs.filter(employee__public_id=emp)
        return qs.order_by("-created_at")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(
        parameters=[OpenApiParameter("status", str), OpenApiParameter("employee", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([transfer_json(t) for t in page or []])

    @extend_schema(
        request=inline_serializer(
            "TransferIn",
            {
                "employee": serializers.UUIDField(),
                "to_branch": serializers.UUIDField(),
                "to_department": serializers.UUIDField(required=False),
                "to_designation": serializers.UUIDField(required=False),
                "to_manager": serializers.UUIDField(required=False),
                "effective_from": serializers.DateField(),
                "reason": serializers.CharField(),
            },
        ),
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        company = self.require_company(request)
        employee = (
            employees_for(request.user.pk, company.pk, request.perms, "job_history.create")
            .filter(public_id=request.data.get("employee"))
            .first()
        )
        if employee is None:
            raise Http404
        d = request.data

        def fk(model: Any, key: str, required: bool = False) -> Any:
            value = d.get(key)
            if value in (None, ""):
                if required:
                    raise serializers.ValidationError({key: "Required."})
                return None
            obj = model.objects.filter(company=company, public_id=value).first()
            if obj is None:
                raise serializers.ValidationError({key: "Unknown."})
            return obj

        try:
            effective = dt.date.fromisoformat(str(d.get("effective_from")))
        except ValueError as exc:
            raise serializers.ValidationError({"effective_from": "Use YYYY-MM-DD."}) from exc
        if not str(d.get("reason", "")).strip():
            raise serializers.ValidationError({"reason": "Give a reason."})
        tr = services.request_transfer(
            employee,
            {
                "to_branch": fk(Branch, "to_branch", True),
                "to_department": fk(Department, "to_department"),
                "to_designation": fk(Designation, "to_designation"),
                "to_manager": fk(Employee, "to_manager"),
                "effective_from": effective,
                "reason": str(d.get("reason"))[:500],
            },
            request.user,
        )
        return Response(transfer_json(tr), status=status.HTTP_201_CREATED)


# ============================================================================ celebrations
class CelebrationsView(CompanyContextMixin, APIView):
    """Upcoming birthdays (day and month only, for people who share them) and work anniversaries
    in the active company. Any member of the company can see it."""

    @extend_schema(parameters=[OpenApiParameter("days", int)], responses={200: dict})
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        try:
            days = max(1, min(60, int(request.query_params.get("days") or 14)))
        except ValueError:
            days = 14
        return Response(services.celebrations(company, timezone.localdate(), days))
