"""Email + PDF composition for billing events.

All sends flow through the existing modules/email outbox (Resend-backed) with
idempotency keys, so retries never double-send. Emails render with inline CSS
only (email-client safe) and pull support contact details from the Control
Tower's ``HelpReachoutSettings``.
"""
import base64
import io
import logging

logger = logging.getLogger(__name__)

PLATFORM_SENDER = "billing@edudatahub.com"  # from-address label shown to schools

ACCENT = "#4338ca"


def _contact():
    """Support directory from Control Tower settings (never raises)."""
    try:
        from results.help_reachout import get_help_reachout
        return get_help_reachout()
    except Exception:  # noqa: BLE001
        logger.exception("HelpReachoutSettings unavailable; using fallbacks")
        return None


def _c(obj, field, default=""):
    value = getattr(obj, field, "") if obj else ""
    return value or default


# --------------------------------------------------------------------------
# PDF invoice (xhtml2pdf — already used by the report-cards pipeline)
# --------------------------------------------------------------------------
def _method_label(value, default="M-Pesa"):
    """Human label for a raw payment_method code (no _display on the log)."""
    labels = dict(
        mpesa_stk="M-Pesa STK", mpesa_c2b="M-Pesa Paybill",
        kcb_stk="KCB Buni STK", bank_transfer="Bank Transfer", stripe="Stripe",
    )
    return labels.get(value, value or default)


def render_invoice_pdf(activation_log):
    """Branded one-page PDF invoice; returns (filename, bytes) or None."""
    from django.template.loader import render_to_string
    from xhtml2pdf import pisa

    contact = _contact()
    school = activation_log.school
    plan = activation_log.plan
    invoice = activation_log.invoice
    attempt = activation_log.payment_attempt

    html = render_to_string("billing/invoice_pdf.html", {
        "log": activation_log,
        "school": school,
        "group": activation_log.group,
        "plan": plan,
        "invoice": invoice,
        "attempt": attempt,
        "contact": contact,
        "amount": activation_log.amount_paid,
        "method": _method_label(activation_log.payment_method),
        "transaction_id": (attempt.provider_reference if attempt
                           else (invoice.invoice_number if invoice else "")),
    })
    buffer = io.BytesIO()
    result = pisa.CreatePDF(io.StringIO(html), dest=buffer)
    if result.err:
        logger.error("Invoice PDF generation failed for activation %s",
                     activation_log.pk)
        return None
    filename = (invoice.invoice_number if invoice
                else f"receipt-{str(activation_log.pk)[:8]}") + ".pdf"
    return filename, buffer.getvalue()


# --------------------------------------------------------------------------
# School confirmation email
# --------------------------------------------------------------------------
def render_confirmation_email(log):
    """Payload dict for modules.email.services.enqueue_email, or None."""
    from django.conf import settings
    from django.template.loader import render_to_string

    group = log.group
    if log.school_id is None and group is not None:
        # A group payment confirms to the group, not to one campus.
        director = getattr(group, "director", None)
        admin = director
        to_email = getattr(director, "email", "") or _c(group, "email")
        recipient_name = (
            getattr(director, "get_full_name", lambda: "")() or group.name)
    else:
        admin = getattr(log.school, "admin", None)
        to_email = getattr(admin, "email", "") or _c(log.school, "email")
        recipient_name = (
            getattr(admin, "get_full_name", lambda: "")() or log.school.name)
    if not to_email:
        logger.info("No billing email for %s — confirmation skipped",
                    log.billing_name)
        return None

    contact = _contact()
    days_left = ""
    if log.new_expiry:
        from django.utils import timezone
        days_left = max(0, (log.new_expiry - timezone.now()).days)

    html = render_to_string("billing/emails/payment_confirmation.html", {
        "school": log.school, "group": group, "plan": log.plan, "log": log,
        "invoice": log.invoice, "attempt": log.payment_attempt,
        "contact": contact, "days_left": days_left,
        "method_label": _method_label(log.payment_method),
        "dashboard_url": getattr(settings, "PLATFORM_DASHBOARD_URL", "/dashboard/"),
    })

    attachments = []
    pdf = render_invoice_pdf(log)
    if pdf:
        from django.core.files.base import ContentFile
        cf = ContentFile(pdf[1])
        cf.name = pdf[0]
        attachments = [cf]

    return {
        "school": None,  # platform-level send; flag check skipped
        "sender": None,
        "to_email": to_email,
        "to_name": recipient_name,
        "subject": (f"Payment Confirmed — {log.billing_name}: "
                    f"{log.plan.name} is Now Active"),
        "body": html,
        "is_html": True,
        "source": "payment",
        "idempotency_key": f"billing-confirm-{log.pk}",
        "related_object_id": str(log.pk),
        "attachments": attachments,
        "skip_flag_check": True,
    }


def enqueue_with_attachment(payload):
    """enqueue_email + attachment files (the outbox keeps EmailAttachment rows)."""
    from modules.email.services import enqueue_email

    attachments = payload.pop("attachments", [])
    log, _created = enqueue_email(**payload)
    if log and attachments:
        from django.core.files.base import ContentFile
        for cf in attachments:
            cf.open()
            cf.seek(0)
            data = cf.read()
            cf.close()
            log.attachments.create(file=ContentFile(data, name=cf.name),
                                   filename=cf.name)
    return log


# --------------------------------------------------------------------------
# Control Tower alert (new payment)
# --------------------------------------------------------------------------
def render_control_tower_email(log):
    from django.conf import settings
    from django.template.loader import render_to_string

    contact = _contact()
    ct_email = _c(contact, "company_email") or getattr(
        settings, "CONTROL_TOWER_EMAIL", "")
    if not ct_email:
        return None

    html = render_to_string("billing/emails/control_tower_alert.html", {
        "log": log, "contact": contact,
        "method_label": _method_label(log.payment_method),
        "finance_url": "/finance/",
    })
    return {
        "school": None, "sender": None,
        "to_email": ct_email,
        "to_name": "EdudataHub Control Tower",
        "subject": (f"New payment received from {log.billing_name} for "
                    f"{log.plan.name} — KES {log.amount_paid}"),
        "body": html, "is_html": True, "source": "payment",
        "idempotency_key": f"billing-ct-alert-{log.pk}",
        "related_object_id": str(log.pk),
        "skip_flag_check": True,
    }


# --------------------------------------------------------------------------
# Unmatched payment (PlanDetector layer 3)
# --------------------------------------------------------------------------
def render_unmatched_email(row):
    from django.template.loader import render_to_string

    contact = _contact()
    ct_email = _c(contact, "company_email")
    if not ct_email:
        return None
    html = render_to_string("billing/emails/unmatched_payment.html", {
        "row": row, "contact": contact,
        "queue_url": "/billing/pending-activations/",
    })
    return {
        "school": None, "sender": None, "to_email": ct_email,
        "to_name": "EdudataHub Control Tower",
        "subject": f"Unmatched payment — {row.provider or 'unknown'} "
                   f"KES {row.amount or '?'} needs review",
        "body": html, "is_html": True, "source": "payment",
        "idempotency_key": f"billing-unmatched-{row.pk}",
        "related_object_id": str(row.pk), "skip_flag_check": True,
    }


# --------------------------------------------------------------------------
# Dunning — payment issue after retries exhausted
# --------------------------------------------------------------------------
def render_payment_issue_email(attempt):
    from django.template.loader import render_to_string

    admin = getattr(attempt.school, "admin", None)
    to_email = getattr(admin, "email", "") or _c(attempt.school, "email")
    if not to_email:
        return None
    contact = _contact()
    html = render_to_string("billing/emails/payment_issue.html", {
        "attempt": attempt, "contact": contact,
        "payment_url": "/documentation/payment-settings/",
    })
    return {
        "school": None, "sender": None, "to_email": to_email,
        "to_name": attempt.school.name,
        "subject": "Payment Issue — Action Needed on Your Subscription",
        "body": html, "is_html": True, "source": "payment",
        "idempotency_key": f"billing-issue-{attempt.pk}-{attempt.retry_count}",
        "related_object_id": str(attempt.pk), "skip_flag_check": True,
    }
