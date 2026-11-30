from django.apps import AppConfig


class LeaveConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.leave"
    label = "leave"

    def ready(self) -> None:
        from . import importers  # noqa: F401 - registers the opening-balance importer
        from .services import register_workflows

        register_workflows()
