from django.apps import AppConfig


class PayrollConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.payroll"
    label = "payroll"

    def ready(self) -> None:
        from . import inputs, loans

        inputs.register_workflows()
        loans.register_workflows()
