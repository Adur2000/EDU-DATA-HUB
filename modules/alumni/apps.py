from django.apps import AppConfig


class AlumniConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.alumni"
    label = "module_alumni"
    verbose_name = "Alumni & Fundraising"
