"""Quick Report Export — optional From/To date range.

Date-bearing reports expose ``data-dated="1"`` and a hidden ``reportDateRow``
in the export dialog; selecting a range appends ``?start=&end=`` (ISO dates)
which ``report_export`` honours. Static directories keep full-export
behaviour, and invalid range values fall back to the full report.
"""
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import Attendance, School, Student

User = get_user_model()


class ReportDateRangeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Range Academy", code="RG1")
        cls.admin = User.objects.create_user(
            username="rg_admin", password="x", role="admin",
            school=cls.school,
        )
        cls.inside = Student.objects.create(
            school=cls.school, student_id="RG/S1", name="In Range")
        cls.outside = Student.objects.create(
            school=cls.school, student_id="RG/S2", name="Out Range")
        today = timezone.localdate()
        Attendance.objects.create(
            student=cls.inside, date=today, status="Present")
        Attendance.objects.create(
            student=cls.outside, date=today - timedelta(days=400),
            status="Absent")

    @staticmethod
    def _item_attrs(body, key):
        """Attribute block of one reports-menu button, up to its title=."""
        i = body.index(f'data-key="{key}"')
        seg = body[i:i + 500]
        return seg[:seg.index("title=")]

    @staticmethod
    def _excel_values(res):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(res.content))
        return [c.value for row in wb.active.iter_rows() for c in row]

    def test_dialog_marks_dated_reports_and_ships_hidden_date_row(self):
        self.client.force_login(self.admin)
        body = self.client.get(
            reverse("school_admin_dashboard")).content.decode()
        # The range row exists but ships hidden (dialog opens closed too).
        self.assertIn('id="reportDateRow" hidden', body)
        # The post-format step controls are present (range appears only
        # after Excel/PDF is chosen, then a confirm downloads).
        self.assertIn('id="reportDateGo"', body)
        self.assertIn('id="reportDialogActions"', body)
        # Date-bearing reports are flagged; static ones and academic are not.
        self.assertIn('data-dated="1"', self._item_attrs(body, "attendance"))
        self.assertIn('data-dated="1"',
                      self._item_attrs(body, "discipline"))
        self.assertNotIn('data-dated', self._item_attrs(body, "students"))
        self.assertNotIn('data-dated', self._item_attrs(body, "fee"))
        self.assertNotIn('data-dated', self._item_attrs(body, "academic"))
        # Academic keeps its exam picker as its filter.
        self.assertIn('data-exam="1"', self._item_attrs(body, "academic"))

    def test_attendance_excel_honours_date_range(self):
        self.client.force_login(self.admin)
        today = timezone.localdate()
        res = self.client.get(
            reverse("report_export", args=["attendance", "excel"]),
            {"start": (today - timedelta(days=2)).isoformat(),
             "end": today.isoformat()})
        self.assertEqual(res.status_code, 200)
        values = self._excel_values(res)
        self.assertIn("In Range", values)
        self.assertNotIn("Out Range", values)

        # No range → the full history, exactly as before the feature.
        res = self.client.get(
            reverse("report_export", args=["attendance", "excel"]))
        self.assertEqual(res.status_code, 200)
        values = self._excel_values(res)
        self.assertIn("In Range", values)
        self.assertIn("Out Range", values)

    def test_excel_export_survives_slashes_in_school_or_exam_names(self):
        r"""Sheet titles built from school/exam names must be sanitised —
        Excel forbids / \ ? * [ ] : in sheet titles (ValueError on save)."""
        self.school.name = "St. Mary's/Nairobi Academy"
        self.school.save(update_fields=["name"])
        self.client.force_login(self.admin)
        from results.models import Exam
        Exam.objects.create(name="End Term 1/2", year=2026, school=self.school)
        res = self.client.get(
            reverse("report_export", args=["academic", "excel"]))
        self.assertEqual(res.status_code, 200)
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(res.content))
        self.assertFalse(set(wb.active.title) & set(":\\/?*[]"),
                         wb.active.title)

    def test_reversed_and_invalid_ranges_are_safe(self):
        self.client.force_login(self.admin)
        today = timezone.localdate()
        # Reversed range is tolerated (swapped server-side).
        res = self.client.get(
            reverse("report_export", args=["attendance", "excel"]),
            {"start": today.isoformat(),
             "end": (today - timedelta(days=2)).isoformat()})
        self.assertEqual(res.status_code, 200)
        values = self._excel_values(res)
        self.assertIn("In Range", values)
        self.assertNotIn("Out Range", values)
        # Garbage dates fall back to the full export instead of a 500.
        res = self.client.get(
            reverse("report_export", args=["attendance", "excel"]),
            {"start": "not-a-date", "end": "2026-13-45"})
        self.assertEqual(res.status_code, 200)
        self.assertIn("Out Range", self._excel_values(res))
        # Non-dated reports ignore range params entirely (full export).
        res = self.client.get(
            reverse("report_export", args=["students", "excel"]),
            {"start": today.isoformat()})
        self.assertEqual(res.status_code, 200)
