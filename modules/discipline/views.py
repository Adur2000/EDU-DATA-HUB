"""Discipline & Behavior module views.

Tenant-scoped via the acting user's school. Teachers record (Pending);
school admins approve/reject. Includes the overview dashboard with Chart.js
data, quick entry, the merit/demerit log, progressive discipline,
interventions, probation, behavior report cards (xhtml2pdf), the parent
portal tab data, and appeals.
"""
import io
import logging

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import get_template
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from functools import wraps
from xhtml2pdf import pisa

from results.models import AuditLog, Student
from results.tenant import is_control_tower
from results.views import require_perm
from .forms import (
    BehaviorCategoryForm,
    BehaviorRecordForm,
    EscalationRuleForm,
    InterventionPlanForm,
    ProbationRecordForm,
    QuickBehaviorForm,
)
from .models import (
    BehaviorAuditLog,
    BehaviorCategory,
    BehaviorRecord,
    EscalationRule,
    EscalationRun,
    InterventionPlan,
    ProbationRecord,
)
from . import services

logger = logging.getLogger(__name__)
User = get_user_model()


def _user_school(user):
    """Delegates to the single tenant resolver.

    Historical order preserved: the direct school FK first, then the school
    admin profile.
    """
    from results.tenant import resolve_user_school, user_school_only

    school = user_school_only(user)
    if school is not None:
        return school
    return resolve_user_school(user, include_student=False, superuser_none=False)


def discipline_required(view_func):
    return require_perm("can_access_discipline")(view_func)


def _is_admin(user):
    return user.is_superuser or getattr(user, "role", None) in ("ceo", "admin")


def _safe_next(request, fallback):
    candidate = request.POST.get("next") or request.GET.get("next")
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}
    ):
        return candidate
    return fallback


def _audit(user, school, action, details, obj):
    AuditLog.objects.create(
        user=user, school=school, action=action[:255],
        action_type="update" if "Edited" in action or "Approved" in action else
        "delete" if "Deleted" in action else "create",
        action_details=details[:255], model_name=obj.__class__.__name__,
        object_id=str(getattr(obj, "id", "")),
    )


def _seed_if_empty(school):
    """First visit: give the school starter categories + default rules."""
    if school is None:
        return
    if not BehaviorCategory.objects.filter(school=school).exists():
        services.default_categories(school)
    if not EscalationRule.objects.filter(school=school).exists():
        services.ensure_default_rules(school)


# =========================================================
# OVERVIEW DASHBOARD
# =========================================================
@discipline_required
def dashboard(request):
    school = _user_school(request.user)
    _seed_if_empty(school)
    today = timezone.localdate()

    merits_today = BehaviorRecord.objects.filter(
        school=school, points__gte=0, timestamp__date=today,
        status="Approved",
    ).count()
    demerits_today = BehaviorRecord.objects.filter(
        school=school, points__lt=0, timestamp__date=today,
        status="Approved",
    ).count()
    on_probation = ProbationRecord.objects.filter(
        school=school, status="Active"
    ).count()
    active_interventions = InterventionPlan.objects.filter(
        school=school, status="Active"
    ).count()

    recent = BehaviorRecord.objects.filter(school=school).select_related(
        "student", "category", "recorded_by"
    )[:10]
    pending_count = BehaviorRecord.objects.filter(
        school=school, status="Pending"
    ).count()

    # Student of the Week: most approved merits in the last 7 days
    week_start = today - timezone.timedelta(days=7)
    top = (
        BehaviorRecord.objects.filter(
            school=school, status="Approved", points__gte=0,
            timestamp__date__gte=week_start,
        )
        .values("student", "student__name")
        .annotate(total=Sum("points"))
        .order_by("-total")
        .first()
    )

    chart_weeks = services.weekly_merit_demerit(school, weeks=4)
    chart_labels = [row["week"] for row in chart_weeks]
    chart_merits = [row["merits"] for row in chart_weeks]
    chart_demerits = [row["demerits"] for row in chart_weeks]

    breakdown = services.category_breakdown(school)
    radar_labels = [row["category__name"] for row in breakdown][:8]
    radar_points = [row["total"] for row in breakdown][:8]

    escalations = EscalationRun.objects.filter(school=school).select_related(
        "student"
    )[:8]

    context = {
        "merits_today": merits_today,
        "demerits_today": demerits_today,
        "on_probation": on_probation,
        "active_interventions": active_interventions,
        "recent": recent,
        "pending_count": pending_count,
        "top_student": top,
        "chart_labels": chart_labels,
        "chart_merits": chart_merits,
        "chart_demerits": chart_demerits,
        "radar_labels": radar_labels,
        "radar_points": radar_points,
        "escalations": escalations,
        "quick_form": QuickBehaviorForm(school=school),
    }
    return render(request, "discipline/dashboard.html", context)


# =========================================================
# RECORD BEHAVIOR (quick + full)
# =========================================================
@discipline_required
def record_behavior(request):
    school = _user_school(request.user)
    _seed_if_empty(school)
    form = BehaviorRecordForm(school=school)

    if request.method == "POST":
        form = BehaviorRecordForm(request.POST, request.FILES, school=school)
        if form.is_valid():
            record, total = services.create_record(
                school=school,
                student=form.cleaned_data["student"],
                category=form.cleaned_data["category"],
                recorded_by=request.user,
                description=form.cleaned_data["description"],
                points=form.cleaned_data.get("points"),
                location=form.cleaned_data.get("location", ""),
                witness=form.cleaned_data.get("witness", ""),
                attachments=form.cleaned_data.get("attachments"),
            )
            _audit(request.user, school, "Recorded behavior",
                   f"{record.student.name}: {record.category.name}", record)
            messages.success(
                request,
                f"Recorded: {record.student.name} — {record.category.name} "
                f"({record.points:+d}). Status: {record.status}.",
            )
            return redirect(_safe_next(request, reverse("module_discipline:log")))
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)

    return render(
        request,
        "discipline/record_behavior.html",
        {"form": form,
         "categories": BehaviorCategory.objects.filter(school=school, is_active=True)},
    )


@discipline_required
@transaction.atomic
def quick_record(request):
    """Modal quick entry from the dashboard."""
    school = _user_school(request.user)
    if request.method != "POST":
        return redirect("module_discipline:dashboard")
    form = QuickBehaviorForm(request.POST, school=school)
    if form.is_valid():
        category = form.cleaned_data["category"]
        record, total = services.create_record(
            school=school,
            student=form.cleaned_data["student"],
            category=category,
            recorded_by=request.user,
            description=form.cleaned_data["description"],
            points=form.cleaned_data.get("points"),
        )
        _audit(request.user, school, "Recorded behavior (quick)",
               f"{record.student.name}: {record.category.name}", record)
        messages.success(
            request,
            f"Recorded: {record.student.name} — {category.name} "
            f"({record.points:+d}). Status: {record.status}.",
        )
    else:
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect(_safe_next(request, reverse("module_discipline:dashboard")))


# =========================================================
# MERIT & DEMERIT LOG + APPROVALS
# =========================================================
@discipline_required
def log(request):
    school = _user_school(request.user)
    records = BehaviorRecord.objects.filter(school=school).select_related(
        "student", "category", "recorded_by"
    )

    status_filter = request.GET.get("status") or ""
    type_filter = request.GET.get("type") or ""
    student_id = request.GET.get("student") or ""
    if status_filter:
        records = records.filter(status=status_filter)
    if type_filter == "merit":
        records = records.filter(points__gte=0)
    elif type_filter == "demerit":
        records = records.filter(points__lt=0)
    if student_id:
        records = records.filter(student__student_id__icontains=student_id)

    return render(
        request,
        "discipline/log.html",
        {"records": records[:200], "status_filter": status_filter,
         "type_filter": type_filter, "student_query": student_id,
         "is_admin": _is_admin(request.user),
         "pending_count": BehaviorRecord.objects.filter(
             school=school, status="Pending").count()},
    )


@discipline_required
@transaction.atomic
def approve_record(request, record_id):
    school = _user_school(request.user)
    record = get_object_or_404(BehaviorRecord, pk=record_id, school=school)
    if not _is_admin(request.user):
        messages.error(request, "Only school admins can approve records.")
        return redirect("module_discipline:log")
    previous = record.status
    record.status = "Approved"
    record.save(update_fields=["status"])
    record.log_audit(request.user, f"Approved (was {previous})")
    _audit(request.user, school, "Approved behavior record",
           f"{record.student.name}: {record.category.name}", record)
    messages.success(request, "Record approved.")
    return redirect(_safe_next(request, reverse("module_discipline:log")))


@discipline_required
@transaction.atomic
def reject_record(request, record_id):
    school = _user_school(request.user)
    record = get_object_or_404(BehaviorRecord, pk=record_id, school=school)
    if not _is_admin(request.user):
        messages.error(request, "Only school admins can reject records.")
        return redirect("module_discipline:log")
    previous = record.status
    record.status = "Rejected"
    record.save(update_fields=["status"])
    record.log_audit(request.user, f"Rejected (was {previous})")
    _audit(request.user, school, "Rejected behavior record",
           f"{record.student.name}: {record.category.name}", record)
    messages.success(request, "Record rejected.")
    return redirect(_safe_next(request, reverse("module_discipline:log")))


@discipline_required
def record_detail(request, record_id):
    school = _user_school(request.user)
    record = get_object_or_404(
        BehaviorRecord, pk=record_id, school=school
    )
    return render(
        request,
        "discipline/record_detail.html",
        {"record": record, "audit_logs": record.audit_logs.select_related("acted_by"),
         "is_admin": _is_admin(request.user)},
    )


# =========================================================
# PROGRESSIVE DISCIPLINE
# =========================================================
@discipline_required
def progressive_discipline(request):
    school = _user_school(request.user)
    _seed_if_empty(school)
    rules = EscalationRule.objects.filter(school=school)
    runs = EscalationRun.objects.filter(school=school).select_related("student")[:30]
    # Student demerit totals (top offenders + their net totals)
    totals = (
        BehaviorRecord.objects.filter(school=school, status="Approved")
        .values("student", "student__name", "student__student_id")
        .annotate(net=Sum("points"))
        .order_by("net")[:20]
    )
    return render(
        request,
        "discipline/progressive.html",
        {"rules": rules, "runs": runs, "totals": totals,
         "rule_form": EscalationRuleForm(),
         "is_admin": _is_admin(request.user)},
    )


@discipline_required
def rule_add(request):
    school = _user_school(request.user)
    if request.method == "POST" and _is_admin(request.user):
        form = EscalationRuleForm(request.POST)
        if form.is_valid():
            rule = form.save(commit=False)
            rule.school = school
            rule.save()
            messages.success(request, "Escalation rule added.")
        else:
            for errs in form.errors.values():
                for e in errs:
                    messages.error(request, e)
    return redirect("module_discipline:progressive")


@discipline_required
def rule_delete(request, rule_id):
    school = _user_school(request.user)
    if request.method == "POST" and _is_admin(request.user):
        rule = get_object_or_404(EscalationRule, pk=rule_id, school=school)
        rule.delete()
        messages.success(request, "Escalation rule removed.")
    return redirect("module_discipline:progressive")


# =========================================================
# INTERVENTIONS & RESTORATIVE JUSTICE
# =========================================================
@discipline_required
def interventions(request):
    school = _user_school(request.user)
    plans = InterventionPlan.objects.filter(school=school).select_related(
        "student", "assigned_to"
    )
    return render(
        request,
        "discipline/interventions.html",
        {"plans": plans,
         "form": InterventionPlanForm(
             school=school, allow_all=is_control_tower(request.user)),
         "staff": User.objects.filter(
             Q(school=school) | Q(schooladmin__school=school)
         ).distinct(),
         "is_admin": _is_admin(request.user)},
    )


@discipline_required
def intervention_add(request):
    school = _user_school(request.user)
    if request.method == "POST":
        if not _is_admin(request.user):
            messages.error(request, "Only school admins can create intervention plans.")
            return redirect("module_discipline:interventions")
        form = InterventionPlanForm(
            request.POST, school=school,
            allow_all=is_control_tower(request.user))
        if form.is_valid():
            plan = form.save(commit=False)
            plan.school = school
            plan.save()
            _audit(request.user, school, "Created intervention",
                   f"{plan.student.name}: {plan.type}", plan)
            messages.success(request, f"Intervention plan created ({plan.type}).")
            return redirect("module_discipline:interventions")
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("module_discipline:interventions")


@discipline_required
def intervention_update(request, plan_id):
    school = _user_school(request.user)
    plan = get_object_or_404(InterventionPlan, pk=plan_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action in ("complete", "cancel") and not _is_admin(request.user):
            messages.error(request, "Only school admins can complete or cancel intervention plans.")
            return redirect("module_discipline:interventions")
        if action == "complete":
            plan.status = "Completed"
            plan.outcome = request.POST.get("outcome") or plan.outcome
            messages.success(request, "Intervention marked completed.")
        elif action == "cancel":
            plan.status = "Cancelled"
            messages.success(request, "Intervention cancelled.")
        elif action == "note":
            note = (request.POST.get("progress_notes") or "").strip()
            if note:
                stamp = timezone.localtime().strftime("%d %b %Y %H:%M")
                plan.progress_notes = f"{plan.progress_notes}\n[{stamp}] {note}".strip()
                messages.success(request, "Progress note added.")
        plan.save()
        _audit(request.user, school, f"Intervention {action or 'updated'}",
               f"{plan.student.name}: {plan.type}", plan)
    return redirect("module_discipline:interventions")


# =========================================================
# PROBATION
# =========================================================
@discipline_required
def probation(request):
    school = _user_school(request.user)
    records = ProbationRecord.objects.filter(school=school).select_related("student")
    return render(
        request,
        "discipline/probation.html",
        {"records": records, "form": ProbationRecordForm(school=school),
         "is_admin": _is_admin(request.user)},
    )


@discipline_required
def probation_add(request):
    school = _user_school(request.user)
    if request.method == "POST":
        if not _is_admin(request.user):
            messages.error(request, "Only school admins can create probation records.")
            return redirect("module_discipline:probation")
        form = ProbationRecordForm(request.POST, school=school)
        if form.is_valid():
            rec = form.save(commit=False)
            rec.school = school
            rec.save()
            _audit(request.user, school, "Created probation",
                   f"{rec.student.name}", rec)
            messages.success(request, "Probation record created.")
            return redirect("module_discipline:probation")
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("module_discipline:probation")


@discipline_required
def probation_update(request, record_id):
    school = _user_school(request.user)
    rec = get_object_or_404(ProbationRecord, pk=record_id, school=school)
    if request.method == "POST":
        status = request.POST.get("status")
        if status in ("Active", "Completed", "Failed"):
            rec.status = status
        notes = (request.POST.get("improvement_notes") or "").strip()
        if notes:
            stamp = timezone.localtime().strftime("%d %b %Y %H:%M")
            rec.improvement_notes = f"{rec.improvement_notes}\n[{stamp}] {notes}".strip()
        rec.save()
        _audit(request.user, school, "Updated probation", f"{rec.student.name}", rec)
        messages.success(request, "Probation record updated.")
    return redirect("module_discipline:probation")


# =========================================================
# BEHAVIOR REPORTS + REPORT CARD PDF
# =========================================================
@discipline_required
def reports(request):
    school = _user_school(request.user)
    student_q = (request.GET.get("student") or "").strip()
    students = Student.objects.filter(school=school).order_by("name")
    if student_q:
        students = students.filter(
            Q(name__icontains=student_q) | Q(student_id__icontains=student_q)
        )
    rows = []
    for student in students[:60]:
        net = services.student_points(student)
        merits = BehaviorRecord.objects.filter(
            student=student, status="Approved", points__gte=0
        ).aggregate(t=Sum("points"))["t"] or 0
        demerits = BehaviorRecord.objects.filter(
            student=student, status="Approved", points__lt=0
        ).aggregate(t=Sum("points"))["t"] or 0
        rows.append({
            "student": student, "merits": merits, "demerits": demerits,
            "net": net, "rating": services.behavior_rating(net),
        })
    return render(
        request,
        "discipline/reports.html",
        {"rows": rows, "student_query": student_q},
    )


@discipline_required
def report_card(request, student_id):
    """Behavior Report Card. `format=pdf` renders via xhtml2pdf;
    otherwise an HTML form for the teacher's qualitative comments."""
    school = _user_school(request.user)
    student = get_object_or_404(Student, pk=student_id, school=school)

    merits = BehaviorRecord.objects.filter(
        student=student, status="Approved", points__gte=0
    ).aggregate(t=Sum("points"))["t"] or 0
    demerits = BehaviorRecord.objects.filter(
        student=student, status="Approved", points__lt=0
    ).aggregate(t=Sum("points"))["t"] or 0
    net = merits + demerits
    rating = services.behavior_rating(net)
    records = BehaviorRecord.objects.filter(
        student=student, status="Approved"
    ).select_related("category")[:30]

    comments = request.POST.get("comments", "") if request.method == "POST" else ""

    context = {
        "student": student, "merits": merits, "demerits": demerits,
        "net": net, "rating": rating, "records": records,
        "comments": comments, "today": timezone.localdate(),
        "school": school,
    }

    if request.method == "POST" and request.POST.get("format") == "pdf":
        html = get_template("discipline/report_card_pdf.html").render(context)
        response = HttpResponse(content_type="application/pdf")
        filename = f"behavior_card_{student.student_id}.pdf"
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        status = pisa.CreatePDF(io.StringIO(html), dest=response)
        if status.err:
            return HttpResponse("Error generating PDF", status=500)
        _audit(request.user, school, "Generated behavior report card",
               student.name, student)
        return response

    return render(request, "discipline/report_card.html", context)


# =========================================================
# PARENT PORTAL + APPEALS
# =========================================================
def parent_behavior(request):
    """Behavior tab for the parent portal (also usable by students for
    their own record). Read-only, plus appeal action on demerits."""
    if not request.user.is_authenticated:
        return redirect("login")
    from modules.payments.services import resolve_parent_student

    student = resolve_parent_student(request.user)
    if student is None:
        return render(request, "discipline/parent_behavior.html",
                      {"student": None, "records": [], "net": 0,
                       "merits": 0, "demerits": 0})
    school = student.school
    records = BehaviorRecord.objects.filter(
        student=student, school=school
    ).select_related("category")
    merits = BehaviorRecord.objects.filter(
        student=student, status="Approved", points__gte=0
    ).aggregate(t=Sum("points"))["t"] or 0
    demerits = BehaviorRecord.objects.filter(
        student=student, status="Approved", points__lt=0
    ).aggregate(t=Sum("points"))["t"] or 0
    return render(
        request,
        "discipline/parent_behavior.html",
        {"student": student, "records": records, "merits": merits,
         "demerits": demerits, "net": merits + demerits,
         "rating": services.behavior_rating(merits + demerits)},
    )


@transaction.atomic
def appeal_record(request, record_id):
    """Parent appeals a demerit → status Under Appeal + admin notified."""
    if not request.user.is_authenticated:
        return redirect("login")
    from modules.payments.services import resolve_parent_student

    student = resolve_parent_student(request.user)
    record = get_object_or_404(BehaviorRecord, pk=record_id, student=student)
    if request.method == "POST" and record.points < 0 and record.status == "Approved":
        record.status = "Under Appeal"
        record.appeal_note = (request.POST.get("appeal_note") or "").strip()
        record.save(update_fields=["status", "appeal_note"])
        record.log_audit(request.user, "Appealed by parent",
                         record.appeal_note[:200])
        services.notify_appeal(record)
        messages.success(
            request,
            "Appeal submitted. The school admin has been notified and will review it.",
        )
    return redirect("module_discipline:parent_behavior")
