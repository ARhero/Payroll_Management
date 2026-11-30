"""Helpdesk API: HR queue (assign, reply, internal notes, status), ESS tickets (raise, reply,
close with rating, reopen), settings and categories."""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import F, Q
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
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
from .models import Category, Comment, Ticket


def ticket_json(t: Ticket, *, staff: bool, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "public_id": str(t.public_id),
        "number": t.number,
        "subject": t.subject,
        "category": {"public_id": str(t.category.public_id), "name": t.category.name},
        "employee": {
            "public_id": str(t.employee.public_id),
            "name": t.employee.full_name,
            "employee_code": t.employee.employee_code,
        },
        "priority": t.priority,
        "status": t.status,
        "created_at": t.created_at,
        "assignee": (
            {"id": t.assignee.pk, "name": t.assignee.full_name or t.assignee.email}
            if t.assignee
            else None
        ),
        "response_due": t.response_due,
        "resolution_due": t.resolution_due,
        "first_responded_at": t.first_responded_at,
        "resolved_at": t.resolved_at,
        "closed_at": t.closed_at,
        "csat": t.csat,
        **services.sla_state(t),
    }
    if detail:
        data["description"] = t.description
        data["csat_comment"] = t.csat_comment
        data["comments"] = [
            {
                "public_id": str(c.public_id),
                "author": c.author.full_name or c.author.email,
                "body": c.body,
                "is_internal": c.is_internal,
                "has_attachment": bool(c.attachment),
                "created_at": c.created_at,
                "from_employee": c.author_id == t.employee.user_id,
            }
            for c in t.comments.select_related("author")
            if staff or not c.is_internal
        ]
    return data


class TicketViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """HR queue."""

    permission_module = "helpdesk"
    min_scope = "company"
    lookup_field = "public_id"
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    action_permissions = {
        "comment": "edit",
        "assign": "assign",
        "set_status": "edit",
        "attachment": "view",
    }

    def get_queryset(self) -> Any:
        qs = Ticket.objects.filter(company=self.require_company(self.request)).select_related(
            "category", "employee", "assignee"
        )
        p = self.request.query_params
        if s := p.get("status"):
            qs = qs.filter(status__in=s.split(","))
        if p.get("mine"):
            qs = qs.filter(assignee=self.request.user)
        if p.get("unassigned"):
            qs = qs.filter(assignee__isnull=True)
        if p.get("breached"):
            now = timezone.now()
            qs = qs.filter(
                Q(first_responded_at__isnull=True, response_due__lt=now)
                | Q(resolved_at__isnull=True, resolution_due__lt=now)
                | Q(first_responded_at__gt=F("response_due"))
                | Q(resolved_at__gt=F("resolution_due"))
            )
        if q := p.get("q"):
            qs = qs.filter(
                Q(subject__icontains=q)
                | Q(number__icontains=q)
                | Q(employee__first_name__icontains=q)
            )
        return qs.order_by("-created_at")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(
        operation_id="helpdesk_tickets_list",
        parameters=[OpenApiParameter("status", str)],
        responses={200: dict},
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([ticket_json(t, staff=True) for t in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(ticket_json(self.get_object(), staff=True, detail=True))

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "StaffComment",
                {
                    "body": serializers.CharField(),
                    "is_internal": serializers.BooleanField(required=False),
                    "attachment": serializers.FileField(required=False),
                },
            )
        },
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def comment(self, request: Request, public_id: str | None = None) -> Response:
        t = self.get_object()
        internal = str(request.data.get("is_internal", "")).lower() in ("true", "1", "on")
        services.add_comment(
            t,
            request.user,
            str(request.data.get("body", "")),
            internal=internal,
            staff=True,
            attachment=request.FILES.get("attachment"),
        )
        return Response(ticket_json(t, staff=True, detail=True))

    @extend_schema(
        request=inline_serializer(
            "Assign", {"assignee": serializers.IntegerField(allow_null=True)}
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def assign(self, request: Request, public_id: str | None = None) -> Response:
        t = self.get_object()
        user_id = request.data.get("assignee")
        assignee = None
        if user_id:
            assignee = (
                get_user_model()
                .objects.filter(pk=user_id, tenant_id=t.tenant_id, is_active=True)
                .first()
            )
            if assignee is None:
                raise serializers.ValidationError({"assignee": "Unknown user."})
        services.assign(t, request.user, assignee)
        return Response(ticket_json(t, staff=True, detail=True))

    @extend_schema(
        request=inline_serializer("TicketStatus", {"status": serializers.CharField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request: Request, public_id: str | None = None) -> Response:
        t = services.set_status(self.get_object(), str(request.data.get("status")), request.user)
        return Response(ticket_json(t, staff=True, detail=True))

    @extend_schema(
        parameters=[OpenApiParameter("comment", str)],
        responses=inline_serializer("TicketFile", {"url": serializers.CharField()}),
    )
    @action(detail=True, methods=["get"])
    def attachment(self, request: Request, public_id: str | None = None) -> Response:
        c = Comment.objects.filter(
            ticket=self.get_object(), public_id=request.query_params.get("comment")
        ).first()
        if c is None or not c.attachment:
            raise Http404
        return Response({"url": c.attachment.url})

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"])
    def agents(self, request: Request) -> Response:
        """Users who can be assigned tickets (hold helpdesk.edit in this company)."""
        from apps.core.models import RoleAssignment

        company = self.require_company(request)
        ids = RoleAssignment.objects.filter(
            company=company, role__permissions__module="helpdesk", role__permissions__action="edit"
        ).values_list("user_id", flat=True)
        users = get_user_model().objects.filter(pk__in=ids, is_active=True).order_by("full_name")
        return Response([{"id": u.pk, "name": u.full_name or u.email} for u in users])


class CategoryViewSet(CompanyContextMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_module = "helpdesk"
    min_scope = "company"
    lookup_field = "public_id"
    pagination_class = None
    action_permissions = {"create": "edit", "partial_update": "edit"}

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        services.ensure_categories(company)
        return Category.objects.filter(company=company).select_related("default_assignee")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    def _json(self, c: Category) -> dict[str, Any]:
        return {
            "public_id": str(c.public_id),
            "name": c.name,
            "is_active": c.is_active,
            "default_assignee": (
                {"id": c.default_assignee.pk, "name": c.default_assignee.full_name}
                if c.default_assignee
                else None
            ),
        }

    @extend_schema(operation_id="helpdesk_categories_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response([self._json(c) for c in self.get_queryset()])

    def _apply(self, c: Category, data: Any) -> Category:
        if "name" in data:
            c.name = str(data["name"])[:80]
        if "is_active" in data:
            c.is_active = bool(data["is_active"])
        if "default_assignee" in data:
            uid = data.get("default_assignee")
            c.default_assignee = (
                get_user_model().objects.filter(pk=uid, tenant_id=c.tenant_id).first()
                if uid
                else None
            )
        c.save()
        return c

    @extend_schema(
        request=inline_serializer(
            "HdCategoryIn",
            {
                "name": serializers.CharField(),
                "default_assignee": serializers.IntegerField(required=False),
            },
        ),
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        company = self.require_company(request)
        if not str(request.data.get("name", "")).strip():
            raise serializers.ValidationError({"name": "Required."})
        c = self._apply(Category(tenant_id=company.tenant_id, company=company), request.data)
        return Response(self._json(c), status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer(
            "HdCategoryPatch", {"name": serializers.CharField(required=False)}
        ),
        responses={200: dict},
    )
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        c = self.get_queryset().filter(public_id=kwargs.get("public_id")).first()
        if c is None:
            raise Http404
        return Response(self._json(self._apply(c, request.data)))


class HelpdeskSettingsView(CompanyContextMixin, APIView):
    permission_module = "helpdesk"
    min_scope = "company"

    def get_permission_code(self, request: Request) -> str | None:
        return "helpdesk.view" if request.method == "GET" else "helpdesk.edit"

    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        s = services.settings_for(self.require_company(request))
        return Response(
            {
                "sla_hours": {**services.DEFAULT_SLA, **(s.sla_hours or {})},
                "auto_close_days": s.auto_close_days,
            }
        )

    @extend_schema(
        request=inline_serializer(
            "HdSettings",
            {"sla_hours": serializers.DictField(), "auto_close_days": serializers.IntegerField()},
        ),
        responses={200: dict},
    )
    def patch(self, request: Request) -> Response:
        s = services.settings_for(self.require_company(request))
        sla = request.data.get("sla_hours")
        if sla is not None:
            if not isinstance(sla, dict) or not all(
                isinstance(v, dict)
                and int(v.get("response", 0)) > 0
                and int(v.get("resolution", 0)) >= int(v.get("response", 0))
                for v in sla.values()
            ):
                raise serializers.ValidationError(
                    {
                        "sla_hours": "Each priority needs response and resolution hours (resolution ≥ response)."
                    }
                )
            s.sla_hours = sla
        if "auto_close_days" in request.data:
            s.auto_close_days = max(1, int(request.data.get("auto_close_days")))
        s.save()
        audit.record("update", s)
        return self.get(request)


# ---------------------------------------------------------------------------- ESS
class MyTicketViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    lookup_field = "public_id"
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self) -> Any:
        return Ticket.objects.filter(employee__user=self.request.user).select_related(
            "category", "employee", "assignee"
        )

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(operation_id="my_tickets_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset().order_by("-created_at"))
        return self.get_paginated_response([ticket_json(t, staff=False) for t in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(ticket_json(self.get_object(), staff=False, detail=True))

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "TicketIn",
                {
                    "category": serializers.UUIDField(),
                    "subject": serializers.CharField(),
                    "description": serializers.CharField(),
                    "priority": serializers.CharField(required=False),
                    "attachment": serializers.FileField(required=False),
                },
            )
        },
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        if not request.perms.has("helpdesk.create"):
            raise serializers.ValidationError("You cannot raise tickets.")
        employee = my_employee(request)
        category = Category.objects.filter(
            company=employee.company, public_id=request.data.get("category")
        ).first()
        if category is None:
            raise serializers.ValidationError({"category": "Choose a category."})
        t = services.raise_ticket(
            employee,
            request.user,
            category=category,
            subject=str(request.data.get("subject", "")),
            description=str(request.data.get("description", "")),
            priority=str(request.data.get("priority") or "medium"),
            attachment=request.FILES.get("attachment"),
        )
        return Response(ticket_json(t, staff=False, detail=True), status=status.HTTP_201_CREATED)

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "MyComment",
                {
                    "body": serializers.CharField(),
                    "attachment": serializers.FileField(required=False),
                },
            )
        },
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def comment(self, request: Request, public_id: str | None = None) -> Response:
        t = self.get_object()
        services.add_comment(
            t,
            request.user,
            str(request.data.get("body", "")),
            internal=False,
            staff=False,
            attachment=request.FILES.get("attachment"),
        )
        return Response(ticket_json(t, staff=False, detail=True))

    @extend_schema(
        request=inline_serializer(
            "Csat",
            {"csat": serializers.IntegerField(), "comment": serializers.CharField(required=False)},
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def close(self, request: Request, public_id: str | None = None) -> Response:
        try:
            rating = int(request.data.get("csat"))
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError({"csat": "Rate 1 to 5."}) from exc
        t = services.confirm(self.get_object(), rating, str(request.data.get("comment", "")))
        return Response(ticket_json(t, staff=False, detail=True))

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def reopen(self, request: Request, public_id: str | None = None) -> Response:
        return Response(ticket_json(services.reopen(self.get_object()), staff=False, detail=True))

    @extend_schema(
        parameters=[OpenApiParameter("comment", str)],
        responses=inline_serializer("MyTicketFile", {"url": serializers.CharField()}),
    )
    @action(detail=True, methods=["get"])
    def attachment(self, request: Request, public_id: str | None = None) -> Response:
        c = Comment.objects.filter(
            ticket=self.get_object(),
            public_id=request.query_params.get("comment"),
            is_internal=False,
        ).first()
        if c is None or not c.attachment:
            raise Http404
        return Response({"url": c.attachment.url})

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"])
    def categories(self, request: Request) -> Response:
        employee = my_employee(request)
        services.ensure_categories(employee.company)
        return Response(
            [
                {"public_id": str(c.public_id), "name": c.name}
                for c in Category.objects.filter(company=employee.company, is_active=True)
            ]
        )
