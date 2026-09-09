import io
from datetime import date, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfWriter

from results.models import (
    AcademicYear, School, SchoolClass, SchoolFeatureAccess, SchoolSubscription,
    Subject, Teacher, Term, User,
)

from .models import (
    AcademicCalendar, Curriculum, CurriculumDocument, CurriculumLevel,
    CurriculumSection, CurriculumVersion, Grade, LearningArea, LessonPlan,
    SchemeEntry, SchemeOfWork,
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
        self.teacher.teacherpermission.refresh_from_db()
        self.assertFalse(self.teacher.teacherpermission.can_manage_curriculum)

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