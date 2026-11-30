"""Travel API: my trips and expense claims (ESS); trips in scope and advances (finance/HR).
Approvals happen in the Approvals inbox."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any

from django.http import Http404
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.attendance.api import my_employee
from apps.core.api.base import CompanyContextMixin
from apps.employees.selectors import employees_for

from . import services
from .models import Expense, ExpenseLine, TravelRequest


def _money(v: Any, field: str) -> Decimal:
    try:
        return Decimal(str(v if v not in (None, "") else "0"))
    except InvalidOperation as exc:
        raise serializers.ValidationError({field: "Enter an amount."}) from exc


def _date(v: Any, field: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(v))
    except ValueError as exc:
        raise serializers.ValidationError({field: "Use YYYY-MM-DD."}) from exc


def expense_json(x: Expense | None) -> dict[str, Any] | None:
    if x is None:
        return None
    lines = list(x.lines.all())
    return {
        "status": x.status,
        "approved_amount": str(x.approved_amount) if x.approved_amount is not None else None,
        "total": str(sum((ln.amount for ln in lines), Decimal("0"))),
        "warnings": x.warnings,
        "submitted_at": x.submitted_at,
        "lines": [
            {
                "public_id": str(ln.public_id),
                "kind": ln.kind,
                "spent_on": ln.spent_on,
                "description": ln.description,
                "amount": str(ln.amount),
                "has_bill": bool(ln.bill),
            }
            for ln in lines
        ],
    }


def trip_json(t: TravelRequest, *, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "public_id": str(t.public_id),
        "employee": {
            "public_id": str(t.employee.public_id),
            "name": t.employee.full_name,
            "employee_code": t.employee.employee_code,
        },
        "purpose": t.purpose,
        "from_city": t.from_city,
        "to_city": t.to_city,
        "depart_on": t.depart_on,
        "return_on": t.return_on,
        "mode": t.mode,
        "estimated_cost": str(t.estimated_cost),
        "advance_requested": str(t.advance_requested),
        "advance_paid": str(t.advance_paid),
        "advance_paid_on": t.advance_paid_on,
        "status": t.status,
        "expense_status": t.expense.status if hasattr(t, "expense") else None,
    }
    if detail:
        data["expense"] = expense_json(getattr(t, "expense", None))
    return data


class TripIn(serializers.Serializer):
    purpose = serializers.CharField(max_length=300)
    from_city = serializers.CharField(max_length=80)
    to_city = serializers.CharField(max_length=80)
    depart_on = serializers.DateField()
    return_on = serializers.DateField()
    mode = serializers.ChoiceField(
        choices=TravelRequest.Mode.choices, default=TravelRequest.Mode.TRAIN
    )
    estimated_cost = serializers.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    advance_requested = serializers.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0")
    )


class TripViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """Trips of people in the caller's travel.view scope; finance records advances."""

    permission_module = "travel"
    lookup_field = "public_id"
    action_permissions = {"advance": "edit"}

    def get_queryset(self) -> Any:
        company = self.require_company(self.request)
        allowed = employees_for(self.request.user.pk, company.pk, self.request.perms, "travel.view")
        qs = TravelRequest.objects.filter(company=company, employee__in=allowed).select_related(
            "employee"
        )
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status__in=s.split(","))
        if self.request.query_params.get("advance_due"):
            qs = qs.filter(
                status=TravelRequest.Status.APPROVED, advance_requested__gt=0, advance_paid=0
            )
        return qs.order_by("-depart_on")

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return serializers.Serializer

    @extend_schema(operation_id="travel_trips_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([trip_json(t) for t in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(trip_json(self.get_object(), detail=True))

    @extend_schema(
        request=inline_serializer(
            "Advance",
            {
                "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                "paid_on": serializers.DateField(),
                "reference": serializers.CharField(),
            },
        ),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"])
    def advance(self, request: Request, public_id: str | None = None) -> Response:
        if not request.perms.at_least("travel.edit", "company"):
            self.permission_denied(request)
        t = services.pay_advance(
            self.get_object(),
            _money(request.data.get("amount"), "amount"),
            _date(request.data.get("paid_on"), "paid_on"),
            str(request.data.get("reference", "")),
        )
        return Response(trip_json(t, detail=True))

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def bill(self, request: Request, public_id: str | None = None) -> Response:
        line = ExpenseLine.objects.filter(
            expense__trip=self.get_object(), public_id=request.query_params.get("line")
        ).first()
        if line is None or not line.bill:
            raise Http404
        return Response({"url": line.bill.url})


class MyTripViewSet(
    CompanyContextMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    lookup_field = "public_id"
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self) -> Any:
        return (
            TravelRequest.objects.filter(employee__user=self.request.user)
            .select_related("employee")
            .order_by("-depart_on")
        )

    def get_serializer_class(self) -> type[serializers.Serializer]:
        return TripIn

    @extend_schema(operation_id="my_trips_list", responses={200: dict})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([trip_json(t) for t in page or []])

    @extend_schema(responses={200: dict})
    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(trip_json(self.get_object(), detail=True))

    @extend_schema(request=TripIn, responses={201: dict})
    def create(self, request: Request) -> Response:
        if not request.perms.has("travel.create"):
            raise serializers.ValidationError("You cannot request travel.")
        s = TripIn(data=request.data)
        s.is_valid(raise_exception=True)
        t = services.request_trip(my_employee(request), dict(s.validated_data), request.user)
        return Response(trip_json(t, detail=True), status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, public_id: str | None = None) -> Response:
        return Response(
            trip_json(services.cancel_trip(self.get_object(), request.user), detail=True)
        )

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                "ExpenseLineIn",
                {
                    "kind": serializers.CharField(),
                    "spent_on": serializers.DateField(),
                    "amount": serializers.DecimalField(max_digits=14, decimal_places=2),
                    "description": serializers.CharField(required=False),
                    "bill": serializers.FileField(required=False),
                },
            )
        },
        responses={201: dict},
    )
    @action(detail=True, methods=["post"], url_path="expense/lines")
    def add_line(self, request: Request, public_id: str | None = None) -> Response:
        t = self.get_object()
        exp = services.expense_for(t)
        services.add_line(
            exp,
            {
                "kind": request.data.get("kind"),
                "spent_on": _date(request.data.get("spent_on"), "spent_on"),
                "amount": _money(request.data.get("amount"), "amount"),
                "description": request.data.get("description", ""),
            },
            request.FILES.get("bill"),
        )
        t.refresh_from_db()
        return Response(trip_json(t, detail=True), status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer("RemoveLine", {"line": serializers.UUIDField()}),
        responses={200: dict},
    )
    @action(detail=True, methods=["post"], url_path="expense/remove")
    def remove_line(self, request: Request, public_id: str | None = None) -> Response:
        t = self.get_object()
        line = ExpenseLine.objects.filter(
            expense__trip=t, public_id=request.data.get("line")
        ).first()
        if line is None:
            raise Http404
        services.remove_line(line)
        return Response(trip_json(t, detail=True))

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="expense/submit")
    def submit(self, request: Request, public_id: str | None = None) -> Response:
        t = self.get_object()
        services.submit_expense(services.expense_for(t), request.user)
        t.refresh_from_db()
        return Response(trip_json(t, detail=True))
