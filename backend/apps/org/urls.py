from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("states", api.StateViewSet, basename="state")
router.register("companies", api.CompanyViewSet, basename="company")
router.register("branches", api.BranchViewSet, basename="branch")
router.register("departments", api.DepartmentViewSet, basename="department")
router.register("designations", api.DesignationViewSet, basename="designation")
router.register("grades", api.GradeViewSet, basename="grade")
router.register("cost-centres", api.CostCentreViewSet, basename="cost-centre")

urlpatterns = router.urls
