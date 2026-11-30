from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("helpdesk/categories", api.CategoryViewSet, basename="helpdesk-category")
router.register("helpdesk/tickets", api.TicketViewSet, basename="ticket")
router.register("me/tickets", api.MyTicketViewSet, basename="my-ticket")

urlpatterns = [
    path("helpdesk/settings/", api.HelpdeskSettingsView.as_view(), name="helpdesk-settings"),
    *router.urls,
]
