"""Publish every non-archived help guide to all schools.

Usage: ``python manage.py publish_documentation``. Intended for after
``seed_documentation`` so a fresh install (or a documentation refresh) reaches
every school's Help & Documentation without clicking through each article.
"""
from django.core.management.base import BaseCommand

from modules.documentation.publishing import publish_everything


class Command(BaseCommand):
    help = "Publish every non-archived documentation guide to all schools."

    def handle(self, *args, **options):
        published, notified = publish_everything()
        if published:
            self.stdout.write(self.style.SUCCESS(
                f"Published {published} guide(s) to {notified} school(s)."
            ))
        else:
            self.stdout.write("Every guide was already published to all schools.")
