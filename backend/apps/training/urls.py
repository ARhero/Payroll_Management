from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("training/programs", api.ProgramViewSet, basename="training-program")
router.register("training/sessions", api.SessionViewSet, basename="training-session")

urlpatterns = [
    path("me/training/", api.MyTrainingView.as_view(), name="my-training"),
    path(
        "me/training/<uuid:session_id>/",
        api.MyTrainingActionView.as_view(),
        name="my-training-action",
    ),
    *router.urls,
]
