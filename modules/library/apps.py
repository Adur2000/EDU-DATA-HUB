from django.apps import AppConfig


class LibraryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.library"
    label = "module_library"
    verbose_name = "Library Management"