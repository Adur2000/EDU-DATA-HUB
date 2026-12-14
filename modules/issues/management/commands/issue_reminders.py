"""Remind the platform admins when an issue is past its reply target.

Usage:

    python manage.py issue_reminders [--dry-run]

Run it often (every 10 minutes from a scheduler, or hourly). An issue is
reminded once: the timestamp goes in ``Issue.reminder_sent_at``. Practice
issues with a reply already sent, or with a closed status, are skipped.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from modules.issues.emails import send_overdue_reminder
from modules.issues.models import Issue, IssueEvent


class Command(BaseCommand):
    help = "Email the admins about open issues that passed their reply target."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="List the issues without sending email.")

    def handle(self, *args, **options):
        dry = options["dry_run"]
        now = timezone.now()
        due = [
            issue for issue in Issue.objects.filter(
                status__in=Issue.OPEN_STATUSES,
                first_response_at__isnull=True,
                reminder_sent_at__isnull=True,
            ).select_related("school", "reporter")
            if issue.is_past_target
        ]

        sent = 0
        for issue in due:
            if dry:
                self.stdout.write(
                    f"Would remind: {issue.reference} ({issue.severity})")
                continue
            send_overdue_reminder(issue)
            Issue.objects.filter(pk=issue.pk, reminder_sent_at__isnull=True).update(
                reminder_sent_at=now)
            IssueEvent.objects.create(
                issue=issue, kind="notify",
                body="Reminder sent to support: reply target passed.")
            sent += 1

        if dry:
            self.stdout.write(self.style.WARNING(
                f"Dry run: {len(due)} issue(s) past the reply target."))
        else:
            self.stdout.write(self.style.SUCCESS(
                f"Issue reminders: {sent} sent."))
