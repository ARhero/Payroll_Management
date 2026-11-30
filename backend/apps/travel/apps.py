from django.apps import AppConfig


class TravelConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.travel"
    label = "travel"

    def ready(self) -> None:
        from .services import register_workflows

        register_workflows()
