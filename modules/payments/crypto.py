"""Credential encryption helpers (Fernet symmetric encryption).

The key comes from PAYMENT_ENCRYPTION_KEY (32 url-safe base64 bytes). If it is
not set, a stable per-deployment key is derived from SECRET_KEY so the module
works out of the box; production deployments should set a dedicated key and
keep it stable, or previously stored secrets cannot be decrypted.
"""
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

    raw = getattr(settings, "PAYMENT_ENCRYPTION_KEY", "") or ""
    if raw:
        key = raw.encode()
    else:  # Derive a stable key from SECRET_KEY (fallback, not ideal).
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
            logger.error("Payment credential decryption failed - check PAYMENT_ENCRYPTION_KEY")
        return ""
