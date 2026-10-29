"""Publish due scheduled stories and send their one-time notifications.

Handy for a cron / platform scheduled task::

    python manage.py publish_scheduled_news
    python manage.py publish_scheduled_news --dry-run

Nothing *depends* on this running: readers already see a scheduled story
the instant ``scheduled_at`` arrives (the landing page materialises it
lazily). This command simply makes it explicit and idempotent, so it can
be run repeatedly — a story is only ever published and notified once.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from modules.communication.news_views import finalize_due_stories


class Command(BaseCommand):
    help = "Publish scheduled Education News Centre stories whose time has passed."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would be published without changing anything.",
        )

    def handle(self, *args, **options):
        now = timezone.now()
        from modules.communication.models import NewsArticle

        due = list(
            NewsArticle.objects.filter(
                status="scheduled", scheduled_at__isnull=False, scheduled_at__lte=now
            ).values_list("pk", "headline", "scheduled_at")
        )
        if options["dry_run"]:
            if not due:
                self.stdout.write("Nothing due — no scheduled stories are waiting.")
                return
            self.stdout.write(f"Would publish {len(due)} scheduled stor{'y' if len(due) == 1 else 'ies'}:")
            for _pk, headline, when in due:
                self.stdout.write(f"  • {headline} (due {when:%d %b %Y, %H:%M})")
            return

        result = finalize_due_stories(now)
        if not result["published"]:
            self.stdout.write("Nothing due — no scheduled stories are waiting.")
            return
        self.stdout.write(self.style.SUCCESS(
            f"Published {result['published']} scheduled "
            f"stor{'y' if result['published'] == 1 else 'ies'}; "
            f"{result['notified']} in-app notification(s) sent."
        ))
