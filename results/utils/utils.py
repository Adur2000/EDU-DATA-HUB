from functools import wraps
from datetime import datetime

from django.http import HttpResponseForbidden

from results.models import (
    SchoolSubscription,
    Invoice,
    AuditLog,
)


# =========================================================
# SUBJECT HEADERS
# =========================================================
SUBJECT_HEADERS = [
    "ENG",
    "KIS",
    "MAT",
    "INTSCI",
    "PRETECH",
    "CRE",
    "SST",
]


# =========================================================
# PERFORMANCE LEVELS
# =========================================================
def performance_level(score):

    if 90 <= score <= 99:
        return "EE1"

    elif 75 <= score <= 89:
        return "EE2"

    elif 58 <= score <= 74:
        return "ME1"

    elif 41 <= score <= 57:
        return "ME2"

    elif 31 <= score <= 40:
        return "AE1"

    elif 21 <= score <= 30:
        return "AE2"

    elif 11 <= score <= 20:
        return "BE1"

    return "BE2"


# =========================================================
# POINTS FROM LEVEL
# =========================================================
def points_from_level(level):

    points_map = {
        "EE1": 6,
        "EE2": 5,
        "ME1": 4,
        "ME2": 3,
        "AE1": 2,
        "AE2": 1,
        "BE1": 0,
        "BE2": 0,
    }

    return points_map.get(level, 0)


# =========================================================
# GET SCHOOL
# =========================================================
def get_school(user):

    if not user or not user.is_authenticated:
        return None

    # CEO / SUPERUSER
    if user.is_superuser:
        return None

    # SCHOOL ADMIN
    try:
        if getattr(user, "schooladmin", None):
            return user.schooladmin.school
    except Exception:
        pass

    # TEACHER
    try:
        if getattr(user, "teacher", None):
            return user.teacher.school
    except Exception:
        pass

    # STUDENT
    try:
        if getattr(user, "student", None):
            return user.student.school
    except Exception:
        pass

    # DIRECT SCHOOL FIELD
    school = getattr(user, "school", None)

    if school:
        return school

    return None


# =========================================================
# SCHOOL ACCESS CHECK
# =========================================================
def check_school_access(user):

    school = get_school(user)

    if not school:
        return False

    try:
        subscription = SchoolSubscription.objects.get(
            school=school
        )

        return subscription.is_valid()

    except SchoolSubscription.DoesNotExist:
        return False


# =========================================================
# SUBSCRIPTION DECORATOR
# =========================================================
def subscription_required(view_func):

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        # CEO BYPASS
        if request.user.is_superuser:
            return view_func(request, *args, **kwargs)

        school = get_school(request.user)

        if not school:
            return HttpResponseForbidden(
                "No school assigned."
            )

        try:
            subscription = SchoolSubscription.objects.get(
                school=school
            )

            if not subscription.is_valid():
                return HttpResponseForbidden(
                    "Subscription expired. Please upgrade."
                )

        except SchoolSubscription.DoesNotExist:
            return HttpResponseForbidden(
                "No subscription found. Please activate."
            )

        return view_func(request, *args, **kwargs)

    return wrapper


# =========================================================
# AUDIT LOGGING
# =========================================================
def log_action(
    user,
    school,
    action,
    instance,
    before=None,
    after=None,
    action_type=None,
    action_details=None,
):

    AuditLog.objects.create(
        user=user,
        school=school,
        action=action,
        action_type=action_type,
        action_details=action_details,
        model_name=instance.__class__.__name__,
        object_id=str(instance.id),
        before=before,
        after=after,
    )


# =========================================================
# CALENDAR EVENT COLORS
# =========================================================
def get_event_color(event_type):

    colors = {
        "exam": "#4CAF50",
        "assignment": "#2196F3",
        "holiday": "#FF9800",
        "meeting": "#9C27B0",
        "default": "#607D8B",
    }

    return colors.get(
        event_type,
        colors["default"]
    )


# =========================================================
# INVOICE NUMBER GENERATOR
# =========================================================
def generate_invoice_number():

    year = datetime.now().year

    count = Invoice.objects.filter(
        invoice_number__startswith=f"INV-{year}"
    ).count()

    return f"INV-{year}-{count + 1:05d}"