from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("letters/templates", api.TemplateViewSet, basename="letter-template")
router.register("letters", api.LetterViewSet, basename="letter")

urlpatterns = router.urls
