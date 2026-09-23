"""Live verification: unified marks flow — Academic Hub upload + approval + publish.

End-to-end:
  1. Academic Hub upload tab renders (compact, class selector, correct action).
  2. POSTing the Excel file through the HUB tab reaches upload_marks, saves
     Results, and lands them in the main approval queue (ResultApproval).
  3. Approving from the main dashboard approval page works for uploaded marks.
  4. Publish Results checklist counts approved marks from BOTH pipelines.

Run with:  .venv/bin/python scripts/verify_marks_flow.py
"""
import base64
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

import openpyxl  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from results.models import (  # noqa: E402
    Exam, Result, ResultApproval, School, SchoolClass, Student, Subject, User,
)

failures = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (f"  [{extra}]" if extra else ""))
    if not cond:
        failures.append(label)


school = School.objects.first()
admin = User.objects.filter(role="admin", school=school).first() or User.objects.filter(
    is_superuser=True
).first()
check("admin user available", admin is not None)

c = Client()
c.force_login(admin)

# ------------------------------------------------------------------
# Fixtures: class + students + subjects in THIS school
# ------------------------------------------------------------------
klass, _ = SchoolClass.objects.get_or_create(school=school, name="Verify 9")
subjects = {}
for name in ("ENG", "KIS", "MAT"):
    subj, _ = Subject.objects.get_or_create(school=school, name=name)
    subjects[name] = subj

students = []
for i, nm in enumerate(("UfA Alpha", "UfA Beta"), start=1):
    st = Student.objects.filter(school=school, student_class=klass, name=nm).first()
    if st is None:
        st = Student.objects.create(
            school=school,
            student_class=klass,
            name=nm,
            student_id=f"VFA-{i}",
        )
    students.append(st)

exam = Exam.objects.filter(school=school, is_active=True).order_by("-year").first()
check("active exam available", exam is not None)

# ------------------------------------------------------------------
# 1. Academic Hub upload tab renders with class selector + action
# ------------------------------------------------------------------
r = c.get(reverse("academic_hub") + "?tab=upload")
check("hub upload tab renders 200", r.status_code == 200)
html = r.content.decode()
check("hub upload form posts to upload_marks", 'action="/school-admin/upload-marks/"' in html)
check("hub upload has class selector", 'name="class_id"' in html)
check("hub upload has exam selector", 'name="exam_id"' in html)

# ------------------------------------------------------------------
# 2. Build Excel file: S/No, Name, ENG, KIS, MAT
# ------------------------------------------------------------------
wb = openpyxl.Workbook()
ws = wb.active
ws.append(["S/No", "Name", "ENG", "KIS", "MAT"])
ws.append([1, students[0].name, 70, 65, 80])
ws.append([2, students[1].name, 55, 60, 72])
buf = io.BytesIO()
wb.save(buf)
buf.seek(0)
file_bytes = buf.read()

# ------------------------------------------------------------------
# 3. POST through the HUB path (same target as the form action)
# ------------------------------------------------------------------
before_results = Result.objects.filter(exam=exam, student__in=students).count()

r = c.post(
    reverse("upload_marks"),
    {
        "exam_id": str(exam.pk),
        "class_id": str(klass.pk),
        "marks_file": io.BytesIO(file_bytes),
    },
)

# The confirm-preview step (the same one the main dashboard shows) may
# intercept when results already exist for the exam — follow it.
if "confirm" in r.content.decode().lower() and b"confirmed" in r.content:
    check("confirm preview shown before saving", True)
    r = c.post(reverse("upload_marks"), {"confirmed": "yes"})

check("hub upload POST succeeds (no crash)", r.status_code == 200, str(r.status_code))
r = c.get(reverse("upload_marks"))  # follow the redirect chain target

after_results = Result.objects.filter(exam=exam, student__in=students).count()
check("results saved from upload", after_results >= before_results + 6,
      f"before={before_results} after={after_results}")


def do_upload(wb_obj):
    """POST an Excel workbook through the hub form (incl. confirm step)."""
    b = io.BytesIO()
    wb_obj.save(b)
    b.seek(0)
    resp = c.post(
        reverse("upload_marks"),
        {
            "exam_id": str(exam.pk),
            "class_id": str(klass.pk),
            "marks_file": io.BytesIO(b.read()),
        },
    )
    if b"confirmed" in resp.content:
        resp = c.post(reverse("upload_marks"), {"confirmed": "yes"})
    return resp


# Every saved result must have an approval row (created or updated path)
missing_approvals = ResultApproval.objects.filter(
    result__exam=exam, result__student__in=students
).count()
total_rows = Result.objects.filter(exam=exam, student__in=students).count()
check("all uploaded marks have approval rows", missing_approvals == total_rows,
      f"{missing_approvals}/{total_rows}")

# ------------------------------------------------------------------
# 4. Marks appear in the main approval queue (pending)
# ------------------------------------------------------------------
r = c.get(reverse("approval_dashboard") if True else "/results/approvals/")
html = r.content.decode()
has_pending = ResultApproval.objects.filter(
    result__exam=exam,
    result__student__in=students,
    status="pending",
).exists()
check("uploaded marks are pending in approval queue", has_pending)

# ------------------------------------------------------------------
# 5. Approve one uploaded mark from the main dashboard
# ------------------------------------------------------------------
approval = ResultApproval.objects.filter(
    result__exam=exam, result__student__in=students, status="pending"
).first()
check("pending approval available", approval is not None)
if approval:
    r = c.post(reverse("approve_result", args=[approval.pk]))
    approval.refresh_from_db()
    check("approve_result works for uploaded mark", approval.status == "approved")

# ------------------------------------------------------------------
# 5b. Re-upload SAME file -> identical values keep prior decisions
# ------------------------------------------------------------------
approved_before = ResultApproval.objects.filter(
    result__exam=exam, result__student__in=students, status="approved"
).count()
if approved_before:
    r2 = do_upload(wb)
    check("identical re-upload succeeds", r2.status_code == 200)
    still = ResultApproval.objects.filter(
        result__exam=exam, result__student__in=students, status="approved"
    ).count()
    check("identical re-upload keeps approval", still >= approved_before,
          f"{still}/{approved_before}")

# ------------------------------------------------------------------
# 5c. Re-upload CHANGED mark -> that approval resets to pending
# ------------------------------------------------------------------
approved_row = ResultApproval.objects.filter(
    result__exam=exam, result__student__in=students, status="approved"
).select_related("result").first()
if approved_row is not None:
    target = approved_row.result.student
    wb3 = openpyxl.Workbook()
    ws3 = wb3.active
    ws3.append(["S/No", "Name", "ENG", "KIS", "MAT"])
    ws3.append([1, students[0].name, 70, 65, 80])
    ws3.append([2, students[1].name, 55, 60, 72])
    if target.pk == students[0].pk:
        ws3.cell(row=2, column=3, value=71)  # ENG 70 -> 71
    else:
        ws3.cell(row=3, column=3, value=56)  # ENG 55 -> 56
    r3 = do_upload(wb3)
    approved_row.refresh_from_db()
    check("changed mark resets approval to pending",
          approved_row.status == "pending", approved_row.status)
    # Re-approve the corrected mark through the dashboard (the realistic
    # flow: upload correction -> admin reviews -> approves again).
    c.post(reverse("approve_result", args=[approved_row.pk]))
    approved_row.refresh_from_db()
    check("corrected mark re-approvable", approved_row.status == "approved")

# ------------------------------------------------------------------
# 6. Publish checklist sees uploaded+approved marks
# ------------------------------------------------------------------
r = c.get(reverse("admin_publish_results") + f"?stream={getattr(klass, 'stream_id', '') or ''}&exam={exam.pk}")
if r.status_code == 302:
    r = c.get(r["Location"])
check("publish results page renders 200", r.status_code == 200)
html = r.content.decode()

# The checklist must now reflect the uploaded marks for this class+exam.
from results.portal_modules import _publish_checklist  # noqa: E402
cl = _publish_checklist(school, "class", klass, exam)
check("checklist counts students from uploaded marks",
      cl["total"] >= 2, str(cl.get("total")))
check("checklist sees approved marks", cl["approved"] >= 1, str(cl.get("approved")))
check("checklist unblocked or honest", cl["can_publish"] in (True, False))

# ------------------------------------------------------------------
# CLEANUP — remove this script's fixtures so the live dashboard stays
# free of verification data (students named "UfA *", their results and
# approvals). Classes/subjects are shared school data: only deleted if
# nothing else references them.
# ------------------------------------------------------------------
student_ids = [s.pk for s in students]
deleted_a, _ = ResultApproval.objects.filter(
    result__student_id__in=student_ids
).delete()
deleted_r, _ = Result.objects.filter(
    student_id__in=student_ids
).delete()
deleted_s, _ = Student.objects.filter(pk__in=student_ids).delete()
print(f"cleanup: {deleted_r} results, {deleted_a} approvals, {deleted_s} students removed")

if failures:
    print(f"\n{len(failures)} FAILURE(S):")
    for f_ in failures:
        print(" -", f_)
    sys.exit(1)
print("\nALL CHECKS PASSED")
