from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("reports/saved", api.SavedReportViewSet, basename="saved-report")
router.register("reports/exports", api.ExportViewSet, basename="report-export")
router.register("reports", api.ReportViewSet, basename="report")

urlpatterns = [
    path("dashboards/hr/", api.HRDashboardView.as_view(), name="dashboard-hr"),
    path("dashboards/payroll/", api.PayrollDashboardView.as_view(), name="dashboard-payroll"),
    path(
        "dashboards/compliance/", api.ComplianceDashboardView.as_view(), name="dashboard-compliance"
    ),
    path("dashboards/me/", api.MyDashboardView.as_view(), name="dashboard-me"),
    path("search/", api.SearchView.as_view(), name="search"),
    *router.urls,
]
