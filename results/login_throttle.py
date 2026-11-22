"""Lightweight brute-force protection for the main login form.

Credential stuffing against ``/login/`` previously had no limit: every POST
ran a full password hash and returned the same generic error. This adds a
cache-backed failure counter without touching the authentication backends and
without revealing whether an account exists.

Two buckets are kept, both reset by a successful sign-in:

* ``ip+username`` — 8 failures in 15 minutes locks that pair. This is the
  useful limit for a targeted attack and does not lock out a whole school
  because one receptionist mistyped a password.
* ``ip`` — 40 failures in 15 minutes locks the address, catching a single
  host cycling through usernames.

Counters live in Django's cache (locmem by default, Redis when REDIS_URL is
set). That is deliberate: a lockout must not require a database write on an
unauthenticated endpoint, and a cache flush only shortens a temporary lockout.
"""

from django.core.cache import cache

WINDOW_SECONDS = 15 * 60
MAX_FAILURES_PER_IDENTITY = 8
MAX_FAILURES_PER_IP = 40


def _ip(request):
    return (request.META.get("REMOTE_ADDR") or "unknown")[:64]


def _identity_key(request, username):
    return f"login-fail:id:{_ip(request)}:{(username or '').strip().lower()[:80]}"


def _ip_key(request):
    return f"login-fail:ip:{_ip(request)}"


def _count(key):
    return int(cache.get(key) or 0)


def _bump(key):
    # ``incr`` only works on an existing integer key; set it with the TTL on
    # the first failure and fall back to a plain set if it expired in between.
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, WINDOW_SECONDS)
        return 1


def is_locked(request, username):
    """True when this IP (or IP+username pair) has exhausted its attempts."""
    return (
        _count(_identity_key(request, username)) >= MAX_FAILURES_PER_IDENTITY
        or _count(_ip_key(request)) >= MAX_FAILURES_PER_IP
    )


def record_failure(request, username):
    _bump(_identity_key(request, username))
    _bump(_ip_key(request))


def clear(request, username):
    cache.delete(_identity_key(request, username))
    cache.delete(_ip_key(request))


def retry_after_seconds():
    return WINDOW_SECONDS
