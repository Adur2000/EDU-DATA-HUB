"""
Demo-mode views.

The login page offers a "Demo mode" option; this view seeds (once, lazily)
the demo school + full dataset and logs the visitor straight in.

Demo sign-in is a development convenience, never a production feature: it
signs the caller in as a fixed account whose password is committed to this
repository. It is therefore refused unless DEBUG is on, or a deployment
deliberately opts in with ``DJANGO_ENABLE_DEMO_LOGIN=1`` (a hosted demo).
Everyone else gets a 404: the route reveals nothing and no session is created.
"""
import os

from django.conf import settings
from django.contrib.auth import login
from django.http import Http404
from django.shortcuts import redirect

from .demo_seed import DEMO_USERNAME, ensure_demo_data


def demo_login_enabled():
    """True only where the published demo credentials are acceptable.

    ``DJANGO_ENABLE_DEMO_LOGIN`` is authoritative when set, so a deployment
    can opt in (hosted demo) or force it off even while debugging.
    """
    explicit = (os.environ.get("DJANGO_ENABLE_DEMO_LOGIN") or "").strip().lower()
    if explicit:
        return explicit in {"1", "true", "yes", "on"}
    return bool(getattr(settings, "DEBUG", False))


def demo_account_blocked(user):
    """True when ``user`` is the published demo account and demo mode is off.

    The demo account exists in databases seeded for demos, and its password is
    public. A production deployment that still has that row must not accept
    the published credentials on *any* sign-in surface (main login, portal
    login, admin), so the authentication backends refuse the account itself
    rather than each view filtering the typed username.
    """
    if user is None or demo_login_enabled():
        return False
    username = getattr(user, "username", "") or ""
    return username.strip().lower() == DEMO_USERNAME


def demo_login(request):
    """Log the visitor into the pre-filled demo account."""
    if not demo_login_enabled():
        raise Http404("Demo mode is not available.")
    user, school = ensure_demo_data()
    # The session records this path; Django only restores a session whose
    # backend is in AUTHENTICATION_BACKENDS. The stock ModelBackend is no
    # longer listed (DemoAwareBackend replaces it), so use the configured
    # exact-username backend.
    login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
    return redirect("school_admin_dashboard")
