from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

EMP = r"employees/(?P<employee_id>[0-9a-f-]{36})"

router = SimpleRouter()
router.register("employees", api.EmployeeViewSet, basename="employee")
router.register(f"{EMP}/addresses", api.AddressViewSet, basename="employee-address")
router.register(
    f"{EMP}/emergency-contacts", api.EmergencyContactViewSet, basename="employee-emergency-contact"
)
router.register(f"{EMP}/education", api.EducationViewSet, basename="employee-education")
router.register(f"{EMP}/experience", api.ExperienceViewSet, basename="employee-experience")
router.register(f"{EMP}/family", api.FamilyMemberViewSet, basename="employee-family")
router.register(f"{EMP}/bank-accounts", api.BankAccountViewSet, basename="employee-bank-account")
router.register(f"{EMP}/documents", api.DocumentViewSet, basename="employee-document")
router.register("transfers", api.TransferViewSet, basename="transfer")
router.register("me/profile-changes", api.MyProfileChangeViewSet, basename="my-profile-change")

urlpatterns = [
    path("org-chart/", api.OrgChartView.as_view(), name="org-chart"),
    path("me/profile/", api.MyProfileView.as_view(), name="my-profile"),
    path("celebrations/", api.CelebrationsView.as_view(), name="celebrations"),
    *router.urls,
]
