"""Live verification: Teachers & Staff two-tab workspace + teacher edit flow.

Covers the regression where POSTing /school-admin/teachers/<id>/edit/ crashed
with AttributeError: 'Teacher' object has no attribute 'name'.

Run with:  .venv/bin/python scripts/verify_teachers_staff.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from results.models import School, Teacher, User  # noqa: E402

failures = []


def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


school = School.objects.first()
admin = User.objects.filter(role="admin", school=school).first() or User.objects.filter(
    is_superuser=True
).first()
check("admin user available", admin is not None)

c = Client()
c.force_login(admin)

# 1. Teachers & Staff page: all three tabs render
for tab in ("staff", "teachers", "non_teaching"):
    r = c.get(reverse("teachers_and_staff") + f"?tab={tab}")
    check(f"teachers_and_staff tab={tab} renders 200", r.status_code == 200)

# 2. Edit an existing teacher (or create a scratch one)
teacher = Teacher.objects.filter(school=school).order_by("pk").first()
if teacher is None:
    # Reclaim a scratch teacher left over by a previous run (possibly with a
    # blank school from before the tenant fix) and scope it to this school.
    teacher = Teacher.objects.filter(email="verify.temp@x.test").first()
    if teacher is None:
        teacher = Teacher.objects.create(
            school=school, full_name="Verify Temp", email="verify.temp@x.test"
        )
    else:
        teacher.school = school
        teacher.full_name = "Verify Temp"
        teacher.save()
if teacher is None:
    teacher = Teacher.objects.create(
        school=school, full_name="Verify Temp", email="verify.temp@x.test"
    )

url = reverse("edit_teacher", args=[teacher.pk])
r = c.get(url)
check("GET edit_teacher renders 200", r.status_code == 200)

# 3. POST the edit — the flow that previously raised AttributeError
subjects = list(teacher.subjects.values_list("pk", flat=True))
edit_email = teacher.email or f"verify-edit-{teacher.pk}@x.test"
r = c.post(
    url,
    {
        "full_name": "Nancy Verify",
        "email": edit_email,
        "class": "",
        "subjects": subjects,
    },
)
check(
    "POST edit_teacher redirects (was AttributeError: no attribute 'name')",
    r.status_code == 302,
)
teacher.refresh_from_db()
check("teacher full_name updated", teacher.full_name == "Nancy Verify")

# 4. POST with a real class selected — exercises the class_id branch.
# Pick a class from the SAME school as the teacher under test; a same-school
# class must get assigned, and cross-school ids must be ignored (tenant guard).
from results.models import SchoolClass  # noqa: E402

school_class = (
    SchoolClass.objects.filter(school=school).exclude(teacher=teacher)
    .order_by("pk").first()
)
if school_class is not None:
    r = c.post(
        url,
        {
            "full_name": "Nancy Verify",
            "email": edit_email,
            "class": str(school_class.pk),
            "subjects": subjects,
        },
    )
    check("POST edit_teacher with class redirects", r.status_code == 302)
    school_class.refresh_from_db()
    check("class assignment saved (SchoolClass.teacher)", school_class.teacher_id == teacher.pk)
else:
    print("skip class-assignment check (no SchoolClass rows)")

# 5. Tenant guard: a teacher from another school must 404, not edit.
other_school = School.objects.exclude(pk=school.pk).first()
if other_school is not None:
    other_teacher = Teacher.objects.filter(school=other_school).order_by("pk").first()
    if other_teacher is not None:
        cc = Client()
        cc.force_login(admin)
        r = cc.get(reverse("edit_teacher", args=[other_teacher.pk]))
        check("cross-school edit_teacher is blocked (404)", r.status_code == 404)
    else:
        print("skip tenant guard check (no teacher in another school)")
else:
    print("skip tenant guard check (only one school)")

# 6. Teacher detail page — the flow that previously raised
# FieldError: Cannot resolve keyword 'uploaded_by' into field.
from results.models import LearningMaterial, Result  # noqa: E402

detail_url = reverse("teacher_detail", args=[teacher.pk])
r = c.get(detail_url)
check("GET teacher_detail renders 200 (was FieldError: 'uploaded_by')", r.status_code == 200)

# A teacher with NO email must also render (guard branch, empty querysets).
no_email_teacher = Teacher.objects.filter(school=school, email="").first()
if no_email_teacher is not None:
    r = c.get(reverse("teacher_detail", args=[no_email_teacher.pk]))
    check("GET teacher_detail without email renders 200", r.status_code == 200)
else:
    print("skip no-email teacher_detail check (no blank-email teacher)")

# If seed data links results to the teacher's email via submitted_by,
# the counts must reflect it (uploader field is submitted_by, not uploaded_by).
matching_results = Result.objects.filter(
    school=teacher.school, submitted_by__email=teacher.email or "__none__"
).count()
matching_materials = LearningMaterial.objects.filter(
    school=teacher.school, uploaded_by__email=teacher.email or "__none__"
).count()
if matching_results or matching_materials:
    ctx = r.context
    check("teacher_detail counts match submitted_by/uploaded_by rows",
          ctx is not None and ctx["total_results"] == matching_results
          and ctx["total_materials"] == matching_materials)
else:
    print("skip linked-rows count check (no matching result/material rows)")

# Cross-school teacher detail must 404 like edit does.
if other_school is not None:
    other_teacher = Teacher.objects.filter(school=other_school).order_by("pk").first()
    if other_teacher is not None:
        r = c.get(reverse("teacher_detail", args=[other_teacher.pk]))
        check("cross-school teacher_detail is blocked (404)", r.status_code == 404)

print("\nRESULT:", "ALL OK" if not failures else f"{len(failures)} FAILURES")
sys.exit(1 if failures else 0)
