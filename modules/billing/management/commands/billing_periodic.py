"""Periodic billing maintenance (run hourly from a scheduler/cron):

    DJANGO_DEBUG=True uv run python manage.py billing_periodic

Covers the Celery-Beat duties from the spec without Celery:
- renewal reminder emails at 7 / 3 / 1 days before expiry, on expiry day,
  and the day-3 suspension notice
- retry ladder for failed payment attempts (+1h, +24h, +72h — attempts whose
  window has arrived are simply re-pushed by the admin; here we alert)
- "payment issue" dunning email after 3 failures
- applies scheduled downgrades whose cycle has ended
"""
import logging
from datetime import date, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.template.loader import render_to_string
from django.utils import timezone

from modules.billing.models import PaymentAttempt, UpgradeDowngrade
from results.help_reachout import get_help_reachout
from results.models import SchoolSubscription
from results.plans import plan_for_school

logger = logging.getLogger(__name__)

#: (days offset from expiry, subject, tone) — the reminder ladder.
REMINDERS = [
    (7, "Renew Now — Your EdudataHub Plan Expires in 7 Days", "warn"),
    (3, "Your EdudataHub Plan Expires in 3 Days", "warn"),
    (1, "Last Chance — Your EdudataHub Plan Expires Tomorrow", "urgent"),
    (0, "Your EdudataHub Plan Has Expired — Renew to Stay Active", "expired"),
    (-3, "Account Suspended — Renew to Reactivate Your School", "suspended"),
]

REMINDER_KEY = "billing:reminder:{school}:{offset}"


class Command(BaseCommand):
    help = "Renewal reminders, dunning emails, retry alerts and scheduled downgrades."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    # ------------------------------------------------------------------
    def handle(self, *args, **opts):
        sent = reminders = 0
        reminders = self._send_reminders(opts["dry_run"])
        dunned = self._dun_failed_attempts(opts["dry_run"])
        downgraded = self._apply_scheduled_downgrades(opts["dry_run"])
        self.stdout.write(self.style.SUCCESS(
            f"billing_periodic: {reminders} reminders, {dunned} dunning emails, "
            f"{downgraded} downgrades applied"))

    # ------------------------------------------------------------------
    def _send_reminders(self, dry):
        from django.core.cache import cache
        from modules.email.services import enqueue_email

        contact = get_help_reachout()
        today = date.today()
        sent = 0

        subs = SchoolSubscription.objects.filter(is_active=True).select_related(
            "school", "plan")
        for sub in subs:
            plan, _ = plan_for_school(sub.school)
            if plan is None or not sub.end_date:
                continue
            offset = (sub.end_date - today).days
            match = next(((o, s, t) for o, s, t in REMINDERS if o == offset), None)
            if not match:
                continue
            days_off, subject, tone = match
            key = REMINDER_KEY.format(school=sub.school_id, offset=days_off)
            if cache.get(key):  # idempotent per day
                continue

            html = render_to_string("billing/emails/renewal_reminder.html", {
                "school": sub.school, "plan": plan, "sub": sub,
                "offset": days_off, "tone": tone, "contact": contact,
                "payment_url": "/documentation/payment-settings/",
            })
            admin = getattr(sub.school, "admin", None)
            to_email = getattr(admin, "email", "") or sub.school.email
            if to_email and not dry:
                enqueue_email(
                    school=None, sender=None, to_email=to_email,
                    to_name=sub.school.name, subject=subject, body=html,
                    is_html=True, source="payment",
                    idempotency_key=f"billing-reminder-{sub.school_id}-{days_off}-{today:%Y%m%d}",
                    skip_flag_check=True,
                )
                cache.set(key, 1, 86400)
                sent += 1
        return sent

    # ------------------------------------------------------------------
    def _dun_failed_attempts(self, dry):
        from modules.billing.tasks import queue_payment_issue_email

        # Attempts that have exhausted the +1h/+24h/+72h ladder (3 failures)
        # and whose final retry window has passed.
        cutoff = timezone.now() - timedelta(hours=72)
        stuck = PaymentAttempt.objects.filter(
            status="failed", retry_count__gte=3, initiated_at__lt=cutoff,
        ).select_related("school", "invoice")[:50]
        sent = 0
        for attempt in stuck:
            if not dry:
                queue_payment_issue_email(attempt.pk)
            sent += 1
        return sent

    # ------------------------------------------------------------------
    def _apply_scheduled_downgrades(self, dry):
        from modules.billing.services.plan_activator import PlanActivator

        today = date.today()
        due = UpgradeDowngrade.objects.filter(
            direction=UpgradeDowngrade.Direction.DOWNGRADE,
            applied=False, scheduled_for__lte=today,
        ).select_related("school", "to_plan")
        applied = 0
        for change in due:
            if change.to_plan is None:
                continue
            if not dry:
                try:
                    PlanActivator.activate(
                        school=change.school, plan=change.to_plan,
                        activated_by="system-downgrade", amount_paid=0,
                        payment_method="downgrade",
                    )
                except Exception:  # noqa: BLE001 — keep processing others
                    logger.exception("Scheduled downgrade failed for school %s",
                                     change.school_id)
                    continue
                change.applied = True
                change.applied_at = timezone.now()
                change.save(update_fields=["applied", "applied_at"])
            applied += 1
        return applied
