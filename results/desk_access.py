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
from django.utils import timezone

#: Desk key -> the desk named in the message when a login opens it wrongly.
DESK_LABELS = {
    "finance": "the finance desk (fees, invoices and receipts)",
    "store": "the store desk (stock, purchases and issues)",
    "office": "the school office desk (learner and staff records, exams, "
              "library and mail)",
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


def school_must_renew(user):
    """True when the login's school is past its subscription.

    PlanLimitMiddleware sends an expired school to Payment Settings and blocks
    every other page. The renewal page must therefore stay open to every
    school login, or the desk gate and the plan gate bounce the reader between
    the two pages forever.
    """
    school = getattr(user, "school", None)
    if school is None:
        return False
    sub = getattr(school, "schoolsubscription", None)
    if sub is None:
        return False
    end = getattr(sub, "end_date", None)
    return (not getattr(sub, "is_active", True)) or (
        end is not None and end < timezone.localdate())


def _owns_another_desk(user):
    """True for the three specialist school logins: store, finance, kitchen.

    These jobs have their own pages. Every other school login (admin, teacher,
    staff, parent) keeps the office pages it already had.
    """
    from .portal import is_accountant, is_school_chef, is_store_manager

    try:
        return bool(is_accountant(user) or is_school_chef(user)
                    or is_store_manager(user))
    except Exception:  # a portal lookup must never break a page load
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
    if desk == "office":
        return not _owns_another_desk(user)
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


def refuse_desk(request, desk):
    """Send the signed-in login to its own page with the shared message.

    Shared by the view decorator and the office-page middleware, so a page
    guarded in either place refuses in exactly the same words.
    """
    home = desk_home_name(request.user)
    messages.error(
        request,
        "That page belongs to "
        f"{DESK_LABELS.get(desk, desk).lower()}. Your login opens "
        f"{HOME_LABELS.get(home, 'your own page').lower()}, so it "
        "was sent back there.",
    )
    return redirect(home)


#: School office pages: learner and staff records, attendance, exams,
#: timetable, grading, library, alumni, boardroom, mail and the calendar.
#: Record-changing pages are listed first. A login that owns the store,
#: finance or kitchen desk is sent back to its own page from every one.
OFFICE_PATHS = frozenset({
    # Records and setup (pages that create or change rows)
    "/school-admin/classes/add/",
    "/school-admin/exams/add/",
    "/streams/add/",
    "/subjects/add/",
    "/school-admin/teachers/add/",
    "/school-admin/export/",
    "/students/",
    "/teachers/",
    "/school-admin/classes/",
    "/academics/",
    "/academic-hub/",
    "/students/pdf/",
    # Attendance, exams, timetable and grading
    "/attendance/",
    "/attendance/list/export/excel/",
    "/attendance/list/export/pdf/",
    "/attendance/report/",
    "/examinations/",
    "/timetable/list/",
    "/grading/",
    "/grading/rules/",
    "/report-cards/students/",
    "/report-cards/print/",
    # Library desk
    "/modules/library/academic/",
    "/modules/library/analytics/",
    "/modules/library/catalog/",
    "/modules/library/checkout/",
    "/modules/library/digital/",
    "/modules/library/fines/",
    "/modules/library/kiosk/",
    "/modules/library/loans/",
    "/modules/library/reports/",
    "/modules/library/reports/annual.pdf",
    "/modules/library/reports/borrowings.xlsx",
    "/modules/library/reports/overdue.pdf",
    "/modules/library/reservations/",
    "/modules/library/resources/",
    "/modules/library/returns/",
    "/modules/library/settings/",
    # Alumni desk
    "/modules/alumni/alumni/",
    "/modules/alumni/alumni/create/",
    "/modules/alumni/analytics/",
    "/modules/alumni/engagement/",
    "/modules/alumni/fundraising/",
    "/modules/alumni/legacy/",
    "/modules/alumni/mentorship/",
    # Boardroom
    "/modules/boardroom/",
    "/modules/boardroom/new/",
    # Communication and mail
    "/communication/",
    "/modules/email/compose/",
    "/teacher/communication/",
    "/teacher/hr-services/",
    "/modules/communication/news/read/",
    "/modules/communication/news/read/bookmarks/",
    # Other office desks
    "/discipline/pdf/",
    "/teacher-attendance/export-pdf/",
    "/calendar/",
    "/calendar/events/",
    "/modules/transport/tracking/approximate/",
})

#: Area roots for the same office pages. A detail or edit URL under one of
#: these (``/modules/library/book/7/``, ``/modules/alumni/alumni/3/edit/``)
#: belongs to the office just as much as the list page, so the gate matches the
#: root and not only the exact path.
OFFICE_PREFIXES = (
    "/school-admin/classes/",
    "/school-admin/exams/",
    "/school-admin/teachers/",
    "/school-admin/export/",
    "/streams/",
    "/subjects/",
    "/students/",
    "/teachers/",
    "/academics/",
    "/academic-hub/",
    "/attendance/",
    "/examinations/",
    "/timetable/",
    "/grading/",
    "/report-cards/",
    "/modules/library/",
    "/modules/alumni/",
    "/modules/boardroom/",
    "/modules/communication/news/read/",
    "/modules/discipline/",
    "/communication/",
    "/teacher/communication/",
    "/teacher/hr-services/",
    "/discipline/",
    "/teacher-attendance/",
    "/calendar/",
)


def desk_required(desk, exempt=None):
    """Send a login that does not own this desk back to its own workspace.

    The redirect uses the login's own landing page, so a group store manager
    who types a finance URL lands on the group store page — never on a login
    screen, and never on somebody else's numbers.

    ``exempt`` is an optional callable for a page that serves an audience
    outside the desk, such as a parent on the Pay Fees page. It returns True
    for a login that may stay even though it has no finance rights.
    """

    def decorate(view):
        @wraps(view)
        @login_required
        def wrapper(request, *args, **kwargs):
            if can_open_desk(request.user, desk) or (
                    exempt is not None and exempt(request.user)):
                return view(request, *args, **kwargs)
            return refuse_desk(request, desk)

        return wrapper

    return decorate
