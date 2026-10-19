from django.apps import AppConfig


class WebsiteConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "website"
    verbose_name = "Public Website & Marketing"

    def ready(self):  # pragma: no cover - wiring only
        from . import signals  # noqa: F401
