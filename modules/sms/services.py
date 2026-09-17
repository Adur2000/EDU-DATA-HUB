"""SMS business logic.

All sends go through the outbox queue; nothing blocks requests on the
provider. Recipient resolution is tenant-scoped and phone-deduplicated.
Failures are logged and never break chat or payment workflows.
"""
import logging

from django.db import transaction
from django.utils import timezone

from results.models import SchoolClass, StaffRecord, Student, User

from .models import SmsLog, SmsOutbox, SmsSettings
from .providers import SmsProviderError, send_sms as provider_send

logger = logging.getLogger(__name__)

PAYMENT_TEMPLATE_DEFAULT = (
    "Dear {parent_name}, we have received KES {amount_paid} for {student_name} "
    "on {payment_date}. Balance: KES {balance}. Thank you. - {school_name}"
)


def normalize_phone(raw):
    """Normalise Kenyan numbers to 2547XXXXXXXX / 2541XXXXXXXX; '' if invalid."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if digits.startswith("0"):
        digits = "254" + digits[1:]
    elif digits.startswith("7") or digits.startswith("1"):
        digits = "254" + digits
    if digits.startswith("254") and len(digits) == 12:
        return digits
    return ""


def _settings_active():
    row = SmsSettings.get_solo()
    return row if (row.is_active and row.is_configured) else None


# ---------------------------------------------------------------------------
# Recipient resolution (tenant-scoped)
# ---------------------------------------------------------------------------

def recipients_for_students(students):
    """parent phone for each student, deduplicated by phone number."""
    pairs = {}
    for student in students:
        phone = normalize_phone(student.parent_phone)
        if phone and phone not in pairs:
            pairs[phone] = student
    return [(phone, student) for phone, student in pairs.items()]


def recipients_for_staff(school):
    """Staff & teachers via StaffRecord.phone (covers teachers too)."""
    pairs = {}
    for record in StaffRecord.objects.filter(
        school=school, phone__isnull=False,
    ).exclude(phone=""):
        phone = normalize_phone(record.phone)
        if phone and phone not in pairs:
            pairs[phone] = record
    return [(phone, record) for phone, record in pairs.items()]


def recipients_for_admins(school=None):
    """School admin personal phones for Control Tower broadcasts."""
    pairs = {}
    admins = User.objects.filter(role="admin", is_active=True)
    if school:
        admins = admins.filter(school=school)
    for admin in admins.select_related("school"):
        phone = normalize_phone(getattr(admin, "phone", "") or "")
        if not phone:
            profile = getattr(admin, "userprofile", None)
            phone = normalize_phone(getattr(profile, "phone", "") or "")
        if phone and phone not in pairs:
            pairs[phone] = admin
    return [(phone, admin) for phone, admin in pairs.items()]


# ---------------------------------------------------------------------------
# Queued sending
# ---------------------------------------------------------------------------

@transaction.atomic
def enqueue_sms(*, school, sender, phone, recipient_name, message, source,
                students=None):
    """Create the log row (queued) + outbox entry atomically."""
    sms_log = SmsLog.objects.create(
        school=school, sender=sender, recipient_name=recipient_name or "",
        phone=phone, message=message, source=source, status="queued",
    )
    if students:
        sms_log.students.set(students)
    SmsOutbox.objects.create(log=sms_log)
    return sms_log


def enqueue_bulk(*, school, sender, recipients, message, source):
    """Enqueue one SMS per unique phone. Returns count queued."""
    count = 0
    for phone, owner in recipients:
        name = getattr(owner, "name", None) or getattr(
            owner, "full_name", None
        ) or getattr(owner, "get_full_name", lambda: "")() or ""
        enqueue_sms(
            school=school, sender=sender, phone=phone, recipient_name=name,
            message=message, source=source,
            students=[owner] if owner.__class__.__name__ == "Student" else None,
        )
        count += 1
    return count


def process_outbox(limit=100):
    """Drain the outbox. Safe to call from a cron/management command/celery
    worker. Returns (sent, failed) counts. Errors never propagate."""
    settings_row = _settings_active()
    if not settings_row:
        logger.info("SMS outbox skipped: provider not configured/active.")
        return (0, 0)
    sent = failed = 0
    entries = SmsOutbox.objects.select_related("log").order_by("pk")[:limit]
    for entry in entries:
        sms_log = entry.log
        try:
            message_id = provider_send(settings_row, sms_log.phone, sms_log.message)
            sms_log.status = "sent"
            sms_log.provider_message_id = message_id
            sms_log.sent_at = timezone.now()
            sms_log.save(update_fields=["status", "provider_message_id", "sent_at"])
            sent += 1
        except SmsProviderError as exc:
            sms_log.status = "failed"
            sms_log.error_message = str(exc)[:255]
            sms_log.save(update_fields=["status", "error_message"])
            failed += 1
            logger.warning("SMS to %s failed: %s", sms_log.phone, exc)
        except Exception:
            sms_log.status = "failed"
            sms_log.error_message = "Unexpected provider error"
            sms_log.save(update_fields=["status", "error_message"])
            failed += 1
            logger.exception("Unexpected SMS failure for %s", sms_log.phone)
        entry.delete()
    return (sent, failed)


# ---------------------------------------------------------------------------
# Payment confirmations (bursar/finance)
# ---------------------------------------------------------------------------

def payment_confirmation_context(fee):
    """Build template placeholders from a results.Fee payment row."""
    student = fee.student
    invoice = fee.invoice
    balance = None
    if invoice is not None:
        balance = invoice.balance
    school = fee.school or getattr(student, "school", None)
    return {
        "student_name": student.name if student else "",
        "parent_name": getattr(student, "parent_name", "") or "Parent",
        "amount_paid": f"{fee.amount:,.2f}",
        "balance": f"{balance:,.2f}" if balance is not None else "0.00",
        "payment_date": timezone.localtime(fee.date_paid).strftime("%d %b %Y"),
        "school_name": school.name if school else "",
        "receipt_no": fee.transaction_code or "",
    }


def render_payment_sms(context, template=None):
    text = template or PAYMENT_TEMPLATE_DEFAULT
    try:
        return text.format(**context)
    except (KeyError, IndexError):
        # Unknown placeholder in a custom template: fall back to defaults.
        return PAYMENT_TEMPLATE_DEFAULT.format(**context)


def queue_payment_confirmation(fee, sender=None, source="payment_confirmation"):
    """Automated trigger: queue a confirmation SMS for a confirmed payment.
    Never raises - finance workflows must keep working when SMS is down."""
    try:
        settings_row = _settings_active()
        phone = normalize_phone(getattr(fee.student, "parent_phone", ""))
        if not settings_row or not phone:
            return None
        context = payment_confirmation_context(fee)
        return enqueue_sms(
            school=fee.school, sender=sender, phone=phone,
            recipient_name=context["parent_name"],
            message=render_payment_sms(context),
            source=source, students=[fee.student],
        )
    except Exception:
        logger.exception("queue_payment_confirmation failed for fee %s", fee.pk)
        return None
