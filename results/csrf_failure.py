"""Friendly CSRF failure page.

A mobile browser can restore a cached form after a login (or after the token
was rotated in another tab). Instead of Django's dead-end error page, show a
short explanation with a link back to the form so the user can retry with a
fresh token.
"""
from urllib.parse import urlparse

from django.shortcuts import render


def csrf_failure(request, reason=""):
    referer = request.META.get("HTTP_REFERER") or ""
    # Only offer the link when it points at this same host.
    parsed = urlparse(referer)
    back_url = referer if (
        parsed.scheme in ("http", "https")
        and parsed.netloc == request.get_host()
    ) else ""
    return render(
        request,
        "results/csrf_failure.html",
        {"reason": reason, "back_url": back_url},
        status=403,
    )
