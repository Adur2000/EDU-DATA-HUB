from django.http import HttpResponseForbidden
from results.models import SchoolSubscription
from functools import wraps
from django.db.models import Max
from datetime import datetime
from .models import Invoice




# results/utils.py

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
    else:
        return "BE2"


def points_from_level(level):
    """Convert PL to numeric points."""
    points_map = {
        "EE1": 6, "EE2": 5,
        "ME1": 4, "ME2": 3,
        "AE1": 2, "AE2": 1,
        "BE1": 0, "BE2": 0
    }
    return points_map.get(level, 0)


def get_school(user):
    """
    Return the school linked to the current user.
    Works for SchoolAdmin and Teacher accounts.
    """
    try:
        if hasattr(user, "schooladmin"):
            return user.schooladmin.school
        elif hasattr(user, "teacher"):
            return user.teacher.school
    except Exception:
        return None
    return None


def check_school_access(user):

    if not hasattr(user, "school") or user.school is None:
        return False

    try:
        sub = SchoolSubscription.objects.get(school=user.school)
        return sub.is_valid()

    except SchoolSubscription.DoesNotExist:
        return False

        from django.http import HttpResponseForbidden



def subscription_required(view_func):
    def wrapper(request, *args, **kwargs):

        # =========================
        # CEO / SUPERUSER BYPASS
        # =========================
        if request.user.is_superuser:
            return view_func(request, *args, **kwargs)

        # =========================
        # NORMAL USERS ONLY
        # =========================
        if not hasattr(request.user, "school") or request.user.school is None:
            return HttpResponseForbidden("No school assigned.")

        try:
            subscription = SchoolSubscription.objects.get(
                school=request.user.school
            )

            if not subscription.is_valid():
                return HttpResponseForbidden("Subscription expired. Please upgrade.")

        except SchoolSubscription.DoesNotExist:
            return HttpResponseForbidden("No subscription found. Please activate.")

        return view_func(request, *args, **kwargs)

    return wrapper

def log_action(user, school, action, instance, before=None, after=None):

    AuditLog.objects.create(
        user=user,
        school=school,
        action=action,
        model_name=instance.__class__.__name__,
        object_id=str(instance.id),
        before=before,
        after=after
    )

def get_event_color(event_type):
    colors = {
        "exam": "#4CAF50",
        "assignment": "#2196F3",
        "holiday": "#FF9800",
        "meeting": "#9C27B0",
        "default": "#607D8B",
    }

    return colors.get(event_type, colors["default"])   



def generate_invoice_number():
    year = datetime.now().year

    last_invoice = Invoice.objects.filter(
        invoice_number__startswith=f"INV-{year}"
    ).aggregate(Max("id"))["id__max"]

    next_id = (last_invoice or 0) + 1

    return f"INV-{year}-{next_id:05d}"