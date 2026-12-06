"""Async work dispatch for billing — no Celery required.

This project runs without Celery/Celery Beat (see docs). The "queue" here is
the proven modules/email outbox: confirmation mails are rendered and enqueued
into ``EmailLog``+``EmailOutbox`` and flushed by the existing
``process_email_outbox`` management command (cron beat), so a payment webhook
never blocks on SMTP.

Periodic jobs (renewal reminders, dunning, retries, scheduled downgrades) are
Django management commands meant for a scheduler:

    uv run python manage.py process_email_outbox      # every minute
    uv run python manage.py billing_periodic           # every hour (reminders,
                                                       #  retries, downgrades)
"""
import logging

from django.db import transaction

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Payment-time dispatch (called at the end of PlanActivator.activate)
# --------------------------------------------------------------------------
def queue_confirmation_emails(activation_log_id):
    """Render + enqueue the school confirmation and Control Tower alert.

    ``on_commit`` guarantees the activation rows are visible before the task
    runs, and the enqueue itself never raises into the payment path.
    """
    try:
        _enqueue_confirmation(activation_log_id)
    except Exception:  # noqa: BLE001 — email problems must not break payments
        logger.exception("Confirmation email enqueue failed for activation %s",
                         activation_log_id)


def _enqueue_confirmation(activation_log_id):
    from .models import PlanActivationLog
    from .services.emails import render_confirmation_email, render_control_tower_email

    log = PlanActivationLog.objects.select_related(
        "school", "group", "plan", "invoice", "payment_attempt").get(
            pk=activation_log_id)

    # School admin confirmation (with PDF invoice attachment)
    school_payload = render_confirmation_email(log)
    if school_payload:
        from .services.emails import enqueue_with_attachment
        enqueue_with_attachment(school_payload)

    # Control Tower notification (plain copy, no attachment)
    ct_payload = render_control_tower_email(log)
    if ct_payload:
        from modules.email.services import enqueue_email
        enqueue_email(**ct_payload)


# --------------------------------------------------------------------------
# Unmatched-payment alert (PlanDetector layer 3)
# --------------------------------------------------------------------------
def queue_control_tower_unmatched_email(pending_id):
    try:
        transaction.on_commit(lambda: _enqueue_unmatched(pending_id))
    except Exception:  # noqa: BLE001
        logger.exception("Unmatched-payment alert enqueue failed (%s)", pending_id)


def _enqueue_unmatched(pending_id):
    from .models import PendingActivation
    from .services.emails import render_unmatched_email

    row = PendingActivation.objects.get(pk=pending_id)
    payload = render_unmatched_email(row)
    if payload:
        from modules.email.services import enqueue_email
        enqueue_email(**payload)


# --------------------------------------------------------------------------
# Dunning — failed payment notification after the retry ladder is exhausted
# --------------------------------------------------------------------------
def queue_payment_issue_email(attempt_id):
    try:
        transaction.on_commit(lambda: _enqueue_issue(attempt_id))
    except Exception:  # noqa: BLE001
        logger.exception("Payment-issue email enqueue failed (%s)", attempt_id)


def _enqueue_issue(attempt_id):
    from .models import PaymentAttempt
    from .services.emails import render_payment_issue_email

    attempt = PaymentAttempt.objects.select_related("school", "invoice").get(pk=attempt_id)
    payload = render_payment_issue_email(attempt)
    if payload:
        from modules.email.services import enqueue_email
        enqueue_email(**payload)
