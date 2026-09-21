"""Quick tenant-isolation audit (one-off, dev DB only).

Logs in as School A admin/teacher and checks a set of school-side pages for
other schools' data leaks.

Run with:  uv run python scripts/tenant_audit.py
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

from results.models import School, Student, Teacher, User  # noqa: E402


def mkuser(name, school, role):
    u, _ = User.objects.get_or_create(username=name, defaults={"email": f"{name}@x.test"})
    u.role = role
    u.school = school
    u.is_staff = False
    u.is_superuser = False
    u.set_password("x")
    u.save()
    return u


sA = School.objects.exclude(name="Audit School B").first()
sB = School.objects.exclude(pk=sA.pk).first() or School.objects.create(name="Audit School B")
stuA = Student.objects.filter(school=sA).first()
stuB = Student.objects.filter(school=sB).exclude(pk=getattr(stuA, "pk", None)).first()
print("School A:", sA, "| sample student:", stuA.name if stuA else None)

ua = mkuser("audit_admin_a", sA, "admin")
ut = mkuser("audit_teacher_a", sA, "teacher")
Teacher.objects.get_or_create(email=ua.email, defaults={"school": sA, "full_name": "Audit Admin T"})
Teacher.objects.get_or_create(email=ut.email, defaults={"school": sA, "full_name": "Audit Teacher T"})

ca = Client()
ca.force_login(ua)
ct = Client()
ct.force_login(ut)

# A school user must never see another school's student names on these pages.
leak_words = [sB.name]
if stuB:
    leak_words.append(stuB.name)

pages = [
    "school_admin_dashboard", "students", "student_list", "classes", "results",
    "examinations", "attendance", "fees", "finance_reports", "academic_hub",
    "grading_home", "timetable_grid", "reports", "help_support",
]

problems = 0
for name in pages:
    try:
        url = reverse(name)
    except Exception:
        print(f"skip  {'':7} {name} (no url)")
        continue
    for label, c in (("admin", ca), ("teacher", ct)):
        r = c.get(url)
        body = r.content.decode("utf-8", "ignore") if r.status_code == 200 else ""
        leaked = [w for w in leak_words if w and w in body]
        if leaked:
            problems += 1
            print(f"LEAK  {label:7} {name:22} {r.status_code} -> {leaked}")
        else:
            print(f"ok    {label:7} {name:22} {r.status_code}")

print("PROBLEMS:", problems)
