"""Friendly CSRF failure page.

A mobile browser can restore a cached form after a login (or after the token
was rotated in another tab). Instead of Django's dead-end error page:

* a signed-out visitor is sent straight to a fresh login form, keeping the
  page they were trying to reach as ``next`` — the form they submit next comes
  with the cookie's current token;
* a signed-in user gets a short explanation with a link back to the form.
"""
from urllib.parse import urlparse

from django.conf import settings
from django.shortcuts import redirect, render
from django.urls import reverse


def _same_host_url(request, url):
    parsed = urlparse(url or "")
    if parsed.scheme in ("http", "https") and parsed.netloc == request.get_host():
        return url
    return ""


def _next_path(request, referer):
    """Where to send the user after a fresh sign-in."""
    if not referer:
        return ""
    parsed = urlparse(referer)
    if parsed.netloc != request.get_host():
        return ""
    return parsed.path + (f"?{parsed.query}" if parsed.query else "")


def csrf_failure(request, reason=""):
    referer = request.META.get("HTTP_REFERER") or ""
    back_url = _same_host_url(request, referer)

    # A stale/missing token on a signed-out POST is nearly always a cached
    # form. Send the visitor to a clean login page instead of a dead end.
    # CsrfViewMiddleware can run before AuthenticationMiddleware, so fall back
    # to the session key rather than assuming request.user exists here.
    user = getattr(request, "user", None)
    signed_in = bool(getattr(user, "is_authenticated", False)) or bool(
        getattr(request, "session", {}).get("_auth_user_id")
    )
    if not signed_in:
        login_url = settings.LOGIN_URL or reverse("login")
        if not login_url.startswith("/"):
            login_url = reverse(login_url)
        # A sign-in POST with a stale token (cached form, token rotated in
        # another tab, a bounced preview session) used to be redirected back
        # to a blank login page — indistinguishable from "it loaded and went
        # back to sign-in". Say what happened and keep the form usable.
        if request.method == "POST" and request.path.rstrip("/") == login_url.rstrip("/"):
            from django.contrib.auth.forms import AuthenticationForm
            return render(request, "results/login.html", {
                "form": AuthenticationForm(),
                "login_error": (
                    "Your sign-in page had expired, so the password was not "
                    "checked. Please enter your username and password again."
                ),
            }, status=403)
        target = request.POST.get("next") or _next_path(request, referer)
        if target and not target.startswith(login_url):
            return redirect(f"{login_url}?next={target}")
        return redirect(login_url)

    return render(
        request,
        "results/csrf_failure.html",
        {"reason": reason, "back_url": back_url},
        status=403,
    )
