"""Activate scheduled offer benefits whose start date has arrived.

Run from cron / the platform scheduler, e.g.:

    */15 * * * * cd /app && python manage.py activate_offer_benefits

The same sweep also runs lazily whenever the school Subscription & Offers
Centre or the Control Tower claims workspace is opened, so a missed cron run
never leaves an approved benefit inactive for long.
"""
from django.core.management.base import BaseCommand

from results.offer_claims import activate_due_benefits


class Command(BaseCommand):
    help = "Activate scheduled offer benefits and close expired ones."

    def handle(self, *args, **options):
        activated = activate_due_benefits()
        self.stdout.write(self.style.SUCCESS(
            f"Scheduled benefits processed: {activated} due."))
