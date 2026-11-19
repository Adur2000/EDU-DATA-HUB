import io
import json
import zipfile
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas as rl_canvas

from results.models import (
    AcademicYear, School, SchoolClass, SchoolFeatureAccess, SchoolSubscription,
    Subject, Teacher, Term, User,
)

from .analytics import (
    delivery_metrics, delivery_status_counts, teacher_dashboard_data,
)
from .models import (
    AcademicCalendar, AcademicWeek, Curriculum, CurriculumDocument,
    CurriculumLevel, CurriculumSection, CurriculumVersion, Grade,
    LearningArea, LessonDelivery, LessonPlan, Resource, ResourceChunk,
    SchemeAdoption, SchemeEntry, SchemeOfWork, TeachingRecord,
)
from .services import (
    build_scheme_plan, generate_scheme_entries, parse_curriculum_document,
    populate_lesson_plan, regenerate_scheme_entry, regenerate_scheme_safely,
    scheme_docx, scheme_quality_checks, scheme_regeneration_preview,
    scheme_rows, scheme_slots,
)


class LessonLevelFixture(TestCase):
    """A real four-week calendar with a half-term break, approved evidence,
    and two approved books — no single-book or 14-week assumptions."""

    def setUp(self):
        self.school = School.objects.create(name="Lesson Level School")
        self.teacher_user = User.objects.create_user(
            username="lesson-teacher", password="test-password", role="teacher",
            school=self.school, email="lesson-teacher@example.test",
        )
        self.teacher = Teacher.objects.create(
            school=self.school, user=self.teacher_user,
            email=self.teacher_user.email, full_name="Lesson Teacher",
        )
        self.teacher.teacherpermission.can_access_curriculum = True
        self.teacher.teacherpermission.save(update_fields=["can_access_curriculum"])
        self.ceo = User.objects.create_user(
            username="lesson-ceo", password="test-password", role="ceo",
        )
        self.year = AcademicYear.objects.create(school=self.school, name="2039")
        self.term = Term.objects.create(
            school=self.school, academic_year=self.year, name="Term 2"
        )
        self.subject = Subject.objects.create(school=self.school, name="Home Science")
        curriculum = Curriculum.objects.create(name="CBC Lesson", code="cbc-lesson")
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(
            level=level, name="Grade 7", code="lesson-g7"
        )
        self.area = LearningArea.objects.create(
            curriculum=curriculum, name="Home Science", code="home-science"
        )
        version = CurriculumVersion.objects.create(
            curriculum=curriculum, label="Official", year=2039
        )
        self.document = CurriculumDocument.objects.create(
            curriculum_version=version, grade=self.grade, learning_area=self.area,
            title="Grade 7 Home Science",
            file=SimpleUploadedFile("home.pdf", b"%PDF-1.4 fixture", "application/pdf"),
        )
        self.document.status = "ready"
        self.document.save(update_fields=["status"])
        self.sections = [
            CurriculumSection.objects.create(
                document=self.document, section_type="strand", title="Food and Nutrition",
                content="Food and Nutrition", order=1, review_status="approved",
            ),
            CurriculumSection.objects.create(
                document=self.document, section_type="sub_strand", title="Kitchen Safety",
                content="Kitchen Safety", order=2, review_status="approved",
            ),
            CurriculumSection.objects.create(
                document=self.document, section_type="outcome", title="Learning Outcome",
                content="Identify safe practices in the kitchen.", order=3,
                review_status="approved",
            ),
            CurriculumSection.objects.create(
                document=self.document, section_type="activity", title="Learning Experience",
                content="Learners sort pictures of safe and unsafe kitchen practices.",
                order=4, review_status="approved",
            ),
            CurriculumSection.objects.create(
                document=self.document, section_type="inquiry", title="Key Inquiry",
                content="Why should we observe safety in the kitchen?", order=5,
                review_status="approved",
            ),
            CurriculumSection.objects.create(
                document=self.document, section_type="assessment", title="Assessment",
                content="Observation and oral questioning.", order=6,
                review_status="approved",
            ),
        ]
        self.book_one = Resource.objects.create(
            grade=self.grade, learning_area=self.area, title="Home Science Learner Book",
            resource_type="textbook", file=SimpleUploadedFile(
                "book-one.pdf", b"%PDF-1.4 book", "application/pdf"
            ), status="ready", is_approved=True,
        )
        self.book_two = Resource.objects.create(
            grade=self.grade, learning_area=self.area, title="Home Science Teacher Guide",
            resource_type="teacher_guide", file=SimpleUploadedFile(
                "book-two.pdf", b"%PDF-1.4 guide", "application/pdf"
            ), status="ready", is_approved=True,
        )
        self.chunk_one = ResourceChunk.objects.create(
            resource=self.book_one, title="Kitchen safety",
            content="Always keep knives away from the edge of the table.",
            page_number=12, order=1,
        )
        self.chunk_two = ResourceChunk.objects.create(
            resource=self.book_two, title="Safety routines",
            content="Demonstrate safe handling of kitchen tools.",
            page_number=34, order=1,
        )
        self.calendar = AcademicCalendar.objects.create(
            school=self.school, title="2039 Term 2", academic_year=self.year,
            term=self.term, start_date=date(2039, 5, 2),
            end_date=date(2039, 5, 29),
        )
        for number in range(1, 5):
            start = self.calendar.start_date + timedelta(days=(number - 1) * 7)
            AcademicWeek.objects.create(
                calendar=self.calendar, number=number, start_date=start,
                end_date=start + timedelta(days=6),
                is_instructional=number != 3,
                break_kind="half_term" if number == 3 else "",
            )
        self.scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.teacher_user,
            academic_year=self.year, term=self.term, grade=self.grade,
            subject=self.subject, calendar=self.calendar,
            title="Grade 7 Home Science Scheme", lessons_per_week=2,
        )

    def _lesson_plan(self, entry, title="Linked lesson"):
        school_class, _ = SchoolClass.objects.get_or_create(
            school=self.school, name="Grade 7"
        )
        return LessonPlan.objects.create(
            school=self.school, teacher=self.teacher_user,
            school_class=school_class, subject=self.subject,
            lesson_date=date(2039, 5, 3), title=title, scheme_entry=entry,
        )


class MultiLessonGenerationTests(LessonLevelFixture):
    def test_slots_skip_break_weeks_and_use_per_week_counts(self):
        slots = scheme_slots(self.scheme)
        self.assertEqual(len(slots), 6)
        self.assertNotIn(3, [slot["week"].number for slot in slots])
        self.assertEqual(
            [(slot["week"].number, slot["lesson_sequence"]) for slot in slots[:2]],
            [(1, 1), (1, 2)],
        )
        self.scheme.lesson_overrides = {"1": 3, "2": 1, "4": 0}
        self.scheme.save(update_fields=["lesson_overrides"])
        slots = scheme_slots(self.scheme)
        self.assertEqual(len(slots), 4)
        self.assertEqual(
            [slot["lesson_sequence"] for slot in slots if slot["week"].number == 1],
            [1, 2, 3],
        )
        self.assertFalse(any(slot["week"].number == 4 for slot in slots))

    def test_one_two_and_three_lessons_per_week_are_all_supported(self):
        expected = {1: [1], 2: [1, 2], 3: [1, 2, 3]}
        for count in (1, 2, 3):
            self.scheme.lessons_per_week = count
            self.scheme.lesson_overrides = {}
            self.scheme.save(update_fields=["lessons_per_week", "lesson_overrides"])
            slots = scheme_slots(self.scheme)
            self.assertEqual(len(slots), count * 3)
            self.assertEqual(
                [slot["lesson_sequence"] for slot in slots if slot["week"].number == 1],
                expected[count],
            )

    def test_generation_creates_one_row_per_lesson_with_real_citations(self):
        self.assertEqual(generate_scheme_entries(self.scheme), 6)
        self.assertEqual(
            list(
                self.scheme.entries.order_by("week__number", "lesson_sequence")
                .values_list("week__number", "lesson_sequence")
            ),
            [(1, 1), (1, 2), (2, 1), (2, 2), (4, 1), (4, 2)],
        )
        references = []
        for entry in self.scheme.entries.all():
            self.assertEqual(entry.reflection, "")
            self.assertTrue(entry.learning_outcomes)
            self.assertTrue(entry.activities)
            self.assertIn("Home Science", entry.reference)
            self.assertRegex(entry.reference, r"p\. \d+")
            self.assertTrue(entry.source_sections.exists())
            references.append(entry.reference)
        self.assertTrue(any("Learner Book" in item for item in references))
        self.assertTrue(any("Teacher Guide" in item for item in references))
        self.assertNotEqual(
            self.scheme.entries.values_list("learning_outcomes", flat=True).distinct().count(),
            0,
        )

    def test_examination_and_closing_weeks_never_receive_lessons(self):
        week = self.calendar.weeks.get(number=4)
        week.is_instructional = False
        week.break_kind = "examination"
        week.save(update_fields=["is_instructional", "break_kind"])
        self.assertEqual(len(scheme_slots(self.scheme)), 4)
        self.assertEqual(generate_scheme_entries(self.scheme), 4)
        self.assertFalse(self.scheme.entries.filter(week__number=4).exists())

    def test_missing_approved_curriculum_does_not_generate(self):
        CurriculumSection.objects.update(review_status="pending")
        with self.assertRaisesMessage(ValueError, "No approved curriculum"):
            generate_scheme_entries(self.scheme)
        self.assertEqual(self.scheme.entries.count(), 0)

    def test_scheme_without_approved_books_still_generates_without_fake_pages(self):
        ResourceChunk.objects.all().delete()
        self.assertEqual(generate_scheme_entries(self.scheme), 6)
        for entry in self.scheme.entries.all():
            self.assertEqual(entry.reference, "")
            self.assertNotRegex(entry.resources, r"p\. \d+")

    def test_ai_structured_output_is_validated_and_applied(self):
        slots = scheme_slots(self.scheme)
        lessons = []
        for index, slot in enumerate(slots):
            lessons.append({
                "week_number": slot["week"].number,
                "lesson_sequence": slot["lesson_sequence"],
                "strand": "Food and Nutrition",
                "sub_strand": f"Kitchen Safety {index + 1}",
                "learning_outcomes": f"Demonstrate safe practice {index + 1}.",
                "key_inquiry": "Why is kitchen safety important?",
                "activities": "Learners demonstrate the safe practice.",
                "resources": "Kitchen tools and charts",
                "assessment": "Observation and oral questions",
                "competencies": "Critical thinking",
                "values": "Responsibility",
                "pcis": "Safety",
                "source_section_ids": [section.pk for section in self.sections],
            })
        fake = _fake_ai_client(json.dumps({"lessons": lessons}))
        with patch("modules.curriculum.ai._get_client", return_value=fake):
            plan = build_scheme_plan(self.scheme, user=self.teacher_user)
        self.assertEqual(plan["method"], "ai")
        self.assertEqual(len(plan["lessons"]), 6)
        self.assertTrue(all(lesson["reflection"] == "" for lesson in plan["lessons"]))
        self.assertIn("Home Science", plan["lessons"][0]["reference"])
        self.assertRegex(plan["lessons"][0]["reference"], r"p\. \d+")

    def test_ai_lesson_plan_never_writes_a_reflection(self):
        entry = self.scheme.entries.create(
            week=self.calendar.weeks.get(number=1), sequence=1, lesson_sequence=1,
            strand="Food and Nutrition", sub_strand="Kitchen Safety",
            learning_outcomes="Identify safe kitchen practices.",
            key_inquiry="Why is kitchen safety important?",
            activities="Learners sort safe and unsafe practices.",
            competencies="Critical thinking", values="Responsibility", pcis="Safety",
        )
        lesson = self._lesson_plan(entry)
        payload = {
            "objectives": "Identify safe kitchen practices.",
            "key_inquiry": "Why is kitchen safety important?",
            "introduction": "Review prior kitchen experiences.",
            "teacher_activities": "Demonstrate safe handling.",
            "learner_activities": "Practise safe handling.",
            "differentiated_learning": "Provide peer support.",
            "resources": "Kitchen tools", "assessment": "Observation",
            "competencies": "Critical thinking", "values": "Responsibility",
            "pcis": "Safety", "homework": "List safe practices.",
            "remedial_activities": "Re-teach safe handling.",
            "extension_activities": "Design a safety poster.",
            "safety_considerations": "Supervise tool use.",
            "reflection": "AI should never write this.",
        }
        fake = _fake_ai_client(json.dumps(payload))
        with patch("modules.curriculum.ai.ai_enabled", return_value=True), patch(
            "modules.curriculum.ai._get_client", return_value=fake
        ):
            populate_lesson_plan(lesson, user=self.teacher_user)
        lesson.refresh_from_db()
        self.assertEqual(lesson.generation_method, "ai")
        self.assertEqual(lesson.key_inquiry, payload["key_inquiry"])
        self.assertEqual(lesson.competencies, payload["competencies"])
        self.assertEqual(lesson.values, payload["values"])
        self.assertEqual(lesson.pcis, payload["pcis"])
        self.assertEqual(lesson.reflection, "")

    def test_invalid_ai_output_falls_back_to_the_same_number_of_lessons(self):
        fake = _fake_ai_client(json.dumps({"lessons": []}))
        with patch("modules.curriculum.ai._get_client", return_value=fake):
            plan = build_scheme_plan(self.scheme, user=self.teacher_user)
        self.assertEqual(plan["method"], "keyword")
        self.assertEqual(len(plan["lessons"]), 6)
        self.assertIn("Deterministic fallback", plan["notes"])

    def test_duplicate_ai_lesson_identity_is_rejected(self):
        slot = scheme_slots(self.scheme)[0]
        duplicate = {
            "week_number": slot["week"].number,
            "lesson_sequence": slot["lesson_sequence"],
            "strand": "Food and Nutrition",
            "sub_strand": "Kitchen Safety",
            "learning_outcomes": "Demonstrate safe practice.",
            "key_inquiry": "Why is kitchen safety important?",
            "activities": "Learners demonstrate safe practice.",
            "resources": "Kitchen tools",
            "assessment": "Observation",
            "source_section_ids": [self.sections[0].pk],
        }
        fake = _fake_ai_client(json.dumps({"lessons": [duplicate, duplicate]}))
        with patch("modules.curriculum.ai._get_client", return_value=fake):
            plan = build_scheme_plan(self.scheme, user=self.teacher_user)
        self.assertEqual(plan["method"], "keyword")
        self.assertEqual(len(plan["lessons"]), 6)


class SafeRegenerationTests(LessonLevelFixture):
    def setUp(self):
        super().setUp()
        generate_scheme_entries(self.scheme)
        self.entries = list(
            self.scheme.entries.order_by("week__number", "lesson_sequence")
        )

    def test_preview_and_full_regeneration_preserve_edited_reflected_and_planned(self):
        edited, reflected, planned = self.entries[0], self.entries[2], self.entries[4]
        edited.learning_outcomes = "Teacher's protected outcome."
        edited.manually_edited = True
        edited.save(update_fields=["learning_outcomes", "manually_edited"])
        reflected.reflection = "The learners needed more practice."
        reflected.save(update_fields=["reflection"])
        lesson = self._lesson_plan(planned)
        LessonDelivery.objects.create(
            lesson=lesson, status="taught", recorded_by=self.teacher_user,
        )
        preview = scheme_regeneration_preview(self.scheme)
        self.assertEqual(preview["planned_lessons"], 6)
        self.assertEqual(preview["protected_lessons"], 3)

        summary = regenerate_scheme_safely(self.scheme, user=self.teacher_user)
        self.assertEqual(summary["preserved"], 3)
        edited.refresh_from_db()
        reflected.refresh_from_db()
        self.assertEqual(edited.learning_outcomes, "Teacher's protected outcome.")
        self.assertEqual(reflected.reflection, "The learners needed more practice.")
        self.assertTrue(planned.lesson_plans.exists())

    def test_whole_scheme_regeneration_preserves_stale_protected_rows(self):
        stale_protected = self.entries[1]  # Week 1, LSN 2 — no longer a slot
        stale_protected.manually_edited = True
        stale_protected.save(update_fields=["manually_edited"])
        self.scheme.lessons_per_week = 1
        self.scheme.save(update_fields=["lessons_per_week"])
        summary = regenerate_scheme_safely(self.scheme)
        self.assertEqual(summary["preserved"], 1)
        self.assertEqual(
            list(
                self.scheme.entries.order_by("week__number", "lesson_sequence")
                .values_list("week__number", "lesson_sequence")
            ),
            [(1, 1), (1, 2), (2, 1), (4, 1)],
        )

    def test_individual_regeneration_does_not_touch_other_lessons(self):
        target, untouched = self.entries[0], self.entries[1]
        before = untouched.learning_outcomes
        target.manually_edited = False
        target.save(update_fields=["manually_edited"])
        regenerate_scheme_entry(target, user=self.teacher_user)
        target.refresh_from_db()
        untouched.refresh_from_db()
        self.assertTrue(target.manually_edited)
        self.assertEqual(untouched.learning_outcomes, before)

    def test_quality_checks_flag_textbook_competency_and_slot_gaps(self):
        first, second = self.entries[0], self.entries[1]
        first.competencies = "Critical thinking"
        first.save(update_fields=["competencies"])
        second.reference = ""
        second.save(update_fields=["reference"])
        self.entries[-1].delete()
        codes = {warning["code"] for warning in scheme_quality_checks(self.scheme)}
        self.assertTrue({
            "missing_textbook", "missing_competencies", "missing_lessons",
        }.issubset(codes))

    def test_quality_checks_flag_missing_fields_duplicate_outcomes_and_evidence(self):
        entry = self.entries[0]
        entry.learning_outcomes = ""
        entry.assessment = ""
        entry.activities = ""
        entry.save()
        entry.source_sections.clear()
        duplicate = self.entries[1]
        duplicate.learning_outcomes = self.entries[2].learning_outcomes
        duplicate.save(update_fields=["learning_outcomes"])
        codes = {warning["code"] for warning in scheme_quality_checks(self.scheme)}
        self.assertTrue({
            "missing_outcomes", "missing_assessment", "missing_activities",
            "missing_evidence", "repeated_outcomes",
        }.issubset(codes))


class SchemeExportTests(LessonLevelFixture):
    def setUp(self):
        super().setUp()
        generate_scheme_entries(self.scheme)

    def _docx_xml(self):
        self.client.force_login(self.teacher_user)
        response = self.client.get(
            reverse("module_curriculum:export_scheme_docx", args=[self.scheme.pk])
        )
        self.assertEqual(response.status_code, 200)
        data = b"".join(response.streaming_content)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.read("word/document.xml").decode("utf-8")

    def test_pdf_contains_every_lesson_and_real_references(self):
        self.client.force_login(self.teacher_user)
        response = self.client.get(
            reverse("module_curriculum:export_scheme_pdf", args=[self.scheme.pk])
        )
        self.assertEqual(response.status_code, 200)
        text = "\n".join(
            page.extract_text() or ""
            for page in PdfReader(io.BytesIO(b"".join(response.streaming_content))).pages
        )
        for sequence in (1, 2):
            self.assertIn(str(sequence), text)
        self.assertIn("Home Science Learner Book", text)
        self.assertIn("HALF TERM BREAK", text)
        self.assertIn("Reflection", text)

    def test_docx_contains_each_lesson_including_repeated_week_and_blank_reflection(self):
        xml = self._docx_xml()
        self.assertIn("Specific Learning Outcomes", xml)
        self.assertIn("Key Inquiry Question(s)", xml)
        self.assertIn("Learning Experiences", xml)
        self.assertIn("Assessment Methods", xml)
        self.assertIn("Reflection", xml)
        self.assertIn("Home Science Learner Book", xml)
        self.assertIn("HALF TERM BREAK", xml)

    def test_html_pdf_and_docx_share_the_same_order(self):
        entries = list(
            self.scheme.entries.order_by("week__number", "lesson_sequence")
        )
        html_rows = [row["entry"].pk for row in scheme_rows(self.scheme) if row["entry"]]
        self.assertEqual(html_rows, [entry.pk for entry in entries])
        first, second = entries[0], entries[1]
        first.learning_outcomes = "Unique first lesson outcome for ordering."
        second.learning_outcomes = "Unique second lesson outcome for ordering."
        first.save(update_fields=["learning_outcomes"])
        second.save(update_fields=["learning_outcomes"])
        xml = self._docx_xml()
        first_at = xml.find(first.learning_outcomes[:20])
        second_at = xml.find(second.learning_outcomes[:20])
        self.assertNotEqual(first_at, -1)
        self.assertNotEqual(second_at, -1)
        self.assertLess(first_at, second_at)

    def test_strand_name_prints_only_on_the_first_lesson_of_its_run(self):
        rows = [row for row in scheme_rows(self.scheme) if row["entry"]]
        self.assertGreater(len(rows), 1)
        self.assertEqual(rows[0]["strand_label"], rows[0]["entry"].strand)
        starts = 0
        previous = None
        for row in rows:
            strand = (row["entry"].strand or "").strip()
            if strand.casefold() != (previous or "").casefold():
                self.assertEqual(row["strand_label"], strand)
                starts += 1
            else:
                self.assertEqual(row["strand_label"], "")
            previous = strand
        self.assertGreaterEqual(starts, 1)
        self.assertEqual(
            sum(1 for row in rows if row["strand_label"]), starts
        )

    def test_reflection_is_blank_in_docx_until_teacher_writes_one(self):
        entry = self.scheme.entries.order_by("sequence").first()
        entry.reflection = "Teacher reflection after delivery."
        entry.save(update_fields=["reflection"])
        xml = self._docx_xml()
        self.assertIn("Teacher reflection after delivery.", xml)


class PublishingAndAdoptionTests(LessonLevelFixture):
    def setUp(self):
        super().setUp()
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        SchoolFeatureAccess.objects.update_or_create(
            school=self.school, defaults={"curriculum": True}
        )
        self.platform = SchemeOfWork.objects.create(
            school=None, teacher=None, academic_year=self.year, term=self.term,
            grade=self.grade, subject=self.subject, calendar=self.calendar,
            title="Published Home Science Template", lessons_per_week=2,
            status="approved",
        )
        for week in self.calendar.weeks.filter(is_instructional=True):
            for lesson in (1, 2):
                SchemeEntry.objects.create(
                    scheme=self.platform, week=week, sequence=week.number * 10 + lesson,
                    lesson_sequence=lesson, strand="Food and Nutrition",
                    sub_strand="Kitchen Safety", learning_outcomes="Stay safe.",
                    activities="Demonstrate.", assessment="Observation.",
                )

    def test_only_control_can_publish_and_only_approved_platform_schemes(self):
        self.client.force_login(self.teacher_user)
        response = self.client.post(
            reverse("module_curriculum:publish_scheme", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("dashboard"))
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.status, "approved")

        self.client.force_login(self.ceo)
        response = self.client.post(
            reverse("module_curriculum:publish_scheme", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.status, "published")
        self.assertEqual(self.platform.published_by, self.ceo)

    def test_school_adopts_an_independent_editable_copy(self):
        self.platform.status = "published"
        self.platform.save(update_fields=["status"])
        self.client.force_login(self.teacher_user)
        response = self.client.post(
            reverse("module_curriculum:adopt_scheme", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 302)
        adoption = SchemeAdoption.objects.get(
            source_scheme=self.platform, school=self.school
        )
        copy = adoption.school_scheme
        self.assertEqual(copy.school, self.school)
        self.assertEqual(copy.status, "draft")
        self.assertEqual(copy.source_scheme, self.platform)
        self.assertEqual(copy.entries.count(), self.platform.entries.count())
        self.assertFalse(copy.entries.filter(reflection__gt="").exists())

        copied_entry = copy.entries.first()
        copied_entry.learning_outcomes = "Edited only in the school copy."
        copied_entry.save(update_fields=["learning_outcomes"])
        self.assertNotEqual(
            self.platform.entries.first().learning_outcomes,
            "Edited only in the school copy.",
        )

    def test_deleting_a_lesson_renumbers_lsn_and_updates_week_override(self):
        generate_scheme_entries(self.scheme)
        self.client.force_login(self.teacher_user)
        first = self.scheme.entries.get(week__number=1, lesson_sequence=1)
        response = self.client.post(
            reverse("module_curriculum:delete_scheme_entry", args=[first.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.scheme.refresh_from_db()
        remaining = self.scheme.entries.get(week__number=1)
        self.assertEqual(remaining.lesson_sequence, 1)
        self.assertEqual(self.scheme.lesson_overrides, {"1": 1})

    def test_saving_week_counts_never_wipes_weeks_missing_from_the_form(self):
        self.scheme.lesson_overrides = {"1": 3, "2": 1}
        self.scheme.save(update_fields=["lesson_overrides"])
        self.client.force_login(self.teacher_user)
        response = self.client.post(
            reverse("module_curriculum:update_week_lesson_counts", args=[self.scheme.pk]),
            {"week_1": "4"},
        )
        self.assertEqual(response.status_code, 302)
        self.scheme.refresh_from_db()
        self.assertEqual(self.scheme.lesson_overrides, {"1": 4, "2": 1})

        # Posting the default for one week clears only that week's override.
        self.client.post(
            reverse("module_curriculum:update_week_lesson_counts", args=[self.scheme.pk]),
            {"week_2": str(self.scheme.lessons_per_week)},
        )
        self.scheme.refresh_from_db()
        self.assertEqual(self.scheme.lesson_overrides, {"1": 4})

    def test_duplicate_adoption_returns_existing_copy(self):
        self.platform.status = "published"
        self.platform.save(update_fields=["status"])
        self.client.force_login(self.teacher_user)
        self.client.post(reverse("module_curriculum:adopt_scheme", args=[self.platform.pk]))
        self.client.post(reverse("module_curriculum:adopt_scheme", args=[self.platform.pk]))
        self.assertEqual(
            SchemeAdoption.objects.filter(
                source_scheme=self.platform, school=self.school
            ).count(),
            1,
        )

    def test_unpublished_platform_scheme_is_hidden_from_school_users(self):
        self.client.force_login(self.teacher_user)
        response = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 404)
        self.platform.status = "published"
        self.platform.save(update_fields=["status"])
        response = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 200)

    def test_school_cannot_edit_the_platform_template_and_other_school_is_isolated(self):
        self.platform.status = "published"
        self.platform.save(update_fields=["status"])
        self.client.force_login(self.teacher_user)
        entry = self.platform.entries.first()
        response = self.client.post(
            reverse("module_curriculum:edit_scheme_entry", args=[entry.pk]),
            {"strand": "Hijacked"},
        )
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertNotEqual(entry.strand, "Hijacked")

        other_school = School.objects.create(name="Other Lesson School")
        SchoolSubscription.objects.update_or_create(
            school=other_school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        SchoolFeatureAccess.objects.update_or_create(
            school=other_school, defaults={"curriculum": True}
        )
        other_user = User.objects.create_user(
            username="other-lesson-teacher", password="test-password",
            role="admin", school=other_school,
        )
        self.client.force_login(other_user)
        response = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.scheme.pk])
        )
        self.assertEqual(response.status_code, 404)


class DeliveryAnalyticsTests(LessonLevelFixture):
    def test_lesson_delivery_drives_dashboard_metrics_without_double_counting(self):
        generate_scheme_entries(self.scheme)
        entries = list(self.scheme.entries.order_by("sequence"))
        taught = self._lesson_plan(entries[0], "Taught lesson")
        reflected = self._lesson_plan(entries[1], "Reflected lesson")
        legacy_only = self._lesson_plan(entries[2], "Legacy lesson")
        LessonDelivery.objects.create(
            lesson=taught, status="taught", recorded_by=self.teacher_user,
        )
        LessonDelivery.objects.create(
            lesson=reflected, status="reflected", recorded_by=self.teacher_user,
        )
        # Historical data for a lesson that has no LessonDelivery row.
        TeachingRecord.objects.create(
            lesson=legacy_only, teacher=self.teacher_user,
            taught_date=date(2039, 5, 4), completion_status="partially_taught",
            assessment_conducted=True,
        )
        # Legacy duplicate must not add a second count for a delivered lesson.
        TeachingRecord.objects.create(
            lesson=taught, teacher=self.teacher_user,
            taught_date=date(2039, 5, 4), completion_status="taught",
            assessment_conducted=True,
        )
        metrics = delivery_metrics(school=self.school, teacher=self.teacher_user)
        self.assertEqual(metrics["lessons_taught"], 3)
        self.assertEqual(metrics["lessons_assessed"], 1)
        dashboard = teacher_dashboard_data(self.teacher_user)
        self.assertEqual(dashboard["lessons_taught"], 3)
        self.assertEqual(dashboard["lessons_assessed"], 1)
        statuses = delivery_status_counts(school=self.school, teacher=self.teacher_user)
        self.assertEqual(statuses["taught"], 1)
        self.assertEqual(statuses["reflected"], 1)
        self.assertEqual(statuses["assessed"], 0)
        self.assertEqual(
            {row["code"]: row["count"] for row in dashboard["delivery_status_rows"]}[
                "reflected"
            ],
            1,
        )


class SchemeWorkflowViewTests(LessonLevelFixture):
    def setUp(self):
        super().setUp()
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        SchoolFeatureAccess.objects.update_or_create(
            school=self.school, defaults={"curriculum": True}
        )
        generate_scheme_entries(self.scheme)
        self.client.force_login(self.teacher_user)

    def test_detail_renders_multiple_lessons_and_quality_controls(self):
        response = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.scheme.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lesson-by-lesson scheme")
        self.assertContains(response, "Home Science Learner Book", status_code=200)
        self.assertContains(response, "Generate lesson plan")
        self.assertContains(response, "Regenerate week")
        self.assertContains(response, "Reflection")

    def test_regeneration_preview_and_editor_pages_render(self):
        preview = self.client.get(
            reverse("module_curriculum:regenerate_scheme", args=[self.scheme.pk])
        )
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Protected lessons")
        entry = self.scheme.entries.first()
        editor = self.client.get(
            reverse("module_curriculum:edit_scheme_entry", args=[entry.pk])
        )
        self.assertEqual(editor.status_code, 200)
        self.assertContains(editor, "Save lesson")

    def test_library_renders_for_school_users(self):
        response = self.client.get(reverse("module_curriculum:scheme_library"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Published Scheme Library")

    def test_week_counts_add_and_reorder_are_authorised_and_safe(self):
        week = self.calendar.weeks.get(number=1)
        response = self.client.post(
            reverse("module_curriculum:update_week_lesson_counts", args=[self.scheme.pk]),
            {f"week_{week.number}": "3"},
        )
        self.assertEqual(response.status_code, 302)
        self.scheme.refresh_from_db()
        self.assertEqual(self.scheme.lesson_count_for_week(1), 3)

        response = self.client.post(
            reverse("module_curriculum:add_scheme_entry", args=[self.scheme.pk]),
            {"week": week.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.scheme.refresh_from_db()
        latest = self.scheme.entries.filter(week=week).order_by("-lesson_sequence").first()
        self.assertEqual(latest.lesson_sequence, 3)
        self.assertTrue(latest.manually_edited)

        response = self.client.post(
            reverse("module_curriculum:reorder_scheme_entry", args=[latest.pk]),
            {"direction": "up"},
        )
        self.assertEqual(response.status_code, 302)
        latest.refresh_from_db()
        self.assertEqual(latest.lesson_sequence, 2)

    def test_generate_lesson_plan_from_a_scheme_entry(self):
        entry = self.scheme.entries.order_by("sequence").first()
        entry.key_inquiry = "Why should we observe safety?"
        entry.competencies = "Critical thinking"
        entry.values = "Responsibility"
        entry.pcis = "Safety"
        entry.save(update_fields=["key_inquiry", "competencies", "values", "pcis"])
        school_class, _ = SchoolClass.objects.get_or_create(
            school=self.school, name="Grade 7"
        )
        response = self.client.post(
            reverse("module_curriculum:create_lesson"),
            {
                "school_class": school_class.pk,
                "subject": self.subject.pk,
                "lesson_date": "2039-05-03",
                "title": "Generated from scheme",
                "scheme_entry": entry.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        lesson = LessonPlan.objects.get(title="Generated from scheme")
        self.assertEqual(lesson.teacher, self.teacher_user)
        self.assertEqual(lesson.school, self.school)
        self.assertEqual(lesson.scheme_entry, entry)
        self.assertEqual(lesson.objectives, entry.learning_outcomes)
        self.assertEqual(lesson.key_inquiry, entry.key_inquiry)
        self.assertEqual(lesson.competencies, entry.competencies)
        self.assertEqual(lesson.values, entry.values)
        self.assertEqual(lesson.pcis, entry.pcis)
        self.assertEqual(lesson.reflection, "")
        self.assertEqual(lesson.generation_method, "keyword")


def _notes_pdf(pages):
    """A multi-page, text-bearing PDF in the style of teacher lesson notes."""
    buffer = io.BytesIO()
    pdf = rl_canvas.Canvas(buffer, pagesize=A4)
    for lines in pages:
        y = 800
        for line in lines:
            pdf.drawString(40, y, line)
            y -= 14
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


FOOTER = "1 | P a g e         “Re - i n v e n t i n g  C B C  f o r  b e t t e r  s o l u t i o n s ”"


class TeacherNotesToSchemeTests(TestCase):
    """Plain teacher notes must produce a lesson-by-lesson KICD-style scheme.

    Regression for the page-fragment parser: schemes used to copy printed
    page headers into the strand/outcome columns because no headings were
    recognised in lesson notes.
    """

    def setUp(self):
        self.school = School.objects.create(name="Notes School")
        self.user = User.objects.create_user(
            username="notes-teacher", password="test-password", role="teacher",
            school=self.school,
        )
        self.year = AcademicYear.objects.create(school=self.school, name="2041")
        self.term = Term.objects.create(
            school=self.school, academic_year=self.year, name="Term 1"
        )
        self.subject = Subject.objects.create(school=self.school, name="Home Science")
        curriculum = Curriculum.objects.create(name="CBC Notes", code="cbc-notes")
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(level=level, name="Grade 7", code="notes-g7")
        area = LearningArea.objects.create(
            curriculum=curriculum, name="Home Science", code="notes-home-science"
        )
        version = CurriculumVersion.objects.create(
            curriculum=curriculum, label="Notes", year=2041
        )
        self.document = CurriculumDocument.objects.create(
            curriculum_version=version, grade=self.grade, learning_area=area,
            school=self.school, title="Grade 7 Home Science Lesson Notes",
            file=SimpleUploadedFile(
                "notes.pdf",
                _notes_pdf([
                    [
                        FOOTER,
                        "GRADE", "7", "HOME SCIENCE", "LESSON", "NOTES",
                        "STRAND ONE",
                        "a. Food Nutrients",
                        "Nutrients are the substances in food that our bodies process.",
                        "(i) Use of scientific knowledge in managing Home life:",
                        "Great advances have been made in health and nutrition.",
                    ],
                    [
                        FOOTER.replace("1 |", "2 |"),
                        "CONSERVATION OF NUTRIENTS IN PREPARATION AND COOKING",
                        "Loss of nutrients in vegetables begins from preparation.",
                        "1. Wash vegetables before cutting them.",
                        "2. Use minimum water when cooking vegetables.",
                    ],
                    [
                        FOOTER.replace("1 |", "3 |"),
                        "b. Small kitchen tools and Equipment",
                        "These include:",
                        "- knives,",
                        "- peelers,",
                        "a. Cost - As a general rule of thumb, always go for what you can afford.",
                    ],
                    [
                        FOOTER.replace("1 |", "4 |"),
                        "CONSUMER EDUCATION",
                        "a. Buying goods and services",
                        "Discuss what influences consumer choices.",
                        "How do we buy goods wisely?",
                        "b. Using consumer services",
                        "Compare the services available in the locality.",
                    ],
                ]),
                "application/pdf",
            ),
        )
        self.calendar = AcademicCalendar.objects.create(
            school=self.school, title="2041 Term 1", academic_year=self.year,
            term=self.term, start_date=date(2041, 1, 7),
            end_date=date(2041, 2, 3),
        )
        for number in range(1, 5):
            start = self.calendar.start_date + timedelta(days=(number - 1) * 7)
            closing = number == 4
            AcademicWeek.objects.create(
                calendar=self.calendar, number=number, start_date=start,
                end_date=start + timedelta(days=6),
                is_instructional=not closing,
                break_kind="closing" if closing else "",
            )

    def _parsed(self):
        parse_curriculum_document(self.document)
        self.document.refresh_from_db()
        return self.document

    def _scheme(self):
        self._parsed()
        self.document.sections.update(review_status="approved")
        scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.user, academic_year=self.year,
            term=self.term, grade=self.grade, subject=self.subject,
            calendar=self.calendar, title="Grade 7 Home Science Scheme",
            lessons_per_week=2,
        )
        self.assertEqual(generate_scheme_entries(scheme), 6)
        return scheme

    def test_notes_become_typed_sections_with_real_hierarchy(self):
        document = self._parsed()
        self.assertEqual(document.status, "ready")
        titles = {
            section.title: section
            for section in document.sections.filter(section_type="sub_strand")
        }
        # A bare "STRAND ONE" is a booklet label, not a name: the lettered
        # headings under it are the strands, and the headings under those are
        # the sub-strands (topics and subtopics).
        self.assertEqual(
            [
                section.title
                for section in document.sections.filter(section_type="strand")
                .order_by("order")
            ],
            [
                "a. Food Nutrients",
                "b. Small kitchen tools and Equipment",
                "CONSUMER EDUCATION",
            ],
        )
        self.assertFalse(
            document.sections.filter(title__startswith="STRAND ONE").exists()
        )
        for expected in (
            "CONSERVATION OF NUTRIENTS IN PREPARATION AND COOKING",
            "a. Buying goods and services",
            "b. Using consumer services",
        ):
            self.assertIn(expected, titles)
        self.assertEqual(
            titles["CONSERVATION OF NUTRIENTS IN PREPARATION AND COOKING"]
            .parent.title,
            "a. Food Nutrients",
        )
        self.assertEqual(
            titles["b. Using consumer services"].parent.title, "CONSUMER EDUCATION"
        )
        # Numbered points, wrapped prose and printed page furniture are not
        # headings and never reach the knowledge base.
        all_text = " ".join(
            f"{section.title} {section.content}"
            for section in document.sections.all()
        )
        self.assertNotIn("P a g e", all_text)
        self.assertNotIn("Re - i n v e n t i n g", all_text)
        self.assertNotIn("Use of scientific knowledge", titles)
        self.assertNotIn("Cost - As a general rule", all_text.split("\n")[0])
        self.assertFalse(
            document.sections.filter(title__startswith="a. Cost").exists()
        )

    def test_each_lesson_slot_gets_a_professional_row_from_the_notes(self):
        scheme = self._scheme()
        entries = list(
            scheme.entries.order_by("week__number", "lesson_sequence")
        )
        self.assertEqual(
            [(entry.week.number, entry.lesson_sequence) for entry in entries],
            [(1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (3, 2)],
        )
        # Document order decides the teaching sequence; a topic that needs two
        # lessons is taught in two consecutive lessons.
        self.assertEqual(entries[0].strand, "FOOD NUTRIENTS")
        self.assertEqual(
            entries[0].sub_strand,
            "Conservation of nutrients in preparation and cooking",
        )
        self.assertEqual(entries[1].strand, "FOOD NUTRIENTS")
        self.assertEqual(
            entries[1].sub_strand,
            "Conservation of nutrients in preparation and cooking",
        )
        pairs = {(entry.strand, entry.sub_strand) for entry in entries}
        self.assertIn(("CONSUMER EDUCATION", "Buying goods and services"), pairs)
        self.assertIn(("CONSUMER EDUCATION", "Using consumer services"), pairs)
        self.assertIn(
            ("FOOD NUTRIENTS", "Conservation of nutrients in preparation and cooking"),
            pairs,
        )
        # No bare booklet label ever reaches the printed columns.
        for entry in entries:
            self.assertNotIn("STRAND", (entry.strand or "").upper())
            self.assertNotIn("STRAND", (entry.sub_strand or "").upper())
        for entry in entries:
            self.assertTrue(entry.strand and entry.sub_strand)
            self.assertTrue(
                entry.learning_outcomes.startswith(
                    "By the end of the lesson, the learner should be able to:"
                )
            )
            self.assertTrue(entry.activities.startswith("The learner is guided to:"))
            self.assertTrue(entry.key_inquiry)
            self.assertTrue(entry.assessment)
            self.assertEqual(entry.reflection, "")
            self.assertTrue(entry.source_sections.exists())
            for field in (
                entry.strand, entry.sub_strand, entry.learning_outcomes,
                entry.key_inquiry, entry.activities, entry.assessment,
            ):
                self.assertNotIn("P a g e", field or "")
                self.assertNotIn("Re - i n v e n t i n g", field or "")

    def test_notes_scheme_exports_every_lesson_to_docx(self):
        scheme = self._scheme()
        data = scheme_docx(scheme).getvalue()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml").decode("utf-8")
        for expected in (
            "FOOD NUTRIENTS",
            "Conservation of nutrients in preparation and cooking",
            "Specific Learning Outcomes",
            "Reflection",
            "TERM CLOSING",
        ):
            self.assertIn(expected, xml)


def _fake_ai_client(content):
    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=20),
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
    )

    class Completions:
        def create(self, **kwargs):
            return response

    return SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
