"""Fernet credential encryption for SMS settings (same scheme as payments)."""
import base64
import hashlib
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

# One unreadable token is reported once per process. Without this, every page
# that checks integration health wrote the same ERROR several times per load.
_REPORTED_BAD_TOKENS = set()


def _fernet():
    from cryptography.fernet import Fernet

    raw = getattr(settings, "SMS_ENCRYPTION_KEY", "") or getattr(
        settings, "PAYMENT_ENCRYPTION_KEY", ""
    ) or ""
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


def decrypt_secret(token):
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except Exception:
        if token not in _REPORTED_BAD_TOKENS:
            _REPORTED_BAD_TOKENS.add(token)
            logger.error("SMS credential decryption failed - check SMS_ENCRYPTION_KEY")
        return ""
