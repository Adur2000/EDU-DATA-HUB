from django.apps import AppConfig


class EdusportConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.edusport"
    label = "edusport"
    verbose_name = "EduSport — Sports Platform Tenancy"

    def ready(self):
        from . import signals  # noqa: F401  (registers the school post_save hook)
