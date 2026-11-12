"""Bulk publishing for the Documentation Manager and the seed command.

Publishing is a single transaction: every non-archived guide is made visible to
schools at once, the school-side cache is cleared, and school admins get one
in-app notification each (not one per article, which would flood their bell).
"""
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from results.models import Notification, User

from .models import DocumentationArticle


def _notify_school_admins(count, actor=None):
    """One summary notification per school admin; never blocks publishing."""
    try:
        admins = list(
            User.objects
            .filter(role="admin", is_active=True)
            .exclude(school=None)
            .values_list("school_id", flat=True)
            .distinct()
        )
        if not admins:
            return 0
        message = (
            f"Documentation updated — {count} guide{'s' if count != 1 else ''} "
            "refreshed and published to your school. Open Help & Documentation."
        )
        Notification.objects.bulk_create(
            [Notification(actor=actor, school_id=school_id, message=message)
             for school_id in admins],
            batch_size=200,
        )
        return len(admins)
    except Exception:
        return 0


def publish_everything(actor=None):
    """Publish every draft/updated guide to all schools.

    Returns ``(published, notified)``. Archived guides stay archived: they were
    withdrawn deliberately and must not reappear by accident.
    """
    articles = list(
        DocumentationArticle.objects
        .exclude(status="archived")
        .exclude(status="published", visible_to_schools=True)
    )
    now = timezone.now()
    with transaction.atomic():
        for article in articles:
            article.status = "published"
            article.visible_to_schools = True
            if article.published_at is None:
                article.published_at = now
            article.save(update_fields=[
                "status", "visible_to_schools", "published_at", "updated_at",
            ])
    cache.delete_many(["docpub:all"])
    notified = _notify_school_admins(len(articles), actor=actor) if articles else 0
    return len(articles), notified
