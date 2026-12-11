"""Access control for FunZone.

Only signed-in staff of a school reach the app. Students and parents are
refused at the view layer (not only by hiding the sidebar link), and every
object lookup is scoped to the caller's own school.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

STAFF_ROLES = {"ceo", "super_admin", "group_admin", "admin", "teacher", "staff"}
BLOCKED_ROLES = {"student", "parent"}


def staff_school(user):
    """The school the request is working in, or None (group logins get one
    from GroupCampusMiddleware for the length of the request)."""
    return getattr(user, "school", None)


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
    return staff_school(user) is not None


def funzone_required(view):
    @wraps(view)
    def inner(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not may_use_funzone(user):
            raise PermissionDenied("FunZone is for staff accounts only.")
        return view(request, *args, **kwargs)
    return inner
