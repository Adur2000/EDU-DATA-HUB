from django.apps import AppConfig


class WebsiteConfig(AppConfig):
    """Public marketing site + Control Tower website-management module."""
    default_auto_field = "django.db.models.BigAutoField"
    name = "website"
    verbose_name = "Website & Marketing"
