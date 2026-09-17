from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.payments"
    label = "module_payments"
    verbose_name = "Payments (M-Pesa & Providers)"
