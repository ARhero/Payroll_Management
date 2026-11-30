from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import Http404, HttpResponse
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import CONFIG_WRITES, employee_in_scope, my_employee, parse_month
from apps.core import audit
from apps.core.api.base import AuditedModelViewSet, CompanyContextMixin, error_response
from apps.core.fields import mask
from apps.employees.models import Employee
from apps.employees.selectors import employees_for
from apps.statutory.models import ESIRule, LWFRule, PFRule, PTSlab
from apps.statutory.selectors import unverified_counts

from . import inputs, loans, outputs, services
from .engine.structure import Breakup
from .models import (
    BankFileFormat,
    EmployeeSalary,
    Loan,
    LoanEMI,
    OvertimeEntry,
    PayrollAdjustment,
    PayrollEmployee,
    PayrollRun,
    PayrollSettings,
    Payslip,
    ReimbursementCategory,
    ReimbursementClaim,
    SalaryComponent,
    SalaryStructure,
    StructureComponent,
)


def emp_ref(e: Employee) -> dict[str, Any]:
    return {"public_id": str(e.public_id), "name": e.full_name, "employee_code": e.employee_code}


def breakup_json(b: Breakup) -> dict[str, Any]:
    return {
        "monthly_ctc": str(b.monthly_ctc),
        "monthly_gross": str(b.monthly_gross),
        "lines": [
            {
                "code": x.component.code,
                "name": x.component.name,
                "kind": x.component.kind,
                "monthly": str(x.monthly),
                "annual": str(x.annual),
            }
            for x in b.lines
        ],
        "employer": [
            {"code": x.code, "name": x.name, "monthly": str(x.monthly), "annual": str(x.annual)}
            for x in b.employer
        ],
        "warnings": list(b.warnings),
    }


# ============================================================================ settings
class PayrollSettingsSerializer(serializers.ModelSerializer):
    debit_account_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    debit_account_masked = serializers.SerializerMethodField()
    bank_file_format = serializers.SlugRelatedField(
        slug_field="code", queryset=BankFileFormat.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = PayrollSettings
        exclude = [
            "id",
            "tenant",
            "company",
            "public_id",
            "created_at",
            "updated_at",
            "created_by",
            "updated_by",
        ]

    def get_debit_account_masked(self, obj: PayrollSettings) -> str | None:
        return mask(obj.debit_account_number)


class SettingsView(CompanyContextMixin, APIView):
    permission_module = "payroll"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "payroll.view" if request.method == "GET" else "payroll.edit"

    @extend_schema(responses=PayrollSettingsSerializer)
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        services.ensure_setup(company)
        return Response(PayrollSettingsSerializer(services.settings_for(company)).data)

    @extend_schema(request=PayrollSettingsSerializer, responses=PayrollSettingsSerializer)
    def patch(self, request: Request) -> Response:
        obj = services.settings_for(self.require_company(request))
        s = PayrollSettingsSerializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        before = audit.snapshot(obj)
        obj = s.save()
        audit.record("update", obj, before=before, after=audit.snapshot(obj))
        return Response(PayrollSettingsSerializer(obj).data)


class StatutoryRulesView(CompanyContextMixin, APIView):
    """Read-only view of the rules in force (edited by the platform admin)."""

    permission_module = "payroll"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "payroll.view"

    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        def rows(qs: QuerySet, fields: list[str]) -> list[dict[str, Any]]:
            return [
                {
                    **{
                        f: (
                            str(getattr(r, f + "_id", None) or getattr(r, f))
                            if getattr(r, f, None) is not None
                            else None
                        )
                        for f in fields
                    },
                    "version": r.version,
                    "verified_on": r.verified_on,
                    "effective_from": r.effective_from,
                    "effective_to": r.effective_to,
                    "source_note": r.source_note,
                }
                for r in qs
            ]

        return Response(
            {
                "unverified": unverified_counts(),
                "pf": rows(
                    PFRule.objects.all(),
                    [
                        "employee_rate",
                        "employer_epf_rate",
                        "employer_eps_rate",
                        "edli_rate",
                        "admin_charge_rate",
                        "wage_ceiling",
                        "eps_age_limit",
                    ],
                ),
                "esi": rows(
                    ESIRule.objects.all(),
                    [
                        "employee_rate",
                        "employer_rate",
                        "wage_ceiling",
                        "disabled_wage_ceiling",
                        "employee_exempt_daily_wage",
                    ],
                ),
                "pt": rows(
                    PTSlab.objects.select_related("state"),
                    [
                        "state",
                        "gender",
                        "basis",
                        "wage_from",
                        "wage_to",
                        "amount",
                        "month_overrides",
                        "deduction_months",
                    ],
                ),
                "lwf": rows(
                    LWFRule.objects.select_related("state"),
                    [
                        "state",
                        "wage_from",
                        "wage_to",
                        "basis",
                        "employee_value",
                        "employer_value",
                        "deduction_months",
                    ],
                ),
            }
        )


# ============================================================================ components & structures
class ComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalaryComponent
        fields = [
            "public_id",
            "code",
            "name",
            "kind",
            "is_system",
            "is_taxable",
            "tax_head",
            "in_pf_wage",
            "in_esi_wage",
            "in_pt_wage",
            "in_lwf_wage",
            "in_gratuity_wage",
            "in_bonus_wage",
            "in_labour_code_wage",
            "in_overtime_wage",
            "is_prorated",
            "rounding",
            "show_on_payslip",
            "payslip_order",
            "is_active",
        ]
        read_only_fields = ["is_system"]

    def validate_code(self, value: str) -> str:
        value = value.strip().upper()
        if not value.replace("_", "").isalnum():
            raise serializers.ValidationError("Use letters, numbers and underscores.")
        return value


class ComponentViewSet(AuditedModelViewSet):
    model = SalaryComponent
    serializer_class = ComponentSerializer
    permission_module = "payroll"
    min_scope = "company"
    action_permissions = CONFIG_WRITES
    pagination_class = None

    def get_queryset(self) -> QuerySet[SalaryComponent]:
        services.ensure_setup(self.require_company(self.request))
        return super().get_queryset()

    def perform_update(self, serializer: Any) -> None:
        if serializer.instance.is_system:
            raise serializers.ValidationError("System pay heads cannot be changed.")
        super().perform_update(serializer)

    def perform_destroy(self, instance: Any) -> None:
        if instance.is_system:
            raise serializers.ValidationError("System pay heads cannot be deleted.")
        super().perform_destroy(instance)


class StructureLineSerializer(serializers.Serializer):
    component = serializers.CharField(help_text="Component code")
    calc_type = serializers.ChoiceField(choices=StructureComponent.CalcType.choices)
    value = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, default=Decimal("0")
    )
    base_component = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    formula = serializers.CharField(required=False, allow_blank=True, default="")


class StructureSerializer(serializers.ModelSerializer):
    lines = serializers.SerializerMethodField()
    components = StructureLineSerializer(many=True, write_only=True)

    class Meta:
        model = SalaryStructure
        fields = ["public_id", "name", "description", "is_active", "lines", "components"]

    def get_lines(self, obj: SalaryStructure) -> list[dict[str, Any]]:
        return [
            {
                "component": sc.component.code,
                "name": sc.component.name,
                "kind": sc.component.kind,
                "calc_type": sc.calc_type,
                "value": str(sc.value),
                "base_component": sc.base_component.code if sc.base_component else None,
                "formula": sc.formula,
            }
            for sc in obj.lines.select_related("component", "base_component")
        ]

    def _write_lines(self, structure: SalaryStructure, rows: list[dict[str, Any]]) -> None:
        comps = {
            c.code: c
            for c in SalaryComponent.objects.filter(company=structure.company, is_system=False)
        }
        structure.lines.all().delete()
        for order, row in enumerate(rows):
            comp = comps.get(row["component"])
            base = comps.get(row.get("base_component") or "")
            if comp is None:
                raise serializers.ValidationError(
                    {"components": f"Unknown pay head {row['component']}."}
                )
            if row["calc_type"] == "percent_of_component" and base is None:
                raise serializers.ValidationError(
                    {"components": f"{comp.code}: choose the base pay head."}
                )
            StructureComponent.objects.create(
                structure=structure,
                component=comp,
                calc_type=row["calc_type"],
                value=row.get("value") or 0,
                base_component=base,
                formula=row.get("formula", ""),
                order=order,
            )
        try:
            services.breakup_for(structure, Decimal("600000"), timezone.localdate())
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"components": exc.messages}) from exc

    @transaction.atomic
    def create(self, validated: dict[str, Any]) -> SalaryStructure:
        rows = validated.pop("components")
        structure = SalaryStructure.objects.create(**validated)
        self._write_lines(structure, rows)
        return structure

    @transaction.atomic
    def update(self, instance: SalaryStructure, validated: dict[str, Any]) -> SalaryStructure:
        rows = validated.pop("components", None)
        for k, v in validated.items():
            setattr(instance, k, v)
        instance.save()
        if rows is not None:
            self._write_lines(instance, rows)
        return instance


class PreviewSerializer(serializers.Serializer):
    annual_ctc = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("1"))
    employee = serializers.UUIDField(required=False)
    effective_from = serializers.DateField(required=False)


class StructureViewSet(AuditedModelViewSet):
    model = SalaryStructure
    serializer_class = StructureSerializer
    permission_module = "payroll"
    min_scope = "company"
    action_permissions = {**CONFIG_WRITES, "preview": "view"}
    pagination_class = None

    @extend_schema(request=PreviewSerializer, responses={200: dict})
    @action(detail=True, methods=["post"])
    def preview(self, request: Request, public_id: str | None = None) -> Response:
        s = PreviewSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        employee = None
        if s.validated_data.get("employee"):
            employee = employee_in_scope(request, str(s.validated_data["employee"]), "payroll.view")
        on = s.validated_data.get("effective_from") or timezone.localdate()
        return Response(
            breakup_json(
                services.breakup_for(
                    self.get_object(), s.validated_data["annual_ctc"], on, employee
                )
            )
        )


# ============================================================================ salaries
class SalarySerializer(serializers.ModelSerializer):
    structure = serializers.CharField(source="structure.name")
    lines = serializers.SerializerMethodField()
    employee = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeSalary
        fields = [
            "public_id",
            "employee",
            "structure",
            "effective_from",
            "effective_to",
            "annual_ctc",
            "monthly_gross",
            "reason",
            "remarks",
            "warnings",
            "lines",
            "created_at",
        ]

    def get_lines(self, obj: EmployeeSalary) -> list[dict[str, Any]]:
        return [
            {
                "code": ln.component.code,
                "name": ln.component.name,
                "kind": ln.component.kind,
                "monthly": str(ln.monthly_amount),
                "annual": str(ln.annual_amount),
            }
            for ln in obj.lines.select_related("component")
        ]

    def get_employee(self, obj: EmployeeSalary) -> dict[str, Any]:
        return emp_ref(obj.employee)


class AssignSalarySerializer(serializers.Serializer):
    employee = serializers.UUIDField()
    structure = serializers.UUIDField()
    annual_ctc = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("1"))
    effective_from = serializers.DateField()
    reason = serializers.ChoiceField(
        choices=["join", "revision", "promotion", "correction"], default="revision"
    )
    remarks = serializers.CharField(required=False, allow_blank=True, default="")


class SalaryView(CompanyContextMixin, APIView):
    permission_module = "payroll"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "payroll.view" if request.method == "GET" else "payroll.edit"

    @extend_schema(
        parameters=[OpenApiParameter("employee", str, required=True)],
        responses=SalarySerializer(many=True),
    )
    def get(self, request: Request) -> Response:
        employee = employee_in_scope(
            request, request.query_params.get("employee", ""), "payroll.view"
        )
        qs = EmployeeSalary.objects.filter(employee=employee).select_related(
            "structure", "employee"
        )
        return Response(SalarySerializer(qs, many=True).data)

    @extend_schema(request=AssignSalarySerializer, responses={201: SalarySerializer})
    def post(self, request: Request) -> Response:
        s = AssignSalarySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        employee = employee_in_scope(request, str(d["employee"]), "payroll.edit")
        structure = SalaryStructure.objects.filter(
            company=employee.company, public_id=d["structure"]
        ).first()
        if structure is None:
            return error_response("invalid", "Unknown structure.", 400, {"structure": ["Unknown."]})
        salary = services.assign_salary(
            employee, structure, d["annual_ctc"], d["effective_from"], d["reason"], d["remarks"]
        )
        return Response(SalarySerializer(salary).data, status=status.HTTP_201_CREATED)


# ============================================================================ runs
class RunSerializer(serializers.ModelSerializer):
    month = serializers.SerializerMethodField()
    reverses = serializers.UUIDField(source="reverses.public_id", default=None)
    locked_by = serializers.CharField(source="locked_by.email", default=None)
    reviewed_by = serializers.CharField(source="reviewed_by.email", default=None)

    class Meta:
        model = PayrollRun
        fields = [
            "public_id",
            "month",
            "period_start",
            "period_end",
            "run_type",
            "status",
            "reverses",
            "total_employees",
            "processed_employees",
            "total_gross",
            "total_deductions",
            "total_employer",
            "total_net",
            "error",
            "skipped",
            "processed_at",
            "reviewed_at",
            "reviewed_by",
            "locked_at",
            "locked_by",
            "paid_on",
            "payment_reference",
            "notes",
        ]

    def get_month(self, obj: PayrollRun) -> str:
        return obj.period_start.strftime("%Y-%m")

    def to_representation(self, instance: PayrollRun) -> dict[str, Any]:
        data = super().to_representation(instance)
        data["processed_employees"], data["total_employees"] = services.progress(instance)
        return data


class RunEmployeeSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    previous_net = serializers.SerializerMethodField()
    has_payslip = serializers.SerializerMethodField()

    class Meta:
        model = PayrollEmployee
        fields = [
            "public_id",
            "employee",
            "days_in_period",
            "paid_days",
            "lop_days",
            "gross_earnings",
            "total_deductions",
            "employer_contributions",
            "net_pay",
            "is_on_hold",
            "hold_released",
            "status",
            "messages",
            "previous_net",
            "has_payslip",
        ]

    def get_employee(self, obj: PayrollEmployee) -> dict[str, Any]:
        return emp_ref(obj.employee)

    def get_previous_net(self, obj: PayrollEmployee) -> str | None:
        prev = self.context.get("previous", {}).get(obj.employee_id)
        return str(prev) if prev is not None else None

    def get_has_payslip(self, obj: PayrollEmployee) -> bool:
        return hasattr(obj, "payslip")


class RunLineSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.CharField()
    amount = serializers.DecimalField(max_digits=14, decimal_places=2)
    is_arrear = serializers.BooleanField()
    basis = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    rule = serializers.JSONField(allow_null=True)
    meta = serializers.JSONField()


class PaySerializer(serializers.Serializer):
    paid_on = serializers.DateField()
    reference = serializers.CharField(max_length=100)


class RunViewSet(
    CompanyContextMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = RunSerializer
    permission_module = "payroll"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {
        "create": "edit",
        "process": "edit",
        "review": "approve",
        "lock": "lock",
        "pay": "approve",
        "reverse": "reverse",
        "employees": "view",
        "employee": "view",
        "hold": "edit",
        "release": "edit",
        "bank_files": "export",
        "register": "export",
        "payslip": "view",
        "formats": "view",
    }

    def get_queryset(self) -> QuerySet[PayrollRun]:
        return PayrollRun.objects.filter(company=self.require_company(self.request)).select_related(
            "reverses", "locked_by", "reviewed_by"
        )

    @extend_schema(
        request=inline_serializer("CreateRun", {"month": serializers.CharField()}),
        responses={201: RunSerializer},
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        year, month = parse_month(request.data.get("month"))
        run = services.create_run(self.require_company(request), year, month)
        return Response(RunSerializer(run).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=RunSerializer)
    @action(detail=True, methods=["post"])
    def process(self, request: Request, public_id: str | None = None) -> Response:
        from .tasks import process_run_task

        run = self.get_object()
        if run.status not in ("draft", "processed", "reviewed", "failed"):
            return error_response("invalid", f"Cannot process a run that is {run.status}.", 400)
        # Mark the run first, then queue the task: outside a transaction on_commit fires at once,
        # and a fast (or eager) worker must not have its result overwritten by this save.
        run.status = "processing"
        run.processed_employees = 0
        run.save(update_fields=["status", "processed_employees", "updated_at"])
        data = RunSerializer(run).data
        transaction.on_commit(lambda: process_run_task.delay(run.pk, request.user.pk))
        return Response(data, status=status.HTTP_202_ACCEPTED)

    @extend_schema(request=None, responses=RunSerializer)
    @action(detail=True, methods=["post"])
    def review(self, request: Request, public_id: str | None = None) -> Response:
        return Response(RunSerializer(services.review_run(self.get_object())).data)

    @extend_schema(request=None, responses=RunSerializer)
    @action(detail=True, methods=["post"])
    def lock(self, request: Request, public_id: str | None = None) -> Response:
        return Response(RunSerializer(services.lock_run(self.get_object())).data)

    @extend_schema(
        request=inline_serializer(
            "PayRun", {"paid_on": serializers.DateField(), "reference": serializers.CharField()}
        ),
        responses=RunSerializer,
    )
    @action(detail=True, methods=["post"])
    def pay(self, request: Request, public_id: str | None = None) -> Response:
        s = PaySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        run = services.mark_paid(
            self.get_object(), s.validated_data["paid_on"], s.validated_data["reference"]
        )
        return Response(RunSerializer(run).data)

    @extend_schema(
        request=inline_serializer("ReverseRun", {"reason": serializers.CharField()}),
        responses=RunSerializer,
    )
    @action(detail=True, methods=["post"])
    def reverse(self, request: Request, public_id: str | None = None) -> Response:
        reversal = services.reverse_run(self.get_object(), str(request.data.get("reason", "")))
        return Response(RunSerializer(reversal).data)

    def _employees(self, run: PayrollRun) -> QuerySet[PayrollEmployee]:
        allowed = employees_for(
            self.request.user.pk, run.company_id, self.request.perms, "payroll.view"
        )
        return run.employees.filter(employee__in=allowed).select_related("employee", "payslip")

    @extend_schema(
        parameters=[OpenApiParameter("q", str), OpenApiParameter("status", str)],
        responses=RunEmployeeSerializer(many=True),
    )
    @action(detail=True, methods=["get"])
    def employees(self, request: Request, public_id: str | None = None) -> Response:
        run = self.get_object()
        qs = self._employees(run).order_by("employee__employee_code")
        p = request.query_params
        if q := p.get("q"):
            qs = qs.filter(
                Q(employee__first_name__icontains=q)
                | Q(employee__last_name__icontains=q)
                | Q(employee__employee_code__icontains=q)
            )
        if s := p.get("status"):
            qs = qs.filter(is_on_hold=True) if s == "hold" else qs.filter(status=s)
        page = self.paginate_queryset(qs)
        prev_run = (
            PayrollRun.objects.filter(
                company=run.company,
                run_type="regular",
                status__in=["locked", "paid"],
                period_start__lt=run.period_start,
            )
            .order_by("-period_start")
            .first()
        )
        previous = {}
        if prev_run:
            previous = dict(
                prev_run.employees.filter(
                    employee_id__in=[pe.employee_id for pe in page]
                ).values_list("employee_id", "net_pay")
            )
        return self.get_paginated_response(
            RunEmployeeSerializer(page, many=True, context={"previous": previous}).data
        )

    @extend_schema(
        parameters=[OpenApiParameter("employee", str, required=True)], responses={200: dict}
    )
    @action(detail=True, methods=["get"])
    def employee(self, request: Request, public_id: str | None = None) -> Response:
        run = self.get_object()
        pe = (
            self._employees(run)
            .filter(employee__public_id=request.query_params.get("employee"))
            .first()
        )
        if pe is None:
            raise Http404
        snap = pe.input_snapshot.get("input", {})
        tax = getattr(pe, "tax_computation", None)
        return Response(
            {
                **RunEmployeeSerializer(pe).data,
                "tax": (
                    {
                        "regime": tax.regime,
                        "total_tax": str(tax.total_tax),
                        "tds_till_date": str(tax.tds_till_date),
                        "months_remaining": tax.months_remaining,
                        "monthly_tds": str(tax.monthly_tds),
                        "lines": tax.lines,
                    }
                    if tax
                    else None
                ),
                "lines": RunLineSerializer(pe.lines.all(), many=True).data,
                "rule_versions": pe.rule_versions,
                "inputs": {
                    "profile": snap.get("profile"),
                    "overtime_hours": snap.get("overtime_hours"),
                    "segments": [
                        {"salary_id": s["salary_id"], "days": s["days"]}
                        for s in snap.get("segments", [])
                    ],
                },
            }
        )

    @extend_schema(
        request=inline_serializer(
            "Hold", {"employee": serializers.UUIDField(), "reason": serializers.CharField()}
        ),
        responses=RunEmployeeSerializer,
    )
    @action(detail=True, methods=["post"])
    def hold(self, request: Request, public_id: str | None = None) -> Response:
        run = self.get_object()
        employee = employee_in_scope(request, str(request.data.get("employee")), "payroll.edit")
        reason = str(request.data.get("reason", "")).strip()
        if not reason:
            return error_response("invalid", "Give a reason.", 400, {"reason": ["Required."]})
        return Response(RunEmployeeSerializer(services.set_hold(run, employee, reason)).data)

    @extend_schema(
        request=inline_serializer("Release", {"employee": serializers.UUIDField()}),
        responses=RunEmployeeSerializer,
    )
    @action(detail=True, methods=["post"])
    def release(self, request: Request, public_id: str | None = None) -> Response:
        run = self.get_object()
        employee = employee_in_scope(request, str(request.data.get("employee")), "payroll.edit")
        return Response(RunEmployeeSerializer(services.release_hold(run, employee)).data)

    @extend_schema(methods=["GET"], responses={200: dict})
    @extend_schema(
        methods=["POST"],
        request=inline_serializer(
            "BankFileIn",
            {
                "format": serializers.CharField(),
                "payment_date": serializers.DateField(),
                "released_holds": serializers.BooleanField(default=False),
            },
        ),
        responses={201: dict},
    )
    @action(detail=True, methods=["get", "post"], url_path="bank-files")
    def bank_files(self, request: Request, public_id: str | None = None) -> Response:
        run = self.get_object()
        if request.method == "GET":
            return Response(
                [
                    {
                        "public_id": str(f.public_id),
                        "format": f.format.name,
                        "record_count": f.record_count,
                        "total_amount": str(f.total_amount),
                        "held_released": f.held_released,
                        "created_at": f.created_at,
                        "url": f.file.url,
                    }
                    for f in run.bank_files.select_related("format")
                ]
            )
        fmt = next(
            (
                f
                for f in outputs.available_formats(run.company)
                if f.code == request.data.get("format")
            ),
            None,
        )
        if fmt is None:
            return error_response("invalid", "Unknown format.", 400, {"format": ["Unknown."]})
        try:
            payment_date = dt.date.fromisoformat(str(request.data.get("payment_date")))
        except ValueError:
            return error_response(
                "invalid", "Give a payment date.", 400, {"payment_date": ["Required."]}
            )
        bank_file, problems = outputs.generate_bank_file(
            run, fmt, payment_date, bool(request.data.get("released_holds"))
        )
        return Response(
            {
                "public_id": str(bank_file.public_id),
                "record_count": bank_file.record_count,
                "total_amount": str(bank_file.total_amount),
                "url": bank_file.file.url,
                "problems": problems,
            },
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        responses={
            (200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"): bytes
        }
    )
    @action(detail=True, methods=["get"])
    def register(self, request: Request, public_id: str | None = None) -> HttpResponse:
        run = self.get_object()
        audit.record("export_register", run)
        response = HttpResponse(
            outputs.register_workbook(run),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="salary-register-{run.period_start:%Y-%m}.xlsx"'
        )
        return response

    @extend_schema(
        parameters=[OpenApiParameter("employee", str, required=True)],
        responses=inline_serializer("PayslipUrl", {"url": serializers.CharField()}),
    )
    @action(detail=True, methods=["get"])
    def payslip(self, request: Request, public_id: str | None = None) -> Response | HttpResponse:
        run = self.get_object()
        pe = (
            self._employees(run)
            .filter(employee__public_id=request.query_params.get("employee"))
            .first()
        )
        if pe is None:
            raise Http404
        if not hasattr(pe, "payslip"):
            if run.status not in ("locked", "paid"):
                rendered = outputs.render_payslip(pe)  # draft preview, not stored
                return HttpResponse(rendered.content, content_type=rendered.content_type)
            outputs.generate_payslips(run)
            pe.refresh_from_db()
        audit.record("download", pe.payslip, object_type="payroll.payslip")
        return Response({"url": pe.payslip.file.url})

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"])
    def formats(self, request: Request) -> Response:
        return Response(
            [
                {"code": f.code, "name": f.name}
                for f in outputs.available_formats(self.require_company(request))
            ]
        )


# ============================================================================ adjustments & overtime
class AdjustmentSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    component = serializers.CharField(source="component.code")
    component_name = serializers.CharField(source="component.name", read_only=True)
    kind = serializers.CharField(source="component.kind", read_only=True)
    consumed = serializers.SerializerMethodField()

    class Meta:
        model = PayrollAdjustment
        fields = [
            "public_id",
            "employee",
            "period_start",
            "component",
            "component_name",
            "kind",
            "amount",
            "remarks",
            "consumed",
        ]

    def get_employee(self, obj: PayrollAdjustment) -> dict[str, Any]:
        return emp_ref(obj.employee)

    def get_consumed(self, obj: PayrollAdjustment) -> bool:
        return obj.consumed_in_run_id is not None


class InputBody(serializers.Serializer):
    employee = serializers.UUIDField()
    month = serializers.CharField()
    remarks = serializers.CharField(required=False, allow_blank=True, default="")


class AdjustmentViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    serializer_class = AdjustmentSerializer
    permission_module = "payroll"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {"create": "edit", "destroy": "edit"}

    def get_queryset(self) -> QuerySet[PayrollAdjustment]:
        company = self.require_company(self.request)
        qs = PayrollAdjustment.objects.filter(company=company).select_related(
            "employee", "component"
        )
        if month := self.request.query_params.get("month"):
            y, mo = parse_month(month)
            qs = qs.filter(period_start=dt.date(y, mo, 1))
        return qs.order_by("-period_start", "employee__employee_code")

    @extend_schema(
        request=inline_serializer(
            "AdjustmentIn",
            {
                "employee": serializers.UUIDField(),
                "month": serializers.CharField(),
                "component": serializers.CharField(),
                "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                "remarks": serializers.CharField(),
            },
        ),
        responses={201: AdjustmentSerializer},
    )
    def create(self, request: Request) -> Response:
        employee = employee_in_scope(request, str(request.data.get("employee")), "payroll.edit")
        y, mo = parse_month(request.data.get("month"))
        component = SalaryComponent.objects.filter(
            company=employee.company, code=request.data.get("component")
        ).first()
        if component is None:
            return error_response("invalid", "Unknown pay head.", 400, {"component": ["Unknown."]})
        try:
            amount = Decimal(str(request.data.get("amount")))
        except Exception:
            return error_response("invalid", "Enter an amount.", 400, {"amount": ["Invalid."]})
        adj = inputs.add_adjustment(
            employee, dt.date(y, mo, 1), component, amount, str(request.data.get("remarks", ""))
        )
        return Response(AdjustmentSerializer(adj).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance: PayrollAdjustment) -> None:
        inputs.delete_adjustment(instance)


class OvertimeSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    paid = serializers.SerializerMethodField()

    class Meta:
        model = OvertimeEntry
        fields = ["public_id", "employee", "period_start", "hours", "remarks", "status", "paid"]

    def get_employee(self, obj: OvertimeEntry) -> dict[str, Any]:
        return emp_ref(obj.employee)

    def get_paid(self, obj: OvertimeEntry) -> bool:
        return obj.paid_in_run_id is not None


class OvertimeViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = OvertimeSerializer
    permission_module = "payroll"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {"create": "edit", "cancel": "edit"}

    def get_queryset(self) -> QuerySet[OvertimeEntry]:
        qs = OvertimeEntry.objects.filter(
            company=self.require_company(self.request)
        ).select_related("employee")
        if month := self.request.query_params.get("month"):
            y, mo = parse_month(month)
            qs = qs.filter(period_start=dt.date(y, mo, 1))
        return qs.order_by("-period_start", "employee__employee_code")

    @extend_schema(
        request=inline_serializer(
            "OvertimeIn",
            {
                "employee": serializers.UUIDField(),
                "month": serializers.CharField(),
                "hours": serializers.DecimalField(max_digits=6, decimal_places=2),
                "remarks": serializers.CharField(),
            },
        ),
        responses={201: OvertimeSerializer},
    )
    def create(self, request: Request) -> Response:
        employee = employee_in_scope(request, str(request.data.get("employee")), "payroll.edit")
        y, mo = parse_month(request.data.get("month"))
        try:
            hours = Decimal(str(request.data.get("hours")))
        except Exception:
            return error_response("invalid", "Enter hours.", 400, {"hours": ["Invalid."]})
        entry = inputs.add_overtime(
            employee, dt.date(y, mo, 1), hours, str(request.data.get("remarks", ""))
        )
        return Response(OvertimeSerializer(entry).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=OvertimeSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        return Response(OvertimeSerializer(inputs.cancel_overtime(self.get_object())).data)


# ============================================================================ reimbursements
class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ReimbursementCategory
        fields = [
            "public_id",
            "code",
            "name",
            "monthly_limit",
            "is_taxable",
            "requires_bill",
            "is_active",
        ]


class CategoryViewSet(AuditedModelViewSet):
    model = ReimbursementCategory
    serializer_class = CategorySerializer
    permission_module = "reimbursement"
    min_scope = "company"
    action_permissions = CONFIG_WRITES
    pagination_class = None


class ClaimSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    category = serializers.CharField(source="category.name")
    has_bill = serializers.SerializerMethodField()

    class Meta:
        model = ReimbursementClaim
        fields = [
            "public_id",
            "employee",
            "category",
            "bill_date",
            "amount",
            "approved_amount",
            "description",
            "status",
            "has_bill",
            "created_at",
            "decided_at",
        ]

    def get_employee(self, obj: ReimbursementClaim) -> dict[str, Any]:
        return emp_ref(obj.employee)

    def get_has_bill(self, obj: ReimbursementClaim) -> bool:
        return bool(obj.bill)


class ClaimViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """HR / finance list of claims in scope (decisions happen in Approvals)."""

    serializer_class = ClaimSerializer
    permission_module = "reimbursement"
    lookup_field = "public_id"
    action_permissions = {"bill": "view"}

    def get_queryset(self) -> QuerySet[ReimbursementClaim]:
        company = self.require_company(self.request)
        allowed = employees_for(
            self.request.user.pk, company.pk, self.request.perms, "reimbursement.view"
        )
        qs = ReimbursementClaim.objects.filter(employee__in=allowed).select_related(
            "employee", "category"
        )
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status__in=s.split(","))
        return qs

    @extend_schema(responses=inline_serializer("BillUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def bill(self, request: Request, public_id: str | None = None) -> Response:
        claim = self.get_object()
        if not claim.bill:
            raise Http404
        audit.record("download", claim)
        return Response({"url": claim.bill.url})


# ============================================================================ loans
class EMISerializer(serializers.ModelSerializer):
    class Meta:
        model = LoanEMI
        fields = [
            "id",
            "due_month",
            "opening_principal",
            "principal_part",
            "interest_part",
            "amount",
            "closing_principal",
            "status",
        ]


class LoanSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    schedule = serializers.SerializerMethodField()

    class Meta:
        model = Loan
        fields = [
            "public_id",
            "employee",
            "loan_type",
            "principal",
            "interest_rate",
            "tenure_months",
            "emi_amount",
            "first_emi_month",
            "purpose",
            "status",
            "disbursed_on",
            "outstanding_principal",
            "closed_on",
            "created_at",
            "schedule",
        ]

    def get_employee(self, obj: Loan) -> dict[str, Any]:
        return emp_ref(obj.employee)

    def get_schedule(self, obj: Loan) -> list[dict[str, Any]]:
        if not self.context.get("with_schedule"):
            return []
        return list(EMISerializer(obj.emis.exclude(status="cancelled"), many=True).data)


class LoanViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    serializer_class = LoanSerializer
    permission_module = "loan"
    lookup_field = "public_id"
    action_permissions = {"disburse": "edit", "prepay": "edit", "foreclose": "edit", "skip": "edit"}

    def get_queryset(self) -> QuerySet[Loan]:
        company = self.require_company(self.request)
        code = self.get_permission_code(self.request) or "loan.view"
        allowed = employees_for(self.request.user.pk, company.pk, self.request.perms, code)
        qs = Loan.objects.filter(employee__in=allowed).select_related("employee")
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status__in=s.split(","))
        return qs

    def get_serializer_context(self) -> dict[str, Any]:
        return {**super().get_serializer_context(), "with_schedule": self.action != "list"}

    @extend_schema(
        request=inline_serializer(
            "Disburse",
            {
                "disbursed_on": serializers.DateField(),
                "first_emi_month": serializers.CharField(),
                "interest_rate": serializers.DecimalField(max_digits=5, decimal_places=2),
            },
        ),
        responses=LoanSerializer,
    )
    @action(detail=True, methods=["post"])
    def disburse(self, request: Request, public_id: str | None = None) -> Response:
        y, mo = parse_month(request.data.get("first_emi_month"))
        try:
            disbursed_on = dt.date.fromisoformat(str(request.data.get("disbursed_on")))
            rate = Decimal(str(request.data.get("interest_rate", "0") or "0"))
        except Exception:
            return error_response("invalid", "Check the dates and interest rate.", 400)
        loan = loans.disburse(self.get_object(), disbursed_on, dt.date(y, mo, 1), rate)
        return Response(LoanSerializer(loan, context={"with_schedule": True}).data)

    @extend_schema(
        request=inline_serializer(
            "Prepay",
            {
                "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                "paid_on": serializers.DateField(),
            },
        ),
        responses=LoanSerializer,
    )
    @action(detail=True, methods=["post"])
    def prepay(self, request: Request, public_id: str | None = None) -> Response:
        try:
            amount = Decimal(str(request.data.get("amount")))
            paid_on = dt.date.fromisoformat(str(request.data.get("paid_on")))
        except Exception:
            return error_response("invalid", "Enter the amount and date.", 400)
        return Response(
            LoanSerializer(
                loans.prepay(self.get_object(), amount, paid_on), context={"with_schedule": True}
            ).data
        )

    @extend_schema(request=None, responses=LoanSerializer)
    @action(detail=True, methods=["post"])
    def foreclose(self, request: Request, public_id: str | None = None) -> Response:
        return Response(
            LoanSerializer(loans.foreclose(self.get_object()), context={"with_schedule": True}).data
        )

    @extend_schema(
        request=inline_serializer("SkipEmi", {"emi": serializers.IntegerField()}),
        responses=LoanSerializer,
    )
    @action(detail=True, methods=["post"])
    def skip(self, request: Request, public_id: str | None = None) -> Response:
        loan = self.get_object()
        emi = loan.emis.filter(pk=request.data.get("emi")).first()
        if emi is None:
            raise Http404
        return Response(LoanSerializer(loans.skip_emi(emi), context={"with_schedule": True}).data)


# ============================================================================ ESS
class MySalaryView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        salaries = EmployeeSalary.objects.filter(employee=employee).select_related(
            "structure", "employee"
        )
        current = services.salary_on(employee, timezone.localdate()) or salaries.first()
        employer = []
        if current:
            try:
                b = services.breakup_for(
                    current.structure, current.annual_ctc, current.effective_from, employee
                )
                employer = breakup_json(b)["employer"]
            except DjangoValidationError:
                employer = []
        return Response(
            {
                "current": SalarySerializer(current).data if current else None,
                "employer": employer,
                "history": [
                    {
                        "effective_from": s.effective_from,
                        "annual_ctc": str(s.annual_ctc),
                        "reason": s.reason,
                    }
                    for s in salaries
                ],
            }
        )


class MyPayslipsView(CompanyContextMixin, APIView):
    @extend_schema(operation_id="me_payslips_list", responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        rows = (
            PayrollEmployee.objects.filter(
                employee=employee, run__run_type="regular", run__status__in=["locked", "paid"]
            )
            .select_related("run")
            .order_by("-run__period_start")
        )
        return Response(
            [
                {
                    "public_id": str(pe.public_id),
                    "month": pe.run.period_start.strftime("%Y-%m"),
                    "gross_earnings": str(pe.gross_earnings),
                    "total_deductions": str(pe.total_deductions),
                    "net_pay": str(pe.net_pay),
                    "available": hasattr(pe, "payslip"),
                }
                for pe in rows
            ]
        )


class MyPayslipDownloadView(CompanyContextMixin, APIView):
    @extend_schema(responses=inline_serializer("MyPayslipUrl", {"url": serializers.CharField()}))
    def get(self, request: Request, public_id: str) -> Response:
        employee = my_employee(request)
        slip = Payslip.objects.filter(
            payroll_employee__public_id=public_id,
            payroll_employee__employee=employee,
            payroll_employee__run__status__in=["locked", "paid"],
        ).first()
        if slip is None:
            raise Http404
        audit.record("download", slip.payroll_employee, object_type="payroll.payslip")
        return Response({"url": slip.file.url})


class MyClaimViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = ClaimSerializer
    lookup_field = "public_id"
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self) -> QuerySet[ReimbursementClaim]:
        return ReimbursementClaim.objects.filter(employee__user=self.request.user).select_related(
            "employee", "category"
        )

    @extend_schema(
        request=inline_serializer(
            "ClaimIn",
            {
                "category": serializers.CharField(),
                "bill_date": serializers.DateField(),
                "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                "description": serializers.CharField(),
                "bill": serializers.FileField(required=False),
            },
        ),
        responses={201: ClaimSerializer},
    )
    def create(self, request: Request) -> Response:
        employee = my_employee(request)
        if not request.perms.has("reimbursement.create"):
            return error_response("permission_denied", "You cannot submit claims.", 403)
        category = ReimbursementCategory.objects.filter(
            company=employee.company, code=request.data.get("category")
        ).first()
        if category is None:
            return error_response("invalid", "Choose a category.", 400, {"category": ["Required."]})
        try:
            bill_date = dt.date.fromisoformat(str(request.data.get("bill_date")))
            amount = Decimal(str(request.data.get("amount")))
        except Exception:
            return error_response("invalid", "Check the date and amount.", 400)
        claim = inputs.submit_claim(
            employee,
            request.user,
            category,
            bill_date,
            amount,
            str(request.data.get("description", "")),
            request.FILES.get("bill"),
        )
        return Response(ClaimSerializer(claim).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=ClaimSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        return Response(ClaimSerializer(inputs.cancel_claim(self.get_object(), request.user)).data)

    @extend_schema(responses=CategorySerializer(many=True))
    @action(detail=False, methods=["get"])
    def categories(self, request: Request) -> Response:
        employee = my_employee(request)
        services.ensure_setup(employee.company)
        return Response(
            CategorySerializer(
                ReimbursementCategory.objects.filter(company=employee.company, is_active=True),
                many=True,
            ).data
        )


class MyLoanViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = LoanSerializer
    lookup_field = "public_id"

    def get_queryset(self) -> QuerySet[Loan]:
        return Loan.objects.filter(employee__user=self.request.user).select_related("employee")

    def get_serializer_context(self) -> dict[str, Any]:
        return {**super().get_serializer_context(), "with_schedule": True}

    @extend_schema(
        request=inline_serializer(
            "LoanIn",
            {
                "loan_type": serializers.ChoiceField(choices=Loan.LoanType.choices),
                "principal": serializers.DecimalField(max_digits=14, decimal_places=2),
                "tenure_months": serializers.IntegerField(),
                "purpose": serializers.CharField(),
            },
        ),
        responses={201: LoanSerializer},
    )
    def create(self, request: Request) -> Response:
        employee = my_employee(request)
        if not request.perms.has("loan.create"):
            return error_response("permission_denied", "You cannot apply for loans.", 403)
        loan_type = request.data.get("loan_type", "loan")
        if loan_type not in Loan.LoanType.values:
            return error_response("invalid", "Choose a type.", 400, {"loan_type": ["Invalid."]})
        try:
            principal = Decimal(str(request.data.get("principal")))
            tenure = int(request.data.get("tenure_months"))
        except Exception:
            return error_response("invalid", "Enter the amount and tenure.", 400)
        loan = loans.apply(
            employee,
            request.user,
            loan_type,
            principal,
            tenure,
            str(request.data.get("purpose", "")),
        )
        return Response(LoanSerializer(loan).data, status=status.HTTP_201_CREATED)
