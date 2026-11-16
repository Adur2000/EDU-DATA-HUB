"""Upload Summary keeps a school-scoped audit record of marks imports."""

import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import (
    Exam, ResultUpload, School, SchoolSubscription, Student, Subject,
)

User = get_user_model()


class UploadSummaryTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, True)
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.school = School.objects.create(name="Audit Academy", code="AUD1")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": "2030-12-31"},
        )
        self.admin = User.objects.create_user(
            username="audit_admin", email="admin@audit.test", password="x",
            role="admin", school=self.school,
        )
        self.exam = Exam.objects.create(
            school=self.school, name="End Term", year=2026, max_score=100,
        )
        self.upload = ResultUpload.objects.create(
            school=self.school,
            exam=self.exam,
            exam_name=self.exam.name,
            uploaded_by=self.admin,
            original_filename="term_marks.xlsx",
            file=SimpleUploadedFile("term_marks.xlsx", b"fake-xlsx"),
            scope_label="Class: Grade 7",
            subject_headers=["MAT"],
            results=[{
                "student": "Mikelo Learner",
                "subjects": [{"subject": "MAT", "mark": 82.0, "pl": "EE2"}],
                "total_marks": 82.0, "total_points": 7, "grand_pl": "EE2",
            }],
            error_log=[{"row": 4, "student": "Unknown", "subject": "MAT",
                        "mark": 40, "reason": "Student not found in the system"}],
            saved_count=1,
            updated_count=0,
            skipped_count=0,
        )
        self.client.force_login(self.admin)

    def test_page_lists_uploader_file_and_preview_details(self):
        response = self.client.get(reverse("upload_summary"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Recently uploaded", body)
        self.assertIn("term_marks.xlsx", body)
        self.assertIn("audit_admin", body)
        self.assertIn("Class: Grade 7", body)
        self.assertIn("Mikelo Learner", body)
        self.assertIn("Student not found in the system", body)
        self.assertIn("?upload=%s" % self.upload.pk, body)
        self.assertIn(
            reverse("upload_history_file", args=[self.upload.pk]), body)

    def test_marks_upload_creates_the_audit_record_and_preview(self):
        from openpyxl import Workbook

        subject = Subject.objects.create(school=self.school, name="Mathematics")
        Student.objects.create(
            school=self.school, student_id="AUD/001", name="Mikelo Learner",
        )
        wb = Workbook()
        ws = wb.active
        ws.append(["S/NO", "NAME", "Mathematics"])
        ws.append([1, "Mikelo Learner", 78])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)

        response = self.client.post(reverse("upload_marks"), {
            "exam_id": self.exam.pk,
            "marks_file": SimpleUploadedFile(
                "mikelo_marks.xlsx", buf.getvalue(),
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        })
        self.assertEqual(response.status_code, 200)
        stored = ResultUpload.objects.filter(school=self.school).latest("created_at")
        self.assertEqual(stored.original_filename, "mikelo_marks.xlsx")
        self.assertEqual(stored.uploaded_by, self.admin)
        self.assertEqual(stored.exam, self.exam)
        self.assertEqual(stored.scope_label, "Whole school")
        self.assertEqual(stored.student_count, 1)
        self.assertEqual(stored.results[0]["student"], "Mikelo Learner")
        self.assertTrue(stored.file)
        body = response.content.decode()
        self.assertIn("mikelo_marks.xlsx", body)
        self.assertIn("Mikelo Learner", body)

    def test_other_schools_uploads_are_hidden(self):
        other = School.objects.create(name="Other Academy", code="OTH1")
        SchoolSubscription.objects.update_or_create(
            school=other,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": "2030-12-31"},
        )
        ResultUpload.objects.create(
            school=other, original_filename="other-secret.xlsx",
            uploaded_by=None, saved_count=9,
        )
        body = self.client.get(reverse("upload_summary")).content.decode()
        self.assertIn("term_marks.xlsx", body)
        self.assertNotIn("other-secret.xlsx", body)
        # The stored workbook itself is scoped too, not just the list row.
        self.assertEqual(
            self.client.get(
                reverse("upload_history_file", args=[self.upload.pk])
            ).status_code,
            200,
        )
        self.client.force_login(User.objects.create_user(
            username="other_admin", password="x", role="admin", school=other))
        self.assertEqual(
            self.client.get(
                reverse("upload_history_file", args=[self.upload.pk])
            ).status_code,
            404,
        )
