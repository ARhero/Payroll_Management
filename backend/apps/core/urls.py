from django.urls import path
from rest_framework.routers import SimpleRouter

from .api import auth
from .api import views as v
from .storage import download as file_download
from .views import HealthView

router = SimpleRouter()
router.register("notifications", v.NotificationViewSet, basename="notification")
router.register("approvals", v.ApprovalViewSet, basename="approval")
router.register("workflows", v.ApprovalWorkflowViewSet, basename="workflow")
router.register("audit-logs", v.AuditLogViewSet, basename="audit-log")
router.register("roles", v.RoleViewSet, basename="role")
router.register("role-assignments", v.RoleAssignmentViewSet, basename="role-assignment")
router.register("users", v.UserAccessViewSet, basename="user")
router.register("imports", v.ImportJobViewSet, basename="import")
router.register("platform/tenants", v.TenantViewSet, basename="platform-tenant")

urlpatterns = [
    path("", v.HealthAwareRoot.as_view(), name="api-root"),
    path("health/", HealthView.as_view(), name="health"),
    # signed, expiring download links when FILE_STORAGE=local (D-058)
    path("files/<str:token>/", file_download, name="file-download"),
    path("auth/login/", auth.LoginView.as_view(), name="auth-login"),
    path("auth/refresh/", auth.RefreshView.as_view(), name="auth-refresh"),
    path("auth/logout/", auth.LogoutView.as_view(), name="auth-logout"),
    path("auth/me/", auth.MeView.as_view(), name="auth-me"),
    path("auth/sessions/", auth.SessionListView.as_view(), name="auth-sessions"),
    path(
        "auth/sessions/<uuid:public_id>/",
        auth.SessionRevokeView.as_view(),
        name="auth-session-revoke",
    ),
    path("auth/password/change/", auth.PasswordChangeView.as_view(), name="auth-password-change"),
    path(
        "auth/password/reset/",
        auth.PasswordResetRequestView.as_view(),
        name="auth-password-reset",
    ),
    path(
        "auth/password/reset/confirm/",
        auth.PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),
    path("auth/signup/", auth.SignupView.as_view(), name="auth-signup"),
    path("auth/signup/verify/", auth.SignupVerifyView.as_view(), name="auth-signup-verify"),
    path("auth/totp/setup/", auth.TotpSetupView.as_view(), name="auth-totp-setup"),
    path("auth/totp/confirm/", auth.TotpConfirmView.as_view(), name="auth-totp-confirm"),
    path("auth/totp/disable/", auth.TotpDisableView.as_view(), name="auth-totp-disable"),
    *router.urls,
]
