"""Billing app config: wires the plan-limit guards and cache invalidation."""
from django.apps import AppConfig


class BillingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.billing"
    label = "module_billing"
    verbose_name = "Billing & Subscription Automation"

    def ready(self):
        from django.db.models.signals import post_save, pre_save

        from .limits import enforce_plan_limit
        from .models import SubscriptionInvoice

        # Capacity guard for the two capped entities.
        from results.models import Student, Teacher

        pre_save.connect(enforce_plan_limit, sender=Student, dispatch_uid="billing-student-limit")
        pre_save.connect(enforce_plan_limit, sender=Teacher, dispatch_uid="billing-teacher-limit")

        # The cached plan list powers Layer-2 plan detection; keep it honest.
        def _clear_plan_cache(sender, instance, **kwargs):
            from .services.plan_detector import clear_plan_cache

            clear_plan_cache()

        from results.models import SubscriptionPlan

        post_save.connect(_clear_plan_cache, sender=SubscriptionPlan,
                          dispatch_uid="billing-plan-cache")
        post_save.connect(_clear_plan_cache, sender=SubscriptionInvoice,
                          dispatch_uid="billing-invoice-cache")
