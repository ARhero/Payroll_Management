from django.apps import AppConfig


class AttendanceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.attendance"
    label = "attendance"

    def ready(self) -> None:
        from . import importers  # noqa: F401 - registers the attendance importer
        from .services import register_workflows

        register_workflows()
