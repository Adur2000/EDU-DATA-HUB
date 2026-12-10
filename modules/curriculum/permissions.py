from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

from results.models import SchoolFeatureAccess, SchoolSubscription, StaffRecord, Teacher


CONTROL_ROLES = {"ceo", "super_admin"}


def _school_feature_enabled(user):
    school = getattr(user, "school", None)
    if school is None:
        return False
    access, _ = SchoolFeatureAccess.objects.get_or_create(school=school)
    return access.curriculum


def _permission_record(user):
    school = getattr(user, "school", None)
    teacher = Teacher.objects.filter(
        user=user, school=school
    ).select_related("teacherpermission").first()
    if teacher and hasattr(teacher, "teacherpermission"):
        return teacher.teacherpermission
    staff = StaffRecord.objects.filter(
        school=school, user=user
    ).select_related("staffpermission").first()
    if staff and hasattr(staff, "staffpermission"):
        return staff.staffpermission
    return None


def curriculum_permissions(user):
    if not user.is_authenticated:
        return {"access": False, "manage": False, "control": False}
    if user.is_superuser or user.role in CONTROL_ROLES:
        return {"access": True, "manage": True, "control": True}
    if not _school_feature_enabled(user):
        return {"access": False, "manage": False, "control": False}
    from results.group_access import is_group_head

    if user.role == "admin" or is_group_head(user):
        # A group head office login is the school admin for every campus in
        # its own group, so it gets the same curriculum access.
        return {"access": True, "manage": True, "control": False}
    record = _permission_record(user)
    return {
        "access": bool(record and record.can_access_curriculum),
        "manage": bool(record and record.can_manage_curriculum),
        "control": False,
    }


def curriculum_required(*, manage=False, control=False):
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            permissions = curriculum_permissions(request.user)
            if not permissions["control"]:
                school = getattr(request.user, "school", None)
                subscription = (
                    SchoolSubscription.objects.filter(school=school).first()
                    if school else None
                )
                if not subscription or not subscription.is_valid():
                    return redirect("subscription_expired" if school else "no_school")
            allowed = permissions["control"] if control else (
                permissions["manage"] if manage else permissions["access"]
            )
            if allowed:
                request.curriculum_permissions = permissions
                return view_func(request, *args, **kwargs)
            # Say why. A switched-off module is not a personal permission
            # problem, and sending the reader back to the home dashboard made
            # the button look broken: it bounced with no way forward.
            school = getattr(request.user, "school", None)
            if school is not None and not _school_feature_enabled(request.user):
                messages.error(
                    request,
                    "Curriculum & Planning is switched off for this school. "
                    "Ask the Control Tower to enable it under School Features.",
                )
                return redirect("module_locked", key="curriculum")
            messages.error(
                request,
                "You do not have permission to access this Curriculum Intelligence area.",
            )
            return redirect("dashboard")
        return wrapped
    return decorator