from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

api_v1: list[URLPattern | URLResolver] = [
    path("", include("apps.core.urls")),
    path("", include("apps.org.urls")),
    path("", include("apps.employees.urls")),
    path("", include("apps.attendance.urls")),
    path("", include("apps.leave.urls")),
    path("", include("apps.payroll.urls")),
    path("", include("apps.tax.urls")),
    path("", include("apps.compliance.urls")),
    path("", include("apps.letters.urls")),
    path("", include("apps.recruitment.urls")),
    path("", include("apps.onboarding.urls")),
    path("", include("apps.exit.urls")),
    path("", include("apps.assets.urls")),
    path("", include("apps.policies.urls")),
    path("", include("apps.helpdesk.urls")),
    path("", include("apps.training.urls")),
    path("", include("apps.travel.urls")),
    path("", include("apps.performance.urls")),
    path("", include("apps.reports.urls")),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
]

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("api/v1/", include(api_v1)),
]
