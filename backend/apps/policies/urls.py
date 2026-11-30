from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("policies", api.PolicyViewSet, basename="policy")
router.register("announcements", api.AnnouncementViewSet, basename="announcement")

urlpatterns = [
    path("me/policies/", api.MyPoliciesView.as_view(), name="my-policies"),
    path(
        "me/policies/<uuid:version_id>/file/", api.MyPolicyFileView.as_view(), name="my-policy-file"
    ),
    path(
        "me/policies/<uuid:version_id>/acknowledge/",
        api.MyPolicyAckView.as_view(),
        name="my-policy-ack",
    ),
    *router.urls,
]
