"""Cross-campus access for school-group staff.

A group login (group CEO/head, group accountant, group store manager, group
chef) belongs to a :class:`SchoolGroup` instead of a single campus. This module
answers three questions for every request:

* which group does this login oversee,
* which campus is it working in right now (switchable, remembered per session),
* what does the whole group look like (headcount, cash, balances, stock).

The school dashboards and portals themselves are unchanged: the middleware
points ``request.user.school`` at the selected campus for the duration of the
request, so a group accountant opens the *same* accountant dashboard a campus
accountant gets — only the "Campus" switcher in the header changes the data.
"""

from __future__ import annotations

from decimal import Decimal

from django.db.models import Count, Sum

from .models import Fee, Invoice, School, SchoolGroup, StaffRecord, Student, Teacher

#: Session key holding the campus a group login is currently working in.
CAMPUS_SESSION_KEY = "group_campus_id"

#: Roles that are treated as the group's head office (school-admin rights).
GROUP_HEAD_ROLES = ("group_admin",)


def group_for(user):
    """The group this login oversees, or ``None``.

    ``school_group`` is the explicit link; ``director`` covers older director
    records created before the FK existed.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if getattr(user, "school_group_id", None):
        group = getattr(user, "school_group", None)
        if group is not None:
            return group
    elif ((getattr(user, "role", "") or "").strip().lower()
          != "group_admin"):
        # Only group logins can belong to a group; a normal school login
        # would otherwise pay for a failed director lookup on every request.
        return None
    return SchoolGroup.objects.filter(director=user).first()


def is_group_user(user):
    """True for group staff — platform owners are managed by the Control Tower."""
    if getattr(user, "is_superuser", False):
        return False
    return group_for(user) is not None


def is_group_head(user):
    """A group-head login that really belongs to a group.

    ``role=\"group_admin\"`` on its own must never buy school-admin rights:
    only an account linked to a :class:`SchoolGroup` (as ``school_group`` or as
    an older ``director`` record) may act across that group's campuses.
    """
    if getattr(user, "role", "") not in GROUP_HEAD_ROLES:
        return False
    return group_for(user) is not None


def has_school_admin_rights(user):
    """True when this login runs a school admin desk.

    The head office runs the same desk on every campus of its group, so every
    admin gate (school app and modules alike) asks this one question instead
    of comparing ``role`` strings. ``role="group_admin"`` alone still buys
    nothing: :func:`is_group_head` requires a real group link.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    role = (getattr(user, "role", "") or "").strip().lower()
    if role in ("admin", "school admin", "ceo", "super_admin"):
        return True
    return is_group_head(user)


def campus_queryset(group):
    return School.objects.filter(group=group).order_by("name")


def resolve_campus(request, group):
    """Pick the campus this request works in, and remember the choice.

    Order: explicit ``?campus=`` (validated against the group), the campus
    remembered in the session, the login's own school when it belongs to the
    group, then the group's first campus. A campus outside the group is never
    honoured — switching is not a way to reach another tenant.
    """
    campuses = list(campus_queryset(group))
    if not campuses:
        return None
    allowed = {school.pk for school in campuses}
    wanted = request.GET.get("campus") or request.POST.get("campus")
    chosen = None
    if wanted and str(wanted).isdigit() and int(wanted) in allowed:
        chosen = int(wanted)
    if chosen is None:
        remembered = request.session.get(CAMPUS_SESSION_KEY)
        if remembered in allowed:
            chosen = remembered
    if chosen is None:
        own = getattr(request.user, "school_id", None)
        chosen = own if own in allowed else campuses[0].pk
    if request.session.get(CAMPUS_SESSION_KEY) != chosen:
        request.session[CAMPUS_SESSION_KEY] = chosen
    for school in campuses:
        if school.pk == chosen:
            return school
    return campuses[0]


def clear_campus(request):
    request.session.pop(CAMPUS_SESSION_KEY, None)


def _by_school(queryset, value_field):
    return {row["school_id"]: row["value"] or Decimal("0") for row in
            queryset.values("school_id").annotate(value=Sum(value_field))}


def _count_by_school(queryset):
    return {row["school_id"]: row["n"] for row in
            queryset.values("school_id").annotate(n=Count("id"))}


def campus_rows(group):
    """One row per campus with the numbers a group head monitors.

    Five grouped queries in total (not per campus), so the page is stable as
    the group grows.
    """
    campuses = list(campus_queryset(group))
    ids = [school.pk for school in campuses]
    if not ids:
        return [], {}

    students = _count_by_school(
        Student.objects.filter(school_id__in=ids))
    teachers = _count_by_school(
        Teacher.objects.filter(school_id__in=ids))
    staff = _count_by_school(
        StaffRecord.objects.filter(school_id__in=ids))
    collected = _by_school(
        Fee.objects.filter(school_id__in=ids), "amount")
    billed = _by_school(
        Invoice.objects.filter(school_id__in=ids), "grand_total")
    outstanding = _by_school(
        Invoice.objects.filter(school_id__in=ids), "balance")

    rows = []
    totals = {
        "campuses": len(campuses), "students": 0, "teachers": 0, "staff": 0,
        "collected": Decimal("0"), "billed": Decimal("0"),
        "outstanding": Decimal("0"),
    }
    for school in campuses:
        row = {
            "school": school,
            "students": students.get(school.pk, 0),
            "teachers": teachers.get(school.pk, 0),
            "staff": staff.get(school.pk, 0),
            "collected": collected.get(school.pk, Decimal("0")),
            "billed": billed.get(school.pk, Decimal("0")),
            "outstanding": outstanding.get(school.pk, Decimal("0")),
        }
        for key in ("students", "teachers", "staff"):
            totals[key] += row[key]
        for key in ("collected", "billed", "outstanding"):
            totals[key] += row[key]
        rows.append(row)
    return rows, totals


def persona_links(user, school):
    """The campus workspaces this login may open, with the campus preselected.

    Each entry is ``{"key", "label", "icon", "url"}``. Only the workspaces the
    login actually owns are returned, so a group accountant sees the finance
    desk (never the kitchen), exactly like the campus portal.
    """
    from django.urls import NoReverseMatch, reverse

    from .portal import is_accountant, is_school_chef, is_store_manager

    links = []

    def _add(key, label, icon, url_name):
        try:
            base = reverse(url_name)
        except NoReverseMatch:
            return
        separator = "&" if "?" in base else "?"
        links.append({"key": key, "label": label, "icon": icon,
                      "url": f"{base}{separator}campus={school.pk}"})

    role = (getattr(user, "role", "") or "").lower()
    if role in ("admin", "ceo", "super_admin") or is_group_head(user):
        _add("admin", "School admin dashboard", "🏫", "school_admin_dashboard")
    try:
        if is_accountant(user) or is_group_head(user):
            _add("accountant", "Accountant dashboard", "💳",
                 "accountant_dashboard")
        # The store desk and kitchen console are persona workspaces: only the
        # group's own store manager / chef open them (the head already has the
        # admin and finance desks, which include those figures).
        if is_store_manager(user):
            _add("store", "Store desk", "📦", "module_erp:store_dashboard")
        if is_school_chef(user):
            _add("chef", "Kitchen console", "🍲", "module_erp:chef_home")
    except Exception:
        pass
    _add("console", "Campus workspace", "🗂", "school_admin_dashboard")
    # De-duplicate by URL while keeping the first (most specific) label.
    seen, unique = set(), []
    for link in links:
        if link["url"] in seen:
            continue
        seen.add(link["url"])
        unique.append(link)
    return unique


def group_home_name(user):
    """The dashboard a group login lands on for its persona.

    A group persona lands on its cumulative desk (the whole group), and drills
    into one campus from there. A campus login keeps its own campus desk.
    """
    from .portal import is_accountant, is_school_chef, is_store_manager

    in_group = group_for(user) is not None
    try:
        if is_accountant(user):
            return "group_finance" if in_group else "accountant_dashboard"
        if is_store_manager(user):
            return "group_store" if in_group else "module_erp:store_dashboard"
        if is_school_chef(user):
            return "group_kitchen" if in_group else "module_erp:chef_home"
    except Exception:
        pass
    return "group_console"
