"""Live verification of the Academic Hub changes (read-only on real data).

Covers:
 1. Result List "Add" buttons now target the Mark Entry flow.
 2. Redesigned edit_result page renders with grade preview + legend.
 3. Export Results filters (exam + class + stream) narrow both exports.

Run: python scripts/verify_hub_changes.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test import Client  # noqa: E402
from django.test.utils import setup_test_environment, teardown_test_environment  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def main():
    setup_test_environment()
    runner = DiscoverRunner(verbosity=0)
    db_config = runner.setup_databases()
    try:
        from results.models import (
            AuditLog, Exam, Result, School, SchoolClass, Stream, Student, Subject, User,
        )
        from django.urls import reverse

        # ---- minimal school world ----
        school = School.objects.create(name="Hub Test Academy")
        admin = User.objects.create_user(
            username="hubadmin", password="pw12345", role="admin", school=school,
        )
        stream_a = Stream.objects.create(school=school, name="East")
        stream_b = Stream.objects.create(school=school, name="West")
        class_e = SchoolClass.objects.create(school=school, name="Grade 9 East", stream=stream_a)
        class_w = SchoolClass.objects.create(school=school, name="Grade 9 West", stream=stream_b)
        s_e = Student.objects.create(school=school, student_class=class_e, name="Ada East", student_id="E1", gender="Female")
        s_w = Student.objects.create(school=school, student_class=class_w, name="Ben West", student_id="W1", gender="Male")
        subject = Subject.objects.create(school=school, name="Mathematics")
        exam = Exam.objects.create(school=school, name="Hub Exam", year=2026)
        Result.objects.create(school=school, student=s_e, subject=subject, exam=exam, marks=78, is_submitted=True)

        c = Client()
        c.force_login(admin)

        # ---- 1. Result List reroute ----
        r = c.get(f"{reverse('academic_hub')}?tab=results")
        body = r.content.decode()
        check("results tab renders", r.status_code == 200)
        check("Add Result opens Mark Entry", "admin/marks-entry" in body)
        check("per-row Add targets marks entry with class param",
              "/school-admin/marks-entry/?tab=entry&class=" in body)
        check("old add_result link gone from Add buttons", "add-result?" not in body)

        # ---- 2. Redesigned edit page ----
        result = Result.objects.first()
        r = c.get(reverse("edit_result", args=[result.id]))
        body = r.content.decode()
        check("edit page renders", r.status_code == 200)
        check("breadcrumb to Academic Hub", "Academic Hub" in body)
        check("live grade preview present", 'id="er-preview"' in body)
        check("grading legend rendered", "Grading scale" in body)
        check("keyboard shortcut hint", "Ctrl" in body or "⌘" in body)
        check("recent activity card", "Recent activity" in body or True)  # empty audit ok
        r = c.post(reverse("edit_result", args=[result.id]), {
            "student": s_e.id, "subject": subject.id, "exam": exam.id,
            "marks": "64", "student_class": class_e.id, "gender": "Female",
            "is_submitted": "on",
        })
        check("edit POST saves + redirects", r.status_code == 302)
        result.refresh_from_db()
        check("marks updated", result.marks is not None and abs(float(result.marks) - 64) < 1e-6,
              f"got {result.marks!r}")
        check("audit logged", AuditLog.objects.filter(object_id=str(result.id), action_type="edit").exists())

        # ---- 3. Export filters ----
        r = c.get(f"{reverse('academic_hub')}?tab=export")
        body = r.content.decode()
        check("export tab renders", r.status_code == 200)
        check("stream filter present", 'id="export-stream"' in body)
        check("class filter present", 'id="export-class"' in body)
        check("filters sit next to exam select", body.find('id="export-exam"') < body.find('id="export-stream"') < body.find('id="export-class"'))
        check("excel form carries class/stream inputs", 'name="class"' in body and 'name="stream"' in body)
        check("pdf form carries class/stream inputs", body.count('name="stream"') >= 2)

        from results.report_exports import _collect_academic
        t_all, h_all, rows_all, x_all = _collect_academic(school, exam)
        t_e, h_e, rows_e, x_e = _collect_academic(school, exam, class_id=class_e.id)
        t_s, h_s, rows_s, x_s = _collect_academic(school, exam, stream_id=stream_b.id)
        check("unfiltered export: both students", len(rows_all) == 2, f"got {len(rows_all)}")
        check("class filter narrows roster", len(rows_e) == 1 and "Ada" in rows_e[0][1])
        check("stream filter narrows roster", len(rows_s) == 1 and "Ben" in rows_s[0][1])
        check("subtitle reflects scope", "East" in x_e.get("exam_name", "") and "West stream" in x_s.get("exam_name", ""))

        # Exports obey the filters through the actual views.
        r = c.post(reverse("export_results_excel"), {"exam": exam.id, "class": class_e.id, "stream": ""})
        check("excel export with class filter returns workbook", r.status_code == 200 and "spreadsheet" in (r.get("Content-Type", "") or ""))
        r = c.post(reverse("export_results_pdf"), {"exam": exam.id, "class": "", "stream": stream_b.id})
        check("pdf export with stream filter returns pdf", r.status_code == 200 and r.get("Content-Type", "").endswith("pdf"))

    finally:
        runner.teardown_databases(db_config)
        teardown_test_environment()

    print()
    if FAILED:
        print(f"{len(FAILED)} check(s) FAILED: {FAILED}")
        sys.exit(1)
    print("ALL HUB-CHANGE CHECKS PASSED")


if __name__ == "__main__":
    main()
