"""Which school-level desk a login may open.

The school desks are separate jobs:

* the **finance** desk (fees, invoices, receipts, fee structure) belongs to the
  accountant and to anyone the school admin granted money permissions,
* the **store** desk (stock, purchases, consumption, adjustments) belongs to
  the store manager and to anyone granted the store module or ERP & Operations.

A login that owns one desk must not open another desk's pages by typing the
URL. Group personas are the common case — a group store manager or chef who
deep-links ``/fees/report/`` — but the same check protects a campus login, and
it never removes a right the school admin granted on purpose.

The views keep their own row-level scoping (every query is filtered by the
request's school); this module only decides *whose desk* the page is.
"""

from __future__ import annotations

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

#: Desk key -> the desk named in the message when a login opens it wrongly.
DESK_LABELS = {
    "finance": "the finance desk (fees, invoices and receipts)",
    "store": "the store desk (stock, purchases and issues)",
}

#: Landing page name -> the page named in the message the login gets back.
HOME_LABELS = {
    "accountant_dashboard": "the finance desk",
    "module_erp:store_dashboard": "the store desk",
    "module_erp:chef_home": "the kitchen console",
    "group_store": "the group store page",
    "group_finance": "the group finance page",
    "group_kitchen": "the group kitchen page",
    "group_console": "the group overview",
    "dashboard": "your dashboard",
}


def _is_school_admin(user):
    role = (getattr(user, "role", "") or "").strip().lower()
    if role in ("ceo", "admin", "super_admin", "school admin"):
        return True
    from .group_access import is_group_head

    return is_group_head(user)


def _finance_rights(user):
    """Money permissions: the accountant role, or a grant from the admin."""
    from .portal import is_accountant

    try:
        if is_accountant(user):
            return True
    except Exception:
        pass
    from .views import _sidebar_perms

    perms = _sidebar_perms(user) or {}
    return bool(perms.get("accountant") or perms.get("fees")
                or perms.get("accounting"))


def _store_rights(user):
    """Store permissions: the store manager role, or a granted ERP module."""
    from .portal import is_store_manager

    try:
        if is_store_manager(user):
            return True
    except Exception:
        pass
    from .utils.permissions import has_access
    from .views import has_perm_flag

    try:
        if has_access(user, "store", "view"):
            return True
    except Exception:
        pass
    try:
        return bool(has_perm_flag(user, "can_access_erp")
                    or has_perm_flag(user, "can_manage_assets"))
    except Exception:
        return False


def can_open_desk(user, desk):
    """True when this login may open that desk's pages."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if _is_school_admin(user):
        return True
    if desk == "finance":
        return _finance_rights(user)
    if desk == "store":
        return _store_rights(user)
    return False


def desk_home_name(user):
    """The page this login owns, used when it opens another desk.

    A campus store manager is sent back to the store desk, a campus accountant
    to the finance desk and a campus chef to the kitchen — not to a generic
    staff hub, and never to the page they just tried to open.
    """
    from .group_access import group_for, group_home_name

    if group_for(user) is not None:
        return group_home_name(user)
    from .portal import is_accountant, is_school_chef, is_store_manager

    try:
        if is_school_chef(user):
            return "module_erp:chef_home"
        if is_store_manager(user):
            return "module_erp:store_dashboard"
        if is_accountant(user):
            return "accountant_dashboard"
    except Exception:
        pass
    return "dashboard"


def desk_required(desk):
    """Send a login that does not own this desk back to its own workspace.

    The redirect uses the login's own landing page, so a group store manager
    who types a finance URL lands on the group store page — never on a login
    screen, and never on somebody else's numbers.
    """

    def decorate(view):
        @wraps(view)
        @login_required
        def wrapper(request, *args, **kwargs):
            if can_open_desk(request.user, desk):
                return view(request, *args, **kwargs)
            home = desk_home_name(request.user)
            messages.error(
                request,
                "That page belongs to "
                f"{DESK_LABELS.get(desk, desk).lower()}. Your login opens "
                f"{HOME_LABELS.get(home, 'your own page').lower()}, so it "
                "was sent back there.",
            )
            return redirect(home)

        return wrapper

    return decorate
