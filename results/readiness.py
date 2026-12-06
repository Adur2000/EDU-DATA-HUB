"""Operational readiness facts — safe to expose to a monitor.

Only backend names, booleans and counts: no PII, no addresses, no secrets.
The point is to make a silent misconfiguration visible. The worst example is
the mailer: with no ``RESEND_API_KEY`` the settings fall back to the console
backend, so every password reset, fee receipt, reminder and public-form
notification is printed to the log while the UI says it was sent.
"""
from django.conf import settings
from django.core.cache import cache
from django.db import connection

#: Backends that accept a message and deliver nothing.
NON_DELIVERING_BACKENDS = ("console", "locmem", "filebased", "dummy")


def backend_name(path):
    return (path or "").rsplit(".", 1)[-1] or "unset"


def email_status():
    """What the configured mailer actually does."""
    backend = getattr(settings, "EMAIL_BACKEND", "") or ""
    lowered = backend.lower()
    delivering = not any(token in lowered for token in NON_DELIVERING_BACKENDS)
    return {
        "ok": delivering,
        "backend": backend_name(backend),
        "delivers_mail": delivering,
        "staff_recipients": len(getattr(settings, "ADMINS", ()) or ()),
        "timeout_seconds": getattr(settings, "EMAIL_TIMEOUT", None),
        "detail": (
            "Messages are written to the application log, not sent. "
            "Set RESEND_API_KEY or EMAIL_BACKEND."
            if not delivering else ""
        ),
    }


def database_status():
    # Deliberately free of timings: the body stays byte-identical across
    # deployments so scripts/equivalence_test.py can still compare it.
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return {"ok": True, "backend": connection.vendor}
    except Exception as exc:  # noqa: BLE001 — reported, never raised
        return {
            "ok": False,
            "backend": getattr(connection, "vendor", "unknown"),
            "detail": f"{exc.__class__.__name__}: {exc}"[:200],
        }


def cache_status():
    """Round-trip the configured cache backend (shared only with REDIS_URL)."""
    key = "readiness:probe"
    try:
        cache.set(key, "ok", 10)
        value = cache.get(key)
        backend = getattr(settings, "CACHES", {}).get("default", {}).get("BACKEND", "")
        return {
            "ok": value == "ok",
            "backend": backend_name(backend),
            "shared": "redis" in (backend or "").lower(),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "backend": "unknown",
            "shared": False,
            "detail": f"{exc.__class__.__name__}: {exc}"[:200],
        }


def readiness_report():
    """Liveness plus the readiness facts a monitor should alert on."""
    checks = {
        "database": database_status(),
        "email": email_status(),
        "cache": cache_status(),
    }
    degraded = [name for name, result in checks.items() if not result.get("ok")]
    return {
        "status": "degraded" if degraded else "ok",
        "degraded": degraded,
        "checks": checks,
    }
