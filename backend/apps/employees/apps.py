from django.apps import AppConfig


class EmployeesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.employees"
    label = "employees"

    def ready(self) -> None:
        from . import importers  # noqa: F401 - registers the employee importer
        from .services import register_workflows

        register_workflows()
