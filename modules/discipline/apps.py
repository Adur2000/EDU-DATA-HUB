from django.apps import AppConfig


class DisciplineConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.discipline"
    label = "module_discipline"
    verbose_name = "Discipline & Behavior"

    def ready(self):
        # Escalation automation + parent notifications on new records.
        from . import signals  # noqa: F401
