"""Session reminders for the Tuition Room (Phase 1, feature #3).

Generates in-app reminders 24 hours and 1 hour before each tuition session
for every enrolled student, delivered to the student's portal account and to
every linked parent account. Every notification is written to the unified
``TuitionNotification`` log with a ``dedup_key`` so repeated runs never
double-send (the 24h/1h windows overlap between runs).

Idempotent — safe to run every few minutes from cron:

    python manage.py send_tuition_reminders            # live
    python manage.py send_tuition_reminders --dry-run  # preview only

Email/SMS channels are deferred (per Phase 1 scope): rows are still logged
with channel=in_app; when the email/SMS adapters land they can consume the
queued rows without changing this command.
"""
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from results.models import (
    TR_SESSION_TIME_DATA,
    TuitionNotification,
    TuitionRoomSession,
    TuitionStudentUserLink,
)

LEADS = {
    "24h": 24,
    "1h": 1,
}


def reminder_dedup_key(session, student_pk, lead_label, recipient_pk):
    """Stable dedup key for a session reminder notification.

    Format:
        tuition-reminder:<lead>:<session pk>:<student pk>:<recipient pk>:<date>

    ``TuitionNotification.dedup_key`` carries a partial UNIQUE constraint, so
    the key must be unique per *row*. Including the recipient pk means the
    student's portal notification and each parent's copy coexist instead of
    colliding, while a re-run inside the window still cannot double-send.
    """
    return (
        f"tuition-reminder:{lead_label}:{session.pk}:{student_pk}:"
        f"{recipient_pk}:{session.date.isoformat()}"
    )


def session_start_dt(session):
    """Aware datetime of the session's start (date + type start time)."""
    data = TR_SESSION_TIME_DATA.get(session.session_type)
    if not data:
        return None
    t = datetime.strptime(data[0], "%H:%M").time()
    start = datetime.combine(session.date, t)
    return timezone.make_aware(start, timezone.get_current_timezone())


def reminder_window(session, lead_hours):
    """Half-open window [T-lead, T-lead+1h) in which the reminder should fire.

    Returns None when the session type has no time data.
    """
    start = session_start_dt(session)
    if start is None:
        return None
    fire_at = start - timedelta(hours=lead_hours)
    return fire_at, fire_at + timedelta(hours=1)


def _recipients_for(student, school):
    """The student's portal user plus every linked parent (may be empty)."""
    users = []
    links = TuitionStudentUserLink.objects.filter(
        tuition_student=student, tuition_student__school=school
    ).select_related("student_user", "parent")
    seen = set()
    for link in links:
        for user in (link.student_user, link.parent):
            if user is not None and user.pk not in seen:
                seen.add(user.pk)
                users.append(user)
    return users


def _notification_exists(dedup_key, recipient):
    return TuitionNotification.objects.filter(
        dedup_key=dedup_key, recipient=recipient
    ).exists()


def _create_notification(school, user, session, student, lead_label, now):
    title = f"Session reminder ({lead_label})"
    body = (
        f"{student.name} has a {session.get_session_type_display().lower()} "
        f"session on {session.date.strftime('%a %d %b')} "
        f"({session.time_range})"
        + (f" for {session.subject.name}" if session.subject else "")
        + (f" with {session.teacher.name}" if session.teacher else "")
        + "."
    )
    return TuitionNotification.objects.create(
        school=school,
        recipient=user,
        recipient_type=(
            "student" if getattr(user, "role", "") == "student" else "parent"
        ),
        channel="in_app",
        ntype="reminder",
        title=title,
        body=body,
        status="sent",
        sent_at=now,
        dedup_key=reminder_dedup_key(
            session, student.pk, lead_label, user.pk
        ),
    )


def generate_reminders(now=None, dry_run=False):
    """Create due reminder notifications. Returns a summary dict.

    ``now`` is injectable so tests can pin the clock.
    """
    now = now or timezone.localtime()
    today = now.date()
    summary = {
        "created": 0,
        "skipped_existing": 0,
        "no_recipients": 0,
        "blocked_entitlement": 0,
        "leads": {},
    }

    # Candidate sessions: those starting today or tomorrow (covers both leads;
    # a 24h reminder fires on the day before the session, a 1h reminder on the
    # session day itself).
    candidates = (
        TuitionRoomSession.objects.filter(date__in=[today, today + timedelta(days=1)])
        .select_related("school", "subject", "teacher")
        .prefetch_related("enrolled_students")
    )

    # Entitlement gate: background jobs follow the same policy as the pages —
    # a suspended/expired tuition entitlement stops reminders immediately.
    from results.tuition_auth import entitlement_for as _entitlement_for

    _allowed_cache = {}

    for session in candidates:
        if session.school_id not in _allowed_cache:
            _allowed_cache[session.school_id] = (
                _entitlement_for(session.school)["allowed"])
        if not _allowed_cache[session.school_id]:
            summary["blocked_entitlement"] += 1
            continue
        start = session_start_dt(session)
        if start is None:
            continue
        for lead_label, lead_hours in LEADS.items():
            window = reminder_window(session, lead_hours)
            if not (window[0] <= now < window[1]):
                continue
            for student in session.enrolled_students.all():
                recipients = _recipients_for(student, session.school)
                if not recipients:
                    summary["no_recipients"] += 1
                    continue
                for user in recipients:
                    # Key is per-recipient (unique constraint is per-row), so
                    # it must be computed inside this loop.
                    dedup_key = reminder_dedup_key(
                        session, student.pk, lead_label, user.pk
                    )
                    if _notification_exists(dedup_key, user):
                        summary["skipped_existing"] += 1
                        continue
                    summary["created"] += 1
                    summary["leads"][lead_label] = summary["leads"].get(lead_label, 0) + 1
                    if not dry_run:
                        _create_notification(
                            session.school, user, session, student, lead_label, now
                        )
    return summary


class Command(BaseCommand):
    help = "Send 24h/1h session reminders for the Tuition Room (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would be sent without writing anything.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        summary = generate_reminders(dry_run=dry_run)
        mode = "DRY-RUN would create" if dry_run else "Created"
        self.stdout.write(self.style.SUCCESS(
            f"{mode} {summary['created']} reminder notification(s) "
            f"(leads: {summary['leads'] or 'none due'}); "
            f"{summary['skipped_existing']} already sent; "
            f"{summary['no_recipients']} student(s) without portal/parent links."
        ))
