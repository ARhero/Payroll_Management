from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse

from apps.core import context


def client_ip(request: HttpRequest) -> str | None:
    if settings.TRUST_X_FORWARDED_FOR:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


class RequestContextMiddleware:
    """Starts every request as anonymous (tenant=None) with request metadata.

    Session-authenticated users (Django admin) are resolved here; API requests are narrowed
    to the user's tenant by `TenantJWTAuthentication`.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        context.set_meta(
            context.RequestMeta(
                request_id=request_id[:64],
                ip=client_ip(request),
                user_agent=request.headers.get("User-Agent", "")[:300],
            )
        )
        context.set_tenant(None)
        context.set_company(None)
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            bind_user(user)
        try:
            response = self.get_response(request)
        finally:
            context.set_tenant(context.UNSET)
            context.set_company(None)
            context.set_meta(context.RequestMeta())
        response["X-Request-Id"] = request_id[:64]
        return response


def bind_user(user: Any) -> None:
    """Narrow the context to an authenticated user's tenant."""
    meta = context.get_meta()
    context.set_meta(
        context.RequestMeta(
            request_id=meta.request_id, ip=meta.ip, user_agent=meta.user_agent, user_id=user.pk
        )
    )
    # Platform super admins operate across tenants (tenant management, global rules).
    context.set_tenant(context.UNSET if user.is_platform_admin else user.tenant_id)


class ApiSecurityHeadersMiddleware:
    """API responses hold personal and salary data: never cache them, never render them as a
    page, never frame them (D-055)."""

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> Any:
        response = self.get_response(request)
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
            )
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", "same-origin")
        return response
