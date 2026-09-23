"""Email module signals.

Automated payment-confirmation trigger: when a new Fee (payment) row is
created, queue a receipt email to the student's parent. Idempotent and
failure-safe — the payment must save even if email queueing fails.
"""
import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from results.models import Fee

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Fee)
def queue_payment_email(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    if not created:
        return
    try:
        from .models import EmailSettings
        from . import services

        settings_row = EmailSettings.get_solo()
        if not (settings_row.is_active and settings_row.payment_receipts_enabled):
            return
        services.queue_payment_confirmation(instance)
    except Exception:
        logger.exception("Payment-confirmation email queueing failed for fee %s", instance.pk)
