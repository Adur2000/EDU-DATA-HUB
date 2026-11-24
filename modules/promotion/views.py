"""Dashboard, batch review and placement history for student promotion."""

from datetime import date
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from results.decorators import subscription_required
from results.models import AcademicYear, SchoolClass, Student
from results.utils.school import get_school
from results.views import require_perm

from . import services
from .models import (
    OUTCOME_CHOICES,
    PromotionBatch,
    PromotionPeriod,
    PromotionRecord,
    StudentClassPlacement,
)


def _promotion_gate(view_func):
    """Login + subscription + the register's own student-management permission."""

    gated = subscription_required(require_perm("can_manage_students")(view_func))

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if request.user.is_authenticated and getattr(
                getattr(request.user, "school", None), "tenant_mode", "full_school"
        ) == "tuition_only":
            messages.error(
                request, "Promotion and class transition are for school tenants.")
            return redirect("dashboard")
        return gated(request, *args, **kwargs)

    return login_required(wrapper)


def _is_admin(user):
    role = (getattr(user, "role", "") or "").strip().lower()
    return bool(user.is_superuser or role in {"admin", "school admin", "ceo"})


def _admin_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not _is_admin(request.user):
            messages.error(
                request,
                "Only a school administrator can configure promotion periods, "
                "approve batches or apply transitions.")
            return redirect("module_promotion:dashboard")
        return view_func(request, *args, **kwargs)

    return wrapper


def _school(request):
    school = get_school(request.user)
    if school is None:
        messages.error(request, "Your account is not linked to a school.")
    return school


def _parse_date(raw):
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


def _latest_period(school):
    periods = PromotionPeriod.objects.filter(school=school)
    open_period = next((p for p in periods if p.is_open), None)
    return open_period or periods.first()


def _period_for(request, school, raw=None):
    period_id = raw or request.POST.get("period") or request.GET.get("period")
    if period_id:
        return PromotionPeriod.objects.filter(
            pk=period_id, school=school).first()
    return _latest_period(school)


def _scoped_classes(school):
    return (SchoolClass.objects.filter(school=school)
            .select_related("stream")
            .order_by("promotion_order", "name", "id"))


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@_promotion_gate
def dashboard(request):
    school = _school(request)
    if school is None:
        return redirect("dashboard")
    period = _period_for(request, school)
    periods = PromotionPeriod.objects.filter(school=school).select_related(
        "from_academic_year", "to_academic_year")
    batches = (PromotionBatch.objects.filter(school=school)
               .select_related("period", "source_class", "created_by",
                               "approved_by")
               .order_by("-created_at"))
    if period is not None:
        batches = batches.filter(period=period)
    stats = services.dashboard_stats(period) if period else {
        "learners": Student.objects.filter(
            school=school, enrolment_state="active").count(),
        "classes": SchoolClass.objects.filter(school=school).count(),
        "batches": 0, "waiting": 0, "ready": 0, "applied": 0,
        "placements": 0, "retained": 0, "pending_review": 0,
    }
    placements = (StudentClassPlacement.objects.filter(school=school)
                  .select_related("student", "school_class", "stream",
                                  "academic_year")
                  .order_by("-started_on", "-id")[:12])
    waiting_batches = (PromotionBatch.objects.filter(
        school=school, status__in=["pending_approval", "approved"])
        .select_related("period")[:6])
    progression = services.progression_rows(school)

    return render(request, "promotion/dashboard.html", {
        "school": school,
        "period": period,
        "periods": periods,
        "stats": stats,
        "batches": batches[:15],
        "waiting_batches": waiting_batches,
        "placements": placements,
        "progression": progression[:20],
        "has_explicit_order": bool(progression) and all(
            row["klass"].promotion_order is not None for row in progression),
        "active_nav": "promotion",
    })


# ---------------------------------------------------------------------------
# Periods + class ladder
# ---------------------------------------------------------------------------
@_promotion_gate
def periods(request):
    school = _school(request)
    if school is None:
        return redirect("dashboard")
    if request.method == "POST":
        if not _is_admin(request.user):
            messages.error(request, "Only a school administrator can change "
                                    "promotion settings.")
            return redirect("module_promotion:periods")
        action = request.POST.get("action") or "save_period"
        if action == "save_order":
            orders = {
                key[len("order_"):]: value
                for key, value in request.POST.items()
                if key.startswith("order_")
            }
            updated = services.set_class_order(school, orders)
            messages.success(
                request,
                f"Class progression saved ({updated} class(es)). The preview "
                "now follows this order.")
        else:
            period_id = request.POST.get("period_id")
            period = (PromotionPeriod.objects.filter(pk=period_id, school=school)
                      .first() if period_id else None)
            name = (request.POST.get("name") or "").strip()
            if not name:
                messages.error(request, "Give the promotion period a name.")
                return redirect("module_promotion:periods")
            from_year = AcademicYear.objects.filter(
                pk=request.POST.get("from_academic_year"), school=school).first()
            to_year = AcademicYear.objects.filter(
                pk=request.POST.get("to_academic_year"), school=school).first()
            opens_on = _parse_date(request.POST.get("opens_on"))
            closes_on = _parse_date(request.POST.get("closes_on"))
            if opens_on and closes_on and closes_on < opens_on:
                messages.error(request, "The closing date is before the opening date.")
                return redirect("module_promotion:periods")
            try:
                max_retention = max(0, int(request.POST.get(
                    "max_retention_years") or 1))
            except ValueError:
                max_retention = 1
            values = {
                "name": name,
                "from_academic_year": from_year,
                "to_academic_year": to_year,
                "opens_on": opens_on,
                "closes_on": closes_on,
                "is_active": request.POST.get("is_active") == "on",
                "requires_approval": request.POST.get("requires_approval") == "on",
                "allow_retention": request.POST.get("allow_retention") == "on",
                "max_retention_years": max_retention,
                "block_on_arrears": request.POST.get("block_on_arrears") == "on",
                "notes": (request.POST.get("notes") or "").strip(),
            }
            if period is None:
                if PromotionPeriod.objects.filter(school=school, name=name).exists():
                    messages.error(request, "A period with that name already exists.")
                    return redirect("module_promotion:periods")
                PromotionPeriod.objects.create(
                    school=school, created_by=request.user, **values)
                messages.success(request, f"Promotion period “{name}” created.")
            else:
                for field, value in values.items():
                    setattr(period, field, value)
                period.save()
                messages.success(request, f"Promotion period “{name}” updated.")
        return redirect("module_promotion:periods")

    edit = None
    edit_id = request.GET.get("edit")
    if edit_id:
        edit = PromotionPeriod.objects.filter(pk=edit_id, school=school).first()
    return render(request, "promotion/periods.html", {
        "school": school,
        "periods": PromotionPeriod.objects.filter(school=school).select_related(
            "from_academic_year", "to_academic_year"),
        "edit": edit,
        "academic_years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "classes": _scoped_classes(school),
        "progression": services.progression_rows(school),
        "active_nav": "promotion",
    })


# ---------------------------------------------------------------------------
# New batch
# ---------------------------------------------------------------------------
@_promotion_gate
def batch_new(request):
    school = _school(request)
    if school is None:
        return redirect("dashboard")
    period = _period_for(request, school)
    if period is None:
        messages.error(request, "Create a promotion period first.")
        return redirect("module_promotion:periods")

    if request.method == "POST":
        source_class = SchoolClass.objects.filter(
            pk=request.POST.get("source_class"), school=school).first()
        selected_ids = request.POST.getlist("select")
        if not selected_ids:
            messages.error(request, "Select at least one learner to promote.")
            return redirect(f"{reverse('module_promotion:batch_new')}?period={period.pk}")
        rows = []
        errors = []
        for raw_id in selected_ids:
            student = Student.objects.filter(pk=raw_id, school=school).first()
            if student is None:
                continue
            outcome = request.POST.get(f"outcome_{student.pk}") or "promote"
            class_id = request.POST.get(f"to_class_{student.pk}")
            to_class = SchoolClass.objects.filter(
                pk=class_id, school=school).first() if class_id else None
            note = request.POST.get(f"note_{student.pk}") or ""
            rows.append({
                "student": student,
                "outcome": outcome,
                "to_class": to_class,
                "note": note,
            })
            if outcome in {"promote", "exceptional"} and to_class is None:
                errors.append(student.name)
        if errors:
            messages.error(
                request,
                "Choose a target class for: " + ", ".join(errors))
            return redirect(f"{reverse('module_promotion:batch_new')}?period={period.pk}")
        try:
            batch = services.create_batch(
                period, request.user, rows, source_class=source_class,
                notes=(request.POST.get("notes") or "").strip())
        except services.PromotionError as exc:
            messages.error(request, str(exc))
            return redirect(f"{reverse('module_promotion:batch_new')}?period={period.pk}")
        messages.success(
            request,
            f"Batch {batch.reference} created with {batch.records.count()} "
            "learner(s). Review it, approve it, then apply it.")
        return redirect("module_promotion:batch_detail", pk=batch.pk)

    source_class = SchoolClass.objects.filter(
        pk=request.GET.get("source_class"), school=school).first()
    rows = services.build_preview(period, source_class)
    return render(request, "promotion/batch_new.html", {
        "school": school,
        "period": period,
        "periods": PromotionPeriod.objects.filter(school=school),
        "source_class": source_class,
        "classes": _scoped_classes(school),
        "rows": rows,
        "summary": services.preview_summary(rows),
        "outcomes": OUTCOME_CHOICES,
        "active_nav": "promotion",
    })


# ---------------------------------------------------------------------------
# Batch detail
# ---------------------------------------------------------------------------
@_promotion_gate
def batch_detail(request, pk):
    school = _school(request)
    if school is None:
        return redirect("dashboard")
    batch = get_object_or_404(
        PromotionBatch.objects.select_related(
            "period", "period__from_academic_year",
            "period__to_academic_year", "source_class",
            "created_by", "approved_by", "applied_by"),
        pk=pk, school=school)

    if request.method == "POST":
        action = request.POST.get("action") or "save"
        try:
            if action == "save":
                decisions = {}
                for record in batch.records.all():
                    decisions[record.pk] = {
                        "outcome": (request.POST.get(
                            f"outcome_{record.pk}") or record.outcome),
                        "to_class": (request.POST.get(
                            f"to_class_{record.pk}") or None),
                        "note": request.POST.get(f"note_{record.pk}") or "",
                    }
                services.save_decisions(batch, request.user, decisions)
                messages.success(request, "Decisions saved.")
            elif action == "bulk_assign":
                if not _is_admin(request.user):
                    raise services.PromotionError(
                        "Only a school administrator can approve decisions.")
                target = SchoolClass.objects.filter(
                    pk=request.POST.get("bulk_class"), school=school).first()
                if target is None:
                    raise services.PromotionError("Choose a class to assign.")
                records = batch.records.filter(
                    status__in=["draft", "pending_approval"])
                outcome = request.POST.get("bulk_outcome") or "promote"
                if outcome in {"graduate", "pending_review"}:
                    records.update(outcome=outcome, to_class=None,
                                   to_stream=None, requires_placement=False)
                else:
                    records.update(outcome=outcome, to_class=target,
                                   to_stream=target.stream,
                                   requires_placement=False)
                services._event(
                    batch, "bulk_placement", request.user,
                    note=f"{records.count()} learner(s) assigned to {target} "
                         f"as {outcome}.")
                messages.success(
                    request, f"{records.count()} learner(s) assigned to {target}.")
            elif action == "submit":
                services.submit_batch(batch, request.user)
                messages.success(request, "Batch submitted for approval.")
            elif action == "approve":
                if not _is_admin(request.user):
                    raise services.PromotionError(
                        "Only a school administrator can approve a batch.")
                services.approve_batch(
                    batch, request.user,
                    note=(request.POST.get("approval_note") or "").strip())
                messages.success(
                    request,
                    "Batch approved. Learners are not moved until you apply it.")
            elif action == "cancel":
                services.cancel_batch(
                    batch, request.user,
                    note=(request.POST.get("cancel_note") or "").strip())
                messages.success(request, "Batch cancelled. No learner was moved.")
            elif action == "apply":
                if not _is_admin(request.user):
                    raise services.PromotionError(
                        "Only a school administrator can apply a batch.")
                services.apply_batch(batch, request.user)
                messages.success(
                    request,
                    "Promotion applied. Historical results, attendance and fees "
                    "were left untouched.")
            else:
                raise services.PromotionError("Unknown batch action.")
        except services.PromotionError as exc:
            messages.error(request, str(exc))
        return redirect("module_promotion:batch_detail", pk=batch.pk)

    records = (batch.records.select_related(
        "student", "from_class", "from_stream", "to_class", "to_stream",
        "from_academic_year", "to_academic_year").order_by(
            "from_class__name", "student__name"))
    return render(request, "promotion/batch_detail.html", {
        "school": school,
        "batch": batch,
        "period": batch.period,
        "records": records,
        "classes": _scoped_classes(school),
        "events": batch.events.select_related("actor", "record")[:40],
        "outcomes": OUTCOME_CHOICES,
        "can_approve": _is_admin(request.user),
        "summary": {
            "total": records.count(),
            "promote": records.filter(outcome="promote").count(),
            "retain": records.filter(outcome="retain").count(),
            "graduate": records.filter(outcome="graduate").count(),
            "exceptional": records.filter(outcome="exceptional").count(),
            "pending": records.filter(outcome="pending_review").count(),
        },
        "active_nav": "promotion",
    })


# ---------------------------------------------------------------------------
# Placement history
# ---------------------------------------------------------------------------
@_promotion_gate
def placements(request):
    school = _school(request)
    if school is None:
        return redirect("dashboard")
    qs = (StudentClassPlacement.objects.filter(school=school)
          .select_related("student", "school_class", "stream", "academic_year",
                          "promotion_record"))
    query = (request.GET.get("q") or "").strip()
    if query:
        qs = qs.filter(
            Q(student__name__icontains=query)
            | Q(student__student_id__icontains=query))
    class_id = request.GET.get("class")
    if class_id:
        qs = qs.filter(school_class_id=class_id)
    year_id = request.GET.get("year")
    if year_id:
        qs = qs.filter(academic_year_id=year_id)
    if request.GET.get("current") == "1":
        qs = qs.filter(is_current=True)
    qs = qs.order_by("-started_on", "-id")
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "promotion/placements.html", {
        "school": school,
        "page": page,
        "total": qs.count(),
        "query": query,
        "classes": _scoped_classes(school),
        "academic_years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "selected_class": class_id or "",
        "selected_year": year_id or "",
        "current_only": request.GET.get("current") == "1",
        "active_nav": "promotion",
    })
