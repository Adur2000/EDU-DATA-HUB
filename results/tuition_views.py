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