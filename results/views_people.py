"""Fixed, tenant-safe views for teacher profiles and permissions.

``results/views.py`` is a large legacy module (12k+ lines).  Two views in it
needed corrections that were easier to house in a dedicated file:

* ``update_teacher_permissions`` – crashed on every save because it read
  ``teacher.name`` (the model field is ``full_name``) and blew up when a
  teacher has no linked portal user.
* ``teacher_detail`` – fetched with a bare ``.get()`` (500 on bad ids) and
  had no school scoping, so one tenant could open another tenant's teacher
  by guessing an id.

Both are wired to the **same URL names** in ``results/urls.py``
(``teacher_detail``, ``update_teacher_permissions``), so every existing
template link and ``{% url %}`` reference keeps working unchanged.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from .models import LearningMaterial, Result, Teacher
from .task_presets import matched_task_labels, module_access_summary
from .views import get_school


@login_required
def update_teacher_permissions(request, teacher_id):
    """Toggle staff access for a teacher's linked portal account."""
    school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to your account.")
        return redirect("/teachers-and-staff/")

    teacher = get_object_or_404(Teacher, pk=teacher_id, school=school)

    if request.method == "POST":
        if teacher.user is None:
            messages.error(
                request,
                f"{teacher.full_name or 'This teacher'} has no portal login yet — "
                "permissions cannot be changed.",
            )
        else:
            teacher.user.is_staff = request.POST.get("is_staff") == "on"
            teacher.user.save()
            messages.success(
                request,
                f"Permissions updated for "
                f"{teacher.full_name or teacher.user.username}.",
            )
        return redirect("/teachers-and-staff/?tab=teachers")

    return render(request, "results/update_teacher_permissions.html", {
        "teacher": teacher,
    })


@login_required
def teacher_detail(request, teacher_id):
    """Read-only teacher profile for school admins (tenant-scoped)."""
    user = request.user
    is_ceo = str(getattr(user, "role", "")).lower() == "ceo" or user.is_superuser

    if is_ceo:
        teacher = get_object_or_404(Teacher, pk=teacher_id)
    else:
        school = get_school(user)
        if school is None:
            messages.error(request, "No school is linked to your account.")
            return redirect("/teachers-and-staff/")
        teacher = get_object_or_404(Teacher, pk=teacher_id, school=school)

    # Same data set the legacy view exposed so teacher_detail.html renders
    # with an unchanged context contract. Result's uploader field is
    # ``submitted_by`` (LearningMaterial's is ``uploaded_by``); both match
    # through the teacher's account email and are scoped to the teacher's
    # school so a school admin only ever sees their own tenant's rows.
    results = Result.objects.none()
    materials = LearningMaterial.objects.none()
    if teacher.email:
        results = (
            Result.objects.filter(
                school=teacher.school, submitted_by__email=teacher.email
            )
            .select_related("student", "subject", "exam")
        )
        materials = LearningMaterial.objects.filter(
            school=teacher.school, uploaded_by__email=teacher.email
        )

    permission = getattr(teacher, "teacherpermission", None)

    # Payroll number, national ID and the document files live on the staff
    # record that every teacher is synced into. HR & Payroll is the only
    # place that writes the payroll number; this page only reads it back.
    staff = getattr(teacher, "staff_record", None)
    login_username = ""
    if teacher.user_id and teacher.user:
        login_username = teacher.user.username
    elif staff is not None and staff.user_id and staff.user:
        login_username = staff.user.username

    context = {
        "teacher": teacher,
        "school": teacher.school,
        "results": results,
        "materials": materials,
        "total_results": results.count(),
        "total_materials": materials.count(),
        "subjects": teacher.subjects.all(),
        "module_access": module_access_summary(permission),
        "task_labels": matched_task_labels(permission),
        "staff_record": staff,
        "department": staff.department if staff else None,
        "additional_roles": staff.additional_role_labels if staff else [],
        "payroll_number": staff.payroll_number if staff else "",
        "national_id": staff.national_id if staff else "",
        "phone": staff.phone if staff else "",
        "login_username": login_username,
        "police_clearance": staff.police_clearance if staff else None,
        "national_id_file": staff.national_id_file if staff else None,
        "classes_led": teacher.classes.all(),
    }
    return render(request, "results/teacher_detail.html", context)
