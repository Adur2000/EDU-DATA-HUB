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


class DemoModeTests(TestCase):
    """The login page must offer Demo mode, and Demo mode must log into a
    pre-filled demo school so a visitor never sees a blank page."""

    def test_login_page_offers_demo_mode(self):
        resp = self.client.get("/login/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Demo mode", body)
        self.assertIn("Proceed to my account", body)
        self.assertIn(reverse("demo_login"), body)

    def test_demo_login_logs_into_demo_account(self):
        resp = self.client.get(reverse("demo_login"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("school_admin_dashboard"), resp.url)
        # Follow the redirect: the demo school admin dashboard renders with data
        page = self.client.get(resp.url)
        self.assertEqual(page.status_code, 200)
        # And the visitor is now signed in as the demo user
        session_user = self.client.session.get("_auth_user_id")
        self.assertIsNotNone(session_user)
        from results.models import User as U
        self.assertEqual(U.objects.get(pk=session_user).username, "demo")

    def test_demo_data_populates_every_module(self):
        from results.demo_seed import ensure_demo_data
        _, school = ensure_demo_data()
        from results.models import Student, Result
        from modules.transport.models import Vehicle
        from modules.library.models import Book
        from modules.sports.models import SportTeam
        from modules.alumni.models import Alumni
        self.assertGreater(Student.objects.filter(school=school).count(), 0)
        self.assertGreater(Result.objects.filter(school=school).count(), 0)
        self.assertGreater(Vehicle.objects.filter(school=school).count(), 0)
        self.assertGreater(Book.objects.filter(school=school).count(), 0)
        self.assertGreater(SportTeam.objects.filter(school=school).count(), 0)
        self.assertGreater(Alumni.objects.filter(school=school).count(), 0)

    def test_demo_seed_is_idempotent(self):
        from results.demo_seed import ensure_demo_data
        from results.models import Student
        ensure_demo_data()
        students_after_first = Student.objects.filter(school__code="DEMO01").count()
        ensure_demo_data()
        ensure_demo_data()
        self.assertEqual(Student.objects.filter(school__code="DEMO01").count(),
                         students_after_first)
        self.assertEqual(School.objects.filter(code="DEMO01").count(), 1)
        self.assertEqual(User.objects.filter(username="demo").count(), 1)


class QuickReportExportTests(TestCase):
    """The Reports dropdown in the top-right of the school admin dashboard must
    list every report in the system and each must export to both Excel and PDF
    with real, school-scoped data."""

    def setUp(self):
        self.school = School.objects.create(name="Export Academy", code="EX")
        self.user = User.objects.create_user(username="export_admin", email="x@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

        # Seed minimal data across the reports
        self.cls = SchoolClass.objects.create(name="Form 1A", school=self.school)
        self.student = Student.objects.create(school=self.school, student_id="EX/001",
                                              name="Alice Wanjiku", student_class=self.cls)
        self.term = Term.objects.create(name="Term 1", school=self.school)
        self.exam = Exam.objects.create(name="Opener", year=2025, term=self.term,
                                        school=self.school, max_score=100)
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        Result.objects.create(student=self.student, subject=self.subject, exam=self.exam,
                              marks=88, school=self.school)

    def test_dashboard_shows_reports_dropdown_with_all_reports(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Quick Report Export")
        # Every registered report is listed with an export link
        from .report_exports import REPORTS
        self.assertGreaterEqual(len(REPORTS), 8)
        for r in REPORTS:
            self.assertContains(resp, r["label"])
            self.assertContains(resp, reverse("report_export", args=[r["key"], "excel"]))
            self.assertContains(resp, reverse("report_export", args=[r["key"], "pdf"]))

    def test_academic_report_exports_excel(self):
        resp = self.client.get(reverse("report_export", args=["academic", "excel"]))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        self.assertIn("academic_report.xlsx", resp["Content-Disposition"])
        # openpyxl payload is a valid workbook containing the seeded row
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        values = [c.value for row in ws.iter_rows() for c in row]
        self.assertIn("Alice Wanjiku", values)
        self.assertIn(88, values)

    def test_academic_report_exports_pdf(self):
        resp = self.client.get(reverse("report_export", args=["academic", "pdf"]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("academic_report.pdf", resp["Content-Disposition"])
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_fee_report_exports_excel(self):
        resp = self.client.get(reverse("report_export", args=["fee", "excel"]))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        values = [c.value for row in ws.iter_rows() for c in row]
        self.assertIn("Alice Wanjiku", values)

    def test_every_report_exports_both_formats(self):
        from .report_exports import REPORTS
        for r in REPORTS:
            excel = self.client.get(reverse("report_export", args=[r["key"], "excel"]))
            self.assertEqual(excel.status_code, 200, f"excel {r['key']} -> {excel.status_code}")
            self.assertIn("spreadsheetml", excel["Content-Type"], f"excel {r['key']}")
            pdf = self.client.get(reverse("report_export", args=[r["key"], "pdf"]))
            self.assertEqual(pdf.status_code, 200, f"pdf {r['key']} -> {pdf.status_code}")
            self.assertEqual(pdf["Content-Type"], "application/pdf", f"pdf {r['key']}")

    def test_unknown_report_or_format_404(self):
        resp = self.client.get(reverse("report_export", args=["does_not_exist", "excel"]))
        self.assertEqual(resp.status_code, 404)
        resp = self.client.get(reverse("report_export", args=["academic", "docx"]))
        self.assertEqual(resp.status_code, 404)

    def test_cross_school_privacy(self):
        # A different school's admin must only see their own school's data
        other = School.objects.create(name="Other Academy", code="OTH")
        other_user = User.objects.create_user(username="other_export", email="o2@s.test",
                                              password="x", role="admin")
        other_user.school = other
        other_user.save()
        self.client.force_login(other_user)
        resp = self.client.get(reverse("report_export", args=["academic", "excel"]))
        self.assertEqual(resp.status_code, 200)
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        values = [c.value for row in ws.iter_rows() for c in row]
        self.assertNotIn("Alice Wanjiku", values)


class ReportExportDialogHiddenByDefaultTests(TestCase):
    """The Export Report dialog must stay closed until a report is picked in
    the Reports dropdown — it must never render open on page load. (The
    overlay uses `display: flex`, which would override the `hidden` attribute
    without a dedicated [hidden] CSS guard.)"""

    def setUp(self):
        self.school = School.objects.create(name="Dialog Test Academy")
        self.user = User.objects.create_user(username="admin_dialog", email="d@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def test_dialog_is_hidden_by_default_on_dashboard_load(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()

        # The dialog markup exists but ships with the hidden attribute
        self.assertIn('id="reportDialog" hidden', body)

        # The CSS guard that keeps `hidden` effective is present
        self.assertIn(".report-dialog-overlay[hidden]", body)

        # The dialog only opens from the JS reports-item click handler
        self.assertIn("dialog.hidden = false", body)

