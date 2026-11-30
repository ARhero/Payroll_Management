"""Policies API: manage and publish versions, acknowledgement report; ESS read + acknowledge."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.http import Http404
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.api import my_employee
from apps.core import audit
from apps.core.api.base import CompanyContextMixin

from . import services
from .models import Policy, PolicyVersion


def version_json(v: PolicyVersion | None) -> dict[str, Any] | None:
    if v is None:
        return None
    return {
        "public_id": str(v.public_id),
        "version": v.version,
        "summary": v.summary,
        "has_file": bool(v.file),
        "effective_from": v.effective_from,
        "published_at": v.published_at,
    }


def policy_json(p: Policy) -> dict[str, Any]:
    v = services.current(p)
    return {
        "public_id": str(p.public_id),
        "title": p.title,
        "category": p.category,
        "requires_acknowledgement": p.requires_acknowledgement,
        "is_active": p.is_active,
        "current": version_json(v),
        "acknowledged": v.acknowledgements.count() if v else 0,
    }


class PolicyIn(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    category = serializers.CharField(required=False, allow_blank=True, default="")
    requires_acknowledgement = serializers.BooleanField(default=True)
    is_active = serializers.BooleanField(default=True)


class PolicyViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "policy"
    min_scope = "company"
    lookup_field = "public_id"
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    action_permissions = {
        "create": "create",
        "partial_update": "edit",
        "publish": "edit",
        "report": "view",
        "file": "view",
    }

    def get_queryset(self) -> Any:
        return Policy.objects.filter(company=self.require_company(self.request)).order_by("title")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return PolicyIn

    @extend_schema(operation_id="policies_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([policy_json(p) for p in page or []])

    @extend_schema(request=PolicyIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        s = PolicyIn(data=request.data)
        s.is_valid(raise_exception=True)
        company = self.require_company(request)
        p = Policy.objects.create(tenant_id=company.tenant_id, company=company, **s.validated_data)
        audit.record("create", p, after={"title": p.title})
        return Response(policy_json(p), status=status.HTTP_201_CREATED)

    @extend_schema(request=PolicyIn, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        p = self.get_object()
        s = PolicyIn(data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        before = audit.snapshot(p)
        for k, v in s.validated_data.items():
            setattr(p, k, v)
        p.save()
        audit.record("update", p, before=before, after=audit.snapshot(p))
        return Response(policy_json(p))

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "PolicyPublish",
                {
                    "summary": serializers.CharField(required=False),
                    "effective_from": serializers.DateField(),
                    "file": serializers.FileField(required=False),
                },
            )
        },
        responses={201: dict},
    )
    @action(detail=True, methods=["post"])
    def publish(self, request: Request, public_id: str | None = None) -> Response:
        try:
            effective = dt.date.fromisoformat(str(request.data.get("effective_from")))
        except ValueError as exc:
            raise serializers.ValidationError({"effective_from": "Use YYYY-MM-DD."}) from exc
        p = self.get_object()
        services.publish(
            p,
            summary=str(request.data.get("summary", "")),
            file=request.FILES.get("file"),
            effective_from=effective,
            user=request.user,
        )
        return Response(policy_json(p), status=status.HTTP_201_CREATED)

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def report(self, request: Request, public_id: str | None = None) -> Response:
        v = services.current(self.get_object())
        if v is None:
            raise Http404
        return Response({"version": v.version, **services.report(v)})

    @extend_schema(responses=inline_serializer("PolicyFileUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def file(self, request: Request, public_id: str | None = None) -> Response:
        v = services.current(self.get_object())
        if v is None or not v.file:
            raise Http404
        return Response({"url": v.file.url})


class MyPoliciesView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        employee = my_employee(request)
        return Response(
            [
                {
                    "public_id": str(r["policy"].public_id),
                    "title": r["policy"].title,
                    "category": r["policy"].category,
                    "requires_acknowledgement": r["policy"].requires_acknowledgement,
                    "version": version_json(r["version"]),
                    "acknowledged": r["acknowledged"],
                }
                for r in services.for_employee(employee)
            ]
        )


def _my_version(request: Request, version_id: str) -> tuple[Any, PolicyVersion]:
    employee = my_employee(request)
    v = (
        PolicyVersion.objects.filter(
            public_id=version_id, policy__company=employee.company, policy__is_active=True
        )
        .select_related("policy")
        .first()
    )
    if v is None:
        raise Http404
    return employee, v


class MyPolicyFileView(CompanyContextMixin, APIView):
    @extend_schema(responses=inline_serializer("MyPolicyUrl", {"url": serializers.CharField()}))
    def get(self, request: Request, version_id: str) -> Response:
        _, v = _my_version(request, version_id)
        if not v.file:
            raise Http404
        return Response({"url": v.file.url})


class MyPolicyAckView(CompanyContextMixin, APIView):
    @extend_schema(request=None, responses={200: dict})
    def post(self, request: Request, version_id: str) -> Response:
        employee, v = _my_version(request, version_id)
        ack = services.acknowledge(v, employee, request.META.get("REMOTE_ADDR"))
        return Response({"acknowledged_at": ack.acknowledged_at})


# ---------------------------------------------------------------------------- announcements
class AnnouncementIn(serializers.Serializer):
    title = serializers.CharField(max_length=160)
    body = serializers.CharField(max_length=4000)
    branch = serializers.UUIDField(required=False, allow_null=True)
    published_on = serializers.DateField(required=False)
    expires_on = serializers.DateField(required=False, allow_null=True)
    is_pinned = serializers.BooleanField(required=False, default=False)


def announcement_json(a: Any) -> dict[str, Any]:
    return {
        "public_id": str(a.public_id),
        "title": a.title,
        "body": a.body,
        "branch": (
            {"public_id": str(a.branch.public_id), "name": a.branch.name} if a.branch else None
        ),
        "published_on": a.published_on,
        "expires_on": a.expires_on,
        "is_pinned": a.is_pinned,
    }


class AnnouncementViewSet(
    CompanyContextMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """HR manages announcements; employees see them on Home (dashboard)."""

    permission_module = "policy"
    min_scope = "company"
    lookup_field = "public_id"
    action_permissions = {"create": "create", "partial_update": "edit", "destroy": "delete"}

    def get_queryset(self) -> Any:
        from .models import Announcement

        return Announcement.objects.filter(
            company=self.require_company(self.request)
        ).select_related("branch")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return AnnouncementIn

    def _data(self, request: Request, partial: bool) -> dict[str, Any]:
        from apps.org.models import Branch

        ser = AnnouncementIn(data=request.data, partial=partial)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        if "branch" in data:
            data["branch"] = (
                Branch.objects.filter(
                    company=self.require_company(request), public_id=data["branch"]
                ).first()
                if data["branch"]
                else None
            )
            if request.data.get("branch") and data["branch"] is None:
                raise serializers.ValidationError({"branch": "Unknown branch."})
        return data

    @extend_schema(operation_id="announcements_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([announcement_json(a) for a in page or []])

    @extend_schema(request=AnnouncementIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        a = services.save_announcement(
            self.require_company(request), self._data(request, False), request.user
        )
        return Response(announcement_json(a), status=status.HTTP_201_CREATED)

    @extend_schema(request=AnnouncementIn, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        a = services.save_announcement(
            self.require_company(request),
            self._data(request, True),
            request.user,
            self.get_object(),
        )
        return Response(announcement_json(a))

    def perform_destroy(self, instance: Any) -> None:
        services.delete_announcement(instance)
