"""SMS module signals.

Automated payment-confirmation trigger: when a new Fee (payment) row is
created, queue an SMS to the student's parent. Runs entirely through the
outbox queue and never raises - the payment must save even if SMS fails.
"""
import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from results.models import Fee

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Fee)
def queue_payment_sms(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    if not created:
        return
    try:
        from .models import SmsSettings
        from . import services

        settings_row = SmsSettings.get_solo()
        # Automated trigger requires both the global toggle and credentials.
        if not (settings_row.is_active and settings_row.payments_enabled
                and settings_row.is_configured):
            return
        services.queue_payment_confirmation(instance)
    except Exception:
        logger.exception("Payment-confirmation SMS queueing failed for fee %s", instance.pk)
