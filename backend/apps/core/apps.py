from typing import Any

from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _sync_rbac(sender: Any, **kwargs: Any) -> None:
    from apps.core.rbac import sync_catalogue

    sync_catalogue()


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    label = "core"

    def ready(self) -> None:
        from apps.core.api import schema  # noqa: F401 - registers OpenAPI auth extension

        post_migrate.connect(_sync_rbac, sender=self, dispatch_uid="core.sync_rbac")
