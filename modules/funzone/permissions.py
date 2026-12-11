"""Access control for FunZone.

Only signed-in staff of a school reach the app. Students and parents are
refused at the view layer (not only by hiding the sidebar link), and every
object lookup is scoped to the caller's own school.

A Control Tower login (CEO, super admin) has no school of its own. It picks
one campus first, which is kept in the session, so every board, challenge and
leaderboard stays tied to one school.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

STAFF_ROLES = {"ceo", "super_admin", "group_admin", "admin", "teacher", "staff"}
BLOCKED_ROLES = {"student", "parent"}
#: Session key holding the campus a Control Tower login chose for FunZone.
FUNZONE_SCHOOL_KEY = "funzone_school_id"
#: Roles that own the whole platform and therefore choose a school themselves.
PICK_SCHOOL_ROLES = {"ceo", "super_admin"}


def staff_school(user):
    """The school the request is working in, or None (group logins get one
    from GroupCampusMiddleware for the length of the request)."""
    return getattr(user, "school", None)


def may_pick_school(user):
    """True for a Control Tower login that has no school of its own."""
    if getattr(user, "is_superuser", False):
        return True
    return getattr(user, "role", None) in PICK_SCHOOL_ROLES


def working_school(request):
    """The school this FunZone request is about.

    Normal staff use their own school. A school-less Control Tower login uses
    the campus chosen on the FunZone start page, kept in the session.
    """
    school = staff_school(request.user)
    if school is not None or not may_pick_school(request.user):
        return school
    pk = request.session.get(FUNZONE_SCHOOL_KEY)
    if not pk:
        return None
    from results.models import School
    return School.objects.filter(pk=pk).first()


def may_use_funzone(user):
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    role = getattr(user, "role", None)
    if role in BLOCKED_ROLES:
        return False
    if role not in STAFF_ROLES:
        return False
    if role in PICK_SCHOOL_ROLES:
        return True
    return staff_school(user) is not None


def funzone_required(view):
    @wraps(view)
    def inner(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not may_use_funzone(user):
            raise PermissionDenied("FunZone is for staff accounts only.")
        # A school-less Control Tower login starts on the campus picker; every
        # other page waits until one campus is chosen.
        if (working_school(request) is None
                and request.resolver_match is not None
                and request.resolver_match.url_name != "home"):
            from django.shortcuts import redirect
            return redirect("funzone:home")
        return view(request, *args, **kwargs)
    return inner
