from django.apps import AppConfig


class ExampleConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.example"
    label = "module_example"
    verbose_name = "Example Module"
