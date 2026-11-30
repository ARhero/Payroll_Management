from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("travel/trips", api.TripViewSet, basename="trip")
router.register("me/trips", api.MyTripViewSet, basename="my-trip")

urlpatterns = router.urls
