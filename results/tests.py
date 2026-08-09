"""Core results-app tests."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (School, SchoolClass, Stream, Teacher, Student, Term, Exam,
                     Subject, Result)

User = get_user_model()


class TuitionSidebarLibraryLinksTests(TestCase):
    """The tuition room sidebar must expose the library so tuition users
    (staff and students) can jump straight into the library."""

    def setUp(self):
        self.school = School.objects.create(name="Test Academy")
        self.user = User.objects.create_superuser(username="tuition_admin", email="t@s.test", password="x")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def test_library_links_render_in_tuition_sidebar(self):
        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)
        # Same Library Management destination as the school admin dashboard button
        self.assertContains(resp, reverse("module_library:dashboard"))
        # Student-facing kiosk, so students in tuition are served too
        self.assertContains(resp, reverse("module_library:kiosk"))

    def test_library_links_render_on_other_tuition_pages(self):
        # The sidebar lives in the shared tuition base, so it appears everywhere
        for name in ["tuition_subjects", "tuition_sessions", "tuition_finance", "tuition_analytics"]:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, f"{name} -> {resp.status_code}")
            self.assertContains(resp, reverse("module_library:dashboard"))


class SchoolAdminMainButtonsTests(TestCase):
    """Buttons that duplicate sidebar items (Asset Management → Sports & Clubs)
    must be gone from the main dashboard-button grid, while staying in the
    sidebar, and the non-duplicate buttons must remain."""

    def setUp(self):
        # A School Admin (not a superuser — superusers get the CEO control tower)
        self.school = School.objects.create(name="Test Academy")
        self.user = User.objects.create_user(username="admin_main", email="m@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def test_duplicate_buttons_removed_from_main_but_kept_in_sidebar(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)

        # Non-duplicate buttons stay in the main grid
        for name in ["analytics_dashboard", "exam_history", "approval_dashboard"]:
            self.assertContains(resp, f'href="{reverse(name)}" class="dashboard-button')

        # Removed buttons (already in the sidebar) must not be dashboard buttons
        for name in ["asset_dashboard", "hr_dashboard", "accounting_dashboard",
                     "module_transport:dashboard", "module_health:dashboard",
                     "module_communication:dashboard", "module_erp:dashboard",
                     "module_library:dashboard", "module_sports:dashboard"]:
            self.assertNotContains(resp, f'href="{reverse(name)}" class="dashboard-button')

        # …but they are still reachable via the sidebar menu
        for name in ["asset_dashboard", "module_erp:dashboard",
                     "module_library:dashboard", "module_sports:dashboard"]:
            self.assertContains(resp, f'href="{reverse(name)}"')


class SchoolAdminSidebarClassesSubmenuTests(TestCase):
    """Subjects, Exams and Manage Streams must live inside the collapsible
    Classes sidebar group, not as standalone sidebar items."""

    def setUp(self):
        # A School Admin (not a superuser — superusers get the CEO control tower)
        self.school = School.objects.create(name="Test Academy")
        self.user = User.objects.create_user(username="admin_classes", email="c@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def test_submenu_group_contains_subjects_exams_streams(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()

        # The Classes button with its toggle caret is present
        self.assertContains(resp, reverse("class_dashboard"))
        self.assertContains(resp, 'onclick="toggleSubmenu(this)"')

        # Subjects, Exams and Manage Streams are all inside the Classes group
        start = body.find('class="has-submenu"')
        self.assertGreater(start, -1, "Classes submenu group not found in sidebar")
        block = body[start:start + 1500]
        for name in ["subject_list", "exam_list", "stream_list"]:
            self.assertIn(reverse(name), block,
                          f"{name} not nested inside the Classes submenu")


class StudentReportCardTests(TestCase):
    """The report generation section must produce a full academic report card
    built from real exam data, using the system's CBC grading scale."""

    def setUp(self):
        self.school = School.objects.create(name="Greenfield Academy", code="GA",
                                            address="P.O. Box 1234, Nairobi",
                                            phone="+254700000000",
                                            email="info@greenfield.ac.ke")
        self.stream = Stream.objects.create(school=self.school, name="Sciences")
        self.teacher = Teacher.objects.create(school=self.school, full_name="Mr. Daniel Otieno")
        self.cls = SchoolClass.objects.create(name="Form 3A", stream=self.stream,
                                              school=self.school, teacher=self.teacher)
        self.term = Term.objects.create(name="Term 2", school=self.school,
                                        start_date=date(2025, 1, 6),
                                        end_date=date(2025, 4, 11))
        self.exam = Exam.objects.create(name="End Term 2 Exam", year=2025, term=self.term,
                                        school=self.school, max_score=100)

        self.student = Student.objects.create(school=self.school, student_id="GA/2023/0892",
                                              name="ODHIAMBO EVANCE", gender="Male",
                                              student_class=self.cls,
                                              date_of_birth=date(2009, 3, 14))
        self.classmate = Student.objects.create(school=self.school, student_id="GA/2023/0901",
                                                name="JANE DOE", gender="Female",
                                                student_class=self.cls)

        self.maths = Subject.objects.create(school=self.school, name="Mathematics")
        self.english = Subject.objects.create(school=self.school, name="English")
        self.kisw = Subject.objects.create(school=self.school, name="Kiswahili")

        def add_result(student, subject, marks):
            Result.objects.create(student=student, subject=subject, exam=self.exam,
                                  marks=marks, school=self.school)

        add_result(self.student, self.maths, 86)
        add_result(self.student, self.english, 72)
        add_result(self.student, self.kisw, 80)
        add_result(self.classmate, self.maths, 55)
        add_result(self.classmate, self.english, 60)
        add_result(self.classmate, self.kisw, 65)

        self.admin = User.objects.create_user(username="school_admin", email="a@s.test",
                                              password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def _url(self):
        return "{}?class_id={}&student_id={}&exam_id={}".format(
            reverse("student_report"), self.cls.id, self.student.id, self.exam.id)

    def test_report_card_renders_full_format(self):
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        # All the format sections from the report design
        for needle in ["STUDENT ACADEMIC REPORT", "TERM 2, 2025 ACADEMIC YEAR",
                       "ODHIAMBO EVANCE", "SUBJECT PERFORMANCE", "PERFORMANCE ANALYSIS",
                       "GRADE DISTRIBUTION (CLASS)", "TERM COMPARISON",
                       "TEACHER'S COMMENT", "PRINCIPAL'S REMARK", "GRADING SYSTEM"]:
            self.assertContains(resp, needle)
        # System CBC grading: 86 → EE2, 72 → ME1
        self.assertContains(resp, ">EE2<")
        self.assertContains(resp, ">ME1<")
        # Total row: 86+72+80 = 238 / 300 = 79.3%
        self.assertContains(resp, "238")
        self.assertContains(resp, "79.3")
        # Position: Evance (79.3%) ranks 1/2 in class
        self.assertContains(resp, "1 / 2")
        # Report metadata: school code + year + term + student id
        self.assertContains(resp, "GA/2025/T2/0892")

    def test_empty_state_when_no_student_selected(self):
        resp = self.client.get(reverse("student_report"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Generate Report")
        self.assertNotContains(resp, "STUDENT ACADEMIC REPORT")

    def test_cross_school_privacy(self):
        # A different school's admin must not be able to open this report
        other = School.objects.create(name="Other Academy")
        other_user = User.objects.create_user(username="other_admin", email="o@s.test",
                                              password="x", role="admin")
        other_user.school = other
        other_user.save()
        self.client.force_login(other_user)
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 404)
