from django.urls import reverse

from .help_reachout import help_reachout_context as _help_reachout_context
from .utils.permissions import has_access
from .report_exports import REPORTS
from .views import _sidebar_perms
from .portal import portal_nav, unread_notifications
from .portal_views import _home_for_role

#: Help & Reachout contact directory (Control Tower maintained, school facing).
#: Re-exported so settings.py keeps a single dotted path per context processor.
help_reachout_context = _help_reachout_context


def system_banners(request):
    """Top ticker + scheduled-update notice, available on every template.

    Deliberately uncached: the config is one indexed single-row read and
    must reflect Control Tower edits immediately.
    """
    try:
        from .models import SystemSetting
        return SystemSetting.banner_context()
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
            from modules.communication.whatsapp import unread_count_for
            ctx["wa_unread"] = unread_count_for(user)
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
                "shell_base": "base.html"}

    role = getattr(user, "role", "")
    is_portal_role = role in ("teacher", "parent", "student")
    try:
        home_url = reverse(_home_for_role(user))
    except Exception:
        home_url = "/"

    return {
        "nav": portal_nav(role, user) if is_portal_role else [],
        "portal_role": role or None,
        "home_url": home_url,
        "unread": unread_notifications(user),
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