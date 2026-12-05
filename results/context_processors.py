import re

from django.core.cache import cache
from django.urls import reverse

from .help_reachout import help_reachout_context as _help_reachout_context
from .utils.permissions import has_access
from .report_exports import REPORTS
from .views import _sidebar_perms
from .portal import (
    request_portal_nav,
    unread_communication_count,
    unread_notifications,
)
from .portal_views import _home_for_role

#: Help & Reachout contact directory (Control Tower maintained, school facing).
#: Re-exported so settings.py keeps a single dotted path per context processor.
help_reachout_context = _help_reachout_context


def system_banners(request):
    """Top ticker + scheduled-update notice, available on every template.

    Cached for 20 s: the config is a single indexed row, but it was read on
    literally every page (including the dashboard, whose query budget does
    not have room for it). Control Tower edits still appear within 20 s.
    """
    try:
        cached = cache.get("system_banner_context")
        if cached is not None:
            return cached
        from .models import SystemSetting
        context = SystemSetting.banner_context()
        cache.set("system_banner_context", context, 20)
        return context
    except Exception:
        return {"ticker": None, "update_notice": None}


def whatsapp_widget(request):
    """Floating Customer Care / WhatsApp widget config, available on every
    template (public website + system).

    Keeps the widget cheap: one boolean, the effective customer-care number
    (Control Tower setting, falling back to the platform default), its wa.me
    link and the POST url. The configured-token check (DB row + Fernet
    decrypt) is cached for 60s; the number is a memoised singleton read.
    """
    ctx = {"wa_live": False, "wa_support_number": "", "wa_support_link": "",
           "wa_post_url": "", "wa_unread": 0}
    try:
        from django.core.cache import cache
        wa_live = cache.get("wa_live_flag")
        if wa_live is None:
            from modules.communication.whatsapp import wa_credentials
            token, _pid, _vt = wa_credentials()
            wa_live = bool(token)
            cache.set("wa_live_flag", wa_live, 60)
        ctx["wa_live"] = wa_live
    except Exception:
        pass
    try:
        # Customer-care number is shown on the website widget and used by the
        # signed-out system widget — resolve it for everyone, not just admins.
        from .help_reachout import customer_care_wa_link, customer_care_whatsapp
        ctx["wa_support_number"] = customer_care_whatsapp()
        ctx["wa_support_link"] = customer_care_wa_link()
    except Exception:
        pass
    try:
        user = request.user
        if user.is_authenticated:
            key = f"wa_unread:{user.pk}"
            unread = cache.get(key)
            if unread is None:
                from modules.communication.whatsapp import unread_count_for
                unread = unread_count_for(user)
                cache.set(key, unread, 30)
            ctx["wa_unread"] = unread
            ctx["wa_post_url"] = reverse("module_communication:wa_send")
    except Exception:
        pass
    return ctx


def portal_shell(request):
    """Persistent portal shell context, available on EVERY authenticated page.

    Builds the role sidebar (``nav``), home URL and unread-notification badge
    so templates extending ``results/portal/portal_base.html`` always render a
    fully populated sidebar + topbar — not just on dashboard views.

    Role-aware by design: teachers/parents/students get their portal nav;
    admins/superusers get an empty nav (portal base hides the sidebar and
    those pages keep the legacy ``base.html`` chrome instead).
    """
    user = request.user
    if not user.is_authenticated:
        return {"nav": [], "portal_role": None, "home_url": None, "unread": 0,
                "unread_comms": 0, "shell_base": "base.html"}

    role = getattr(user, "role", "")
    is_portal_role = role in ("teacher", "parent", "student")
    try:
        home_url = reverse(_home_for_role(user))
    except Exception:
        home_url = "/"

    unread_key = f"portal_unread:{user.pk}"
    unread = cache.get(unread_key)
    if unread is None:
        unread = unread_notifications(user)
        cache.set(unread_key, unread, 30)
    return {
        "nav": request_portal_nav(request, role, user) if is_portal_role else [],
        "portal_role": role or None,
        "home_url": home_url,
        "unread": unread,
        # New private messages + unread notices: drives the Communication
        # badge on the school-admin sidebar and the portal overview cards.
        "unread_comms": unread_communication_count(user),
        # Pages with dual block names (content + portal_content) extend this:
        # portal roles get the persistent sidebar shell, admins keep base.html.
        "shell_base": "results/portal/portal_base.html" if is_portal_role else "base.html",
    }


def permission_context(request):

    user = request.user

    if not user.is_authenticated:
        return {}

    sp = _sidebar_perms(user)

    # The CEO's School Governance module matrix gates report generation too:
    # only reports whose module is enabled for this user (school) appear.
    # Every report stays visible in the Reports dropdown; ungranted ones are
    # flagged so the UI shows a lock and sends clicks to the Access-Denied
    # page instead of exporting data.
    reports_menu = [
        dict(r, granted=bool(sp.get(r.get("module"))))
        for r in REPORTS
    ]

    # The legacy can_* finance flags are only used by defaulters.html.
    # Compute them lazily so the other ~every page doesn't pay for a dozen
    # ModulePermission lookups per render (memoized after first touch).
    from django.utils.functional import SimpleLazyObject

    def _can(module):
        return has_access(user, module)

    ctx = {
        "reports_menu": reports_menu,
        "sidebar_perms": sp,
    }
    for flag, module in (
        ("can_summary", "summary"),
        ("can_students", "students"),
        ("can_trends", "trends"),
        ("can_payments", "payments"),
        ("can_fee_structure", "fee_structure"),
        ("can_fee_statements", "fee_statements"),
        ("can_invoices", "invoices"),
        ("can_income", "income"),
        ("can_ledger", "ledger"),
        ("can_daily", "daily"),
        ("can_methods", "methods"),
        ("can_exports", "export"),
        ("can_permissions", "permissions"),
    ):
        ctx[flag] = SimpleLazyObject(lambda m=module: _can(m))
    return ctx


# =========================================================
# SCHOOL BRANDING → CSS custom properties
# =========================================================

_HEX = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")

#: Stock colours ``SchoolBranding`` was born with. A row still carrying them
#: has never been customised by the school, so the official EduData Hub
#: blue-and-green palette shows through instead of the legacy navy/blue.
_LEGACY_STOCK = {"#0f2749", "#2563eb"}


def _srgb_to_linear(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_colour):
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return (0.2126 * _srgb_to_linear(r)
            + 0.7152 * _srgb_to_linear(g)
            + 0.0722 * _srgb_to_linear(b))


def _contrast(a, b):
    la, lb = _relative_luminance(a), _relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _darken_to_readable(hex_colour, minimum=4.5, against="#ffffff", rounds=24,
                        factor=0.93):
    """Nudge a colour darker until it clears `minimum` against `against`.

    Keeps the school's hue and saturation — only luminance moves — so a
    custom green still reads as *their* green while staying legible under the
    white text that header gradients put on top of it. Returns the input
    unchanged if it already passes.
    """
    value = hex_colour
    r, g, b = (int(value[i:i + 2], 16) for i in (1, 3, 5))
    for _ in range(rounds):
        if _contrast(value, against) >= minimum:
            return value
        r, g, b = (max(0, round(c * factor)) for c in (r, g, b))
        value = f"#{r:02x}{g:02x}{b:02x}"
    return value


def _normalise(value):
    """Canonical ``#rrggbb``, or ``None`` when it is not safe to apply.

    Rejects anything that is not a 3/6-digit hex, and the untouched stock
    defaults, so a school that never set a colour keeps the official brand.
    """
    v = (value or "").strip().lower()
    if not _HEX.match(v):
        return None
    if len(v) == 4:
        v = "#" + "".join(ch * 2 for ch in v[1:])
    if v in _LEGACY_STOCK:
        return None
    return v


def _school_brand_css(school_id):
    """Build the ``:root`` override for one school, or ``""`` for none.

    Only the two brand accents move. Status colours, neutrals and every
    Control Tower token stay on the official palette, and the returned string
    is assembled from normalised hex codes only — nothing the user typed can
    reach the page as markup or as an arbitrary declaration.
    """
    try:
        from modules.documentation.models import SchoolBranding
        branding = SchoolBranding.objects.filter(school_id=school_id).first()
    except Exception:
        return ""
    if branding is None:
        return ""

    decls = []
    primary = _normalise(branding.primary_color)
    if primary:
        # White text on the fill, falling back to dark text on a light fill.
        if _contrast(primary, "#ffffff") >= 4.5:
            decls.append(f"--brand-blue:{primary};--on-brand:#ffffff;")
        elif _contrast(primary, "#172b4d") >= 4.5:
            decls.append(f"--brand-blue:{primary};--on-brand:#172b4d;")
        # Neither readable → keep the official blue rather than ship a
        # primary button nobody can read.

    secondary = _normalise(branding.secondary_color)
    if secondary:
        # Green carries fills, rules and the tail end of header gradients that
        # white text sits on, so normalise it until white text clears 4.5:1
        # rather than silently dropping the school's choice.
        decls.append(f"--brand-green:{_darken_to_readable(secondary)};")

    return "".join(decls)


def school_branding(request):
    """Per-school brand colours as validated CSS custom properties.

    Keyed by school, cached for a minute, and scoped so Control Tower pages
    (which never render ``school_brand_css``) keep the platform identity.
    """
    user = request.user
    if not user.is_authenticated:
        return {}
    school = getattr(user, "school", None)
    if school is None:
        return {}
    key = f"school_brand_css:{school.pk}"
    css = cache.get(key)
    if css is None:
        css = _school_brand_css(school.pk)
        cache.set(key, css, 60)
    return {"school_brand_css": css}