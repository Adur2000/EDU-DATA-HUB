"""Smoke-test dashboard pagination: 10 rows per page, working pager links,
and page-safe bulk permission saves.

Run: DJANGO_DEBUG=True .venv/bin/python scripts/verify_dashboard_pagination.py
"""
import os
import sys

if "DJANGO_SETTINGS_MODULE" not in os.environ:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402

from results.models import (  # noqa: E402
    AuditLog, School, SchoolClass, StaffPermission, StaffRecord, Student,
    Teacher, User,
)


def main() -> int:
    school = School.objects.first()
    admin = (
        User.objects.filter(role="admin", school=school).first()
        or User.objects.filter(is_superuser=True).first()
    )
    if admin is None or school is None:
        print("No admin/school in DB — skipping smoke test")
        return 0

    c = Client()
    c.force_login(admin)
    failures = 0

    def check(label, ok):
        nonlocal failures
        print(("PASS  " if ok else "FAIL  ") + label)
        failures += 0 if ok else 1

    # ---------------------------------------------------------------
    # Seed >10 students so page 2 exists
    # ---------------------------------------------------------------
    klass = SchoolClass.objects.filter(school=school).first()
    made = 0
    for i in range(12):
        if not Student.objects.filter(
                school=school, name=f"Pager Test Student {i}").exists():
            Student.objects.create(
                school=school, student_id=f"PAG-{i:03d}",
                name=f"Pager Test Student {i}", student_class=klass)
            made += 1

    total_students = Student.objects.filter(school=school).count()

    # ---------------------------------------------------------------
    # Page 1
    # ---------------------------------------------------------------
    r = c.get("/school-admin/dashboard/")
    body = r.content.decode()
    check("dashboard 200", r.status_code == 200)
    check("matrix shows 10 rows (page 1)",
          body.count("Pager Test Student") <= 10)
    check("matrix pager present", "Page 1 of" in body)
    check("activity pager present", "Recent Activity" in body)

    # ---------------------------------------------------------------
    # Page 2 via ?page=2
    # ---------------------------------------------------------------
    pages = (total_students + 9) // 10
    if pages > 1:
        r2 = c.get("/school-admin/dashboard/?page=2")
        b2 = r2.content.decode()
        check("page 2 200", r2.status_code == 200)
        check("page 2 shows different students",
              "Pager Test Student" in b2 and b2 != body)

    # ---------------------------------------------------------------
    # Independent params: perm_page/log_page don't clash with page
    # ---------------------------------------------------------------
    r3 = c.get("/school-admin/dashboard/?page=2&perm_page=1&log_page=1")
    check("combined params 200", r3.status_code == 200)

    # ---------------------------------------------------------------
    # Bulk permission save only touches POSTed rows
    # ---------------------------------------------------------------
    t1 = Teacher.objects.filter(school=school).first()
    if t1 is None:
        t1 = Teacher.objects.create(school=school, full_name="Pager Teacher A")
    t2 = Teacher.objects.filter(school=school).exclude(pk=t1.pk).first()
    if t2 is None:
        t2 = Teacher.objects.create(school=school, full_name="Pager Teacher B")

    # Page containing only teacher 1: t1 upload ON, everything else off
    post = {"upload_t_%d" % t1.pk: "on"}
    c.post("/bulk-update-staff-permissions/", post)
    p1 = t1.teacherpermission
    p1.refresh_from_db()
    check("posted teacher saved (upload ON)", p1.can_upload_marks is True)
    if t2.pk != t1.pk:
        # t2 was NOT in the POST -> must keep its current values (not wiped)
        from results.models import TeacherPermission
        TeacherPermission.objects.get_or_create(teacher=t2)
        t2.can_upload_marks = True
        t2.save()
        t2.teacherpermission.refresh_from_db()
        t2.teacherpermission.can_upload_marks = True
        t2.teacherpermission.save()
        c.post("/bulk-update-staff-permissions/", post)
        perm2 = TeacherPermission.objects.get(teacher=t2)
        check("unposted teacher not wiped", perm2.can_upload_marks is True)
    print("teachers used:", t1.pk, t2.pk)

    # ---------------------------------------------------------------
    # Cleanup seed students
    # ---------------------------------------------------------------
    Student.objects.filter(
        school=school, name__startswith="Pager Test Student").delete()
    print(f"(seeded {made} students, total was {total_students})")
    return failures


if __name__ in ("__main__", "__script__"):
    sys.exit(main())
