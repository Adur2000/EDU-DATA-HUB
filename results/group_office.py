"""Group head-office data: the whole portfolio in one place.

A group login (head office, group accountant, group store manager, group chef)
works across every campus of its :class:`SchoolGroup`. This module gathers the
figures those desks show — enrolment, staffing, attendance, academic averages,
fee collection, balances, alerts and navigation — from every campus together.

All figures come from grouped queries (one per metric across the group, never
one per campus), so the head-office pages stay constant as a group grows.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Avg, Count, Min, Q, Sum
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .group_access import campus_queryset, group_for
from .models import (
    Attendance,
    AuditLog,
    Fee,
    Invoice,
    Result,
    ResultApproval,
    SchoolClass,
    StaffRecord,
    Stream,
    Student,
    StudentTransfer,
    Teacher,
    TeacherAttendance,
    Term,
    Timetable,
    User,
)
from .portal import is_accountant, is_school_chef, is_store_manager

#: A campus below this attendance rate (last 30 days) is flagged for attention.
ATTENDANCE_TARGET = 85.0
ATTENDANCE_DAYS = 30
#: Outstanding above this share of what was billed is flagged for attention.
OUTSTANDING_ALERT_PCT = 20.0


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def money_short(value):
    """KES 18,400,000 → "18.4M" (the form used on the head-office cards)."""
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    if abs(amount) >= 1_000_000:
        return f"{amount / 1_000_000:.1f}M"
    if abs(amount) >= 1_000:
        return f"{amount / 1_000:.0f}K"
    return f"{amount:.0f}"


def _rate(part, whole):
    if not whole:
        return None
    return round(part * 100.0 / whole, 1)


def _counts(queryset, field="school_id"):
    return {row[field]: row["n"] for row in
            queryset.values(field).annotate(n=Count("id"))}


def _office_campuses(group):
    """The group's campuses, loaded once per group object/request.

    Report helpers and the page shell all need the same campus list. Memoising
    it on the group instance avoids reloading the same schools for every
    helper while keeping each request's data fresh.
    """
    cached = getattr(group, "_office_campuses", None)
    if cached is None:
        cached = list(campus_queryset(group))
        group._office_campuses = cached
    return cached


def _sums(queryset, field, value_field):
    return {row[field]: row["value"] or Decimal("0") for row in
            queryset.values(field).annotate(value=Sum(value_field))}


def group_or_none(request):
    """The request's group, or ``None`` for a login that is not group staff."""
    return group_for(getattr(request, "user", None))


def persona(user):
    """Which head-office desk this login runs."""
    role = (getattr(user, "role", "") or "").lower()
    if role == "group_admin":
        # The role alone is not a head office: the login must be linked to a
        # group (see group_access.is_group_head).
        return "head" if group_for(user) is not None else "none"
    if (role in ("ceo", "super_admin", "admin", "school admin")
            or getattr(user, "is_superuser", False)):
        return "head"
    try:
        if is_accountant(user):
            return "accountant"
        if is_store_manager(user):
            return "store"
        if is_school_chef(user):
            return "chef"
    except Exception:
        pass
    # A group member with any other role (teacher, secretary, bursar) runs a
    # campus desk, not the head office. Defaulting to "head" here showed the
    # whole portfolio to those logins.
    return "none"


def initials(user):
    first = (getattr(user, "first_name", "") or "").strip()
    last = (getattr(user, "last_name", "") or "").strip()
    if first or last:
        return f"{first[:1]}{last[:1]}".upper() or "GH"
    name = (getattr(user, "username", "") or "GH").strip()
    return name[:2].upper()


def term_label(group):
    """The term the group is in now, e.g. "Term 3, 2026"."""
    today = date.today()
    term = (Term.objects
            .filter(school__group=group, start_date__isnull=False,
                    end_date__isnull=False,
                    start_date__lte=today, end_date__gte=today)
            .select_related("academic_year")
            .first())
    if term is not None:
        year = term.academic_year.name if term.academic_year_id else today.year
        return f"{term.name}, {year}"
    month = today.month
    number = 1 if month <= 4 else 2 if month <= 8 else 3
    return f"Term {number}, {today.year}"


# ---------------------------------------------------------------------------
# Portfolio metrics
# ---------------------------------------------------------------------------
def campus_metrics(group, start=None, end=None, attendance_days=ATTENDANCE_DAYS):
    """One row per campus with headcount, attendance, scores and money.

    Returns ``(rows, totals)``. Every figure is a grouped query, so the cost is
    independent of how many campuses the group runs.

    ``start``/``end`` restrict attendance, results and money to that period
    (inclusive); headcount stays current. Without dates the dashboard's
    30-day attendance window applies, unless ``attendance_days`` is ``None``,
    which reports all time.
    """
    campuses = _office_campuses(group)
    ids = [school.pk for school in campuses]
    if not ids:
        return [], {
            "campuses": 0, "students": 0, "teachers": 0, "staff": 0,
            "collected": Decimal("0"), "billed": Decimal("0"),
            "outstanding": Decimal("0"), "attendance_pct": None,
            "score": None, "collection_pct": None, "overdue_count": 0,
            "pending_approvals": 0, "present": 0, "attendance_records": 0,
        }

    today = date.today()

    students = _counts(Student.objects.filter(school_id__in=ids))
    teachers = _counts(Teacher.objects.filter(school_id__in=ids))
    staff = _counts(StaffRecord.objects.filter(school_id__in=ids))

    attendance_qs = Attendance.objects.filter(student__school_id__in=ids)
    fees_qs = Fee.objects.cash().filter(school_id__in=ids)
    invoices_qs = Invoice.objects.filter(school_id__in=ids)
    results_qs = Result.objects.filter(school_id__in=ids)
    if start is not None:
        attendance_qs = attendance_qs.filter(date__gte=start)
        fees_qs = fees_qs.filter(date_paid__date__gte=start)
        invoices_qs = invoices_qs.filter(created_at__date__gte=start)
        results_qs = results_qs.filter(created_at__date__gte=start)
    if end is not None:
        attendance_qs = attendance_qs.filter(date__lte=end)
        fees_qs = fees_qs.filter(date_paid__date__lte=end)
        invoices_qs = invoices_qs.filter(created_at__date__lte=end)
        results_qs = results_qs.filter(created_at__date__lte=end)
    if start is None and end is None and attendance_days is not None:
        attendance_qs = attendance_qs.filter(
            date__gte=today - timedelta(days=attendance_days))

    collected = _sums(fees_qs, "school_id", "amount")
    billed = _sums(invoices_qs, "school_id", "grand_total")
    outstanding = _sums(invoices_qs, "school_id", "balance")

    attendance_rows = (attendance_qs
                       .values("student__school_id")
                       .annotate(total=Count("id"),
                                 present=Count("id", filter=Q(status__in=("Present", "Late")))))
    attendance = {row["student__school_id"]: row for row in attendance_rows}

    score_rows = (results_qs.values("school_id")
                  .annotate(avg=Avg("marks"), n=Count("id")))
    scores = {row["school_id"]: row for row in score_rows}

    overdue_rows = (invoices_qs
                    .filter(balance__gt=0, due_date__lt=today)
                    .values("school_id")
                    .annotate(n=Count("id"), amount=Sum("balance")))
    overdue = {row["school_id"]: row for row in overdue_rows}

    approval_rows = (ResultApproval.objects
                     .filter(status="pending", result__school_id__in=ids)
                     .values("result__school_id").annotate(n=Count("id")))
    approvals = {row["result__school_id"]: row["n"] for row in approval_rows}

    totals = {
        "campuses": len(campuses), "students": 0, "teachers": 0, "staff": 0,
        "collected": Decimal("0"), "billed": Decimal("0"),
        "outstanding": Decimal("0"), "present": 0, "attendance_records": 0,
        "score_sum": 0.0, "score_n": 0, "overdue_count": 0,
        "pending_approvals": 0,
    }

    rows = []
    for school in campuses:
        att = attendance.get(school.pk)
        att_pct = _rate(att["present"], att["total"]) if att else None
        score = scores.get(school.pk)
        over = overdue.get(school.pk)
        row = {
            "school": school,
            "students": students.get(school.pk, 0),
            "teachers": teachers.get(school.pk, 0),
            "staff": staff.get(school.pk, 0),
            "collected": collected.get(school.pk, Decimal("0")),
            "billed": billed.get(school.pk, Decimal("0")),
            "outstanding": outstanding.get(school.pk, Decimal("0")),
            "attendance_pct": att_pct,
            "attendance": f"{att_pct:.0f}%" if att_pct is not None else "—",
            "score_value": float(score["avg"]) if score else None,
            "score": f"{score['avg']:.1f}" if score else "—",
            "overdue_count": over["n"] if over else 0,
            "overdue_amount": over["amount"] if over else Decimal("0"),
            "pending_approvals": approvals.get(school.pk, 0),
        }
        row["collected_short"] = money_short(row["collected"])
        row["outstanding_short"] = money_short(row["outstanding"])
        row["outstanding_pct"] = _rate(float(row["outstanding"]), float(row["billed"]))
        row["collection_pct"] = _rate(float(row["collected"]), float(row["billed"]))
        row["status"], row["alerts"] = _status(row)
        rows.append(row)

        for key in ("students", "teachers", "staff", "overdue_count",
                    "pending_approvals"):
            totals[key] += row[key]
        for key in ("collected", "billed", "outstanding"):
            totals[key] += row[key]
        if att:
            totals["present"] += att["present"]
            totals["attendance_records"] += att["total"]
        if score:
            totals["score_sum"] += float(score["avg"]) * score["n"]
            totals["score_n"] += score["n"]

    totals["attendance_pct"] = _rate(totals["present"], totals["attendance_records"])
    totals["collection_pct"] = _rate(float(totals["collected"]), float(totals["billed"]))
    totals["score"] = (round(totals["score_sum"] / totals["score_n"], 1)
                       if totals["score_n"] else None)
    return rows, totals


def _status(row):
    """On track / Watch / Critical, plus the reasons behind a flag."""
    alerts = []
    if row["attendance_pct"] is not None and row["attendance_pct"] < ATTENDANCE_TARGET:
        alerts.append("attendance")
    if (row["outstanding_pct"] is not None
            and row["outstanding_pct"] >= OUTSTANDING_ALERT_PCT):
        alerts.append("fees")
    if row["overdue_count"]:
        alerts.append("overdue")
    if row["pending_approvals"]:
        alerts.append("approvals")
    if len(alerts) >= 3:
        return "Critical", alerts
    if alerts:
        return "Watch", alerts
    return "On track", alerts


def attention_items(rows):
    """The "needs attention across campuses" list, worst first."""
    items = []

    def _campus_url(name, school):
        try:
            base = reverse(name)
        except NoReverseMatch:
            return "#"
        return f"{base}?campus={school.pk}"

    for row in rows:
        school = row["school"]
        if row["attendance_pct"] is not None and row["attendance_pct"] < ATTENDANCE_TARGET:
            items.append({
                "tone": "red", "icon": "check", "campus": school.name,
                "text": (f"Attendance is {row['attendance']}, below the "
                         f"{ATTENDANCE_TARGET:.0f}% target"),
                "action": "Open", "url": _campus_url("admin_attendance_overview", school),
                "weight": 4,
            })
        if row["overdue_count"]:
            items.append({
                "tone": "amber", "icon": "receipt", "campus": school.name,
                "text": (f"{row['overdue_count']} invoice"
                         f"{'' if row['overdue_count'] == 1 else 's'} overdue · "
                         f"KES {row['outstanding_short']} outstanding"),
                "action": "Accountant", "url": _campus_url("accountant_dashboard", school),
                "weight": 3,
            })
        elif (row["outstanding_pct"] is not None
              and row["outstanding_pct"] >= OUTSTANDING_ALERT_PCT):
            items.append({
                "tone": "amber", "icon": "calc", "campus": school.name,
                "text": (f"KES {row['outstanding_short']} outstanding "
                         f"({row['outstanding_pct']:.0f}% of billed)"),
                "action": "Accountant", "url": _campus_url("accountant_dashboard", school),
                "weight": 2,
            })
        if row["pending_approvals"]:
            items.append({
                "tone": "green", "icon": "hub", "campus": school.name,
                "text": (f"{row['pending_approvals']} result sheet"
                         f"{'' if row['pending_approvals'] == 1 else 's'} awaiting approval"),
                "action": "Approve", "url": _campus_url("approval_dashboard", school),
                "weight": 3,
            })
    items.sort(key=lambda item: -item["weight"])
    return items[:6]


def scope_context(request, group):
    """(chosen campus or None, select options, label) for the top-bar scope."""
    campuses = _office_campuses(group)
    raw = (request.GET.get("campus") or "").strip()
    chosen = None
    if raw.isdigit():
        chosen = next((school for school in campuses if school.pk == int(raw)), None)
    options = [{"pk": school.pk, "name": school.name, "code": school.code,
                "selected": bool(chosen and chosen.pk == school.pk)}
               for school in campuses]
    label = (chosen.name if chosen
             else f"All campuses ({len(campuses)})")
    return chosen, options, label


def group_reports_menu(group):
    """The school admin's report list, for the head office's Reports menu.

    Only reports whose module the group plan includes are offered, and every
    link carries ``?campus=`` on the group export view so the whole group (or
    the campus in scope) is exported rather than whatever campus the session
    happens to be pinned to.
    """
    from .report_exports import REPORTS

    enabled = set(group.plan.modules or []) if group.plan_id else None
    menu = []
    for report in REPORTS:
        if enabled is not None and report.get("module") not in enabled:
            continue
        menu.append({
            "key": report["key"], "label": report["label"],
            "icon": report["icon"], "dated": bool(report.get("dated")),
        })
    return menu


def campus_actions(school):
    """One-click hand-off from a collective page to that campus's action desk.

    The aggregate pages report across campuses; changing anything happens on
    the campus's own admin/accountant desk, exactly as a school admin would.
    The link carries ``?campus=`` so GroupCampusMiddleware pins that campus.
    """
    if school is None:
        return []
    actions = []
    for name, label in (("school_admin_dashboard", "Open school admin"),
                        ("accountant_dashboard", "Open accountant")):
        try:
            url = f"{reverse(name)}?campus={school.pk}"
        except NoReverseMatch:
            continue
        actions.append({"label": label, "url": url})
    return actions


#: One action strip per collective page — the buttons the school admin has on
#: the same surface (add a learner, add a teacher or member of staff, issue the
#: next admission number, record a fee, create an exam). Each opens the real
#: school-admin tool pinned to the campus in scope, so a group head can create
#: and change records, not only read them. Labels are short: the strip sits
#: above the page content on every head-office page.
SURFACE_ACTIONS = {
    "overview": (
        ("Add student", "add_student", True),
        ("Add teacher", "add_teacher", False),
        ("Add staff and logins", "teachers_and_staff", False),
        ("Student ID numbers", "student_id_format", False),
    ),
    "students": (
        ("Add student", "add_student", True),
        ("Student ID numbers", "student_id_format", False),
        ("Campus register", "student_list", False),
        ("Admissions Centre", "module_admissions:overview", False),
    ),
    "staff": (
        ("Add teacher", "add_teacher", True),
        ("Add staff and logins", "teachers_and_staff", False),
        ("Teacher records", "teacher_history", False),
        ("Staff permissions", "admin_staff_permissions", False),
    ),
    "academics": (
        ("Create exam", "add_exam", True),
        ("Exam results", "exam_history", False),
        ("Exam approval", "approval_dashboard", False),
        ("Upload summary", "upload_summary", False),
    ),
    "attendance": (
        ("Attendance records", "attendance_list", True),
        ("Attendance report", "attendance_report", False),
        ("Weekly attendance", "admin_weekly_attendance", False),
        ("Teachers attendance", "teacher_attendance", False),
    ),
    "finance": (
        ("Record fee", "add_fee", True),
        ("Fee defaulters", "defaulters", False),
        ("Daily collections", "daily_collections", False),
        ("Accountant desk", "accountant_dashboard", False),
    ),
    "reports": (
        ("Open school admin", "school_admin_dashboard", True),
        ("Exam results", "exam_history", False),
        ("Analytics", "analytics_dashboard", False),
    ),
    "members": (
        ("Add staff and logins", "teachers_and_staff", True),
        ("Staff permissions", "admin_staff_permissions", False),
        ("School admin", "school_admin_dashboard", False),
    ),
    "audit": (
        ("Activity log", "admin_activity_log", True),
        ("Staff permissions", "admin_staff_permissions", False),
        ("School admin", "school_admin_dashboard", False),
    ),
}


def page_actions(active_key, campus):
    """Campus-pinned action buttons for one head-office page.

    ``campus`` is the campus chosen in the scope bar. When the head office is
    looking at every campus at once there is no single campus to write to, so
    the buttons render disabled and the strip asks for a campus instead of
    silently guessing one.
    """
    actions = []
    for label, target, primary in SURFACE_ACTIONS.get(active_key, ()):
        try:
            base = reverse(target)
        except NoReverseMatch:
            continue
        actions.append({
            "label": label,
            "url": (f"{base}?campus={campus.pk}" if campus is not None else ""),
            "primary": primary,
            "needs_campus": campus is None,
        })
    return actions


def group_home_url(user):
    """The page this group login calls home: its own desk, not the overview."""
    from .group_access import group_home_name

    try:
        return reverse(group_home_name(user))
    except NoReverseMatch:
        return reverse("group_console")


def shell(request, group, active_nav, campus=None):
    """Shared context for every group head-office page (nav, scope, top bar)."""
    chosen, options, label = scope_context(request, group)
    campus = campus or chosen or getattr(request, "group_campus", None)
    enabled = set((group.plan.modules or [])) if group.plan_id else None
    return {
        "group": group,
        "nav_sections": nav_sections(request.user, campus, active_nav, enabled),
        "active_nav": active_nav,
        "scope_options": options,
        "scope_school": chosen,
        "scope_label": label,
        "scope_count": len(options),
        "term_label": term_label(group),
        "initials": initials(request.user),
        "persona": persona(request.user),
        "campus_count": len(options),
        "active_campus": campus,
        # Only when one campus is explicitly in scope: the button names the
        # desk it opens, so it must never silently point at a different campus.
        "campus_actions": campus_actions(chosen),
        # The school admin's own action buttons for this surface, pinned to the
        # campus in scope (disabled until a campus is chosen).
        "page_actions": page_actions(active_nav, chosen),
        # The campus chosen in the scope bar (blank for the whole group), for
        # links that must carry the reporting scope rather than the session's
        # pinned campus — the head-office reports exports.
        "scope_pk": chosen.pk if chosen is not None else "",
        "reports_menu": group_reports_menu(group),
        # The brand and the breadcrumb go to this login's own desk, so a
        # persona never lands on a page it may not open.
        "group_home_url": group_home_url(request.user),
    }


#: The campus-wide records the school admin dashboard opens from its main
#: buttons. With a campus in scope each button opens that campus's desk; with
#: All campuses it opens the group's collective page for the same records
#: (the fifth column), so the buttons never go dead or silently pick a school.
QUICK_ACTIONS = (
    ("analytics", "Analytics", "chart", "analytics_dashboard",
     "group_analytics"),
    ("exam-results", "Exam Results", "hub", "exam_history",
     "group_exam_results"),
    ("teacher-records", "Teacher Records", "users", "teacher_history",
     "group_staff"),
    ("attendance-records", "Attendance Records", "check", "attendance_list",
     "group_attendance?tab=students"),
    ("elections", "Elections", "scale", "election_list", "election_list"),
    ("upload-summary", "Upload Summary", "upload", "upload_summary",
     "group_academics#uploads"),
    ("exam-approval", "Exam Approval", "shield", "approval_dashboard",
     "group_academics#approvals"),
)


def group_url_for(group_target, fallback=""):
    """Resolve a group destination that may carry ``?query`` and ``#anchor``.

    The quick actions name the group page that shows the same desk, and some
    of them need a tab (``group_attendance?tab=students``) or a card
    (``group_academics#approvals``). Both are kept here so a button always
    lands on the list it names instead of the top of a hub page.
    """
    name, _, anchor = group_target.partition("#")
    path, _, query = name.partition("?")
    try:
        url = reverse(path)
    except NoReverseMatch:
        url = fallback
    if query:
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}{query}"
    if anchor:
        url = f"{url}#{anchor}"
    return url


def quick_actions(group, campus):
    """Main-dashboard actions: one campus's desk, or the whole group's page."""
    actions = []
    for key, label, icon, target, group_target in QUICK_ACTIONS:
        try:
            base = reverse(target)
        except NoReverseMatch:
            continue
        group_url = group_url_for(group_target, base)
        campus_url = f"{base}?campus={campus.pk}" if campus is not None else ""
        actions.append({
            "key": key, "label": label, "icon": icon, "base": base,
            "group_url": group_url,
            "url": campus_url or group_url,
            "title": (f"Opens {campus.name}" if campus is not None
                      else "Shows all campuses"),
        })
    return actions


#: Performance bands used by the distribution card (marks out of 100).
LEVEL_BANDS = (("Excellent", 80, 101), ("Good", 60, 80),
               ("Average", 40, 60), ("Weak", 0, 40))


def portfolio_charts(group, campus=None, start=None, end=None):
    """Chart data for the whole portfolio (or one campus).

    Every series is a grouped query, so the same cards answer for all campuses
    together or for the campus selected in the scope bar. Values are plain
    numbers/strings so the template can hand them to the browser with
    ``json_script``. ``start``/``end`` restrict result marks to that period.
    """
    campus_ids = ([campus.pk] if campus is not None else
                  [school.pk for school in _office_campuses(group)])
    empty = {
        "scope": campus.name if campus is not None else "All campuses",
        "subjects": {"labels": [], "values": []},
        "trend": {"labels": [], "values": []},
        "levels": {"rows": [], "total": 0},
        "top": [], "weak": [],
        "fees": {"labels": [], "values": [], "pct": None,
                 "collected": "0", "outstanding": "0"},
        "attendance": {"labels": [], "present": [], "absent": [], "total": 0},
        "workload": [],
    }
    if not campus_ids:
        return empty

    base = Result.objects.filter(school_id__in=campus_ids)
    if start is not None:
        base = base.filter(created_at__date__gte=start)
    if end is not None:
        base = base.filter(created_at__date__lte=end)

    # ---- Subject performance (best eight subjects by average) ----
    subject_rows = list(
        base.values("subject__name")
        .annotate(avg=Avg("marks"), n=Count("id"))
        .order_by("-avg")[:8])
    subject_rows.reverse()
    empty["subjects"] = {
        "labels": [row["subject__name"] or "Unassigned" for row in subject_rows],
        "values": [round(float(row["avg"]), 1) for row in subject_rows],
    }

    # ---- Performance trend (last eight exams, oldest first) ----
    trend_rows = list(
        base.values("exam__name")
        .annotate(avg=Avg("marks"), when=Min("exam_date"), n=Count("id"))
        .order_by("when"))[-8:]
    empty["trend"] = {
        "labels": [row["exam__name"] or "Exam" for row in trend_rows],
        "values": [round(float(row["avg"]), 1) for row in trend_rows],
    }

    # ---- Performance level distribution ----
    counts = base.aggregate(**{
        level: Count("id", filter=Q(marks__gte=low, marks__lt=high))
        for level, low, high in LEVEL_BANDS
    })
    total = sum(counts.values())
    rows = []
    for level, _low, _high in LEVEL_BANDS:
        count = counts.get(level) or 0
        rows.append({
            "level": level, "count": count,
            "pct": round(count * 100 / total) if total else 0,
            "width": round(count * 100 / total) if total else 0,
        })
    empty["levels"] = {"rows": rows, "total": total}

    # ---- Top and weakest learners (school shown so campuses stay apart) ----
    def _rank(queryset, descending=True):
        order = "-avg" if descending else "avg"
        return [
            {"name": row["student__name"] or "Unnamed learner",
             "school": row["student__school__name"] or "—",
             "average": round(float(row["avg"]), 1),
             "entries": row["n"]}
            for row in queryset.order_by(order, "student__name")[:10]
        ]

    ranked = base.values("student__name", "student__school__name").annotate(
        avg=Avg("marks"), n=Count("id"))
    empty["top"] = _rank(ranked, True)
    empty["weak"] = _rank(ranked, False)
    peak = max([row["average"] for row in empty["top"]] or [0])
    for row in empty["top"]:
        row["width"] = round(row["average"] * 100 / peak) if peak else 0
    for row in empty["weak"]:
        row["width"] = round(row["average"] * 100 / peak) if peak else 0

    # ---- Fees collection ----
    money = Invoice.objects.filter(school_id__in=campus_ids).aggregate(
        billed=Sum("grand_total"), paid=Sum("paid_amount"),
        balance=Sum("balance"))
    billed = float(money["billed"] or 0)
    paid = float(money["paid"] or 0)
    balance = float(money["balance"] or 0)
    empty["fees"] = {
        "labels": ["Collected", "Outstanding"],
        "values": [round(paid), round(balance)],
        "pct": round(paid * 100 / billed) if billed else None,
        "collected": money_short(paid),
        "outstanding": money_short(balance),
    }

    # ---- Attendance, last 30 days ----
    since = date.today() - timedelta(days=ATTENDANCE_DAYS - 1)
    att = (Attendance.objects
           .filter(student__school_id__in=campus_ids, date__gte=since)
           .values("date")
           .annotate(present=Count("id", filter=Q(status__in=("Present", "Late"))),
                     absent=Count("id", filter=Q(status="Absent"))))
    by_day = {row["date"]: row for row in att}
    labels, present, absent = [], [], []
    for offset in range(ATTENDANCE_DAYS):
        day = since + timedelta(days=offset)
        row = by_day.get(day)
        labels.append(day.strftime("%d %b"))
        present.append(row["present"] if row else 0)
        absent.append(row["absent"] if row else 0)
    empty["attendance"] = {"labels": labels, "present": present, "absent": absent,
                          "total": sum(present) + sum(absent)}

    # ---- Teacher workload (top five by timetable lessons) ----
    empty["workload"] = [
        {"name": row["teacher__full_name"] or "Unnamed teacher",
         "school": row["teacher__school__name"] or "—",
         "classes": row["classes"], "subjects": row["subjects"],
         "lessons": row["lessons"]}
        for row in (Timetable.objects.filter(school_id__in=campus_ids)
                    .values("teacher__full_name", "teacher__school__name")
                    .annotate(classes=Count("class_obj", distinct=True),
                              subjects=Count("subject", distinct=True),
                              lessons=Count("id"))
                    .order_by("-lessons", "teacher__full_name")[:5])
    ]
    return empty


def parse_date_range(request):
    """(start, end) from ``?start=YYYY-MM-DD&end=YYYY-MM-DD``, or (None, None).

    Invalid values are ignored and a reversed pair is swapped, so a bad or
    partial range never produces an error page.
    """
    def _iso(value):
        try:
            return date.fromisoformat(value) if value else None
        except (TypeError, ValueError):
            return None

    start = _iso((request.GET.get("start") or "").strip())
    end = _iso((request.GET.get("end") or "").strip())
    if start and end and end < start:
        start, end = end, start
    return start, end


def range_label(start, end):
    if start and end:
        return f"{start} to {end}"
    if start:
        return f"from {start}"
    if end:
        return f"until {end}"
    return ""


def dashboard(request, group, start=None, end=None, all_time=False):
    """Everything the group head-office overview renders.

    ``start``/``end`` restrict the figures to a period (used by the printable
    report); ``all_time`` reports attendance over every register instead of
    the dashboard's last-30-days window.
    """
    rows, totals = campus_metrics(
        group, start=start, end=end,
        attendance_days=None if all_time else ATTENDANCE_DAYS)

    campus_param = (request.GET.get("campus") or "").strip()
    scope_school = None
    if campus_param.isdigit():
        scope_school = next((row for row in rows
                             if row["school"].pk == int(campus_param)), None)

    # The headline figures are always the whole group. A campus in scope
    # narrows the charts and highlights that campus's row in the tables, but a
    # head-office dashboard is reported upward as the group total — selecting
    # a campus must never replace the cumulative figures with one school's.
    attendance_pct = totals.get("attendance_pct")
    score_value = totals.get("score")
    collected = totals.get("collected")
    outstanding = totals.get("outstanding")

    for row in rows:
        row["links"] = _row_links(row["school"])
        row["is_active"] = bool(
            scope_school is not None
            and row["school"].pk == scope_school["school"].pk)

    # All campuses uses the group's collective pages; picking one campus pins
    # the quick actions to that school's own desks.
    quick_campus = scope_school["school"] if scope_school else None
    seat_limit = group.seat_limit()

    charts = portfolio_charts(
        group, scope_school["school"] if scope_school else None)

    return {
        "group": group,
        "charts": charts,
        "rows": rows,
        "campus_rows": rows,
        "totals": totals,
        "campus_totals": totals,
        "kpis": {"seat_limit": seat_limit,
                 "seat_limit_display": ("Unlimited" if not seat_limit
                                        else str(seat_limit))},
        "quick_actions": quick_actions(group, quick_campus),
        "quick_campus": quick_campus,
        "scope_school": scope_school,
        "scope_all": scope_school is None,
        "scope_count": totals["campuses"],
        "scope_label": (scope_school["school"].name if scope_school
                        else f"All campuses ({totals['campuses']})"),
        "term_label": term_label(group),
        "active_campus": scope_school["school"] if scope_school else
        getattr(request, "group_campus", None),
        "kpi_attendance": (f"{attendance_pct:.1f}%" if attendance_pct is not None else "—"),
        "kpi_score": f"{float(score_value):.1f}" if score_value is not None else "—",
        "kpi_collected": money_short(collected),
        "kpi_outstanding": money_short(outstanding),
        "kpi_students": totals["students"],
        "kpi_teachers": totals["teachers"],
        "kpi_campuses": totals["campuses"],
        "scope_row": scope_school,
        "range_start": start, "range_end": end,
        "range_label": range_label(start, end),
        "attendance_note": (range_label(start, end) or "all time") if all_time or start or end else "last 30 days",
        "scope_note": (
            f"Group totals across all {totals['campuses']} campuses · "
            f"{scope_school['school'].name} highlighted in the tables."
            if scope_school is not None else
            f"Group totals across all {totals['campuses']} campuses."),
        "reports_menu": group_reports_menu(group),
        "scope_pk": scope_school["school"].pk if scope_school else "",
        "attention": attention_items(rows),
        "as_of": timezone.localtime(),
        "initials": initials(request.user),
        "persona": persona(request.user),
        "scope_options": [
            {"pk": row["school"].pk, "name": row["school"].name,
             "selected": bool(scope_school and scope_school["school"].pk == row["school"].pk),
             "code": row["school"].code}
            for row in rows
        ],
        "campus_count": totals["campuses"],
        "nav_sections": nav_sections(
            request.user,
            (scope_school["school"] if scope_school
             else getattr(request, "group_campus", None)),
            "overview",
            set((group.plan.modules or [])) if group.plan_id else None),
        "active_nav": "overview",
    }


def current_term_name(group):
    """The term the group is in now, as the fee records name it ("Term 2")."""
    today = date.today()
    row = (Term.objects
           .filter(school__group=group, start_date__isnull=False,
                   end_date__isnull=False,
                   start_date__lte=today, end_date__gte=today)
           .order_by("start_date")
           .first())
    if row is not None and row.name:
        return row.name
    return f"Term {1 if today.month <= 4 else 2 if today.month <= 8 else 3}"


def recent_transfers(group, campus=None, limit=12):
    """The latest campus-to-campus moves touching this group (or campus)."""
    qs = (StudentTransfer.objects
          .filter(to_school__group=group)
          .select_related("student", "from_school", "to_school",
                          "moved_by"))
    if campus is not None:
        qs = qs.filter(Q(to_school=campus) | Q(from_school=campus))
    return list(qs.order_by("-moved_at")[:limit])


def transfers_report(group, campus=None, term=""):
    """Every inter-campus move in this group, filterable by campus and term.

    A campus filter matches moves out of that campus and moves into it, the
    same rule the register card uses. ``term`` matches the term recorded on
    the move, i.e. the term whose fees travelled with the learner.
    """
    base = (StudentTransfer.objects
            .filter(to_school__group=group)
            .select_related("student", "from_school", "to_school",
                            "moved_by"))
    terms = sorted({name for name in base.exclude(term="")
                    .values_list("term", flat=True) if name})
    qs = base
    if term:
        qs = qs.filter(term=term)
    if campus is not None:
        qs = qs.filter(Q(from_school=campus) | Q(to_school=campus))
    rows = list(qs.order_by("-moved_at", "-pk"))
    fees = sum((row.fees_paid or Decimal("0") for row in rows),
               Decimal("0"))
    campuses = ({row.from_school_id for row in rows}
                | {row.to_school_id for row in rows})
    return {
        "rows": rows,
        "terms": terms,
        "term": term,
        "summary": {"moves": len(rows), "fees": fees,
                    "campuses": len(campuses)},
    }


def notify_transfer_in(transfer):
    """Tell each admin of the receiving campus that a learner arrived.

    One in-app notification per active admin of the receiving campus. It
    names the learner, the old campus and the fees paid there for the term,
    and links to the learner's record. Best effort: a failure is logged and
    never undoes the transfer.

    Returns the number of admins notified, 0 when the campus has no admin
    login to tell, or -1 when the notice could not be saved.
    """
    import logging

    try:
        from modules.communication.models import (
            Notification as InboxNotification,
        )

        target = transfer.to_school
        admins = list(User.objects.filter(
            school=target, is_active=True,
            role__in=("admin", "school_admin")).order_by("pk"))
        if not admins:
            return 0
        learner = transfer.student
        fees = transfer.fees_paid or Decimal("0")
        term = transfer.term or "the current term"
        origin = transfer.from_school.name
        title = f"{learner.name} transferred in from {origin}"[:255]
        body = (
            f"{learner.name} "
            f"(admission no {transfer.new_student_id or learner.student_id}) "
            f"moved from {origin} to {target.name}. "
            f"Fees paid at {origin} for {term}: KES {fees:,.2f}. "
            "The fees are on the learner's fee record, so do not bill the "
            "term again."
        )
        action_url = reverse("edit_student", args=[learner.pk])
        InboxNotification.objects.bulk_create([
            InboxNotification(
                school=target, user=admin, title=title, body=body,
                notification_type="info", action_url=action_url)
            for admin in admins
        ])
        return len(admins)
    except Exception:
        logging.getLogger(__name__).exception(
            "Could not notify the receiving campus about transfer %s",
            getattr(transfer, "pk", None))
        return -1


def group_kpis_safe(group):
    from .groups import group_kpis

    try:
        return group_kpis(group)
    except Exception:
        return {"seat_limit_display": "—", "days_left": "—",
                "status": group.effective_status()}


def _row_links(school):
    """Desk buttons for one campus row: admin + finance (head office right)."""
    links = []
    for name, label, cls in (
            ("school_admin_dashboard", "School admin", "dark"),
            ("accountant_dashboard", "Accountant", "light")):
        try:
            url = f"{reverse(name)}?campus={school.pk}"
        except NoReverseMatch:
            continue
        links.append({"label": label, "url": url, "class": cls})
    return links


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------
_SECTION_LAYOUT = (
    ("Group", "Office tools", (
        # Only the head office reads the portfolio. Each group persona gets
        # its own desk instead, so no login sees another desk's figures.
        ("overview", "Group overview", "grid", "group_console", None, ("head",)),
        ("campuses", "Campuses", "building", "group_campuses", None, ("head",)),
        ("members", "Group members", "users", "group_members", None, ("head",)),
        ("reports", "Group reports", "chart", "group_reports", None, ("head",)),
        ("audit", "Group audit", "shield", "group_audit", None, ("head",)),
        # Staff recreation: every head-office persona with a campus context.
        ("funzone", "FunZone", "gamepad", "funzone:home", None,
         ("head", "accountant", "store", "chef")),
    )),
    ("Academic & Admissions", "Daily school operations, all campuses", (
        ("students", "Admissions", "userplus", "group_students", None, ("head",)),
        ("transfers", "Inter-campus transfers", "users", "group_transfers", None, ("head",)),
        ("admissions_centre", "Admissions Centre", "userplus", "module_admissions:overview", None, ("head",)),
        ("google_forms", "Google Forms", "upload", "module_admissions:connections", None, ("head",)),
        ("staff", "Teachers and Staff", "users", "group_staff", None, ("head",)),
        ("academics", "Academic Hub", "hub", "group_academics", None, ("head",)),
        ("data_analytics", "Data Analytics", "chart", "group_analytics", None, ("head",)),
        # One attendance hub (overview, students, teachers, weekly) instead of
        # three sidebar rows, mirroring the school admin's Attendance Overview.
        ("attendance", "Attendance Overview", "check", "group_attendance", None, ("head",)),
        ("teacher_workload", "Teacher Workload", "users", "admin_teacher_workload", None, ("head",)),
        ("timetable", "Timetable Dashboard", "calendar", "timetable_grid", None, ("head",)),
        ("curriculum", "Curriculum & Planning", "bulb", "module_curriculum:dashboard", None, ("head",)),
        ("templates", "Upload Templates", "upload", "school_admin_templates", None, ("head",)),
    )),
    ("Finance & Administration", "Money & human resources", (
        ("finance", "Accountant Dashboard", "calc", "group_finance", None, ("head", "accountant")),
        ("store", "Store overview", "wallet", "group_store", None, ("head", "store")),
        ("kitchen", "Kitchen overview", "kitchen", "group_kitchen", None, ("head", "chef")),
        ("tuition", "Tuition Management", "receipt", "tuition_dashboard", None, ("head",)),
        ("payroll", "Payroll & HR", "cash", "hr_workspace", None, ("head",)),
        ("accounts", "Account Management", "lock", "account_management", None, ("head",)),
        ("erp", "ERP & Operations", "factory", "module_erp:dashboard", None, ("head", "store")),
    )),
    ("Operations & Welfare", "Facilities, rules & health", (
        ("library", "Library Management", "book", "module_library:dashboard", None, ("head",)),
        ("transport", "Transport & Fleet", "bus", "module_transport:dashboard", None, ("head",)),
        ("accommodation", "Accommodation", "bed", "module_accommodation:bed_allocations", None, ("head",)),
        ("discipline", "Discipline & Behavior", "scale", "module_discipline:dashboard", None, ("head",)),
        ("health", "Health & Medical", "heart", "module_health:dashboard", None, ("head", "chef")),
        ("sports", "EduSport", "ball", "module_sports:dashboard", None, ("head",)),
    )),
    ("Engagement & Community", "Parents, news & alumni", (
        ("communication", "Communication & Alerts", "chat", "module_communication:dashboard", None, ("head",)),
        ("news", "News Centre", "news", "module_communication:news_home", None, ("head",)),
        ("calendar", "Calendar", "calendar", "school_calendar", None, ("head",)),
        ("alumni", "Alumni & Fundraising", "grad", "module_alumni:dashboard", None, ("head",)),
    )),
    ("System & Support", "Admin tools", (
        ("staff_permissions", "Staff Permissions", "lock", "admin_staff_permissions", None, ("head",)),
        ("activity_log", "Activity Log", "shield", "admin_activity_log", None, ("head",)),
        ("documents", "Upload Documents", "upload", "upload_material", None, ("head",)),
        ("help", "Help & Documentation", "help", "module_documentation:help_home", None, ("head", "accountant", "store", "chef")),
        ("settings", "Settings", "settings", "module_documentation:payment_settings", None, ("head",)),
    )),
)

#: Campus tools open the selected campus desk. The link still carries the
#: campus so the middleware pins that campus for the request.
_GROUP_PAGES = {"group_console", "group_members", "group_reports", "group_audit",
                "group_students", "group_transfers", "group_staff",
                "group_academics",
                "group_attendance", "group_finance", "group_campuses",
                "group_analytics", "group_exam_results", "group_store",
                "group_kitchen"}


#: Sidebar key -> the group plan module that must be on for the link to
#: open. A module the plan does not include is not shown (the school
#: dashboard locks it; an aggregate head office simply omits it).
_NAV_MODULE = {
    "students": "students", "transfers": "students",
    "admissions_centre": "students",
    "google_forms": "students", "staff": "staff", "academics": "results",
    "attendance": "attendance", "teacher_attendance": "attendance",
    "weekly_attendance": "attendance", "teacher_workload": "teachers",
    "timetable": "timetable",
    "curriculum": "curriculum", "finance": "fees",
    "tuition": "tuition", "payroll": "hr", "accounts": "accounts",
    "erp": "erp", "store": "erp", "kitchen": "erp",
    "library": "library", "transport": "transport",
    "accommodation": "accommodation", "discipline": "discipline",
    "health": "health", "sports": "sports",
    "communication": "communication", "news": "communication",
    "alumni": "alumni", "documents": "documents",
}


def nav_sections(user, campus, active_key, enabled_modules=None):
    """Sidebar sections for a group login, with collective links.

    Group pages aggregate every campus. Campus-only tools (a timetable, a
    store desk, the kitchen) open the campus chosen in the top bar and carry
    ``?campus=`` so the same campus is pinned for that request.

    ``enabled_modules`` is the group plan's module list; ``None`` means the
    plan is unknown, so nothing is hidden.
    """
    who = persona(user)
    campus_pk = getattr(campus, "pk", None)
    sections = []
    for title, subtitle, items in _SECTION_LAYOUT:
        links = []
        for key, label, icon, target, anchor, personas in items:
            if who not in personas:
                continue
            module_key = _NAV_MODULE.get(key)
            # A module the plan does not include stays visible, exactly as on
            # the school dashboard, but opens the Access-Denied explanation
            # instead of a page the group cannot use.
            if (enabled_modules is not None and module_key
                    and module_key not in enabled_modules):
                try:
                    locked_url = reverse("module_locked", args=[module_key])
                except NoReverseMatch:
                    continue
                links.append({
                    "key": key, "label": label, "icon": icon,
                    "url": locked_url, "active": False, "locked": True,
                    "hint": f"{label} is not included in this group's plan",
                })
                continue
            try:
                url = reverse(target)
            except NoReverseMatch:
                continue
            if target not in _GROUP_PAGES and campus_pk:
                url = f"{url}?campus={campus_pk}"
            if anchor:
                url = f"{url}{anchor}"
            links.append({
                "key": key, "label": label, "icon": icon, "url": url,
                # Exam Results now lives as a tab inside Academic Hub, so keep
                # the single Academic Hub sidebar item highlighted there too.
                "active": (key == active_key or
                           (key == "academics" and active_key == "exam_results")),
                "locked": False,
                # The campus a tool will open is in the tooltip, not a badge:
                # the badge crowded long labels and the sidebar in the design
                # has no chips.
                "hint": ("" if (target in _GROUP_PAGES or not campus_pk)
                         else f"Opens {campus.name}"),
            })
        if links:
            sections.append({"title": title, "sub": subtitle, "items": links})

    # Placeholder features stay on the menu exactly as they do in the school
    # dashboard, so the head office sees the same roadmap.
    sections.append({
        "title": "Upcoming Features", "sub": "Coming soon",
        "items": [{
            "key": "boardroom", "label": "Boardroom & Meetings",
            "icon": "video", "url": "#", "active": False,
            "locked": False, "soon": True,
            "hint": "Boardroom & Meetings is coming soon",
        }],
    })
    return sections


# ---------------------------------------------------------------------------
# Collective registers
# ---------------------------------------------------------------------------
def student_register(group, campus=None, query="", state=""):
    qs = (Student.objects.filter(school__group=group)
          .select_related("school", "student_class"))
    if campus is not None:
        qs = qs.filter(school=campus)
    if state:
        qs = qs.filter(enrolment_state=state)
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(student_id__icontains=query)
                       | Q(parent_name__icontains=query))
    counts = {
        "total": qs.count(),
        "boarders": qs.filter(student_type__in=("Boarding", "Weekly Boarding")).count(),
        "new": qs.filter(date_joined__year=date.today().year).count(),
        "active": qs.filter(enrolment_state="active").count(),
    }
    rows = qs.order_by("school__name", "name")[:400]
    return rows, counts


def staff_register(group, campus=None, query="", role=""):
    qs = (StaffRecord.objects.filter(school__group=group)
          .select_related("school", "department", "teacher", "user"))
    if campus is not None:
        qs = qs.filter(school=campus)
    if role:
        qs = qs.filter(role=role)
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(email__icontains=query)
                       | Q(phone__icontains=query))
    counts = {
        "total": qs.count(),
        "teachers": qs.filter(role="Teacher").count(),
        "support": qs.filter(role="Support Staff").count(),
        "leadership": qs.filter(role__in=("Accountant", "Store Manager",
                                          "School Chef", "Secretary")).count(),
    }
    rows = qs.order_by("school__name", "role", "name")[:400]
    return rows, counts


def attendance_report(group, campus=None):
    """Attendance for the last 30 days, by campus and by class."""
    campuses = [campus] if campus is not None else _office_campuses(group)
    campus_ids = [school.pk for school in campuses]
    if not campus_ids:
        return {"campus_rows": [], "class_rows": [], "chronic": [],
                "totals": {"present": 0, "total": 0, "pct": None}}

    since = date.today() - timedelta(days=ATTENDANCE_DAYS)
    base = Attendance.objects.filter(student__school_id__in=campus_ids, date__gte=since)

    per_campus = {row["student__school_id"]: row for row in
                  base.values("student__school_id").annotate(
                      total=Count("id"),
                      present=Count("id", filter=Q(status="Present")),
                      late=Count("id", filter=Q(status="Late")),
                      absent=Count("id", filter=Q(status="Absent")))}

    campus_names = {school.pk: school.name for school in campuses}
    class_rows = []
    for row in (base.values("student__school_id", "student__student_class__name")
                .annotate(total=Count("id"),
                          present=Count("id", filter=Q(status__in=("Present", "Late"))))):
        class_rows.append({
            "school_id": row["student__school_id"],
            "campus": campus_names.get(row["student__school_id"], "—"),
            "label": row["student__student_class__name"] or "Unassigned",
            "total": row["total"],
            "pct": _rate(row["present"], row["total"]),
        })
    class_rows.sort(key=lambda item: (item["pct"] if item["pct"] is not None else 100))

    campus_rows = []
    totals = {"present": 0, "total": 0, "late": 0, "absent": 0}
    for school in campuses:
        row = per_campus.get(school.pk)
        present = row["present"] if row else 0
        late = row["late"] if row else 0
        total = row["total"] if row else 0
        campus_rows.append({
            "school": school,
            "total": total,
            "present": present,
            "late": late,
            "absent": row["absent"] if row else 0,
            "pct": _rate(present + late, total),
        })
        totals["present"] += present + late
        totals["total"] += total
        totals["late"] += late
        totals["absent"] += row["absent"] if row else 0
    totals["pct"] = _rate(totals["present"], totals["total"])

    # Learners attending under 75% of their marked days — the follow-up list.
    chronic = []
    for row in (base.values("student__school_id", "student__name", "student__student_id")
                .annotate(total=Count("id"),
                          present=Count("id", filter=Q(status__in=("Present", "Late"))))):
        if row["total"] >= 5:
            pct = _rate(row["present"], row["total"])
            if pct is not None and pct < 75:
                chronic.append({
                    "school_id": row["student__school_id"],
                    "campus": campus_names.get(row["student__school_id"], "—"),
                    "name": row["student__name"],
                    "student_id": row["student__student_id"],
                    "total": row["total"],
                    "present": row["present"],
                    "pct": pct,
                })
    chronic.sort(key=lambda item: item["pct"])
    return {"campus_rows": campus_rows, "class_rows": class_rows,
            "chronic": chronic[:25], "totals": totals,
            "days": ATTENDANCE_DAYS}


#: The attendance hub's tabs, in the order the head office sees them.
ATTENDANCE_TABS = (
    ("overview", "Overview", "Rolling 30-day rates across the group"),
    ("students", "Students", "Daily learner register, every campus"),
    ("teachers", "Teachers", "Staff attendance for the selected day"),
    ("weekly", "Weekly", "This week day by day, campus by campus"),
)


def _scope_campuses(group, campus):
    """The campuses a page covers, and their ids, for one grouped query."""
    campuses = [campus] if campus is not None else _office_campuses(group)
    return campuses, [school.pk for school in campuses]


def _user_name(user):
    """A teacher's name for the attendance table, never a blank cell."""
    if user is None:
        return "—"
    full = (user.get_full_name() or "").strip()
    return full or user.username


def students_attendance_report(group, campus, day, query="", status=""):
    """One day of learner attendance, campus by campus."""
    campuses, campus_ids = _scope_campuses(group, campus)
    empty = {"student_campus_rows": [], "student_rows": [],
             "student_stats": {"present": 0, "absent": 0, "late": 0,
                               "total": 0, "pct": None},
             "classes": [], "streams": [], "marking_students": [],
             "existing_marks": {}}
    if not campus_ids:
        return empty

    base = Attendance.objects.filter(student__school_id__in=campus_ids, date=day)
    filtered = base
    if query:
        filtered = filtered.filter(
            Q(student__name__icontains=query)
            | Q(student__student_id__icontains=query))
    if status in ("Present", "Absent", "Late"):
        filtered = filtered.filter(status=status)

    rows = (filtered.select_related("student", "student__student_class", "student__school")
            .order_by("student__name")[:300])

    counts = {row["student__school_id"]: row for row in
              filtered.values("student__school_id").annotate(
                  total=Count("id"),
                  present=Count("id", filter=Q(status="Present")),
                  late=Count("id", filter=Q(status="Late")),
                  absent=Count("id", filter=Q(status="Absent")))}
    campus_rows = []
    for school in campuses:
        row = counts.get(school.pk)
        present = row["present"] if row else 0
        late = row["late"] if row else 0
        total = row["total"] if row else 0
        campus_rows.append({
            "school": school, "present": present, "late": late,
            "absent": row["absent"] if row else 0, "total": total,
            "pct": _rate(present + late, total),
        })

    stats = {
        "present": sum(r["present"] + r["late"] for r in campus_rows),
        "absent": sum(r["absent"] for r in campus_rows),
        "late": sum(r["late"] for r in campus_rows),
        "total": sum(r["total"] for r in campus_rows),
    }
    stats["pct"] = _rate(stats["present"], stats["total"])

    context = dict(empty)
    context.update({
        "student_campus_rows": campus_rows,
        "student_rows": rows,
        "student_stats": stats,
    })
    if campus is not None:
        context["classes"] = SchoolClass.objects.filter(
            school=campus).order_by("name")
        context["streams"] = Stream.objects.filter(school=campus).order_by("name")
    return context


def teachers_attendance_report(group, campus, day):
    """Staff attendance for one day, across the campuses in scope."""
    campuses, campus_ids = _scope_campuses(group, campus)
    if not campus_ids:
        return {"teacher_rows": [], "teacher_campus_rows": [],
                "teacher_stats": {"present": 0, "absent": 0, "off": 0,
                                  "total": 0}}

    base = TeacherAttendance.objects.filter(
        teacher__school_id__in=campus_ids, date=day)
    rows = (base.select_related("teacher", "teacher__school")
            .order_by("teacher__school__name", "teacher__username"))
    rows = [{
        "name": _user_name(row.teacher),
        "campus": getattr(row.teacher.school, "name", "—") if row.teacher.school_id else "—",
        "status": row.status,
        "reason": row.reason,
        "login": row.login_time,
        "logout": row.logout_time,
    } for row in rows]

    counts = {row["teacher__school_id"]: row for row in
              base.values("teacher__school_id").annotate(
                  total=Count("id"),
                  present=Count("id", filter=Q(status="Present")),
                  absent=Count("id", filter=Q(status="Absent")),
                  off=Count("id", filter=Q(status="OffDuty")))}
    campus_rows = []
    for school in campuses:
        row = counts.get(school.pk)
        campus_rows.append({
            "school": school,
            "present": row["present"] if row else 0,
            "absent": row["absent"] if row else 0,
            "off": row["off"] if row else 0,
            "total": row["total"] if row else 0,
        })
    return {
        "teacher_rows": rows,
        "teacher_campus_rows": campus_rows,
        "teacher_stats": {
            "present": sum(r["present"] for r in campus_rows),
            "absent": sum(r["absent"] for r in campus_rows),
            "off": sum(r["off"] for r in campus_rows),
            "total": sum(r["total"] for r in campus_rows),
        },
    }


def weekly_attendance_report(group, campus, ref_date):
    """The week's learner attendance day by day, campus by campus."""
    campuses, campus_ids = _scope_campuses(group, campus)
    monday = ref_date - timedelta(days=ref_date.weekday())
    days = [monday + timedelta(days=offset) for offset in range(5)]
    if not campus_ids:
        return {"week_days": days, "week_rows": [], "week_totals": []}

    base = Attendance.objects.filter(
        student__school_id__in=campus_ids, date__in=days)
    per_cell = {(row["student__school_id"], row["date"]): row for row in
                base.values("student__school_id", "date").annotate(
                    total=Count("id"),
                    present=Count("id", filter=Q(status__in=("Present", "Late"))))}

    week_rows = []
    for school in campuses:
        cells = []
        for day in days:
            row = per_cell.get((school.pk, day))
            total = row["total"] if row else 0
            present = row["present"] if row else 0
            cells.append({"day": day, "total": total, "present": present,
                          "pct": _rate(present, total)})
        week_rows.append({"school": school, "cells": cells})

    week_totals = []
    for index, day in enumerate(days):
        present = sum(r["cells"][index]["present"] for r in week_rows)
        total = sum(r["cells"][index]["total"] for r in week_rows)
        week_totals.append({"day": day, "total": total, "present": present,
                            "pct": _rate(present, total)})
    return {"week_days": days, "week_rows": week_rows,
            "week_totals": week_totals}


def academics_report(group, campus=None, start=None, end=None):
    """Score averages by campus, by subject and by recent exam.

    ``start``/``end`` restrict the marks to results recorded in that period.
    """
    campuses = [campus] if campus is not None else _office_campuses(group)
    campus_ids = [school.pk for school in campuses]
    if not campus_ids:
        return {"campus_rows": [], "subject_rows": [], "exam_rows": [],
                "results": 0, "average": None}

    base = Result.objects.filter(school_id__in=campus_ids)
    if start is not None:
        base = base.filter(created_at__date__gte=start)
    if end is not None:
        base = base.filter(created_at__date__lte=end)
    per_campus = {row["school_id"]: row for row in
                  base.values("school_id").annotate(avg=Avg("marks"), n=Count("id"))}
    campus_rows = []
    for school in campuses:
        row = per_campus.get(school.pk)
        campus_rows.append({
            "school": school,
            "entries": row["n"] if row else 0,
            "average": round(row["avg"], 1) if row else None,
        })
    campus_rows.sort(key=lambda item: item["average"] if item["average"] is not None else -1,
                     reverse=True)

    subject_rows = [
        {"subject": row["subject__name"], "entries": row["n"],
         "average": round(row["avg"], 1)}
        for row in base.values("subject__name").annotate(avg=Avg("marks"), n=Count("id"))
        .order_by("-avg")[:20]
    ]
    exam_rows = [
        {"exam": row["exam__name"], "term": row["exam__term"],
         "year": row["exam__year"], "entries": row["n"],
         "average": round(row["avg"], 1)}
        for row in base.values("exam__name", "exam__term", "exam__year")
        .annotate(avg=Avg("marks"), n=Count("id")).order_by("-exam__year")[:12]
    ]
    overall = base.aggregate(avg=Avg("marks"), n=Count("id"))
    return {
        "campus_rows": campus_rows,
        "subject_rows": subject_rows,
        "exam_rows": exam_rows,
        "results": overall["n"] or 0,
        "average": round(overall["avg"], 1) if overall["avg"] is not None else None,
    }


def finance_report(group, campus=None, start=None, end=None):
    """Collection and balances across the group.

    ``start``/``end`` restrict payments by the date they were received and
    invoices by the date they were raised.
    """
    invoices = Invoice.objects.filter(school__group=group)
    fees = Fee.objects.cash().filter(school__group=group)
    if campus is not None:
        invoices = invoices.filter(school=campus)
        fees = fees.filter(school=campus)
    if start is not None:
        invoices = invoices.filter(created_at__date__gte=start)
        fees = fees.filter(date_paid__date__gte=start)
    if end is not None:
        invoices = invoices.filter(created_at__date__lte=end)
        fees = fees.filter(date_paid__date__lte=end)

    totals = invoices.aggregate(billed=Sum("grand_total"), paid=Sum("paid_amount"),
                                balance=Sum("balance"))
    billed = totals["billed"] or Decimal("0")
    paid = totals["paid"] or Decimal("0")
    balance = totals["balance"] or Decimal("0")
    overdue = invoices.filter(balance__gt=0, due_date__lt=date.today())
    counts = {
        "invoices": invoices.count(),
        "overdue": overdue.count(),
        "overdue_amount": overdue.aggregate(v=Sum("balance"))["v"] or Decimal("0"),
        "billed": billed, "paid": paid, "balance": balance,
        "collection_pct": _rate(float(paid), float(billed)),
    }

    per_campus = {}
    for row in invoices.values("school_id").annotate(
            billed=Sum("grand_total"), paid=Sum("paid_amount"),
            balance=Sum("balance")):
        per_campus[row["school_id"]] = row
    campuses = [campus] if campus is not None else _office_campuses(group)
    campus_rows = []
    for school in campuses:
        row = per_campus.get(school.pk, {})
        campus_rows.append({
            "school": school,
            "billed": row.get("billed") or Decimal("0"),
            "paid": row.get("paid") or Decimal("0"),
            "balance": row.get("balance") or Decimal("0"),
            "pct": _rate(float(row.get("paid") or 0), float(row.get("billed") or 0)),
            # Drill down: the same figures with that school's own finance desk.
            "desk_url": _campus_desk("accountant_dashboard", school),
        })

    payments = (fees.select_related("student", "school")
                .order_by("-date_paid")[:20])
    debtors = (invoices.filter(balance__gt=0).select_related("student", "school")
               .order_by("-balance")[:12])
    return {
        "campus_rows": campus_rows, "counts": counts,
        "payments": payments, "debtors": debtors,
    }


def _campus_desk(url_name, school):
    """A campus desk URL, pinned to that school for the request."""
    try:
        return f"{reverse(url_name)}?campus={school.pk}"
    except NoReverseMatch:
        return ""


def _stock_states(school_ids):
    """Per-campus item counts and low/out counts from the store ledgers.

    Three grouped ledger queries for the whole group instead of three per
    campus, so the store overview stays constant as campuses are added.
    """
    from .models import StoreAdjustment, StoreConsumption, StoreItem, StorePurchase

    zero = Decimal("0")

    def _totals(model):
        return {(r["school_id"], r["item_id"]): r["total"] or zero
                for r in model.objects.filter(school_id__in=school_ids)
                .values("school_id", "item_id")
                .annotate(total=Sum("quantity"))}

    purchased = _totals(StorePurchase)
    consumed = _totals(StoreConsumption)
    adjusted = _totals(StoreAdjustment)

    states = {}
    for item in (StoreItem.objects.filter(school_id__in=school_ids)
                 .values("id", "school_id", "reorder_level")):
        key = (item["school_id"], item["id"])
        available = (purchased.get(key, zero) + adjusted.get(key, zero)
                     - consumed.get(key, zero))
        state = states.setdefault(item["school_id"],
                                  {"items": 0, "low": 0, "out": 0})
        state["items"] += 1
        reorder = Decimal(str(item["reorder_level"] or 0))
        if available <= 0:
            state["out"] += 1
        elif reorder and available <= reorder:
            state["low"] += 1
    return states


def store_report(group, campus=None):
    """The group store manager's desk: stock, orders and kitchen requests.

    One row per campus with the figures a school store manager reads, so the
    group manager sees the whole portfolio and can open any campus desk.
    """
    from modules.erp.models import KitchenRequisition, PurchaseOrder

    campuses = [campus] if campus is not None else _office_campuses(group)
    ids = [school.pk for school in campuses]
    totals = {"campuses": len(campuses), "items": 0, "low": 0, "out": 0,
              "orders": 0, "requests": 0}
    if not ids:
        return {"campus_rows": [], "totals": totals}

    states = _stock_states(ids)
    orders = {r["school_id"]: r["n"] for r in
              PurchaseOrder.objects.filter(
                  school_id__in=ids,
                  status__in=("draft", "submitted", "approved"))
              .values("school_id").annotate(n=Count("id"))}
    requests = {r["school_id"]: r["n"] for r in
                KitchenRequisition.objects.filter(
                    school_id__in=ids,
                    status__in=("awaiting_approval", "ready_to_issue"))
                .values("school_id").annotate(n=Count("id"))}

    rows = []
    for school in campuses:
        state = states.get(school.pk, {"items": 0, "low": 0, "out": 0})
        row = {
            "school": school,
            "items": state["items"],
            "low": state["low"],
            "out": state["out"],
            "orders": orders.get(school.pk, 0),
            "requests": requests.get(school.pk, 0),
            "desk_url": _campus_desk("module_erp:store_dashboard", school),
            "status": ("critical" if state["out"] else
                       "watch" if state["low"] else "ok"),
        }
        for key in ("items", "low", "out", "orders", "requests"):
            totals[key] += row[key]
        rows.append(row)
    # Worst first: an empty shelf needs attention before a healthy one.
    rows.sort(key=lambda r: (-r["out"], -r["low"], r["school"].name))
    return {"campus_rows": rows, "totals": totals}


def kitchen_report(group, campus=None):
    """The group chef's desk: meals served, menus and kitchen requests."""
    from modules.erp.models import (
        KitchenMealService, KitchenMenu, KitchenRequisition, KitchenWasteLog,
    )

    today = date.today()
    campuses = [campus] if campus is not None else _office_campuses(group)
    ids = [school.pk for school in campuses]
    totals = {"campuses": len(campuses), "served": 0, "menus": 0,
              "requests": 0, "waste": 0, "waste_value": Decimal("0")}
    if not ids:
        return {"campus_rows": [], "totals": totals}

    served = {(r["school_id"]): r for r in
              KitchenMealService.objects.filter(school_id__in=ids, date=today)
              .values("school_id").annotate(
                  students=Sum("students"), staff=Sum("staff"),
                  boarders=Sum("boarders"))}
    menus = {r["school_id"]: r["n"] for r in
             KitchenMenu.objects.filter(school_id__in=ids, date=today)
             .values("school_id").annotate(n=Count("id"))}
    requests = {r["school_id"]: r["n"] for r in
                KitchenRequisition.objects.filter(
                    school_id__in=ids, status="awaiting_approval")
                .values("school_id").annotate(n=Count("id"))}
    waste = {r["school_id"]: r for r in
             KitchenWasteLog.objects.filter(school_id__in=ids, date=today)
             .values("school_id").annotate(
                 n=Count("id"), value=Sum("estimated_value"))}

    rows = []
    for school in campuses:
        meal = served.get(school.pk, {})
        fed = ((meal.get("students") or 0) + (meal.get("staff") or 0)
               + (meal.get("boarders") or 0))
        waste_row = waste.get(school.pk, {})
        row = {
            "school": school,
            "served": fed,
            "students": meal.get("students") or 0,
            "staff": meal.get("staff") or 0,
            "boarders": meal.get("boarders") or 0,
            "menus": menus.get(school.pk, 0),
            "requests": requests.get(school.pk, 0),
            "waste": waste_row.get("n") or 0,
            "waste_value": waste_row.get("value") or Decimal("0"),
            "desk_url": _campus_desk("module_erp:chef_home", school),
            "status": ("watch" if (requests.get(school.pk, 0) or fed == 0)
                       else "ok"),
        }
        for key in ("served", "menus", "requests", "waste"):
            totals[key] += row[key]
        totals["waste_value"] += row["waste_value"]
        rows.append(row)
    rows.sort(key=lambda r: (-r["requests"], r["school"].name))
    return {"campus_rows": rows, "totals": totals}


def campus_directory(group):
    """The Campuses page: one card per school, with the desks that open it.

    Only the grouped portfolio queries run here (no charts), so the page a
    group head opens to see its schools stays light however big the group is.
    """
    rows, totals = campus_metrics(group)
    for row in rows:
        school = row["school"]
        row["links"] = _row_links(school)
        row["desk_url"] = _campus_url("school_admin_dashboard", school)
        row["students_url"] = _campus_url("group_students", school)
        row["attendance_url"] = (
            _campus_url("group_attendance", school) + "&tab=students")
        row["analytics_url"] = _campus_url("group_analytics", school)
        row["fees_url"] = _campus_url("group_finance", school)
    return rows, totals


def _campus_url(name, school):
    """A group page carrying this campus in its scope query."""
    try:
        return f"{reverse(name)}?campus={school.pk}"
    except NoReverseMatch:
        return ""


def analytics_report(group, campus=None, start=None, end=None):
    """The Analytics desk: charts, comparisons and subject standings.

    Same figures the group overview charts, gathered on one page per campus
    or for the whole group, so the button that says Analytics opens analytics
    rather than the academic hub. ``start``/``end`` restrict the academic
    figures and fee charts to that period.
    """
    rows, totals = campus_metrics(group, start=start, end=end)
    if campus is not None:
        rows = [row for row in rows if row["school"].pk == campus.pk]
    return {
        "charts": portfolio_charts(group, campus, start=start, end=end),
        "academics": academics_report(group, campus, start=start, end=end),
        "campus_rows": rows,
        "totals": totals,
    }


def analytics_charts(group, campus=None, start=None, end=None):
    """Extra chart series for the group analytics desk.

    Monthly cash collections (last eight months, or the months inside the
    selected date range) and the 30-day attendance status split. The view
    merges these with the reports it already builds so every analytics tab
    draws its own charts without repeating the campus, subject and exam
    queries.
    """
    campus_ids = ([campus.pk] if campus is not None else
                  [school.pk for school in _office_campuses(group)])
    empty = {
        "finance_monthly": {"labels": [], "values": []},
        "attendance_status": {
            "labels": ["Present", "Late", "Absent"],
            "values": [0, 0, 0],
        },
    }
    if not campus_ids:
        return empty

    today = date.today()
    months = []
    if start or end:
        range_end = end or today
        if start:
            range_start = date(start.year, start.month, 1)
        else:
            y, m = range_end.year, range_end.month
            for _ in range(7):
                m -= 1
                if m == 0:
                    m = 12
                    y -= 1
            range_start = date(y, m, 1)
        y, m = range_start.year, range_start.month
        end_y, end_m = range_end.year, range_end.month
        while (y, m) <= (end_y, end_m) and len(months) < 24:
            months.append((y, m))
            m += 1
            if m == 13:
                m = 1
                y += 1
        # Keep the latest twelve months when the range is very wide.
        months = months[-12:]
    else:
        year, month = today.year, today.month
        for _ in range(8):
            months.append((year, month))
            month -= 1
            if month == 0:
                month = 12
                year -= 1
        months.reverse()
    first_year, first_month = months[0] if months else (today.year, today.month)
    fees = Fee.objects.cash().filter(
        school_id__in=campus_ids,
        date_paid__date__gte=date(first_year, first_month, 1),
    )
    if start is not None:
        fees = fees.filter(date_paid__date__gte=start)
    if end is not None:
        fees = fees.filter(date_paid__date__lte=end)
    sums = {
        (row["date_paid__year"], row["date_paid__month"]): float(row["total"] or 0)
        for row in fees.values("date_paid__year", "date_paid__month")
        .annotate(total=Sum("amount"))
    }
    empty["finance_monthly"] = {
        "labels": [date(y, m, 1).strftime("%b %y") for y, m in months],
        "values": [round(sums.get((y, m), 0)) for y, m in months],
    }

    since = today - timedelta(days=ATTENDANCE_DAYS - 1)
    att = Attendance.objects.filter(
        student__school_id__in=campus_ids, date__gte=since,
    ).aggregate(
        present=Count("id", filter=Q(status="Present")),
        late=Count("id", filter=Q(status="Late")),
        absent=Count("id", filter=Q(status="Absent")),
    )
    empty["attendance_status"] = {
        "labels": ["Present", "Late", "Absent"],
        "values": [att["present"] or 0, att["late"] or 0, att["absent"] or 0],
    }
    return empty


def exam_results_register(group, campus=None, exam="", klass="",
                          subject="", query=""):
    """Approved exam results across the campuses in scope.

    This is the group's Exam Results desk: the same approved-result register
    a school admin reads, with the campus shown on every row and filters that
    apply to the whole group. Filters are by name (not by a campus's own id)
    so one choice covers the same exam, class or subject at every school.
    """
    from .models import Subject

    campuses = [campus] if campus is not None else _office_campuses(group)
    campus_ids = [school.pk for school in campuses]
    empty = {
        "rows": [], "entries": 0, "average": None, "pass_rate": None,
        "learners": 0, "campuses_reporting": 0,
        "exam_options": [], "class_options": [], "subject_options": [],
        "exam": exam, "klass": klass, "subject": subject, "query": query,
    }
    if not campus_ids:
        return empty

    approved = ResultApproval.objects.filter(
        status="approved").values_list("result_id", flat=True)
    base = (Result.objects.filter(id__in=approved, school_id__in=campus_ids)
            .select_related("student", "student__student_class", "school",
                            "exam", "exam__term", "subject"))

    filtered = base
    if exam:
        filtered = filtered.filter(exam__name=exam)
    if klass:
        filtered = filtered.filter(student__student_class__name=klass)
    if subject:
        filtered = filtered.filter(subject__name=subject)
    if query:
        filtered = filtered.filter(Q(student__name__icontains=query)
                                   | Q(student__student_id__icontains=query))

    stats = filtered.aggregate(avg=Avg("marks"), n=Count("id"))
    entries = stats["n"] or 0
    passed = filtered.filter(marks__gte=50).count() if entries else 0

    empty.update({
        "rows": list(filtered
                     .order_by("-exam__year", "-exam_date", "student__name")[:300]),
        "entries": entries,
        "average": round(stats["avg"], 1) if stats["avg"] is not None else None,
        "pass_rate": _rate(passed, entries),
        "learners": filtered.values("student_id").distinct().count(),
        "campuses_reporting": len({row["school_id"] for row in
                                   filtered.values("school_id")}),
        "exam_options": list(base.values_list("exam__name", flat=True)
                             .distinct().order_by("exam__name")),
        "class_options": list(SchoolClass.objects.filter(school_id__in=campus_ids)
                              .values_list("name", flat=True)
                              .distinct().order_by("name")),
        "subject_options": list(Subject.objects.filter(school_id__in=campus_ids)
                                .values_list("name", flat=True)
                                .distinct().order_by("name")),
    })
    return empty


#: The login roles a group head office may create for its own members.
#: Platform-wide roles (CEO, super admin) are provisioned from the Control
#: Tower only, so they are never offered here.
GROUP_MEMBER_ROLES = (
    ("group_admin", "Group head office"),
    ("group_accountant", "Group accountant"),
    ("group_store", "Group store manager"),
    ("group_chef", "Group chef"),
    ("admin", "School admin"),
    ("staff", "Staff"),
    ("teacher", "Teacher"),
)

#: The staff-roster role that comes with each persona login. That roster role
#: is what opens the person's own desk (accountant dashboard, store desk,
#: kitchen console), so the head office never has to set it by hand.
GROUP_MEMBER_STAFF_ROLES = {
    "group_accountant": "Accountant",
    "group_store": "Store Manager",
    "group_chef": "School Chef",
    "staff": "Support Staff",
}

#: Roster roles the head office may give an ordinary staff login — a bursar
#: (Accountant), a Secretary, Support Staff, a Mentor or a Herdsman. Teacher,
#: store manager and chef have their own login roles above, so they are not
#: offered here.
GROUP_STAFF_ROSTER_ROLES = tuple(
    (value, label) for value, label in StaffRecord.ROLE_CHOICES
    if value not in ("Teacher", "Store Manager", "School Chef"))

#: The roster role an ordinary staff login gets when none is chosen.
DEFAULT_STAFF_ROSTER_ROLE = "Support Staff"

def members(group):
    return (User.objects.filter(Q(school_group=group) |
                                Q(directed_school_groups=group))
            .select_related("school", "staff_record")
            .distinct().order_by("role", "username"))


def audit_feed(group, limit=80):
    return (AuditLog.objects.filter(school__group=group)
            .select_related("user", "school")
            .order_by("-timestamp")[:limit])
