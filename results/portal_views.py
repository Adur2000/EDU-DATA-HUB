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
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import reverse

from .models import Fee, FeeStructure, Invoice, Student
from .portal import (
    parent_children,
    parent_dashboard_data,
    portal_nav,
    student_dashboard_data,
    teacher_dashboard_data,
)


# Note: _home_for_role is defined once above — do not duplicate.
def _home_for_role(user):
    role = getattr(user, "role", "")
    if user.is_superuser or role in ("ceo", "super_admin"):
        # Control Tower staff must never land on a school dashboard — that is
        # a cross-tenant exposure, not just a wrong link.
        return "ceo_dashboard"
    # Tuition identities resolve BEFORE the school role ladder. This helper is
    # what the shared shell's home link, portal_login and the news redirect
    # use, so it has to agree with login_view — otherwise a tuition tutor's
    # role='teacher' wins and the first click takes them to the ordinary
    # school Teacher Dashboard. Returns None for everyone else, which keeps
    # the school behaviour below untouched.
    try:
        from .tuition_auth import tuition_home_for
        tuition_home = tuition_home_for(user)
    except Exception:
        tuition_home = None
    if tuition_home:
        return tuition_home
    if role == "staff":
        # A staff member added as an Accountant lands directly on the
        # Accountant (finance) dashboard; other roles get the generic hub.
        try:
            if user.staff_record.role == "Accountant":
                return "accountant_dashboard"
        except Exception:
            pass
        return "staff_dashboard"

    return {
        "teacher": "teacher_dashboard",
        "admin": "school_admin_dashboard",
        "staff": "staff_dashboard",
        "student": "student_dashboard",
        "parent": "parent_dashboard",
    }.get(role, "dashboard")


def _portal_ctx(user, data):
    """Shared template context: nav, role, unread badge."""
    role = getattr(user, "role", "")
    try:
        home_url = reverse(_home_for_role(user))
    except Exception:
        home_url = "/"
    try:
        from .views import _sidebar_perms
        sidebar_perms = _sidebar_perms(user)
    except Exception:
        sidebar_perms = {}
    return {
        "nav": portal_nav(role, user),
        "portal_role": role,
        "unread": data.get("unread", 0) if isinstance(data, dict) else 0,
        "home_url": home_url,
        "sidebar_perms": sidebar_perms,
    }


def _grouped_nav(nav):
    """Group nav items by their optional `group` key for the grouped sidebar.
    Items without a group land in a trailing ungrouped section."""
    order, groups = [], {}
    for item in nav:
        g = item.get("group")
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append(item)
    return [
        {"label": g if g else "Menu", "items": groups[g]}
        for g in order if g is not None
    ] or None


def _parent_display_helpers(data):
    """Presentation-only derived values for the parent dashboard.
    Adds new context keys; never renames or removes existing ones."""
    snap = data.get("snap") or {}
    # Position with medal for top 3 — computed from the child's real rank
    # in their class for the latest exam they sat (see _result_summary).
    rs = snap.get("results_summary") or {}
    pos = rs.get("position")
    cohort = rs.get("cohort_size")
    medals = {1: "\U0001F947", 2: "\U0001F948", 3: "\U0001F949"}
    if pos:
        medal = medals.get(pos, "")
        data["position_display"] = f"{pos} of {cohort} {medal}".strip() if cohort else str(pos)
    else:
        data["position_display"] = "—"
    data["position_exam"] = rs.get("exam_name") or None
    data["position_medal"] = medals.get(pos) if pos else None
    # Outstanding fee, always positive, "KES X" format — real Invoice data.
    fees = snap.get("fees") or {}
    bal = fees.get("balance") or 0
    data["outstanding_display"] = f"{abs(int(round(bal))):,}"
    data["fee_context"] = (
        "In credit — no payment needed" if bal < 0
        else ("Fully paid 🎉" if bal == 0 else "Balance due this term")
    )
    data["fee_tone"] = "ic-green" if bal <= 0 else "ic-red"
    # Academic + attendance KPI displays (real snapshot values).
    avg = rs.get("average")
    data["academic_display"] = (f"{avg}%" if avg is not None else "—")
    att = snap.get("attendance_rate")
    if att is not None:
        target = 85
        data["attendance_display"] = f"{att}%"
        data["attendance_context"] = (
            f"{'Above' if att >= target else 'Below'} target of {target}%"
        )
    else:
        data["attendance_display"] = "—"
        data["attendance_context"] = "No attendance recorded yet"
    # Driver info from the vehicle's assigned driver
    transport = snap.get("transport")
    if transport and getattr(transport, "vehicle", None):
        drv = transport.vehicle.drivers.filter(status="active").first()
        if drv:
            data["driver_info"] = {"name": drv.name, "contact": drv.contact}
    return data


# ----------------------------------------------------------------------
# Parent fees statement (real billing data)
# ----------------------------------------------------------------------
@login_required
def parent_fee_statement(request):
    """Parent-facing fees statement: real invoices, payment history and the
    school's fee structures for the child's class. Replaces the old
    receipt_history redirect (which bounced parents to the accountant area)."""
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect(_home_for_role(user))
    children = parent_children(user)
    child = None
    selected = request.GET.get("child")
    if children:
        if selected:
            child = next((c for c in children if c.student_id == selected), None)
        child = child or children[0]
    ctx = _portal_ctx(user, {})
    ctx.update({
        "children": children,
        "page_title": "Fees Statement",
        "page_subtitle": "Invoices • Payment History • Fee Structure",
    })
    if not child:
        ctx["no_child"] = True
        return render(request, "results/portal/parent_fee_statement.html", ctx)

    school = child.school
    invoices = Invoice.objects.filter(student=child).order_by("-academic_year", "-id")
    payments = Fee.objects.filter(student=child).order_by("-date_paid", "-id")[:50]
    structures = FeeStructure.objects.filter(
        school=school, student_class=child.student_class, is_active=True,
    ).order_by("-academic_year", "-id")

    billed = invoices.aggregate(t=Sum("grand_total"))["t"] or 0
    paid = invoices.aggregate(t=Sum("paid_amount"))["t"] or 0
    direct = (
        Fee.objects.filter(student=child, invoice_id__isnull=True)
        .aggregate(t=Sum("amount"))["t"] or 0
    )
    paid_total = paid + direct
    ctx.update({
        "child": child,
        "selected": selected,
        "invoices": invoices,
        "payments": payments,
        "structures": structures,
        "billed_total": billed,
        "paid_total": paid_total,
        "outstanding": max(int(round(billed - paid_total)), 0),
        "in_credit": paid_total > billed,
        "in_credit_amount": max(int(round(paid_total - billed)), 0),
        "student_type": child.student_type,
    })
    return render(request, "results/portal/parent_fee_statement.html", ctx)


# ----------------------------------------------------------------------
# Teacher
# ----------------------------------------------------------------------
@login_required
def teacher_dashboard(request):
    user = request.user
    if getattr(user, "role", None) not in ("teacher", "staff"):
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
# Staff (non-teaching) portal
# ----------------------------------------------------------------------
@login_required
def staff_dashboard(request):
    """Portal home for non-teaching staff logins created from the
    Add-Staff form. Reuses the teacher hub shell, which degrades gracefully
    when the account has no Teacher record (empty classes / schedule)."""
    user = request.user
    if getattr(user, "role", None) != "staff":
        return redirect(_home_for_role(user))
    data = teacher_dashboard_data(user)
    ctx = _portal_ctx(user, data)
    ctx.update({
        "d": data,
        "page_title": "Staff Dashboard",
        "page_subtitle": "My Workspace • School Support Hub",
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
    from .audit import log_event
    log_event(user, getattr(user, "school", None), "Visited parent portal dashboard",
              module="portal", model_name="Portal", request=request)
    selected = request.GET.get("child") or None
    data = parent_dashboard_data(user, selected_student_id=selected)
    helpers = _parent_display_helpers(data)
    ctx = _portal_ctx(user, data)
    ctx.update({
        "d": helpers,
        # Derived display values also exposed top-level so partials can use
        # them directly in {% include ... with value=... %}.
        **{k: v for k, v in helpers.items()},
        "selected": selected,
        "page_title": "Parent Dashboard",
        "page_subtitle": "Your Child's Journey • Academic • Wellbeing • Future",
    })
    # Grouped sidebar for the parent nav + support contact for the footer.
    ctx["nav_grouped"] = _grouped_nav(ctx["nav"])
    # URL helpers (additive) so partials can link without nested template tags.
    from django.urls import reverse as _rev
    try:
        ctx["pay_url"] = _rev("module_payments:parent_payment_home")
    except Exception:
        ctx["pay_url"] = "#finance"
    try:
        ctx["results_url"] = _rev("parent_results")
    except Exception:
        ctx["results_url"] = "#academics"
    try:
        ctx["notifications_url"] = _rev("notifications")
    except Exception:
        ctx["notifications_url"] = "#"
    try:
        from results.help_reachout import get_help_reachout as _hr_get
        ctx["help_contact"] = _hr_get()
    except Exception:
        try:
            from results.models import HelpReachoutSettings
            ctx["help_contact"] = HelpReachoutSettings.objects.first()
        except Exception:
            pass
    return render(request, "results/portal/parent_dashboard.html", ctx)


# ----------------------------------------------------------------------
# Student
# ----------------------------------------------------------------------
@login_required
def student_dashboard(request):
    from .audit import log_event
    _u = request.user
    log_event(_u, getattr(_u, "school", None), "Visited student portal dashboard",
              module="portal", model_name="Portal", request=request)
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


