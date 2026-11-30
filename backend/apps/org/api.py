from __future__ import annotations

from typing import Any

from django.db.models import QuerySet
from rest_framework import serializers, viewsets
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core import audit
from apps.core.api.base import AuditedModelViewSet, CompanyContextMixin
from apps.core.fields import mask

from .models import Branch, Company, CostCentre, Department, Designation, Grade, State


class StateSerializer(serializers.ModelSerializer):
    class Meta:
        model = State
        fields = ["code", "name", "is_union_territory"]


class StateViewSet(CompanyContextMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = StateSerializer
    queryset = State.objects.all()
    pagination_class = None
    lookup_field = "code"


class CompanySerializer(serializers.ModelSerializer):
    pan = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=10)
    pan_masked = serializers.SerializerMethodField()
    state = serializers.SlugRelatedField(
        slug_field="code", queryset=State.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = Company
        fields = [
            "public_id",
            "legal_name",
            "short_name",
            "pan",
            "pan_masked",
            "tan",
            "cin",
            "gstin",
            "pf_establishment_code",
            "esi_employer_code",
            "registered_address",
            "state",
            "employee_code_prefix",
            "is_active",
        ]

    def get_pan_masked(self, obj: Company) -> str | None:
        return mask(obj.pan)


class CompanyViewSet(CompanyContextMixin, viewsets.ModelViewSet):
    """Companies of the organisation that the user can access. Company Admins edit theirs."""

    serializer_class = CompanySerializer
    permission_module = "org"
    lookup_field = "public_id"
    http_method_names = ["get", "patch", "put"]

    def get_queryset(self) -> QuerySet[Company]:
        from apps.core.rbac import active_assignments

        ids = active_assignments(self.request.user.pk).values_list("company_id", flat=True)
        return Company.objects.filter(id__in=list(ids))

    def perform_update(self, serializer: Any) -> None:
        if serializer.instance.pk != self.request.company.pk:
            raise serializers.ValidationError("Switch to this company before editing it.")
        before = audit.snapshot(serializer.instance)
        company = serializer.save()
        audit.record("update", company, before=before, after=audit.snapshot(company))


class BranchSerializer(serializers.ModelSerializer):
    state = serializers.SlugRelatedField(slug_field="code", queryset=State.objects.all())
    state_name = serializers.CharField(source="state.name", read_only=True)

    class Meta:
        model = Branch
        fields = [
            "public_id",
            "name",
            "code",
            "state",
            "state_name",
            "city",
            "address",
            "pt_registration",
            "esi_sub_code",
            "is_esi_covered",
            "is_active",
        ]


class CompanyFKMixin:
    """Restrict FK choices to the active company (no cross-company references)."""

    company_fk_fields: dict[str, type] = {}

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        request = self.context.get("request")
        company = getattr(request, "company", None)
        for name, model in self.company_fk_fields.items():
            if name in fields and not fields[name].read_only:
                fields[name].queryset = (
                    model.objects.filter(company=company) if company else model.objects.none()
                )
        return fields


class DepartmentSerializer(CompanyFKMixin, serializers.ModelSerializer):
    parent = serializers.SlugRelatedField(  # type: ignore[assignment]
        slug_field="public_id",
        queryset=Department.objects.none(),
        required=False,
        allow_null=True,
    )
    company_fk_fields = {"parent": Department}

    class Meta:
        model = Department
        fields = ["public_id", "name", "code", "parent", "is_active"]

    def validate_parent(self, parent: Department | None) -> Department | None:
        node = parent
        while node is not None:
            if self.instance is not None and node.pk == self.instance.pk:
                raise serializers.ValidationError("A department cannot be inside itself.")
            node = node.parent
        return parent


class DesignationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Designation
        fields = ["public_id", "name", "is_active"]


class GradeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Grade
        fields = ["public_id", "code", "name", "level", "is_active"]


class CostCentreSerializer(serializers.ModelSerializer):
    class Meta:
        model = CostCentre
        fields = ["public_id", "code", "name", "is_active"]


class _MasterViewSet(AuditedModelViewSet):
    permission_module = "org"
    search_fields: tuple[str, ...] = ("name",)

    def get_permission_code(self, request: Request) -> str | None:
        # Branch/department/... names are needed for filters and forms across modules and
        # are not sensitive: any member of the company may read them; writes need org.* (D-027).
        if self.action in ("list", "retrieve"):
            return None
        return super().get_permission_code(request)

    def get_queryset(self) -> QuerySet:
        qs = super().get_queryset()
        params = self.request.query_params
        if params.get("active") in ("true", "false"):
            qs = qs.filter(is_active=params["active"] == "true")
        if q := params.get("q"):
            from django.db.models import Q

            cond = Q()
            for f in self.search_fields:
                cond |= Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        return qs

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        if request.query_params.get("all") == "true":  # dropdowns: unpaginated
            return Response(self.get_serializer(self.get_queryset(), many=True).data)
        return super().list(request, *args, **kwargs)


class BranchViewSet(_MasterViewSet):
    model = Branch
    select_related = ("state",)
    serializer_class = BranchSerializer
    search_fields = ("name", "code", "city")


class DepartmentViewSet(_MasterViewSet):
    model = Department
    select_related = ("parent",)
    serializer_class = DepartmentSerializer
    search_fields = ("name", "code")


class DesignationViewSet(_MasterViewSet):
    model = Designation
    serializer_class = DesignationSerializer


class GradeViewSet(_MasterViewSet):
    model = Grade
    serializer_class = GradeSerializer
    search_fields = ("code", "name")


class CostCentreViewSet(_MasterViewSet):
    model = CostCentre
    serializer_class = CostCentreSerializer
    search_fields = ("code", "name")
