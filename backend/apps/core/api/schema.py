"""drf-spectacular extensions."""

from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme


class TenantJWTScheme(SimpleJWTScheme):
    target_class = "apps.core.authentication.TenantJWTAuthentication"
    name = "jwtAuth"
