"""Retention for append-only GPS history.

VehiclePosition grows one row per accepted ping (~144/day/vehicle at a
10-minute cadence, far more while Driver Tracking Mode is running), so it
is the only transport table that needs a cleanup policy. This command is
deliberately manual/schedulable rather than assuming a background worker
that the current deployment may not have.

Usage:
    python manage.py prune_vehicle_positions              # settings default
    python manage.py prune_vehicle_positions --days 30
    python manage.py prune_vehicle_positions --days 30 --dry-run

Never touches: VehicleLocation (live position), TripSession, GeofenceEvent,
NotificationLog or any student/school record.
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from modules.transport.models import VehiclePosition


class Command(BaseCommand):
    help = (
        "Delete VehiclePosition GPS history older than the retention window. "
        "Live positions, trips, geofence events and notifications are untouched."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="Retention window in days (default: VEHICLE_POSITION_RETENTION_DAYS).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report how many rows would be deleted without deleting anything.",
        )

    def handle(self, *args, **options):
        days = options["days"]
        if days is None:
            days = getattr(settings, "VEHICLE_POSITION_RETENTION_DAYS", 90)
        if days <= 0:
            self.stderr.write("Retention days must be a positive number.")
            return

        cutoff = timezone.now() - timedelta(days=days)
        stale = VehiclePosition.objects.filter(timestamp__lt=cutoff)
        total = stale.count()

        if options["dry_run"]:
            self.stdout.write(
                f"Dry run: {total} VehiclePosition row(s) older than "
                f"{days} days ({cutoff:%Y-%m-%d %H:%M}) would be deleted."
            )
            return

        deleted, _ = stale.delete()
        self.stdout.write(
            self.style.SUCCESS(
                f"Pruned {deleted} VehiclePosition row(s) older than {days} days."
            )
        )
