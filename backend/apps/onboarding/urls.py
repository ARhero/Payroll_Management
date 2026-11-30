from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("onboarding/templates", api.TemplateViewSet, basename="onboarding-template")
router.register("onboarding/tasks", api.TaskViewSet, basename="onboarding-task")

urlpatterns = [
    path("me/onboarding/", api.MyTasksView.as_view(), name="my-onboarding"),
    path(
        "me/onboarding/<uuid:public_id>/", api.MyTaskUpdateView.as_view(), name="my-onboarding-task"
    ),
    *router.urls,
]
