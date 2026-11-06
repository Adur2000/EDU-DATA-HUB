"""Keep every school's EduSport tenant in step with the school record."""
import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from results.models import School

logger = logging.getLogger(__name__)


@receiver(post_save, sender=School)
def provision_school_tenant(sender, instance, created, **kwargs):
    """Every new school gets an EduSport workspace (not yet activated)."""
    if not created:
        return
    try:
        from .services import ensure_school_tenant

        ensure_school_tenant(instance)
    except Exception:  # pragma: no cover - never block school creation
        logger.exception("Could not provision the EduSport tenant for school %s", instance.pk)
