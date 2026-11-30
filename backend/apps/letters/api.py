"""Letters API: versioned templates, preview, generate for an employee, download."""

from __future__ import annotations

from typing import Any

from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from apps.attendance.api import employee_in_scope
from apps.core import audit
from apps.core.api.base import CompanyContextMixin

from . import services
from .models import GeneratedLetter, LetterTemplate, LetterType

SAMPLE = {
    "candidate": {"name": "Asha Nayak", "email": "asha@example.com"},
    "offer": {
        "designation": "Engineer",
        "department": "Engineering",
        "branch": "Bhubaneswar",
        "joining_date": "01-01-2027",
        "annual_ctc": "₹6,00,000",
        "valid_until": "15-12-2026",
    },
    "salary": {"annual_ctc": "₹6,00,000"},
    "salary_lines": [{"name": "Basic", "monthly": "₹20,000", "annual": "₹2,40,000"}],
    "confirmation_date": "01-07-2026",
    "increment": {"old_ctc": "₹6,00,000", "new_ctc": "₹6,60,000", "effective_from": "01-04-2026"},
    "transfer": {
        "from_branch": "Bhubaneswar",
        "to_branch": "Pune",
        "from_department": "Engineering",
        "to_department": "Engineering",
        "effective_from": "01-12-2026",
    },
    "exit": {"last_working_day": "31-12-2026", "resignation_date": "01-12-2026"},
    "fnf": {
        "lines": [{"label": "Leave encashment", "kind": "earning", "amount": "₹12,000"}],
        "net_payable": "₹12,000",
        "net_payable_words": "Rupees twelve thousand only",
    },
    "employee": {
        "name": "Asha Nayak",
        "first_name": "Asha",
        "code": "EMP0001",
        "designation": "Engineer",
        "department": "Engineering",
        "branch": "Bhubaneswar",
        "date_of_joining": "01-01-2024",
        "email": "asha@company.example",
        "manager": "R. Das",
    },
}


def template_json(t: LetterTemplate) -> dict[str, Any]:
    return {
        "public_id": str(t.public_id),
        "letter_type": t.letter_type,
        "name": t.name,
        "version": t.version,
        "subject": t.subject,
        "body": t.body,
        "is_active": t.is_active,
        "created_at": t.created_at,
    }


def letter_json(g: GeneratedLetter) -> dict[str, Any]:
    return {
        "public_id": str(g.public_id),
        "letter_type": g.letter_type,
        "template": {"name": g.template.name, "version": g.template.version},
        "employee": (
            {
                "public_id": str(g.employee.public_id),
                "name": g.employee.full_name,
                "employee_code": g.employee.employee_code,
            }
            if g.employee
            else None
        ),
        "recipient_name": g.recipient_name,
        "issued_on": g.issued_on,
        "source": g.source,
    }


class LetterTemplateIn(serializers.Serializer):
    letter_type = serializers.ChoiceField(choices=LetterType.choices)
    name = serializers.CharField(max_length=120)
    subject = serializers.CharField(required=False, allow_blank=True, default="")
    body = serializers.CharField()


class TemplateViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "letter"
    min_scope = "company"
    lookup_field = "public_id"
    pagination_class = None
    action_permissions = {
        "create": "edit",
        "preview": "view",
        "placeholders": "view",
        "versions": "view",
    }

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        services.ensure_defaults(company)
        qs = LetterTemplate.objects.filter(company=company)
        if self.action == "list" and not self.request.query_params.get("all"):
            qs = qs.filter(is_active=True)
        return qs.order_by("letter_type", "name", "-version")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return LetterTemplateIn

    @extend_schema(operation_id="letters_templates_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response([template_json(t) for t in self.get_queryset()])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(template_json(self.get_object()))

    @extend_schema(request=LetterTemplateIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        s = LetterTemplateIn(data=request.data)
        s.is_valid(raise_exception=True)
        tpl = services.save_template(
            self.require_company(request), user=request.user, **s.validated_data
        )
        return Response(template_json(tpl), status=status.HTTP_201_CREATED)

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def versions(self, request: Request, public_id: str | None = None) -> Response:
        t = self.get_object()
        rows = LetterTemplate.objects.filter(
            company=t.company, letter_type=t.letter_type, name=t.name
        ).order_by("-version")
        return Response([template_json(x) for x in rows])

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"])
    def placeholders(self, request: Request) -> Response:
        return Response({str(k): v for k, v in services.PLACEHOLDERS.items()})

    @extend_schema(
        request=inline_serializer(
            "LetterPreview",
            {"body": serializers.CharField(), "subject": serializers.CharField(required=False)},
        ),
        responses={200: dict},
    )
    @action(detail=False, methods=["post"])
    def preview(self, request: Request) -> Response:
        company = self.require_company(request)
        ctx = {**SAMPLE, **services.base_context(company), "employee": SAMPLE["employee"]}
        body = services.render_body(str(request.data.get("body", "")), ctx)
        subject = services.render_body(str(request.data.get("subject", "")), ctx)
        return Response({"subject": subject, "html": body})


class LetterGenerateIn(serializers.Serializer):
    letter_type = serializers.ChoiceField(
        choices=[
            LetterType.CONFIRMATION,
            LetterType.INCREMENT,
            LetterType.EXPERIENCE,
            LetterType.CUSTOM,
            LetterType.APPOINTMENT,
        ]
    )
    employee = serializers.UUIDField()
    template = serializers.UUIDField(required=False)
    confirmation_date = serializers.DateField(required=False)


class LetterViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "letter"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {"generate": "create", "download": "view"}

    def get_queryset(self) -> Any:
        qs = GeneratedLetter.objects.filter(
            company=self.require_company(self.request)
        ).select_related("template", "employee")
        p = self.request.query_params
        if emp := p.get("employee"):
            qs = qs.filter(employee__public_id=emp)
        if t := p.get("letter_type"):
            qs = qs.filter(letter_type=t)
        return qs.order_by("-created_at")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return LetterGenerateIn

    @extend_schema(
        parameters=[OpenApiParameter("employee", str), OpenApiParameter("letter_type", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([letter_json(g) for g in page or []])

    @extend_schema(request=LetterGenerateIn, responses={201: dict})
    @action(detail=False, methods=["post"])
    def generate(self, request: Request) -> Response:
        from apps.payroll.models import EmployeeSalary

        s = LetterGenerateIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        employee = employee_in_scope(request, str(d["employee"]), "letter.create")
        company = employee.company
        template = None
        if d.get("template"):
            template = LetterTemplate.objects.filter(
                company=company, public_id=d["template"]
            ).first()
            if template is None or template.letter_type != d["letter_type"]:
                raise serializers.ValidationError({"template": "Choose a template of this type."})
        ctx: dict[str, Any] = {}
        salaries = list(
            EmployeeSalary.objects.filter(employee=employee).order_by("-effective_from")[:2]
        )
        if d["letter_type"] == LetterType.CONFIRMATION:
            day = (
                d.get("confirmation_date")
                or employee.date_of_confirmation
                or employee.probation_end_date
            )
            if day is None:
                raise serializers.ValidationError(
                    {"confirmation_date": "Enter the confirmation date."}
                )
            ctx["confirmation_date"] = services.date(day)
        if d["letter_type"] == LetterType.INCREMENT:
            if len(salaries) < 2:
                raise serializers.ValidationError(
                    {"letter_type": "There is no salary revision to write about."}
                )
            ctx["increment"] = {
                "old_ctc": services.money(salaries[1].annual_ctc),
                "new_ctc": services.money(salaries[0].annual_ctc),
                "effective_from": services.date(salaries[0].effective_from),
            }
        if salaries:
            ctx["salary"] = {"annual_ctc": services.money(salaries[0].annual_ctc)}
        if d["letter_type"] == LetterType.EXPERIENCE:
            ctx["exit"] = {
                "last_working_day": services.date(employee.date_of_leaving),
                "resignation_date": "",
            }
        letter = services.generate(
            company,
            d["letter_type"],
            context=ctx,
            recipient_name=employee.full_name,
            employee=employee,
            template=template,
            user=request.user,
        )
        return Response(letter_json(letter), status=status.HTTP_201_CREATED)

    @extend_schema(responses=inline_serializer("LetterUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def download(self, request: Request, public_id: str | None = None) -> Response:
        g = self.get_queryset().filter(public_id=public_id).first()
        if g is None:
            raise Http404
        audit.record("download", g)
        return Response({"url": g.file.url})
