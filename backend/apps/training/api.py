"""Training API: programmes and sessions (HR), nominations (HR/managers), attendance,
my training (ESS: enrol, cancel, feedback)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import employee_in_scope, my_employee
from apps.core import audit, notifications
from apps.core.api.base import CompanyContextMixin
from apps.employees.models import Employee

from . import services
from .models import Enrollment, Program, Session


def program_json(p: Program) -> dict[str, Any]:
    return {
        "public_id": str(p.public_id),
        "title": p.title,
        "description": p.description,
        "category": p.category,
        "mode": p.mode,
        "duration_hours": str(p.duration_hours),
        "is_mandatory": p.is_mandatory,
        "self_enrol": p.self_enrol,
        "is_active": p.is_active,
    }


def session_json(s: Session, *, roster: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "public_id": str(s.public_id),
        "program": {
            "public_id": str(s.program.public_id),
            "title": s.program.title,
            "self_enrol": s.program.self_enrol,
        },
        "starts_at": s.starts_at,
        "ends_at": s.ends_at,
        "location": s.location,
        "trainer": s.trainer,
        "capacity": s.capacity,
        "status": s.status,
        "seats_taken": services.seats_taken(s),
    }
    if roster:
        data["enrollments"] = [
            {
                "id": e.pk,
                "employee": {
                    "public_id": str(e.employee.public_id),
                    "name": e.employee.full_name,
                    "employee_code": e.employee.employee_code,
                },
                "status": e.status,
                "rating": e.rating,
                "feedback": e.feedback,
            }
            for e in s.enrollments.select_related("employee").order_by("employee__employee_code")
        ]
    return data


class ProgramIn(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    category = serializers.CharField(required=False, allow_blank=True, default="")
    mode = serializers.ChoiceField(choices=Program.Mode.choices, default=Program.Mode.CLASSROOM)
    duration_hours = serializers.DecimalField(max_digits=5, decimal_places=1, default=1)
    is_mandatory = serializers.BooleanField(default=False)
    self_enrol = serializers.BooleanField(default=True)
    is_active = serializers.BooleanField(default=True)


class ProgramViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "training"
    min_scope = "company"
    lookup_field = "public_id"
    pagination_class = None
    action_permissions = {"create": "edit", "partial_update": "edit"}

    def get_queryset(self) -> Any:
        return Program.objects.filter(company=self.require_company(self.request))

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return ProgramIn

    @extend_schema(operation_id="training_programs_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response([program_json(p) for p in self.get_queryset()])

    @extend_schema(request=ProgramIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        s = ProgramIn(data=request.data)
        s.is_valid(raise_exception=True)
        company = self.require_company(request)
        p = Program.objects.create(tenant_id=company.tenant_id, company=company, **s.validated_data)
        audit.record("create", p, after={"title": p.title})
        return Response(program_json(p), status=status.HTTP_201_CREATED)

    @extend_schema(request=ProgramIn, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        p = self.get_object()
        s = ProgramIn(data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        for k, v in s.validated_data.items():
            setattr(p, k, v)
        p.save()
        return Response(program_json(p))


class SessionViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """Everyone with training.view can see sessions; creating needs company scope (HR);
    nominating works for people in your scope (managers: their team)."""

    permission_module = "training"
    lookup_field = "public_id"
    action_permissions = {
        "create": "edit",
        "nominate": "create",
        "attendance": "edit",
        "cancel": "edit",
    }

    def get_queryset(self) -> Any:
        qs = Session.objects.filter(company=self.require_company(self.request)).select_related(
            "program"
        )
        if self.request.query_params.get("upcoming"):
            qs = qs.filter(starts_at__gte=timezone.now(), status=Session.Status.SCHEDULED)
        return qs.order_by(
            "-starts_at" if not self.request.query_params.get("upcoming") else "starts_at"
        )

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    def _company_scope(self, request: Request, action_name: str) -> None:
        if not request.perms.at_least(f"training.{action_name}", "company"):
            self.permission_denied(request)

    @extend_schema(operation_id="training_sessions_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([session_json(s) for s in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(
            session_json(self.get_object(), roster=request.perms.at_least("training.view", "team"))
        )

    @extend_schema(
        request=inline_serializer(
            "SessionIn",
            {
                "program": serializers.UUIDField(),
                "starts_at": serializers.DateTimeField(),
                "ends_at": serializers.DateTimeField(),
                "location": serializers.CharField(required=False),
                "trainer": serializers.CharField(required=False),
                "capacity": serializers.IntegerField(required=False),
            },
        ),
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        self._company_scope(request, "edit")
        company = self.require_company(request)
        program = Program.objects.filter(
            company=company, public_id=request.data.get("program")
        ).first()
        if program is None:
            raise serializers.ValidationError({"program": "Unknown."})
        try:
            starts = dt.datetime.fromisoformat(str(request.data.get("starts_at")))
            ends = dt.datetime.fromisoformat(str(request.data.get("ends_at")))
        except ValueError as exc:
            raise serializers.ValidationError({"starts_at": "Use ISO date-times."}) from exc
        starts = timezone.make_aware(starts) if timezone.is_naive(starts) else starts
        ends = timezone.make_aware(ends) if timezone.is_naive(ends) else ends
        if ends <= starts:
            raise serializers.ValidationError({"ends_at": "Must be after the start."})
        s = Session.objects.create(
            tenant_id=company.tenant_id,
            company=company,
            program=program,
            starts_at=starts,
            ends_at=ends,
            location=str(request.data.get("location", ""))[:300],
            trainer=str(request.data.get("trainer", ""))[:120],
            capacity=max(1, int(request.data.get("capacity") or 20)),
        )
        audit.record("create", s, after={"program": program.title})
        return Response(session_json(s, roster=True), status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer(
            "Nominate", {"employees": serializers.ListField(child=serializers.UUIDField())}
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def nominate(self, request: Request, public_id: str | None = None) -> Response:
        s = self.get_object()
        people: list[Employee] = [
            employee_in_scope(request, str(pid), "training.create")
            for pid in request.data.get("employees") or []
        ]
        if not people:
            raise serializers.ValidationError({"employees": "Choose who to nominate."})
        for emp in people:
            services.enroll(s, emp, request.user, nominated=True)
        users = [e.user for e in people if e.user]
        notifications.notify(
            users,
            "training.nominated",
            {
                "program": s.program.title,
                "when": timezone.localtime(s.starts_at).strftime("%d-%m-%Y %H:%M"),
            },
            link="/me/training",
        )
        return Response(session_json(s, roster=True))

    @extend_schema(
        request=inline_serializer(
            "Attendance", {"attended": serializers.ListField(child=serializers.UUIDField())}
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def attendance(self, request: Request, public_id: str | None = None) -> Response:
        self._company_scope(request, "edit")
        s = self.get_object()
        ids = set(
            Employee.objects.filter(
                company=s.company, public_id__in=request.data.get("attended") or []
            ).values_list("pk", flat=True)
        )
        return Response(session_json(services.mark_attendance(s, ids), roster=True))

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        self._company_scope(request, "edit")
        s = self.get_object()
        s.status = Session.Status.CANCELLED
        s.save(update_fields=["status", "updated_at"])
        s.enrollments.filter(status__in=services.LIVE).update(status=Enrollment.Status.CANCELLED)
        audit.record("cancel", s)
        return Response(session_json(s, roster=True))


class MyTrainingView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        mine = (
            Enrollment.objects.filter(employee=employee)
            .select_related("session__program")
            .order_by("-session__starts_at")
        )
        enrolled = {e.session_id for e in mine if e.status in services.LIVE}
        open_sessions = (
            Session.objects.filter(
                company=employee.company,
                status=Session.Status.SCHEDULED,
                starts_at__gt=timezone.now(),
                program__is_active=True,
                program__self_enrol=True,
            )
            .exclude(pk__in=enrolled)
            .select_related("program")
            .annotate(taken=Count("enrollments", filter=Q(enrollments__status__in=services.LIVE)))
            .order_by("starts_at")[:20]
        )
        return Response(
            {
                "mine": [
                    {
                        "id": e.pk,
                        "status": e.status,
                        "rating": e.rating,
                        "feedback": e.feedback,
                        "session": session_json(e.session),
                    }
                    for e in mine
                ],
                "open": [session_json(s) for s in open_sessions if s.taken < s.capacity],
            }
        )


class MyTrainingActionView(CompanyContextMixin, APIView):
    @extend_schema(
        request=inline_serializer(
            "MyTrainingAction",
            {
                "action": serializers.CharField(),
                "rating": serializers.IntegerField(required=False),
                "feedback": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    def post(self, request: Request, session_id: str) -> Response:
        employee = my_employee(request)
        s = (
            Session.objects.filter(company=employee.company, public_id=session_id)
            .select_related("program")
            .first()
        )
        if s is None:
            raise Http404
        what = request.data.get("action")
        if what == "enrol":
            if not request.perms.has("training.create"):
                raise serializers.ValidationError("You cannot enrol yourself.")
            services.enroll(s, employee, request.user, nominated=False)
        else:
            e = Enrollment.objects.filter(session=s, employee=employee).first()
            if e is None:
                raise Http404
            if what == "cancel":
                services.cancel(e)
            elif what == "feedback":
                try:
                    rating = int(request.data.get("rating"))
                except (TypeError, ValueError) as exc:
                    raise serializers.ValidationError({"rating": "Rate 1 to 5."}) from exc
                services.give_feedback(e, rating, str(request.data.get("feedback", "")))
            else:
                raise serializers.ValidationError({"action": "enrol, cancel or feedback."})
        return Response({"ok": True})
