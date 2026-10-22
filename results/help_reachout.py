"""Help & Reachout settings — the platform's school-facing support directory.

A single row (``results.HelpReachoutSettings``) is maintained by the Control
Tower under *System Settings → Global Settings* and shown to every school on
the school-side *Help & Documentation* page.

Kept in its own module so the settings page, the help page and the context
processor all share one cached read and one write path — there is no second
place where contact details are stored or edited.
"""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from .models import HelpReachoutSettings

CACHE_KEY = "results.help_reachout_settings"
CACHE_TTL = 300

#: Fallback customer-care WhatsApp line shown until the Control Tower sets
#: its own number in Help & Reachout / Communication settings. This is the
#: number behind the floating "Customer Care" widget on the public website
#: and inside the system.
DEFAULT_CUSTOMER_CARE_WHATSAPP = "+254745300566"

#: Every editable field, in the order the settings form groups them.
COMPANY_FIELDS = ("company_name", "physical_address", "website_url")
CONTACT_FIELDS = (
    "company_email", "support_email", "emergency_email",
    "phone_number", "whatsapp_number", "support_hours",
)
SOCIAL_FIELDS = (
    "facebook_url", "twitter_url", "instagram_url", "linkedin_url", "youtube_url",
)
TEXT_FIELDS = COMPANY_FIELDS + CONTACT_FIELDS + SOCIAL_FIELDS


def is_control_tower(user):
    """True for CEO / super-admin accounts (the Control Tower operators)."""
    return bool(
        user.is_authenticated
        and (user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin"))
    )


#: Process-local memo so the context processor costs zero queries after the
#: first render on this alias (locmem cache is per-process too, but the memo
#: keeps `manage.py test` query budgets stable within rolled-back transactions).
_MEMO = {}


def _alias_key():
    from django.db import connection
    name = settings.DATABASES.get(connection.alias, {}).get("NAME", connection.alias)
    return f"{CACHE_KEY}:{name}"


def get_help_reachout():
    """Return the singleton. Memoised per process, then cached per database."""
    key = _alias_key()
    if key in _MEMO:
        return _MEMO[key]
    obj = cache.get(key)
    if obj is None:
        obj = HelpReachoutSettings.load()
        cache.set(key, obj, CACHE_TTL)
    _MEMO[key] = obj
    return obj


def clear_help_reachout_cache():
    _MEMO.clear()
    cache.delete(_alias_key())


def customer_care_whatsapp():
    """Effective customer-care WhatsApp number: the Control Tower's setting
    when configured, otherwise the platform default."""
    num = (get_help_reachout().whatsapp_number or "").strip()
    return num or DEFAULT_CUSTOMER_CARE_WHATSAPP


def customer_care_wa_link():
    """wa.me deep link for the customer-care number (digits only)."""
    digits = "".join(ch for ch in customer_care_whatsapp() if ch.isdigit())
    return f"https://wa.me/{digits}" if digits else ""


@login_required
@require_POST
def save_help_reachout(request):
    """Persist the contact directory. Control Tower accounts only."""
    if not is_control_tower(request.user):
        return HttpResponseForbidden("Control Tower access required.")

    obj = HelpReachoutSettings.load()
    for field in TEXT_FIELDS:
        setattr(obj, field, (request.POST.get(field) or "").strip())
    obj.save()
    clear_help_reachout_cache()

    messages.success(
        request,
        "Help & Reachout settings saved — schools now see the updated contact directory.",
    )
    return redirect("settings")


def help_reachout_context(request):
    """Context processor — exposes ``help_contact`` to every template.

    Wrapped in ``SimpleLazyObject`` so pages whose templates never reference
    ``help_contact`` trigger no query at all.
    """
    from django.utils.functional import SimpleLazyObject

    return {"help_contact": SimpleLazyObject(get_help_reachout)}
