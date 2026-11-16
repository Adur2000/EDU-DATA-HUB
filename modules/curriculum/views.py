import datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.db import transaction
from django.views.decorators.http import require_POST

from results.models import School, Teacher

from .analytics import (
    control_tower_dashboard_data, school_dashboard_data, teacher_dashboard_data,
)
from .forms import (
    AcademicCalendarForm, CurriculumDocumentForm, LessonPlanForm, ResourceForm,
    SchemeForm,
)
from .models import (
    AcademicCalendar, AcademicWeek, CalendarAdoption, CalendarDraft,
    CalendarDraftRow, Curriculum,
    CurriculumAdoption, CurriculumDocument, CurriculumSection,
    CurriculumVersion, Grade, LessonDelivery, LessonPlan, Resource,
    SchemeEntry, SchemeOfWork,
)
from .permissions import CONTROL_ROLES, curriculum_required
from .services import (
    build_draft_calendar, calendar_docx, detect_draft_kind,
    format_date_long,
    generate_calendar_weeks, generate_scheme_entries, lesson_docx,
    parse_calendar_document,
    parse_curriculum_document, parse_resource_document, populate_lesson_plan,
    regenerate_scheme_entry, render_pdf, scheme_docx, scheme_rows,
    validate_delivery_status_transition,
)
from . import analytics, retrieval


curriculum_gate = curriculum_required()
curriculum_manage = curriculum_required(manage=True)
curriculum_control = curriculum_required(control=True)

# Valid search facets — anything else in the query string is ignored so a
# crafted `type=` value can never widen or break a search.
_SECTION_TYPES = {code for code, _ in CurriculumSection.SECTION_TYPES}


def _school(request):
    return getattr(request.user, "school", None)


def _active_calendar(request):
    """The calendar schools actually plan with: their adopted one when they
    have it, otherwise the published calendar covering today — the one
    built from the TERMS DATE table."""
    school = _school(request)
    if school is not None:
        adoption = CalendarAdoption.objects.filter(
            school=school
        ).select_related("calendar").first()
        if adoption is not None:
            return adoption.calendar
    today = timezone.localdate()
    return (
        AcademicCalendar.objects.filter(
            status="published", start_date__lte=today, end_date__gte=today
        )
        .order_by("-start_date")
        .first()
    )


def _tsc_number(user):
    """TSC registration for the teacher behind ``user`` (empty when absent).

    Shared by every export so the header block is identical across the
    scheme and lesson DOCX/PDF downloads.
    """
    if user is None:
        return ""
    teacher = Teacher.objects.filter(user=user).first()
    if teacher is None:
        return ""
    return getattr(teacher, "tsc_number", "") or ""


def _can_write(request, school_id):
    """Platform-wide records (school=NULL) are read-only for school users.

    Schools still *see* pushed-down platform content — that is how Control
    Tower distributes documents — but only Control Tower may change it, so a
    school account can never approve, rewrite or regenerate official
    platform records.
    """
    return school_id is not None or request.curriculum_permissions["control"]


def _scoped(queryset, request):
    if request.user.is_superuser or request.user.role in CONTROL_ROLES:
        return queryset
    school = _school(request)
    # Platform-wide records (school=NULL) are visible to every school —
    # that is how Control Tower pushes built documents down to schools.
    queryset = queryset.filter(Q(school=school) | Q(school__isnull=True))
    permissions = getattr(request, "curriculum_permissions", {})
    if not permissions.get("manage") and hasattr(queryset.model, "teacher"):
        queryset = queryset.filter(
            Q(teacher=request.user) | Q(teacher__isnull=True)
        )
    return queryset


@curriculum_gate
def dashboard(request):
    documents = CurriculumDocument.objects.select_related(
        "curriculum_version__curriculum", "grade", "learning_area"
    )[:12]
    resources = Resource.objects.select_related(
        "curriculum_version__curriculum", "grade", "learning_area"
    )[:12]
    schemes = _scoped(
        SchemeOfWork.objects.select_related("school", "subject", "grade", "term"), request
    )[:12]
    lessons = _scoped(
        LessonPlan.objects.select_related("school", "subject", "school_class"), request
    )[:12]
    context = {
        "documents": documents,
        "resources": resources,
        "schemes": schemes,
        "lessons": lessons,
        "scheme_form": SchemeForm(user=request.user),
        "lesson_form": LessonPlanForm(
            school=_school(request), user=request.user,
            can_manage=request.curriculum_permissions["manage"],
        ),
        "can_manage": request.curriculum_permissions["manage"],
        "is_control": request.curriculum_permissions["control"],
        # Control Tower picks a school from a dropdown (a lesson belongs to
        # a real class); school users always plan for their own school.
        "schools": (
            School.objects.order_by("name")
            if request.curriculum_permissions["control"] else []
        ),
        # The calendar this builder plans against — built from Terms Dates.
        "calendar": _active_calendar(request),
        "analytics_url": (
            "module_curriculum:control_dashboard"
            if request.curriculum_permissions["control"]
            else "module_curriculum:school_dashboard"
            if request.curriculum_permissions["manage"]
            else "module_curriculum:teacher_dashboard"
        ),
        "counts": {
            "documents": CurriculumDocument.objects.filter(status="ready").count(),
            "weeks": AcademicWeek.objects.count(),
            "resources": Resource.objects.count(),
            "schemes": _scoped(SchemeOfWork.objects.all(), request).count(),
            "lessons": _scoped(LessonPlan.objects.all(), request).count(),
        },
    }
    return render(request, "curriculum/dashboard.html", context)


@curriculum_control
@require_POST
def upload_document(request):
    form = CurriculumDocumentForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "; ".join(
            f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()
        ))
        return redirect("module_curriculum:dashboard")
    document = form.save(user=request.user)
    try:
        parse_curriculum_document(document)
        pending = document.sections.filter(review_status="pending").count()
        messages.success(
            request,
            f"{document.title} processed: {document.page_count} pages and "
            f"{document.sections.count()} sections extracted.",
        )
        if pending:
            messages.warning(
                request,
                f"{pending} sections await human approval — AI extraction is never "
                "authoritative until approved. Open the AI Review Queue to approve them; "
                "schemes and plans can only be generated from APPROVED sections.",
            )
    except Exception as exc:
        messages.error(request, f"Document uploaded but parsing failed: {exc}")
    if request.user.is_superuser or request.user.role in CONTROL_ROLES:
        return redirect("module_curriculum:control_centre_tab", tab="documents")
    return redirect("module_curriculum:dashboard")


@curriculum_manage
@require_POST
def create_calendar(request):
    form = AcademicCalendarForm(request.POST, request.FILES, user=request.user)
    if not form.is_valid():
        messages.error(request, "; ".join(
            f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()
        ))
        return redirect("module_curriculum:dashboard")
    calendar = form.save(commit=False)
    calendar.uploaded_by = request.user
    if not request.curriculum_permissions["control"]:
        calendar.school = request.user.school
    has_pdf = bool(request.FILES.get("source_document"))
    if has_pdf:
        # Template row the parser needs (dates get replaced per term).
        calendar.start_date = calendar.end_date = timezone.localdate()
    calendar.save()
    if has_pdf:
        try:
            created = parse_calendar_document(calendar)
            messages.success(
                request,
                f"Calendar PDF processed: {len(created)} term calendars created "
                + ", ".join(f"{c.title} ({c.weeks.count()} weeks)" for c in created)
                + ". Review them in Control Centre → Academic Calendars, then publish.",
            )
            if request.user.is_superuser or request.user.role in CONTROL_ROLES:
                return redirect("module_curriculum:control_centre_tab", tab="calendars")
        except ValueError as exc:
            messages.error(
                request,
                f"Could not read the calendar PDF ({exc}). The calendar was saved as a shell — "
                "edit its dates manually or re-upload a standard school calendar.",
            )
        return redirect("module_curriculum:dashboard")
    count = generate_calendar_weeks(calendar)
    messages.success(request, f"{calendar.title} created with {count} academic weeks.")
    return redirect("module_curriculum:dashboard")


@curriculum_gate
@require_POST
def create_scheme(request):
    form = SchemeForm(request.POST, user=request.user)
    if not form.is_valid():
        messages.error(request, "; ".join(
            f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()
        ))
        return redirect("module_curriculum:dashboard")
    scheme = form.save(commit=False)
    scheme.teacher = request.user
    if not request.curriculum_permissions["control"]:
        scheme.school = request.user.school
    scheme.save()
    try:
        count = generate_scheme_entries(scheme, user=request.user)
        messages.success(request, f"Generated {count} grounded weekly scheme entries.")
    except ValueError as exc:
        scheme.delete()
        messages.error(request, str(exc))
    return redirect("module_curriculum:dashboard")


@curriculum_gate
@require_POST
def create_lesson(request):
    school = _school(request)
    if request.curriculum_permissions["control"]:
        school = get_object_or_404(School, pk=request.POST.get("school"))
    form = LessonPlanForm(
        request.POST, school=school, user=request.user,
        can_manage=request.curriculum_permissions["manage"],
    )
    if not form.is_valid():
        messages.error(request, "; ".join(
            f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()
        ))
        return redirect("module_curriculum:dashboard")
    lesson = form.save(commit=False)
    lesson.school = school
    lesson.teacher = request.user
    lesson.save()
    populate_lesson_plan(lesson, user=request.user)
    messages.success(request, f"Lesson plan “{lesson.title}” generated.")
    return redirect("module_curriculum:dashboard")


@curriculum_gate
def scheme_detail(request, pk):
    scheme = get_object_or_404(_scoped(SchemeOfWork.objects.all(), request), pk=pk)
    return render(
        request,
        "curriculum/scheme_detail.html",
        {"scheme": scheme, "rows": scheme_rows(scheme)},
    )


@curriculum_gate
@require_POST
def update_entry_reflection(request, entry_pk):
    """Save the teacher's post-lesson reflection for one scheme row."""
    # SchemeEntry has no school column; scope through the parent scheme.
    entry = get_object_or_404(
        SchemeEntry.objects.select_related("scheme", "scheme__school"),
        pk=entry_pk,
        scheme__in=_scoped(SchemeOfWork.objects.all(), request),
    )
    if not _can_write(request, entry.scheme.school_id):
        messages.error(
            request,
            "Platform-wide scheme rows are read-only for schools — Control "
            "Tower manages that content.",
        )
        return redirect("module_curriculum:scheme_detail", pk=entry.scheme_id)
    entry.reflection = request.POST.get("reflection", "").strip()[:4000]
    entry.save(update_fields=["reflection"])
    messages.success(request, "Reflection saved.")
    return redirect("module_curriculum:scheme_detail", pk=entry.scheme_id)


@curriculum_gate
@require_POST
def update_scheme_status(request, pk):
    scheme = get_object_or_404(_scoped(SchemeOfWork.objects.all(), request), pk=pk)
    if not _can_write(request, scheme.school_id):
        messages.error(
            request,
            "Platform-wide schemes are read-only for schools — Control Tower "
            "manages that content.",
        )
        return redirect("module_curriculum:scheme_detail", pk=pk)
    status = request.POST.get("status")
    if _transition_status(
        scheme, status, request.user, request.curriculum_permissions["manage"],
        request.POST.get("rejection_reason", ""),
        can_control=request.curriculum_permissions["control"],
    ):
        messages.success(request, f"Scheme status changed to {scheme.get_status_display()}.")
    else:
        messages.error(request, "That status change is not allowed.")
    return redirect("module_curriculum:scheme_detail", pk=pk)


@curriculum_gate
def export_scheme_docx(request, pk):
    scheme = get_object_or_404(_scoped(SchemeOfWork.objects.all(), request), pk=pk)
    return FileResponse(
        scheme_docx(scheme, tsc_number=_tsc_number(scheme.teacher)), as_attachment=True,
        filename=f"scheme-{scheme.pk}.docx",
    )


@curriculum_gate
def export_scheme_pdf(request, pk):
    scheme = get_object_or_404(_scoped(SchemeOfWork.objects.all(), request), pk=pk)
    tsc_number = _tsc_number(scheme.teacher)
    return FileResponse(
        render_pdf(
            "curriculum/scheme_pdf.html",
            {"scheme": scheme, "tsc_number": tsc_number, "rows": scheme_rows(scheme)},
        ),
        as_attachment=True, filename=f"scheme-{scheme.pk}.pdf",
    )


@curriculum_gate
def lesson_detail(request, pk):
    lesson = get_object_or_404(_scoped(LessonPlan.objects.all(), request), pk=pk)
    delivery = LessonDelivery.objects.filter(lesson=lesson).first()
    return render(
        request,
        "curriculum/lesson_detail.html",
        {
            "lesson": lesson,
            "delivery": delivery,
            "delivery_statuses": LessonDelivery.COMPLETION_STATUSES,
        },
    )


@curriculum_gate
@require_POST
def update_lesson_status(request, pk):
    lesson = get_object_or_404(_scoped(LessonPlan.objects.all(), request), pk=pk)
    status = request.POST.get("status")
    if _transition_status(
        lesson, status, request.user, request.curriculum_permissions["manage"],
        request.POST.get("rejection_reason", ""),
        can_control=request.curriculum_permissions["control"],
    ):
        messages.success(request, f"Lesson status changed to {lesson.get_status_display()}.")
    else:
        messages.error(request, "That status change is not allowed.")
    return redirect("module_curriculum:lesson_detail", pk=pk)


@curriculum_gate
def export_lesson_docx(request, pk):
    """Lesson plan as a Word document (tenant-scoped like the detail view)."""
    lesson = get_object_or_404(_scoped(LessonPlan.objects.all(), request), pk=pk)
    return FileResponse(
        lesson_docx(lesson, tsc_number=_tsc_number(lesson.teacher)),
        as_attachment=True, filename=f"lesson-{lesson.pk}.docx",
    )


@curriculum_gate
def export_lesson_pdf(request, pk):
    """Printable A4 lesson plan (same scoping as the detail view)."""
    lesson = get_object_or_404(_scoped(LessonPlan.objects.all(), request), pk=pk)
    return FileResponse(
        render_pdf(
            "curriculum/lesson_pdf.html",
            {"lesson": lesson, "tsc_number": _tsc_number(lesson.teacher)},
        ),
        as_attachment=True, filename=f"lesson-{lesson.pk}.pdf",
    )


@curriculum_gate
def mark_taught(request, lesson_pk):
    """Record actual lesson delivery — the LessonDelivery lifecycle
    (plan → ready → taught → reflected → assessed, with exceptions).

    Replaces the old yes/no mark_taught: captures planned/actual dates,
    duration, coverage, reason-if-not-taught, reflection and follow-up.
    """
    lesson = get_object_or_404(_scoped(LessonPlan.objects.all(), request), pk=lesson_pk)
    if request.method == "POST":
        status = request.POST.get("status") or LessonDelivery.TAUGHT
        valid_statuses = {code for code, _ in LessonDelivery.COMPLETION_STATUSES}
        if status not in valid_statuses:
            messages.error(request, "Unknown delivery status.")
            return redirect("module_curriculum:lesson_detail", pk=lesson.pk)
        # Validate numbers and dates BEFORE the transaction: int() and
        # save() raise on malformed input, which would 500 the request or
        # leave a half-written delivery behind.
        planned_raw = request.POST.get("planned_date") or ""
        planned_date = parse_date(planned_raw) if planned_raw else lesson.lesson_date
        actual_raw = request.POST.get("actual_date") or ""
        actual_date = parse_date(actual_raw) if actual_raw else None
        if (planned_raw and planned_date is None) or (actual_raw and actual_date is None):
            messages.error(
                request,
                "That delivery date is not a valid date — nothing was saved.",
            )
            return redirect("module_curriculum:lesson_detail", pk=lesson.pk)
        duration, error = _non_negative_int(
            request.POST.get("duration_minutes"), "Duration"
        )
        if error:
            messages.error(request, error)
            return redirect("module_curriculum:lesson_detail", pk=lesson.pk)
        coverage, error = _non_negative_int(
            request.POST.get("coverage_percent"), "Coverage"
        )
        if error:
            messages.error(request, error)
            return redirect("module_curriculum:lesson_detail", pk=lesson.pk)
        coverage = max(0, min(100, coverage or 0))
        with transaction.atomic():
            delivery = (
                LessonDelivery.objects.select_for_update()
                .filter(lesson=lesson).first()
            )
            if delivery is None:
                delivery = LessonDelivery(
                    lesson=lesson,
                    planned_date=lesson.lesson_date,
                )
            previous_status = (
                delivery.status if delivery.pk else LessonDelivery.PLANNED
            )
            try:
                validate_delivery_status_transition(previous_status, status)
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages))
                return redirect("module_curriculum:lesson_detail", pk=lesson.pk)
            planned_date = request.POST.get("planned_date") or lesson.lesson_date
            actual_date = request.POST.get("actual_date") or None
            duration = request.POST.get("duration_minutes") or None
            coverage = request.POST.get("coverage_percent") or 0
            delivery.status = status
            delivery.planned_date = planned_date
            delivery.actual_date = actual_date
            delivery.actual_duration_minutes = duration
            delivery.coverage_percent = coverage
            delivery.reason = request.POST.get("reason", "").strip()[:2000]
            delivery.reflection = request.POST.get("reflection", "").strip()[:4000]
            delivery.outcome_achieved = request.POST.get("outcome_achieved")
            if delivery.outcome_achieved is not None:
                delivery.outcome_achieved = delivery.outcome_achieved == "on"
            delivery.follow_up_required = bool(request.POST.get("follow_up_required"))
            delivery.recorded_by = request.user
            delivery.save()
        messages.success(
            request, f"Delivery recorded: {delivery.get_status_display()}."
        )
    return redirect("module_curriculum:lesson_detail", pk=lesson.pk)


@curriculum_gate
def teacher_today(request):
    """Teacher's 'My Teaching — Today' workspace: today's timetable lessons
    joined to their delivery lifecycle, plus this week's preparation state."""
    today = timezone.localdate()
    day_name = today.strftime("%A")
    lessons = _scoped(LessonPlan.objects.all(), request).filter(
        lesson_date=today,
    ).select_related("subject", "school_class", "scheme_entry__scheme")
    deliveries = {
        d.lesson_id: d
        for d in LessonDelivery.objects.filter(
            lesson__in=lessons,
        ).select_related("lesson__subject", "lesson__school_class")
    }
    week_start = today - datetime.timedelta(days=today.weekday())
    week_end = week_start + datetime.timedelta(days=6)
    week_lessons = _scoped(LessonPlan.objects.all(), request).filter(
        lesson_date__range=[week_start, week_end],
    )
    week_prepared = week_lessons.exclude(status="draft").count()
    return render(
        request,
        "curriculum/teacher_today.html",
        {
            "today": today,
            "day_name": day_name,
            "items": [
                {
                    "lesson": lesson,
                    "delivery": deliveries.get(lesson.pk),
                }
                for lesson in lessons
            ],
            "week_total": week_lessons.count(),
            "week_prepared": week_prepared,
            "week_need_preparation": week_lessons.count() - week_prepared,
            "delivery_statuses": LessonDelivery.COMPLETION_STATUSES,
        },
    )


def _transition_status(record, target, actor, can_manage, rejection_reason,
                       can_control=False):
    rejection_reason = rejection_reason.strip()
    with transaction.atomic():
        current = type(record).objects.select_for_update().get(pk=record.pk)
        owner_submit = (
            current.teacher_id == actor.id
            and current.status in {"draft", "rejected"}
            and target == "submitted"
        )
        manager_review = can_manage and (
            (current.status == "submitted" and target in {"approved", "rejected"})
            or (
                current.status in {"submitted", "approved", "rejected"}
                and target == "draft"
            )
        )
        # Nobody signs off on their own work. Control Tower is the exception
        # only because it is the sole reviewer of platform-wide content it
        # authored itself — there is nobody else to approve it.
        self_approval = (
            target == "approved"
            and current.teacher_id == actor.id
            and not can_control
        )
        if (
            not (owner_submit or manager_review)
            or self_approval
            or (target == "rejected" and not rejection_reason)
        ):
            return False
        current.status = target
        current.approved_by = actor if target == "approved" else None
        current.approved_at = timezone.now() if target == "approved" else None
        current.rejection_reason = rejection_reason if target == "rejected" else ""
        current.save(update_fields=[
            "status", "approved_by", "approved_at", "rejection_reason", "updated_at",
        ])
    record.status = current.status
    record.approved_by = current.approved_by
    record.approved_at = current.approved_at
    record.rejection_reason = current.rejection_reason
    return True


@curriculum_gate
def teacher_dashboard(request):
    if request.curriculum_permissions["manage"]:
        return redirect("module_curriculum:school_dashboard")
    return render(
        request, "curriculum/analytics_dashboard.html",
        teacher_dashboard_data(request.user),
    )


@curriculum_manage
def school_dashboard(request):
    if request.curriculum_permissions["control"]:
        school_id = request.GET.get("school")
        school = get_object_or_404(School, pk=school_id) if school_id else None
        if school is None:
            return redirect("module_curriculum:control_dashboard")
    else:
        school = request.user.school
    return render(
        request, "curriculum/analytics_dashboard.html",
        school_dashboard_data(school),
    )


@curriculum_control
def control_dashboard(request):
    context = control_tower_dashboard_data()
    context["schools"] = School.objects.order_by("name")
    return render(request, "curriculum/analytics_dashboard.html", context)


# =========================================================
# CONTROL TOWER — CURRICULUM INTELLIGENCE CENTRE
# =========================================================

_CENTRE_TAB_ALIASES = {
    "versions": ("library", "versions"),
    "documents": ("content", "documents"),
    "resources": ("content", "resources"),
}


def _centre_tabs(active):
    """One tab per job — no duplicate library/document/resources pages."""
    return [
        {"key": "library", "label": "Curriculum Library", "active": active == "library"},
        {"key": "content", "label": "Content Sources", "active": active == "content"},
        {"key": "calendars", "label": "Academic Calendars", "active": active == "calendars"},
        {"key": "review", "label": "AI Review Queue", "active": active == "review"},
        {"key": "push", "label": "Push to Schools", "active": active == "push"},
        {"key": "adoption", "label": "Usage & Adoption", "active": active == "adoption"},
    ]


@curriculum_control
def control_centre(request, tab="library"):
    """The Control Tower curriculum hub: one canonical page per workflow."""
    if tab in _CENTRE_TAB_ALIASES:
        target, anchor = _CENTRE_TAB_ALIASES[tab]
        return redirect(
            f"{reverse('module_curriculum:control_centre_tab', args=[target])}#{anchor}"
        )

    valid_tabs = {tab_data["key"] for tab_data in _centre_tabs(tab)}
    if tab not in valid_tabs:
        return redirect("module_curriculum:control_centre_tab", tab="library")

    context = {
        "tab": tab,
        "tabs": _centre_tabs(tab),
        "document_form": CurriculumDocumentForm(user=request.user),
        "resource_form": ResourceForm(),
    }

    if tab == "library":
        context["curricula"] = CurriculumVersion.objects.select_related(
            "curriculum"
        ).annotate(
            document_count=Count("documents", distinct=True),
            resource_count=Count("resources", distinct=True),
            school_count=Count("school_adoptions", distinct=True),
        )
        context["published_count"] = CurriculumVersion.objects.filter(
            status="published"
        ).count()
    elif tab == "content":
        context["documents"] = CurriculumDocument.objects.select_related(
            "curriculum_version__curriculum", "grade", "learning_area"
        )[:100]
        context["resources"] = Resource.objects.select_related(
            "curriculum_version__curriculum", "grade", "learning_area"
        ).prefetch_related("chunks")[:100]
    elif tab == "calendars":
        context["calendars"] = AcademicCalendar.objects.select_related(
            "school", "academic_year", "term"
        ).annotate(week_count=Count("weeks", distinct=True))[:100]
    elif tab == "review":
        sections = CurriculumSection.objects.select_related(
            "document", "document__grade", "document__learning_area"
        ).order_by("document", "order")
        context["pending_count"] = sections.filter(review_status="pending").count()
        context["approved_count"] = sections.filter(review_status="approved").count()
        context["rejected_count"] = sections.filter(review_status="rejected").count()
        scope = request.GET.get("scope", "pending")
        if scope in {"pending", "approved", "rejected"}:
            sections = sections.filter(review_status=scope)
        context["scope"] = scope
        context["sections"] = sections[:200]
        context["review_docs"] = CurriculumDocument.objects.exclude(
            status__in=["uploaded", "failed"]
        ).select_related("curriculum_version__curriculum", "grade")
    elif tab == "adoption":
        context["curriculum_adoptions"] = CurriculumAdoption.objects.select_related(
            "school", "curriculum_version__curriculum"
        ).order_by("-adopted_at")[:100]
        context["calendar_adoptions"] = CalendarAdoption.objects.select_related(
            "school", "calendar"
        ).order_by("-adopted_at")[:100]
        context["school_total"] = School.objects.count()
    elif tab == "push":
        # Control Tower push: pick schools + published content and adopt on
        # their behalf. Shows exactly what will be pushed BEFORE it is saved.
        context["published_versions"] = CurriculumVersion.objects.filter(
            status="published"
        ).select_related("curriculum")
        context["published_calendars"] = AcademicCalendar.objects.filter(
            status="published"
        ).select_related("academic_year", "term")
        context["push_schools"] = School.objects.order_by("name")
        context["existing_curriculum_adoptions"] = {
            a.school_id: a for a in CurriculumAdoption.objects.select_related(
                "curriculum_version__curriculum"
            )
        }
        context["existing_calendar_adoptions"] = {
            a.school_id: a for a in CalendarAdoption.objects.select_related("calendar")
        }
    return render(request, "curriculum/control_centre.html", context)


@curriculum_control
def section_review(request, document_id):
    """Human-in-the-loop review: document sections side by side with their
    AI extraction status, with approve/edit/reject actions per section."""
    document = get_object_or_404(CurriculumDocument, pk=document_id)
    sections = document.sections.select_related("document").order_by("order")
    counts = {
        "pending": sections.filter(review_status="pending").count(),
        "approved": sections.filter(review_status="approved").count(),
        "rejected": sections.filter(review_status="rejected").count(),
    }
    return render(
        request, "curriculum/section_review.html",
        {"document": document, "sections": sections, "counts": counts},
    )


@curriculum_control
@require_POST
def section_review_action(request, section_id):
    """Approve / reject / requeue one extracted section."""
    section = get_object_or_404(CurriculumSection, pk=section_id)
    action = request.POST.get("action")
    if action in {"approve", "reject", "requeue"}:
        section.review_status = {
            "approve": "approved", "reject": "rejected", "requeue": "pending",
        }[action]
        section.reviewed_by = request.user if action != "requeue" else None
        section.reviewed_at = timezone.now() if action != "requeue" else None
        section.save(update_fields=["review_status", "reviewed_by", "reviewed_at"])
        messages.success(request, f"Section “{section.title[:60]}” {section.review_status}.")
    else:
        messages.error(request, "Unknown review action.")
    return redirect("module_curriculum:section_review", document_id=section.document_id)


@curriculum_control
@require_POST
def bulk_review_action(request, document_id):
    """Bulk approve/reject every pending section of a document."""
    document = get_object_or_404(CurriculumDocument, pk=document_id)
    action = request.POST.get("action")
    if action in {"approve", "reject"}:
        updated = document.sections.filter(review_status="pending").update(
            review_status={"approve": "approved", "reject": "rejected"}[action],
            reviewed_by=request.user,
            reviewed_at=timezone.now(),
        )
        messages.success(request, f"{updated} sections {action}d.")
    return redirect("module_curriculum:section_review", document_id=document.pk)


@curriculum_control
@require_POST
def upload_resource(request):
    form = ResourceForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "; ".join(
            f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()
        ))
        return redirect("module_curriculum:control_centre_tab", tab="resources")
    resource = form.save(commit=False)
    resource.uploaded_by = request.user
    resource.save()
    try:
        parse_resource_document(resource)
        messages.success(
            request,
            f"{resource.title} processed: {resource.page_count} pages and "
            f"{resource.chunks.count()} searchable chunks. Approve it to use in planning.",
        )
    except Exception as exc:
        messages.error(request, f"Resource uploaded but parsing failed: {exc}")
    return redirect("module_curriculum:control_centre_tab", tab="resources")


@curriculum_control
@require_POST
def resource_action(request, pk):
    """Approve / archive / reprocess a textbook or guide."""
    resource = get_object_or_404(Resource, pk=pk)
    user_school = getattr(request.user, "school", None)
    if (request.user.role not in CONTROL_ROLES and not request.user.is_superuser
            and resource.school_id != user_school.pk):
        messages.error(request, "That resource belongs to another school.")
        return redirect("module_curriculum:control_centre_tab", tab="resources")
    action = request.POST.get("action")
    if action == "approve":
        resource.is_approved = True
        resource.status = "ready"
        resource.save(update_fields=["is_approved", "status", "updated_at"])
        messages.success(request, f"{resource.title} approved for planning.")
    elif action == "archive":
        resource.is_approved = False
        resource.status = "archived"
        resource.save(update_fields=["is_approved", "status", "updated_at"])
        messages.success(request, f"{resource.title} archived.")
    elif action == "reprocess":
        try:
            parse_resource_document(resource)
            messages.success(request, f"{resource.title} reprocessed.")
        except Exception as exc:
            messages.error(request, f"Reprocessing failed: {exc}")
    return redirect("module_curriculum:control_centre_tab", tab="resources")


@curriculum_control
@require_POST
def reindex_content(request):
    """Embed approved content for semantic retrieval (idempotent).

    Control Tower only. Without a provider key this is an honest no-op that
    says why semantic retrieval is off, and a broken key never breaks the
    review queue — keyword retrieval keeps working either way.
    """
    indexed = retrieval.reindex()
    if indexed:
        messages.success(
            request,
            f"Indexed {indexed} approved item{'s' if indexed != 1 else ''} "
            "for semantic retrieval.",
        )
    elif not retrieval.index_status()["provider_enabled"]:
        messages.warning(
            request,
            "OPENAI_API_KEY is not configured, so semantic retrieval stays OFF. "
            "Keyword retrieval keeps working — add the key and re-run "
            "Re-index to enable hybrid search.",
        )
    else:
        messages.success(request, "Index is already up to date.")
    return redirect("module_curriculum:control_centre_tab", tab="review")


@curriculum_control
@require_POST
def version_action(request, pk):
    """Publish / archive a curriculum version."""
    version = get_object_or_404(CurriculumVersion, pk=pk)
    action = request.POST.get("action")
    if action == "publish":
        version.status = "published"
        version.published_at = timezone.now()
        version.save(update_fields=["status", "published_at"])
        messages.success(request, f"{version} published to schools.")
    elif action == "archive":
        version.status = "archived"
        version.save(update_fields=["status"])
        messages.success(request, f"{version} archived.")
    return redirect("module_curriculum:control_centre_tab", tab="library")


@curriculum_control
@require_POST
def calendar_action(request, pk):
    """Publish / archive an academic calendar (global or school-scoped)."""
    calendar = get_object_or_404(AcademicCalendar, pk=pk)
    action = request.POST.get("action")
    if action == "publish":
        calendar.status = "published"
        calendar.save(update_fields=["status"])
        if not calendar.weeks.exists():
            generate_calendar_weeks(calendar)
        messages.success(request, f"{calendar.title} published.")
    elif action == "archive":
        calendar.status = "archived"
        calendar.save(update_fields=["status"])
        messages.success(request, f"{calendar.title} archived.")
    return redirect("module_curriculum:control_centre_tab", tab="calendars")


@curriculum_manage
def adopt_content(request):
    """School Admin adoption: GET shows what is available, POST adopts the
    latest published curriculum version and/or calendar for the school.

    Control Tower can push the same official version/calendar to EVERY
    school in one action (`push_all=1`), which is how a platform-wide
    calendar built from the TERMS DATE table reaches every school."""
    school = _school(request)
    control = request.curriculum_permissions["control"]
    school_id = request.POST.get("school") or request.GET.get("school")
    if control and school_id and school_id != "all":
        school = get_object_or_404(School, pk=school_id)
    push_all = bool(control and request.POST.get("push_all") == "1")
    if school is None and not push_all:
        messages.error(request, "Your account is not linked to a school.")
        return redirect("module_curriculum:dashboard")

    if request.method == "POST":
        curriculum_id = request.POST.get("curriculum_version")
        calendar_id = request.POST.get("calendar")
        version = None
        calendar = None
        if curriculum_id:
            version = get_object_or_404(
                CurriculumVersion, pk=curriculum_id, status="published"
            )
        if calendar_id:
            calendar = get_object_or_404(
                AcademicCalendar, pk=calendar_id, status="published"
            )
        if version is None and calendar is None:
            messages.error(
                request,
                "Pick a curriculum version and/or an academic calendar to push.",
            )
            return redirect("module_curriculum:adopt_content")
        targets = list(School.objects.all()) if push_all else [school]
        for target in targets:
            if version is not None:
                CurriculumAdoption.objects.update_or_create(
                    school=target, defaults={"curriculum_version": version},
                )
            if calendar is not None:
                CalendarAdoption.objects.update_or_create(
                    school=target, defaults={"calendar": calendar},
                )
        pushed = " · ".join(
            str(item) for item in (version, calendar) if item is not None
        )
        if push_all:
            messages.success(
                request,
                f"Pushed {pushed} to all {len(targets)} schools.",
            )
        else:
            messages.success(
                request,
                f"{school.name} adopted {pushed}.",
            )
        return redirect("module_curriculum:adopt_content")

    return render(
        request, "curriculum/adopt_content.html",
        {
            "school": school,
            "current_curriculum": CurriculumAdoption.objects.filter(school=school).first(),
            "current_calendar": CalendarAdoption.objects.filter(school=school).first(),
            "published_versions": CurriculumVersion.objects.filter(
                status="published"
            ).select_related("curriculum"),
            "published_calendars": AcademicCalendar.objects.filter(
                status="published"
            ).select_related("academic_year", "term"),
        },
    )


@curriculum_gate
def weekly_planner(request):
    """Timetable-driven week view: the existing EduData Hub timetable decides
    which lessons exist; the planner joins each slot to curriculum content."""
    from results.models import TimeSlot, Timetable

    school = _school(request)
    week_id = request.GET.get("week")
    today = timezone.localdate()
    week = None
    if school is not None:
        adoption = CalendarAdoption.objects.filter(school=school).select_related("calendar").first()
        calendar = adoption.calendar if adoption else AcademicCalendar.objects.filter(
            school=school, status="published", start_date__lte=today, end_date__gte=today,
        ).first()
        if calendar:
            if week_id:
                week = calendar.weeks.filter(pk=week_id).first()
            if week is None:
                week = calendar.weeks.filter(
                    start_date__lte=today, end_date__gte=today
                ).first() or calendar.weeks.order_by("number").first()

    slots = timetables = []
    if school is not None:
        timetables = Timetable.objects.filter(school=school).select_related(
            "class_obj", "stream", "subject", "teacher", "timeslot"
        )
        if not request.curriculum_permissions["manage"]:
            timetables = timetables.filter(teacher__user=request.user)
        timetables = list(timetables)
        slots = sorted(
            TimeSlot.objects.filter(school=school),
            key=lambda slot: (slot.day, slot.start_time),
        )
        days = [choice[0] for choice in TimeSlot._meta.get_field("day").choices]
        lessons_by_slot = {}
        for timetable in timetables:
            lessons_by_slot.setdefault((timetable.timeslot_id), []).append(timetable)
        grid = []
        for slot in slots:
            entries = lessons_by_slot.get(slot.pk, [])
            grid.append({"slot": slot, "entries": entries})
    else:
        days, grid = [], []

    day_lessons = []
    if week:
        from django.db.models import Q
        for offset in range((week.end_date - week.start_date).days + 1):
            day = week.start_date + timezone.timedelta(days=offset)
            day_lessons.append({
                "date": day,
                "label": day.strftime("%A %d %b"),
            })

    context = {
        "week": week,
        "calendar": getattr(week, "calendar", None),
        "weeks": (
            week.calendar.weeks.all() if getattr(week, "calendar_id", None) else []
        ),
        "grid": grid,
        "days": days,
        "day_lessons": day_lessons,
        "can_manage": request.curriculum_permissions["manage"],
    }
    return render(request, "curriculum/weekly_planner.html", context)


def _int_param(value):
    """Integer query parameter, or ``None`` when absent/unusable."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


@curriculum_gate
def curriculum_search(request):
    """Approved-content search, routed through the shared retrieval layer.

    The same approval gating, tenant scoping and ranking that scheme/lesson
    generation use apply here, so search can never surface unreviewed AI
    output or another tenant's documents. The mode that actually produced
    the ranking is reported to the UI instead of being assumed.
    """
    query = (request.GET.get("q") or "").strip()
    raw_grade = (request.GET.get("grade") or "").strip()
    raw_type = (request.GET.get("type") or "").strip()
    raw_document = (request.GET.get("document") or "").strip()

    grade_id = _int_param(raw_grade)
    document_id = _int_param(raw_document)
    # A supplied-but-unusable filter narrows to nothing rather than silently
    # widening the results; unknown numeric ids behave the same way inside
    # the query. Unknown content types are ignored (they filter nothing).
    unusable = bool(
        (raw_grade and grade_id is None) or (raw_document and document_id is None)
    )
    section_type = raw_type if raw_type in _SECTION_TYPES else ""

    is_control = request.curriculum_permissions["control"]
    school = None if is_control else _school(request)
    scoped = not is_control

    # Filter dropdowns are scoped exactly like the results they produce.
    documents_qs = CurriculumDocument.objects.filter(status="ready")
    if scoped:
        documents_qs = documents_qs.filter(Q(school=school) | Q(school__isnull=True))
    filter_documents = documents_qs.select_related("grade").order_by("title")
    filter_grades = Grade.objects.filter(pk__in=documents_qs.values("grade_id")) \
        .exclude(pk=None).order_by("name")

    active_filters = bool(raw_grade or raw_type or raw_document)
    active = bool(query or active_filters)

    section_results = []
    resource_results = []
    mode = retrieval.index_status()["mode"]
    if active and not unusable:
        section_hit = retrieval.search_sections(
            query, school=school, scoped=scoped, grade=grade_id,
            section_types=[section_type] if section_type else None,
            document=document_id,
        )
        section_results = list(section_hit)
        mode = section_hit.mode
        # Approved resources form a separate library with no curriculum-
        # document link, so they browse by query/grade only.
        if query or grade_id is not None:
            resource_hit = retrieval.search_resources(query, grade=grade_id)
            resource_results = list(resource_hit)
            if resource_hit.mode == retrieval.MODE_HYBRID:
                mode = retrieval.MODE_HYBRID

    return render(
        request,
        "curriculum/search.html",
        {
            "query": query,
            "section_results": section_results,
            "resource_results": resource_results,
            "retrieval_mode": mode,
            "retrieval_mode_label": retrieval.describe_mode(mode),
            "section_types": CurriculumSection.SECTION_TYPES,
            "filter_grades": filter_grades,
            "filter_documents": filter_documents,
            "filter_grade_id": raw_grade,
            "filter_type": raw_type,
            "filter_document_id": raw_document,
            "active_filters": active_filters,
        },
    )


def _non_negative_int(raw, label):
    """Optional non-negative whole number → ``(value, error_message)``.

    Empty input yields ``(None, None)`` (leave the stored value alone);
    anything malformed yields a message and no value so a bad payload can
    never be written or blow up the save.
    """
    raw = (raw or "").strip()
    if not raw:
        return None, None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None, f"{label} must be a whole number — nothing was saved."
    if value < 0:
        return None, f"{label} cannot be negative — nothing was saved."
    return value, None




@curriculum_gate
@require_POST
def regenerate_entry(request, entry_pk):
    """Regenerate a single scheme row from approved curriculum content."""
    # SchemeEntry has no school column; scope through the parent scheme.
    entries = SchemeEntry.objects.select_related("scheme", "scheme__school")
    if request.curriculum_permissions["control"]:
        entry = get_object_or_404(entries, pk=entry_pk)
    else:
        entry = get_object_or_404(
            _scoped(SchemeOfWork.objects.all(), request).select_related("school"),
            entries__pk=entry_pk,
        ).entries.get(pk=entry_pk)
    if not _can_write(request, entry.scheme.school_id):
        messages.error(
            request,
            "Platform-wide scheme rows are read-only for schools — Control "
            "Tower manages that content.",
        )
        return redirect("module_curriculum:scheme_detail", pk=entry.scheme_id)
    try:
        regenerate_scheme_entry(entry, user=request.user)
        messages.success(request, f"Entry {entry.sequence} regenerated from approved curriculum.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("module_curriculum:scheme_detail", pk=entry.scheme_id)


# =========================================================
# MANUAL "TERMS DATE" CALENDAR (table entry from Control Tower)
# =========================================================

def _draft_scope(request):
    """Control Tower sees every terms-date table; school users only theirs."""
    drafts = CalendarDraft.objects.all()
    if request.curriculum_permissions["control"]:
        return drafts
    return drafts.filter(school=request.user.school)


def _draft_url(draft):
    return f"{reverse('module_curriculum:manual_calendar')}?draft={draft.pk}"


def _save_draft_rows(draft, request):
    """Persist the posted TERMS DATE table (labels, kinds, dates, order).

    Rows are validated first so a bad date never half-saves the table.
    """
    from datetime import date

    labels = request.POST.getlist("label")
    kinds = request.POST.getlist("kind")
    openings = request.POST.getlist("opening")
    closings = request.POST.getlist("closing")
    row_ids = request.POST.getlist("row_id")
    raw_delete = request.POST.get("delete_row")
    delete_index = int(raw_delete) if raw_delete and raw_delete.isdigit() else None

    def parse_date(raw):
        raw = (raw or "").strip()
        return date.fromisoformat(raw) if raw else None

    existing = {}
    for row in draft.rows.all():
        existing[row.pk] = row

    plan = []
    for index in range(len(labels)):
        label = (labels[index] if index < len(labels) else "").strip()
        if not label:
            continue
        kind = kinds[index] if index < len(kinds) else ""
        if kind not in dict(CalendarDraftRow.KIND_CHOICES):
            kind = detect_draft_kind(label)
        if kind is None:
            raise ValueError(
                f"'{label}' is not a recognised row type — pick Term, Half "
                "term, Holiday or Exams."
            )
        opening = parse_date(openings[index] if index < len(openings) else "")
        closing = parse_date(closings[index] if index < len(closings) else "")
        if opening and closing and closing < opening:
            raise ValueError(
                f"{label}: the closing date cannot be before the opening date."
            )
        row_id = (row_ids[index].strip() if index < len(row_ids) else "")
        plan.append((index, row_id, label, kind, opening, closing))

    with transaction.atomic():
        if delete_index is not None:
            for index, row_id, *_ in plan:
                if index == delete_index and row_id and int(row_id) in existing:
                    existing[int(row_id)].delete()
            plan = [item for item in plan if item[0] != delete_index]
        order = 0
        for _index, row_id, label, kind, opening, closing in plan:
            row = existing.get(int(row_id)) if row_id.isdigit() else None
            if row is None:
                row = CalendarDraftRow(draft=draft, label=label)
            row.label = label
            row.kind = kind
            row.opening = opening
            row.closing = closing
            row.order = order
            order += 1
            row.save()

    year_raw = request.POST.get("year", "").strip()
    if year_raw.isdigit():
        draft.year = int(year_raw)
    if "title" in request.POST:
        draft.title = request.POST.get("title", "").strip()[:120]
    draft.save()


@curriculum_manage
def manual_calendar(request):
    """The TERMS DATE table: enter dates manually instead of uploading a
    calendar PDF, build academic weeks, amend, and export Word/PDF."""
    drafts = _draft_scope(request)
    if request.method == "POST":
        action = request.POST.get("action", "save")
        draft_pk = request.POST.get("draft")

        if action == "create":
            try:
                year = int(request.POST.get("year") or timezone.localdate().year)
            except ValueError:
                year = timezone.localdate().year
            school = (
                None if request.curriculum_permissions["control"]
                else request.user.school
            )
            draft = CalendarDraft.objects.create(
                school=school, year=year, created_by=request.user
            )
            seed = (
                ("Term I", "term"), ("Half term", "half_term"),
                ("April Holiday", "holiday"), ("Term II", "term"),
                ("Half term", "half_term"), ("August Holiday", "holiday"),
                ("Term III", "term"), ("KPLEA", "exam"), ("KILEA", "exam"),
                ("KJSEA & KPLEA", "exam"), ("KCSE", "exam"),
                ("December Holiday", "holiday"),
            )
            for order, (label, kind) in enumerate(seed):
                CalendarDraftRow.objects.create(
                    draft=draft, order=order, label=label, kind=kind
                )
            messages.success(
                request,
                f"{draft.display_title} created — enter the dates, then "
                "Save & build.",
            )
            return redirect(_draft_url(draft))

        draft = get_object_or_404(drafts, pk=draft_pk) if draft_pk else None
        if draft is None:
            messages.error(request, "Open or create a terms-date table first.")
            return redirect("module_curriculum:manual_calendar")

        try:
            _save_draft_rows(draft, request)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(_draft_url(draft))

        if action == "build":
            try:
                calendars, unmatched = build_draft_calendar(draft)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect(_draft_url(draft))
            calendar = calendars[0] if calendars else None
            messages.success(
                request,
                f"{calendar.title if calendar else 'Calendar'} built from these "
                f"term dates: {calendar.weeks.count() if calendar else 0} academic "
                "weeks, published for every school — schemes are ready to generate.",
            )
            if unmatched:
                messages.warning(
                    request,
                    "These rows fall outside the terms, so no weeks were marked: "
                    + ", ".join(unmatched),
                )
        else:
            messages.success(request, "Terms date table saved.")
        return redirect(_draft_url(draft))

    draft = None
    raw_draft = request.GET.get("draft", "")
    if raw_draft.isdigit():
        draft = get_object_or_404(drafts, pk=raw_draft)
    elif drafts.exists():
        draft = drafts.first()
    rows = list(draft.rows.all()) if draft else []
    built_calendars = []
    if draft:
        built_calendars = AcademicCalendar.objects.filter(
            draft_rows__draft=draft
        ).distinct().annotate(week_count=Count("weeks"))
    return render(
        request,
        "curriculum/manual_calendar.html",
        {
            "drafts": drafts,
            "draft": draft,
            "rows": rows,
            "table_rows": [
                {
                    "row": row,
                    "opening_long": format_date_long(row.opening),
                    "closing_long": format_date_long(row.closing),
                    "duration": row.duration,
                }
                for row in rows
            ],
            "kind_choices": CalendarDraftRow.KIND_CHOICES,
            "built_calendars": built_calendars,
            "default_year": draft.year if draft else timezone.localdate().year,
        },
    )


@curriculum_manage
def manual_calendar_pdf(request, draft_pk):
    draft = get_object_or_404(_draft_scope(request), pk=draft_pk)
    return FileResponse(
        render_pdf(
            "curriculum/calendar_manual_pdf.html",
            {
                "draft": draft,
                "table_rows": [
                    {
                        "row": row,
                        "opening_long": format_date_long(row.opening),
                        "closing_long": format_date_long(row.closing),
                        "duration": row.duration,
                    }
                    for row in draft.rows.all()
                ],
            },
        ),
        as_attachment=True,
        filename=f"terms-date-{draft.year}.pdf",
    )


@curriculum_manage
def manual_calendar_docx(request, draft_pk):
    draft = get_object_or_404(_draft_scope(request), pk=draft_pk)
    return FileResponse(
        calendar_docx(draft),
        as_attachment=True,
        filename=f"terms-date-{draft.year}.docx",
    )
