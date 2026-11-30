from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("assets/categories", api.CategoryViewSet, basename="asset-category")
router.register("assets", api.AssetViewSet, basename="asset")

urlpatterns = [path("me/assets/", api.MyAssetsView.as_view(), name="my-assets"), *router.urls]
