from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("attendance/shifts", api.ShiftViewSet, basename="shift")
router.register(
    "attendance/weekly-off-policies", api.WeeklyOffPolicyViewSet, basename="weekly-off-policy"
)
router.register(
    "attendance/holiday-calendars", api.HolidayCalendarViewSet, basename="holiday-calendar"
)
router.register("attendance/devices", api.DeviceViewSet, basename="attendance-device")
router.register(
    "attendance/shift-assignments", api.ShiftAssignmentViewSet, basename="shift-assignment"
)
router.register("attendance/periods", api.PeriodViewSet, basename="attendance-period")
router.register("attendance/regularizations", api.RegularizationViewSet, basename="regularization")
router.register("me/regularizations", api.MyRegularizationViewSet, basename="my-regularization")

urlpatterns = [
    path("attendance/device/punches/", api.DevicePunchView.as_view(), name="device-punches"),
    path("attendance/days/", api.AttendanceDayView.as_view(), name="attendance-days"),
    path("attendance/days/bulk/", api.BulkDaysView.as_view(), name="attendance-days-bulk"),
    path("attendance/register/", api.RegisterView.as_view(), name="attendance-register"),
    path("attendance/process/", api.ProcessView.as_view(), name="attendance-process"),
    path("me/attendance/", api.MyAttendanceView.as_view(), name="my-attendance"),
    path("me/attendance/punch/", api.MyPunchView.as_view(), name="my-punch"),
    path("me/holidays/", api.MyHolidaysView.as_view(), name="my-holidays"),
    *router.urls,
]
