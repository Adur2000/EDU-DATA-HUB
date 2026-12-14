"""
EduData Hub role portals (Teacher / Parent / Student).

Extends the existing app in place:

* ``PortalBackend``       — authentication for school-code style logins
  (students: ``CODE:STUDENT-ID`` + student-ID password, parents:
  ``CODE:PHONE`` + phone password) on top of the stock ``ModelBackend``,
  so admin/teacher username logins keep working unchanged.
* ``provision_*`` helpers — create/link portal accounts (no password
  reset flows invented; credentials are managed by the school).
* ``portal_nav``          — role-specific sidebars built with ``reverse``
  guarded by ``NoReverseMatch`` so nav never 500s a dashboard.
* ``teacher_dashboard_data`` / ``parent_dashboard_data`` /
  ``student_dashboard_data`` — all dashboard numbers computed from the
  real models (Fee, FeeStructure, Result, Attendance, Timetable,
  DisciplineRecord, transport/sports modules). No hard-coded stats.

Every query is scoped to the user's school (multi-tenant isolation) and
to records the role is allowed to see (IDOR-safe by construction).
"""

from __future__ import annotations

import datetime
import re

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Avg, Count, Q, Sum
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .models import (
    Attendance,
    DisciplineRecord,
    Exam,
    Fee,
    FeeStructure,
    Invoice,
    LearningMaterial,
    Result,
    ResultPublication,
    SchoolClass,
    SchoolEvent,
    Student,
    Subject,
    Term,
    TimeSlot,
    Timetable,
)

User = get_user_model()

# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

def normalize_phone(raw):
    """Kenyan phone normalisation (same rules as the payments service)."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if digits.startswith("0"):
        digits = "254" + digits[1:]
    elif digits.startswith(("7", "1")):
        digits = "254" + digits
    if len(digits) == 12 and digits.startswith("254"):
        return digits
    return ""


def split_school_code(raw):
    """``CODE:identifier`` -> (code, identifier); plain values -> (None, raw)."""
    raw = (raw or "").strip()
    if ":" in raw:
        code, ident = raw.split(":", 1)
        return code.strip().upper(), ident.strip()
    return None, raw


def _greeting():
    h = timezone.localtime().hour
    if h < 12:
        return "Good morning"
    if h < 17:
        return "Good afternoon"
    return "Good evening"


def _current_term(school):
    today = timezone.localdate()
    return (
        Term.objects.filter(school=school, start_date__lte=today, end_date__gte=today).first()
        or Term.objects.filter(school=school).order_by("-start_date").first()
    )


def _fee_summary(school, students):
    """Real per-student fee position from the billing engine (Invoices).
    Kept as the shared entry point so every portal shows the same numbers."""
    return _real_fee_summary(school, students)


def _attendance_rate(qs):
    total = qs.count()
    if not total:
        return None
    present = qs.filter(status="Present").count()
    return round(present / total * 100, 1)


def _subject_averages(qs, limit=8):
    return [
        {"name": r["subject__name"] or "—", "avg": round(r["avg"] or 0, 1)}
        for r in qs.values("subject__name").annotate(avg=Avg("marks")).order_by("-avg")[:limit]
    ]


def _result_summary(qs, cohort_qs=None, show_position=False):
    """Term averages, grade-ish summary and (optional) position."""
    agg = qs.aggregate(avg=Avg("marks"), n=Count("id"))
    summary = {
        "count": agg["n"] or 0,
        "average": round(agg["avg"], 1) if agg["avg"] is not None else None,
        "position": None,
        "cohort_size": None,
        "exam_name": None,
    }
    if show_position:
        # Real class position: rank the student among classmates in the
        # latest exam their class actually sat (falls back to all-exam rank).
        student_id = qs.values_list("student_id", flat=True).first()
        latest_exam = (
            Result.objects.filter(student_id=student_id)
            .order_by("-exam__year", "-created_at")
            .values_list("exam_id", flat=True)
            .first()
            if student_id
            else None
        )
        pos_qs = None
        if latest_exam:
            pos_qs = Result.objects.filter(exam_id=latest_exam)
            student_class = Student.objects.filter(pk=student_id).values_list(
                "student_class_id", flat=True
            ).first()
            if student_class:
                pos_qs = pos_qs.filter(student__student_class_id=student_class)
                summary["exam_name"] = (
                    Exam.objects.filter(pk=latest_exam).values_list("name", flat=True).first()
                )
        elif cohort_qs is not None:
            pos_qs = cohort_qs
        if pos_qs is not None and summary["average"] is not None:
            per_student = pos_qs.values("student").annotate(avg=Avg("marks"))
            ranked = sorted(per_student, key=lambda r: (r["avg"] or 0), reverse=True)
            summary["cohort_size"] = len(ranked)
            for idx, r in enumerate(ranked, start=1):
                if r["student"] == student_id:
                    summary["position"] = idx
                    break
    return summary


def _real_fee_summary(school, students):
    """Real fee position per student from the school's billing engine:
    Invoice.grand_total (tuition + transport + other + brought forward)
    minus payments (Invoice.paid_amount plus any Fee records not on an
    invoice). Always returns real, non-negative outstanding amounts."""
    rows = []
    for s in students:
        agg = Invoice.objects.filter(student=s).aggregate(
            billed=Sum("grand_total"), paid=Sum("paid_amount"),
        )
        billed = agg["billed"] or 0
        paid = agg["paid"] or 0
        # Fee payments recorded outside invoices still count as paid
        # (invoice-linked fees are already inside Invoice.paid_amount).
        direct_paid = (
            Fee.objects.filter(student=s, invoice_id__isnull=True).aggregate(t=Sum("amount"))["t"]
            or 0
        )
        paid = paid + direct_paid
        expected = billed or 0
        outstanding = max(int(round(expected - paid)), 0)
        rows.append({
            "student": s,
            "expected": expected,
            "paid": paid,
            "balance": outstanding,
            "credit": max(int(round(paid - expected)), 0),
            "billed_total": billed,
        })
    return rows


# --------------------------------------------------------------------------
# 1. Authentication
# --------------------------------------------------------------------------

class PortalBackend(ModelBackend):
    """School-code portal login on top of the stock username backend.

    * ``CODE:STUDENT-ID`` + password == the student ID -> student portal
    * ``CODE:PHONE``     + password == the phone number -> parent portal
    Plain usernames still authenticate via the inherited ModelBackend path.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        code, ident = split_school_code(username or "")
        if not code:
            # Plain usernames belong to ModelBackend, which is listed first in
            # AUTHENTICATION_BACKENDS and has already tried this identifier by
            # the time this backend runs. Falling through to the inherited
            # implementation repeated the exact same password hash on every
            # sign-in (and again for each retry), roughly doubling the time a
            # login spent hashing. A school-code identifier uses the paths
            # below; anything else is simply not this backend's account.
            return None

        ident = ident.lstrip("+").strip()
        # ---- student ----
        student = Student.objects.filter(
            school__code__iexact=code, student_id__iexact=ident,
        ).select_related("user", "school").first()
        if (
            student and student.user
            and student.user.check_password(password)
            and self.user_can_authenticate(student.user)
        ):
            return student.user
        # ---- parent (link table only; phone-typed passwords normalised) ----
        phone = normalize_phone(ident)
        suffixes = {c[-9:] for c in (ident, phone) if len(c) >= 9} or {ident}
        q = Q()
        for s9 in suffixes:
            q |= Q(parent_phone__iendswith=s9)
        pw_candidates = {password}
        np = normalize_phone(password)
        if np:
            pw_candidates.add(np)
        linked = (
            Student.objects.filter(school__code__iexact=code).filter(q)
            .select_related("payment_parent_link__parent")
            .exclude(payment_parent_link__isnull=True)
        )
        for s in linked:
            user = s.payment_parent_link.parent
            if (
                any(user.check_password(p) for p in pw_candidates)
                and self.user_can_authenticate(user)
            ):
                return user
        return None


# --------------------------------------------------------------------------
# 2. Account provisioning (school-managed credentials)
# --------------------------------------------------------------------------

def student_login_username(student):
    """The username a student signs in with: SCHOOLCODE:STUDENTID.

    Single source of truth — provisioning, the admissions list and the student
    profile all read the login name from here.
    """
    return f"{(student.school.code or 'SCH').upper()}:{student.student_id}".upper()


def student_login_credentials(student):
    """What the school can hand a student: login name, issued password, state.

    state is one of
      missing  — no portal account yet (the password shown is what it will be)
      default  — account exists and still uses the issued Student ID password
      custom   — the student has changed it; only a reset restores the default
      inactive — the account exists but sign-in is blocked
    """
    user = student.user
    if user is None:
        state = "missing"
    elif not user.is_active:
        state = "inactive"
    elif user.must_change_password:
        state = "default"
    else:
        state = "custom"
    return {
        "username": user.username if user else student_login_username(student),
        "password": student.student_id if state in ("missing", "default") else "",
        "default_password": student.student_id,
        "state": state,
        "parent_phone": student.parent_phone or "",
    }


def provision_student_account(student, raw_password=None):
    """Create/link the student portal user. Password defaults to the student ID."""
    if student.user:
        user = student.user
    else:
        username = student_login_username(student)
        user, created = User.objects.get_or_create(
            username__iexact=username,
            defaults={
                "username": username,
                "role": "student",
                "school": student.school,
                "first_name": student.name.split(" ")[0],
                "last_name": " ".join(student.name.split(" ")[1:])[:150],
            },
        )
        if created:
            user.set_password(raw_password or student.student_id)
            # The default password IS the student ID — predictable, so the
            # first login must replace it (ForcePasswordChangeMiddleware
            # holds the user on the change-password page until then).
            user.must_change_password = True
            user.save(update_fields=["password", "must_change_password"])
        student.user = user
        student.save(update_fields=["user"])
    if raw_password:
        user.set_password(raw_password)
        user.save(update_fields=["password"])
    return user


def provision_parent_account(student, phone=None, raw_password=None):
    """Create/link the parent portal user (school code + phone as username).

    Safe to call repeatedly; the phone may live in Student.parent_phone or a
    modules.payments StudentParentLink — both are respected, nothing duplicated.
    """
    from modules.payments.models import StudentParentLink  # local import: no cycle

    phone = normalize_phone(phone or student.parent_phone or "")
    if not phone:
        raise ValueError("A parent phone number is required")
    username = f"{(student.school.code or 'SCH').upper()}:{phone}"
    # An existing link wins — never duplicate the OneToOne or repoint it.
    from modules.payments.models import StudentParentLink  # local import: no cycle
    link = StudentParentLink.objects.filter(student=student).select_related("parent").first()
    if link:
        user = link.parent
        if raw_password:
            user.set_password(raw_password)
            user.save(update_fields=["password"])
        return user
    user = User.objects.filter(username__iexact=username).first()
    if not user:
        # The default password IS the parent's phone number — predictable,
        # so the first login must replace it.
        user = User.objects.create_user(
            username=username,
            password=raw_password or phone,
            role="parent",
            school=student.school,
            must_change_password=True,
        )
    else:
        if user.role != "parent":
            user.role = "parent"
        if not user.school_id:
            user.school = student.school
        if raw_password:
            user.set_password(raw_password)
        user.save()
    StudentParentLink.objects.create(student=student, parent=user)
    if not (student.parent_phone or "").endswith(phone[-9:]):
        student.parent_phone = student.parent_phone or phone
        student.save(update_fields=["parent_phone"])
    return user


def provision_teacher_account(teacher, username, raw_password):
    """Teachers log in with whatever the school issues (username/password)."""
    parts = (teacher.full_name or "").split()
    first = parts[0][:150] if parts else ""
    last = " ".join(parts[1:])[:150]
    user, created = User.objects.get_or_create(
        username__iexact=username,
        defaults={
            "username": username,
            "role": "teacher",
            "school": teacher.school,
            "first_name": first,
            "last_name": last,
            "email": teacher.email or "",
        },
    )
    if created:
        user.set_password(raw_password)
        # Privacy: a first login must replace the admin-issued password.
        user.must_change_password = True
        user.save(update_fields=["password", "must_change_password"])
    elif not (user.first_name or user.last_name):
        user.first_name, user.last_name = first, last
        user.save(update_fields=["first_name", "last_name"])
    if teacher.user_id != user.pk:
        teacher.user = user
        teacher.save(update_fields=["user"])
    return user


# --------------------------------------------------------------------------
# 3. Navigation (never raises — items unresolvable for a role are dropped)
# --------------------------------------------------------------------------

def _r(name, **kw):
    try:
        return reverse(name, **kw)
    except NoReverseMatch:
        return None


def _items(rows):
    return [i for i in rows if i]


def _grp(items, group):
    """Tag nav items with their sidebar group (keeping order, never dropping)."""
    out = []
    for item in items:
        if item:
            item.setdefault("group", group)
        out.append(item)
    return out


# The role portals mirror the School Admin sidebar's six operating groups.
# Every existing label is assigned a home; anything introduced later without
# a mapping is preserved in a trailing "More" section instead of vanishing.
_PORTAL_LAYOUTS = {
    "teacher": [
        ("Academic & Admissions", (
            "Dashboard", "My Classes", "Marks Entry", "Upload Marks",
            "Results (Approved)", "Report Cards", "Exams", "Timetable",
            "Attendance", "Learning Material", "Analytics", "Academic Hub",
        )),
        ("Finance & Administration", (
            "Accountant Dashboard", "HR & Payroll", "ERP & Operations",
            "Tuition Management",
        )),
        ("Operations & Welfare", (
            "Library", "Sports & Clubs", "Discipline", "Accommodation",
            "Health & Medical", "Transport & Fleet", "Bus Tracker & ETA",
            "Track My Bus",
        )),
        ("Engagement & Community", (
            "Communication", "School Calendar", "News Centre", "Elections",
            "FunZone",
        )),
        ("System & Support", (
            "HR & Staff Services", "Settings",
        )),
    ],
    "parent": [
        ("Academic & Admissions", (
            "Family Dashboard", "My Children", "Results", "Attendance",
            "School Events",
        )),
        ("Finance & Administration", (
            "Fee Balance", "Make Payment", "Receipts",
        )),
        ("Operations & Welfare", (
            "Sports & Clubs", "Transport", "Track Bus", "Bus Tracker & ETA",
        )),
        ("Engagement & Community", (
            "Notifications", "Suggestions & Feedback", "Elections",
        )),
        ("System & Support", (
            "Help Centre",
        )),
    ],
    "student": [
        ("Academic & Admissions", (
            "Dashboard", "My Timetable", "My Results", "Exams", "Attendance",
        )),
        ("Finance & Administration", (
            "Fees",
        )),
        ("Operations & Welfare", (
            "Library", "Sports & Clubs", "Transport", "Track Bus & ETA",
        )),
        ("Engagement & Community", (
            "School Events", "Communication", "Elections",
        )),
        ("System & Support", (
            "My Account",
        )),
    ],
}


def _arrange_portal_nav(nav, role):
    """Reorder a role's nav into the shared operating groups.

    Only order and group labels change. Items not named by the layout are
    appended to a final section, so a new feature can never disappear.
    """
    layout = _PORTAL_LAYOUTS.get(role)
    if not layout:
        return nav
    remaining = [item for item in nav if item]
    ordered = []
    for group, labels in layout:
        for label in labels:
            index = next(
                (i for i, item in enumerate(remaining)
                 if item.get("label") == label),
                None,
            )
            if index is None:
                continue
            item = remaining.pop(index)
            item["group"] = group
            ordered.append(item)
    for item in remaining:
        item["group"] = "More"
        ordered.append(item)
    return ordered


def _locked(user, key, label, icon):
    """Nav item for a plan-locked module: routes to the upgrade page."""
    try:
        from .portal_modules import school_module_locked
        if school_module_locked(user, key):
            url = _locked_url(key)
            if url:
                return {"label": label, "icon": icon, "url": url, "locked": True, "key": key}
    except Exception:
        pass
    return None


def _locked_url(key):
    """URL of the Access-Denied page for a module key (None-safe)."""
    try:
        return reverse("module_locked", kwargs={"key": key})
    except NoReverseMatch:
        return None


def _perm_nav(user, key, perm_field, label, icon, url, lock_key, perms=None):
    """Nav item governed by the school-admin Staff Permissions card.

    The button always stays visible so the teacher can see every feature
    the school offers. When the admin has NOT granted the permission, the
    item is marked locked: clicking opens the Access-Denied popup (handled
    by the ``locked-link`` handler in portal_base) instead of navigating.

    ``perms``: a precomputed _sidebar_perms map. portal_nav passes one
    computed for the whole sidebar so each item doesn't re-query.
    """
    if url is None:
        return None
    granted = True
    if perms is not None:
        granted = bool(perms.get(key, False))
    elif user is not None:
        try:
            from .views import _sidebar_perms
            granted = bool(_sidebar_perms(user).get(key, False))
        except Exception:
            granted = True
    if granted:
        return {"label": label, "icon": icon, "url": url}
    locked_url = _locked_url(lock_key) or url
    return {"label": label, "icon": icon, "url": locked_url,
            "locked": True, "key": lock_key}


def _elections_nav_item(user, group=None):
    """The one Elections entry shared by the role portals.

    The feature matrix still owns the module switch; this helper only decides
    whether the role can see the entry at all.
    """
    try:
        from .election_portal import elections_available
        if not elections_available(user):
            return None
    except Exception:
        return None
    url = _r("portal_elections")
    if not url:
        return None
    item = {"label": "Elections", "icon": "🗳", "url": url}
    if group:
        item["group"] = group
    return item


def is_accountant(user):
    """True when this login is the school's Accountant (StaffRecord role).

    Finance *permissions* alone do not make someone an accountant: a bursar,
    a store keeper or a teacher who was given a fee grant keeps their own
    portal. Only the explicit Accountant staff role switches the account to
    the finance workspace, so an accountant never lands on a teaching hub.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return False
    if getattr(user, "role", "") in ("ceo", "super_admin", "admin"):
        return False
    record = getattr(user, "staff_record", None)
    if record is None:
        return False
    return (record.role or "").strip().lower() == "accountant"


#: StaffRecord roles that own the store desk. Deliberately only the roster
#: role "Store Manager": a "Store Keeper" is an ERP user governed by the
#: school admin's named-approver list, so recognising that title here would
#: quietly bypass the approval routing the admin set up.
STORE_ROLES = ("store manager", "stores manager")

#: StaffRecord roles that run the kitchen. The roster choice is "School Chef";
#: the two common spellings are accepted so an existing record needs no edit.
CHEF_ROLES = ("school chef", "head chef", "chef", "kitchen manager")


def is_school_chef(user):
    """True when this login is the school's Chef (StaffRecord role).

    The chef works inside the kitchen console only: menu, requisitions, meals,
    recipes, waste and reports. Assets, procurement and inventory stay with the
    store manager, so no ERP mode leaks into the chef's portal.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return False
    if getattr(user, "role", "") in ("ceo", "super_admin", "admin"):
        return False
    record = getattr(user, "staff_record", None)
    if record is None:
        return False
    return (record.role or "").strip().lower() in CHEF_ROLES


#: The kitchen tabs, in the order the chef works through a day. Each becomes a
#: row of the chef portal's ONE sidebar.
CHEF_KITCHEN_TABS = (
    ("today", "Today", "🍲"),
    ("menu", "Menu planner", "🗓"),
    ("requisitions", "Requisitions", "📋"),
    ("meals", "Meals served", "🍽"),
    ("recipes", "Recipes", "📖"),
    ("waste", "Waste log", "🗑"),
    ("reports", "Reports", "📈"),
)


def _funzone_item():
    """One shared FunZone row for every staff portal sidebar.

    Students and parents never get it: the backend gate refuses them even if
    they type the URL, and their role branches below never add this item.
    """
    url = _r("funzone:home")
    if not url:
        return []
    return [{"label": "FunZone", "icon": "gamepad", "url": url,
             "badge": "NEW", "group": "School life"}]


def _chef_nav():
    """The chef's portal: the kitchen console plus their school life.

    The kitchen tabs are real pages (``?section=kitchen&tab=...``), so each one
    is a sidebar row with a ``key`` the shell uses to light the open page. No
    ERP section appears: those are the store manager's.
    """
    base = _r("module_erp:dashboard") or ""
    kitchen = [
        {"label": label, "icon": icon,
         "url": f"{base}?section=kitchen&tab={key}", "key": key}
        for key, label, icon in CHEF_KITCHEN_TABS
    ]
    school = [
        {"label": "School Calendar", "icon": "calendar",
         "url": _r("school_calendar")},
        {"label": "Communication", "icon": "mail",
         "url": _r("teacher_communication")},
        {"label": "News Centre", "icon": "news",
         "url": _r("module_communication:news_home")},
    ]
    return (_grp(kitchen, "Kitchen")
            + _grp(_items(school) + _funzone_item(), "My school"))


def is_store_manager(user):
    """True when this login is the school's Store Manager (StaffRecord role).

    Like the accountant check, the explicit roster role is what counts: an ERP
    permission alone keeps a teacher or a bursar in their own portal.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return False
    if getattr(user, "role", "") in ("ceo", "super_admin", "admin"):
        return False
    record = getattr(user, "staff_record", None)
    if record is None:
        return False
    return (record.role or "").strip().lower() in STORE_ROLES


def _store_manager_nav():
    """The store manager's portal: the store desk plus their school life.

    The ERP sections are NOT listed here — the store dashboard adds them as
    workspace rows to this same sidebar (``portal_workspace``), so the portal
    has one navigation, not two.
    """
    # One "Store desk" group holds the overview, the ledger and the issues,
    # like the accountant's desk holds its own tabs. The ERP console is added
    # as the next group (see erp.views.erp_context), so the manager's work is
    # not split across two look-alike "Overview" headings.
    nav = _grp([
        {"label": "Store overview", "icon": "wallet",
         "url": _r("module_erp:store_dashboard")},
        {"label": "Stock ledger", "icon": "book",
         "url": _r("store_dashboard")},
        {"label": "Stock issues", "icon": "upload",
         "url": _r("store_stock_issues")},
    ], "Store desk")
    nav += _grp([
        {"label": "School Calendar", "icon": "calendar",
         "url": _r("school_calendar")},
        {"label": "Communication", "icon": "mail",
         "url": _r("teacher_communication")},
        {"label": "News Centre", "icon": "news",
         "url": _r("module_communication:news_home")},
    ] + _funzone_item(), "My school")
    return nav


def _accountant_nav():
    """The accountant's own portal: money plus their private school life.

    Deliberately short. An accountant does not teach, so no classes, lessons,
    marks, timetable or attendance appear here — only the finance dashboard,
    the school calendar, their private inbox and the news centre.
    """
    return _grp([
        {"label": "Accountant Dashboard", "icon": "wallet",
         "url": _r("accountant_dashboard")},
        {"label": "School Calendar", "icon": "calendar",
         "url": _r("school_calendar")},
        {"label": "Communication", "icon": "mail",
         "url": _r("teacher_communication")},
        {"label": "News Centre", "icon": "news",
         "url": _r("module_communication:news_home")},
    ] + _funzone_item(), "Overview")


def portal_nav(role, user=None):
    """Role-specific sidebar: list of {label, icon, url, badge?} dicts.

    The permission map is computed once for the whole sidebar; passing it
    into every _perm_nav keeps nav renders at one perms query instead of
    one per item.
    """
    nav = []
    # The Accountant role owns one explicit portal, whatever login role the
    # account carries ("staff" today, "teacher" where a staff record was made
    # from a teacher profile). Checked first so no teaching module can leak in.
    if user is not None and is_accountant(user):
        return _with_communication_badge(_accountant_nav(), user, role)
    # The Store Manager owns the store desk. Checked beside the accountant so
    # no teaching or finance module can leak into their sidebar.
    if user is not None and is_store_manager(user):
        return _with_communication_badge(_store_manager_nav(), user, role)
    # The Chef owns the kitchen console, and nothing else in ERP.
    if user is not None and is_school_chef(user):
        return _with_communication_badge(_chef_nav(), user, role)
    _perms = None
    if user is not None:
        try:
            from .views import _sidebar_perms as _sp
            _perms = _sp(user)
        except Exception:
            _perms = None
    if role == "teacher":
        hub = _r("teacher_dashboard") or ""
        nav = []
        # Overview — messages and notifications live together in one private
        # Communication page (never the school-wide admin inbox).
        nav += _grp([
            {"label": "Dashboard", "icon": "home", "url": _r("teacher_dashboard")},
            {"label": "Communication", "icon": "mail", "url": _r("teacher_communication")},
        ], "Overview")
        # Academics — every teaching surface, in the order a teacher works.
        nav += _grp([
            {"label": "My Classes", "icon": "users", "url": hub + "#classes"},
            _perm_nav(user, "upload", "can_upload_marks", "Marks Entry", "pencil",
                      _r("teacher_marks_entry"), "marks", perms=_perms),
            _perm_nav(user, "upload", "can_upload_marks", "Upload Marks", "file",
                      _r("upload_marks"), "marks", perms=_perms),
            _perm_nav(user, "results", "can_view_results", "Results (Approved)", "chart",
                      _r("teacher_marks_results"), "results", perms=_perms),
            _perm_nav(user, "results", "can_view_results", "Report Cards", "file",
                      _r("teacher_report_cards"), "results", perms=_perms),
            _perm_nav(user, "exams", "can_manage_exams", "Exams", "clipboard",
                      _r("manage_exams"), "exams", perms=_perms),
            _perm_nav(user, "timetable", "can_view_timetable", "Timetable", "calendar",
                      _r("timetable_grid"), "timetable", perms=_perms),
            {"label": "Learning Material", "icon": "book", "url": _r("teacher_materials")},
            _perm_nav(user, "analytics", "can_view_analytics", "Analytics", "trending",
                      _r("teacher_analytics"), "analytics", perms=_perms),
        ], "Academics")
        # An academic task opens the whole hub, not only the individual pages.
        if _perms and any(_perms.get(k) for k in (
                "upload", "results", "exams", "classes", "subjects",
                "streams", "analytics", "timetable")):
            nav += _grp([{"label": "Academic Hub", "icon": "book",
                          "url": _r("academic_hub")}], "Academics")
        # Attendance
        nav += _grp([
            _perm_nav(user, "attendance", "can_mark_attendance", "Attendance", "check-circle",
                      _r("teacher_attendance_tabs"), "attendance", perms=_perms),
        ], "Attendance")
        # School life
        school_life = [
            {"label": "School Calendar", "icon": "calendar", "url": _r("school_calendar")},
            {"label": "News Centre", "icon": "news", "url": _r("module_communication:news_home")},
            {"label": "Bus Tracker & ETA", "icon": "bus", "url": _r("module_transport:approximate_tracking")},
        ]
        election_item = _elections_nav_item(user)
        if election_item:
            school_life.append(election_item)
        for key, label, icon in (
            ("sports", "Sports & Clubs", "trophy"),
            ("discipline", "Discipline", "scale"),
            ("library", "Library", "library"),
        ):
            item = _locked(user, key, label, icon) if user else None
            if item is None:
                if key == "sports":
                    # Sports & Clubs opens the current EduSport workspace when
                    # the school's workspace is live; the classic page stays as
                    # the fallback so the entry never dead-ends.
                    from modules.edusport.access import school_workspace_url
                    dash = school_workspace_url(user) or _r("module_sports:dashboard")
                else:
                    dash = _r({"discipline": "module_discipline:dashboard",
                                "library": "module_library:dashboard"}[key])
                item = _perm_nav(user, key, f"can_access_{key}", label, icon,
                                 dash, key, perms=_perms)
            school_life.append(item)
        # Specialised task modules only appear when the teacher has the task.
        for key, label, icon, route in (
            ("accommodation", "Accommodation", "bed", "module_accommodation:bed_allocations"),
            ("health", "Health & Medical", "heart", "module_health:dashboard"),
        ):
            if _perms and _perms.get(key):
                school_life.append({"label": label, "icon": icon,
                                    "url": _r(route)})
        nav += _grp(school_life, "School life")
        # Finance / operations tasks (bursar, HR, transport, store manager)
        operations = []
        if _perms and (_perms.get("accountant") or _perms.get("fees")
                       or _perms.get("accounting")):
            operations.append({"label": "Accountant Dashboard", "icon": "wallet",
                               "url": _r("accountant_dashboard")})
        if _perms and _perms.get("hr"):
            operations.append({"label": "HR & Payroll", "icon": "briefcase",
                               "url": _r("payroll_runs")})
        if _perms and _perms.get("transport"):
            operations.append({"label": "Transport & Fleet", "icon": "bus",
                               "url": _r("module_transport:dashboard")})
        if _perms and (_perms.get("erp") or _perms.get("assets")):
            operations.append({"label": "ERP & Operations", "icon": "factory",
                               "url": _r("module_erp:dashboard")})
        if operations:
            nav += _grp(operations, "Operations")
        # Tuition Room: visible to every teacher. School admins run the admin
        # room; a teacher lands in the tutor view, and the item is marked
        # locked when the school has no active tuition subscription.
        tuition_item = None
        try:
            from .tuition_auth import entitlement_for, linked_tutor
            tuition_school = getattr(user, "school", None)
            entitled = bool(
                tuition_school is not None
                and entitlement_for(tuition_school).get("allowed")
            )
            # Mirror the tuition URL guard here, so the row never bounces:
            #   • a teacher in a full-school tenant needs a linked tutor profile
            #     (the guard sends them back to the teacher dashboard);
            #   • everyone else needs the school-level grant, unless the tenant
            #     bought tuition alone or is a linked tutor.
            from .tuition_auth import _MANAGER_ROLES
            role = getattr(user, "role", "") or ""
            school_is_tuition_only = (
                getattr(tuition_school, "tenant_mode", "full_school")
                == "tuition_only")
            try:
                is_linked_tutor = linked_tutor(user, tuition_school) is not None
            except Exception:
                is_linked_tutor = False
            is_admin = (bool(getattr(user, "is_superuser", False))
                        or role in ("admin", "ceo", "super_admin"))
            teacher_blocked = (role == "teacher" and not school_is_tuition_only
                               and not is_linked_tutor)
            can_open = bool(
                entitled
                and role in _MANAGER_ROLES
                and not teacher_blocked
                and (is_admin or is_linked_tutor or school_is_tuition_only
                     or bool((_perms or {}).get("tuition")))
            )
            if can_open:
                tuition_item = {"label": "Tuition Management", "icon": "wallet",
                                "url": _r("tuition_dashboard")}
            else:
                tuition_item = {
                    "label": "Tuition Management", "icon": "wallet",
                    "url": _r("tuition_access_denied"), "badge": "Locked",
                }
        except Exception:
            tuition_item = None
        if tuition_item:
            nav += _grp([tuition_item], "Tuition")
        # Staff and account
        nav += _grp([
            {"label": "HR & Staff Services", "icon": "briefcase", "url": _r("teacher_hr_services")},
            {"label": "Settings", "icon": "settings", "url": _r("teacher_settings")},
        ], "Staff and account")
    elif role == "staff":
        # Non-teaching staff: the light workspace grows with the task the
        # school assigned. Only granted modules are shown, so a librarian
        # sees Library while an accountant sees the Accountant Dashboard.
        nav = []
        nav += _grp([
            {"label": "Dashboard", "icon": "home", "url": _r("staff_dashboard")},
            {"label": "School Calendar", "icon": "calendar", "url": _r("school_calendar")},
            {"label": "Communication", "icon": "mail", "url": _r("teacher_communication")},
            {"label": "News Centre", "icon": "news", "url": _r("module_communication:news_home")},
            {"label": "Bus Tracker & ETA", "icon": "bus", "url": _r("module_transport:approximate_tracking")},
        ], "Overview")
        academics = []
        if _perms and any(_perms.get(k) for k in (
                "upload", "results", "exams", "classes", "subjects",
                "streams", "analytics", "timetable")):
            academics.append({"label": "Academic Hub", "icon": "book",
                              "url": _r("academic_hub")})
        if academics:
            nav += _grp(academics, "Academics")
        school_life = []
        for key, label, icon, route in (
            ("library", "Library", "library", "module_library:dashboard"),
            ("sports", "Sports & Clubs", "trophy", "module_sports:dashboard"),
            ("discipline", "Discipline", "scale", "module_discipline:dashboard"),
            ("accommodation", "Accommodation", "bed", "module_accommodation:bed_allocations"),
            ("health", "Health & Medical", "heart", "module_health:dashboard"),
        ):
            if _perms and _perms.get(key):
                school_life.append({"label": label, "icon": icon, "url": _r(route)})
        if school_life:
            nav += _grp(school_life, "School life")
        operations = []
        if _perms and (_perms.get("accountant") or _perms.get("fees")
                       or _perms.get("accounting")):
            operations.append({"label": "Accountant Dashboard", "icon": "wallet",
                               "url": _r("accountant_dashboard")})
        if _perms and _perms.get("hr"):
            operations.append({"label": "HR & Payroll", "icon": "briefcase",
                               "url": _r("payroll_runs")})
        if _perms and _perms.get("transport"):
            operations.append({"label": "Transport & Fleet", "icon": "bus",
                               "url": _r("module_transport:dashboard")})
        if _perms and (_perms.get("erp") or _perms.get("assets")):
            operations.append({"label": "ERP & Operations", "icon": "factory",
                               "url": _r("module_erp:dashboard")})
        if operations:
            nav += _grp(operations, "Operations")
    elif role == "parent":
        pay = _r("module_payments:parent_payment_home")
        # `group` keys drive the grouped sidebar sections in portal_base.
        # Uniform structure: every group has the same style (label + items),
        # no cards or duplicates — just clean, consistent nav buttons.
        nav = [
            {"label": "Family Dashboard", "icon": "⌂", "url": _r("parent_dashboard"), "group": "Child"},
            {"label": "My Children", "icon": "👨‍👩‍👧", "url": _r("parent_dashboard") + "#children", "group": "Child"},
            {"label": "Results", "icon": "📊", "url": _r("parent_results"), "group": "Academic"},
            {"label": "Attendance", "icon": "✅", "url": _r("parent_dashboard") + "#academics", "group": "Academic"},
            {"label": "School Events", "icon": "📅", "url": _r("parent_dashboard") + "#events", "group": "Academic"},
            {"label": "Fee Balance", "icon": "💰", "url": pay or (_r("parent_dashboard") + "#finance"), "group": "Finance"},
            {"label": "Make Payment", "icon": "📲", "url": pay, "group": "Finance"},
            {"label": "Receipts", "icon": "🧾", "url": _r("parent_fee_statement") or (pay or "#"), "group": "Finance"},
            {"label": "Sports & Clubs", "icon": "🏅", "url": _r("module_sports:parent_view"), "group": "School Life"},
            {"label": "Transport", "icon": "🚌", "url": _r("parent_dashboard") + "#transport", "group": "School Life"},
            {"label": "Track Bus", "icon": "🛰", "url": _r("module_transport:parent_tracking"), "group": "School Life"},
            {"label": "Bus Tracker & ETA", "icon": "⏱", "url": _r("module_transport:approximate_tracking"), "group": "School Life"},
            {"label": "Notifications", "icon": "🔔", "url": _r("parent_communication"), "group": "School Life"},
            {"label": "Suggestions & Feedback", "icon": "💬", "url": _r("parent_feedback"), "group": "School Life"},
            {"label": "Help Centre", "icon": "❓", "url": _r("module_documentation:help_home"), "group": "School Life"},
        ]
        election_item = _elections_nav_item(user, "School Life")
        if election_item:
            nav.append(election_item)
    elif role == "student":
        # Badges mirror the dashboard: fee balance and papers in this term.
        fee_badge = exam_badge = ""
        student = getattr(user, "student_profile", None) if user is not None else None
        if student is not None:
            try:
                balance = _fee_summary(student.school, [student])[0].get("balance") or 0
                if balance:
                    fee_badge = f"KES {int(balance):,}"
            except Exception:  # noqa: BLE001
                fee_badge = ""
            try:
                term = _current_term(student.school)
                papers = Exam.objects.filter(school=student.school, is_active=True)
                if term:
                    papers = papers.filter(term=term)
                if not papers.exists():
                    papers = Exam.objects.filter(school=student.school, is_active=True)
                if papers.count():
                    exam_badge = f"{papers.count()} new"
            except Exception:  # noqa: BLE001
                exam_badge = ""
        nav = [
            {"label": "Dashboard", "icon": "home", "url": _r("student_dashboard")},
            {"label": "My Timetable", "icon": "calendar", "url": _r("student_dashboard") + "#timetable"},
            {"label": "My Results", "icon": "chart", "url": _r("student_results")},
            {"label": "Exams", "icon": "clipboard", "url": _r("student_exams"), "badge": exam_badge},
            {"label": "Attendance", "icon": "check-circle", "url": _r("student_dashboard") + "#attendance"},
            {"label": "Fees", "icon": "wallet", "url": _r("student_fees"), "badge": fee_badge},
            {"label": "Library", "icon": "book", "url": _r("student_library")},
            {"label": "Sports & Clubs", "icon": "trophy", "url": _r("module_sports:student_view")},
            {"label": "Transport", "icon": "bus", "url": _r("student_dashboard") + "#transport"},
            {"label": "Track Bus & ETA", "icon": "bus", "url": _r("module_transport:approximate_tracking")},
            {"label": "School Events", "icon": "calendar", "url": _r("student_dashboard") + "#events"},
            {"label": "Communication", "icon": "mail", "url": _r("student_communication")},
            {"label": "My Account", "icon": "user", "url": _r("student_dashboard") + "#account"},
        ]
        election_item = _elections_nav_item(user)
        if election_item:
            nav.append(election_item)

    # Driver Tracking Mode entry point — only shown to accounts linked to an
    # active Driver record (one cheap existence query for staff/teachers).
    if role in ("teacher", "staff") and user is not None:
        try:
            from modules.transport.models import Driver

            if Driver.objects.filter(user=user, status="active").exists():
                nav.append({
                    "label": "Track My Bus",
                    "icon": "bus",
                    "url": _r("module_transport:driver_tracking"),
                    "group": "School life",
                })
        except Exception:
            pass
    if role in ("teacher", "staff", "admin"):
        nav += _funzone_item()
    return _items(_arrange_portal_nav(_with_communication_badge(nav, user, role), role))


def unread_notifications(user):
    try:
        return user.notifications.filter(is_read=False).count()
    except Exception:
        return 0


def unread_communication_count(user):
    """New private messages + unread notices for the user's Communication row.

    Counts every message posted to one of the user's conversations since they
    last opened it (ignoring their own messages), plus the unread in-app
    notifications. Two queries and cached for 30 s, so the sidebar badge never
    costs a per-conversation lookup on every page render.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return 0
    from django.core.cache import cache

    key = f"comm_unread:{user.pk}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    total = 0
    try:
        from modules.communication.models import (
            ConversationMember,
            Message,
            Notification,
        )
        school_id = getattr(user, "school_id", None)
        memberships = ConversationMember.objects.filter(
            user=user, conversation__is_active=True,
        )
        if school_id:
            memberships = memberships.filter(conversation__school_id=school_id)
        rows = list(memberships.values("conversation_id", "last_seen"))
        if rows:
            condition = Q()
            for row in rows:
                part = Q(conversation_id=row["conversation_id"])
                if row["last_seen"]:
                    part &= Q(created_at__gt=row["last_seen"])
                condition |= part
            total += (
                Message.objects.filter(condition, is_deleted=False)
                .exclude(sender=user)
                .count()
            )
        total += Notification.objects.filter(user=user, is_read=False).count()
    except Exception:  # noqa: BLE001 — a badge must never break a page
        total = 0
    cache.set(key, total, 30)
    return total


def request_portal_nav(request, role, user):
    """``portal_nav`` once per request.

    The portal shell context processor and the view both render the sidebar,
    so the role nav (including the student fee/paper badges) used to be built
    twice on every portal page. The request is the natural cache scope.
    """
    if request is None:
        return portal_nav(role, user)
    cached = getattr(request, "_portal_nav_cache", None)
    if cached is None:
        cached = portal_nav(role, user)
        request._portal_nav_cache = cached
    return cached


def _communication_inbox_url(role):
    if role == "parent":
        return _r("parent_communication")
    if role == "student":
        return _r("student_communication")
    return _r("teacher_communication")


def _with_communication_badge(nav, user, role):
    """Flag the portal's Communication row with the number of new messages.

    The badge appears as soon as the user lands after login, so nobody has to
    open the Communication tab to discover a new message or notice.
    """
    if not nav or user is None:
        return nav
    try:
        count = unread_communication_count(user)
    except Exception:  # noqa: BLE001
        return nav
    if not count:
        return nav
    inbox = (_communication_inbox_url(role) or "").rstrip("/")
    if not inbox:
        return nav
    for item in nav:
        url = (item.get("url") or "").split("#")[0].rstrip("/")
        if url == inbox and not item.get("badge"):
            item["badge"] = f"{count} new"
    return nav


# --------------------------------------------------------------------------
# 4. TEACHER dashboard data (scoped to the teacher's own classes/subjects)
# --------------------------------------------------------------------------

def teacher_for_user(user):
    if getattr(user, "role", None) != "teacher":
        return None
    t = getattr(user, "teacher", None)  # reverse OneToOne (Teacher.user)
    if t:
        return t
    if user.email:
        from .models import Teacher
        return Teacher.objects.filter(email__iexact=user.email, school=user.school).first()
    return None


def teacher_dashboard_data(user):
    from .models import Teacher

    teacher = teacher_for_user(user)
    school = getattr(teacher, "school", None) or user.school
    today = timezone.localdate()
    weekday = today.strftime("%A")
    data = {
        "teacher": teacher,
        "school": school,
        "greeting": _greeting(),
        "today": today,
        "weekday": weekday,
        "term": _current_term(school),
    }

    # --- classes the teacher owns (SchoolClass.teacher) ---
    classes = (
        SchoolClass.objects.filter(teacher=teacher, school=school)
        .select_related("stream")
        if teacher else SchoolClass.objects.none()
    )
    # --- plus classes the timetable assigns to them ---
    taught_rows = (
        Timetable.objects.filter(teacher=teacher, school=school)
        .select_related("class_obj", "class_obj__stream", "stream", "subject", "timeslot")
        if teacher else Timetable.objects.none()
    )
    class_ids = set(classes.values_list("id", flat=True)) | set(taught_rows.values_list("class_obj_id", flat=True))
    my_classes = list(
        SchoolClass.objects.filter(id__in=class_ids, school=school).select_related("stream")
    )
    # Two grouped queries instead of a student list plus an attendance count
    # per class; a teacher with a dozen classes was paying ~30 queries on the
    # first page they open every morning.
    class_sizes = dict(
        Student.objects.filter(student_class_id__in=class_ids)
        .values_list("student_class_id")
        .annotate(n=Count("id"))
    )
    class_attendance = {
        row["student__student_class_id"]: row
        for row in Attendance.objects.filter(student__student_class_id__in=class_ids)
        .values("student__student_class_id")
        .annotate(total=Count("id"), present=Count("id", filter=Q(status="Present")))
    }
    data["my_classes"] = []
    for c in my_classes:
        att_row = class_attendance.get(c.id)
        att_rate = (
            round(att_row["present"] / att_row["total"] * 100, 1)
            if att_row and att_row["total"] else None
        )
        data["my_classes"].append({
            "obj": c,
            "label": str(c),
            "count": class_sizes.get(c.id, 0),
            "attendance": att_rate,
        })

    # --- today's schedule ---
    slots = TimeSlot.objects.filter(school=school).order_by("start_time")
    todays = [t for t in taught_rows if t.timeslot.day == weekday]
    todays.sort(key=lambda t: t.timeslot.start_time)
    data["schedule"] = [
        {
            "start": t.timeslot.start_time.strftime("%H:%M"),
            "end": t.timeslot.end_time.strftime("%H:%M"),
            "subject": t.subject.name,
            "class": str(t.class_obj),
            "room": t.room or "—",
            "class_id": t.class_obj_id,
        }
        for t in todays
    ]

    # --- KPIs ---
    class_students = Student.objects.filter(student_class_id__in=class_ids, school=school)
    att_qs = Attendance.objects.filter(student__in=class_students, date=today)
    data["kpis"] = {
        "classes_today": len({t.class_obj_id for t in todays}),
        "lessons_today": len(todays),
        "students": class_students.count(),
        "attendance_rate": _attendance_rate(Attendance.objects.filter(student__in=class_students)),
        "attendance_today": _attendance_rate(att_qs),
        "attendance_unmarked": class_students.count() - att_qs.count() if class_students.exists() else 0,
    }

    # --- action center ---
    actions = []
    if data["kpis"]["attendance_unmarked"] > 0:
        actions.append({
            "priority": "high", "label": f"{data['kpis']['attendance_unmarked']} students need attendance today",
            "url": _r("teacher_attendance_tabs") or _r("mark_attendance"),
        })
    if data["kpis"]["attendance_rate"] is not None and data["kpis"]["attendance_rate"] < 85:
        actions.append({"priority": "medium", "label": f"Class attendance is {data['kpis']['attendance_rate']}% — review absences", "url": _r("teacher_attendance_tabs") or _r("attendance_list")})
    open_discipline = DisciplineRecord.objects.filter(
        school=school, status="Open",
        student__student_class_id__in=class_ids,
    ).select_related("student") if class_ids else DisciplineRecord.objects.none()
    for d in open_discipline[:3]:
        actions.append({"priority": "medium", "label": f"Follow up: {d.student.name} — {d.offence}", "url": _r("module_discipline:dashboard") or _r("discipline_management")})
    pending_results = Result.objects.filter(school=school, is_submitted=False).count()
    if pending_results:
        actions.append({"priority": "high", "label": f"{pending_results} results awaiting submission", "url": _r("teacher_marks_entry") or _r("upload_marks")})
    if teacher:
        schemes = None
        try:
            from modules.curriculum.models import SchemeOfWork
            schemes = SchemeOfWork.objects.filter(teacher=teacher, status="draft").count()
        except Exception:
            schemes = None
        if schemes:
            actions.append({"priority": "low", "label": f"{schemes} scheme(s) still in draft", "url": _r("module_curriculum:teacher_dashboard")})
    data["actions"] = actions

    # --- recent discipline records across my classes (for the dashboard card) ---
    data["recent_discipline"] = (
        DisciplineRecord.objects.filter(
            school=school, student__student_class_id__in=class_ids,
        ).select_related("student").order_by("-incident_date", "-id")[:5]
        if class_ids else []
    )

    # --- subject performance across my classes (real results) ---
    res = Result.objects.filter(school=school, student__student_class_id__in=class_ids)
    data["subject_avg"] = _subject_averages(res)
    data["recent_results"] = (
        res.select_related("student", "subject", "exam").order_by("-created_at")[:6]
    )

    # --- materials / events ---
    data["materials"] = LearningMaterial.objects.filter(school=school).order_by("-created_at")[:5]
    data["events"] = SchoolEvent.objects.filter(
        school=school, event_date__gte=timezone.now(),
    ).order_by("event_date")[:4]
    data["notifications"] = (
        user.notifications.select_related("school").order_by("-created_at")[:6] if user.is_authenticated else []
    )
    data["unread"] = unread_notifications(user)

    # --- HR & Staff Services card (real records only, never fabricated) ---
    try:
        from . import hr_feedback, hr_leave
        from .models import LeaveRequest

        data["hr_summary"] = hr_feedback.status_summary(
            school, submitted_by=user, source_portal="teacher_portal"
        )
        data["hr_pending_leaves"] = LeaveRequest.objects.filter(
            user=user, status="pending"
        ).count()
        data["hr_unread"] = hr_feedback.unread_responses(user)
        data["hr_balances"] = hr_leave.balances(user)[:3]
    except Exception:
        data["hr_summary"] = {}
        data["hr_pending_leaves"] = 0
        data["hr_unread"] = 0
        data["hr_balances"] = []
    return data


# --------------------------------------------------------------------------
# 5. PARENT dashboard data (strictly the linked children)
# --------------------------------------------------------------------------

def parent_children(user):
    """Every child linked to this parent account (link table first, then phone)."""
    from modules.payments.models import StudentParentLink

    children = list(Student.objects.filter(payment_parent_link__parent=user).select_related(
        "school", "student_class", "student_class__stream", "user",
    ).distinct())
    if not children and user.school_id:
        phone = normalize_phone(user.username)
        if phone:
            # Phone fallback stays inside the parent's own school: the same
            # number can belong to parents at two different schools.
            children = list(Student.objects.filter(
                school_id=user.school_id, parent_phone__endswith=phone[-9:],
            ).select_related(
                "school", "student_class", "student_class__stream", "user",
            ))
    return children


def _child_snapshot(school, child):
    results = Result.objects.filter(student=child, school=school).select_related("subject", "exam")
    exam_ids = list(results.values_list("exam_id", flat=True).distinct())
    cohort = Result.objects.filter(school=school, exam_id__in=exam_ids) if exam_ids else None
    att = Attendance.objects.filter(student=child)
    fees = _fee_summary(school, [child])[0]
    return {
        "student": child,
        "results_summary": _result_summary(results, cohort, show_position=True),
        "subject_avg": _subject_averages(results, limit=6),
        "attendance_rate": _attendance_rate(att),
        "attendance_counts": {
            "present": att.filter(status="Present").count(),
            "absent": att.filter(status="Absent").count(),
            "late": att.filter(status="Late").count(),
        },
        "fees": fees,
        "fee_structure": (
            FeeStructure.objects.filter(
                school=school, student_class=child.student_class, is_active=True,
            ).order_by("-academic_year", "-id").first()
        ),
        "discipline": DisciplineRecord.objects.filter(student=child).order_by("-incident_date")[:4],
        "sports": child.sports_memberships.filter(status="active").select_related("team") if hasattr(child, "sports_memberships") else [],
        "clubs": child.club_memberships.filter(status="active").select_related("club") if hasattr(child, "club_memberships") else [],
        "transport": child.bus_assignments.select_related("route", "vehicle", "stop").first() if hasattr(child, "bus_assignments") else None,
        "recent_results": results.select_related("subject", "exam").order_by("-created_at")[:6],
    }


def parent_dashboard_data(user, selected_student_id=None):
    school = user.school
    children = parent_children(user)
    school_obj = children[0].school if children else school
    data = {
        "greeting": _greeting(),
        "today": timezone.localdate(),
        "children": children,
        "term": _current_term(school_obj),
        "school": school_obj,
    }
    if not children:
        return data

    child = None
    if selected_student_id:
        child = next((c for c in children if c.student_id == selected_student_id), None)
    child = child or children[0]
    data["child"] = child
    data["snap"] = _child_snapshot(child.school, child)

    snaps = [data["snap"]] if child is children[0] else []
    # Lightweight rollups for the child cards (avoid N+1 heavy work).
    card_data = []
    for c in children:
        if c.pk == child.pk:
            card_data.append({"student": c, "attendance": data["snap"]["attendance_rate"], "balance": data["snap"]["fees"]["balance"]})
        else:
            att = _attendance_rate(Attendance.objects.filter(student=c))
            fees = _fee_summary(c.school, [c])[0]
            card_data.append({"student": c, "attendance": att, "balance": fees["balance"]})
    data["cards"] = card_data

    data["events"] = SchoolEvent.objects.filter(
        school=child.school, event_date__gte=timezone.now(),
    ).order_by("event_date")[:5]
    data["announcements"] = (
        user.notifications.select_related("school").order_by("-created_at")[:6] if user.is_authenticated else []
    )
    data["unread"] = unread_notifications(user)

    # --- Suggestions & Feedback card (the parent's own records only) ---
    try:
        from . import hr_feedback

        feedback_summary = hr_feedback.status_summary(
            school_obj, submitted_by=user, source_portal="parent_portal"
        )
        data["feedback_summary"] = feedback_summary
        data["feedback_unread"] = hr_feedback.unread_responses(user)
        data["feedback_recent"] = feedback_summary["recent"]
    except Exception:
        data["feedback_summary"] = {}
        data["feedback_unread"] = 0
        data["feedback_recent"] = []
    return data


# --------------------------------------------------------------------------
# 6. STUDENT dashboard data (strictly own records)
# --------------------------------------------------------------------------

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]

def student_dashboard_data(user):
    student = getattr(user, "student_profile", None)
    if not student:
        return None
    school = student.school
    today = timezone.localdate()
    weekday = today.strftime("%A")
    data = {
        "student": student,
        "school": school,
        "greeting": _greeting(),
        "today": today,
        "weekday": weekday,
        "term": _current_term(school),
    }

    # class group = same class + stream
    peers = Student.objects.filter(school=school, student_class=student.student_class)
    data["class_size"] = peers.count()

    # timetable for my class/stream
    rows = Timetable.objects.filter(
        school=school, class_obj=student.student_class,
    ).select_related("subject", "teacher", "timeslot", "class_obj__stream")
    if student.student_class and student.student_class.stream_id:
        rows = rows.filter(Q(stream_id=student.student_class.stream_id) | Q(class_obj__stream__isnull=True))
    todays = [t for t in rows if t.timeslot.day == weekday]
    todays.sort(key=lambda t: t.timeslot.start_time)
    now_t = timezone.localtime().time()
    data["schedule"] = []
    for t in todays:
        status = "done" if t.timeslot.end_time < now_t else ("now" if t.timeslot.start_time <= now_t <= t.timeslot.end_time else "upcoming")
        data["schedule"].append({
            "start": t.timeslot.start_time.strftime("%H:%M"),
            "end": t.timeslot.end_time.strftime("%H:%M"),
            "subject": t.subject.name,
            "teacher": (t.teacher.full_name or "") if t.teacher else "",
            "room": t.room or "—",
            "status": status,
        })
    data["week_rows"] = [
        {
            "day": t.timeslot.day,
            "start": t.timeslot.start_time.strftime("%H:%M"),
            "subject": t.subject.name,
            "room": t.room or "—",
        }
        for t in sorted(
            rows,
            key=lambda x: (
                (DAYS.index(x.timeslot.day) if x.timeslot.day in DAYS else 99),
                x.timeslot.start_time,
            ),
        )
    ][:30]

    # compact Mon–Fri strip for the "This week" card
    _day_counts = {}
    for _row in data["week_rows"]:
        _day_counts[_row["day"]] = _day_counts.get(_row["day"], 0) + 1
    data["week_days"] = [
        {"day": d[:3], "full": d, "count": _day_counts.get(d, 0)} for d in DAYS
    ]

    # KPIs — attendance window is the current term when the school has one
    term = data.get("term")
    att_all = Attendance.objects.filter(student=student)
    att = att_all
    attendance_scope = "All year"
    if term and term.start_date and term.end_date:
        att = att_all.filter(date__gte=term.start_date, date__lte=term.end_date)
        attendance_scope = term.name
        if not att.exists():
            # Nothing recorded inside the term window yet — show the full
            # history, labelled honestly instead of a blank 0%.
            att, attendance_scope = att_all, "All year"
    data["attendance_scope"] = attendance_scope
    # One aggregate for the whole attendance card (it used to run five).
    att_counts = att.aggregate(
        total=Count("id"),
        present=Count("id", filter=Q(status="Present")),
        absent=Count("id", filter=Q(status="Absent")),
        late=Count("id", filter=Q(status="Late")),
    )
    att_total = att_counts["total"] or 0
    data["kpis"] = {
        "classes_today": len({s["subject"] for s in data["schedule"]}),
        "attendance_rate": (
            round(att_counts["present"] / att_total * 100, 1) if att_total else None
        ),
        "attendance_counts": {
            "present": att_counts["present"],
            "absent": att_counts["absent"],
            "late": att_counts["late"],
        },
        "attendance_total": att_total,
    }
    data["attendance_term"] = term

    # exams — the school's active papers for this term (no timetable model
    # exists, so the list carries the exam + term/year rather than a date).
    exams = Exam.objects.filter(school=school, is_active=True)
    exams_fallback = False
    if term:
        exams = exams.filter(term=term)
    if not exams.exists():
        exams = Exam.objects.filter(school=school, is_active=True)
        exams_fallback = True
    data["exams"] = list(exams.order_by("-year", "-id")[:4])
    data["exams_count"] = exams.count()
    data["exams_fallback"] = exams_fallback
    data["exam_rows"] = [
        {
            "name": e.name,
            "year": e.year,
            "max_score": e.max_score,
            "term": e.term.name if e.term else "",
            "chip": (e.term.name.replace("Term ", "T") if e.term else str(e.year)),
            "chip_sub": "Term" if e.term else "Year",
        }
        for e in data["exams"]
    ]

    # results — published report cards only (never unpublished marks)
    data["report"] = None
    data["results_published"] = False
    data["report_exam"] = None
    data["term_label"] = term.name if term else ""
    if student.student_class:
        try:
            from .report_cards import build_report_card_context, latest_published_exam

            # The newest exam actually published to this class — never the
            # newest exam overall, which could still be awaiting publication.
            exam = latest_published_exam(student)
            if exam is not None:
                card = build_report_card_context(student, exam, school)
                if card and card.get("rows"):
                    data["results_published"] = True
                    data["report"] = card
                    data["report_exam"] = exam
                    data["term_label"] = card.get("term_label") or data["term_label"]
                    _code = card.get("overall_pl") or ""
                    # A–E systems read as "Grade B"; CBC codes read better as
                    # their full name (ME1 → Meeting Expectations).
                    data["grade_label"] = (
                        f"Grade {_code}" if 0 < len(_code) <= 2
                        else (card.get("overall_label") or _code)
                    )
        except Exception:  # noqa: BLE001 — a missing card never breaks the dashboard
            data["report"] = None

    # library — own loans, reservations and unpaid fines (module is optional)
    data["library"] = {"loans": [], "loan_count": 0, "unpaid_fines": 0,
                       "reservations": 0, "fine_count": 0}
    try:
        from modules.library.models import BookFine, BookLoan, BookReservation

        loans = BookLoan.objects.filter(student=student, status="borrowed") \
            .select_related("copy__book").order_by("due_date", "borrowed_at")
        fines = BookFine.objects.filter(student=student, status="unpaid") \
            .aggregate(total=Sum("amount"), n=Count("id"))
        data["library"] = {
            "loans": list(loans[:3]),
            "loan_count": loans.count(),
            "unpaid_fines": fines["total"] or 0,
            "fine_count": fines["n"] or 0,
            "reservations": BookReservation.objects.filter(
                student=student, status__in=["waiting", "ready"]).count(),
        }
    except Exception:  # noqa: BLE001 — library module not installed
        pass

    # fees (own) + the paid percentage the student card shows
    data["fees"] = _fee_summary(school, [student])[0]
    fees = data["fees"]
    fees["paid_pct"] = (
        int(round(100 * float(fees["paid"]) / float(fees["expected"])))
        if fees.get("expected") else (100 if not fees.get("balance") else 0)
    )
    fees["is_clear"] = not fees.get("balance")

    # identity bits the header and cards reuse
    name_parts = (student.name or "").split()
    data["first_name"] = name_parts[0] if name_parts else ""
    data["initials"] = "".join(p[0] for p in name_parts[:2]).upper() or "🎓"
    data["stream"] = getattr(student.student_class, "stream", None) if student.student_class else None

    # school life
    data["discipline_count"] = DisciplineRecord.objects.filter(student=student, status="Open").count()
    data["sports"] = student.sports_memberships.filter(status="active").select_related("team")[:6]
    data["clubs"] = student.club_memberships.filter(status="active").select_related("club")[:6]
    data["transport"] = student.bus_assignments.select_related("route", "vehicle", "stop").first()
    data["events"] = SchoolEvent.objects.filter(school=school, event_date__gte=timezone.now()).order_by("event_date")[:5]
    data["materials"] = LearningMaterial.objects.filter(school=school).order_by("-created_at")[:5]
    data["notifications"] = user.notifications.select_related("school").order_by("-created_at")[:6]
    data["unread"] = unread_notifications(user)
    return data
