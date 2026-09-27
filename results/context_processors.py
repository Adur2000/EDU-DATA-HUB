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
    """Top ticker + scheduled-update notice, available on every template."""
    try:
        from .models import SystemSetting
        return SystemSetting.banner_context()
    except Exception:
        return {"ticker": None, "update_notice": None}


def whatsapp_widget(request):
    """Floating WhatsApp intake widget config, available on every template.

    Keeps the widget cheap: one boolean, one optional number and the POST url;
    nothing is queried unless the user is an authenticated admin.
    """
    ctx = {"wa_live": False, "wa_support_number": "", "wa_post_url": "",
           "wa_unread": 0}
    try:
        from modules.communication.whatsapp import wa_credentials
        token, _pid, _vt = wa_credentials()
        ctx["wa_live"] = bool(token)
    except Exception:
        pass
    try:
        user = request.user
        if user.is_authenticated:
            from modules.communication.whatsapp import unread_count_for
            ctx["wa_unread"] = unread_count_for(user)
            ctx["wa_post_url"] = reverse("module_communication:wa_send")
            if getattr(user, "role", "") in {"admin", "super_admin", "ceo"}:
                from .models import HelpReachoutSettings
                ctx["wa_support_number"] = HelpReachoutSettings.load().whatsapp_number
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
    reports_menu = [r for r in REPORTS if sp.get(r.get("module"))]

    return {
        "reports_menu": reports_menu,
        "can_summary": has_access(user, "summary"),
        "can_students": has_access(user, "students"),
        "can_trends": has_access(user, "trends"),
        "can_payments": has_access(user, "payments"),
        "can_fee_structure": has_access(user, "fee_structure"),
        "can_fee_statements": has_access(user, "fee_statements"),
        "can_invoices": has_access(user, "invoices"),
        "can_income": has_access(user, "income"),
        "can_ledger": has_access(user, "ledger"),
        "can_daily": has_access(user, "daily"),
        "can_methods": has_access(user, "methods"),
        "can_exports": has_access(user, "export"),
        "can_permissions": has_access(user, "permissions"),
        "sidebar_perms": sp,
    }