"""Email business logic.

All sends go through EmailLog + EmailOutbox; nothing blocks requests on the
provider. Recipient resolution is tenant-scoped and email-deduplicated.
Failures are logged and never break chat, SMS, or payment workflows.
Retry policy: 3 attempts with exponential backoff (via the outbox).
"""
import logging
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from results.models import SchoolClass, StaffRecord, Student, User

from .models import (
    EmailLog, EmailOutbox, EmailSettings, EmailSuppression, EmailUnsubscribe,
    EmailUsage, SchoolEmailSettings,
)
from .providers import EmailProviderError, send_email

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
BACKOFF_SECONDS = [60, 300, 900]  # exponential-ish backoff between attempts

PAYMENT_TEMPLATE_DEFAULT = (
    "Dear {parent_name},\n\n"
    "We confirm receipt of KES {amount_paid} for {student_name} on {payment_date}.\n"
    "Balance: KES {balance}. Receipt No: {receipt_no}.\n\n"
    "Thank you.\n{school_name}"
)


# ---------------------------------------------------------------------------
# Feature flags
# ---------------------------------------------------------------------------

def email_enabled_for(school=None):
    """Global flag AND (per-school flag when a school is given)."""
    settings_row = EmailSettings.get_solo()
    if not settings_row.is_active:
        return False
    if school is not None:
        return SchoolEmailSettings.for_school(school).email_enabled
    return True


# ---------------------------------------------------------------------------
# Recipient resolution (tenant-scoped, deduplicated)
# ---------------------------------------------------------------------------

def _valid_email(raw):
    raw = (raw or "").strip().lower()
    if "@" in raw and "." in raw.split("@")[-1] and " " not in raw:
        return raw
    return ""


def _not_suppressed(email):
    return not EmailSuppression.objects.filter(email=email).exists()


def _not_unsubscribed(email, school, source_kind="marketing"):
    """Transactional payment receipts ignore marketing unsubscribes."""
    if source_kind in ("payment", "transactional"):
        return True
    return not EmailUnsubscribe.objects.filter(email=email, school=school).exists()


def parent_emails_for_students(students):
    """Collect deduplicated parent emails for a student queryset.

    Returns list of (email, display_name, [student names]).
    """
    found = {}
    for s in students:
        for field in ("father_email", "mother_email"):
            email = _valid_email(getattr(s, field, "") or "")
            if not email:
                continue
            name = (s.parent_name or "").strip() or f"Parent of {s.name}"
            if email in found:
                if s.name not in found[email]["students"]:
                    found[email]["students"].append(s.name)
            else:
                found[email] = {"name": name, "students": [s.name]}
    return [(email, info["name"], info["students"]) for email, info in found.items()]


def staff_emails(school, role=None, teacher=None):
    """Deduplicated staff/teacher emails for a school."""
    qs = StaffRecord.objects.filter(school=school).exclude(email__isnull=True).exclude(email="")
    if role:
        qs = qs.filter(role=role)
    if teacher:
        qs = qs.filter(teacher=teacher)
    found = {}
    for rec in qs:
        email = _valid_email(rec.email)
        if email and email not in found:
            found[email] = (email, rec.name, [])
    return list(found.values())


def admin_emails_for_school(school):
    """School admins (for Control Tower messaging)."""
    found = {}
    for u in User.objects.filter(school=school, role="admin"):
        email = _valid_email(u.email)
        if email and email not in found:
            found[email] = (email, u.get_full_name() or u.username, [])
    return list(found.values())


def recipients_preview(school, audience, audience_id=None):
    """Deduplication preview: 'X students, Y unique emails'."""
    if audience == "students_all":
        students = Student.objects.filter(school=school)
    elif audience == "students_class":
        students = Student.objects.filter(school=school, student_class_id=audience_id)
    elif audience == "students_selected":
        ids = [int(i) for i in (audience_id or "").split(",") if i.isdigit()]
        students = Student.objects.filter(school=school, id__in=ids)
    elif audience == "staff":
        return {
            "recipients": staff_emails(school, role=audience_id or None),
            "students_count": 0,
        }
    elif audience == "admins":
        return {"recipients": admin_emails_for_school(school), "students_count": 0}
    else:
        return {"recipients": [], "students_count": 0}

    recipients = [
        r for r in parent_emails_for_students(students)
        if _not_suppressed(r[0])
    ]
    return {"recipients": recipients, "students_count": students.count()}


# ---------------------------------------------------------------------------
# Core send pipeline
# ---------------------------------------------------------------------------

def _effective_settings(school):
    """Merge per-school branding/credentials over platform defaults."""
    platform = EmailSettings.get_solo()
    school_settings = SchoolEmailSettings.for_school(school) if school else None

    if school_settings and school_settings.use_own_credentials and school_settings.is_configured:
        return school_settings, {
            "from_name": school_settings.from_name or platform.default_from_name,
            "from_email": school_settings.from_email or platform.default_from_email,
            "reply_to": school_settings.reply_to or platform.reply_to,
        }
    return platform, {
        "from_name": (
            school_settings.from_name if school_settings and school_settings.from_name
            else platform.default_from_name
        ),
        "from_email": platform.default_from_email,
        "reply_to": platform.reply_to,
    }


def enqueue_email(*, school, sender, to_email, to_name="", subject, body,
                  is_html=False, source="compose", idempotency_key=None,
                  related_object_id="", attachments=None, scheduled_for=None,
                  skip_flag_check=False):
    """Create an EmailLog (+outbox entry when scheduled/queued).

    Returns (log, created). Idempotent on idempotency_key.
    """
    to_email = _valid_email(to_email)
    if not to_email:
        return None, False
    if not _not_suppressed(to_email):
        logger.info("Email to %s suppressed", to_email)
        return None, False
    if not skip_flag_check and not email_enabled_for(school):
        return None, False

    if not idempotency_key:
        idempotency_key = f"email-{uuid.uuid4().hex}"

    try:
        with transaction.atomic():
            log = EmailLog.objects.create(
                idempotency_key=idempotency_key, school=school, sender=sender,
                to_email=to_email, to_name=to_name or "", subject=subject[:255],
                body=body, is_html=is_html, source=source,
                related_object_id=str(related_object_id or ""),
            )
            for f in attachments or []:
                log.attachments.create(file=f, filename=f.name)
            if scheduled_for:
                EmailOutbox.objects.create(email_log=log, scheduled_for=scheduled_for)
        return log, True
    except Exception:
        # Unique-key collision → duplicate send attempt; treat as already done.
        logger.info("Duplicate email suppressed (idempotency_key=%s)", idempotency_key)
        return EmailLog.objects.filter(idempotency_key=idempotency_key).first(), False


def process_outbox(limit=50):
    """Send queued emails. Each attempt is atomic and failure-safe.

    Retry policy: 3 attempts, exponential backoff. Provider failures mark the
    log failed and are logged — never raised.
    """
    now = timezone.now()
    ready = (
        EmailOutbox.objects.filter(scheduled_for__lte=now, claimed_at__isnull=True)
        | EmailOutbox.objects.filter(scheduled_for__isnull=True, claimed_at__isnull=True)
    )
    entries = list(ready.select_related("email_log")[:limit])
    sent = failed = 0

    for entry in entries:
        log = entry.email_log
        if log.status not in ("queued", "failed"):
            entry.claimed_at = now
            entry.save(update_fields=["claimed_at"])
            continue

        settings_obj, branding = _effective_settings(log.school)
        if not settings_obj.is_active:
            logger.info("Email outbox skipped: provider not configured/active.")
            break

        try:
            provider_id = send_email(settings_obj.provider, settings_obj, log)
            log.status = "sent"
            log.provider = provider_id[:30]
            log.error = ""
            log.sent_at = timezone.now()
            log.save(update_fields=["status", "provider", "error", "sent_at"])
            _track_usage(log)
            entry.claimed_at = now
            entry.save(update_fields=["claimed_at"])
            sent += 1
        except EmailProviderError as exc:
            log.attempts += 1
            log.error = str(exc)[:2000]
            if log.attempts >= MAX_ATTEMPTS:
                log.status = "failed"
                entry.claimed_at = now
            else:
                delay = BACKOFF_SECONDS[min(log.attempts - 1, len(BACKOFF_SECONDS) - 1)]
                entry.scheduled_for = now + timedelta(seconds=delay)
                entry.claimed_at = None
            log.save(update_fields=["attempts", "error", "status"])
            if log.attempts < MAX_ATTEMPTS:
                entry.save(update_fields=["scheduled_for", "claimed_at"])
            else:
                entry.save(update_fields=["claimed_at"])
            failed += 1
            logger.warning("Email to %s failed (attempt %s): %s", log.to_email, log.attempts, exc)
        except Exception:
            logger.exception("Unexpected email outbox error for log %s", log.pk)
            failed += 1

    return sent, failed


def send_inline(log):
    """Immediate send (small batches / test sends). Failure-safe."""
    settings_obj, branding = _effective_settings(log.school)
    if not settings_obj.is_active:
        return False
    try:
        provider_id = send_email(settings_obj.provider, settings_obj, log)
        log.status = "sent"
        log.provider = provider_id[:30]
        log.sent_at = timezone.now()
        log.save(update_fields=["status", "provider", "sent_at"])
        _track_usage(log)
        return True
    except EmailProviderError as exc:
        log.status = "failed"
        log.error = str(exc)[:2000]
        log.save(update_fields=["status", "error"])
        return False


def _track_usage(log):
    if not log.school:
        return
    period = timezone.now().strftime("%Y-%m")
    usage, _ = EmailUsage.objects.get_or_create(school=log.school, period=period)
    EmailUsage.objects.filter(pk=usage.pk).update(count=usage.count + 1)


# ---------------------------------------------------------------------------
# Bulk compose
# ---------------------------------------------------------------------------

def queue_bulk(school, sender, audience, audience_id, subject, body, is_html=False,
               scheduled_for=None, source="compose"):
    """Resolve recipients (deduped), create one EmailLog per unique address."""
    preview = recipients_preview(school, audience, audience_id)
    created = []
    for email, name, _students in preview["recipients"]:
        if not _not_unsubscribed(email, school, source_kind="marketing"):
            continue
        log, ok = enqueue_email(
            school=school, sender=sender, to_email=email, to_name=name,
            subject=subject, body=body, is_html=is_html, source=source,
            scheduled_for=scheduled_for,
        )
        if ok and log:
            created.append(log)
    return created


# ---------------------------------------------------------------------------
# Payment confirmation (UC3) — idempotent
# ---------------------------------------------------------------------------

def queue_payment_confirmation(fee):
    """Called from the post_save signal. Idempotency: payment_id + tenant_id."""
    from results.models import Invoice

    school = fee.school
    student = fee.student
    if not (school and student):
        return None

    emails = [r for r in parent_emails_for_students(Student.objects.filter(pk=student.pk))
              if _not_suppressed(r[0])]
    if not emails:
        return None

    invoice = fee.invoice
    balance = invoice.balance if invoice else None
    receipt_no = getattr(fee, "transaction_code", "") or f"FEE-{fee.pk}"

    context = {
        "student_name": student.name,
        "parent_name": emails[0][1],
        "amount_paid": f"{fee.amount:,.2f}",
        "balance": f"{balance:,.2f}" if balance is not None else "0.00",
        "payment_date": fee.date_paid.strftime("%d %b %Y"),
        "school_name": school.name,
        "receipt_no": receipt_no,
    }
    subject = f"Payment receipt — {context['student_name']} ({context['receipt_no']})"
    body = PAYMENT_TEMPLATE_DEFAULT.format(**context)

    log, created = enqueue_email(
        school=school, sender=None, to_email=emails[0][0], to_name=emails[0][1],
        subject=subject, body=body, is_html=False, source="payment",
        idempotency_key=f"payreceipt-{school.pk}-{fee.pk}",
        related_object_id=str(fee.pk), skip_flag_check=True,
    )
    if created and log:
        EmailOutbox.objects.create(email_log=log)
    return log


# ---------------------------------------------------------------------------
# Placeholder rendering
# ---------------------------------------------------------------------------

def render_template(text, context):
    out = text
    for key, value in context.items():
        out = out.replace("{" + key + "}", str(value))
    return out
