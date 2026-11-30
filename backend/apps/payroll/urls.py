from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("payroll/components", api.ComponentViewSet, basename="payroll-component")
router.register("payroll/structures", api.StructureViewSet, basename="payroll-structure")
router.register("payroll/runs", api.RunViewSet, basename="payroll-run")
router.register("payroll/adjustments", api.AdjustmentViewSet, basename="payroll-adjustment")
router.register("payroll/overtime", api.OvertimeViewSet, basename="payroll-overtime")
router.register(
    "payroll/reimbursement-categories", api.CategoryViewSet, basename="reimbursement-category"
)
router.register("payroll/reimbursements", api.ClaimViewSet, basename="reimbursement")
router.register("payroll/loans", api.LoanViewSet, basename="loan")
router.register("me/reimbursements", api.MyClaimViewSet, basename="my-reimbursement")
router.register("me/loans", api.MyLoanViewSet, basename="my-loan")

urlpatterns = [
    path("payroll/settings/", api.SettingsView.as_view(), name="payroll-settings"),
    path("payroll/statutory-rules/", api.StatutoryRulesView.as_view(), name="statutory-rules"),
    path("payroll/salaries/", api.SalaryView.as_view(), name="payroll-salaries"),
    path("me/salary/", api.MySalaryView.as_view(), name="my-salary"),
    path("me/payslips/", api.MyPayslipsView.as_view(), name="my-payslips"),
    path("me/payslips/<uuid:public_id>/", api.MyPayslipDownloadView.as_view(), name="my-payslip"),
    *router.urls,
]
