from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from results.decorators import subscription_required
from results.models import School

from .forms import AcademicCalendarForm, CurriculumDocumentForm, LessonPlanForm, SchemeForm
from .models import AcademicCalendar, CurriculumDocument, LessonPlan, SchemeOfWork
from .services import (
    generate_calendar_weeks, generate_scheme_entries, parse_curriculum_document,
    populate_lesson_plan, render_pdf, scheme_docx,
)


def curriculum_gate(view_func):
    @login_required
    @subscription_required
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        if request.user.is_superuser or request.user.role in {"ceo", "super_admin", "admin", "teacher"}:
            return view_func(request, *args, **kwargs)
        messages.error(request, "You do not have permission to access Curriculum Intelligence.")
        return redirect("dashboard")
    return wrapped


def _school(request):
    return getattr(request.user, "school", None)


def _scoped(queryset, request):
    school = _school(request)
    return queryset if request.user.is_superuser else queryset.filter(school=school)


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
        "lesson_form": LessonPlanForm(school=_school(request)),
        "counts": {
            "documents": CurriculumDocument.objects.filter(status="ready").count(),
            "weeks": sum(calendar.weeks.count() for calendar in calendars),
            "schemes": _scoped(SchemeOfWork.objects.all(), request).count(),
            "lessons": _scoped(LessonPlan.objects.all(), request).count(),
        },
    }
    return render(request, "curriculum/dashboard.html", context)


@curriculum_gate
@require_POST
def upload_document(request):
    if not request.user.is_superuser and request.user.role not in {"ceo", "super_admin"}:
        messages.error(request, "Only Control Tower administrators can upload official curriculum documents.")
        return redirect("module_curriculum:dashboard")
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


@curriculum_gate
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
    if not request.user.is_superuser:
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
    if not request.user.is_superuser:
        scheme.school = request.user.school
    scheme.save()
    try:
        count = generate_scheme_entries(scheme)
        messages.success(request, f"Generated {count} grounded weekly scheme entries.")
    except ValueError as exc:
        scheme.delete()
        messages.error(request, str(exc))
    return redirect("module_curriculum:dashboard")


@curriculum_gate
@require_POST
def create_lesson(request):
    school = _school(request)
    if request.user.is_superuser:
        school = get_object_or_404(School, pk=request.POST.get("school"))
    form = LessonPlanForm(request.POST, school=school)
    if not form.is_valid():
        messages.error(request, "; ".join(
            f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()
        ))
        return redirect("module_curriculum:dashboard")
    lesson = form.save(commit=False)
    lesson.school = school
    lesson.teacher = request.user
    lesson.save()
    populate_lesson_plan(lesson)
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
    allowed = {"submitted"} if request.user.role == "teacher" else {"draft", "submitted", "approved", "rejected"}
    if request.user.is_superuser:
        allowed = {"draft", "submitted", "approved", "rejected"}
    if status in allowed:
        scheme.status = status
        scheme.save(update_fields=["status", "updated_at"])
        messages.success(request, f"Scheme status changed to {scheme.get_status_display()}.")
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
