"""Platform-layer API: notifications, approvals inbox + workflow config, audit log, roles and
user access, bulk imports, platform tenant management."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import HttpResponse
from django.utils import timezone
from django.utils.text import slugify
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit, imports, notifications, workflows
from apps.core.api.auth import password_set_link
from apps.core.api.base import CompanyContextMixin, error_response
from apps.core.models import (
    ApprovalRequest,
    ApprovalStep,
    ApprovalWorkflow,
    AuditLog,
    ImportJob,
    Notification,
    Role,
    RoleAssignment,
    Tenant,
    User,
)
from apps.org.models import Branch, Department

# =============================================================================== notifications


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["public_id", "template_code", "title", "body", "link", "created_at", "read_at"]


class NotificationViewSet(CompanyContextMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = NotificationSerializer
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[Notification]:
        qs = Notification.objects.filter(
            user=self.request.user, channel=Notification.Channel.IN_APP
        )
        if self.request.query_params.get("unread") == "true":
            qs = qs.filter(read_at__isnull=True)
        return qs

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post"])
    def read(self, request: Request, public_id: str | None = None) -> Response:
        n = self.get_object()
        if n.read_at is None:
            n.read_at = timezone.now()
            n.save(update_fields=["read_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=None, responses={204: None})
    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request: Request) -> Response:
        self.get_queryset().filter(read_at__isnull=True).update(read_at=timezone.now())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        responses=inline_serializer("UnreadCount", {"count": serializers.IntegerField()})
    )
    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request: Request) -> Response:
        return Response({"count": self.get_queryset().filter(read_at__isnull=True).count()})


# =============================================================================== approvals


class ApprovalActionSerializer(serializers.Serializer):
    step_index = serializers.IntegerField()
    actor = serializers.CharField(source="actor.email")
    actor_name = serializers.CharField(source="actor.full_name")
    action = serializers.CharField()
    comment = serializers.CharField()
    acted_at = serializers.DateTimeField()


class ApprovalRequestSerializer(serializers.ModelSerializer):
    requester_name = serializers.SerializerMethodField()
    actions = ApprovalActionSerializer(many=True, read_only=True)
    can_act = serializers.SerializerMethodField()
    object_summary = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalRequest
        fields = [
            "public_id",
            "module",
            "title",
            "status",
            "amount",
            "requester_name",
            "created_at",
            "decided_at",
            "due_at",
            "current_step",
            "steps",
            "actions",
            "can_act",
            "object_summary",
        ]

    def get_requester_name(self, obj: ApprovalRequest) -> str:
        return obj.requester.full_name or obj.requester.email

    def get_can_act(self, obj: ApprovalRequest) -> bool:
        return workflows.can_act(obj, self.context["request"].user)

    def get_object_summary(self, obj: ApprovalRequest) -> dict[str, Any]:
        model = obj.content_type.model_class()
        instance = model._base_manager.filter(pk=obj.object_id).first() if model else None
        summarise = getattr(instance, "approval_summary", None)
        return summarise() if callable(summarise) else {}


class ApprovalDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["approve", "reject"])
    comment = serializers.CharField(required=False, allow_blank=True, default="")


class ApprovalViewSet(CompanyContextMixin, viewsets.ReadOnlyModelViewSet):
    """`?box=inbox` (default): waiting for me. `?box=mine`: submitted by me.
    `?box=all`: everything in the company (needs approval.view)."""

    serializer_class = ApprovalRequestSerializer
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[ApprovalRequest]:
        user = self.request.user
        box = self.request.query_params.get("box", "inbox")
        base = ApprovalRequest.objects.select_related("requester", "content_type").prefetch_related(
            "actions__actor"
        )
        if self.action == "retrieve" or self.action in ("act", "cancel"):
            visible = (
                Q(requester=user)
                | Q(current_approver_ids__contains=[user.pk])
                | Q(actions__actor=user)
            )
            if self.request.perms.has("approval.view"):
                visible |= Q(company=self.request.company)
            return base.filter(visible).distinct()
        if box == "mine":
            return base.filter(requester=user)
        if box == "all":
            if not self.request.perms.has("approval.view"):
                return base.none()
            return base.filter(company=self.request.company)
        return base.filter(
            status=ApprovalRequest.Status.PENDING, current_approver_ids__contains=[user.pk]
        )

    @extend_schema(request=ApprovalDecisionSerializer, responses=ApprovalRequestSerializer)
    @action(detail=True, methods=["post"])
    def act(self, request: Request, public_id: str | None = None) -> Response:
        req = self.get_object()
        s = ApprovalDecisionSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            req = workflows.act(
                req,
                actor=request.user,
                decision=s.validated_data["decision"],
                comment=s.validated_data["comment"],
            )
        except workflows.WorkflowError as exc:
            return error_response("workflow", str(exc), 400)
        return Response(self.get_serializer(req).data)

    @extend_schema(request=None, responses=ApprovalRequestSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        try:
            req = workflows.cancel(self.get_object(), actor=request.user)
        except workflows.WorkflowError as exc:
            return error_response("workflow", str(exc), 400)
        return Response(self.get_serializer(req).data)


class ApprovalStepSerializer(serializers.ModelSerializer):
    role = serializers.SlugRelatedField(
        slug_field="code", queryset=Role.objects.all(), required=False, allow_null=True
    )
    user = serializers.SlugRelatedField(
        slug_field="public_id", queryset=User.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = ApprovalStep
        fields = ["sequence", "approver_type", "role", "user", "sla_hours"]

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["approver_type"] == "role" and not attrs.get("role"):
            raise serializers.ValidationError({"role": "Required for role approvers."})
        if attrs["approver_type"] == "user" and not attrs.get("user"):
            raise serializers.ValidationError({"user": "Required for user approvers."})
        return attrs


class ApprovalWorkflowSerializer(serializers.ModelSerializer):
    steps = ApprovalStepSerializer(many=True)

    class Meta:
        model = ApprovalWorkflow
        fields = ["public_id", "module", "name", "min_amount", "is_active", "steps"]

    def validate_steps(self, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not steps:
            raise serializers.ValidationError("At least one step is required.")
        seqs = [s["sequence"] for s in steps]
        if len(set(seqs)) != len(seqs):
            raise serializers.ValidationError("Step sequences must be unique.")
        return steps

    def _save_steps(self, workflow: ApprovalWorkflow, steps: list[dict[str, Any]]) -> None:
        workflow.steps.all().delete()
        for step in steps:
            ApprovalStep.objects.create(workflow=workflow, **step)

    @transaction.atomic
    def create(self, validated_data: dict[str, Any]) -> ApprovalWorkflow:
        steps = validated_data.pop("steps")
        workflow = ApprovalWorkflow.objects.create(**validated_data)
        self._save_steps(workflow, steps)
        return workflow

    @transaction.atomic
    def update(
        self, instance: ApprovalWorkflow, validated_data: dict[str, Any]
    ) -> ApprovalWorkflow:
        steps = validated_data.pop("steps", None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        instance.save()
        if steps is not None:
            self._save_steps(instance, steps)
        return instance


class ApprovalWorkflowViewSet(CompanyContextMixin, viewsets.ModelViewSet):
    serializer_class = ApprovalWorkflowSerializer
    permission_module = "workflow"
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[ApprovalWorkflow]:
        return ApprovalWorkflow.objects.filter(
            company=self.require_company(self.request)
        ).prefetch_related("steps__role", "steps__user")

    def perform_create(self, serializer: Any) -> None:
        company = self.require_company(self.request)
        wf = serializer.save(company=company, tenant_id=company.tenant_id)
        audit.record("create", wf, after=serializer.data)

    def perform_update(self, serializer: Any) -> None:
        wf = serializer.save()
        audit.record("update", wf, after=serializer.data)

    def perform_destroy(self, instance: ApprovalWorkflow) -> None:
        audit.record("delete", instance)
        instance.is_active = False  # keep history for requests that used it
        instance.save(update_fields=["is_active"])


# =============================================================================== audit log


class AuditLogSerializer(serializers.ModelSerializer):
    actor_email = serializers.CharField(source="actor.email", default=None)

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "at",
            "actor_email",
            "action",
            "object_type",
            "object_id",
            "object_repr",
            "before",
            "after",
            "ip",
            "request_id",
        ]


class AuditLogViewSet(CompanyContextMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = AuditLogSerializer
    permission_module = "audit"

    @extend_schema(
        parameters=[
            OpenApiParameter("object_type", str),
            OpenApiParameter("object_id", str),
            OpenApiParameter("action", str),
            OpenApiParameter("actor", str, description="actor email"),
        ]
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    def get_queryset(self) -> QuerySet[AuditLog]:
        company = self.require_company(self.request)
        qs = AuditLog.objects.select_related("actor").filter(
            Q(company_id=company.pk) | Q(company_id__isnull=True)
        )
        params = self.request.query_params
        for field in ("object_type", "object_id", "action"):
            if params.get(field):
                qs = qs.filter(**{field: params[field]})
        if params.get("actor"):
            qs = qs.filter(actor__email__iexact=params["actor"])
        return qs


# =============================================================================== roles / access


class RoleSerializer(serializers.ModelSerializer):
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = ["code", "name", "description", "is_system", "default_scope", "permissions"]

    def get_permissions(self, obj: Role) -> list[str]:
        return [p.code for p in obj.permissions.all()]


class RoleViewSet(CompanyContextMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = RoleSerializer
    permission_module = "role"
    lookup_field = "code"

    def get_queryset(self) -> QuerySet[Role]:
        return Role.objects.filter(
            Q(tenant__isnull=True) | Q(tenant_id=self.request.user.tenant_id)
        ).prefetch_related("permissions")


class RoleAssignmentSerializer(serializers.ModelSerializer):
    user = serializers.SlugRelatedField(slug_field="public_id", queryset=User.objects.none())
    user_email = serializers.CharField(source="user.email", read_only=True)
    role = serializers.SlugRelatedField(slug_field="code", queryset=Role.objects.none())
    branch = serializers.SlugRelatedField(
        slug_field="public_id", queryset=Branch.objects.none(), required=False, allow_null=True
    )
    department = serializers.SlugRelatedField(
        slug_field="public_id", queryset=Department.objects.none(), required=False, allow_null=True
    )

    class Meta:
        model = RoleAssignment
        fields = [
            "public_id",
            "user",
            "user_email",
            "role",
            "scope",
            "branch",
            "department",
            "valid_from",
            "valid_to",
        ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

        request = self.context.get("request")
        company = getattr(request, "company", None)
        if company is not None:
            self.fields["user"].queryset = User.objects.filter(tenant_id=company.tenant_id)
            self.fields["role"].queryset = Role.objects.filter(
                Q(tenant__isnull=True) | Q(tenant_id=company.tenant_id)
            )
            self.fields["branch"].queryset = Branch.objects.filter(company=company)
            self.fields["department"].queryset = Department.objects.filter(company=company)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        scope = attrs.get("scope", "company")
        if scope == "branch" and not attrs.get("branch"):
            raise serializers.ValidationError({"branch": "Required for branch scope."})
        if scope == "department" and not attrs.get("department"):
            raise serializers.ValidationError({"department": "Required for department scope."})
        return attrs


class RoleAssignmentViewSet(
    CompanyContextMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = RoleAssignmentSerializer
    permission_module = "user"
    action_permissions = {"create": "edit", "destroy": "edit"}
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[RoleAssignment]:
        qs = RoleAssignment.objects.filter(company=self.require_company(self.request))
        if self.request.query_params.get("user"):
            qs = qs.filter(user__public_id=self.request.query_params["user"])
        return qs.select_related("user", "role", "branch", "department")

    def perform_create(self, serializer: Any) -> None:
        company = self.require_company(self.request)
        if serializer.validated_data["role"].code == "company_admin" and not self.request.perms.has(
            "role.edit"
        ):
            raise serializers.ValidationError({"role": "Only company admins can grant this role."})
        ra = serializer.save(company=company, tenant_id=company.tenant_id)
        audit.record("grant_role", ra, after=audit.snapshot(ra))

    def perform_destroy(self, instance: RoleAssignment) -> None:
        if instance.user_id == self.request.user.pk and instance.role.code == "company_admin":
            raise serializers.ValidationError("You cannot remove your own admin role.")
        audit.record("revoke_role", instance, before=audit.snapshot(instance))
        instance.delete()


class UserAccessViewSet(CompanyContextMixin, viewsets.ReadOnlyModelViewSet):
    """Users of this organisation who hold any role in the active company."""

    permission_module = "user"
    lookup_field = "public_id"

    class _S(serializers.ModelSerializer):
        roles = serializers.SerializerMethodField()

        class Meta:
            model = User
            fields = ["public_id", "email", "full_name", "is_active", "last_login", "roles"]

        def get_roles(self, obj: User) -> list[dict[str, Any]]:
            company = self.context["request"].company
            return [
                {
                    "public_id": str(a.public_id),
                    "role": a.role.code,
                    "role_name": a.role.name,
                    "scope": a.scope,
                }
                for a in obj.role_assignments.all()
                if a.company_id == company.pk
            ]

    serializer_class = _S

    def get_queryset(self) -> QuerySet[User]:
        company = self.require_company(self.request)
        qs = User.objects.filter(
            tenant_id=company.tenant_id, role_assignments__company=company
        ).distinct()
        if q := self.request.query_params.get("q"):
            qs = qs.filter(Q(email__icontains=q) | Q(full_name__icontains=q))
        return qs.prefetch_related("role_assignments__role").order_by("email")

    @extend_schema(request=None, responses={202: None})
    @action(detail=True, methods=["post"], url_path="send-password-reset")
    def send_password_reset(self, request: Request, public_id: str | None = None) -> Response:
        if not request.perms.has("user.reset_password"):
            return error_response("permission_denied", "Not allowed.", 403)
        user = self.get_object()
        notifications.send_email_now(
            [user.email],
            "Set your password",
            f"Set your password here:\n\n{password_set_link(user)}",
        )
        audit.record("password_reset_sent", user)
        return Response(status=status.HTTP_202_ACCEPTED)


# =============================================================================== imports


class ImportJobSerializer(serializers.ModelSerializer):
    has_error_file = serializers.SerializerMethodField()

    class Meta:
        model = ImportJob
        fields = [
            "public_id",
            "kind",
            "original_name",
            "status",
            "total_rows",
            "success_rows",
            "error_rows",
            "errors",
            "message",
            "created_at",
            "finished_at",
            "has_error_file",
        ]

    def get_has_error_file(self, obj: ImportJob) -> bool:
        return bool(obj.error_file)


class ImportJobViewSet(
    CompanyContextMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = ImportJobSerializer
    permission_module = "import"
    lookup_field = "public_id"
    parser_classes = [MultiPartParser, FormParser]
    action_permissions = {"kinds": "view", "template": "view", "error_file": "view"}

    ALLOWED_EXTENSIONS = (".xlsx", ".csv")
    MAX_BYTES = 10 * 1024 * 1024

    def get_queryset(self) -> QuerySet[ImportJob]:
        return ImportJob.objects.filter(company=self.require_company(self.request))

    @extend_schema(
        request=inline_serializer(
            "ImportUpload", {"kind": serializers.CharField(), "file": serializers.FileField()}
        ),
        responses={202: ImportJobSerializer},
    )
    def create(self, request: Request) -> Response:
        company = self.require_company(request)
        kind = str(request.data.get("kind", ""))
        upload = request.FILES.get("file")
        try:
            imports.get_importer(kind)
        except KeyError:
            return error_response("invalid", "Unknown import type.", 400, {"kind": ["Unknown."]})
        if upload is None:
            return error_response("invalid", "Choose a file.", 400, {"file": ["Required."]})
        name = upload.name or ""
        if (
            not name.lower().endswith(self.ALLOWED_EXTENSIONS)
            or (upload.size or 0) > self.MAX_BYTES
        ):
            return error_response(
                "invalid", "Upload an .xlsx or .csv file up to 10 MB.", 400, {"file": ["Invalid."]}
            )
        job = ImportJob.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            kind=kind,
            file=upload,
            original_name=name[:200],
        )
        audit.record("create", job, after={"kind": kind, "file": name})
        from apps.core.tasks import run_import

        transaction.on_commit(lambda: run_import.delay(job.pk))
        return Response(self.get_serializer(job).data, status=status.HTTP_202_ACCEPTED)

    @extend_schema(
        responses=inline_serializer(
            "ImportKind",
            {"kind": serializers.CharField(), "title": serializers.CharField()},
            many=True,
        )
    )
    @action(detail=False, methods=["get"])
    def kinds(self, request: Request) -> Response:
        return Response(imports.available())

    @extend_schema(
        responses={
            (200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"): bytes
        }
    )
    @action(detail=False, methods=["get"], url_path=r"templates/(?P<kind>[a-z_]+)")
    def template(self, request: Request, kind: str) -> HttpResponse:
        try:
            content = imports.template_workbook(kind)
        except KeyError:
            return HttpResponse(status=404)
        response = HttpResponse(
            content,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="{kind}-template.xlsx"'
        return response

    @extend_schema(responses=inline_serializer("FileUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"], url_path="error-file")
    def error_file(self, request: Request, public_id: str | None = None) -> Response:
        job = self.get_object()
        if not job.error_file:
            return error_response("not_found", "No error report for this import.", 404)
        return Response({"url": job.error_file.url})


# =============================================================================== platform


class IsPlatformAdmin(permissions.BasePermission):
    def has_permission(self, request: Request, view: Any) -> bool:
        return bool(
            request.user and request.user.is_authenticated and request.user.is_platform_admin
        )


class TenantSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(write_only=True)
    admin_email = serializers.EmailField(write_only=True)
    admin_name = serializers.CharField(write_only=True)
    company_count = serializers.SerializerMethodField()

    class Meta:
        model = Tenant
        fields = [
            "public_id",
            "name",
            "slug",
            "status",
            "created_at",
            "company_name",
            "admin_email",
            "admin_name",
            "company_count",
        ]
        read_only_fields = ["slug", "created_at"]

    def get_company_count(self, obj: Tenant) -> int:
        from apps.org.models import Company

        return Company.all_tenants.filter(tenant=obj).count()  # platform view

    def validate_admin_email(self, value: str) -> str:
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value.lower()


class TenantViewSet(viewsets.ModelViewSet):
    """Platform Super Admin: create organisations with their first company and admin."""

    serializer_class = TenantSerializer
    permission_classes = [IsPlatformAdmin]
    lookup_field = "public_id"
    http_method_names = ["get", "post", "patch"]
    queryset = Tenant.objects.all().order_by("name")

    @transaction.atomic
    def perform_create(self, serializer: Any) -> None:
        from apps.org.models import Company

        data = serializer.validated_data
        base = slugify(data["name"])[:50] or "org"
        slug, n = base, 1
        while Tenant.objects.filter(slug=slug).exists():
            n += 1
            slug = f"{base}-{n}"
        tenant = Tenant.objects.create(name=data["name"], slug=slug)
        company = Company.all_tenants.create(tenant=tenant, legal_name=data["company_name"])
        admin = User.objects.create_user(
            data["admin_email"], None, tenant=tenant, full_name=data["admin_name"]
        )
        RoleAssignment.all_tenants.create(
            tenant=tenant,
            user=admin,
            role=Role.objects.get(code="company_admin", tenant=None),
            company=company,
            scope="company",
        )
        serializer.instance = tenant
        audit.record("create", tenant, tenant_id=tenant.pk, after={"name": tenant.name})
        transaction.on_commit(
            lambda: notifications.send_email_now(
                [admin.email],
                "Your Payrolls organisation is ready",
                f"Set your password to sign in:\n\n{password_set_link(admin)}",
            )
        )


class HealthAwareRoot(APIView):  # small index for humans browsing /api/v1/
    permission_classes = [permissions.AllowAny]
    authentication_classes: list[type] = []

    @extend_schema(exclude=True)
    def get(self, request: Request) -> Response:
        return Response({"docs": "/api/v1/docs/", "schema": "/api/v1/schema/"})
