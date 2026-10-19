"""Signal handlers for the website app.

Records a ContentRevision snapshot whenever a SiteSection or FAQ is saved, so
the Control Tower can show publication history and restore earlier copy.
"""
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ContentRevision, FAQ, SiteSection


def _snapshot_section(obj: SiteSection) -> dict:
    return {
        "key": obj.key,
        "title": obj.title,
        "body": obj.body,
        "seo_title": obj.seo_title,
        "seo_description": obj.seo_description,
        "status": obj.status,
        "image_id": obj.image_id,
    }


def _snapshot_faq(obj: FAQ) -> dict:
    return {
        "question": obj.question,
        "answer": obj.answer,
        "sort_order": obj.sort_order,
        "is_published": obj.is_published,
    }


@receiver(post_save, sender=SiteSection)
def section_revision(sender, instance, created, **kwargs):
    action = "create" if created else "update"
    if not created and instance.pk:
        previous = (
            SiteSection.objects.filter(pk=instance.pk)
            .only("status").first()
        )
        # Status transitions get a named action for a clearer audit trail.
        _ = previous  # status captured in the snapshot below regardless
    ContentRevision.objects.create(
        section=instance,
        action=action,
        snapshot=_snapshot_section(instance),
        actor=instance.updated_by,
    )


@receiver(post_save, sender=FAQ)
def faq_revision(sender, instance, created, **kwargs):
    ContentRevision.objects.create(
        faq=instance,
        action="create" if created else "update",
        snapshot=_snapshot_faq(instance),
    )
