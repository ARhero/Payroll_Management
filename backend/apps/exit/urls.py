from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("exits", api.ExitViewSet, basename="exit")

urlpatterns = [
    path("exit/settings/", api.SettingsView.as_view(), name="exit-settings"),
    path("me/exit/", api.MyExitView.as_view(), name="my-exit"),
    path("me/exit/withdraw/", api.MyExitWithdrawView.as_view(), name="my-exit-withdraw"),
    *router.urls,
]
