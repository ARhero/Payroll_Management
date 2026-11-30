from django.apps import AppConfig


class ExitConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.exit"
    label = "exit"

    def ready(self) -> None:
        from .services import register_workflows

        register_workflows()
