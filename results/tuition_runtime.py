"""Tuition Room runtime context.

Resolves, per request, which tenant mode the Tuition Room is running in and
exposes a tiny helper API used by views, middleware and the SSO flow:

- ``is_tuition_host(request)`` — True when the request arrived on a tuition
  subdomain (env-configured suffix, e.g. ``tuition.edudatahub.com``).
- ``tenant_mode_for(user)`` — the School.tenant_mode of the user's tenant
  (defaults to ``full_school`` for superusers/platform staff who have no
  single school).
- ``tuition_mode(request)`` — effective mode for this request: subdomain
  requests always run in ``tuition_only`` mode; otherwise the user's tenant
  mode decides.

Also provides the STEP 4 SSO helper: a short-lived signed token that lets an
already-authenticated EdudataHub session hop to the tuition subdomain without
re-authenticating (single-use semantics enforced by the consuming view).
"""
import os

from django.conf import settings
from django.core import signing
from django.urls import reverse

SSO_SALT = "tuition-room-sso-v1"
SSO_MAX_AGE_SECONDS = 60  # spec: single-use, expires in 60 seconds


def tuition_host_suffix():
    """Configured tuition subdomain suffix, e.g. ``tuition.edudatahub.com``."""
    return os.environ.get("TUITION_HOST_SUFFIX", "tuition.edudatahub.com")


def is_tuition_host(request):
    host = (request.get_host() or "").split(":")[0].lower()
    suffix = tuition_host_suffix().lower()
    return host == suffix or host.endswith("." + suffix)


def tenant_mode_for(user):
    school = getattr(user, "school", None)
    if school is None:
        return "full_school"
    return getattr(school, "tenant_mode", "full_school")


def tuition_mode(request):
    if is_tuition_host(request):
        return "tuition_only"
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return tenant_mode_for(user)
    return "full_school"


# ── STEP 4: signed SSO token ────────────────────────────────────────────


def make_sso_token(user):
    """Sign a short-lived token carrying the user id for the tuition hop."""
    payload = {"uid": user.pk}
    return signing.dumps(payload, salt=SSO_SALT)


def read_sso_token(token):
    """Return the user id encoded in a valid, unexpired token, else None."""
    try:
        payload = signing.loads(token, salt=SSO_SALT, max_age=SSO_MAX_AGE_SECONDS)
        return payload.get("uid")
    except (signing.BadSignature, signing.SignatureExpired, ValueError, TypeError):
        return None


def sso_entry_url(request):
    """Absolute SSO entry URL for the tuition subdomain (or path fallback)."""
    path = reverse("tuition_sso_entry")
    if is_tuition_host(request):
        return path
    from django.contrib.sites.shortcuts import get_current_site  # noqa: F401
    scheme = "https" if request.is_secure() else "http"
    host = tuition_host_suffix()
    return f"{scheme}://{host}{path}"
