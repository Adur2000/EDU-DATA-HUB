from django.apps import AppConfig


class EmailConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.email"
    label = "module_email"
    verbose_name = "Email Channel"

    def ready(self):
        # Payment-confirmation email trigger (same pattern as SMS).
        from . import signals  # noqa: F401
