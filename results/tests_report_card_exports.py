"""Report card PDF/Excel exports by class or term (admin and teacher screens)."""
import io
from datetime import date

from django.test import Client, TestCase
from django.urls import reverse
from openpyxl import load_workbook

from .models import (
    Exam, Result, ResultPublication, School, SchoolClass, Student, Stream,
    Subject, Teacher, Term, User,
)


class ReportCardExportBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Export Academy", code="EXA")
        self.other = School.objects.create(name="Other Academy", code="OTA")
        self.stream = Stream.objects.create(school=self.school, name="East")
        self.teacher = Teacher.objects.create(
            school=self.school, full_name="Ms. Achieng")
        self.cls = SchoolClass.objects.create(
            name="Grade 9", stream=self.stream, school=self.school,
            teacher=self.teacher)
        self.term = Term.objects.create(
            name="Term 1", school=self.school,
            start_date=date(2026, 1, 5), end_date=date(2026, 4, 10))
        self.exam = Exam.objects.create(
            name="End Year Exam", year=2026, term=self.term,
            school=self.school, max_score=100)
        self.subjects = [
            Subject.objects.create(school=self.school, name=n)
            for n in ("CAS", "CRE", "ENG", "MAT")
        ]
        self.students = []
        for i, (name, marks) in enumerate(zip(
                ("Cynthia Tebian", "Brian Otieno", "Mary Achieng"),
                ([90, 85, 70, 40], [60, 55, 50, 45], [30, 25, 20, 15]))):
            student = Student.objects.create(
                school=self.school, student_id=f"EXA/00{i}", name=name,
                student_class=self.cls)
            for subject, mark in zip(self.subjects, marks):
                Result.objects.create(
                    student=student, subject=subject, exam=self.exam,
                    marks=mark, school=self.school)
            self.students.append(student)
        self.admin = User.objects.create_user(
            username="export_admin", password="x", role="admin",
            school=self.school)
        self.teacher_user = User.objects.create_user(
            username="export_teacher", password="x", role="teacher",
            school=self.school)
        self.teacher.user = self.teacher_user
        self.teacher.save()
        self.teacher.classes.add(self.cls)
        ResultPublication.objects.create(
            school=self.school, school_class=self.cls, exam=self.exam,
            term=self.term.name, year=2026, status="published",
            published_by=self.admin)
        self.client.force_login(self.admin)

    def _workbook(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        return load_workbook(io.BytesIO(response.content))

    def _sheet_text(self, wb):
        values = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                for value in row:
                    if value is not None:
                        values.append(str(value))
        return "\n".join(values)


class AdminReportCardExportTests(ReportCardExportBase):
    def test_excel_export_by_class_has_summary_marks_and_remarks(self):
        resp = self.client.get(
            reverse("report_cards_export_xlsx"), {"class_id": self.cls.id})
        wb = self._workbook(resp)
        self.assertIn("Summary", wb.sheetnames)
        self.assertTrue(any("Grade 9" in name for name in wb.sheetnames))
        text = self._sheet_text(wb)
        for name in ("Cynthia Tebian", "Brian Otieno", "Mary Achieng"):
            self.assertIn(name, text)
        for subject in ("CAS", "CRE", "ENG", "MAT"):
            self.assertIn(subject, text)
        self.assertIn("Report Card Summary", text)
        self.assertIn("Subject Marks", text)
        self.assertIn("Cynthia Tebian is a hardworking student", text)
        self.assertIn('filename="Grade_9_Term_1_2026_Report_Cards.xlsx"',
                      resp["Content-Disposition"])

    def test_excel_export_by_term_without_class_includes_all_classes(self):
        resp = self.client.get(
            reverse("report_cards_export_xlsx"), {"term_id": self.term.id})
        wb = self._workbook(resp)
        text = self._sheet_text(wb)
        self.assertEqual(len(wb.sheetnames), 4)  # Summary + 3 class sections
        self.assertIn("End Year Exam", text)
        self.assertIn("Mary Achieng", text)
        self.assertIn('filename="Term_1_2026_Report_Cards.xlsx"',
                      resp["Content-Disposition"])

    def test_pdf_export_by_class_or_term(self):
        for params in ({"class_id": self.cls.id}, {"term_id": self.term.id}):
            resp = self.client.get(reverse("report_cards_export_pdf"), params)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp["Content-Type"], "application/pdf")
            self.assertTrue(resp.content.startswith(b"%PDF"))
            self.assertIn(".pdf", resp["Content-Disposition"])

    def test_excel_and_pdf_export_from_bulk_modal_params(self):
        resp = self.client.get(
            reverse("report_cards_export_xlsx"),
            {"class_name": "Grade 9", "stream_id": self.stream.id,
             "exam_id": self.exam.id,
             "student_ids": f"{self.students[0].id},{self.students[1].id}"})
        wb = self._workbook(resp)
        text = self._sheet_text(wb)
        self.assertIn("Cynthia Tebian", text)
        self.assertIn("Brian Otieno", text)
        self.assertNotIn("Mary Achieng", text)
        pdf = self.client.get(
            reverse("report_cards_export_pdf"),
            {"class_name": "Grade 9", "stream_id": self.stream.id,
             "exam_id": self.exam.id,
             "student_ids": f"{self.students[0].id}"})
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_exports_reject_other_school_and_missing_scope(self):
        other_admin = User.objects.create_user(
            username="other_export_admin", password="x", role="admin",
            school=self.other)
        client = Client()
        client.force_login(other_admin)
        for name in ("report_cards_export_xlsx", "report_cards_export_pdf"):
            resp = client.get(reverse(name), {"class_id": self.cls.id})
            self.assertEqual(resp.status_code, 404)
            resp = client.get(reverse(name), {"exam_id": self.exam.id})
            self.assertEqual(resp.status_code, 404)
            # No class or term chosen.
            self.assertEqual(client.get(reverse(name)).status_code, 404)

    def test_report_cards_tab_has_class_term_export_buttons(self):
        body = self.client.get(
            reverse("academic_hub"),
            {"tab": "reportcards", "class_id": self.cls.id}).content.decode()
        for needle in ("Class / term export:", "Export Excel",
                       reverse("report_cards_export_pdf"),
                       reverse("report_cards_export_xlsx"),
                       "Download Excel", "id=\"rcXlsxBtn\""):
            self.assertIn(needle, body)


class TeacherReportCardExportTests(ReportCardExportBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.teacher_user)

    def test_teacher_can_export_excel_and_pdf_for_class_or_term(self):
        params = {"class": self.cls.id, "exam": self.exam.id,
                  "term": self.term.id, "year": "2026"}
        xlsx = self.client.get(
            reverse("teacher_report_cards_export_xlsx"), params)
        wb = self._workbook(xlsx)
        text = self._sheet_text(wb)
        self.assertIn("Cynthia Tebian", text)
        self.assertIn("Subject Marks", text)
        self.assertIn('filename="Grade_9_Term_1_2026_Report_Cards.xlsx"',
                      xlsx["Content-Disposition"])
        pdf = self.client.get(
            reverse("teacher_report_cards_export_pdf"), params)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_teacher_cannot_export_another_class(self):
        other_cls = SchoolClass.objects.create(
            name="Grade 10", school=self.school)
        resp = self.client.get(
            reverse("teacher_report_cards_export_xlsx"),
            {"class": other_cls.id, "exam": self.exam.id})
        self.assertEqual(resp.status_code, 302)

    def test_teacher_report_cards_page_has_export_buttons(self):
        body = self.client.get(
            reverse("teacher_report_cards"),
            {"class": self.cls.id, "exam": self.exam.id}).content.decode()
        for needle in ("Export PDF", "Export Excel",
                       reverse("teacher_report_cards_export_pdf"),
                       reverse("teacher_report_cards_export_xlsx")):
            self.assertIn(needle, body)
