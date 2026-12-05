"""Tuition Room — Phase 1 additive views.

Covers: SSO (STEP 4), import flow (STEP 6), Parent Portal (STEP 8),
Student Portal (STEP 9), notification log (STEP 13) and mode-aware
helpers. Existing 13 services are untouched — everything here appends.
"""
import csv
import hmac
from datetime import datetime, time as dt_time, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.core import signing
from django.db import transaction as db_transaction
from django.db.models import Q, Sum
from django.http import HttpResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.http import require_POST

from .models import (
    School,
    Student as CoreStudent,
    Teacher as CoreTeacher,
    User,
    TuitionRoomStudent,
    TuitionRoomTeacher,
    TuitionRoomSession,
    TuitionRoomSubject,
    TuitionAttendanceRecord,
    TuitionRoomAssessment,
    TuitionStudentResult,
    TuitionRoomPayment,
    TuitionRoomFeeStructure,
)

from .tuition_runtime import (
    make_sso_token,
    read_sso_token,
    tenant_mode_for,
    tuition_mode,
)


def _school(user):
    """Delegates to the single tenant resolver (user.school semantics)."""
    from .tenant import user_school_only

    return user_school_only(user)


def _is_standalone(request):
    return tuition_mode(request) == "tuition_only"


# ═══════════════════════════════════════════════════════════════════════════
# STEP 4 — SSO: open the Tuition Room from EdudataHub without re-auth
# ═══════════════════════════════════════════════════════════════════════════

@login_required
def tuition_sso_entry(request):
    """Single-use, 60-second signed hop into the Tuition Room.

    Same Django user table and session machinery — on the main domain the
    session cookie already covers /tuition/, so this simply validates the
    token and redirects to the dashboard. Cross-subdomain hops carry the
    token through ?t= which is consumed once (its nonce is stored in the
    session so a replay is rejected).
    """
    token = request.GET.get("t", "")
    if token:
        uid = read_sso_token(token)
        nonce = signing.dumps({"n": token[:16]}, salt="tuition-sso-nonce")
        if uid is None or request.session.get("sso_used") == token[:16]:
            messages.error(request, "This sign-in link has expired. Please sign in again.")
            return redirect("login")
        request.session["sso_used"] = token[:16]
        user = User.objects.filter(pk=uid, is_active=True).first()
        if user is None:
            messages.error(request, "Account not found.")
            return redirect("login")
        if not request.user.is_authenticated:
            auth_login(request, user)
    return redirect("tuition_dashboard")


@login_required
def tuition_sso_launch(request):
    """Dashboard-side helper: emits a fresh token and redirects to entry."""
    token = make_sso_token(request.user)
    return redirect(f"/tuition/?t={token}")


# ═══════════════════════════════════════════════════════════════════════════
# STEP 6 — Import flow (Type A only, one-way copy)
# ═══════════════════════════════════════════════════════════════════════════

def _teacher_display(t):
    """Display name for a core Teacher (the model stores `full_name`)."""
    name = (getattr(t, "full_name", "") or "").strip()
    if not name:
        user = getattr(t, "user", None)
        if user is not None:
            name = (user.get_full_name() or user.username or "").strip()
    return name or "Unnamed teacher"


def _secret_matches(school, submitted):
    """Constant-time check of the posted secret key against the school's key."""
    expected = school.ensure_import_secret()
    return hmac.compare_digest(
        expected.encode("utf-8"), (submitted or "").strip().encode("utf-8")
    )


def _fill_lookup(context, school):
    """Load EVERY admission record and EVERY teacher the school holds, plus
    the sets of names already copied into the Tuition Room."""
    context["teachers"] = list(
        CoreTeacher.objects.filter(school=school)
        .prefetch_related("subjects")
        .order_by("full_name")
    )
    for t in context["teachers"]:
        t.display_name = _teacher_display(t)
    context["students"] = list(
        CoreStudent.objects.filter(school=school)
        .select_related("student_class")
        .order_by("name")
    )
    context["existing_teachers"] = set(
        TuitionRoomTeacher.objects.filter(school=school).values_list("name", flat=True)
    )
    context["existing_students"] = set(
        TuitionRoomStudent.objects.filter(school=school).values_list("name", flat=True)
    )


@login_required
def tuition_import(request):
    school = _school(request.user)
    if _is_standalone(request):
        return render(request, "results/tuition/import_blocked.html", {
            "section": "import", "school": school,
        })
    if school is None:
        messages.error(request, "Your account is not linked to a school, so there is nothing to import from.")
        return redirect("tuition_dashboard")

    code = (request.POST.get("school_code") or request.GET.get("code") or "").strip().upper()
    secret = (request.POST.get("secret_key") or request.GET.get("secret_key") or "").strip()
    matched = School.objects.filter(code=code).first() if code else None

    context = {
        "section": "import",
        "school": school,
        "code": code,
        "secret": secret,
        "matched": None,
        "error": None,
    }

    def render_import():
        return render(request, "results/tuition/import.html", context)

    action = request.POST.get("action") if request.method == "POST" else None

    if action == "lookup":
        if not matched:
            context["error"] = "No school found with that code. Check the code and try again."
        elif matched.pk != school.pk:
            # Never expose another tenant's people — only say it isn't yours.
            context["error"] = "That code belongs to a different school. You can only import records from your own school."
        elif not _secret_matches(matched, secret):
            context["error"] = "The secret key does not match this school code. Copy the school code + secret key shown in your sidebar and try again."
        else:
            context["matched"] = matched
            _fill_lookup(context, matched)
        return render_import()

    if action == "import":
        if not matched or matched.pk != school.pk:
            context["error"] = "The code must match your own school before importing."
            return render_import()
        if not _secret_matches(matched, secret):
            context["error"] = "The secret key does not match this school code. Re-run the lookup with the key shown in your sidebar."
            return render_import()

        teacher_ids = [v for v in request.POST.getlist("teacher_ids") if v]
        student_ids = [v for v in request.POST.getlist("student_ids") if v]
        imported_t = imported_s = 0

        with db_transaction.atomic():
            for t in CoreTeacher.objects.filter(pk__in=teacher_ids, school=school):
                _, created = TuitionRoomTeacher.objects.get_or_create(
                    school=school,
                    name=_teacher_display(t),
                    defaults={
                        "phone": getattr(t, "phone", "") or "",
                        "email": getattr(t, "email", "") or "",
                    },
                )
                if created:
                    imported_t += 1

            for s in CoreStudent.objects.filter(pk__in=student_ids, school=school).select_related("student_class"):
                _, created = TuitionRoomStudent.objects.get_or_create(
                    school=school,
                    name=s.name,
                    defaults={
                        "gender": getattr(s, "gender", "") or "",
                        "grade_level": str(getattr(s, "student_class", "") or ""),
                        "date_registered": timezone.now().date(),
                    },
                )
                if created:
                    imported_s += 1

        # Audit trail — only fires for a real, key-verified import
        from .audit import log_event, EVENT_TYPE_UPLOAD
        log_event(request.user, school, "Imported tuition students",
                  action_type=EVENT_TYPE_UPLOAD, module="tuition",
                  model_name="TuitionStudent", request=request)

        # Tag traceability via notification log (source = imported_from_school)
        from .models import TuitionNotification
        TuitionNotification.objects.create(
            school=school,
            recipient=request.user,
            recipient_type="admin",
            channel="in_app",
            ntype="import",
            title="Import completed",
            body=f"Imported {imported_t} teacher(s) and {imported_s} student(s) from school {school.code} (source=imported_from_school).",
        )
        messages.success(request, f"Imported {imported_t} teacher(s) and {imported_s} student(s). Existing records were not duplicated.")
        return redirect("tuition_import")

    # GET — a code (+ secret key) in the query string runs the same checked lookup
    if code and secret and matched and matched.pk == school.pk and _secret_matches(matched, secret):
        context["matched"] = matched
        _fill_lookup(context, matched)

    return render_import()


# ═══════════════════════════════════════════════════════════════════════════
# STEP 13 — Unified notification log
# ═══════════════════════════════════════════════════════════════════════════

@login_required
def tuition_notifications_log(request):
    school = _school(request.user)
    qs = None
    try:
        from .models import TuitionNotification
        qs = TuitionNotification.objects.filter(school=school).select_related("recipient").order_by("-created_at")
    except Exception:
        qs = None

    if qs is None:
        return render(request, "results/tuition/notifications_log.html", {
            "section": "notifications", "school": school, "page_obj": None, "rows": [],
        })

    f_rt = request.GET.get("recipient_type", "")
    f_ch = request.GET.get("channel", "")
    f_ty = request.GET.get("type", "")
    f_rd = request.GET.get("read", "")
    f_from = request.GET.get("from", "")
    f_to = request.GET.get("to", "")

    if f_rt:
        qs = qs.filter(recipient_type=f_rt)
    if f_ch:
        qs = qs.filter(channel=f_ch)
    if f_ty:
        qs = qs.filter(ntype=f_ty)
    if f_rd == "read":
        qs = qs.filter(read_at__isnull=False)
    elif f_rd == "unread":
        qs = qs.filter(read_at__isnull=True)
    if f_from:
        qs = qs.filter(created_at__date__gte=f_from)
    if f_to:
        qs = qs.filter(created_at__date__lte=f_to)

    if request.GET.get("export") == "csv":
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="tuition-notifications.csv"'
        w = csv.writer(resp)
        w.writerow(["created_at", "recipient", "recipient_type", "channel", "type", "title", "body", "status", "sent_at", "read_at", "error"])
        for n in qs[:5000]:
            w.writerow([
                n.created_at.strftime("%Y-%m-%d %H:%M"),
                str(n.recipient or "—"),
                n.recipient_type,
                n.channel,
                n.ntype,
                n.title,
                n.body,
                n.status,
                n.sent_at.strftime("%Y-%m-%d %H:%M") if n.sent_at else "",
                n.read_at.strftime("%Y-%m-%d %H:%M") if n.read_at else "",
                n.error or "",
            ])
        return resp

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(request, "results/tuition/notifications_log.html", {
        "section": "notifications",
        "school": school,
        "page_obj": page_obj,
        "f_rt": f_rt, "f_ch": f_ch, "f_ty": f_ty, "f_rd": f_rd,
        "f_from": f_from, "f_to": f_to,
    })


# ═══════════════════════════════════════════════════════════════════════════
# STEP 8 — Tuition Parent Portal (admin accounts view + parent view)
# ═══════════════════════════════════════════════════════════════════════════

def _tuition_students_for_parents(user):
    """Tuition students linked to this parent user (via TuitionStudentUserLink)."""
    from .models import TuitionStudentUserLink
    return TuitionRoomStudent.objects.filter(
        school=_school(user),
        user_links__parent=user,
    ).distinct()


def _parent_portal_context(request):
    user = request.user
    school = _school(user)
    children = _tuition_students_for_parents(user)
    selected = None
    sid = request.GET.get("child")
    if sid:
        selected = children.filter(pk=sid).first()
    if selected is None:
        selected = children.first()

    ctx = {
        "school": school,
        "children": children,
        "child": selected,
        "tuition_role_badge": "Parent",
    }
    if selected:
        today = timezone.now().date()
        upcoming = (
            TuitionRoomSession.objects.filter(
                school=school, date__gte=today, enrolled_students=selected
            )
            .select_related("subject", "teacher")
            .order_by("date")[:5]
        )
        attendance = TuitionAttendanceRecord.objects.filter(
            student=selected).select_related("session__subject").order_by("-session__date")
        att_total = attendance.count()
        att_present = attendance.filter(status="Present").count()
        payments = TuitionRoomPayment.objects.filter(school=school, student=selected).order_by("-date_paid")
        # Money stays Decimal — never binary floats (spec §9).
        billed = (TuitionRoomFeeStructure.objects
                  .filter(session__school=school,
                          session__enrolled_students=selected)
                  .aggregate(t=Sum("amount"))["t"] or Decimal("0"))
        paid = payments.aggregate(t=Sum("amount"))["t"] or Decimal("0")
        balance = billed - paid
        ctx.update({
            "upcoming_sessions": upcoming,
            "attendance": attendance[:25],
            "attendance_rate": round(att_present / att_total * 100, 1) if att_total else None,
            "payments": payments[:25],
            "billed": billed,
            "paid": paid,
            "balance": balance if balance > 0 else Decimal("0"),
        })
    return ctx


@login_required
def tuition_parent_portal(request):
    from .audit import log_event
    log_event(request.user, _school(request), "Visited parent portal",
              module="portal", model_name="Portal", request=request)
    """Parent-facing view. Allowed for role=parent users."""
    if request.user.role != "parent":
        raise Http404()
    return render(request, "results/tuition/parent_portal.html", _parent_portal_context(request))


@login_required
def tuition_parent_admin(request):
    from .audit import log_event
    log_event(request.user, _school(request), "Opened parent portal admin",
              module="tuition", model_name="Portal", request=request)
    """Admin view of parent portal accounts (which parents are linked)."""
    school = _school(request.user)
    from .models import TuitionStudentUserLink
    links = (
        TuitionStudentUserLink.objects.filter(tuition_student__school=school)
        .select_related("parent", "tuition_student")
        .order_by("parent__username")
    )
    unlinked_parents = User.objects.filter(role="parent", school=school).exclude(
        pk__in=links.values_list("parent_id", flat=True)
    )
    return render(request, "results/tuition/parent_admin.html", {
        "section": "parent_admin",
        "school": school,
        "links": links,
        "unlinked_parents": unlinked_parents,
        "students": TuitionRoomStudent.objects.filter(school=school).order_by("name"),
    })


@login_required
@require_POST
def tuition_parent_link(request):
    school = _school(request.user)
    from .models import TuitionStudentUserLink
    parent = get_object_or_404(User, pk=request.POST.get("parent_id"), role="parent", school=school)
    st = get_object_or_404(TuitionRoomStudent, pk=request.POST.get("student_id"), school=school)
    TuitionStudentUserLink.objects.get_or_create(
        tuition_student=st, parent=parent,
        defaults={"created_by": request.user},
    )
    messages.success(request, f"Linked {st.name} to parent {parent.username}.")
    return redirect("tuition_parent_admin")


@login_required
@require_POST
def tuition_parent_unlink(request, pk):
    school = _school(request.user)
    from .models import TuitionStudentUserLink
    link = get_object_or_404(TuitionStudentUserLink, pk=pk, tuition_student__school=school)
    link.delete()
    messages.success(request, "Parent link removed.")
    return redirect("tuition_parent_admin")


# ═══════════════════════════════════════════════════════════════════════════
# STEP 9 — Tuition Student Portal (admin accounts view + student view)
# ═══════════════════════════════════════════════════════════════════════════

def _tuition_student_for_user(user):
    from .models import TuitionStudentUserLink
    return TuitionRoomStudent.objects.filter(
        school=_school(user), user_links__student_user=user,
    ).select_related("teacher").first()


@login_required
def tuition_student_portal(request):
    from .audit import log_event
    log_event(request.user, _school(request), "Visited student portal",
              module="portal", model_name="Portal", request=request)
    if request.user.role != "student":
        raise Http404()
    school = _school(request.user)
    st = _tuition_student_for_user(request.user)
    if st is None:
        # No linked tuition student yet: render the portal's built-in
        # empty state ("No student profile linked yet"). A learner must
        # never be bounced to the admin provisioning screen.
        return render(request, "results/tuition/student_portal.html", {
            "school": school, "student": None, "section": "student_home",
            "tuition_role_badge": "Student",
        })
    ctx = {"school": school, "student": st, "section": "student_home",
           "tuition_role_badge": "Student"}
    if st:
        from .models import (TuitionLiveClass, TuitionRoomAssessment,
                              TuitionRoomTeacher)
        today = timezone.now().date()
        sessions = st.sessions.select_related("subject", "teacher").order_by("-date")
        next_session = sessions.filter(date__gte=today).order_by("date").first()
        results = TuitionStudentResult.objects.filter(student=st, assessment__school=school).select_related("assessment")
        att = TuitionAttendanceRecord.objects.filter(student=st)
        att_total = att.count()
        att_present = att.filter(status="Present").count()
        subjects = TuitionRoomSubject.objects.filter(
            school=school, sessions__enrolled_students=st).distinct()
        upcoming_assessments = TuitionRoomAssessment.objects.filter(
            school=school, assigned_students=st, date__gte=today)
        live_now = TuitionLiveClass.objects.filter(
            school=school, students=st).exclude(
            status__in=("ended", "cancelled")).order_by("-date", "-start_time")[:4]
        ctx.update({
            "my_sessions": sessions[:25],
            "next_session": next_session,
            "results": results,
            "attendance_rate": round(att_present / att_total * 100, 1) if att_total else None,
            "attendance_total": att_total,
            "subjects": subjects,
            # ── Student Learning Portal summary cards (Part 5B) ────────────
            "today": today,
            "n_subjects": subjects.count(),
            "n_upcoming": sessions.filter(date__gte=today).count(),
            "n_completed": sessions.filter(date__lt=today).count(),
            "n_upcoming_assessments": upcoming_assessments.count(),
            "n_results": results.count(),
            "live_classes": live_now,
            # linked tutors for the profile card (spec §5M)
            "linked_tutors": TuitionRoomTeacher.objects.filter(
                school=school, sessions__enrolled_students=st).distinct(),
            # linked tutors for the profile card (Part 5M)
            "linked_tutors": TuitionRoomTeacher.objects.filter(
                school=school, sessions__enrolled_students=st).distinct(),
        })
    return render(request, "results/tuition/student_portal.html", ctx)


@login_required
def tuition_student_admin(request):
    from .audit import log_event
    log_event(request.user, _school(request), "Opened student portal admin",
              module="tuition", model_name="Portal", request=request)
    """Admin view: provision portal accounts for tuition students."""
    school = _school(request.user)
    from .models import TuitionStudentUserLink
    links = (
        TuitionStudentUserLink.objects.filter(tuition_student__school=school)
        .exclude(student_user__isnull=True)
        .select_related("student_user", "tuition_student")
        .order_by("tuition_student__name")
    )
    linked_ids = set(links.values_list("tuition_student_id", flat=True))
    students = TuitionRoomStudent.objects.filter(school=school).order_by("name")
    return render(request, "results/tuition/student_admin.html", {
        "section": "student_admin",
        "school": school,
        "links": links,
        "students": students,
        "linked_ids": linked_ids,
    })


@login_required
@require_POST
def tuition_student_provision(request):
    """Create (or reuse) a portal account for a tuition student."""
    school = _school(request.user)
    from .models import TuitionStudentUserLink
    st = get_object_or_404(TuitionRoomStudent, pk=request.POST.get("student_id"), school=school)
    UserModel = get_user_model()
    username = "stu_" + get_random_string(8).lower()
    password = get_random_string(10)
    user = UserModel.objects.create_user(
        username=username, password=password, role="student", school=school,
        first_name=st.name.split(" ")[0], last_name=" ".join(st.name.split(" ")[1:]),
    )
    TuitionStudentUserLink.objects.update_or_create(
        tuition_student=st,
        defaults={"student_user": user, "created_by": request.user,
                  "provisioned_password": password},
    )
    messages.success(
        request,
        f"Account created — username: {username}  password: {password}  "
        "(visible beside the username below)",
    )
    return redirect("tuition_student_admin")
