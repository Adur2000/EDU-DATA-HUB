import io
from datetime import date, time as datetime_time, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfWriter

from results.models import (
    AcademicYear, School, SchoolClass, SchoolFeatureAccess, SchoolSubscription,
    Subject, Teacher, Term, User,
)

from .models import (
    AcademicCalendar, AcademicWeek, CalendarAdoption, CalendarDraft,
    CalendarDraftRow, Curriculum, CurriculumAdoption,
    CurriculumDocument, CurriculumLevel, CurriculumSection, CurriculumVersion,
    Grade, LearningArea, LessonDelivery, LessonPlan, Resource, SchemeEntry,
    SchemeOfWork,
)
from .services import (
    build_draft_calendar, generate_calendar_weeks, generate_scheme_entries,
    parse_curriculum_document,
)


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
            content="Numbers", order=1, review_status="approved",
        )
        CurriculumSection.objects.create(
            document=self.document, section_type="outcome", title="Learning Outcome",
            content="Represent fractions using concrete materials.", order=2,
            review_status="approved",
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


class CurriculumPermissionTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Permission Test School")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={
                "end_date": date.today() + timedelta(days=30),
                "is_active": True,
            },
        )
        self.feature = SchoolFeatureAccess.objects.create(
            school=self.school, curriculum=True
        )
        self.year = AcademicYear.objects.create(school=self.school, name="2028")
        self.term = Term.objects.create(
            school=self.school, academic_year=self.year, name="Term 1"
        )
        self.subject = Subject.objects.create(school=self.school, name="Science")
        self.school_class = SchoolClass.objects.create(
            school=self.school, name="Grade 6"
        )
        curriculum = Curriculum.objects.create(name="CBC", code="permission-cbc")
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(
            level=level, name="Grade 6", code="grade-6"
        )
        self.teacher_user = User.objects.create_user(
            username="teacher-one", password="test-password", role="teacher",
            school=self.school, email="teacher-one@example.test",
        )
        self.other_user = User.objects.create_user(
            username="teacher-two", password="test-password", role="teacher",
            school=self.school, email="teacher-two@example.test",
        )
        self.teacher = Teacher.objects.create(
            school=self.school, user=self.teacher_user,
            email=self.teacher_user.email, full_name="Teacher One",
        )
        self.other_teacher = Teacher.objects.create(
            school=self.school, user=self.other_user,
            email=self.other_user.email, full_name="Teacher Two",
        )
        self.teacher.teacherpermission.can_access_curriculum = True
        self.teacher.teacherpermission.save(update_fields=["can_access_curriculum"])
        self.other_teacher.teacherpermission.can_access_curriculum = True
        self.other_teacher.teacherpermission.save(update_fields=["can_access_curriculum"])
        self.own_scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.teacher_user,
            academic_year=self.year, term=self.term, grade=self.grade,
            subject=self.subject, title="My Science Scheme",
        )
        self.other_scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.other_user,
            academic_year=self.year, term=self.term, grade=self.grade,
            subject=self.subject, title="Other Science Scheme",
        )
        self.lesson = LessonPlan.objects.create(
            school=self.school, teacher=self.teacher_user,
            school_class=self.school_class, subject=self.subject,
            lesson_date=date.today(), title="Science Lesson",
        )

    def test_teacher_requires_explicit_curriculum_permission(self):
        self.teacher.teacherpermission.can_access_curriculum = False
        self.teacher.teacherpermission.save(update_fields=["can_access_curriculum"])
        self.client.force_login(self.teacher_user)
        response = self.client.get(reverse("module_curriculum:teacher_dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_teacher_dashboard_is_available_with_permission(self):
        self.client.force_login(self.teacher_user)
        response = self.client.get(reverse("module_curriculum:teacher_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Teacher Curriculum Dashboard")

    def test_teacher_cannot_open_another_teachers_scheme(self):
        self.client.force_login(self.teacher_user)
        own_response = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.own_scheme.pk])
        )
        other_response = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.other_scheme.pk])
        )
        self.assertEqual(own_response.status_code, 200)
        self.assertEqual(other_response.status_code, 404)

    def test_school_feature_switch_blocks_teacher(self):
        self.feature.curriculum = False
        self.feature.save(update_fields=["curriculum"])
        self.client.force_login(self.teacher_user)
        response = self.client.get(reverse("module_curriculum:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_school_admin_can_open_school_dashboard(self):
        admin = User.objects.create_user(
            username="school-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.client.force_login(admin)
        response = self.client.get(reverse("module_curriculum:school_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "School Curriculum Dashboard")

    def test_control_tower_can_open_global_dashboard_without_school(self):
        ceo = User.objects.create_user(
            username="control-tower", password="test-password", role="ceo"
        )
        self.client.force_login(ceo)
        response = self.client.get(reverse("module_curriculum:control_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Control Tower Curriculum Dashboard")

    def test_teacher_cannot_grant_themselves_curriculum_management(self):
        self.client.force_login(self.teacher_user)
        response = self.client.post(
            reverse("bulk_update_teacher_permissions"),
            {f"curriculum_manage_t_{self.teacher.pk}": "on"},
        )
        self.assertEqual(response.status_code, 302)

    def test_tenant_isolation_on_new_endpoints(self):
        """A teacher from another school cannot touch this school's data."""
        other_school = School.objects.create(name="Other School")
        other_user = User.objects.create_user(
            username="other-school-teacher", password="test-password",
            role="teacher", school=other_school, email="ost@example.test",
        )
        other_teacher = Teacher.objects.create(
            school=other_school, user=other_user,
            email=other_user.email, full_name="Other Teacher",
        )
        other_teacher.teacherpermission.can_access_curriculum = True
        other_teacher.teacherpermission.save(update_fields=["can_access_curriculum"])
        self.client.force_login(other_user)
        self.assertEqual(
            self.client.get(
                reverse("module_curriculum:scheme_detail", args=[self.own_scheme.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("module_curriculum:lesson_detail", args=[self.lesson.pk])
            ).status_code,
            404,
        )


class ControlTowerCentreTests(TestCase):
    """Control Tower centre tabs, human review gate, resources, adoption."""

    def setUp(self):
        self.school = School.objects.create(name="Centre School")
        self.ceo = User.objects.create_user(
            username="centre-ceo", password="test-password", role="ceo"
        )
        self.teacher_user = User.objects.create_user(
            username="centre-teacher", password="test-password", role="teacher",
            school=self.school, email="ct@example.test",
        )
        self.teacher = Teacher.objects.create(
            school=self.school, user=self.teacher_user,
            email=self.teacher_user.email, full_name="Centre Teacher",
        )
        self.teacher.teacherpermission.can_access_curriculum = True
        self.teacher.teacherpermission.save(update_fields=["can_access_curriculum"])
        curriculum = Curriculum.objects.create(name="CBC", code="centre-cbc")
        self.version = CurriculumVersion.objects.create(
            curriculum=curriculum, label="Official", year=2027
        )
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(level=level, name="Grade 7", code="grade-7")
        area = LearningArea.objects.create(curriculum=curriculum, name="Science", code="sci")
        self.document = CurriculumDocument.objects.create(
            curriculum_version=self.version, grade=self.grade, learning_area=area,
            title="Grade 7 Science Design",
            file=SimpleUploadedFile("design.pdf", b"%PDF-1.4\n", "application/pdf"),
            uploaded_by=self.ceo,
        )

    def _login_ceo(self):
        self.client.force_login(self.ceo)

    def test_centre_renders_every_tab_for_control_tower(self):
        self._login_ceo()
        for tab in ["library", "versions", "documents", "resources", "calendars", "review", "adoption"]:
            with self.subTest(tab=tab):
                response = self.client.get(
                    reverse("module_curriculum:control_centre_tab", args=[tab])
                )
                self.assertEqual(response.status_code, 200)

    def test_teacher_cannot_open_control_centre(self):
        self.client.force_login(self.teacher_user)
        response = self.client.get(reverse("module_curriculum:control_centre"))
        self.assertEqual(response.status_code, 302)

    def test_unapproved_sections_are_hidden_from_retrieval_and_search(self):
        from .services import retrieve_sections

        section = CurriculumSection.objects.create(
            document=self.document, section_type="outcome",
            title="Photosynthesis outcome",
            content="Explain photosynthesis in plants.", order=1,
        )
        self.document.status = "ready"
        self.document.save(update_fields=["status"])
        # Pending sections never enter planning retrieval…
        self.assertEqual(retrieve_sections(self.grade, "Science"), [])
        # …nor global search.
        self.client.force_login(self.teacher_user)
        response = self.client.get(reverse("module_curriculum:search"), {"q": "photosynthesis"})
        self.assertNotContains(response, "Photosynthesis outcome")
        # After Control Tower approval they do.
        section.review_status = "approved"
        section.save(update_fields=["review_status"])
        self.assertEqual(len(retrieve_sections(self.grade, "Science")), 1)
        response = self.client.get(reverse("module_curriculum:search"), {"q": "photosynthesis"})
        self.assertContains(response, "Photosynthesis outcome")

    def test_section_review_actions(self):
        section = CurriculumSection.objects.create(
            document=self.document, section_type="strand", title="Living things",
            content="Living things and their environment.", order=1,
        )
        self._login_ceo()
        response = self.client.post(
            reverse("module_curriculum:section_review_action", args=[section.pk]),
            {"action": "approve"},
        )
        self.assertEqual(response.status_code, 302)
        section.refresh_from_db()
        self.assertEqual(section.review_status, "approved")
        self.assertEqual(section.reviewed_by, self.ceo)
        # Bulk reject sweeps only PENDING sections; approved ones stay.
        second = CurriculumSection.objects.create(
            document=self.document, section_type="content", title="Extra",
            content="Extra content", order=2,
        )
        self.client.post(
            reverse("module_curriculum:bulk_review_action", args=[self.document.pk]),
            {"action": "reject"},
        )
        section.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(section.review_status, "approved")
        self.assertEqual(second.review_status, "rejected")

    def test_resource_upload_requires_approval_before_use(self):
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        stream = io.BytesIO()
        writer.write(stream)
        self._login_ceo()
        subject = Subject.objects.create(school=self.school, name="Science")
        response = self.client.post(
            reverse("module_curriculum:upload_resource"),
            {
                "title": "Grade 7 Science Textbook",
                "resource_type": "textbook",
                "grade": self.grade.pk,
                "subject": subject.pk,
                "file": SimpleUploadedFile("book.pdf", stream.getvalue(), "application/pdf"),
            },
        )
        self.assertEqual(response.status_code, 302)
        resource = Resource.objects.get(title="Grade 7 Science Textbook")
        self.assertEqual(resource.status, "ready")
        self.assertFalse(resource.is_approved)  # uploaded != approved
        # Not approved -> not retrievable for planning.
        from .services import retrieve_resource_chunks
        self.assertEqual(retrieve_resource_chunks(self.grade, "Science"), [])
        # Approve -> retrievable.
        self.client.post(
            reverse("module_curriculum:resource_action", args=[resource.pk]),
            {"action": "approve"},
        )
        resource.refresh_from_db()
        self.assertTrue(resource.is_approved)
        self.assertEqual(len(retrieve_resource_chunks(self.grade, "Science")), resource.chunks.count())

    def test_version_publish_and_school_adoption(self):
        year = AcademicYear.objects.create(school=self.school, name="2027")
        term = Term.objects.create(school=self.school, academic_year=year, name="Term 1")
        calendar = AcademicCalendar.objects.create(
            school=self.school, title="2027 Term 1", academic_year=year,
            term=term, start_date=date(2027, 1, 4), end_date=date(2027, 1, 15),
        )
        self._login_ceo()
        self.client.post(
            reverse("module_curriculum:version_action", args=[self.version.pk]),
            {"action": "publish"},
        )
        self.client.post(
            reverse("module_curriculum:calendar_action", args=[calendar.pk]),
            {"action": "publish"},
        )
        self.version.refresh_from_db()
        calendar.refresh_from_db()
        self.assertEqual(self.version.status, "published")
        self.assertEqual(calendar.status, "published")
        self.assertEqual(calendar.weeks.count(), 2)
        # School admin adopts both.
        admin = User.objects.create_user(
            username="centre-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.client.force_login(admin)
        response = self.client.post(
            reverse("module_curriculum:adopt_content"),
            {"curriculum_version": self.version.pk, "calendar": calendar.pk},
        )
        self.assertEqual(response.status_code, 302)
        adoption = CurriculumAdoption.objects.get(school=self.school)
        self.assertEqual(adoption.curriculum_version, self.version)
        calendar_adoption = CalendarAdoption.objects.get(school=self.school)
        self.assertEqual(calendar_adoption.calendar, calendar)

    def test_mark_taught_records_lesson_delivery_lifecycle(self):
        """mark_taught drives the LessonDelivery lifecycle (plan -> ready ->
        taught -> reflected -> assessed) instead of a flat teaching record."""
        from .analytics import lesson_delivery_status_counts

        subject = Subject.objects.create(school=self.school, name="Biology")
        school_class = SchoolClass.objects.create(school=self.school, name="Grade 7 East")
        lesson = LessonPlan.objects.create(
            school=self.school, teacher=self.teacher_user,
            school_class=school_class, subject=subject,
            lesson_date=date.today(), title="Photosynthesis intro",
        )
        self.client.force_login(self.teacher_user)
        response = self.client.post(
            reverse("module_curriculum:mark_taught", args=[lesson.pk]),
            {
                "status": "taught",
                "actual_date": date.today().isoformat(),
                "duration_minutes": "40",
                "coverage_percent": "80",
                "reflection": "Practical went well.",
                "follow_up_required": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        delivery = LessonDelivery.objects.get(lesson=lesson)
        self.assertEqual(delivery.status, "taught")
        self.assertEqual(delivery.coverage_percent, 80)
        self.assertEqual(delivery.actual_duration_minutes, 40)
        self.assertEqual(delivery.planned_date, lesson.lesson_date)
        self.assertTrue(delivery.follow_up_required)
        self.assertEqual(delivery.recorded_by, self.teacher_user)
        # Delivery analytics see the taught lesson.
        counts = lesson_delivery_status_counts(school=self.school)
        self.assertEqual(counts["taught"], 1)
        # Lifecycle enforcement: taught -> assessed skips reflection and is blocked.
        response = self.client.post(
            reverse("module_curriculum:mark_taught", args=[lesson.pk]),
            {"status": "assessed"},
        )
        self.assertEqual(response.status_code, 302)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "taught")

    def test_weekly_planner_uses_existing_timetable(self):
        from results.models import SchoolClass as SC, Stream, Subject as Sub, Teacher as T
        from results.models import TimeSlot, Timetable

        subject = Subject.objects.create(school=self.school, name="Mathematics")
        school_class = SchoolClass.objects.create(school=self.school, name="Grade 8")
        stream = Stream.objects.create(school=self.school, name="East", school_class=school_class) if hasattr(Stream, "school_class") else Stream.objects.create(school=self.school, name="East")
        teacher = self.teacher  # reuse setUp teacher (User has one Teacher row)
        year = AcademicYear.objects.create(school=self.school, name="2027")
        term = Term.objects.create(school=self.school, academic_year=year, name="Term 1")
        calendar = AcademicCalendar.objects.create(
            school=self.school, title="2027 T1", academic_year=year, term=term,
            start_date=date(2027, 1, 4), end_date=date(2027, 1, 8),
        )
        generate_calendar_weeks(calendar)
        CalendarAdoption.objects.create(school=self.school, calendar=calendar)
        slot = TimeSlot.objects.create(
            school=self.school, day="Monday", start_time=datetime_time(9, 0),
            end_time=datetime_time(9, 40),
        )
        Timetable.objects.create(
            school=self.school, class_obj=school_class, stream=stream,
            subject=subject, teacher=teacher, timeslot=slot,
        )
        self.client.force_login(self.teacher_user)
        response = self.client.get(reverse("module_curriculum:weekly_planner"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Mathematics")

    def test_regenerate_single_entry_keeps_rest_of_scheme(self):
        year = AcademicYear.objects.create(school=self.school, name="2027")
        term = Term.objects.create(school=self.school, academic_year=year, name="Term 1")
        subject = Subject.objects.create(school=self.school, name="Science")
        CurriculumSection.objects.create(
            document=self.document, section_type="outcome",
            title="Classify living things",
            content="Classify organisms into kingdoms.", order=1,
            review_status="approved",
        )
        self.document.status = "ready"
        self.document.save(update_fields=["status"])
        scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.teacher_user,
            academic_year=year, term=term, grade=self.grade,
            subject=subject, title="Science Scheme",
        )
        entry_one = SchemeEntry.objects.create(
            scheme=scheme, sequence=1, strand="Living things",
            learning_outcomes="Old outcome one",
        )
        entry_two = SchemeEntry.objects.create(
            scheme=scheme, sequence=2, strand="Living things",
            learning_outcomes="Old outcome two",
        )
        self.client.force_login(self.teacher_user)
        response = self.client.post(
            reverse("module_curriculum:regenerate_entry", args=[entry_one.pk])
        )
        self.assertEqual(response.status_code, 302)
        entry_one.refresh_from_db()
        entry_two.refresh_from_db()
        self.assertEqual(entry_one.learning_outcomes, "Classify organisms into kingdoms.")
        self.assertEqual(entry_two.learning_outcomes, "Old outcome two")  # untouched

class CurriculumWorkflowTests(CurriculumPermissionTests):
    """Permission-flow tests that follow the Control Tower suite.

    Subclassing keeps the original fixture (school, teachers, schemes,
    lesson) without duplicating setUp; Django runs each inherited test
    once per class so coverage is unchanged.
    """

    def test_admin_can_grant_rendered_curriculum_permissions(self):
        permission = self.teacher.teacherpermission
        permission.can_access_curriculum = False
        permission.can_view_results = True
        permission.save()
        admin = User.objects.create_user(
            username="permission-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.client.force_login(admin)
        self.client.post(
            reverse("bulk_update_teacher_permissions"),
            {
                f"curriculum_t_{self.teacher.pk}": "on",
                f"curriculum_manage_t_{self.teacher.pk}": "on",
                f"results_t_{self.teacher.pk}": "on",
            },
        )
        permission.refresh_from_db()
        self.assertTrue(permission.can_access_curriculum)
        self.assertTrue(permission.can_manage_curriculum)
        self.assertTrue(permission.can_view_results)

    def test_matching_email_does_not_inherit_teacher_permission(self):
        impostor = User.objects.create_user(
            username="email-impostor", password="test-password", role="student",
            school=self.school, email=self.teacher_user.email,
        )
        self.client.force_login(impostor)
        response = self.client.get(reverse("module_curriculum:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_changed_email_is_not_bound_when_admin_saves_permissions(self):
        unlinked = Teacher.objects.create(
            school=self.school, email="privileged@example.test",
            full_name="Unlinked Privileged Teacher",
        )
        unlinked.teacherpermission.can_access_curriculum = True
        unlinked.teacherpermission.can_manage_curriculum = True
        unlinked.teacherpermission.save()
        attacker = User.objects.create_user(
            username="email-attacker", password="test-password", role="teacher",
            school=self.school, email="other@example.test",
        )
        attacker.email = unlinked.email
        attacker.save(update_fields=["email"])
        admin = User.objects.create_user(
            username="binding-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.client.force_login(admin)
        self.client.post(
            reverse("bulk_update_teacher_permissions"),
            {
                f"curriculum_t_{unlinked.pk}": "on",
                f"curriculum_manage_t_{unlinked.pk}": "on",
            },
        )
        unlinked.refresh_from_db()
        self.assertIsNone(unlinked.user_id)
        self.client.force_login(attacker)
        response = self.client.get(reverse("module_curriculum:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_teacher_cannot_create_lesson_from_another_teachers_entry(self):
        other_entry = SchemeEntry.objects.create(
            scheme=self.other_scheme, sequence=1, learning_outcomes="Private plan",
        )
        before = LessonPlan.objects.count()
        self.client.force_login(self.teacher_user)
        self.client.post(
            reverse("module_curriculum:create_lesson"),
            {
                "school_class": self.school_class.pk,
                "subject": self.subject.pk,
                "lesson_date": date.today().isoformat(),
                "title": "Copied lesson",
                "scheme_entry": other_entry.pk,
                "timetable": "",
            },
        )
        self.assertEqual(LessonPlan.objects.count(), before)

    def test_scheme_approval_transitions_preserve_approved_state(self):
        self.client.force_login(self.teacher_user)
        self.client.post(
            reverse(
                "module_curriculum:update_scheme_status",
                args=[self.own_scheme.pk],
            ),
            {"status": "submitted"},
        )
        self.own_scheme.refresh_from_db()
        self.assertEqual(self.own_scheme.status, "submitted")

        admin = User.objects.create_user(
            username="approval-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.client.force_login(admin)
        self.client.post(
            reverse(
                "module_curriculum:update_scheme_status",
                args=[self.own_scheme.pk],
            ),
            {"status": "approved"},
        )
        self.own_scheme.refresh_from_db()
        self.assertEqual(self.own_scheme.status, "approved")
        self.assertEqual(self.own_scheme.approved_by, admin)
        self.assertIsNotNone(self.own_scheme.approved_at)

        self.client.force_login(self.teacher_user)
        self.client.post(
            reverse(
                "module_curriculum:update_scheme_status",
                args=[self.own_scheme.pk],
            ),
            {"status": "submitted"},
        )
        self.own_scheme.refresh_from_db()
        self.assertEqual(self.own_scheme.status, "approved")
        self.assertEqual(self.own_scheme.approved_by, admin)

    def test_lesson_rejection_requires_reason_and_resubmit_clears_it(self):
        self.client.force_login(self.teacher_user)
        status_url = reverse(
            "module_curriculum:update_lesson_status", args=[self.lesson.pk]
        )
        self.client.post(status_url, {"status": "submitted"})
        admin = User.objects.create_user(
            username="lesson-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.client.force_login(admin)
        self.client.post(status_url, {"status": "rejected"})
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, "submitted")
        self.client.post(
            status_url,
            {"status": "rejected", "rejection_reason": "Add assessment detail."},
        )
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, "rejected")
        self.assertEqual(self.lesson.rejection_reason, "Add assessment detail.")

        self.client.force_login(self.teacher_user)
        self.client.post(status_url, {"status": "submitted"})
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, "submitted")
        self.assertEqual(self.lesson.rejection_reason, "")

    def test_manager_author_can_submit_own_draft(self):
        admin = User.objects.create_user(
            username="author-admin", password="test-password", role="admin",
            school=self.school,
        )
        scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=admin, academic_year=self.year,
            term=self.term, grade=self.grade, subject=self.subject,
            title="Admin-authored scheme",
        )
        self.client.force_login(admin)
        self.client.post(
            reverse("module_curriculum:update_scheme_status", args=[scheme.pk]),
            {"status": "submitted"},
        )
        scheme.refresh_from_db()
        self.assertEqual(scheme.status, "submitted")

class SchemeBreakWeekTests(TestCase):
    """Break weeks from the uploaded calendar (half-term / holiday / closing)
    render as full-width rows aligned 1:1 with the calendar, lesson content is
    only distributed across instructional weeks, and the PDF/DOCX use the new
    10-column layout ending in Reflection."""

    CALENDAR_HTML = (
        "<html><body><p>"
        "Term 1 January 4, 2027 April 16, 2027 14 Weeks<br/>"
        "Term 1 Half-Term February 8, 2027 February 12, 2027<br/>"
        "April Holidays April 5, 2027 April 9, 2027<br/>"
        "Closing April 16, 2027"
        "</p></body></html>"
    )

    def setUp(self):
        from xhtml2pdf import pisa

        self.school = School.objects.create(name="Break Week School")
        self.user = User.objects.create_superuser(
            username="break-admin", password="safe-test-password"
        )
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        SchoolFeatureAccess.objects.create(school=self.school, curriculum=True)
        self.year = AcademicYear.objects.create(school=self.school, name="2027")
        self.term = Term.objects.create(
            school=self.school, academic_year=self.year, name="Term 1"
        )
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        curriculum = Curriculum.objects.create(name="CBC", code="cbc-brk")
        version = CurriculumVersion.objects.create(
            curriculum=curriculum, label="Official", year=2027
        )
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(
            level=level, name="Grade 5", code="grade-5-brk"
        )
        area = LearningArea.objects.create(
            curriculum=curriculum, name="Mathematics", code="math-brk"
        )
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
        parse_curriculum_document(self.document)
        CurriculumSection.objects.create(
            document=self.document, section_type="strand", title="Numbers",
            content="Numbers", order=1, review_status="approved",
        )
        CurriculumSection.objects.create(
            document=self.document, section_type="outcome", title="Learning Outcome",
            content="Represent fractions using concrete materials.",
            order=2, review_status="approved",
        )
        self.document.status = "ready"
        self.document.save()

        pdf = io.BytesIO()
        pisa.CreatePDF(self.CALENDAR_HTML, dest=pdf)
        self.source = AcademicCalendar.objects.create(
            school=self.school, title="2027 Calendar",
            start_date=date(2027, 1, 4), end_date=date(2027, 4, 16),
            source_document=SimpleUploadedFile(
                "calendar.pdf", pdf.getvalue(), "application/pdf"
            ),
            uploaded_by=self.user,
        )

    def _parsed_calendar(self):
        from .services import parse_calendar_document

        calendars = parse_calendar_document(self.source)
        self.assertEqual(len(calendars), 1)
        return calendars[0]

    def _scheme_for(self, calendar):
        scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.user, academic_year=self.year,
            term=self.term, grade=self.grade, subject=self.subject,
            calendar=calendar, title="Break-aware scheme",
        )
        generate_scheme_entries(scheme)
        return scheme

    def test_calendar_flags_half_term_holiday_and_closing_weeks(self):
        calendar = self._parsed_calendar()
        weeks = list(calendar.weeks.all())
        self.assertEqual(len(weeks), 15)  # Jan 4 – Apr 16 2027
        by_kind = {w.break_kind: w for w in weeks if w.break_kind}
        self.assertEqual(set(by_kind), {"half_term", "holiday", "closing"})
        self.assertEqual(by_kind["half_term"].start_date, date(2027, 2, 8))
        self.assertEqual(by_kind["holiday"].start_date, date(2027, 4, 5))
        self.assertEqual(by_kind["closing"].end_date, date(2027, 4, 16))
        for week in by_kind.values():
            self.assertFalse(week.is_instructional)
            self.assertTrue(week.is_break)

    def test_generation_skips_break_weeks_and_rows_stay_aligned(self):
        from .services import scheme_rows

        calendar = self._parsed_calendar()
        scheme = self._scheme_for(calendar)
        weeks = list(calendar.weeks.all())
        break_weeks = [w for w in weeks if w.is_break]
        teaching_weeks = [w for w in weeks if not w.is_break]

        created = scheme.entries.count()
        self.assertEqual(created, len(teaching_weeks))
        self.assertEqual(
            list(scheme.entries.values_list("week_id", flat=True)),
            [w.pk for w in teaching_weeks],
        )
        self.assertFalse(
            scheme.entries.filter(week_id__in=[w.pk for w in break_weeks]).exists()
        )

        rows = scheme_rows(scheme)
        self.assertEqual(len(rows), len(weeks))
        self.assertEqual(
            [r["kind"] for r in rows].count("break"), len(break_weeks)
        )
        for index, week in enumerate(weeks):
            row = rows[index]
            self.assertEqual(row["week"], week)
            if week.is_break:
                self.assertEqual(row["kind"], "break")
                self.assertIsNone(row["entry"])
            else:
                self.assertEqual(row["kind"], "lesson")
                self.assertEqual(row["entry"].week, week)

    def test_pdf_export_uses_new_layout_with_break_rows(self):
        from pypdf import PdfReader

        calendar = self._parsed_calendar()
        scheme = self._scheme_for(calendar)
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("module_curriculum:export_scheme_pdf", args=[scheme.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("application/pdf"))
        pdf_bytes = b"".join(response.streaming_content)
        text = "\n".join(
            page.extract_text() or ""
            for page in PdfReader(io.BytesIO(pdf_bytes)).pages
        )
        # Header cells wrap across lines in extraction; compare on one line.
        flat = " ".join(text.split())
        for label in (
            "Lesson Learning outcomes", "Learning Experience",
            "Key Inquiry Question(s)", "Learning Resources",
            "Assessment Methods", "Reflection",
        ):
            self.assertIn(label, flat)
        self.assertIn("HALF TERM BREAK", flat)
        self.assertIn("HOLIDAY", flat)
        self.assertIn("TERM CLOSING", flat)
        # The old final column (textbook reference) is gone.
        self.assertNotRegex(flat, r"\bRef\b")

    def test_pdf_export_survives_a_scheme_without_teacher(self):
        """Schemes created by an admin (no teacher FK) must not 500 — the
        NAME header lookup crashed on None (seen in live preview logs)."""
        calendar = self._parsed_calendar()
        scheme = self._scheme_for(calendar)
        scheme.teacher = None
        scheme.save(update_fields=["teacher"])
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("module_curriculum:export_scheme_pdf", args=[scheme.pk])
        )
        self.assertEqual(response.status_code, 200)
        # The detail page also renders without a teacher.
        page = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[scheme.pk])
        )
        self.assertEqual(page.status_code, 200)

    def test_reflection_can_be_saved_for_an_entry(self):
        calendar = self._parsed_calendar()
        scheme = self._scheme_for(calendar)
        entry = scheme.entries.first()
        self.assertIsNotNone(entry)
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("module_curriculum:update_entry_reflection", args=[entry.pk]),
            {"reflection": "Learners struggled with naming; revisit next week."},
        )
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(
            entry.reflection, "Learners struggled with naming; revisit next week."
        )


class ManualCalendarTests(TestCase):
    """Control Tower enters the TERMS DATE table manually (no PDF upload):
    picture-style rows, year at the top, build academic weeks with break
    flags, amend/delete rows, and export Word + PDF."""

    def setUp(self):
        self.ctl = User.objects.create_superuser(
            username="manual-cal-admin", password="safe-test-password"
        )
        self.client.force_login(self.ctl)

    def _create(self, year="2026"):
        response = self.client.post(
            reverse("module_curriculum:manual_calendar"),
            {"action": "create", "year": year},
        )
        self.assertEqual(response.status_code, 302)
        return CalendarDraft.objects.get(pk=response.url.split("draft=")[-1])

    def _payload(self, draft, action="save", dates=None, overrides=None):
        dates = dates or {}
        overrides = overrides or {}
        rows = list(draft.rows.all())
        payload = {
            "action": action,
            "draft": str(draft.pk),
            "year": "2026",
            "title": overrides.get("title", ""),
            "label": [], "kind": [], "opening": [], "closing": [], "row_id": [],
        }
        for index, row in enumerate(rows):
            opening, closing = dates.get(index, ("", ""))
            payload["label"].append(overrides.get(index, row.label))
            payload["kind"].append(row.kind)
            payload["opening"].append(opening)
            payload["closing"].append(closing)
            payload["row_id"].append(str(row.pk))
        return payload

    def test_create_prefills_the_official_table_structure(self):
        draft = self._create()
        self.assertEqual(draft.year, 2026)
        self.assertEqual(
            list(draft.rows.values_list("label", flat=True)),
            [
                "Term I", "Half term", "April Holiday", "Term II", "Half term",
                "August Holiday", "Term III", "KPLEA", "KILEA",
                "KJSEA & KPLEA", "KCSE", "December Holiday",
            ],
        )
        self.assertEqual(
            list(draft.rows.values_list("kind", flat=True))[:4],
            ["term", "half_term", "holiday", "term"],
        )

    def test_durations_match_the_official_table(self):
        draft = self._create()
        rows = list(draft.rows.all())
        # Same dates as the pictured example.
        rows[0].opening, rows[0].closing = date(2026, 1, 5), date(2026, 4, 2)
        rows[1].opening, rows[1].closing = date(2026, 2, 25), date(2026, 3, 1)
        rows[2].opening, rows[2].closing = date(2026, 4, 7), date(2026, 4, 24)
        rows[7].opening, rows[7].closing = date(2026, 10, 26), date(2026, 10, 29)
        rows[10].opening, rows[10].closing = date(2026, 11, 2), date(2026, 11, 20)
        for row in rows:
            row.save()
        self.assertEqual(rows[0].duration, "13 Weeks")
        self.assertEqual(rows[1].duration, "5 Days")
        self.assertEqual(rows[2].duration, "3 Weeks")
        self.assertEqual(rows[7].duration, "4 Days")
        self.assertEqual(rows[10].duration, "3 Weeks")

    def test_build_creates_published_terms_and_flags_break_weeks(self):
        draft = self._create()
        dates = {
            0: ("2026-01-05", "2026-04-02"),   # Term I
            1: ("2026-02-25", "2026-03-01"),   # half term (inside Term I)
            2: ("2026-04-07", "2026-04-24"),   # April Holiday (between terms)
            3: ("2026-04-27", "2026-07-31"),   # Term II
            4: ("2026-06-24", "2026-06-28"),   # half term (inside Term II)
            # remaining rows left empty -> skipped by the build
        }
        response = self.client.post(
            reverse("module_curriculum:manual_calendar"),
            self._payload(draft, action="build", dates=dates),
        )
        self.assertEqual(response.status_code, 302)

        term1 = AcademicCalendar.objects.get(title="2026 Term 1")
        term2 = AcademicCalendar.objects.get(title="2026 Term 2")
        for calendar in (term1, term2):
            self.assertEqual(calendar.status, "published")
            self.assertTrue(calendar.weeks.exists())

        weeks1 = list(term1.weeks.order_by("number"))
        self.assertEqual(len(weeks1), 13)  # 5 Jan – 2 Apr 2026
        kinds = {w.number: w.break_kind for w in weeks1 if w.break_kind}
        self.assertEqual(set(kinds.values()), {"half_term", "closing"})
        # Half-term week contains 25 Feb; closing week contains 2 Apr.
        self.assertTrue(
            term1.weeks.filter(break_kind="half_term").filter(
                start_date__lte=date(2026, 2, 25), end_date__gte=date(2026, 3, 1)
            ).exists()
        )
        self.assertTrue(
            term1.weeks.filter(break_kind="closing").filter(
                start_date__lte=date(2026, 4, 2), end_date__gte=date(2026, 4, 2)
            ).exists()
        )
        # Term II half term + closing.
        self.assertEqual(
            term2.weeks.filter(break_kind="half_term").count(), 1
        )
        self.assertEqual(term2.weeks.filter(break_kind="closing").count(), 1)
        # The April Holiday sits between terms -> no holiday weeks, reported.
        self.assertFalse(
            AcademicWeek.objects.filter(break_kind="holiday").exists()
        )
        draft.refresh_from_db()
        self.assertIsNotNone(draft.built_at)
        # Term rows are linked for rebuilds.
        term_row = draft.rows.filter(kind="term").first()
        self.assertIsNotNone(term_row.calendar)
        self.assertEqual(term_row.calendar.title, "2026 Term 1")

    def test_amend_row_and_rebuild_is_safe_without_schemes(self):
        draft = self._create()
        dates = {0: ("2026-01-05", "2026-04-02")}
        self.client.post(
            reverse("module_curriculum:manual_calendar"),
            self._payload(draft, action="build", dates=dates),
        )
        # Amend: rename the term row (correct words) and delete a blank row.
        rows = list(draft.rows.all())
        payload = self._payload(
            draft, action="save", overrides={0: "Term One (revised)"}
        )
        payload["delete_row"] = "1"  # remove "Half term"
        response = self.client.post(
            reverse("module_curriculum:manual_calendar"), payload
        )
        self.assertEqual(response.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual(draft.rows.count(), 11)
        self.assertEqual(draft.rows.first().label, "Term One (revised)")

    def test_build_rejects_bad_dates(self):
        draft = self._create()
        response = self.client.post(
            reverse("module_curriculum:manual_calendar"),
            self._payload(
                draft, action="build",
                dates={0: ("2026-04-02", "2026-01-05")},  # reversed
            ),
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AcademicCalendar.objects.filter(title__contains="Term").exists())

    def test_exports_word_and_pdf(self):
        from pypdf import PdfReader

        draft = self._create()
        draft.rows.filter(order=0).update(
            opening=date(2026, 1, 5), closing=date(2026, 4, 2)
        )
        pdf = self.client.get(
            reverse("module_curriculum:manual_calendar_pdf", args=[draft.pk])
        )
        self.assertEqual(pdf.status_code, 200)
        text = " ".join(
            (page.extract_text() or "")
            for page in PdfReader(io.BytesIO(b"".join(pdf.streaming_content))).pages
        )
        flat = " ".join(text.split())
        for label in ("TERMS DATE 2026", "OPENING", "CLOSING", "DURATION",
                      "Term I", "5th January 2026", "2nd April 2026", "13 Weeks"):
            self.assertIn(label, flat)

        docx = self.client.get(
            reverse("module_curriculum:manual_calendar_docx", args=[draft.pk])
        )
        self.assertEqual(docx.status_code, 200)
        self.assertIn("wordprocessingml", docx["Content-Type"])
        import zipfile

        with zipfile.ZipFile(io.BytesIO(b"".join(docx.streaming_content))) as archive:
            xml = archive.read("word/document.xml").decode()
        self.assertIn("Term I", xml)  # table content present in the document

    def test_school_admin_sees_only_their_own_tables(self):
        school = School.objects.create(name="Manual Cal School")
        SchoolFeatureAccess.objects.create(school=school, curriculum=True)
        SchoolSubscription.objects.update_or_create(
            school=school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        platform = CalendarDraft.objects.create(year=2026)  # Control Tower table
        school_draft = CalendarDraft.objects.create(school=school, year=2026)
        admin = User.objects.create_user(
            username="manual-cal-school", password="test-password",
            role="admin", school=school,
        )
        self.client.force_login(admin)
        # Can open their own table.
        response = self.client.get(
            reverse("module_curriculum:manual_calendar") + f"?draft={school_draft.pk}"
        )
        self.assertEqual(response.status_code, 200)
        # Cannot open the platform table (404) nor export it.
        blocked = self.client.get(
            reverse("module_curriculum:manual_calendar") + f"?draft={platform.pk}"
        )
        self.assertEqual(blocked.status_code, 404)
        blocked_export = self.client.get(
            reverse("module_curriculum:manual_calendar_pdf", args=[platform.pk])
        )
        self.assertEqual(blocked_export.status_code, 404)



class SharedTermDropdownTests(TestCase):
    """Curriculum dropdowns show exactly the platform Term 1/2/3 that every
    school adopts — never per-school clones."""

    def setUp(self):
        self.shared = [
            Term.objects.get_or_create(school=None, name=name)[0]
            for name in ("Term 1", "Term 2", "Term 3")
        ]
        self.school = School.objects.create(name="Dropdown School")
        SchoolFeatureAccess.objects.create(school=self.school, curriculum=True)
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        # Per-school clones — the rows that used to duplicate the dropdown.
        for name in ("Term 1", "Term 2", "Term 3"):
            Term.objects.create(school=self.school, name=name)
        self.admin = User.objects.create_user(
            username="dropdown-admin", password="test-password",
            role="admin", school=self.school,
        )
        self.ctl = User.objects.create_superuser(
            username="dropdown-ctl", password="safe-test-password"
        )

    def _names(self, form):
        return list(form.fields["term"].queryset.values_list("name", flat=True))

    def test_scheme_form_shows_exactly_three_terms_for_every_role(self):
        from .forms import SchemeForm

        for user in (self.ctl, self.admin):
            names = self._names(SchemeForm(user=user))
            self.assertEqual(sorted(names), ["Term 1", "Term 2", "Term 3"])
            self.assertEqual(len(names), 3, f"duplicates for {user.username}")

    def test_calendar_form_shows_exactly_three_terms_for_every_role(self):
        from .forms import AcademicCalendarForm

        for user in (self.ctl, self.admin):
            names = self._names(AcademicCalendarForm(user=user))
            self.assertEqual(sorted(names), ["Term 1", "Term 2", "Term 3"])
            self.assertEqual(len(names), 3, f"duplicates for {user.username}")

    def test_shared_queryset_never_returns_school_clones(self):
        from .forms import _shared_term_queryset

        queryset = _shared_term_queryset()
        self.assertFalse(queryset.filter(school__isnull=False).exists())
        self.assertEqual(queryset.count(), 3)



class DashboardBuilderTests(TestCase):
    """Curriculum builder page: the Calendar step is gone (Terms Dates at the
    top replaced it), uploaded books are visible, and both upload forms
    collect the same detail block."""

    def setUp(self):
        self.ctl = User.objects.create_superuser(
            username="builder-ctl", password="safe-test-password"
        )
        self.client.force_login(self.ctl)

    def test_dashboard_lists_uploaded_books_without_calendar_step(self):
        Resource.objects.create(
            title="Junior Maths Textbook", resource_type="textbook",
            status="ready", is_approved=True, page_count=120,
            file=SimpleUploadedFile("book.pdf", b"%PDF-1.4", "application/pdf"),
        )
        response = self.client.get(reverse("module_curriculum:dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        # Calendar tab/pane removed — Terms Dates lives in the top menu now.
        self.assertNotIn('data-tab="calendar"', body)
        self.assertNotIn('id="calendar"', body)
        self.assertIn("Terms Dates", body)
        # The uploaded book is visible with an openable file link.
        self.assertContains(response, "Junior Maths Textbook")
        self.assertContains(response, "Textbooks &amp; resources")
        self.assertEqual(len(response.context["resources"]), 1)
        self.assertEqual(response.context["counts"]["resources"], 1)
        self.assertIn("Open PDF", body)

    def test_upload_forms_match_the_scheme_fields(self):
        from django.forms import ModelChoiceField

        from .forms import CurriculumDocumentForm, ResourceForm, SchemeForm

        doc_form = CurriculumDocumentForm()
        res_form = ResourceForm()
        doc_fields = list(doc_form.fields)
        scheme_fields = list(SchemeForm().fields)
        # Neither upload asks for a School — both are built for every school.
        self.assertEqual(
            doc_fields,
            ["academic_year", "term", "grade", "subject", "calendar", "title", "file"],
        )
        self.assertEqual(scheme_fields, doc_fields[:-1])  # Scheme = doc step − file
        self.assertNotIn("school", doc_fields)
        self.assertNotIn("school", scheme_fields)
        # Free-typed curriculum/class/subject blocks are gone everywhere.
        free_text = [
            "curriculum_name", "curriculum_code", "version_label",
            "version_year", "level_name", "grade_name", "grade_code",
            "learning_area_name", "learning_area_code",
        ]
        for name in free_text:
            self.assertNotIn(name, doc_fields)
            self.assertNotIn(name, res_form.fields)
        # Class (grade) and subject are real system dropdowns on both uploads.
        for fields in (doc_form.fields, res_form.fields):
            self.assertIsInstance(fields["grade"], ModelChoiceField)
            self.assertIsInstance(fields["subject"], ModelChoiceField)
        # Same required core as the scheme form…
        for name in ("term", "grade", "subject"):
            self.assertTrue(doc_form.fields[name].required)
            self.assertTrue(SchemeForm().fields[name].required)
        # …but on documents the calendar drives the academic year.
        self.assertTrue(doc_form.fields["calendar"].required)
        self.assertFalse(doc_form.fields["academic_year"].required)


class SchoolLessSchemeTests(TestCase):
    """Schemes are built for every school: no School field, and school-NULL
    schemes stay visible and usable across the system."""

    def setUp(self):
        self.school = School.objects.create(name="Push Target School")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        SchoolFeatureAccess.objects.create(school=self.school, curriculum=True)
        self.admin = User.objects.create_user(
            username="sl-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.teacher_user = User.objects.create_user(
            username="sl-teacher", password="test-password", role="teacher",
            school=self.school, email="sl-teacher@example.test",
        )
        self.teacher = Teacher.objects.create(
            school=self.school, user=self.teacher_user,
            email=self.teacher_user.email, full_name="SL Teacher",
        )
        self.teacher.teacherpermission.can_access_curriculum = True
        self.teacher.teacherpermission.save(update_fields=["can_access_curriculum"])
        self.year = AcademicYear.objects.create(school=self.school, name="2032")
        self.term = Term.objects.create(
            school=None, academic_year=self.year, name="Term 1"
        )
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        curriculum = Curriculum.objects.create(name="SL CBC", code="sl-cbc")
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(level=level, name="Grade 6", code="sl-g6")
        self.calendar = AcademicCalendar.objects.create(
            school=None, title="2032 Whole Year", academic_year=self.year,
            start_date=date(2032, 1, 6), end_date=date(2032, 12, 17),
        )
        # Built for all schools — no school stamped.
        self.global_scheme = SchemeOfWork.objects.create(
            academic_year=self.year, term=self.term, grade=self.grade,
            subject=self.subject, calendar=self.calendar,
            title="Scheme for every school",
        )

    def test_scheme_form_has_no_school_field_and_saves_platform_wide(self):
        from .forms import SchemeForm

        self.assertNotIn("school", SchemeForm().fields)
        form = SchemeForm(data={
            "academic_year": str(self.year.pk), "term": str(self.term.pk),
            "grade": str(self.grade.pk), "subject": str(self.subject.pk),
            "calendar": str(self.calendar.pk), "title": "Built for all",
        })
        self.assertTrue(form.is_valid(), dict(form.errors))
        scheme = form.save(commit=False)
        self.assertIsNone(scheme.school)  # pushed to schools after publishing

    def test_school_admin_sees_a_platform_scheme(self):
        self.client.force_login(self.admin)
        detail = self.client.get(
            reverse("module_curriculum:scheme_detail", args=[self.global_scheme.pk])
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Scheme for every school")
        dashboard = self.client.get(reverse("module_curriculum:dashboard"))
        self.assertContains(dashboard, "Scheme for every school")

    def test_teacher_plans_a_lesson_from_a_platform_scheme(self):
        entry = SchemeEntry.objects.create(
            scheme=self.global_scheme, sequence=1, strand="Numbers"
        )
        school_class = SchoolClass.objects.create(school=self.school, name="Grade 6B")
        self.client.force_login(self.teacher_user)
        self.client.post(
            reverse("module_curriculum:create_lesson"),
            {
                "school_class": school_class.pk,
                "subject": self.subject.pk,
                "lesson_date": date(2032, 1, 8).isoformat(),
                "title": "Platform scheme lesson",
                "scheme_entry": entry.pk,
                "timetable": "",
            },
        )
        lesson = LessonPlan.objects.filter(title="Platform scheme lesson").first()
        self.assertIsNotNone(lesson)
        self.assertEqual(lesson.scheme_entry, entry)


class CurriculumUploadParityTests(TestCase):
    """Curriculum PDF + resource uploads collect the scheme fields and land on
    the same grade/subject records, so generation never mismatches."""

    def setUp(self):
        self.school = School.objects.create(name="Parity School")
        self.ctl = User.objects.create_superuser(
            username="parity-ctl", password="safe-test-password"
        )
        self.client.force_login(self.ctl)
        self.year = AcademicYear.objects.create(school=self.school, name="2029")
        self.term = Term.objects.create(
            school=None, academic_year=self.year, name="Term 1"
        )
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        self.curriculum = Curriculum.objects.create(
            name="Parity CBC", code="parity-cbc"
        )
        level = CurriculumLevel.objects.create(
            curriculum=self.curriculum, name="Basic"
        )
        self.grade = Grade.objects.create(
            level=level, name="Grade 8", code="parity-g8"
        )
        self.calendar = AcademicCalendar.objects.create(
            school=self.school, title="2029 Term 1", academic_year=self.year,
            term=self.term, start_date=date(2029, 1, 7), end_date=date(2029, 1, 20),
        )
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        stream = io.BytesIO()
        writer.write(stream)
        self.pdf = stream.getvalue()

    def _payload(self, **overrides):
        data = {
            "academic_year": self.year.pk,
            "term": self.term.pk,
            "grade": self.grade.pk,
            "subject": self.subject.pk,
            "calendar": self.calendar.pk,
            "title": "Grade 8 Mathematics Curriculum",
        }
        data.update(overrides)
        return data

    def test_document_upload_stores_scheme_context_and_retrieves(self):
        response = self.client.post(
            reverse("module_curriculum:upload_document"),
            {**self._payload(),
             "file": SimpleUploadedFile("curriculum.pdf", self.pdf, "application/pdf")},
        )
        self.assertEqual(response.status_code, 302)
        document = CurriculumDocument.objects.get(
            title="Grade 8 Mathematics Curriculum"
        )
        self.assertEqual(document.school, None)  # built once for all schools
        # The year came from the calendar, not from the dropdown.
        self.assertEqual(document.academic_year, self.calendar.academic_year)
        self.assertEqual(document.term, self.term)
        self.assertEqual(document.grade, self.grade)
        self.assertEqual(document.subject, self.subject)
        self.assertEqual(document.calendar, self.calendar)
        self.assertIsNotNone(document.curriculum_version)
        # The learning area mirrors the subject name so retrieval matches.
        self.assertEqual(document.learning_area.name, self.subject.name)
        # Approved content is retrievable for schemes of the same grade+subject.
        document.status = "ready"
        document.save(update_fields=["status", "updated_at"])
        CurriculumSection.objects.create(
            document=document, section_type="outcome", title="Outcome",
            content="Represent fractions with concrete materials.", order=1,
            review_status="approved",
        )
        from .services import retrieve_sections
        self.assertEqual(len(retrieve_sections(self.grade, self.subject.name)), 1)

    def test_academic_year_always_follows_the_selected_calendar(self):
        other_year = AcademicYear.objects.create(school=self.school, name="2030")
        response = self.client.post(
            reverse("module_curriculum:upload_document"),
            {**self._payload(academic_year=other_year.pk),
             "file": SimpleUploadedFile("curriculum.pdf", self.pdf, "application/pdf")},
        )
        self.assertEqual(response.status_code, 302)
        document = CurriculumDocument.objects.get(
            title="Grade 8 Mathematics Curriculum"
        )
        # Whatever was chosen in the year dropdown, the calendar's year wins.
        self.assertEqual(document.academic_year, self.calendar.academic_year)
        self.assertEqual(document.academic_year, self.year)
        # No school on the document — it is pushed to schools after publishing.
        self.assertIsNone(document.school)

    def test_year_derives_from_the_calendar_run_when_it_has_no_year(self):
        # Live calendars were built without an academic_year FK — the year
        # must still come from the calendar's run.
        yearless = AcademicCalendar.objects.create(
            school=self.school, title="2031 Whole Year",
            start_date=date(2031, 1, 6), end_date=date(2031, 12, 18),
        )
        target = AcademicYear.objects.create(school=self.school, name="2031")
        response = self.client.post(
            reverse("module_curriculum:upload_document"),
            {**self._payload(academic_year=self.year.pk, calendar=yearless.pk),
             "file": SimpleUploadedFile("curriculum.pdf", self.pdf, "application/pdf")},
        )
        self.assertEqual(response.status_code, 302)
        document = CurriculumDocument.objects.get(
            title="Grade 8 Mathematics Curriculum"
        )
        # Posted 2029, but the calendar runs in 2031 — the calendar wins.
        self.assertEqual(document.academic_year, target)

    def test_calendar_is_required_so_the_year_is_always_known(self):
        payload = self._payload()
        payload.pop("calendar")
        response = self.client.post(
            reverse("module_curriculum:upload_document"),
            {**payload,
             "file": SimpleUploadedFile("curriculum.pdf", self.pdf, "application/pdf")},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(CurriculumDocument.objects.exists())

    def test_resource_upload_selects_class_and_subject(self):
        science = Subject.objects.create(school=self.school, name="Integrated Science")
        response = self.client.post(
            reverse("module_curriculum:upload_resource"),
            {
                "title": "Grade 8 Integrated Science Book",
                "resource_type": "textbook",
                "grade": self.grade.pk,
                "subject": science.pk,
                "file": SimpleUploadedFile("book.pdf", self.pdf, "application/pdf"),
            },
        )
        self.assertEqual(response.status_code, 302)
        resource = Resource.objects.get(title="Grade 8 Integrated Science Book")
        self.assertEqual(resource.grade, self.grade)
        self.assertEqual(resource.learning_area.name, science.name)
        self.assertEqual(
            resource.curriculum_version,
            self.curriculum.versions.order_by("-year").first(),
        )


class SystemGradeSyncTests(TestCase):
    """Grade dropdowns mirror every class that exists across the system —
    not just the grades typed into a curriculum upload."""

    def setUp(self):
        self.school_a = School.objects.create(name="Sync School A")
        self.school_b = School.objects.create(name="Sync School B")
        curriculum = Curriculum.objects.create(name="Sync CBC", code="sync-cbc")
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        Grade.objects.create(level=level, name="Grade 8", code="grade-8")
        SchoolClass.objects.create(school=self.school_a, name="Grade 7")
        SchoolClass.objects.create(school=self.school_a, name="Grade 9")
        SchoolClass.objects.create(school=self.school_b, name="Form 1")

    def test_every_grade_dropdown_lists_classes_across_the_system(self):
        from .forms import CurriculumDocumentForm, ResourceForm, SchemeForm

        for form in (SchemeForm(), CurriculumDocumentForm(), ResourceForm()):
            with self.subTest(form=type(form).__name__):
                names = [str(g) for g in form.fields["grade"].queryset]
                for expected in ("Grade 8", "Grade 7", "Grade 9", "Form 1"):
                    self.assertIn(expected, names)

    def test_sync_is_idempotent_and_never_duplicates_a_class(self):
        from .forms import sync_system_grades

        sync_system_grades()
        before = Grade.objects.count()
        self.assertEqual(sync_system_grades(), 0)
        self.assertEqual(Grade.objects.count(), before)
        # Two schools own a "Grade 7" class… only one Grade row may exist.
        self.assertEqual(Grade.objects.filter(name="Grade 7").count(), 1)
        self.assertEqual(Grade.objects.filter(name="Grade 9").count(), 1)


class CalendarYearBuilderTests(TestCase):
    """The Terms Dates calendar year drives the academic year across the
    builder (defaulting to the current year), and Control Tower dropdowns are
    never school-specific."""

    def setUp(self):
        self.ctl = User.objects.create_superuser(
            username="cy-ctl", password="safe-test-password"
        )
        self.client.force_login(self.ctl)
        self.school = School.objects.create(name="Cy School")
        self.other = School.objects.create(name="Cy Other School")
        self.year = AcademicYear.objects.create(school=self.school, name="2033")
        self.current = AcademicYear.objects.create(
            school=self.school, name="2034", is_current=True,
        )
        # Another school runs the same current year — must NOT add an option.
        AcademicYear.objects.create(school=self.other, name="2034")
        self.term = Term.objects.create(
            school=None, academic_year=self.year, name="Term 1"
        )
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        Subject.objects.create(school=self.other, name="Mathematics")
        curriculum = Curriculum.objects.create(name="Cy CBC", code="cy-cbc")
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        self.grade = Grade.objects.create(level=level, name="Grade 4", code="cy-g4")

    def test_initial_year_is_the_current_year_then_a_running_calendar(self):
        from .forms import SchemeForm

        # No calendars yet -> the system's current year is pre-selected.
        self.assertEqual(
            SchemeForm().fields["academic_year"].initial, self.current.pk
        )
        # A running Terms Dates calendar takes over as the default.
        y2026 = AcademicYear.objects.create(school=self.school, name="2026")
        AcademicCalendar.objects.create(
            school=None, title="2026 Whole Year",
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
        )
        self.assertEqual(SchemeForm().fields["academic_year"].initial, y2026.pk)

    def test_scheme_year_always_follows_the_selected_calendar(self):
        from .forms import SchemeForm

        cal = AcademicCalendar.objects.create(
            school=None, title="2033 Span", academic_year=self.year,
            start_date=date(2033, 5, 1), end_date=date(2033, 8, 1),
        )
        form = SchemeForm(data={
            "academic_year": str(self.current.pk),  # wrong on purpose
            "term": str(self.term.pk),
            "grade": str(self.grade.pk),
            "subject": str(self.subject.pk),
            "calendar": str(cal.pk),
            "title": "Year follows calendar",
        })
        self.assertTrue(form.is_valid(), dict(form.errors))
        self.assertEqual(form.cleaned_data["academic_year"], self.year)

    def test_builder_dropdowns_are_never_school_specific(self):
        from .forms import CurriculumDocumentForm, ResourceForm, SchemeForm

        scheme = SchemeForm()
        years = list(scheme.fields["academic_year"].queryset)
        # One option per calendar year even though two schools run 2034.
        self.assertEqual([y.name for y in years].count("2034"), 1)
        self.assertEqual(len(years), 2)  # 2034 + 2033
        # Plain labels — no school names on builder dropdowns.
        self.assertEqual(
            scheme.fields["academic_year"].label_from_instance(self.current),
            "2034",
        )
        # Subjects listed once per name, not once per school.
        self.assertEqual(list(scheme.fields["subject"].queryset), [self.subject])
        self.assertEqual(
            list(CurriculumDocumentForm().fields["subject"].queryset),
            [self.subject],
        )
        self.assertEqual(
            list(ResourceForm().fields["subject"].queryset), [self.subject]
        )

    def test_terms_date_build_stamps_the_calendar_year(self):
        from .services import build_draft_calendar

        draft = CalendarDraft.objects.create(
            school=None, year=2036, created_by=self.ctl
        )
        CalendarDraftRow.objects.create(
            draft=draft, order=1, label="Term I", kind="term",
            opening=date(2036, 5, 1), closing=date(2036, 8, 7),
        )
        calendars, unmatched = build_draft_calendar(draft)
        self.assertEqual(len(calendars), 1)
        self.assertIsNotNone(calendars[0].academic_year_id)
        self.assertEqual(calendars[0].academic_year.name, "2036")
