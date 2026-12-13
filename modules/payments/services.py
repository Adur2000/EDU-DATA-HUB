"""Payment business logic.

Keeps views thin: initiation, callback finalisation, feed queries, receipts,
notifications and auditing all live here. Money-touching operations run inside
atomic transactions; PaymentEvent rows are committed in the SAME transaction
as the state change so consumers can never miss an update.
"""
import logging
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from results.models import AuditLog, Fee, Notification, Student

from .models import (
    PaymentEvent, PaymentTransaction, PlatformPaymentConfiguration,
    SchoolPaymentSettings, StudentParentLink,
)
from .providers import PaymentProviderError, get_provider

logger = logging.getLogger(__name__)


class PaymentConfigurationError(Exception):
    """Configuration missing or invalid (no active config, payments off...)."""


def generate_reference():
    """Human-friendly unique reference, e.g. EDU-PAY-000137."""
    last = PaymentTransaction.objects.order_by("-id").first()
    next_number = ((last.id if last else 0) or 0) + 1
    return f"EDU-PAY-{next_number:06d}"


def get_active_platform_config(provider="mpesa_daraja"):
    config = PlatformPaymentConfiguration.objects.filter(
        provider=provider, is_active=True,
    ).first()
    if not config:
        raise PaymentConfigurationError(
            "No active platform payment configuration. Ask the Super Admin to configure it."
        )
    if not config.is_complete:
        raise PaymentConfigurationError(
            "Platform payment configuration is incomplete "
            "(consumer key/secret/passkey/callback URL)."
        )
    return config


def subscription_payment_rails():
    """The two rails a school can pay its subscription with.

    Each rail says whether it is *ready* (its credentials can be read and
    used) and, when it is not, why. A saved but incomplete rail stays in the
    picker on purpose: hiding it made the whole "Pay with" choice disappear
    whenever a key could not be read, and left the school with no way to pay.
    """
    rails = {
        "daraja": {
            "ready": False, "label": "M-Pesa (Daraja)", "value": "mpesa_stk",
            "reason": "M-Pesa is not set up yet.",
        },
        "kcb": {
            "ready": False, "label": "KCB Buni", "value": "kcb_stk",
            "reason": "KCB Buni is not set up yet.",
        },
    }

    try:
        config = (PlatformPaymentConfiguration.objects
                  .filter(is_active=True, provider="mpesa_daraja")
                  .order_by("id").first())
    except Exception:  # pragma: no cover - never block the settings page
        config = None
    if config is None:
        rails["daraja"]["reason"] = (
            "M-Pesa is not configured. Ask the platform owner to save the "
            "Daraja credentials in Control Tower → Settings → Integrations.")
    elif not config.is_complete:
        rails["daraja"]["reason"] = (
            "M-Pesa credentials are incomplete or cannot be read. Re-save the "
            "consumer key, consumer secret, passkey and callback URL in "
            "Control Tower → Settings → Integrations.")
    else:
        rails["daraja"]["ready"] = True
        rails["daraja"]["reason"] = ""

    try:
        from modules.billing.models import KcbBuniSettings

        kcb_row = KcbBuniSettings.objects.order_by("id").first()
    except Exception:  # pragma: no cover - never block the settings page
        kcb_row = None
    if kcb_row is None:
        rails["kcb"]["reason"] = (
            "KCB Buni is not configured. Ask the platform owner to save it in "
            "Control Tower → Settings → Integrations.")
    else:
        if kcb_row.account_kind != "bank_account":
            rails["kcb"]["label"] = f"KCB Buni ({kcb_row.get_account_kind_display()})"
        if not kcb_row.enabled:
            rails["kcb"]["reason"] = (
                "KCB Buni is turned off in Control Tower → Settings → Integrations.")
        elif not kcb_row.is_configured:
            rails["kcb"]["reason"] = (
                "KCB Buni credentials are incomplete or cannot be read. Re-save "
                "the merchant code and the OAuth2 key/secret or API key in "
                "Control Tower → Settings → Integrations.")
        else:
            rails["kcb"]["ready"] = True
            rails["kcb"]["reason"] = ""

    rails["any_ready"] = bool(rails["daraja"]["ready"] or rails["kcb"]["ready"])
    return rails


def get_school_settings(school, provider="mpesa_daraja"):
    settings_row, _ = SchoolPaymentSettings.objects.get_or_create(
        school=school, defaults={"provider": provider},
    )
    return settings_row


def student_for_user(user):
    """The ``results.Student`` behind a role=student portal account (or None).

    The portal's student accounts are provisioned with a ``student_profile``
    link; older accounts only carry the credentials as the username
    (``SCHOOLCODE:ADMISSION``), so both are handled here.
    """
    if user is None or getattr(user, "role", "") != "student":
        return None
    student = getattr(user, "student_profile", None)
    if student is not None:
        return student

    username = (user.username or "").strip()
    if not username:
        return None
    # School-code logins look like "DEMO01:SA/2026/0001".
    admission = username.split(":", 1)[1].strip() if ":" in username else username
    if not admission:
        return None
    rows = Student.objects.filter(student_id__iexact=admission).select_related("school")
    school = getattr(user, "school", None)
    if school is not None:
        rows = rows.filter(school=school)
    return rows.first()


def resolve_parent_student(parent_user, student_id=None):
    """Resolve the student a portal user is paying for.

    A student pays for their own record; a parent resolves a child through the
    explicit link table first, then a phone-number match as fallback.
    """
    own = student_for_user(parent_user)
    if own is not None:
        return own
    links = StudentParentLink.objects.filter(parent=parent_user).select_related(
        "student", "student__school",
    )
    if student_id:
        match = links.filter(student__student_id=student_id).first()
        if match:
            return match.student
    link = links.first()
    if link:
        return link.student
    phone = (parent_user.username or "")[-9:]
    if phone and len(phone) == 9 and parent_user.school_id:
        # Never match a learner in another school that shares the number.
        return Student.objects.filter(
            school_id=parent_user.school_id, parent_phone__endswith=phone,
        ).first()
    return None


def parent_owns_student(user, student) -> bool:
    """True when a portal user may act for the student — the learner's own
    account, the explicit parent link table, or the phone fallback."""
    if user is None or not getattr(user, "is_authenticated", False) or student is None:
        return False
    own = student_for_user(user)
    if own is not None:
        return own.pk == student.pk
    if StudentParentLink.objects.filter(parent=user, student=student).exists():
        return True
    phone = (user.username or "")[-9:]
    if phone and len(phone) == 9 and student.school_id == user.school_id:
        return bool((student.parent_phone or "").endswith(phone))
    return False


def find_fee_for_transaction(transaction_row):
    """Locate the results.Fee row a successful online payment created.

    The Fee engine stores the M-Pesa receipt (or the internal reference) in
    transaction_code and mentions the reference in notes as a fallback."""
    if not transaction_row or transaction_row.status != "success":
        return None
    codes = [
        c for c in (transaction_row.mpesa_receipt_number, transaction_row.reference)
        if c
    ]
    fee = None
    if codes:
        fee = Fee.objects.filter(
            student=transaction_row.student, transaction_code__in=codes,
        ).order_by("-id").first()
    if fee is None:
        fee = Fee.objects.filter(
            student=transaction_row.student,
            notes__icontains=transaction_row.reference,
        ).order_by("-id").first()
    return fee


def normalize_phone(raw):
    """Normalise a Kenyan phone number to 2547XXXXXXXX / 2541XXXXXXXX."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if digits.startswith("0"):
        digits = "254" + digits[1:]
    elif digits.startswith("7") or digits.startswith("1"):
        digits = "254" + digits
    if len(digits) == 12 and digits.startswith("254"):
        return digits
    return ""


def initiate_stk_for_subscription(*, school, amount, phone, user):
    """Start an STK push for a platform subscription renewal.

    Creates the SubscriptionPayment row atomically BEFORE contacting the
    provider (fee-payment flow untouched). Returns the payment row so the
    caller can show the reference. Raises ValueError for user errors and the
    module's configuration/provider errors for infrastructure problems.
    """
    from modules.documentation.models import SubscriptionPayment

    amount_decimal = Decimal(str(amount)).quantize(Decimal("0.01"))
    if amount_decimal < Decimal("1.00"):
        raise ValueError("Minimum renewal amount is KES 1.00.")
    phone_digits = normalize_phone(phone)
    if not phone_digits:
        raise ValueError("Enter a valid Safaricom number, e.g. 07XX or 2547XX XXX XXX.")

    school_settings = get_school_settings(school)
    if not (school_settings.is_active and school_settings.payments_enabled):
        raise PaymentConfigurationError(
            "Online payments are not enabled for your school yet."
        )
    provider = get_provider(school_settings.provider)
    platform_config = get_active_platform_config(school_settings.provider)

    with transaction.atomic():
        payment = SubscriptionPayment.objects.create(
            school=school,
            amount=amount_decimal,
            phone_number=phone_digits,
            status="processing",
            reference=f"SUB{generate_reference()[3:]}",
            provider=school_settings.provider,
            initiated_by=user,
        )

    # Build a shim with the attributes the Daraja provider reads.
    class _SubscriptionShim:
        reference = payment.reference
        amount = amount_decimal
        parent_phone = phone_digits
        currency = "KES"
        student = None

    try:
        provider_data = provider.initiate_stk_push(
            transaction=_SubscriptionShim(),
            school_settings=school_settings,
            platform_config=platform_config,
        )
    except PaymentProviderError as exc:
        payment.status = "failed"
        payment.result_description = str(exc)[:255]
        payment.completed_at = timezone.now()
        payment.save(update_fields=["status", "result_description", "completed_at"])
        raise

    payment.checkout_request_id = str(provider_data.get("checkout_request_id") or "")
    payment.merchant_request_id = str(provider_data.get("merchant_request_id") or "")
    payment.save(update_fields=["checkout_request_id", "merchant_request_id"])
    return payment


def initiate_payment(*, parent_user, student, amount, phone):
    """Validate + create a PROCESSING transaction and its pending event in one
    atomic commit, then call the provider STK push (never before commit).

    Returns (transaction, provider_data_dict). Raises ValueError for user
    errors, PaymentConfigurationError for missing config, PaymentProviderError
    for provider failures.
    """
    if student is None:
        raise ValueError("No student linked to your account. Contact the school office.")
    try:
        amount_decimal = Decimal(str(amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Invalid amount.")
    if amount_decimal < Decimal("1.00"):
        raise ValueError("Minimum payment amount is KES 1.00.")
    phone_digits = normalize_phone(phone)
    if not phone_digits:
        raise ValueError("Enter a valid Safaricom number, e.g. 07XX or 2547XX XXX XXX.")

    school = student.school
    school_settings = get_school_settings(school)
    if not (school_settings.is_active and school_settings.payments_enabled):
        raise PaymentConfigurationError(
            "Online payments are not enabled for your school yet. Coming soon."
        )
    if not school_settings.effective_short_code:
        raise PaymentConfigurationError(
            "Your school has not added its M-Pesa PayBill or Till number yet. "
            "Please pay at the school office for now."
        )
    provider = get_provider(school_settings.provider)
    platform_config = get_active_platform_config(school_settings.provider)

    with transaction.atomic():
        locked_student = Student.objects.select_for_update().get(pk=student.pk)
        duplicate = PaymentTransaction.objects.filter(
            student=locked_student, status="processing",
            initiated_at__gte=timezone.now() - timedelta(minutes=5),
        ).exists()
        if duplicate:
            raise ValueError(
                "A payment is already being processed for this student. "
                "Try again in a few minutes."
            )
        # A learner paying from their own portal is the payer: record the
        # learner's name so receipts and the accountant feed read correctly.
        is_learner = getattr(parent_user, "role", "") == "student"
        transaction_row = PaymentTransaction.objects.create(
            school=school,
            student=locked_student,
            parent=parent_user,
            parent_name=(
                locked_student.name if is_learner
                else (parent_user.get_full_name() or parent_user.username)
            ),
            parent_phone=phone_digits,
            amount=amount_decimal,
            status="processing",
            reference=generate_reference(),
            provider=school_settings.provider,
        )
        PaymentEvent.objects.create(
            transaction=transaction_row,
            school=school,
            event_type="new_payment_pending",
            payload=transaction_row.to_feed_payload(),
        )

    try:
        provider_data = provider.initiate_stk_push(
            transaction=transaction_row,
            school_settings=school_settings,
            platform_config=platform_config,
        )
    except PaymentProviderError as exc:
        logger.warning("STK push failed for %s: %s", transaction_row.reference, exc)
        transaction_row.status = "failed"
        transaction_row.result_description = str(exc)[:255]
        transaction_row.completed_at = timezone.now()
        transaction_row.save(update_fields=[
            "status", "result_description", "completed_at", "updated_at",
        ])
        PaymentEvent.objects.create(
            transaction=transaction_row, school=school,
            event_type="status_update",
            payload=transaction_row.to_feed_payload(previous_status="processing"),
        )
        raise

    PaymentTransaction.objects.filter(pk=transaction_row.pk).update(
        checkout_request_id=provider_data.get("checkout_request_id", ""),
        merchant_request_id=provider_data.get("merchant_request_id", ""),
    )
    transaction_row.refresh_from_db()
    return transaction_row, provider_data


def finalize_payment(*, checkout_request_id="", merchant_request_id="",
                     result_code, result_description="", receipt_number="",
                     callback_payload=None):
    """Apply a Daraja callback. Idempotent, atomic, audited.

    Returns (transaction, applied_bool). Duplicate or out-of-order callbacks
    are acknowledged without side effects.
    """
    lookup = None
    if checkout_request_id:
        lookup = Q(checkout_request_id=checkout_request_id)
    if merchant_request_id:
        q2 = Q(merchant_request_id=merchant_request_id)
        lookup = (lookup | q2) if lookup is not None else q2
    if lookup is None:
        raise ValueError("Callback missing both CheckoutRequestID and MerchantRequestID")

    transaction_row = PaymentTransaction.objects.filter(lookup).order_by("-id").first()
    if not transaction_row:
        logger.error("Payment callback for unknown transaction: %s / %s",
                     checkout_request_id, merchant_request_id)
        return None, False
    if transaction_row.status != "processing":
        logger.info("Duplicate callback ignored for %s (status=%s)",
                    transaction_row.reference, transaction_row.status)
        return transaction_row, False

    previous_status = transaction_row.status
    success = int(result_code) == 0
    with transaction.atomic():
        locked = PaymentTransaction.objects.select_for_update().get(pk=transaction_row.pk)
        if locked.status != "processing":  # re-check under row lock
            return locked, False
        locked.status = "success" if success else "failed"
        locked.result_code = result_code
        locked.result_description = (result_description or "")[:255]
        locked.mpesa_receipt_number = (receipt_number or "")[:40] if success else ""
        locked.completed_at = timezone.now()
        locked.callback_payload = callback_payload or {}
        locked.save()

        if success:
            _create_fee_and_notify(locked)
        else:
            _notify_failure(locked)

        PaymentEvent.objects.create(
            transaction=locked, school=locked.school,
            event_type="status_update",
            payload=locked.to_feed_payload(previous_status=previous_status),
        )
        _audit(locked, "Payment callback applied",
               details=f"{previous_status} -> {locked.status}")
    return locked, True


def _create_fee_and_notify(transaction_row):
    """Create the regular results.Fee row - its save() automatically links the
    invoice, keeps paid/balance in sync and writes the Ledger entry. Then
    notify parent + accountants via the existing Notification system."""
    fee = Fee.objects.create(
        school=transaction_row.school,
        student=transaction_row.student,
        invoice=transaction_row.invoice,
        amount=transaction_row.amount,
        payment_method="M-Pesa",
        transaction_code=transaction_row.mpesa_receipt_number or transaction_row.reference,
        received_by=transaction_row.parent,
        notes=(f"Online payment {transaction_row.reference}"
               + (f" (receipt {transaction_row.mpesa_receipt_number})"
                  if transaction_row.mpesa_receipt_number else ""))[:200],
        date_paid=transaction_row.completed_at or timezone.now(),
    )
    if not transaction_row.invoice_id and fee.invoice_id:
        PaymentTransaction.objects.filter(pk=transaction_row.pk).update(
            invoice_id=fee.invoice_id,
        )
    Notification.objects.create(
        school=transaction_row.school,
        message=(f"Payment of KES {transaction_row.amount} received from "
                 f"{transaction_row.student.name} "
                 f"(ref {transaction_row.reference})."),
    )
    return fee


def _notify_failure(transaction_row):
    Notification.objects.create(
        school=transaction_row.school,
        message=(f"Online payment {transaction_row.reference} for "
                 f"{transaction_row.student.name} failed: "
                 f"{transaction_row.result_description or 'cancelled'}"),
    )


def _audit(transaction_row, action, details=""):
    try:
        AuditLog.objects.create(
            user=transaction_row.parent,
            school=transaction_row.school,
            action=action,
            action_type="payment",
            action_details=details[:255],
            model_name="PaymentTransaction",
            object_id=str(transaction_row.pk),
            after={"status": transaction_row.status,
                   "receipt": transaction_row.mpesa_receipt_number,
                   "reference": transaction_row.reference},
        )
    except Exception:
        logger.exception("Audit log write failed for %s", transaction_row.reference)


def feed_events(school, after_id=0, limit=100):
    """Events newer than after_id (exclusive), oldest first, for polling feeds."""
    return list(PaymentEvent.objects.filter(school=school, id__gt=after_id)[:limit])


def latest_snapshot(school, limit=100):
    """Latest transactions (newest first) used on first feed load."""
    return list(
        PaymentTransaction.objects.filter(school=school)
        .select_related("student")[:limit]
    )
