"""Authentication endpoints: login (+TOTP), refresh-cookie rotation, logout, sessions, me,
password change/reset, TOTP setup. See ARCHITECTURE.md s4 and DECISIONS D-002."""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import timedelta
from typing import cast

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django_otp.plugins.otp_totp.models import TOTPDevice
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import permissions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenBackendError, TokenError
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from apps.core import audit, notifications
from apps.core.api.base import CompanyContextMixin, error_response
from apps.core.middleware import bind_user, client_ip
from apps.core.models import SignupRequest, User, UserSession

REFRESH_HEADER = "X-Refresh"  # custom header: blocks cross-site form posts to cookie endpoints


# ----------------------------------------------------------------------------- helpers
def _refresh_lifetime() -> timedelta:
    return cast(timedelta, settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"])


def set_refresh_cookie(response: Response, refresh: RefreshToken) -> None:
    response.set_cookie(
        settings.AUTH_REFRESH_COOKIE,
        str(refresh),
        max_age=int(_refresh_lifetime().total_seconds()),
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite="Strict",
        path=settings.AUTH_COOKIE_PATH,
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        settings.AUTH_REFRESH_COOKIE, path=settings.AUTH_COOKIE_PATH, samesite="Strict"
    )


def issue_tokens(user: User, request: Request) -> tuple[UserSession, RefreshToken]:
    session = UserSession.objects.create(
        user=user,
        refresh_jti="",
        user_agent=request.headers.get("User-Agent", "")[:300],
        ip=client_ip(request),
        expires_at=timezone.now() + _refresh_lifetime(),
    )
    refresh = RefreshToken.for_user(user)
    refresh["sid"] = str(session.public_id)
    session.refresh_jti = refresh["jti"]
    session.save(update_fields=["refresh_jti"])
    return session, refresh


def blacklist_jti(jti: str) -> None:
    token = OutstandingToken.objects.filter(jti=jti).first()
    if token:
        BlacklistedToken.objects.get_or_create(token=token)


def revoke_session(session: UserSession) -> None:
    if session.revoked_at is None:
        session.revoked_at = timezone.now()
        session.save(update_fields=["revoked_at"])
    if session.refresh_jti:
        blacklist_jti(session.refresh_jti)


def confirmed_totp(user: User) -> TOTPDevice | None:
    return TOTPDevice.objects.filter(user=user, confirmed=True).first()


def _register_failure(user: User) -> None:
    user.failed_login_count += 1
    if user.failed_login_count >= settings.AUTH_MAX_FAILED_LOGINS:
        user.locked_until = timezone.now() + timedelta(minutes=settings.AUTH_LOCKOUT_MINUTES)
        user.failed_login_count = 0
    user.save(update_fields=["failed_login_count", "locked_until"])
    audit.record(
        "login_failed", user, tenant_id=user.tenant_id, actor_id=user.pk, object_repr=user.email
    )


INVALID = ("invalid_credentials", "Email or password is incorrect.")


# ----------------------------------------------------------------------------- login
class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False)
    otp = serializers.CharField(required=False, allow_blank=True, max_length=10)


TokenResponse = inline_serializer("TokenResponse", {"access": serializers.CharField()})


class LoginView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    @extend_schema(request=LoginSerializer, responses={200: TokenResponse})
    def post(self, request: Request) -> Response:
        data = LoginSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        email = data.validated_data["email"].lower()
        password = data.validated_data["password"]
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            User().set_password(password)  # equalise timing for unknown emails
            return error_response(*INVALID, status.HTTP_401_UNAUTHORIZED)
        if user.is_locked:
            return error_response(
                "account_locked",
                "Too many failed attempts. Try again later or reset your password.",
                status.HTTP_403_FORBIDDEN,
            )
        if not user.is_active or not user.check_password(password):
            _register_failure(user)
            return error_response(*INVALID, status.HTTP_401_UNAUTHORIZED)
        device = confirmed_totp(user)
        if device is not None:
            otp = data.validated_data.get("otp")
            if not otp:
                return error_response(
                    "otp_required", "Enter the code from your authenticator app.", 401
                )
            if not device.verify_token(otp):
                _register_failure(user)
                return error_response("invalid_otp", "The code is incorrect or expired.", 401)

        user.failed_login_count = 0
        user.locked_until = None
        user.last_login = timezone.now()
        user.save(update_fields=["failed_login_count", "locked_until", "last_login"])
        bind_user(user)
        _, refresh = issue_tokens(user, request)
        audit.record("login", user, tenant_id=user.tenant_id, actor_id=user.pk)
        response = Response({"access": str(refresh.access_token)})
        set_refresh_cookie(response, refresh)
        return response


class RefreshView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [permissions.AllowAny]

    @extend_schema(request=None, responses={200: TokenResponse})
    def post(self, request: Request) -> Response:
        raw = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE)
        if not raw or not request.headers.get(REFRESH_HEADER):
            return error_response("not_authenticated", "Please sign in.", 401)
        try:
            old = RefreshToken(raw)
        except TokenError:
            # A correctly signed but already-rotated (blacklisted) token is being replayed:
            # someone else holds a copy, so end that whole session.
            try:
                payload = token_backend.decode(raw, verify=True)
            except TokenBackendError:
                payload = None
            if payload and BlacklistedToken.objects.filter(token__jti=payload.get("jti")).exists():
                for s in UserSession.objects.filter(
                    public_id=payload.get("sid"), revoked_at__isnull=True
                ):
                    revoke_session(s)
            response = error_response("token_invalid", "Session expired. Please sign in.", 401)
            clear_refresh_cookie(response)
            return response
        sid, jti = old.get("sid"), old.get("jti")
        session = UserSession.objects.filter(
            public_id=sid, refresh_jti=jti, revoked_at__isnull=True
        ).first()
        if session is None:
            # A rotated (old) token was replayed: treat as theft and end that session.
            for s in UserSession.objects.filter(public_id=sid, revoked_at__isnull=True):
                revoke_session(s)
            response = error_response("session_revoked", "Session ended. Please sign in.", 401)
            clear_refresh_cookie(response)
            return response
        user = session.user
        if not user.is_active:
            revoke_session(session)
            return error_response("inactive", "Account disabled.", 401)
        old.blacklist()
        new = RefreshToken.for_user(user)
        new["sid"] = str(session.public_id)
        session.refresh_jti = new["jti"]
        session.last_seen_at = timezone.now()
        session.expires_at = timezone.now() + _refresh_lifetime()
        session.save(update_fields=["refresh_jti", "last_seen_at", "expires_at"])
        response = Response({"access": str(new.access_token)})
        set_refresh_cookie(response, new)
        return response


class LogoutView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [permissions.AllowAny]

    @extend_schema(request=None, responses={204: None})
    def post(self, request: Request) -> Response:
        raw = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE)
        if raw and request.headers.get(REFRESH_HEADER):
            try:
                token = RefreshToken(raw)
                session = UserSession.objects.filter(public_id=token.get("sid")).first()
                if session:
                    revoke_session(session)
                    audit.record(
                        "logout",
                        session.user,
                        tenant_id=session.user.tenant_id,
                        actor_id=session.user_id,
                    )
            except TokenError:
                pass
        response = Response(status=status.HTTP_204_NO_CONTENT)
        clear_refresh_cookie(response)
        return response


# ----------------------------------------------------------------------------- me
class MeView(CompanyContextMixin, APIView):
    @extend_schema(responses={200: dict})
    def get(self, request: Request) -> Response:
        from apps.org.models import Company

        user = request.user
        employee = getattr(user, "employee", None)
        company_ids = (
            user.role_assignments.values_list("company_id", flat=True).distinct()
            if hasattr(user, "role_assignments")
            else []
        )
        companies = Company.objects.filter(id__in=list(company_ids), is_active=True)
        company = getattr(request, "company", None)
        return Response(
            {
                "user": {
                    "public_id": str(user.public_id),
                    "email": user.email,
                    "full_name": user.full_name,
                    "is_platform_admin": user.is_platform_admin,
                    "mfa_enabled": confirmed_totp(user) is not None,
                },
                "tenant": (
                    {"public_id": str(user.tenant.public_id), "name": user.tenant.name}
                    if user.tenant_id
                    else None
                ),
                "employee": (
                    {
                        "public_id": str(employee.public_id),
                        "employee_code": employee.employee_code,
                        "full_name": employee.full_name,
                        "designation": employee.designation.name,
                        "company_id": str(employee.company.public_id),
                    }
                    if employee
                    else None
                ),
                "companies": [{"public_id": str(c.public_id), "name": str(c)} for c in companies],
                "company": (
                    {"public_id": str(company.public_id), "name": str(company)} if company else None
                ),
                "permissions": request.perms.as_dict(),
            }
        )


# ----------------------------------------------------------------------------- sessions
class SessionSerializer(serializers.ModelSerializer):
    current = serializers.SerializerMethodField()

    class Meta:
        model = UserSession
        fields = ["public_id", "user_agent", "ip", "created_at", "last_seen_at", "current"]

    def get_current(self, obj: UserSession) -> bool:
        auth = self.context["request"].auth
        return bool(auth and str(obj.public_id) == auth.get("sid"))


class SessionListView(CompanyContextMixin, APIView):
    @extend_schema(responses=SessionSerializer(many=True))
    def get(self, request: Request) -> Response:
        sessions = UserSession.objects.filter(
            user=request.user, revoked_at__isnull=True, expires_at__gt=timezone.now()
        ).order_by("-last_seen_at")
        return Response(SessionSerializer(sessions, many=True, context={"request": request}).data)


class SessionRevokeView(CompanyContextMixin, APIView):
    @extend_schema(request=None, responses={204: None})
    def delete(self, request: Request, public_id: str) -> Response:
        session = UserSession.objects.filter(user=request.user, public_id=public_id).first()
        if session is None:
            return error_response("not_found", "Session not found.", 404)
        revoke_session(session)
        audit.record("session_revoked", request.user, object_repr=f"session {public_id}")
        return Response(status=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------------------- passwords
class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False)
    new_password = serializers.CharField(trim_whitespace=False)


class PasswordChangeView(CompanyContextMixin, APIView):
    @extend_schema(request=PasswordChangeSerializer, responses={204: None})
    def post(self, request: Request) -> Response:
        s = PasswordChangeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = cast(User, request.user)
        if not user.check_password(s.validated_data["current_password"]):
            raise serializers.ValidationError({"current_password": ["Incorrect password."]})
        validate_password(s.validated_data["new_password"], user)
        user.set_password(s.validated_data["new_password"])
        user.password_changed_at = timezone.now()
        user.save(update_fields=["password", "password_changed_at"])
        current_sid = request.auth.get("sid") if request.auth else None
        for session in UserSession.objects.filter(user=user, revoked_at__isnull=True).exclude(
            public_id=current_sid
        ):
            revoke_session(session)
        audit.record("password_changed", user)
        return Response(status=status.HTTP_204_NO_CONTENT)


def password_set_link(user: User) -> str:
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return f"{settings.FRONTEND_URL}/reset-password?uid={uid}&token={token}"


class PasswordResetRequestView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    @extend_schema(
        request=inline_serializer("PasswordResetRequest", {"email": serializers.EmailField()}),
        responses={202: None},
    )
    def post(self, request: Request) -> Response:
        email = str(request.data.get("email", "")).lower()
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user is not None:
            notifications.send_email_now(
                [user.email],
                "Reset your password",
                f"Use this link to set a new password (valid for a limited time):\n\n"
                f"{password_set_link(user)}\n\nIf you did not ask for this, ignore this email.",
            )
            audit.record("password_reset_requested", user, tenant_id=user.tenant_id)
        # Same response whether or not the account exists.
        return Response(status=status.HTTP_202_ACCEPTED)


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(trim_whitespace=False)


class PasswordResetConfirmView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    @extend_schema(request=PasswordResetConfirmSerializer, responses={204: None})
    def post(self, request: Request) -> Response:
        s = PasswordResetConfirmSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            user = User.objects.get(
                pk=int(force_str(urlsafe_base64_decode(s.validated_data["uid"])))
            )
        except (ValueError, TypeError, User.DoesNotExist):
            user = None
        if user is None or not default_token_generator.check_token(user, s.validated_data["token"]):
            return error_response("invalid_link", "This link is invalid or has expired.", 400)
        validate_password(s.validated_data["new_password"], user)
        user.set_password(s.validated_data["new_password"])
        user.password_changed_at = timezone.now()
        user.failed_login_count = 0
        user.locked_until = None
        user.save()
        for session in UserSession.objects.filter(user=user, revoked_at__isnull=True):
            revoke_session(session)
        audit.record("password_reset", user, tenant_id=user.tenant_id, actor_id=user.pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------------------- TOTP
class TotpSetupView(CompanyContextMixin, APIView):
    @extend_schema(request=None, responses={200: dict})
    def post(self, request: Request) -> Response:
        user = request.user
        if confirmed_totp(user):
            return error_response("mfa_already_enabled", "Two-factor is already on.", 409)
        TOTPDevice.objects.filter(user=user, confirmed=False).delete()
        device = TOTPDevice.objects.create(user=user, name="Authenticator", confirmed=False)
        secret = base64.b32encode(device.bin_key).decode()
        return Response({"otpauth_url": device.config_url, "secret": secret})


class TotpConfirmView(CompanyContextMixin, APIView):
    @extend_schema(
        request=inline_serializer("TotpCode", {"code": serializers.CharField()}),
        responses={204: None},
    )
    def post(self, request: Request) -> Response:
        device = TOTPDevice.objects.filter(user=request.user, confirmed=False).first()
        if device is None or not device.verify_token(str(request.data.get("code", ""))):
            return error_response("invalid_otp", "The code is incorrect or expired.", 400)
        device.confirmed = True
        device.save(update_fields=["confirmed"])
        audit.record("mfa_enabled", request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TotpDisableView(CompanyContextMixin, APIView):
    @extend_schema(
        request=inline_serializer(
            "TotpDisable", {"password": serializers.CharField(), "code": serializers.CharField()}
        ),
        responses={204: None},
    )
    def post(self, request: Request) -> Response:
        device = confirmed_totp(request.user)
        if device is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        if not request.user.check_password(str(request.data.get("password", ""))):
            return error_response("invalid_credentials", "Incorrect password.", 400)
        if not device.verify_token(str(request.data.get("code", ""))):
            return error_response("invalid_otp", "The code is incorrect or expired.", 400)
        device.delete()
        audit.record("mfa_disabled", request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------------------- sign-up (D-057)
def _signup_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class SignupSerializer(serializers.Serializer):
    company_name = serializers.CharField(max_length=200)
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False)

    def validate(self, attrs: dict) -> dict:
        attrs["email"] = attrs["email"].strip().lower()
        candidate = User(email=attrs["email"], full_name=attrs["full_name"])
        try:
            validate_password(attrs["password"], candidate)
        except DjangoValidationError as e:
            raise serializers.ValidationError({"password": list(e.messages)}) from e
        return attrs


SignupStatus = inline_serializer("SignupStatus", {"enabled": serializers.BooleanField()})


class SignupView(APIView):
    """Self-service sign-up: a new organisation with its first company and Company Admin.
    Nothing is created until the emailed link is opened (SignupVerifyView)."""

    authentication_classes: list[type] = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "signup"

    def get_throttles(self) -> list:
        return super().get_throttles() if self.request.method == "POST" else []

    @extend_schema(responses={200: SignupStatus}, operation_id="auth_signup_status")
    def get(self, request: Request) -> Response:
        return Response({"enabled": settings.SIGNUP_ENABLED})

    @extend_schema(request=SignupSerializer, responses={202: None})
    def post(self, request: Request) -> Response:
        if not settings.SIGNUP_ENABLED:
            return error_response(
                "signup_disabled", "Sign-up is turned off. Ask your administrator.", 403
            )
        s = SignupSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        data = s.validated_data
        if User.objects.filter(email__iexact=data["email"]).exists():
            # Same response as a new sign-up, so the form cannot be used to find accounts.
            notifications.send_email_now(
                [data["email"]],
                "You already have a Payrolls account",
                "Someone (probably you) tried to sign up with this email, but it already has "
                f"an account. Sign in at {settings.FRONTEND_URL}/login, or reset your "
                f"password at {settings.FRONTEND_URL}/forgot-password.\n\n"
                "If this was not you, you can ignore this email.",
            )
            return Response(status=status.HTTP_202_ACCEPTED)
        token = secrets.token_urlsafe(32)
        hours = settings.SIGNUP_LINK_TTL_HOURS
        SignupRequest.objects.create(
            email=data["email"],
            full_name=data["full_name"].strip(),
            company_name=data["company_name"].strip(),
            password_hash=make_password(data["password"]),
            token_hash=_signup_token_hash(token),
            expires_at=timezone.now() + timedelta(hours=hours),
            ip=client_ip(request),
        )
        notifications.send_email_now(
            [data["email"]],
            "Confirm your email to create your Payrolls organisation",
            f"Hello {data['full_name'].strip()},\n\n"
            f"Open this link to confirm your email and create {data['company_name'].strip()} "
            f"on Payrolls (valid for {hours} hours):\n\n"
            f"{settings.FRONTEND_URL}/signup/verify?token={token}\n\n"
            "If you did not sign up, ignore this email and nothing will be created.",
        )
        return Response(status=status.HTTP_202_ACCEPTED)


class SignupVerifyView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "signup"

    @extend_schema(
        request=inline_serializer("SignupVerify", {"token": serializers.CharField()}),
        responses={201: TokenResponse},
    )
    def post(self, request: Request) -> Response:
        from apps.core.organisations import create_organisation

        if not settings.SIGNUP_ENABLED:
            return error_response(
                "signup_disabled", "Sign-up is turned off. Ask your administrator.", 403
            )
        token = str(request.data.get("token", ""))
        invalid = ("invalid_link", "This link is invalid, expired or already used. Sign up again.")
        try:
            with transaction.atomic():
                # row lock: opening the link twice at once creates one organisation
                pending = (
                    SignupRequest.objects.select_for_update()
                    .filter(
                        token_hash=_signup_token_hash(token),
                        completed_at__isnull=True,
                        expires_at__gt=timezone.now(),
                    )
                    .first()
                    if token
                    else None
                )
                if pending is None:
                    return error_response(*invalid, status.HTTP_400_BAD_REQUEST)
                org = create_organisation(
                    name=pending.company_name,
                    company_name=pending.company_name,
                    admin_email=pending.email,
                    admin_name=pending.full_name,
                    password_hash=pending.password_hash,
                )
                pending.completed_at = timezone.now()
                pending.password_hash = ""  # no longer needed
                pending.save(update_fields=["completed_at", "password_hash"])
        except ValueError:
            return error_response(
                "account_exists",
                "An account with this email already exists. Sign in instead.",
                status.HTTP_409_CONFLICT,
            )
        user = org.admin
        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])
        bind_user(user)
        _, refresh = issue_tokens(user, request)
        audit.record("login", user, tenant_id=user.tenant_id, actor_id=user.pk)
        response = Response({"access": str(refresh.access_token)}, status=status.HTTP_201_CREATED)
        set_refresh_cookie(response, refresh)
        return response
