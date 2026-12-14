"""Email for the issue tracker.

Three messages:
  * a receipt to the reporter when an issue is reported,
  * an alert to the platform admins for the same report,
  * a reminder to the admins when the first reply target passes.

Delivery is best effort: a mail failure never blocks the report.
"""
import logging

from django.conf import settings
from django.core.mail import send_mail

from .models import response_target_hours

logger = logging.getLogger(__name__)


def _public_url(path):
    base = (getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
    return f"{base}{path}" if base else path


def admin_emails():
    """Addresses in DJANGO_ADMINS (the platform team)."""
    return [address for _name, address in getattr(settings, "ADMINS", [])
            if address]


def _send(subject, body, recipients):
    recipients = [email for email in recipients if email]
    if not recipients:
        return 0
    try:
        return send_mail(subject, body, None, recipients, fail_silently=True)
    except Exception:  # pragma: no cover - mail must not break the report
        logger.exception("Issue email failed: %s", subject)
        return 0


def _details(issue, link):
    expected = f"\nExpected: {issue.expected}" if issue.expected else ""
    return (
        f"Reference: {issue.reference}\n"
        f"School: {issue.school.name}\n"
        f"Title: {issue.title}\n"
        f"Severity: {issue.get_severity_display()}\n"
        f"Status: {issue.get_status_display()}\n"
        f"Reported by: {issue.reporter_name}\n"
        f"Page: {issue.page_url or '-'}\n"
        f"Plan: {issue.plan or '-'}\n"
        f"Device: {issue.device or '-'}\n\n"
        f"Tried to: {issue.trying}\n"
        f"Happened: {issue.happened}{expected}\n\n"
        f"Open it: {link}"
    )


def send_reported(issue):
    """Tell the reporter and the admins that the issue is in the tracker."""
    hours = response_target_hours(issue.severity)
    tracker_link = _public_url(f"/issues/control/{issue.pk}/")

    reporter_body = (
        f"Hello {issue.reporter_name},\n\n"
        f"Thank you. Your report is {issue.reference}. "
        "Control Tower has it now.\n\n"
        f"Title: {issue.title}\n"
        f"Severity: {issue.get_severity_display()}\n"
        f"Reply target: {hours} hour(s)\n\n"
        "We will notify you here and in the app when support replies.\n\n"
        f"Your reports: {_public_url('/issues/mine/')}"
    )
    _send(
        f"Your report {issue.reference} is with support",
        reporter_body,
        [issue.reporter.email],
    )

    admin_body = (
        "A school reported a new issue.\n\n"
        f"Title: {issue.title}\n\n"
        f"{_details(issue, tracker_link)}"
    )
    _send(
        f"[{issue.get_severity_display()}] New issue {issue.reference} — "
        f"{issue.school.name}",
        admin_body,
        admin_emails(),
    )


def send_overdue_reminder(issue):
    """Tell the admins that the first reply is past its target."""
    hours = response_target_hours(issue.severity)
    tracker_link = _public_url(f"/issues/control/{issue.pk}/")
    body = (
        f"The reply target for {issue.reference} has passed.\n\n"
        f"Target: {hours} hour(s), severity {issue.get_severity_display()}.\n"
        f"No reply has been sent yet.\n\n"
        f"{_details(issue, tracker_link)}"
    )
    return _send(
        f"Reply overdue: {issue.reference} — {issue.school.name}",
        body,
        admin_emails(),
    )
