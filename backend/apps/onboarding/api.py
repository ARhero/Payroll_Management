"""Onboarding API: checklist templates, joiner tasks (HR, manager, employee views)."""

from __future__ import annotations

from typing import Any

from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import employee_in_scope, my_employee
from apps.core.api.base import CompanyContextMixin
from apps.employees.selectors import employees_for

from . import services
from .models import Category, OnboardingTask, OnboardingTemplate, Owner, TemplateTask


def task_json(t: OnboardingTask) -> dict[str, Any]:
    return {
        "public_id": str(t.public_id),
        "employee": {
            "public_id": str(t.employee.public_id),
            "name": t.employee.full_name,
            "employee_code": t.employee.employee_code,
        },
        "title": t.title,
        "description": t.description,
        "category": t.category,
        "owner": t.owner,
        "due_date": t.due_date,
        "status": t.status,
        "notes": t.notes,
        "completed_at": t.completed_at,
    }


class OnboardingTemplateTaskIn(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    category = serializers.ChoiceField(choices=Category.choices, default=Category.OTHER)
    owner = serializers.ChoiceField(choices=Owner.choices, default=Owner.HR)
    due_offset_days = serializers.IntegerField(default=0)


class OnboardingTemplateIn(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    is_default = serializers.BooleanField(default=False)
    tasks = OnboardingTemplateTaskIn(many=True)


def template_json(t: OnboardingTemplate) -> dict[str, Any]:
    return {
        "public_id": str(t.public_id),
        "name": t.name,
        "is_default": t.is_default,
        "is_active": t.is_active,
        "tasks": [
            {
                "title": x.title,
                "description": x.description,
                "category": x.category,
                "owner": x.owner,
                "due_offset_days": x.due_offset_days,
            }
            for x in t.tasks.all()
        ],
    }


class TemplateViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "onboarding"
    min_scope = "company"
    lookup_field = "public_id"
    pagination_class = None
    action_permissions = {"create": "create", "partial_update": "edit"}

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        services.ensure_default_template(company)
        return OnboardingTemplate.objects.filter(company=company, is_active=True).prefetch_related(
            "tasks"
        )

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return OnboardingTemplateIn

    @extend_schema(responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response([template_json(t) for t in self.get_queryset()])

    def _save(self, tpl: OnboardingTemplate, data: dict[str, Any]) -> None:
        if data.get("is_default"):
            OnboardingTemplate.objects.filter(company=tpl.company).exclude(pk=tpl.pk).update(
                is_default=False
            )
        tpl.tasks.all().delete()
        TemplateTask.objects.bulk_create(
            TemplateTask(template=tpl, order=i, **t) for i, t in enumerate(data["tasks"])
        )

    @extend_schema(request=OnboardingTemplateIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        s = OnboardingTemplateIn(data=request.data)
        s.is_valid(raise_exception=True)
        company = self.require_company(request)
        tpl = OnboardingTemplate.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            name=s.validated_data["name"],
            is_default=s.validated_data["is_default"],
        )
        self._save(tpl, s.validated_data)
        return Response(template_json(tpl), status=status.HTTP_201_CREATED)

    @extend_schema(request=OnboardingTemplateIn, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tpl = self.get_object()
        s = OnboardingTemplateIn(data=request.data)
        s.is_valid(raise_exception=True)
        tpl.name, tpl.is_default = s.validated_data["name"], s.validated_data["is_default"]
        tpl.save()
        self._save(tpl, s.validated_data)
        return Response(template_json(tpl))


class TaskViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """Tasks for employees in the caller's scope (HR: company, managers: their team)."""

    permission_module = "onboarding"
    lookup_field = "public_id"
    action_permissions = {"start": "create", "update_task": "edit"}

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        allowed = employees_for(
            self.request.user.pk, company.pk, self.request.perms, "onboarding.view"
        )
        qs = OnboardingTask.objects.filter(company=company, employee__in=allowed).select_related(
            "employee"
        )
        p = self.request.query_params
        if emp := p.get("employee"):
            qs = qs.filter(employee__public_id=emp)
        if s := p.get("status"):
            qs = qs.filter(status__in=s.split(","))
        if o := p.get("owner"):
            qs = qs.filter(owner__in=o.split(","))
        return qs.order_by("due_date", "employee__employee_code", "order")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter("employee", str),
            OpenApiParameter("status", str),
            OpenApiParameter("owner", str),
        ],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([task_json(t) for t in page or []])

    @extend_schema(
        request=inline_serializer(
            "OnboardStart",
            {
                "employee": serializers.UUIDField(),
                "template": serializers.UUIDField(required=False),
            },
        ),
        responses={201: dict},
    )
    @action(detail=False, methods=["post"])
    def start(self, request: Request) -> Response:
        employee = employee_in_scope(
            request, str(request.data.get("employee")), "onboarding.create"
        )
        tpl = None
        if request.data.get("template"):
            tpl = OnboardingTemplate.objects.filter(
                company=employee.company, public_id=request.data.get("template")
            ).first()
            if tpl is None:
                raise serializers.ValidationError({"template": "Unknown."})
        tasks = services.start(employee, tpl)
        return Response({"tasks": len(tasks)}, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer(
            "TaskUpdate",
            {"status": serializers.CharField(), "notes": serializers.CharField(required=False)},
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="update")
    def update_task(self, request: Request, public_id: str | None = None) -> Response:
        task = self.get_queryset().filter(public_id=public_id).first()
        if task is None:
            raise Http404
        is_admin = request.perms.at_least("onboarding.edit", "company")
        if not services.can_complete(task, request.user, is_admin=is_admin):
            raise serializers.ValidationError("This task belongs to someone else.")
        task = services.update_task(
            task, request.user, str(request.data.get("status")), str(request.data.get("notes", ""))
        )
        return Response(task_json(task))


class MyTasksView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        tasks = OnboardingTask.objects.filter(employee=employee).select_related("employee")
        return Response(
            {"progress": services.progress(employee), "tasks": [task_json(t) for t in tasks]}
        )


class MyTaskUpdateView(CompanyContextMixin, APIView):
    @extend_schema(
        request=inline_serializer(
            "MyTaskUpdate",
            {"status": serializers.CharField(), "notes": serializers.CharField(required=False)},
        ),
        responses={200: dict},
    )
    def post(self, request: Request, public_id: str) -> Response:
        employee = my_employee(request)
        task = OnboardingTask.objects.filter(employee=employee, public_id=public_id).first()
        if task is None or not services.can_complete(task, request.user, is_admin=False):
            raise Http404
        task = services.update_task(
            task, request.user, str(request.data.get("status")), str(request.data.get("notes", ""))
        )
        return Response(task_json(task))
