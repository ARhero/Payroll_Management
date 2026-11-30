"""Performance API: cycles (HR), appraisals for employee / manager / reviewer, calibration,
increment proposals and applying salary revisions."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django.db.models import Q
from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.base import CompanyContextMixin

from . import services
from .models import DEFAULT_SCALE, Appraisal, Cycle


def cycle_json(c: Cycle) -> dict[str, Any]:
    stages: dict[str, int] = {}
    for s in c.appraisals.values_list("stage", flat=True):
        stages[s] = stages.get(s, 0) + 1
    return {
        "public_id": str(c.public_id),
        "name": c.name,
        "period_start": c.period_start,
        "period_end": c.period_end,
        "status": c.status,
        "rating_scale": c.rating_scale or DEFAULT_SCALE,
        "normalize": c.normalize,
        "distribution": c.distribution,
        "increment_matrix": c.increment_matrix,
        "revision_effective_from": c.revision_effective_from,
        "revisions_applied_at": c.revisions_applied_at,
        "stages": stages,
    }


def person(e: Any) -> dict[str, Any] | None:
    return (
        {"public_id": str(e.public_id), "name": e.full_name, "employee_code": e.employee_code}
        if e
        else None
    )


def appraisal_json(a: Appraisal, *, detail: bool = False, role: str = "") -> dict[str, Any]:
    data: dict[str, Any] = {
        "public_id": str(a.public_id),
        "cycle": {
            "public_id": str(a.cycle.public_id),
            "name": a.cycle.name,
            "status": a.cycle.status,
        },
        "employee": person(a.employee),
        "manager": person(a.manager),
        "reviewer": person(a.reviewer),
        "stage": a.stage,
        "self_score": str(a.self_score) if a.self_score is not None else None,
        "manager_score": str(a.manager_score) if a.manager_score is not None else None,
        "final_rating": a.final_rating,
        "normalized_rating": a.normalized_rating,
        "increment_percent": str(a.increment_percent) if a.increment_percent is not None else None,
        "role": role,
    }
    if detail:
        # the employee does not see manager scores until the appraisal is completed
        hide = role == "employee" and a.stage != Appraisal.Stage.COMPLETED
        data.update(
            {
                "self_comments": a.self_comments,
                "manager_comments": "" if hide else a.manager_comments,
                "reviewer_comments": "" if hide else a.reviewer_comments,
                "rating_scale": a.cycle.rating_scale or DEFAULT_SCALE,
                "goals": [
                    {
                        "id": g.pk,
                        "title": g.title,
                        "description": g.description,
                        "weightage": str(g.weightage),
                        "target": g.target,
                        "self_score": g.self_score,
                        "self_comment": g.self_comment,
                        "manager_score": None if hide else g.manager_score,
                        "manager_comment": "" if hide else g.manager_comment,
                    }
                    for g in a.goals.all()
                ],
            }
        )
        if hide:
            data["manager_score"] = None
            data["final_rating"] = None
    return data


class CycleViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_module = "performance"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {
        "create": "create",
        "partial_update": "edit",
        "launch": "edit",
        "advance": "edit",
        "calibrate": "approve",
        "proposals": "view",
        "apply": "approve",
    }

    def get_queryset(self) -> Any:
        return Cycle.objects.filter(company=self.require_company(self.request))

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(operation_id="performance_cycles_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([cycle_json(c) for c in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(cycle_json(self.get_object()))

    @extend_schema(
        request=inline_serializer(
            "CycleIn",
            {
                "name": serializers.CharField(),
                "period_start": serializers.DateField(),
                "period_end": serializers.DateField(),
                "normalize": serializers.BooleanField(required=False),
            },
        ),
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        try:
            start = dt.date.fromisoformat(str(request.data.get("period_start")))
            end = dt.date.fromisoformat(str(request.data.get("period_end")))
        except ValueError as exc:
            raise serializers.ValidationError({"period_start": "Use YYYY-MM-DD."}) from exc
        name = str(request.data.get("name", "")).strip()
        if not name:
            raise serializers.ValidationError({"name": "Required."})
        c = services.create_cycle(
            self.require_company(request),
            {
                "name": name[:120],
                "period_start": start,
                "period_end": end,
                "normalize": bool(request.data.get("normalize")),
            },
        )
        return Response(cycle_json(c), status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer(
            "CyclePatch",
            {
                "distribution": serializers.DictField(required=False),
                "increment_matrix": serializers.DictField(required=False),
                "revision_effective_from": serializers.DateField(required=False),
                "normalize": serializers.BooleanField(required=False),
            },
        ),
        responses={200: dict},
    )
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        c = self.get_object()
        for key in ("distribution", "increment_matrix"):
            if key in request.data:
                value = request.data.get(key)
                if not isinstance(value, dict) or not all(
                    str(k).isdigit() and Decimal(str(v)) >= 0 for k, v in value.items()
                ):
                    raise serializers.ValidationError({key: "rating -> number"})
                setattr(c, key, {str(k): str(v) for k, v in value.items()})
        if request.data.get("revision_effective_from"):
            c.revision_effective_from = dt.date.fromisoformat(
                str(request.data.get("revision_effective_from"))
            )
        if "normalize" in request.data:
            c.normalize = bool(request.data.get("normalize"))
        c.save()
        return Response(cycle_json(c))

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def launch(self, request: Request, public_id: str | None = None) -> Response:
        c = self.get_object()
        services.launch(c)
        return Response(cycle_json(c))

    @extend_schema(
        request=inline_serializer("CycleStatus", {"status": serializers.CharField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def advance(self, request: Request, public_id: str | None = None) -> Response:
        return Response(
            cycle_json(services.set_status(self.get_object(), str(request.data.get("status"))))
        )

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def calibrate(self, request: Request, public_id: str | None = None) -> Response:
        c = self.get_object()
        services.calibrate(c)
        return Response(cycle_json(c))

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def proposals(self, request: Request, public_id: str | None = None) -> Response:
        return Response(
            [
                {
                    "appraisal": str(p["appraisal"].public_id),
                    "employee": person(p["appraisal"].employee),
                    "rating": p["rating"],
                    "percent": str(p["percent"]),
                    "current_ctc": str(p["current_ctc"]) if p["current_ctc"] is not None else None,
                    "new_ctc": str(p["new_ctc"]) if p["new_ctc"] is not None else None,
                    "applied": p["appraisal"].revised_salary_id is not None,
                }
                for p in services.proposals(self.get_object())
            ]
        )

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def apply(self, request: Request, public_id: str | None = None) -> Response:
        return Response({"revised": services.apply_revisions(self.get_object(), request.user)})


class AppraisalViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """Appraisals visible to the caller: own, as manager or reviewer, or all (HR, company scope)."""

    lookup_field = "public_id"

    def _me(self) -> Any:
        return getattr(self.request.user, "employee", None)

    def _hr(self) -> bool:
        return bool(self.request.perms.at_least("performance.view", "company"))

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        qs = Appraisal.objects.filter(company=company).select_related(
            "cycle", "employee", "manager", "reviewer"
        )
        me = self._me()
        view = self.request.query_params.get("view", "mine")
        if view == "all":
            qs = qs if self._hr() else qs.none()
        elif view == "team":
            qs = qs.filter(Q(manager=me) | Q(reviewer=me)) if me is not None else qs.none()
        else:
            qs = qs.filter(employee=me) if me is not None else qs.none()
        if c := self.request.query_params.get("cycle"):
            qs = qs.filter(cycle__public_id=c)
        return qs.order_by("employee__employee_code")

    def _role(self, a: Appraisal) -> str:
        me = self._me()
        if me is not None and a.employee_id == me.pk:
            return "employee"
        if me is not None and a.manager_id == me.pk:
            return "manager"
        if me is not None and a.reviewer_id == me.pk:
            return "reviewer"
        return "hr" if self._hr() else ""

    def _get(self) -> tuple[Appraisal, str]:
        a = (
            Appraisal.objects.filter(
                company=self.require_company(self.request), public_id=self.kwargs["public_id"]
            )
            .select_related("cycle", "employee", "manager", "reviewer")
            .first()
        )
        if a is None:
            raise Http404
        role = self._role(a)
        if not role:
            raise Http404
        return a, role

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(
        operation_id="performance_appraisals_list",
        parameters=[OpenApiParameter("view", str), OpenApiParameter("cycle", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        out = []
        for a in page or []:
            role = self._role(a)
            out.append(
                appraisal_json(a, role=role)
                | (
                    {"manager_score": None, "final_rating": None}
                    if role == "employee" and a.stage != Appraisal.Stage.COMPLETED
                    else {}
                )
            )
        return self.get_paginated_response(out)

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        a, role = self._get()
        return Response(appraisal_json(a, detail=True, role=role))

    def _need(self, role: str, *allowed: str) -> None:
        if role not in allowed:
            raise serializers.ValidationError("This step is for someone else.")

    @extend_schema(
        request=inline_serializer(
            "GoalsIn",
            {
                "goals": serializers.ListField(child=serializers.DictField()),
                "submit": serializers.BooleanField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def goals(self, request: Request, public_id: str | None = None) -> Response:
        a, role = self._get()
        self._need(role, "employee", "hr")
        goals = request.data.get("goals") or []
        if not isinstance(goals, list) or not all(
            isinstance(g, dict) and g.get("title") and g.get("weightage") not in (None, "")
            for g in goals
        ):
            raise serializers.ValidationError({"goals": "Each goal needs a title and weightage."})
        services.save_goals(a, goals, submit=bool(request.data.get("submit")))
        return Response(appraisal_json(a, detail=True, role=role))

    @extend_schema(
        request=inline_serializer(
            "GoalReview",
            {
                "approve": serializers.BooleanField(),
                "comment": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="goals-review")
    def goals_review(self, request: Request, public_id: str | None = None) -> Response:
        a, role = self._get()
        self._need(role, "manager", "hr")
        services.review_goals(
            a, bool(request.data.get("approve")), str(request.data.get("comment", ""))
        )
        return Response(appraisal_json(a, detail=True, role=role))

    def _scores(self) -> tuple[dict[int, int], dict[int, str]]:
        scores, comments = {}, {}
        for row in self.request.data.get("goals") or []:
            try:
                gid = int(row["id"])
                if row.get("score") not in (None, ""):
                    scores[gid] = int(row["score"])
            except (KeyError, TypeError, ValueError) as exc:
                raise serializers.ValidationError(
                    {"goals": "Each row needs an id and a score."}
                ) from exc
            comments[gid] = str(row.get("comment", ""))
        return scores, comments

    @extend_schema(
        request=inline_serializer(
            "ReviewIn",
            {
                "goals": serializers.ListField(child=serializers.DictField()),
                "summary": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="self-review")
    def self_review(self, request: Request, public_id: str | None = None) -> Response:
        a, role = self._get()
        self._need(role, "employee")
        scores, comments = self._scores()
        services.self_review(a, scores, comments, str(request.data.get("summary", "")))
        return Response(appraisal_json(a, detail=True, role=role))

    @extend_schema(
        request=inline_serializer(
            "ManagerReviewIn",
            {
                "goals": serializers.ListField(child=serializers.DictField()),
                "summary": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="manager-review")
    def manager_review(self, request: Request, public_id: str | None = None) -> Response:
        a, role = self._get()
        self._need(role, "manager")
        scores, comments = self._scores()
        services.manager_review(a, scores, comments, str(request.data.get("summary", "")))
        return Response(appraisal_json(a, detail=True, role=role))

    @extend_schema(
        request=inline_serializer(
            "ReviewerIn",
            {
                "rating": serializers.IntegerField(),
                "comments": serializers.CharField(required=False),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="reviewer-review")
    def reviewer_review(self, request: Request, public_id: str | None = None) -> Response:
        a, role = self._get()
        self._need(role, "reviewer")
        try:
            rating = int(request.data.get("rating"))
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError({"rating": "Choose a rating."}) from exc
        services.reviewer_review(a, rating, str(request.data.get("comments", "")))
        return Response(appraisal_json(a, detail=True, role=role))

    @extend_schema(
        request=inline_serializer("AdjustIn", {"rating": serializers.IntegerField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def adjust(self, request: Request, public_id: str | None = None) -> Response:
        a, role = self._get()
        if not request.perms.at_least("performance.approve", "company"):
            raise serializers.ValidationError("Only HR calibrates ratings.")
        services.set_final(a, int(request.data.get("rating") or 0))
        return Response(appraisal_json(a, detail=True, role=role))
