from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("tax/declarations", api.DeclarationViewSet, basename="tax-declaration")
router.register("tax/fbp-heads", api.FBPHeadViewSet, basename="fbp-head")

urlpatterns = [
    path("tax/settings/", api.SettingsView.as_view(), name="tax-settings"),
    path("tax/rules/", api.RulesView.as_view(), name="tax-rules"),
    path("me/tax/declaration/", api.MyDeclarationView.as_view(), name="my-tax-declaration"),
    path("me/tax/proofs/", api.MyProofView.as_view(), name="my-tax-proofs"),
    path("me/tax/projection/", api.MyProjectionView.as_view(), name="my-tax-projection"),
    path(
        "me/tax/previous-employment/",
        api.MyPreviousEmploymentView.as_view(),
        name="my-previous-employment",
    ),
    path("me/tax/fbp/", api.MyFBPView.as_view(), name="my-fbp"),
    *router.urls,
]
