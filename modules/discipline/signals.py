"""Behavior record lifecycle signals.

After a demerit is committed: notify the parent (SMS/email) and run the
progressive-discipline escalation checks. Everything is failure-isolated —
a notification or escalation error must never break the record save.
"""
import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import BehaviorRecord
from . import services

logger = logging.getLogger(__name__)


@receiver(post_save, sender=BehaviorRecord)
def behavior_record_post_save(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    if not created:
        return
    try:
        if instance.points < 0 and instance.status in ("Approved", "Pending"):
            services.notify_demerit(instance)
    except Exception:
        logger.exception("discipline notify failed for record %s", instance.pk)
    try:
        services.run_escalations(instance.student, instance.school,
                                 user=instance.recorded_by)
    except Exception:
        logger.exception("discipline escalation failed for record %s", instance.pk)
