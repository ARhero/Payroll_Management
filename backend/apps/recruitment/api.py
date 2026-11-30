"""Recruitment API: openings, pipeline, applications, interviews and feedback, offers; public
careers page and offer response (no login)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.core import audit, context
from apps.core.api.base import CompanyContextMixin
from apps.employees.models import Employee
from apps.org.models import Branch, Department, Designation, Grade

from . import services
from .models import PIPELINE, Application, Interview, JobOpening, Offer, Stage


def _fk(model: Any, company: Any, value: Any, field: str, required: bool = True) -> Any:
    if value in (None, ""):
        if required:
            raise serializers.ValidationError({field: "Required."})
        return None
    obj = model.objects.filter(company=company, public_id=value).first()
    if obj is None:
        raise serializers.ValidationError({field: "Unknown."})
    return obj


def ref(obj: Any) -> dict[str, Any] | None:
    if obj is None:
        return None
    return {"public_id": str(obj.public_id), "name": getattr(obj, "full_name", None) or obj.name}


# ============================================================================ openings
def opening_json(o: JobOpening, counts: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "public_id": str(o.public_id),
        "title": o.title,
        "department": ref(o.department),
        "designation": ref(o.designation),
        "branch": ref(o.branch),
        "employment_type": o.employment_type,
        "positions": o.positions,
        "description": o.description,
        "requirements": o.requirements,
        "experience_min": o.experience_min,
        "experience_max": o.experience_max,
        "ctc_min": str(o.ctc_min) if o.ctc_min is not None else None,
        "ctc_max": str(o.ctc_max) if o.ctc_max is not None else None,
        "hiring_manager": ref(o.hiring_manager),
        "status": o.status,
        "is_public": o.is_public,
        "closes_on": o.closes_on,
        "opened_at": o.opened_at,
        "counts": counts,
    }


class OpeningIn(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    department = serializers.UUIDField()
    designation = serializers.UUIDField()
    branch = serializers.UUIDField()
    employment_type = serializers.CharField(required=False, default="permanent")
    positions = serializers.IntegerField(min_value=1, default=1)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    requirements = serializers.CharField(required=False, allow_blank=True, default="")
    experience_min = serializers.IntegerField(min_value=0, default=0)
    experience_max = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    ctc_min = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, allow_null=True
    )
    ctc_max = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, allow_null=True
    )
    hiring_manager = serializers.UUIDField(required=False, allow_null=True)
    is_public = serializers.BooleanField(default=True)
    closes_on = serializers.DateField(required=False, allow_null=True)


class OpeningViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "recruitment"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {
        "create": "create",
        "partial_update": "edit",
        "set_status": "edit",
        "pipeline": "view",
    }

    def get_queryset(self) -> Any:
        qs = JobOpening.objects.filter(company=self.require_company(self.request)).select_related(
            "department", "designation", "branch", "hiring_manager"
        )
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status__in=s.split(","))
        return qs.annotate(
            active=Count(
                "applications", filter=~Q(applications__stage__in=["rejected", "withdrawn"])
            )
        ).order_by("-created_at")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return OpeningIn

    def _data(self, request: Request, partial: bool) -> dict[str, Any]:
        s = OpeningIn(data=request.data, partial=partial)
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        company = self.require_company(request)
        for key, model in (
            ("department", Department),
            ("designation", Designation),
            ("branch", Branch),
        ):
            if key in d:
                d[key] = _fk(model, company, d[key], key)
        if "hiring_manager" in d:
            d["hiring_manager"] = _fk(
                Employee, company, d["hiring_manager"], "hiring_manager", required=False
            )
        return d

    @extend_schema(
        operation_id="recruitment_openings_list",
        parameters=[OpenApiParameter("status", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(
            [
                {
                    **opening_json(o),
                    "active_applications": o.active,
                    "hired": services.hired_count(o),
                }
                for o in page or []
            ]
        )

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        o = self.get_object()
        return Response(opening_json(o, services.pipeline_counts(o)))

    @extend_schema(request=OpeningIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        company = self.require_company(request)
        o = JobOpening.objects.create(
            tenant_id=company.tenant_id, company=company, **self._data(request, False)
        )
        audit.record("create", o, after={"title": o.title})
        return Response(opening_json(o), status=status.HTTP_201_CREATED)

    @extend_schema(request=OpeningIn, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        o = self.get_object()
        before = audit.snapshot(o)
        for k, v in self._data(request, True).items():
            setattr(o, k, v)
        o.save()
        audit.record("update", o, before=before, after=audit.snapshot(o))
        return Response(opening_json(o))

    @extend_schema(
        request=inline_serializer("OpeningStatus", {"status": serializers.CharField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request: Request, public_id: str | None = None) -> Response:
        return Response(
            opening_json(
                services.set_opening_status(self.get_object(), str(request.data.get("status")))
            )
        )

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def pipeline(self, request: Request, public_id: str | None = None) -> Response:
        o = self.get_object()
        apps = (
            Application.objects.filter(opening=o)
            .select_related("candidate")
            .prefetch_related("interviews__feedback")
            .order_by("-stage_changed_at")
        )
        columns: dict[str, list[dict[str, Any]]] = {
            str(s): [] for s in [*PIPELINE, Stage.REJECTED, Stage.WITHDRAWN]
        }
        for a in apps:
            columns[a.stage].append(application_card(a))
        return Response({"opening": opening_json(o), "columns": columns})


# ============================================================================ applications
def application_card(a: Application) -> dict[str, Any]:
    c = a.candidate
    ratings = [f.rating for iv in a.interviews.all() for f in iv.feedback.all()]
    return {
        "public_id": str(a.public_id),
        "candidate": {
            "name": c.full_name,
            "email": c.email,
            "experience_years": str(c.experience_years),
            "current_company": c.current_company,
            "source": c.source,
        },
        "stage": a.stage,
        "stage_changed_at": a.stage_changed_at,
        "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
    }


def offer_json(o: Offer) -> dict[str, Any]:
    return {
        "public_id": str(o.public_id),
        "designation": ref(o.designation),
        "department": ref(o.department),
        "branch": ref(o.branch),
        "grade": ref(o.grade),
        "reporting_manager": ref(o.reporting_manager),
        "employment_type": o.employment_type,
        "joining_date": o.joining_date,
        "annual_ctc": str(o.annual_ctc),
        "structure": ref(o.structure),
        "valid_until": o.valid_until,
        "status": o.status,
        "has_letter": o.letter_id is not None,
        "sent_at": o.sent_at,
        "responded_at": o.responded_at,
        "decline_reason": o.decline_reason,
        "employee": (
            {"public_id": str(o.employee.public_id), "employee_code": o.employee.employee_code}
            if o.employee
            else None
        ),
    }


def application_json(a: Application) -> dict[str, Any]:
    c = a.candidate
    return {
        **application_card(a),
        "opening": {"public_id": str(a.opening.public_id), "title": a.opening.title},
        "candidate": {
            "public_id": str(c.public_id),
            "name": c.full_name,
            "first_name": c.first_name,
            "last_name": c.last_name,
            "email": c.email,
            "phone": c.phone,
            "current_company": c.current_company,
            "experience_years": str(c.experience_years),
            "current_ctc": str(c.current_ctc) if c.current_ctc is not None else None,
            "expected_ctc": str(c.expected_ctc) if c.expected_ctc is not None else None,
            "notice_period_days": c.notice_period_days,
            "location": c.location,
            "source": c.source,
            "has_resume": bool(c.resume),
        },
        "rejection_reason": a.rejection_reason,
        "notes": a.notes,
        "interviews": [interview_json(iv) for iv in a.interviews.all().order_by("scheduled_at")],
        "offer": offer_json(a.offer) if hasattr(a, "offer") else None,
    }


def interview_json(iv: Interview, *, with_feedback: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "public_id": str(iv.public_id),
        "round_name": iv.round_name,
        "scheduled_at": iv.scheduled_at,
        "duration_minutes": iv.duration_minutes,
        "mode": iv.mode,
        "location": iv.location,
        "status": iv.status,
        "interviewers": [
            {"id": u.pk, "name": u.full_name or u.email} for u in iv.interviewers.all()
        ],
    }
    if with_feedback:
        data["feedback"] = [
            {
                "interviewer": f.interviewer.full_name or f.interviewer.email,
                "rating": f.rating,
                "recommendation": f.recommendation,
                "comments": f.comments,
                "submitted_at": f.submitted_at,
            }
            for f in iv.feedback.select_related("interviewer")
        ]
    return data


class OfferIn(serializers.Serializer):
    designation = serializers.UUIDField()
    department = serializers.UUIDField()
    branch = serializers.UUIDField()
    grade = serializers.UUIDField(required=False, allow_null=True)
    reporting_manager = serializers.UUIDField(required=False, allow_null=True)
    employment_type = serializers.CharField(default="permanent")
    joining_date = serializers.DateField()
    annual_ctc = serializers.DecimalField(max_digits=14, decimal_places=2)
    structure = serializers.UUIDField()
    valid_until = serializers.DateField()


class ApplicationViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "recruitment"
    min_scope = "company"
    lookup_field = "public_id"
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    action_permissions = {
        "create": "create",
        "move": "edit",
        "resume": "view",
        "interviews": "edit",
        "offer": "edit",
        "send_offer": "edit",
        "offer_response": "edit",
        "withdraw_offer": "edit",
        "convert": "approve",
        "offer_letter": "view",
    }

    def get_queryset(self) -> Any:
        qs = Application.objects.filter(company=self.require_company(self.request)).select_related(
            "candidate", "opening"
        )
        p = self.request.query_params
        if o := p.get("opening"):
            qs = qs.filter(opening__public_id=o)
        if s := p.get("stage"):
            qs = qs.filter(stage__in=s.split(","))
        if q := p.get("q"):
            qs = qs.filter(
                Q(candidate__first_name__icontains=q)
                | Q(candidate__last_name__icontains=q)
                | Q(candidate__email__icontains=q)
            )
        return qs.order_by("-created_at")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(
        operation_id="recruitment_applications_list",
        parameters=[OpenApiParameter("opening", str), OpenApiParameter("stage", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset().prefetch_related("interviews__feedback"))
        return self.get_paginated_response(
            [{**application_card(a), "opening": a.opening.title} for a in page or []]
        )

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(application_json(self.get_object()))

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "ApplicationIn",
                {
                    "opening": serializers.UUIDField(),
                    "first_name": serializers.CharField(),
                    "last_name": serializers.CharField(required=False),
                    "email": serializers.EmailField(),
                    "phone": serializers.CharField(required=False),
                    "source": serializers.CharField(required=False),
                    "resume": serializers.FileField(required=False),
                },
            )
        },
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        company = self.require_company(request)
        opening = _fk(JobOpening, company, request.data.get("opening"), "opening")
        data = {
            k: request.data.get(k)
            for k in (
                "first_name",
                "last_name",
                "email",
                "phone",
                "current_company",
                "experience_years",
                "current_ctc",
                "expected_ctc",
                "notice_period_days",
                "location",
            )
        }
        data = {k: v for k, v in data.items() if v not in (None, "")}
        source = request.data.get("source") or "direct"
        app = services.add_application(
            opening, data, resume=request.FILES.get("resume"), source=source
        )
        return Response(application_json(app), status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer(
            "Move",
            {"stage": serializers.CharField(), "reason": serializers.CharField(required=False)},
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def move(self, request: Request, public_id: str | None = None) -> Response:
        app = services.move(
            self.get_object(),
            str(request.data.get("stage")),
            reason=str(request.data.get("reason", "")),
        )
        return Response(application_json(app))

    @extend_schema(responses=inline_serializer("ResumeUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def resume(self, request: Request, public_id: str | None = None) -> Response:
        c = self.get_object().candidate
        if not c.resume:
            raise Http404
        audit.record("download", c, after={"file": "resume"})
        return Response({"url": c.resume.url})

    @extend_schema(
        request=inline_serializer(
            "InterviewIn",
            {
                "round_name": serializers.CharField(),
                "scheduled_at": serializers.DateTimeField(),
                "duration_minutes": serializers.IntegerField(required=False),
                "mode": serializers.CharField(required=False),
                "location": serializers.CharField(required=False),
                "interviewers": serializers.ListField(
                    child=serializers.IntegerField(), required=False
                ),
                "interviewer_employees": serializers.ListField(
                    child=serializers.UUIDField(), required=False
                ),
            },
        ),
        responses={201: dict},
    )
    @action(detail=True, methods=["post"])
    def interviews(self, request: Request, public_id: str | None = None) -> Response:
        app = self.get_object()
        ids = list(request.data.get("interviewers") or [])
        emp_ids = list(request.data.get("interviewer_employees") or [])
        if emp_ids:  # pick interviewers by employee (they need a login)
            found = Employee.objects.filter(
                company=app.company, public_id__in=emp_ids, user__isnull=False
            )
            if found.count() != len(set(emp_ids)):
                raise serializers.ValidationError(
                    {"interviewers": "Every interviewer needs a login."}
                )
            ids += [e.user_id for e in found]
        users = list(
            get_user_model().objects.filter(pk__in=ids, tenant_id=app.tenant_id, is_active=True)
        )
        if len(users) != len(set(ids)):
            raise serializers.ValidationError({"interviewers": "Unknown interviewer."})
        try:
            when = dt.datetime.fromisoformat(str(request.data.get("scheduled_at")))
        except ValueError as exc:
            raise serializers.ValidationError({"scheduled_at": "Use an ISO date-time."}) from exc
        if timezone.is_naive(when):
            when = timezone.make_aware(when)
        d = request.data
        iv = services.schedule_interview(
            app,
            {
                "round_name": str(d.get("round_name", "")) or "Interview",
                "scheduled_at": when,
                "duration_minutes": d.get("duration_minutes"),
                "mode": d.get("mode"),
                "location": str(d.get("location", "")),
            },
            users,
        )
        return Response(interview_json(iv), status=status.HTTP_201_CREATED)

    @extend_schema(request=OfferIn, responses={201: dict})
    @action(detail=True, methods=["post"])
    def offer(self, request: Request, public_id: str | None = None) -> Response:
        from apps.payroll.models import SalaryStructure

        app = self.get_object()
        s = OfferIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        company = app.opening.company
        for key, model, req in (
            ("designation", Designation, True),
            ("department", Department, True),
            ("branch", Branch, True),
            ("grade", Grade, False),
            ("reporting_manager", Employee, False),
            ("structure", SalaryStructure, True),
        ):
            d[key] = _fk(model, company, d.get(key), key, required=req)
        offer = services.create_offer(app, d, request.user)
        return Response(offer_json(offer), status=status.HTTP_201_CREATED)

    def _offer(self) -> Offer:
        app = self.get_object()
        if not hasattr(app, "offer"):
            raise Http404
        return app.offer

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="offer/send")
    def send_offer(self, request: Request, public_id: str | None = None) -> Response:
        return Response(offer_json(services.send_offer(self._offer(), request.user)))

    @extend_schema(
        request=inline_serializer(
            "OfferResponse",
            {"accept": serializers.BooleanField(), "reason": serializers.CharField(required=False)},
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="offer/response")
    def offer_response(self, request: Request, public_id: str | None = None) -> Response:
        offer = services.respond(
            self._offer(), bool(request.data.get("accept")), str(request.data.get("reason", ""))
        )
        return Response(offer_json(offer))

    @extend_schema(
        request=inline_serializer("OfferWithdraw", {"reason": serializers.CharField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="offer/withdraw")
    def withdraw_offer(self, request: Request, public_id: str | None = None) -> Response:
        return Response(
            offer_json(services.withdraw_offer(self._offer(), str(request.data.get("reason", ""))))
        )

    @extend_schema(
        request=inline_serializer(
            "Convert",
            {
                "gender": serializers.CharField(),
                "date_of_birth": serializers.DateField(required=False),
                "work_email": serializers.EmailField(required=False),
            },
        ),
        responses={201: dict},
    )
    @action(detail=True, methods=["post"], url_path="offer/convert")
    def convert(self, request: Request, public_id: str | None = None) -> Response:
        gender = request.data.get("gender")
        if not gender:
            raise serializers.ValidationError({"gender": "Required."})
        dob = request.data.get("date_of_birth") or None
        employee = services.convert(
            self._offer(),
            {
                "gender": gender,
                "date_of_birth": dt.date.fromisoformat(dob) if dob else None,
                "work_email": request.data.get("work_email", ""),
            },
            request.user,
        )
        return Response(
            {"public_id": str(employee.public_id), "employee_code": employee.employee_code},
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(responses=inline_serializer("OfferLetterUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"], url_path="offer/letter")
    def offer_letter(self, request: Request, public_id: str | None = None) -> Response:
        offer = self._offer()
        if offer.letter is None:
            raise Http404
        return Response({"url": offer.letter.file.url})


# ============================================================================ interviews (interviewers)
class InterviewViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """Interviews assigned to the signed-in user; feedback; HR can cancel."""

    lookup_field = "public_id"

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        qs = Interview.objects.filter(company=company).select_related(
            "application__candidate", "application__opening"
        )
        if self.action == "list":
            qs = qs.filter(interviewers=self.request.user)
        return qs.order_by("-scheduled_at")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    def _mine(self, iv: Interview) -> bool:
        return iv.interviewers.filter(pk=self.request.user.pk).exists()

    @extend_schema(responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        rows = []
        for iv in page or []:
            mine = iv.feedback.filter(interviewer=request.user).first()
            rows.append(
                {
                    **interview_json(iv, with_feedback=False),
                    "candidate": iv.application.candidate.full_name,
                    "opening": iv.application.opening.title,
                    "application": str(iv.application.public_id),
                    "my_feedback": (
                        {
                            "rating": mine.rating,
                            "recommendation": mine.recommendation,
                            "comments": mine.comments,
                        }
                        if mine
                        else None
                    ),
                }
            )
        return self.get_paginated_response(rows)

    @extend_schema(
        request=inline_serializer(
            "FeedbackIn",
            {
                "rating": serializers.IntegerField(),
                "recommendation": serializers.CharField(),
                "comments": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def feedback(self, request: Request, public_id: str | None = None) -> Response:
        iv = self.get_object()
        if not self._mine(iv):
            raise Http404
        try:
            rating = int(request.data.get("rating"))
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError({"rating": "Rate 1 to 5."}) from exc
        services.submit_feedback(
            iv,
            request.user,
            rating,
            str(request.data.get("recommendation", "")),
            str(request.data.get("comments", "")),
        )
        return Response(interview_json(iv))

    @extend_schema(responses=inline_serializer("IvResume", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def resume(self, request: Request, public_id: str | None = None) -> Response:
        iv = self.get_object()
        c = iv.application.candidate
        if not self._mine(iv) or not c.resume:
            raise Http404
        audit.record("download", c, after={"file": "resume", "as": "interviewer"})
        return Response({"url": c.resume.url})

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        if not request.perms.has("recruitment.edit"):
            raise Http404
        iv = self.get_object()
        iv.status = Interview.Status.CANCELLED
        iv.save(update_fields=["status", "updated_at"])
        audit.record("cancel", iv)
        return Response(interview_json(iv))


# ============================================================================ public
class PublicMixin:
    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public"


def public_opening(o: JobOpening) -> dict[str, Any]:
    return {
        "public_id": str(o.public_id),
        "title": o.title,
        "department": o.department.name,
        "location": o.branch.city or o.branch.name,
        "employment_type": o.employment_type,
        "experience_min": o.experience_min,
        "experience_max": o.experience_max,
        "description": o.description,
        "requirements": o.requirements,
        "closes_on": o.closes_on,
    }


def _open_openings(company: Any) -> Any:
    today = timezone.localdate()
    return (
        JobOpening.objects.filter(company=company, status=JobOpening.Status.OPEN, is_public=True)
        .filter(Q(closes_on__isnull=True) | Q(closes_on__gte=today))
        .select_related("department", "branch")
    )


class CareersView(PublicMixin, APIView):
    @extend_schema(responses={200: dict}, auth=[])
    def get(self, request: Request, company_id: str) -> Response:
        company = services.company_for_careers(company_id)
        if company is None:
            raise Http404
        with context.tenant_context(company.tenant_id, company.pk):
            return Response(
                {
                    "company": company.legal_name,
                    "openings": [
                        public_opening(o) for o in _open_openings(company).order_by("title")
                    ],
                }
            )


class CareersApplyView(PublicMixin, APIView):
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "PublicApply",
                {
                    "first_name": serializers.CharField(),
                    "last_name": serializers.CharField(required=False),
                    "email": serializers.EmailField(),
                    "phone": serializers.CharField(required=False),
                    "experience_years": serializers.DecimalField(
                        max_digits=4, decimal_places=1, required=False
                    ),
                    "resume": serializers.FileField(),
                    "consent": serializers.BooleanField(),
                },
            )
        },
        responses={201: dict},
        auth=[],
    )
    def post(self, request: Request, company_id: str, opening_id: str) -> Response:
        company = services.company_for_careers(company_id)
        if company is None:
            raise Http404
        with context.tenant_context(company.tenant_id, company.pk):
            opening = _open_openings(company).filter(public_id=opening_id).first()
            if opening is None:
                raise Http404
            consent = str(request.data.get("consent", "")).lower() in ("true", "1", "on", "yes")
            services.public_apply(opening, request.data, request.FILES.get("resume"), consent)
        return Response(
            {"ok": True, "message": "Thank you. We have received your application."},
            status=status.HTTP_201_CREATED,
        )


class PublicOfferView(PublicMixin, APIView):
    @extend_schema(responses={200: dict}, auth=[])
    def get(self, request: Request, token: str) -> Response:
        offer = Offer.all_tenants.filter(
            response_token=token
        ).first()  # unguessable token, no session
        if offer is None or offer.status == Offer.Status.DRAFT:
            raise Http404
        with context.tenant_context(offer.tenant_id, offer.company_id):
            offer = Offer.objects.select_related(
                "application__candidate", "designation", "company", "letter"
            ).get(pk=offer.pk)
            return Response(
                {
                    "company": offer.company.legal_name,
                    "candidate": offer.application.candidate.first_name,
                    "designation": offer.designation.name,
                    "joining_date": offer.joining_date,
                    "annual_ctc": str(offer.annual_ctc),
                    "valid_until": offer.valid_until,
                    "status": offer.status,
                    "letter_url": offer.letter.file.url if offer.letter else None,
                }
            )

    @extend_schema(
        request=inline_serializer(
            "PublicOfferResponse",
            {"accept": serializers.BooleanField(), "reason": serializers.CharField(required=False)},
        ),
        responses={200: dict},
        auth=[],
    )
    def post(self, request: Request, token: str) -> Response:
        offer = Offer.all_tenants.filter(
            response_token=token
        ).first()  # unguessable token, no session
        if offer is None:
            raise Http404
        with context.tenant_context(offer.tenant_id, offer.company_id):
            offer = Offer.objects.get(pk=offer.pk)
            offer = services.respond(
                offer, bool(request.data.get("accept")), str(request.data.get("reason", ""))
            )
        return Response({"status": offer.status})
