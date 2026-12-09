"""Health of the saved integration credentials the Control Tower owns.

A stored secret decrypts to an empty string when ``PAYMENT_ENCRYPTION_KEY``
(or ``SECRET_KEY``, its fallback) changed or is missing. The panels then read
"not configured" even though keys are saved, and the real cause stays hidden —
so payments and SMS fail silently until someone re-saves the keys.
"""

ISSUE_PAYMENT = "payment"
ISSUE_SMS = "sms"
ISSUE_KCB = "kcb"


def _unreadable(row, encrypted_fields, plain_values):
    """True when a secret is saved but its readable value comes back empty."""
    if row is None:
        return False
    saved = any(getattr(row, field, "") for field in encrypted_fields)
    readable = any(value for value in plain_values)
    return bool(saved and not readable)


def unreadable_secrets():
    """Every saved integration secret that cannot be read right now.

    Returns a list of ``{key, label, panel, fields}`` dicts, empty when all
    saved credentials decrypt cleanly. Order is payment, SMS, KCB Buni.
    """
    issues = []

    try:
        from modules.payments.models import PlatformPaymentConfiguration

        pay_row = (PlatformPaymentConfiguration.objects
                   .filter(is_active=True, provider="mpesa_daraja")
                   .order_by("id").first())
    except Exception:  # pragma: no cover - never block a page
        pay_row = None
    if _unreadable(
        pay_row,
        ("consumer_key_encrypted", "consumer_secret_encrypted",
         "passkey_encrypted"),
        (pay_row.consumer_key, pay_row.consumer_secret, pay_row.passkey)
        if pay_row else (),
    ):
        issues.append({
            "key": ISSUE_PAYMENT,
            "label": "M-Pesa (Daraja)",
            "panel": "Payment Config",
            "fields": "consumer key, consumer secret and passkey",
        })

    try:
        from modules.sms.models import SmsSettings

        sms_row = SmsSettings.get_solo()
    except Exception:  # pragma: no cover - never block a page
        sms_row = None
    if _unreadable(
        sms_row,
        ("partner_id_encrypted", "api_key_encrypted", "shortcode_encrypted"),
        (sms_row.partner_id, sms_row.api_key, sms_row.shortcode)
        if sms_row else (),
    ):
        issues.append({
            "key": ISSUE_SMS,
            "label": "SMS (Celcom Africa)",
            "panel": "SMS Config",
            "fields": "partner ID, API key and shortcode",
        })

    try:
        from modules.billing.models import KcbBuniSettings

        kcb_row = KcbBuniSettings.objects.order_by("id").first()
    except Exception:  # pragma: no cover - never block a page
        kcb_row = None
    # A rail that is turned off is not a missing payment method, so its saved
    # keys never raise this warning.
    if kcb_row is not None and not kcb_row.enabled:
        kcb_row = None
    if _unreadable(
        kcb_row,
        ("consumer_key_encrypted", "consumer_secret_encrypted",
         "api_key_encrypted"),
        (kcb_row.consumer_key, kcb_row.consumer_secret, kcb_row.api_key)
        if kcb_row else (),
    ):
        issues.append({
            "key": ISSUE_KCB,
            "label": "KCB Buni",
            "panel": "KCB Buni",
            "fields": "consumer key, consumer secret or API key",
        })

    return issues
