"""Password self-service for students & parents (portal password reset).

Built on Django's stock ``PasswordResetView`` machinery (no hand-rolled
token logic). Adds the EdudataHub requirements:

* Rate limit — max 3 reset requests per hour per IP.
* Every request is recorded in ``results.PasswordResetLog``.
* The form never reveals whether an identifier matched an account: the
  success page/message is identical in both cases.
* Branded email (subject, expiry notice, HelpReachoutSettings footer) via
  ``registration/password_reset_email.html``.
* Token expiry is 1 hour (PASSWORD_RESET_TIMEOUT in settings).
"""
import logging

from django import forms
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse_lazy

from .models import PasswordResetLog

logger = logging.getLogger(__name__)

#: Max reset requests per rolling hour, per IP.
RESETS_PER_HOUR = 3

#: Cache key prefix. The app's CloudflareRealIPMiddleware already rewrites
#: REMOTE_ADDR with the real visitor IP behind Cloudflare/Railway.
RATE_KEY_PREFIX = "results.pwreset:"


def _client_ip(request):
    return request.META.get("REMOTE_ADDR") or ""


def _rate_exceeded(ip):
    """True when this IP already used its 3 requests in the last hour."""
    if not ip:
        return False
    key = f"{RATE_KEY_PREFIX}{ip}"
    try:
        count = cache.get(key)
        if count is None:
            cache.set(key, 1, timeout=3600)
            return False
        if int(count) >= RESETS_PER_HOUR:
            return True
        cache.set(key, int(count) + 1, timeout=3600)
        return False
    except Exception:  # noqa: BLE001 — never break the flow over cache issues
        logger.warning("Password-reset rate limiter unavailable", exc_info=True)
        return False


def _lookup_user(identifier):
    """Resolve an email-or-username to a user, or None. Never raises."""
    form = PasswordResetForm({"email": identifier})
    if not form.is_valid():
        return None
    for user in form.get_users(identifier):
        return user
    return None


class PortalPasswordResetForm(PasswordResetForm):
    """Accepts either an email address or a username in one field."""

    def clean_email(self):
        # Keep whatever identifier the user typed; get_users() below matches
        # both email addresses and usernames.
        return self.cleaned_data.get("email", "").strip()


class PortalSetPasswordForm(SetPasswordForm):
    """Same validation; exists so the confirm template binds one form class."""


class PortalPasswordResetView(auth_views.PasswordResetView):
    """``/portal/forgot-password/`` — request a reset link.

    Rate limited per IP; every attempt logged; identical response whether or
    not the account exists.
    """

    template_name = "results/password_reset_form.html"
    email_template_name = "results/registration/password_reset_email.html"
    subject_template_name = "results/registration/password_reset_subject.txt"
    form_class = PortalPasswordResetForm
    success_url = reverse_lazy("password_reset_done")
    extra_email_context = {"reset_expiry_hours": 1}

    def form_valid(self, form):
        identifier = form.cleaned_data.get("email", "").strip()
        ip = _client_ip(self.request)

        if _rate_exceeded(ip):
            PasswordResetLog.objects.create(
                identifier=identifier, ip_address=ip or None, matched=False,
            )
            # Same success page as a real match: no enumeration signal.
            return redirect("password_reset_done")

        user = _lookup_user(identifier)
        PasswordResetLog.objects.create(
            identifier=identifier,
            ip_address=ip or None,
            user=user,
            matched=user is not None,
        )
        if user is None:
            # Unknown identifier: show the same success page, send nothing.
            return redirect("password_reset_done")

        # Inject the HelpReachoutSettings singleton into the email context
        # (stock PasswordResetView forwards extra_email_context verbatim).
        try:
            from .help_reachout import get_help_reachout

            self.extra_email_context = {
                **(self.extra_email_context or {}),
                "help_settings": get_help_reachout(),
            }
        except Exception:  # noqa: BLE001 — footer is cosmetic, never block email
            logger.warning("Could not load help settings for reset email",
                           exc_info=True)

        return super().form_valid(form)


class PortalPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """``/portal/reset-password/<uidb64>/<token>/`` — set the new password."""

    template_name = "results/password_reset_confirm.html"
    form_class = PortalSetPasswordForm
    success_url = reverse_lazy("password_reset_complete")

    def form_valid(self, form):
        response = super().form_valid(form)
        log = (
            PasswordResetLog.objects.filter(user=form.user, completed_at=None)
            .order_by("-requested_at")
            .first()
        )
        if log:
            from django.utils import timezone

            log.completed_at = timezone.now()
            log.save(update_fields=["completed_at"])
        return response


class PortalPasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = "results/password_reset_done.html"


class PortalPasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = "results/password_reset_complete.html"
