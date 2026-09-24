"""Smoke-test: render every changed page for the right role, fail on HTTP != 200.

Run: .venv/bin/python results/scripts/smoke_test_pages.py
"""
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, PROJECT_ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402
from results.models import Student, User  # noqa: E402

results = []


def check(label, fn):
    try:
        r = fn()
        ok = r.status_code == 200
        results.append((ok, label, "HTTP %s" % r.status_code))
    except Exception as e:  # noqa: BLE001
        results.append((False, label, "%s: %s" % (type(e).__name__, e)))


def pick(role):
    return User.objects.filter(role=role).order_by("id").first()


admin_u = User.objects.filter(is_superuser=True).first() or pick("admin") or pick("super_admin")
teacher_u = pick("teacher")
parent_u = pick("parent")
student_u = pick("student")

if admin_u:
    c = Client()
    c.force_login(admin_u)
    check("admin: dashboard", lambda: c.get("/school-admin/dashboard/"))
    check("admin: student list", lambda: c.get("/school-admin/students/"))
    sid = Student.objects.first()
    if sid:
        check("admin: student detail", lambda: c.get("/students/%s/" % sid.pk))
        check("admin: student edit form", lambda: c.get("/school-admin/students/%s/edit/" % sid.pk))
else:
    results.append((False, "admin user", "no admin user found"))

if teacher_u:
    c = Client()
    c.force_login(teacher_u)
    check("teacher: dashboard", lambda: c.get("/teacher/dashboard/"))
    check("teacher: attendance", lambda: c.get("/teacher/attendance/"))
    check("teacher: marks entry", lambda: c.get("/teacher/marks-entry/"))
    check("teacher: materials", lambda: c.get("/teacher/materials/"))
    check("teacher: settings", lambda: c.get("/teacher/settings/"))
    check("teacher: profile", lambda: c.get("/teacher/profile/"))
else:
    results.append((False, "teacher user", "no teacher user found"))

if parent_u:
    c = Client()
    c.force_login(parent_u)
    check("parent: dashboard", lambda: c.get("/parent/dashboard/"))
    check("parent: fee statement", lambda: c.get("/parent/fees/"))
    check("parent: results", lambda: c.get("/parent/results/"))
else:
    results.append((False, "parent user", "no parent user found"))

if student_u:
    c = Client()
    c.force_login(student_u)
    check("student: dashboard", lambda: c.get("/student/dashboard/"))
    check("student: results", lambda: c.get("/student/results/"))
else:
    results.append((False, "student user", "no student user found"))

failed = 0
for ok, label, msg in results:
    print(("PASS " if ok else "FAIL ") + label + " -> " + msg)
    if not ok:
        failed += 1
print("\n%d/%d passed" % (len(results) - failed, len(results)))
sys.exit(1 if failed else 0)
