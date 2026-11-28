from __future__ import annotations

from typing import Any

from rest_framework.request import Request
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed

from apps.core.middleware import bind_user
from apps.core.models import User, UserSession


class TenantJWTAuthentication(JWTAuthentication):
    """JWT auth that (1) rejects tokens of revoked sessions and (2) binds the tenant context."""

    def authenticate(self, request: Request) -> tuple[Any, Any] | None:
        result = super().authenticate(request)
        if result is None:
            return None
        user, token = result
        assert isinstance(user, User)  # noqa: S101 - narrows AUTH_USER_MODEL for typing
        sid = token.get("sid")
        if (
            not sid
            or not UserSession.objects.filter(
                public_id=sid, user_id=user.pk, revoked_at__isnull=True
            ).exists()
        ):
            raise AuthenticationFailed("Session has been signed out.", code="session_revoked")
        if user.tenant_id is None and not user.is_platform_admin:
            raise AuthenticationFailed("User is not linked to an organisation.")
        if user.tenant is not None and user.tenant.status != "active":
            raise AuthenticationFailed("Organisation is suspended.", code="tenant_suspended")
        bind_user(user)
        return user, token
