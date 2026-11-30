from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("compliance/filings", api.FilingViewSet, basename="compliance-filing")
router.register("compliance/form16", api.Form16ViewSet, basename="form16")

urlpatterns = [
    path("compliance/settings/", api.SettingsView.as_view(), name="compliance-settings"),
    path("compliance/calendar/", api.CalendarView.as_view(), name="compliance-calendar"),
    path("me/form16/", api.MyForm16View.as_view(), name="my-form16"),
    path("me/form16/<uuid:public_id>/", api.MyForm16DownloadView.as_view(), name="my-form16-file"),
    *router.urls,
]
