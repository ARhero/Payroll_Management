from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("leave/types", api.LeaveTypeViewSet, basename="leave-type")
router.register("leave/policies", api.LeavePolicyViewSet, basename="leave-policy")
router.register("leave/requests", api.LeaveRequestViewSet, basename="leave-request")
router.register("me/leave/requests", api.MyLeaveRequestViewSet, basename="my-leave-request")

urlpatterns = [
    path("leave/balances/", api.BalanceView.as_view(), name="leave-balances"),
    path("leave/calendar/", api.LeaveCalendarView.as_view(), name="leave-calendar"),
    path("leave/jobs/", api.JobsView.as_view(), name="leave-jobs"),
    path("me/leave/balances/", api.MyBalancesView.as_view(), name="my-leave-balances"),
    path("me/leave/preview/", api.MyPreviewView.as_view(), name="my-leave-preview"),
    *router.urls,
]
