"""
Role portal views: Teacher / Parent / Student dashboards.

Thin wrappers around ``results.portal`` data services. All numbers are
computed from the existing models (no duplicates, no hard-coded stats)
and every query is scoped to the signed-in user's own school/records.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .models import Student
from .portal import parent_dashboard_data, portal_nav, student_dashboard_data, teacher_dashboard_data


def _home_for_role(user):
    role = getattr(user, "role", "")
    if user.is_superuser:
        return "ceo_dashboard"
    return {
        "teacher": "teacher_dashboard",
        "admin": "school_admin_dashboard",
        "student": "student_dashboard",
        "parent": "parent_dashboard",
    }.get(role, "dashboard")


def _portal_ctx(user, data):
    """Shared template context: nav, role, unread badge."""
    role = getattr(user, "role", "")
    return {
        "nav": portal_nav(role, user),
        "portal_role": role,
        "unread": data.get("unread", 0) if isinstance(data, dict) else 0,
    }


# ----------------------------------------------------------------------
# Teacher
# ----------------------------------------------------------------------
@login_required
def teacher_dashboard(request):
    user = request.user
    if getattr(user, "role", None) != "teacher":
        return redirect(_home_for_role(user))
    data = teacher_dashboard_data(user)
    ctx = _portal_ctx(user, data)
    ctx.update({
        "d": data,
        "page_title": "Teacher Dashboard",
        "page_subtitle": "My Teaching Hub • Plan • Teach • Assess • Inspire",
    })
    return render(request, "results/portal/teacher_dashboard.html", ctx)


# ----------------------------------------------------------------------
# Parent
# ----------------------------------------------------------------------
@login_required
def parent_dashboard(request):
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect(_home_for_role(user))
    selected = request.GET.get("child") or None
    data = parent_dashboard_data(user, selected_student_id=selected)
    ctx = _portal_ctx(user, data)
    ctx.update({
        "d": data,
        "selected": selected,
        "page_title": "Parent Dashboard",
        "page_subtitle": "Your Child's Journey • Academic • Wellbeing • Future",
    })
    return render(request, "results/portal/parent_dashboard.html", ctx)


# ----------------------------------------------------------------------
# Student
# ----------------------------------------------------------------------
@login_required
def student_dashboard(request):
    user = request.user
    if getattr(user, "role", None) != "student":
        return redirect(_home_for_role(user))
    data = student_dashboard_data(user)
    if data is None:
        messages.error(request, "No student profile is linked to this account yet.")
        return redirect("login")
    ctx = _portal_ctx(user, data)
    ctx.update({
        "d": data,
        "page_title": "Student Dashboard",
        "page_subtitle": "Learn • Grow • Achieve",
    })
    return render(request, "results/portal/student_dashboard.html", ctx)


# ----------------------------------------------------------------------
# Portal login (CODE:IDENTIFIER forms)
# ----------------------------------------------------------------------
def portal_login(request):
    """Dedicated login for the school-code portal formats.

    Students:    CODE:STUDENT-ID  + student ID as password
    Parents:     CODE:PHONE       + phone number as password
    Teachers:    normal username/password issued by the school
    """
    if request.user.is_authenticated:
        return redirect(_home_for_role(request.user))
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect(_home_for_role(user))
        messages.error(request, "Invalid credentials. Check your school code, ID and password.")
    return render(request, "results/portal/login.html")


def _home_for_role(user):
    role = getattr(user, "role", "")
    if user.is_superuser:
        return "ceo_dashboard"
    return {
        "teacher": "teacher_dashboard",
        "admin": "school_admin_dashboard",
        "student": "student_dashboard",
        "parent": "parent_dashboard",
    }.get(role, "dashboard")
