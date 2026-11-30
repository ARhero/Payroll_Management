from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("performance/cycles", api.CycleViewSet, basename="cycle")
router.register("performance/appraisals", api.AppraisalViewSet, basename="appraisal")

urlpatterns = router.urls
