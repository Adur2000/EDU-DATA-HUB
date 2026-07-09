# results/views/tuition_views.py

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden

from results.models import TuitionProgram, TuitionEnrollment
from results.utils import get_school


@login_required
def tuition_dashboard(request):

    user = request.user

    # Access Control
    if user.is_superuser:
        pass

    elif hasattr(user, "role") and user.role in ["admin", "teacher"]:
        pass

    else:
        return HttpResponseForbidden(
            "You do not have permission to access Tuition."
        )

    school = get_school(user)

    total_programs = TuitionProgram.objects.filter(
        school=school
    ).count()

    total_students = TuitionEnrollment.objects.filter(
        program__school=school
    ).count()

    context = {
        "total_programs": total_programs,
        "total_students": total_students,
    }

    return render(
        request,
        "results/tuition/dashboard.html",
        context
    )


from django.shortcuts import render, get_object_or_404
from .models import (
    TuitionTeacher,
    TuitionAssignment,
    School,
    TuitionProgram
)

def teacher_tuition_dashboard(request):

    teacher = get_object_or_404(
        TuitionTeacher,
        user=request.user
    )

    # GET FILTER VALUES
    school = request.GET.get("school")
    programme = request.GET.get("programme")
    session = request.GET.get("session")
    department = request.GET.get("department")
    option = request.GET.get("option")
    semester = request.GET.get("semester")

    assignments = TuitionAssignment.objects.filter(
        teacher=teacher
    )

    # APPLY FILTERS
    if school:
        assignments = assignments.filter(school=school)

    if programme:
        assignments = assignments.filter(programme=programme)

    if session:
        assignments = assignments.filter(session=session)

    if department:
        assignments = assignments.filter(department=department)

    if option:
        assignments = assignments.filter(option=option)

    if semester:
        assignments = assignments.filter(semester=semester)

    context = {
        "assignments": assignments,
        "teacher": teacher,

        # dropdown data
        "schools": TuitionAssignment.objects.values_list("school", flat=True).distinct(),
        "programmes": TuitionAssignment.objects.values_list("programme", flat=True).distinct(),
        "sessions": TuitionAssignment.objects.values_list("session", flat=True).distinct(),
        "departments": TuitionAssignment.objects.values_list("department", flat=True).distinct(),
        "options": TuitionAssignment.objects.values_list("option", flat=True).distinct(),
        "semesters": TuitionAssignment.objects.values_list("semester", flat=True).distinct(),
    }

    return render(request, "results/tuitions/teacher_dashboard.html", context)

from django.shortcuts import render, redirect
from .forms import TuitionAssignmentForm

def add_tuition_assignment(request):

    form = TuitionAssignmentForm(request.POST or None)

    if request.method == "POST":
        if form.is_valid():
            form.save()
            return redirect("tuition_dashboard")

    return render(request, "results/tuition/add_assignment.html", {
        "form": form
    })

