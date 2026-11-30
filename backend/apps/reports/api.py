"""Reports (catalogue, run, saved definitions, exports), role dashboards and global search."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import exceptions, mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.base import CompanyContextMixin

from . import dashboards, services
from .models import ReportExport, SavedReport
from .registry import Column, Report
from .search import search


def jsonable(value: Any) -> Any:
    """Money and quantities as strings (never floats), dates as ISO strings."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


def column_json(c: Column) -> dict[str, Any]:
    return {"key": c.key, "label": c.label, "type": c.type, "sensitive": c.sensitive}


def report_json(r: Report) -> dict[str, Any]:
    return {
        "code": r.code,
        "title": r.title,
        "category": r.category,
        "description": r.description,
        "columns": [column_json(c) | {"default": c.default} for c in r.columns],
        "filters": [
            {
                "key": f.key,
                "label": f.label,
                "type": f.type,
                "required": f.required,
                "choices": [{"value": v, "label": label} for v, label in f.choices],
                "default": f.default,
            }
            for f in r.filters
        ],
    }


def saved_json(s: SavedReport, user_id: int) -> dict[str, Any]:
    return {
        "public_id": str(s.public_id),
        "name": s.name,
        "report_code": s.report_code,
        "columns": s.columns,
        "filters": s.filters,
        "is_shared": s.is_shared,
        "mine": s.owner_id == user_id,
        "updated_at": s.updated_at,
    }


def export_json(j: ReportExport) -> dict[str, Any]:
    return {
        "public_id": str(j.public_id),
        "report_code": j.report_code,
        "title": j.title,
        "format": j.format,
        "status": j.status,
        "row_count": j.row_count,
        "error": j.error,
        "created_at": j.created_at,
        "finished_at": j.finished_at,
    }


RunIn = inline_serializer(
    "ReportRunIn",
    {
        "filters": serializers.DictField(required=False),
        "columns": serializers.ListField(child=serializers.CharField(), required=False),
    },
)


def _filters(request: Request) -> dict[str, Any]:
    raw = request.data.get("filters") or {}
    if not isinstance(raw, dict):
        raise serializers.ValidationError({"filters": "Expected an object."})
    return raw


def _columns(request: Request) -> list[str]:
    raw = request.data.get("columns") or []
    if not isinstance(raw, list):
        raise serializers.ValidationError({"columns": "Expected a list."})
    return [str(c) for c in raw]


class ReportViewSet(CompanyContextMixin, viewsets.ViewSet):
    permission_module = "report"
    action_permissions = {"run": "view"}
    lookup_field = "code"
    lookup_value_regex = "[a-z_]+"

    @extend_schema(operation_id="reports_catalogue", responses={200: dict})
    def list(self, request: Request) -> Response:
        self.require_company(request)
        return Response(
            {
                "reports": [report_json(r) for r in services.catalogue(request.perms)],
                "can_export": request.perms.has("report.export"),
            }
        )

    @extend_schema(request=RunIn, responses={200: dict})
    @action(detail=True, methods=["post"])
    def run(self, request: Request, code: str | None = None) -> Response:
        company = self.require_company(request)
        out = services.run(
            str(code), company, request.user.pk, request.perms, _filters(request), _columns(request)
        )
        services.audit_sensitive(out, company)
        return Response(
            {
                "columns": [column_json(c) for c in out.columns],
                "all_columns": [column_json(c) for c in out.all_columns],
                "rows": jsonable(out.rows[: services.PREVIEW_ROWS]),
                "total_rows": len(out.rows),
                "truncated": len(out.rows) > services.PREVIEW_ROWS,
                "totals": jsonable(out.totals),
                "notes": out.notes,
            }
        )


class SavedReportViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    permission_module = "report"
    action_permissions = {"create": "view", "partial_update": "view", "destroy": "view"}
    lookup_field = "public_id"

    def get_queryset(self) -> Any:
        return services.visible_saved(
            self.require_company(self.request), self.request.user, self.request.perms
        )

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    def _mine(self) -> SavedReport:
        obj = self.get_object()
        if obj.owner_id != self.request.user.pk:
            raise exceptions.PermissionDenied("Only the owner can change a saved report.")
        return obj

    @extend_schema(operation_id="reports_saved_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([saved_json(s, request.user.pk) for s in page or []])

    @extend_schema(
        request=inline_serializer(
            "SavedReportIn",
            {
                "name": serializers.CharField(),
                "report_code": serializers.CharField(),
                "columns": serializers.ListField(child=serializers.CharField(), required=False),
                "filters": serializers.DictField(required=False),
                "is_shared": serializers.BooleanField(required=False),
            },
        ),
        responses={201: dict},
    )
    def create(self, request: Request) -> Response:
        s = services.save_report(
            self.require_company(request), request.user, request.perms, dict(request.data)
        )
        return Response(saved_json(s, request.user.pk), status=status.HTTP_201_CREATED)

    @extend_schema(request=dict, responses={200: dict})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        s = services.save_report(
            self.require_company(request),
            request.user,
            request.perms,
            dict(request.data),
            self._mine(),
        )
        return Response(saved_json(s, request.user.pk))

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        from apps.core import audit

        obj = self._mine()
        audit.record("delete", obj, before=audit.snapshot(obj))
        obj.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ExportViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """The caller's own exports. Files are only ever returned to the person who asked."""

    permission_module = "report"
    action_permissions = {"create": "export", "file": "export"}
    lookup_field = "public_id"

    def get_queryset(self) -> Any:
        return ReportExport.objects.filter(
            company=self.require_company(self.request), requested_by=self.request.user
        )

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(operation_id="reports_exports_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset()[:50])
        return self.get_paginated_response([export_json(j) for j in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(export_json(self.get_object()))

    @extend_schema(
        request=inline_serializer(
            "ReportExportIn",
            {
                "report": serializers.CharField(),
                "format": serializers.ChoiceField(choices=["xlsx", "pdf"]),
                "filters": serializers.DictField(required=False),
                "columns": serializers.ListField(child=serializers.CharField(), required=False),
            },
        ),
        responses={202: dict},
    )
    def create(self, request: Request) -> Response:
        job = services.request_export(
            self.require_company(request),
            request.user,
            request.perms,
            str(request.data.get("report") or ""),
            str(request.data.get("format") or "xlsx"),
            _filters(request),
            _columns(request),
        )
        job.refresh_from_db()
        return Response(export_json(job), status=status.HTTP_202_ACCEPTED)

    @extend_schema(responses=inline_serializer("ReportFileUrl", {"url": serializers.CharField()}))
    @action(detail=True, methods=["get"])
    def file(self, request: Request, public_id: str | None = None) -> Response:
        job = self.get_object()
        if job.status != ReportExport.Status.DONE or not job.file:
            raise Http404
        return Response({"url": job.file.url})


# ---------------------------------------------------------------------------- dashboards
class HRDashboardView(CompanyContextMixin, APIView):
    permission_module = "employee"

    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        return Response(
            jsonable(dashboards.hr(company, request.user.pk, request.perms, timezone.localdate()))
        )


class PayrollDashboardView(CompanyContextMixin, APIView):
    permission_module = "payroll"
    min_scope = "company"

    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        return Response(
            jsonable(dashboards.payroll(self.require_company(request), timezone.localdate()))
        )


class ComplianceDashboardView(CompanyContextMixin, APIView):
    permission_module = "compliance"
    min_scope = "company"

    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        return Response(
            jsonable(dashboards.compliance(self.require_company(request), timezone.localdate()))
        )


class MyDashboardView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        employee = getattr(request.user, "employee", None)
        if employee is None or employee.company_id != company.pk:
            raise Http404
        return Response(jsonable(dashboards.me(employee, request.user.pk, timezone.localdate())))


class SearchView(CompanyContextMixin, APIView):
    @extend_schema(parameters=[OpenApiParameter("q", str)], responses={200: dict})
    def get(self, request: Request) -> Response:
        company = self.require_company(request)
        return Response(
            search(company, request.user.pk, request.perms, request.query_params.get("q", ""))
        )
