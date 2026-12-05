"""Nightly job: write one SchoolKpiSnapshot per school (spec §7).

Cron (02:00 daily, server time):

    0 2 * * *  cd /path/to/app && .venv/bin/python manage.py snapshot_school_kpis

Run it by hand for a backfill or a single school:

    manage.py snapshot_school_kpis --date 2026-12-04 --school 12
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from results import snapshots
from results.models import School


class Command(BaseCommand):
    help = "Compute and store one KPI snapshot per school for a given day."

    def add_arguments(self, parser):
        parser.add_argument(
            "--date", dest="day",
            help="Snapshot date (YYYY-MM-DD). Defaults to today.",
        )
        parser.add_argument(
            "--school", dest="school_id", type=int,
            help="Only this school id (default: every school).",
        )

    def handle(self, *args, **options):
        day = timezone.localdate()
        if options.get("day"):
            try:
                day = date.fromisoformat(options["day"])
            except ValueError:
                raise CommandError("--date must be YYYY-MM-DD")

        schools = School.objects.order_by("pk")
        if options.get("school_id"):
            schools = schools.filter(pk=options["school_id"])
            if not schools.exists():
                raise CommandError("No such school.")

        written, errors = snapshots.write_snapshots(day, list(schools))
        self.stdout.write(
            f"Snapshots for {day.isoformat()}: {written} written, "
            f"{len(errors)} failed."
        )
        for school_id, message in errors:
            self.stderr.write(f"  school {school_id}: {message}")
        if errors:
            raise CommandError("Some snapshots failed; see above.")
