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
from django.urls import Resolver404, resolve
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


#: Whole apps that are the school office. Every page whose URL resolves into
#: one of these namespaces is gated, so a new list, detail or edit page in the
#: library, alumni or boardroom app needs no change here to stay closed to the
#: store, finance and kitchen logins.
OFFICE_NAMESPACES = frozenset({
    "module_library",
    "module_alumni",
    "module_boardroom",
    "module_curriculum",
    "module_discipline",
})

#: App namespaces that are not the school office: the desks a specialist
#: login may use, plus platform and public areas. This is an allowlist of
#: exceptions. Any other namespace — including a brand-new app area — is
#: treated as office, so a new office page is closed to the store, finance and
#: kitchen logins without a code change. Add a name here only when the area
#: is not office records.
NON_OFFICE_NAMESPACES = frozenset({
    "admin",
    "admissions_public",
    "edusport",
    "onboarding",
    "website",
    "module_accommodation",
    "module_admissions",
    "module_billing",
    "module_communication",
    "module_documentation",
    "module_email",
    "module_erp",
    "module_example",
    "module_health",
    "module_payments",
    "module_promotion",
    "module_sms",
    "module_sports",
    "module_transport",
    # Staff recreation is for every staff login, not office records: a store
    # manager or chef keeps FunZone beside their own desk.
    "funzone",
})


def is_office_namespace(namespace):
    """True when a URL namespace belongs to the school office.

    A known office app is office. A listed exception is not. Anything else is
    office by default: a new app area that nobody has classified must stay
    closed to the specialist desks rather than silently open.
    """
    if not namespace:
        return False
    if namespace in OFFICE_NAMESPACES:
        return True
    return namespace not in NON_OFFICE_NAMESPACES

#: Office pages inside an app that also serves other desks (mail and news
#: are shared with the Control Tower). Matched as ``namespace:url_name`` so a
#: same-named page elsewhere is not caught.
OFFICE_QUALIFIED_NAMES = frozenset({
    "module_communication:dashboard",
    "module_email:compose",
    "module_transport:approximate_tracking",
})

#: Private school-life pages that every school role keeps, specialist desks
#: included: the calendar, the shared Communication page and the News Centre
#: reader. They are not office records, so the office gate lets them through.
SHARED_SCHOOL_LIFE_NAMES = frozenset({
    "school_calendar",
    "calendar_events",
    "teacher_communication",
})

SHARED_SCHOOL_LIFE_QUALIFIED = frozenset({
    "module_communication:news_home",
    "module_communication:news_bookmarks",
    "module_communication:news_detail",
    "module_communication:news_toggle_bookmark",
})

#: School-side pages in the results app, matched by URL name as well as by
#: path. A name is more stable than a path: it survives a moved URL, and it
#: covers a detail route such as ``edit_student`` without a second entry.
OFFICE_URL_NAMES = frozenset({
    # Dashboards and records
    "dashboard",
    "class_list", "add_class", "edit_class", "class_dashboard",
    "academics", "academic_hub",
    "student_list", "students", "add_student", "student_detail",
    "student_id_format", "edit_student", "delete_student",
    "download_students_pdf",
    "teacher_list", "teachers", "add_teacher", "teacher_detail",
    "edit_teacher", "delete_teacher", "teacher_history",
    "export_selection_page", "id_cards",
    "stream_list", "add_stream", "delete_stream",
    "subject_list", "add_subject", "delete_subject",
    # Attendance, exams, timetable and grading
    "attendance", "attendance_list", "attendance_list_excel",
    "attendance_list_pdf", "attendance_report", "mark_attendance",
    "examinations", "create_exam", "manage_exams", "exam_history",
    "add_exam", "add_result", "upload_marks", "download_marks_template",
    "school_admin_templates", "upload_summary", "upload_history_file",
    "timetable_list", "timetable_grid", "add_timetable", "move_timetable",
    "auto_schedule", "edit_timetable_breaks",
    "timeslot_list", "add_timeslot", "edit_timeslot", "delete_timeslot",
    "grading_home", "grading_rules_view",
    "report_cards_bulk_students", "report_cards_bulk_print",
    "report_cards_export_pdf", "report_cards_export_xlsx",
    "teacher_attendance", "export_teacher_attendance_pdf",
    "teacher_attendance_tabs", "teacher_self_attendance",
    "teacher_student_attendance",
    "admin_attendance_overview", "admin_weekly_attendance",
    "admin_marks_entry", "admin_marks_batch_action",
    "admin_marks_bulk_approve", "admin_publish_results",
    "admin_publish_confirm", "admin_send_notifications",
    "admin_retry_notifications", "admin_unpublish",
    # Teacher workspace, communication and discipline
    "teacher_materials", "teacher_material_download",
    "teacher_marks_entry", "teacher_marks_results",
    "teacher_report_cards", "teacher_report_card_pdf",
    "teacher_report_card_zip", "teacher_report_card_print",
    "teacher_report_cards_export_pdf", "teacher_report_cards_export_xlsx",
    "teacher_hr_services",
    "communication", "discipline_pdf", "update_discipline_status",
    "upload_material", "download_material",
    # School-admin setup pages
    "admin_teacher_workload", "admin_staff_permissions",
    "admin_activity_log", "update_teacher_permissions",
    "bulk_update_teacher_permissions", "bulk_update_staff_permissions",
})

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
    "/teacher/hr-services/",
    # Other office desks
    "/discipline/pdf/",
    "/teacher-attendance/export-pdf/",
    "/modules/transport/tracking/approximate/",
})

#: Area roots for the same office pages. A detail or edit URL under one of
#: these (``/modules/library/book/7/``, ``/modules/alumni/alumni/3/edit/``)
#: belongs to the office just as much as the list page, so the gate matches the
#: root and not only the exact path.
OFFICE_PREFIXES = (
    "/school-admin/",
    "/classes/",
    "/exams/",
    "/streams/",
    "/subjects/",
    "/timeslots/",
    "/students/",
    "/teachers/",
    "/academics/",
    "/academic-hub/",
    "/attendance/",
    "/examinations/",
    "/timetable/",
    "/grading/",
    "/report-cards/",
    "/results/summary/",
    "/upload-material/",
    "/teacher/",
    "/teacher-attendance/",
    "/modules/library/",
    "/modules/alumni/",
    "/modules/boardroom/",
    "/modules/discipline/",
    "/modules/transport/tracking/",
    "/communication/",
    "/discipline/",
)


def is_office_path(path):
    """True when this URL is a school office page.

    The URL is resolved first, so the gate follows the URL name and the app
    namespace instead of a hand-kept path list:

    * every page in the library, alumni and boardroom apps is office,
    * ``module_communication:news_detail`` and its siblings are office even
      though the news app also serves the Control Tower,
    * the results names in ``OFFICE_URL_NAMES`` are office, whatever path
      they are mounted on.

    The path sets stay as a fallback for a URL that does not resolve (a 404
    still gets the desk message) and for pages mounted outside the resolver.
    """
    try:
        match = resolve(path)
    except Resolver404:
        match = None
    if match is not None:
        qualified = (f"{match.namespace}:{match.url_name}"
                     if match.namespace else match.url_name)
        # Shared school-life pages are for every role; check them first, or
        # the /teacher/ and /calendar/ prefixes below would refuse them.
        if (qualified in SHARED_SCHOOL_LIFE_QUALIFIED
                or qualified in SHARED_SCHOOL_LIFE_NAMES
                or match.url_name in SHARED_SCHOOL_LIFE_NAMES):
            return False
        # A brand-new app area has no entry in any list here. Fail closed:
        # an office page must never be open just because nobody classified it.
        if is_office_namespace(match.namespace):
            return True
        if qualified in OFFICE_QUALIFIED_NAMES:
            return True
        if not match.namespace and match.url_name in OFFICE_URL_NAMES:
            return True
    return path in OFFICE_PATHS or path.startswith(OFFICE_PREFIXES)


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
