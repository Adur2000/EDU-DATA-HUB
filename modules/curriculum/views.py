from django.contrib import messages
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.db import transaction
from django.views.decorators.http import require_POST

from results.models import School

from .analytics import (
    control_tower_dashboard_data, school_dashboard_data, teacher_dashboard_data,
)
from .forms import AcademicCalendarForm, CurriculumDocumentForm, LessonPlanForm, SchemeForm
from .models import AcademicCalendar, CurriculumDocument, LessonPlan, SchemeOfWork
from .permissions import CONTROL_ROLES, curriculum_required
from .services import (
    generate_calendar_weeks, generate_scheme_entries, parse_curriculum_document,
    populate_lesson_plan, render_pdf, scheme_docx,
)


curriculum_gate = curriculum_required()
curriculum_manage = curriculum_required(manage=True)
curriculum_control = curriculum_required(control=True)


def _school(request):
    return getattr(request.user, "school", None)


def _scoped(queryset, request):
    if request.user.is_superuser or request.user.role in CONTROL_ROLES:
        return queryset
    school = _school(request)
    queryset = queryset.filter(school=school)
    permissions = getattr(request, "curriculum_permissions", {})
    if not permissions.get("manage") and hasattr(queryset.model, "teacher"):
        queryset = queryset.filter(teacher=request.user)
    return queryset


@curriculum_gate
def dashboard(request):
    documents = CurriculumDocument.objects.select_related(
        "curriculum_version__curriculum", "grade", "learning_area"
    )[:12]
    calendars = _scoped(AcademicCalendar.objects.all(), request)[:12]
    schemes = _scoped(
        SchemeOfWork.objects.select_related("school", "subject", "grade", "term"), request
    )[:12]
    lessons = _scoped(
        LessonPlan.objects.select_related("school", "subject", "school_class"), request
    )[:12]
    context = {
        "documents": documents,
        "calendars": calendars,
        "schemes": schemes,
        "lessons": lessons,
        "document_form": CurriculumDocumentForm(),
        "calendar_form": AcademicCalendarForm(user=request.user),
        "scheme_form": SchemeForm(user=request.user),
        "lesson_form": LessonPlanForm(
            school=_school(request), user=request.user,
            can_manage=request.curriculum_permissions["manage"],
        ),
        "can_manage": request.curriculum_permissions["manage"],
        "analytics_url": (
            "module_curriculum:control_dashboard"
            if request.curriculum_permissions["control"]
            else "module_curriculum:school_dashboard"
            if request.curriculum_permissions["manage"]
            else "module_curriculum:teacher_dashboard"
        ),
        "counts": {
            "documents": CurriculumDocument.objects.filter(status="ready").count(),
            "weeks": sum(calendar.weeks.count() for calendar in calendars),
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
        messages.success(
            request,
            f"{document.title} processed: {document.page_count} pages and "
            f"{document.sections.count()} searchable sections.",
        )
    except Exception as exc:
        messages.error(request, f"Document uploaded but parsing failed: {exc}")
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
    calendar.save()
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
    return render(request, "curriculum/scheme_detail.html", {"scheme": scheme})


@curriculum_gate
@require_POST
def update_scheme_status(request, pk):
    scheme = get_object_or_404(_scoped(SchemeOfWork.objects.all(), request), pk=pk)
    status = request.POST.get("status")
    if _transition_status(
        scheme, status, request.user, request.curriculum_permissions["manage"],
        request.POST.get("rejection_reason", ""),
    ):
        messages.success(request, f"Scheme status changed to {scheme.get_status_display()}.")
    else:
        messages.error(request, "That status change is not allowed.")
    return redirect("module_curriculum:scheme_detail", pk=pk)


@curriculum_gate
def export_scheme_docx(request, pk):
    scheme = get_object_or_404(_scoped(SchemeOfWork.objects.all(), request), pk=pk)
    return FileResponse(
        scheme_docx(scheme), as_attachment=True,
        filename=f"scheme-{scheme.pk}.docx",
    )


@curriculum_gate
def export_scheme_pdf(request, pk):
    scheme = get_object_or_404(_scoped(SchemeOfWork.objects.all(), request), pk=pk)
    return FileResponse(
        render_pdf("curriculum/scheme_pdf.html", {"scheme": scheme}),
        as_attachment=True, filename=f"scheme-{scheme.pk}.pdf",
    )


@curriculum_gate
def lesson_detail(request, pk):
    lesson = get_object_or_404(_scoped(LessonPlan.objects.all(), request), pk=pk)
    return render(request, "curriculum/lesson_detail.html", {"lesson": lesson})


@curriculum_gate
@require_POST
def update_lesson_status(request, pk):
    lesson = get_object_or_404(_scoped(LessonPlan.objects.all(), request), pk=pk)
    status = request.POST.get("status")
    if _transition_status(
        lesson, status, request.user, request.curriculum_permissions["manage"],
        request.POST.get("rejection_reason", ""),
    ):
        messages.success(request, f"Lesson status changed to {lesson.get_status_display()}.")
    else:
        messages.error(request, "That status change is not allowed.")
    return redirect("module_curriculum:lesson_detail", pk=pk)


def _transition_status(record, target, actor, can_manage, rejection_reason):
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
        if not (owner_submit or manager_review) or (
            target == "rejected" and not rejection_reason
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
