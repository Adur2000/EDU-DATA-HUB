"""Deployment checks that catch silent production misconfiguration.

``manage.py check --deploy`` runs these with ``DEBUG=False``. They are warnings
rather than errors: the app still works, but a monitor or a release checklist
should see them. CI runs ``check --deploy --fail-level ERROR``, so these are
reported without blocking a deploy that is otherwise sound.
"""
from django.conf import settings
from django.core.checks import Warning, register

from .readiness import NON_DELIVERING_BACKENDS


@register(deploy=True)
def mailer_delivers_in_production(app_configs, **kwargs):
    """A console/locmem mailer in production silently swallows every message."""
    if settings.DEBUG:
        return []
    backend = (getattr(settings, "EMAIL_BACKEND", "") or "").lower()
    if any(token in backend for token in NON_DELIVERING_BACKENDS):
        return [Warning(
            "Email is not delivered: EMAIL_BACKEND is a console/file backend.",
            hint=(
                "Set RESEND_API_KEY (settings switch to AnyMail's Resend "
                "backend automatically) or configure a real EMAIL_BACKEND. "
                "Password resets, receipts, reminders and public-form "
                "notifications are otherwise only written to the log."
            ),
            id="results.W010",
        )]
    return []


@register(deploy=True)
def staff_notifications_have_a_recipient(app_configs, **kwargs):
    """ADMINS empty means every public-form notification goes nowhere."""
    if settings.DEBUG:
        return []
    if not getattr(settings, "ADMINS", ()):
        return [Warning(
            "ADMINS is empty: staff notifications from the public forms "
            "have no recipient.",
            hint="Set DJANGO_ADMINS=support@your-domain (comma-separated).",
            id="results.W011",
        )]
    return []
