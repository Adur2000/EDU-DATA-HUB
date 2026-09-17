"""Drain the SMS outbox queue (cron / worker entrypoint).

Usage: python manage.py process_sms_outbox [--limit 200]
"""
from django.core.management.base import BaseCommand

from modules.sms import services


class Command(BaseCommand):
    help = "Send queued SMS messages via Celcom Africa"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=200)

    def handle(self, *args, **options):
        sent, failed = services.process_outbox(limit=options["limit"])
        self.stdout.write(f"SMS outbox drained: {sent} sent, {failed} failed.")
