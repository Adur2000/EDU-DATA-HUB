from django.core.management.base import BaseCommand

from modules.email import services


class Command(BaseCommand):
    help = "Send queued/scheduled emails through the provider (cron-friendly)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50)

    def handle(self, *args, **options):
        sent, failed = services.process_outbox(limit=options["limit"])
        self.stdout.write(f"Email outbox: {sent} sent, {failed} failed/will-retry")
