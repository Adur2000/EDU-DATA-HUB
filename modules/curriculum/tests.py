import io
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from pypdf import PdfWriter

from results.models import AcademicYear, School, Subject, Term, User

from .models import (
    AcademicCalendar, Curriculum, CurriculumDocument, CurriculumLevel,
    CurriculumSection, CurriculumVersion, Grade, LearningArea, SchemeOfWork,
)
from .services import generate_calendar_weeks, generate_scheme_entries, parse_curriculum_document


class CurriculumServicesTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Test School")
        self.user = User.objects.create_superuser(username="curriculum-admin", password="safe-test-password")
        self.year = AcademicYear.objects.create(school=self.school, name="2027")
        self.term = Term.objects.create(
            school=self.school, academic_year=self.year, name="Term 1"
        )
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        curriculum = Curriculum.objects.create(name="CBC", code="cbc")
        version = CurriculumVersion.objects.create(
            curriculum=curriculum, label="Official", year=2027
        )
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(level=level, name="Grade 5", code="grade-5")
        area = LearningArea.objects.create(curriculum=curriculum, name="Mathematics", code="math")
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        stream = io.BytesIO()
        writer.write(stream)
        self.document = CurriculumDocument.objects.create(
            curriculum_version=version, grade=self.grade, learning_area=area,
            title="Grade 5 Mathematics",
            file=SimpleUploadedFile("curriculum.pdf", stream.getvalue(), "application/pdf"),
            uploaded_by=self.user,
        )

    def test_pdf_parser_marks_document_ready(self):
        parse_curriculum_document(self.document)
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, "ready")
        self.assertEqual(self.document.page_count, 1)

    def test_calendar_and_scheme_generation_are_grounded(self):
        calendar = AcademicCalendar.objects.create(
            school=self.school, title="Term 1", academic_year=self.year,
            term=self.term, start_date=date(2027, 1, 4), end_date=date(2027, 1, 17),
        )
        self.assertEqual(generate_calendar_weeks(calendar), 2)
        CurriculumSection.objects.create(
            document=self.document, section_type="strand", title="Numbers",
            content="Numbers", order=1,
        )
        CurriculumSection.objects.create(
            document=self.document, section_type="outcome", title="Learning Outcome",
            content="Represent fractions using concrete materials.", order=2,
        )
        self.document.status = "ready"
        self.document.save()
        scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.user, academic_year=self.year,
            term=self.term, grade=self.grade, subject=self.subject,
            calendar=calendar, title="Mathematics Scheme",
        )
        self.assertEqual(generate_scheme_entries(scheme), 2)
        self.assertTrue(
            scheme.entries.filter(learning_outcomes__icontains="fractions").exists()
        )