"""Curriculum content-source and multi-book citation regressions."""
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from results.models import AcademicYear, School, Subject, Term, User

from .models import (
    AcademicCalendar,
    Curriculum,
    CurriculumDocument,
    CurriculumLevel,
    CurriculumSection,
    CurriculumVersion,
    Grade,
    LearningArea,
    Resource,
    ResourceChunk,
    SchemeOfWork,
)
from .services import (
    generate_calendar_weeks,
    generate_scheme_entries,
    retrieve_resource_chunks,
)


class CanonicalCurriculumCentreTests(TestCase):
    def setUp(self):
        self.ceo = User.objects.create_user(
            username="content-ceo", password="pass12345", role="ceo",
        )
        self.client.force_login(self.ceo)

    def test_content_sources_is_one_tab_with_no_duplicate_pages(self):
        response = self.client.get(reverse("module_curriculum:control_centre"))
        self.assertEqual(response.status_code, 200)
        keys = [tab["key"] for tab in response.context["tabs"]]
        self.assertEqual(
            keys,
            ["library", "content", "calendars", "review", "push", "adoption"],
        )
        self.assertNotIn("documents", keys)
        self.assertNotIn("resources", keys)
        self.assertNotIn("versions", keys)

    def test_old_duplicate_tabs_redirect_to_their_canonical_section(self):
        content_url = reverse(
            "module_curriculum:control_centre_tab", args=["content"])
        library_url = reverse(
            "module_curriculum:control_centre_tab", args=["library"])
        expected = {
            "documents": content_url + "#documents",
            "resources": content_url + "#resources",
            "versions": library_url + "#versions",
        }
        for old_tab, target in expected.items():
            with self.subTest(old_tab=old_tab):
                response = self.client.get(
                    reverse(
                        "module_curriculum:control_centre_tab", args=[old_tab]
                    )
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.url, target)


class MultiBookSchemeCitationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Citation School", code="CITE")
        self.user = User.objects.create_user(
            username="citation-admin", password="pass12345", role="ceo",
        )
        self.year = AcademicYear.objects.create(school=self.school, name="2027")
        self.term = Term.objects.create(
            school=self.school, academic_year=self.year, name="Term 1")
        self.subject = Subject.objects.create(
            school=self.school, name="Mathematics")
        curriculum = Curriculum.objects.create(
            name="CBC", code="citation-cbc")
        version = CurriculumVersion.objects.create(
            curriculum=curriculum, label="Official", year=2027)
        level = CurriculumLevel.objects.create(
            curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(
            level=level, name="Grade 9", code="citation-grade-9")
        self.area = LearningArea.objects.create(
            curriculum=curriculum, name="Mathematics", code="citation-math")
        self.document = CurriculumDocument.objects.create(
            curriculum_version=version, grade=self.grade,
            learning_area=self.area, title="Grade 9 Mathematics Design",
            status="ready",
            file=SimpleUploadedFile("design.pdf", b"%PDF-1.4\n", "application/pdf"),
        )
        CurriculumSection.objects.create(
            document=self.document, section_type="strand", title="Numbers",
            content="Numbers", order=1, review_status="approved",
        )
        CurriculumSection.objects.create(
            document=self.document, section_type="outcome",
            title="Specific Learning Outcome",
            content="Add and subtract integers in real-life situations.",
            order=2, review_status="approved",
        )
        self.calendar = AcademicCalendar.objects.create(
            school=self.school, title="Term 1 2027",
            start_date=date(2027, 1, 4), end_date=date(2027, 1, 15),
        )
        generate_calendar_weeks(self.calendar)
        self.scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.user, academic_year=self.year,
            term=self.term, grade=self.grade, subject=self.subject,
            calendar=self.calendar, title="Grade 9 Mathematics Scheme",
        )

        self.mentor = self._book(
            "Mentor Mathematics Grade 9", "MENTOR",
            [(2, "Addition of integers"), (3, "Subtraction of integers")],
        )
        self.klb = self._book(
            "KLB Mathematics Grade 9", "KLB",
            [(7, "Working with integers")],
        )
        # Same class but a different subject must never contaminate the plan.
        science_area = LearningArea.objects.create(
            curriculum=curriculum, name="Integrated Science", code="cite-sci")
        other = Resource.objects.create(
            curriculum_version=version, grade=self.grade,
            learning_area=science_area, title="Grade 9 Science Book",
            status="ready", is_approved=True,
            file=SimpleUploadedFile("science.pdf", b"%PDF-1.4\n", "application/pdf"),
        )
        ResourceChunk.objects.create(
            resource=other, title="Photosynthesis", content="Plants make food.",
            page_number=10, order=1,
        )

    def _book(self, title, prefix, pages):
        resource = Resource.objects.create(
            curriculum_version=self.document.curriculum_version,
            grade=self.grade, learning_area=self.area, title=title,
            resource_type="textbook", status="ready", is_approved=True,
            page_count=max(page for page, _ in pages),
            file=SimpleUploadedFile(
                f"{prefix}.pdf", b"%PDF-1.4\n", "application/pdf"),
        )
        for order, (page, heading) in enumerate(pages, start=1):
            ResourceChunk.objects.create(
                resource=resource, title=heading,
                content=f"{heading} from {title}.",
                page_number=page, order=order,
            )
        return resource

    def test_all_approved_books_for_the_same_class_and_subject_are_retrieved(self):
        chunks = retrieve_resource_chunks(self.grade, "Mathematics", limit=30)
        resource_ids = {chunk.resource_id for chunk in chunks}
        self.assertEqual(resource_ids, {self.mentor.pk, self.klb.pk})
        self.assertEqual(len(chunks), 3)

    def test_scheme_learning_resources_cite_every_book_with_pages(self):
        generate_scheme_entries(self.scheme)
        entries = list(self.scheme.entries.all())
        self.assertTrue(entries)
        resources = "\n".join(entry.resources for entry in entries)
        references = "\n".join(entry.reference for entry in entries)
        self.assertIn("Mentor Mathematics Grade 9", resources)
        self.assertIn("KLB Mathematics Grade 9", resources)
        self.assertRegex(resources, r"p+\. 2")
        self.assertIn("p. 7", resources)
        self.assertIn("Mentor Mathematics Grade 9", references)
        self.assertNotIn("Grade 9 Science Book", resources)

        self.client.force_login(self.user)
        detail = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.scheme.pk])
        )
        self.assertContains(detail, "Mentor Mathematics Grade 9")
        self.assertContains(detail, "KLB Mathematics Grade 9")
        self.assertContains(detail, "Specific Learning Outcomes")
        self.assertContains(detail, "Key Inquiry Question(s)")
        self.assertContains(detail, "Learning Experiences")
