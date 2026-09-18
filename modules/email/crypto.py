"""Fernet credential encryption for email settings (same scheme as SMS/payments)."""
import base64
import hashlib
import logging

from django.conf import settings

logger = logging.getLogger(__name__)


def _fernet():
    from cryptography.fernet import Fernet

    raw = getattr(settings, "EMAIL_ENCRYPTION_KEY", "") or getattr(
        settings, "SMS_ENCRYPTION_KEY", ""
    ) or getattr(settings, "PAYMENT_ENCRYPTION_KEY", "") or ""
    if raw:
        key = raw.encode()
    else:
        digest = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(value):
    if not value:
        return ""
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value):
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode()).decode()
    except Exception:
        logger.error("Email credential decryption failed — check EMAIL_ENCRYPTION_KEY stability")
        return ""
