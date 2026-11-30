from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("recruitment/openings", api.OpeningViewSet, basename="opening")
router.register("recruitment/applications", api.ApplicationViewSet, basename="application")
router.register("recruitment/interviews", api.InterviewViewSet, basename="interview")

urlpatterns = [
    path("public/careers/<uuid:company_id>/", api.CareersView.as_view(), name="careers"),
    path(
        "public/careers/<uuid:company_id>/openings/<uuid:opening_id>/apply/",
        api.CareersApplyView.as_view(),
        name="careers-apply",
    ),
    path("public/offers/<uuid:token>/", api.PublicOfferView.as_view(), name="public-offer"),
    *router.urls,
]
