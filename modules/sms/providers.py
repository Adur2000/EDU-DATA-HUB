"""Celcom Africa SMS API client.

Endpoint: POST https://isms.celcomafrica.com/api/services/sendsms/
Secrets come from SmsSettings (encrypted at rest) - never hardcoded.
"""
import logging

import requests

from django.conf import settings as django_settings

logger = logging.getLogger(__name__)

SMS_ENDPOINT = "https://isms.celcomafrica.com/api/services/sendsms/"


class SmsProviderError(Exception):
    pass


def send_sms(settings_row, phone, message):
    """Send one SMS via Celcom Africa. Returns provider message id or ''.

    Raises SmsProviderError on failure; callers decide whether that breaks
    their workflow (it should not).
    """
    if not settings_row.is_configured:
        raise SmsProviderError("SMS provider is not configured (partnerID/apikey/shortcode missing).")

    payload = {
        "partnerID": settings_row.partner_id,
        "apikey": settings_row.api_key,
        "mobile": phone,
        "message": message,
        "shortcode": settings_row.shortcode,
        "pass_type": "plain",
    }
    try:
        response = requests.post(
            getattr(django_settings, "SMS_ENDPOINT_OVERRIDE", None) or SMS_ENDPOINT,
            json=payload, timeout=20,
        )
        response.raise_for_status()
        data = response.json()
    except Exception as exc:
        raise SmsProviderError(f"Celcom Africa request failed: {exc}") from exc

    # Celcom returns e.g. {"status-code": 200, "message-id": "...", ...}
    status_code = str(data.get("status-code") or data.get("status_code") or "")
    if status_code not in ("200", "100"):
        raise SmsProviderError(
            f"Celcom Africa rejected message: {data.get('status-desc') or data.get('message') or data}"
        )
    return str(data.get("message-id") or data.get("message_id") or "")
