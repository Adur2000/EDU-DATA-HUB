"""Core results-app tests."""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import (PayrollRecord, PayrollRun, SalaryAdvance, StaffDepartment,
                     School, SchoolClass, Stream, Teacher, Student, Term, Exam,
                     Subject, Result, Attendance, TeacherAttendance)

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
        # Library opens FROM the Tuition Room (stays in the tuition shell —
        # it must never bounce the visitor to the school admin dashboard).
        self.assertContains(resp, reverse("tuition_library"))
        # Student-facing kiosk, so students in tuition are served too
        self.assertContains(resp, reverse("tuition_library_kiosk"))
        self.assertNotContains(resp, reverse("module_library:dashboard"))

    def test_library_links_render_on_other_tuition_pages(self):
        # The sidebar lives in the shared tuition base, so it appears everywhere
        for name in ["tuition_subjects", "tuition_sessions", "tuition_finance", "tuition_analytics"]:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, f"{name} -> {resp.status_code}")
            self.assertContains(resp, reverse("tuition_library"))


class SchoolAdminMainButtonsTests(TestCase):
    """Buttons that duplicate sidebar items (Asset Management, ERP, Library,
    Sports) must be gone from the main dashboard-button grid, while staying in
    the sidebar, and the non-duplicate buttons must remain."""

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

        # …but they are still reachable via the sidebar menu. Assets were
        # merged into ERP & Operations, so a single ERP entry replaces both
        # the old Asset Management and ERP sidebar links.
        for name in ["module_erp:dashboard", "module_library:dashboard"]:
            self.assertContains(resp, f'href="{reverse(name)}"')
        self.assertNotContains(resp, f'href="{reverse("asset_dashboard")}"')
        self.assertContains(resp, f'href="{reverse("edusport:home")}"')


class SchoolAdminSidebarClassesSubmenuTests(TestCase):
    """Subjects, Exams and Manage Streams must live inside the collapsible
    Classes sidebar group, not as standalone sidebar items.

    The academic features now live in the Academic Hub; the sidebar shows a
    single 📚 Academic Hub item instead of expandable dropdowns.
    """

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

        # The sidebar collapsed to a single Academic Hub item (no dropdowns)
        # — other modules (Payroll, Accommodation, Discipline) keep theirs.
        self.assertContains(resp, reverse("academic_hub"))
        self.assertNotContains(resp, 'aria-label="Toggle Classes submenu"')
        self.assertNotContains(resp, 'aria-label="Toggle Results submenu"')

        # The Hub exposes all previously-nested features as tabs
        hub = self.client.get(reverse("academic_hub"))
        self.assertEqual(hub.status_code, 200)
        hub_body = hub.content.decode()
        for tab in ("classes", "streams", "subjects", "exams"):
            self.assertIn(f"tab={tab}", hub_body,
                          f"{tab} tab missing from Academic Hub")


class SchoolAdminSidebarOrderTests(TestCase):
    """The School Admin sidebar follows the agreed operational order and
    keeps Settings in the fixed footer at the absolute bottom."""

    def setUp(self):
        self.school = School.objects.create(name="Ordered Academy", code="ORD")
        self.user = User.objects.create_user(
            username="ordered_admin", email="oa@s.test", password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def test_grouped_order_and_fixed_settings_footer(self):
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        menu_start = body.index('<ul class="sidebar-menu">')
        menu_end = body.index('<div class="side-footer">', menu_start)
        menu = body[menu_start:menu_end]

        groups = [
            "Academic &amp; Admissions",
            "Finance &amp; Administration",
            "Operations &amp; Welfare",
            "Engagement &amp; Community",
            "System &amp; Support",
            "Upcoming Features",
        ]
        group_positions = [menu.index(label) for label in groups]
        self.assertEqual(group_positions, sorted(group_positions))

        links = [
            "Admissions",
            "Teachers and Staff",
            "Academic Hub",
            "Attendance Overview",
            "Timetable Dashboard",
            "Curriculum &amp; Planning",
            "Upload Templates",
            "Accountant Dashboard",
            "Tuition Management",
            "Payroll &amp; HR",
            "Account Management",
            "ERP &amp; Operations",
            "Library Management",
            "Transport &amp; Fleet",
            "Accommodation",
            "Discipline &amp; Behavior",
            "Health &amp; Medical",
            "EduSport",
            "Communication &amp; Alerts",
            "News Centre",
            "Calendar",
            "Alumni &amp; Fundraising",
            "Upload Documents",
            "Help &amp; Documentation",
            "Settings",
            "Boardroom &amp; Meetings",
        ]
        positions = [menu.index(label) for label in links]
        self.assertEqual(positions, sorted(positions))
        self.assertGreater(
            menu.rindex("Boardroom &amp; Meetings"),
            menu.rindex("Settings"),
        )
        self.assertNotIn("1. ", menu)
        self.assertNotIn("2. ", menu)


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
        self.assertIn("Open Demo mode", body)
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
        from html import escape
        for r in REPORTS:
            # Dropdown labels are HTML-escaped in the source
            # (e.g. "Discipline & Merits").
            self.assertContains(resp, escape(r["label"]))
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

    def test_report_exports_contain_no_chart_images(self):
        import io
        import zipfile

        excel = self.client.get(reverse("report_export", args=["academic", "excel"]))
        self.assertEqual(excel.status_code, 200)
        names = zipfile.ZipFile(io.BytesIO(excel.content)).namelist()
        self.assertFalse(any(n.startswith("xl/media/") for n in names),
                         "workbook must not embed chart images")
        pdf = self.client.get(reverse("report_export", args=["academic", "pdf"]))
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.content.count(b"/Subtype /Image"), 0,
                         "PDF must not embed a chart image")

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

        # The dialog markup exists but ships with the hidden attribute.
        # Its CSS lives in school_admin_dashboard.css, not inline, so this
        # checks the markup and the JS that decides visibility.
        self.assertIn('class="report-dialog-overlay" id="reportDialog" hidden', body)

        # The dialog only opens from the JS reports-item click handler,
        # and closes again when it is dismissed.
        self.assertIn("dialog.hidden = false", body)
        self.assertIn("dialog.hidden = true", body)


class AcademicReportCBCFormatTests(TestCase):
    """The Academic Performance report must follow the sidebar 'Export Results
    (As Excel)' format — per-subject marks + performance level, Total Marks,
    Total Points and Grand PL — ranked by Total Points descending, branded
    with the school name, and require a valid exam."""

    def setUp(self):
        self.school = School.objects.create(name="Ranking Academy", code="RK")
        self.user = User.objects.create_user(username="rank_admin", email="r@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

        self.cls = SchoolClass.objects.create(name="Form 1", school=self.school)
        self.term = Term.objects.create(name="Term 1", school=self.school)
        self.exam = Exam.objects.create(name="Midterm", year=2025, term=self.term,
                                        school=self.school, max_score=100)
        Subject.objects.create(school=self.school, name="Mathematics")
        Subject.objects.create(school=self.school, name="English")

        self.top = Student.objects.create(school=self.school, student_id="RK/001",
                                          name="Brian Top", student_class=self.cls)
        self.low = Student.objects.create(school=self.school, student_id="RK/002",
                                          name="Amy Low", student_class=self.cls)
        # Brian scores higher in both subjects than Amy
        Result.objects.create(student=self.top, subject=Subject.objects.get(name="Mathematics"),
                              exam=self.exam, marks=95, school=self.school)
        Result.objects.create(student=self.top, subject=Subject.objects.get(name="English"),
                              exam=self.exam, marks=92, school=self.school)
        Result.objects.create(student=self.low, subject=Subject.objects.get(name="Mathematics"),
                              exam=self.exam, marks=30, school=self.school)
        Result.objects.create(student=self.low, subject=Subject.objects.get(name="English"),
                              exam=self.exam, marks=28, school=self.school)

    def _excel_grid(self, resp):
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        return [[c.value for c in row] for row in ws.iter_rows()]

    def test_academic_report_uses_cbc_format_and_ranks_descending(self):
        resp = self.client.get(reverse("report_export", args=["academic", "excel"]),
                               {"exam_id": self.exam.id})
        self.assertEqual(resp.status_code, 200)
        grid = self._excel_grid(resp)

        # Branding rows: school name banner + exam title
        all_vals = [c for row in grid for c in row if c is not None]
        self.assertIn("Ranking Academy", all_vals)
        self.assertIn("Midterm", all_vals)

        # Header row (row 4) carries subject + PL columns and the CBC totals
        headers = [c for c in grid[3] if c is not None]
        self.assertIn("S/No", headers)
        self.assertIn("Student Name", headers)
        self.assertIn("Mathematics", headers)
        self.assertIn("PL Mathematics", headers)
        self.assertIn("English", headers)
        self.assertIn("PL English", headers)
        self.assertIn("Total Marks", headers)
        self.assertIn("Total Points", headers)
        self.assertIn("Grand PL", headers)

        # Brian (higher Total Points) must appear before Amy
        names = [row[1] for row in grid[4:] if row and row[1]]
        self.assertEqual(names, ["Brian Top", "Amy Low"])

    def test_academic_report_pdf_renders_with_school_branding(self):
        resp = self.client.get(reverse("report_export", args=["academic", "pdf"]),
                               {"exam_id": self.exam.id})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_academic_report_requires_valid_exam(self):
        resp = self.client.get(reverse("report_export", args=["academic", "excel"]),
                               {"exam_id": 999999})
        self.assertEqual(resp.status_code, 404)

    def test_dialog_asks_to_select_exam_for_academic_report(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        # The exam picker lives inside the export dialog
        self.assertIn('id="reportExamRow"', body)
        self.assertIn('id="reportExamSelect"', body)
        self.assertIn("Midterm", body)
        # The Academic Performance item is flagged as needing an exam
        self.assertIn('data-exam="1"', body)


class ResultsSidebarExportTests(TestCase):
    """Upload Marks and Export Results must live inside the collapsible Results
    sidebar group, and both Export Results entry points (PDF + Excel) must
    produce the Academic Performance report format with the exam filter."""

    def setUp(self):
        self.school = School.objects.create(name="Export Hub Academy", code="EH")
        self.user = User.objects.create_user(username="export_hub", email="eh@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

        self.cls = SchoolClass.objects.create(name="Form 1", school=self.school)
        self.term = Term.objects.create(name="Term 1", school=self.school)
        self.exam = Exam.objects.create(name="Midterm", year=2025, term=self.term,
                                        school=self.school, max_score=100)
        Subject.objects.create(school=self.school, name="Mathematics")
        Subject.objects.create(school=self.school, name="English")

        self.top = Student.objects.create(school=self.school, student_id="EH/001",
                                          name="Brian Top", student_class=self.cls)
        self.low = Student.objects.create(school=self.school, student_id="EH/002",
                                          name="Amy Low", student_class=self.cls)
        Result.objects.create(student=self.top, subject=Subject.objects.get(name="Mathematics"),
                              exam=self.exam, marks=95, school=self.school)
        Result.objects.create(student=self.top, subject=Subject.objects.get(name="English"),
                              exam=self.exam, marks=92, school=self.school)
        Result.objects.create(student=self.low, subject=Subject.objects.get(name="Mathematics"),
                              exam=self.exam, marks=30, school=self.school)
        Result.objects.create(student=self.low, subject=Subject.objects.get(name="English"),
                              exam=self.exam, marks=28, school=self.school)

    def _excel_grid(self, resp):
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        return [[c.value for c in row] for row in ws.iter_rows()]

    def test_results_sidebar_groups_upload_and_export(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()

        # The academic features collapsed into one Academic Hub sidebar item
        self.assertContains(resp, reverse("academic_hub"))
        self.assertContains(resp, "Academic Hub")
        # The old dropdown sub-buttons are gone from the sidebar
        self.assertNotContains(resp, 'aria-label="Toggle Results submenu"')
        self.assertNotContains(resp, 'aria-label="Toggle Classes submenu"')

        # The Hub page itself shows all 8 tabs in the required order
        hub = self.client.get(reverse("academic_hub"))
        self.assertEqual(hub.status_code, 200)
        hub_body = hub.content.decode()
        for tab_key in ("classes", "streams", "subjects", "exams", "results",
                        "upload", "export", "grading"):
            self.assertIn(f"tab={tab_key}", hub_body)
        # Tabs appear in the exact required order
        order = [hub_body.find(f"tab={t}") for t in (
            "classes", "streams", "subjects", "exams", "results",
            "upload", "export", "grading",
        )]
        self.assertTrue(all(a != -1 for a in order), "A tab is missing")
        self.assertEqual(order, sorted(order), "Tabs are out of order")

        # Upload/Export remain reachable: the export dialog helper and
        # exam filter stay wired on the dashboard page.
        self.assertIn("openAcademicReportExport", body)
        self.assertIn('data-key="academic"', body)

    def test_export_results_pdf_uses_academic_format(self):
        resp = self.client.get(reverse("export_results_pdf"), {"exam": self.exam.id})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_export_results_pdf_requires_exam_filter(self):
        resp = self.client.get(reverse("export_results_pdf"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("export_selection_page"), resp.url)

    def test_export_results_excel_uses_academic_format_and_ranking(self):
        resp = self.client.post(reverse("export_results_excel"), {"exam": self.exam.id})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])

        grid = self._excel_grid(resp)
        headers = [c for c in grid[3] if c is not None]
        self.assertIn("S/No", headers)
        self.assertIn("Student Name", headers)
        self.assertIn("Mathematics", headers)
        self.assertIn("PL Mathematics", headers)
        self.assertIn("Total Marks", headers)
        self.assertIn("Total Points", headers)
        self.assertIn("Grand PL", headers)

        # Higher Total Points rank first (same as the Academic Performance report)
        names = [row[1] for row in grid[4:] if row and row[1]]
        self.assertEqual(names, ["Brian Top", "Amy Low"])

    def test_export_results_excel_requires_exam_filter(self):
        resp = self.client.get(reverse("export_results_excel"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("export_selection_page"), resp.url)


class DefaultersDashboardTests(TestCase):
    """The Fee/Defaulters dashboard must stay fast on large schools: totals
    come from bulk aggregates (a handful of queries), not an N+1 loop that
    timed out and produced proxy 502 errors."""

    def setUp(self):
        from decimal import Decimal
        from results.models import Invoice, Ledger
        self.school = School.objects.create(name="Fees Academy", code="FE")
        self.user = User.objects.create_user(username="fees_admin", email="f@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.cls = SchoolClass.objects.create(name="Form 1", school=self.school)
        for i in range(10):
            st = Student.objects.create(school=self.school, student_id=f"FE/{i:03d}",
                                        name=f"Student {i}", student_class=self.cls)
            Invoice.objects.create(school=self.school, student=st,
                                   invoice_number=f"INV-FE-{i}",
                                   tuition=Decimal("10000.00"))
            if i % 2 == 0:
                Ledger.objects.create(school=self.school, student=st,
                                      transaction_type="PAYMENT",
                                      amount=Decimal("4000.00"))

    def test_defaulters_page_renders_with_correct_balances(self):
        resp = self.client.get(reverse("defaulters"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Student 0", body)
        # Student 0 owes 10000 - 4000 = 6000; student 1 owes the full 10000
        self.assertIn("KES 6000.00", body)
        self.assertIn("KES 10000.00", body)

    def test_defaulters_page_uses_bulk_queries_not_n_plus_one(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(reverse("defaulters"))
        self.assertEqual(resp.status_code, 200)
        # 10 students used to trigger 20+ per-student aggregate queries; the
        # bulk version keeps the page lean. Plan-limit middleware adds two
        # indexed lookups (subscription + plan) per school-side request, and
        # the unified audit middleware adds one INSERT per request.
        self.assertLess(len(ctx.captured_queries), 30,
                        f"too many queries: {len(ctx.captured_queries)}")


class FeeReceiptTests(TestCase):
    """Fee payments: the term selected on the Payment tab is honoured (never a
    silent "Term 1" default), a receipt-download dialog appears after saving,
    and the receipt shows a PAID IN FULL / PARTIAL stamp scoped to that term."""

    def setUp(self):
        from decimal import Decimal
        from results.models import Fee, Invoice
        self.school = School.objects.create(name="Receipt Academy", code="RC")
        self.user = User.objects.create_user(username="receipt_admin",
                                             email="r@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.cls = SchoolClass.objects.create(name="Form 1", school=self.school)
        self.student = Student.objects.create(
            school=self.school, student_id="RC/001", name="Fee Student",
            student_class=self.cls)
        self.invoice = Invoice.objects.create(
            school=self.school, student=self.student, term="Term 2",
            invoice_number="INV-RC-1", tuition=Decimal("45000.00"),
            grand_total=Decimal("45000.00"))

    def _pay(self, amount, term="Term 2"):
        return self.client.post(reverse("defaulters"), {
            "student": self.student.id,
            "amount": amount,
            "category": "Fee",
            "term": term,
            "payment_method": "M-Pesa",
            "date_paid": "2025-05-24T10:42",
        })

    def test_payment_saves_selected_term_and_shows_download_dialog(self):
        from results.models import Fee
        resp = self._pay("45000.00", term="Term 2")
        self.assertEqual(resp.status_code, 302)
        fee = Fee.objects.filter(student=self.student).first()
        self.assertIsNotNone(fee)
        self.assertEqual(fee.term, "Term 2", "payment must keep the selected term")
        self.assertIn("saved_fee=", resp.url)
        # The dashboard after saving shows the receipt-download dialog.
        page = self.client.get(resp.url)
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        self.assertIn("Payment Recorded!", body)
        self.assertIn("Download Receipt (PDF)", body)

    def test_payment_does_not_default_to_term_one(self):
        from results.models import Fee
        self._pay("1000.00", term="Term 3")
        fee = Fee.objects.filter(student=self.student).first()
        self.assertNotEqual(fee.term, "Term 1")
        self.assertEqual(fee.term, "Term 3")

    def test_receipt_stamp_paid_in_full_when_balance_zero(self):
        from decimal import Decimal
        from results.models import Fee
        fee = Fee.objects.create(school=self.school, student=self.student,
                                 invoice=self.invoice, amount=Decimal("45000.00"),
                                 term="Term 2", category="Fee",
                                 payment_method="M-Pesa", received_by=self.user)
        resp = self.client.get(reverse("generate_receipt", args=[fee.id]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("PAID IN FULL", body)
        self.assertNotIn("PARTIAL", body)

    def test_receipt_stamp_partial_when_balance_remaining(self):
        from decimal import Decimal
        from results.models import Fee
        fee = Fee.objects.create(school=self.school, student=self.student,
                                 invoice=self.invoice, amount=Decimal("20000.00"),
                                 term="Term 2", category="Fee",
                                 payment_method="M-Pesa", received_by=self.user)
        resp = self.client.get(reverse("generate_receipt", args=[fee.id]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("PARTIAL", body)

    def test_receipt_uses_the_term_the_fee_was_paid_for(self):
        from decimal import Decimal
        from results.models import Fee
        # A Term 3 payment must produce a Term 3 receipt, not the default Term 1.
        fee = Fee.objects.create(school=self.school, student=self.student,
                                 invoice=self.invoice, amount=Decimal("5000.00"),
                                 term="Term 3", category="Fee",
                                 payment_method="Cash", received_by=self.user)
        resp = self.client.get(reverse("generate_receipt", args=[fee.id]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Term 3", body)
        self.assertIn("RECEIPT NO", body)

    def test_receipt_pdf_downloads(self):
        from decimal import Decimal
        from results.models import Fee
        fee = Fee.objects.create(school=self.school, student=self.student,
                                 invoice=self.invoice, amount=Decimal("45000.00"),
                                 term="Term 2", category="Fee",
                                 payment_method="M-Pesa", received_by=self.user)
        resp = self.client.get(reverse("download_receipt_pdf", args=[fee.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertGreater(len(resp.content), 1000)


class ReceiptHistoryTests(TestCase):
    """Every payment (Fee record) must appear in the Receipt History table on
    the Fees Dashboard, filterable by term, and downloadable as a PDF."""

    def setUp(self):
        from decimal import Decimal
        from results.models import Fee
        self.school = School.objects.create(name="Hist Academy", code="HI")
        self.user = User.objects.create_user(username="hist_admin", email="h@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.cls = SchoolClass.objects.create(name="Form 2", school=self.school)
        self.student = Student.objects.create(school=self.school, student_id="HI/001",
                                              name="Hist Student", student_class=self.cls)
        self.fee1 = Fee.objects.create(school=self.school, student=self.student,
                                       amount=Decimal("12000.00"), term="Term 1",
                                       category="Fee", payment_method="Cash",
                                       received_by=self.user)
        self.fee2 = Fee.objects.create(school=self.school, student=self.student,
                                       amount=Decimal("8000.00"), term="Term 2",
                                       category="Transport", payment_method="M-Pesa",
                                       received_by=self.user)

    def test_all_payments_appear_in_receipt_history_table(self):
        resp = self.client.get(reverse("defaulters"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        # Both payments are listed with their details and per-row actions
        self.assertIn("Hist Student", body)
        self.assertIn("KES 12000.00", body)
        self.assertIn("KES 8000.00", body)
        self.assertIn("Term 1", body)
        self.assertIn("Term 2", body)
        self.assertIn("Transport", body)
        self.assertIn(reverse("download_receipt_pdf", args=[self.fee1.id]), body)
        self.assertIn(reverse("download_receipt_pdf", args=[self.fee2.id]), body)

    def test_receipt_history_opens_as_active_tab(self):
        resp = self.client.get(reverse("defaulters"), {"tab": "receipt_history"})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Receipt History", body)
        self.assertIn("KES 12000.00", body)
        self.assertIn("KES 8000.00", body)

    def test_receipt_history_filters_by_term(self):
        resp = self.client.get(reverse("defaulters"), {"term": "Term 1"})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("KES 12000.00", body)
        self.assertNotIn("KES 8000.00", body)

    def test_receipt_history_downloads_pdf(self):
        resp = self.client.get(reverse("defaulters"), {"download": "1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_legacy_receipt_history_url_redirects_to_dashboard_tab(self):
        resp = self.client.get(reverse("receipt_history"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("tab=receipt_history", resp.url)

    def test_cross_school_privacy(self):
        other = School.objects.create(name="Other Hist", code="OH")
        other_user = User.objects.create_user(username="other_hist", email="oh@s.test",
                                              password="x", role="admin")
        other_user.school = other
        other_user.save()
        self.client.force_login(other_user)
        resp = self.client.get(reverse("defaulters"))
        body = resp.content.decode()
        self.assertNotIn("Hist Student", body)
        self.assertNotIn("KES 12000.00", body)


class StaffManagementTests(TestCase):
    """Staff registry: add staff with role + documents, click-name edit/delete
    flows, and per-school privacy (each school only sees its own staff)."""

    def setUp(self):
        self.school = School.objects.create(name="Staff Academy", code="SA")
        self.user = User.objects.create_user(username="staff_admin",
                                             email="sa@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def _add(self, name="Jane Wanjiku", role="Accountant", email="j@sa.test",
             phone="+254700000000", national_id="12345678"):
        return self.client.post(reverse("staff_management"), {
            "name": name,
            "role": role,
            "email": email,
            "phone": phone,
            "national_id": national_id,
        })

    def test_add_staff_creates_record_and_redirects(self):
        from results.models import StaffRecord
        resp = self._add()
        self.assertEqual(resp.status_code, 302)
        staff = StaffRecord.objects.filter(school=self.school).first()
        self.assertIsNotNone(staff)
        self.assertEqual(staff.name, "Jane Wanjiku")
        self.assertEqual(staff.role, "Accountant")
        self.assertEqual(staff.national_id, "12345678")

    def test_add_staff_requires_name_and_valid_role(self):
        from results.models import StaffRecord
        resp = self._add(name="", role="Accountant")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(StaffRecord.objects.count(), 0, "empty name must be rejected")
        resp = self._add(name="John Doe", role="Not-A-Role")
        self.assertEqual(StaffRecord.objects.count(), 0, "invalid role must be rejected")

    def test_staff_page_lists_staff_with_role_filter(self):
        self._add(name="Jane Wanjiku", role="Accountant")
        self._add(name="Peter Otieno", role="Mentor")
        page = self.client.get(reverse("staff_management"))
        body = page.content.decode()
        self.assertEqual(page.status_code, 200)
        self.assertIn("Jane Wanjiku", body)
        self.assertIn("Peter Otieno", body)
        page = self.client.get(reverse("staff_management"), {"role": "Mentor"})
        body = page.content.decode()
        # assert on the actual table rows (data-name attrs), not flash messages
        self.assertIn("data-name=\"Peter Otieno\"", body)
        self.assertNotIn("data-name=\"Jane Wanjiku\"", body)

    def test_edit_staff_updates_record(self):
        from results.models import StaffRecord
        self._add()
        staff = StaffRecord.objects.get(school=self.school)
        resp = self.client.post(reverse("edit_staff", args=[staff.id]), {
            "name": "Jane W. Kamau",
            "role": "Secretary",
            "email": "new@sa.test",
            "phone": "+254711111111",
            "national_id": "87654321",
        })
        self.assertEqual(resp.status_code, 302)
        staff.refresh_from_db()
        self.assertEqual(staff.name, "Jane W. Kamau")
        self.assertEqual(staff.role, "Secretary")
        self.assertEqual(staff.email, "new@sa.test")

    def test_delete_staff_removes_record(self):
        from results.models import StaffRecord
        self._add()
        staff = StaffRecord.objects.get(school=self.school)
        resp = self.client.post(reverse("delete_staff", args=[staff.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(StaffRecord.objects.filter(id=staff.id).exists())

    def test_cross_school_privacy(self):
        from results.models import StaffRecord
        self._add(name="Private Jane")
        other = School.objects.create(name="Other School", code="OS")
        other_user = User.objects.create_user(username="other_admin",
                                              email="o@s.test", password="x",
                                              role="admin")
        other_user.school = other
        other_user.save()
        self.client.force_login(other_user)
        page = self.client.get(reverse("staff_management"))
        body = page.content.decode()
        # other school must not see our staff rows (flash messages may mention
        # the name, so assert on the actual table data)
        self.assertNotIn("data-name=\"Private Jane\"", body)
        self.assertIn("No staff members yet", body)
        self.assertEqual(StaffRecord.objects.filter(school=self.school).count(), 1,
                         "records stay scoped to their own school")

    def test_teacher_signal_creates_staff_record_with_teacher_role(self):
        from results.models import StaffRecord, Teacher
        t = Teacher.objects.create(school=self.school, full_name="Grace Mwangi",
                                   email="grace@s.test")
        rec = StaffRecord.objects.filter(school=self.school, teacher=t).first()
        self.assertIsNotNone(rec, "creating a Teacher must auto-create a StaffRecord")
        self.assertEqual(rec.role, "Teacher")
        self.assertEqual(rec.name, "Grace Mwangi")
        self.assertEqual(rec.email, "grace@s.test")

    def test_teacher_appears_in_staff_table(self):
        from results.models import Teacher
        Teacher.objects.create(school=self.school, full_name="Peter Kamau",
                               email="peter@s.test")
        page = self.client.get(reverse("staff_management"))
        body = page.content.decode()
        self.assertEqual(page.status_code, 200)
        self.assertIn("data-name=\"Peter Kamau\"", body)
        self.assertIn(">Teacher</span>", body)

    def test_teacher_edit_syncs_staff_name(self):
        from results.models import StaffRecord, Teacher
        t = Teacher.objects.create(school=self.school, full_name="Old Name",
                                   email="old@s.test")
        t.full_name = "New Name"
        t.save()
        rec = StaffRecord.objects.get(school=self.school, teacher=t)
        self.assertEqual(rec.name, "New Name", "teacher rename must sync to staff")
        self.assertEqual(rec.role, "Teacher")

    def test_existing_teacher_backfilled_on_staff_page_visit(self):
        from results.models import StaffRecord, Teacher
        # Simulate a teacher created BEFORE the sync existed (no signal fired).
        t = Teacher.objects.create(school=self.school, full_name="Backfilled",
                                   email="b@s.test")
        StaffRecord.objects.filter(teacher=t).delete()
        self.assertFalse(StaffRecord.objects.filter(teacher=t).exists())
        self.client.get(reverse("staff_management"))
        rec = StaffRecord.objects.filter(school=self.school, teacher=t).first()
        self.assertIsNotNone(rec, "view must backfill existing teachers into staff")
        self.assertEqual(rec.role, "Teacher")



class StaffPermissionsTests(TestCase):
    """The dashboard's Staff Permissions table lists teachers AND staff, every
    checkbox actually persists (including the extended ones), and the granted
    access is enforced on the real views."""

    def setUp(self):
        from django.core.cache import cache
        from results.models import StaffRecord
        # The dashboard's summary cards are cached per school for 30 s. A
        # fresh test must not read a summary another test warmed.
        cache.clear()
        self.school = School.objects.create(name="Perm Academy", code="PA")
        self.user = User.objects.create_user(username="perm_admin",
                                             email="pa@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.teacher = Teacher.objects.create(school=self.school,
                                              full_name="Perm Teacher",
                                              email="pt@s.test")
        # The summary shows teachers who have a permission row; one is made
        # for this teacher so the row is listed.
        self.teacher.teacherpermission
        self.staff = StaffRecord.objects.create(school=self.school,
                                                name="Perm Staff",
                                                role="Secretary",
                                                email="ps@s.test")

    def test_permission_table_lists_teachers_and_staff(self):
        page = self.client.get(reverse("school_admin_dashboard"))
        body = page.content.decode()
        self.assertEqual(page.status_code, 200)
        self.assertIn("Staff Permissions", body)
        # The dashboard card is the compact granted-count summary; the
        # editable matrix is on the Staff Permissions page.
        self.assertIn("Perm Teacher", body)
        self.assertIn("Perm Staff", body)
        self.assertIn("Manage Permissions", body)

    def test_bulk_save_persists_extended_fields_for_teacher_and_staff(self):
        from results.models import StaffPermission
        resp = self.client.post(reverse("bulk_update_staff_permissions"), {
            f"log_attendance_t{self.teacher.id}": "on",
            f"off_duty_s{self.staff.id}": "on",
            f"upload_t{self.teacher.id}": "on",
        })
        self.assertEqual(resp.status_code, 302)
        self.teacher.teacherpermission.refresh_from_db()
        self.assertTrue(self.teacher.teacherpermission.can_log_attendance)
        self.assertTrue(self.teacher.teacherpermission.can_upload_marks)
        self.assertFalse(self.teacher.teacherpermission.can_manage_exams,
                         "unticked boxes must stay off")
        sp = StaffPermission.objects.get(staff=self.staff)
        self.assertTrue(sp.can_apply_off_duty)
        self.assertFalse(sp.can_upload_marks)

    def test_upload_marks_enforced_for_teacher_without_permission(self):
        # Teacher has no permissions by default -> blocked.
        tuser = User.objects.create_user(username="perm_teacher",
                                         email="pt@s.test", password="x",
                                         role="teacher")
        tuser.school = self.school
        tuser.save()
        self.client.force_login(tuser)
        resp = self.client.get(reverse("upload_marks"))
        self.assertEqual(resp.status_code, 302)
        # Denied teachers land on the Access-Denied experience (not a bare
        # dashboard bounce), matching the sidebar's visible-but-locked UX.
        self.assertEqual(resp.url, reverse("module_locked", kwargs={"key": "marks"}) + "?reason=perm")
        # Grant the permission -> allowed.
        self.teacher.teacherpermission.can_upload_marks = True
        self.teacher.teacherpermission.save()
        resp = self.client.get(reverse("upload_marks"))
        self.assertEqual(resp.status_code, 200)

    def test_admin_always_bypasses_permission_checks(self):
        resp = self.client.get(reverse("upload_marks"))
        self.assertEqual(resp.status_code, 200)


class ResultFormDedupeTests(TestCase):
    """Add-Results dropdowns never repeat the same subject/term/exam name;
    the same exam name in a different year stays visible with the year."""

    def setUp(self):
        from results.forms import ResultForm
        self.school = School.objects.create(name="Dedupe Academy", code="DA")
        self.user = User.objects.create_user(username="dedupe_admin",
                                             email="da@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.form_cls = ResultForm

    def test_subjects_deduplicated_by_name(self):
        from results.models import Subject
        Subject.objects.create(school=self.school, name="Math")
        Subject.objects.create(school=self.school, name="Math")
        Subject.objects.create(school=self.school, name="English")
        form = self.form_cls(school=self.school)
        names = [c[1] for c in form.fields["subject"].choices]
        self.assertEqual(names.count("Math"), 1)
        self.assertIn("English", names)

    def test_exams_same_name_different_years_both_shown_with_year(self):
        from results.models import Exam
        Exam.objects.create(school=self.school, name="End Term 1", year=2025)
        Exam.objects.create(school=self.school, name="End Term 1", year=2026)
        Exam.objects.create(school=self.school, name="End Term 1", year=2025)  # exact dup
        form = self.form_cls(school=self.school)
        labels = [c[1] for c in form.fields["exam"].choices]
        self.assertEqual(labels.count("End Term 1 (2025)"), 1)
        self.assertEqual(labels.count("End Term 1 (2026)"), 1)

    def test_terms_deduplicated_by_name(self):
        from results.models import Term
        Term.objects.create(school=self.school, name="Term 1")
        Term.objects.create(school=self.school, name="Term 1")
        form = self.form_cls(school=self.school)
        names = [c[1] for c in form.fields["term"].choices]
        self.assertEqual(names.count("Term 1"), 1)


class SidebarPermissionsTests(TestCase):
    """Every sidebar button is a column in Staff Permissions, the sidebar is
    permission-driven, and view-level enforcement is real on both results
    views and feature-module dashboards."""

    def setUp(self):
        from datetime import timedelta
        from results.models import SchoolSubscription, StaffRecord
        self.school = School.objects.create(name="Sidebar Academy", code="SB")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=30)},
        )
        self.user = User.objects.create_user(username="sb_admin",
                                             email="sb@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.teacher = Teacher.objects.create(school=self.school,
                                              full_name="SB Teacher",
                                              email="sbt@s.test")

    def _login_teacher(self, username):
        tuser = User.objects.create_user(username=username,
                                         email="sbt@s.test", password="x",
                                         role="teacher")
        tuser.school = self.school
        tuser.save()
        self.client.force_login(tuser)

    def test_permission_table_has_all_sidebar_columns(self):
        page = self.client.get(reverse("school_admin_dashboard"))
        body = page.content.decode()
        self.assertEqual(page.status_code, 200)
        # The dashboard card is a summary now, so the column labels live on
        # the full permissions page, which is also the save surface.
        full_page = self.client.get(reverse("admin_staff_permissions")).content.decode()
        for label in ["Transport", "Health", "ERP", "EduSport", "Library",
                      "Tuition", "Accounting", "Approvals", "Timetable",
                      "Alumni", "Documents", "Assets"]:
            self.assertIn(label, full_page, label)
        # Editable checkboxes live on the full permissions page (the save
        # surface); the dashboard card is the read-only overview.
        full = self.client.get(reverse("admin_staff_permissions"))
        fbody = full.content.decode()
        self.assertEqual(full.status_code, 200)
        self.assertIn('name="transport_t', fbody)
        self.assertIn('name="sports_t', fbody)
        self.assertIn('name="tuition_t', fbody)
        self.assertIn('name="approvals_t', fbody)

    def test_admin_sidebar_shows_everything(self):
        page = self.client.get(reverse("school_admin_dashboard"))
        body = page.content.decode()
        self.assertIn("Transport &amp; Fleet", body)
        self.assertIn("EduSport", body)
        self.assertNotIn("Sports &amp; Clubs", body)
        self.assertIn("Payroll &amp; HR", body)

    def test_sidebar_perms_map_reflects_grants(self):
        from results.views import _sidebar_perms
        perms = _sidebar_perms(self.user)
        self.assertTrue(perms["transport"])
        self.assertTrue(perms["sports"])
        self.assertTrue(perms["approvals"])
        tuser = User.objects.create_user(username="sb_t5",
                                         email="sbt@s.test", password="x",
                                         role="teacher")
        # The grant must hang off the teacher row linked to this login; a
        # teacher row with no user can never reach its own account.
        linked_teacher = Teacher.objects.create(
            school=self.school, full_name="SB Five", email="sb_t5@s.test",
            user=tuser)
        linked_teacher.teacherpermission
        perms = _sidebar_perms(tuser)
        self.assertFalse(perms["transport"])
        self.assertFalse(perms["sports"])
        self.assertFalse(perms["staff"])
        linked = linked_teacher.teacherpermission
        linked.can_access_transport = True
        linked.save()
        # Both the permission row and the finished map are memoised on the
        # user instance; a real request resolves them fresh.
        tuser.__dict__.pop("_perm_record_cache", None)
        tuser.__dict__.pop("_sidebar_perms_cache", None)
        perms = _sidebar_perms(tuser)
        self.assertTrue(perms["transport"])
        self.assertFalse(perms["sports"])

    def test_bulk_save_persists_new_sidebar_fields(self):
        resp = self.client.post(reverse("bulk_update_staff_permissions"), {
            f"transport_t{self.teacher.id}": "on",
            f"sports_t{self.teacher.id}": "on",
            f"tuition_t{self.teacher.id}": "on",
        })
        self.assertEqual(resp.status_code, 302)
        self.teacher.teacherpermission.refresh_from_db()
        self.assertTrue(self.teacher.teacherpermission.can_access_transport)
        self.assertTrue(self.teacher.teacherpermission.can_access_sports)
        self.assertTrue(self.teacher.teacherpermission.can_manage_tuition)
        self.assertFalse(self.teacher.teacherpermission.can_manage_accounting,
                         "unticked columns must stay off")

    def test_curriculum_grant_visible_on_teacher_dashboard(self):
        """The dashboard Lesson Plans button reads sidebar_perms.curriculum,
        an admin-only grant outside _PERM_FIELDS. The full permissions page
        must expose it, a Curriculum-only POST must still save the row, and
        the grant must reach the teacher's sidebar map."""
        from results.views import _sidebar_perms
        # The full permissions page renders the Curriculum columns.
        full = self.client.get(reverse("admin_staff_permissions"))
        fbody = full.content.decode()
        self.assertEqual(full.status_code, 200)
        self.assertIn('name="curriculum_t', fbody)
        self.assertIn('name="curriculum_manage_t', fbody)

        # A POST ticking ONLY Curriculum still saves the row.
        resp = self.client.post(reverse("bulk_update_staff_permissions"), {
            f"curriculum_t_{self.teacher.id}": "on",
        })
        self.assertEqual(resp.status_code, 302)
        self.teacher.teacherpermission.refresh_from_db()
        self.assertTrue(self.teacher.teacherpermission.can_access_curriculum)
        self.assertFalse(self.teacher.teacherpermission.can_manage_curriculum)

        # The teacher's sidebar map now exposes the grant (Lesson Plans
        # quick action unlocks) and _perm enforcement agrees.
        self._login_teacher("sb_t6")
        perms = _sidebar_perms(self.client.session.get("_auth_user_id") and
                               self.client.request().wsgi_request.user)
        # Simpler: resolve through the request user the client maintains.
        from django.contrib.auth import get_user_model
        tuser = get_user_model().objects.get(username="sb_t6")
        perms = _sidebar_perms(tuser)
        self.assertTrue(perms["curriculum"])

    def test_fees_dashboard_enforced_without_permission(self):
        self._login_teacher("sb_t2")
        resp = self.client.get(reverse("defaulters"))
        self.assertEqual(resp.status_code, 302)
        # Denials land on the Access-Denied card ("fees" is not lockable, so
        # teachers fall back to the dashboard with an explanatory message).
        self.assertIn(resp.url, [reverse("teacher_dashboard"),
                                 reverse("module_locked", kwargs={"key": "fees"})])
        self.teacher.teacherpermission.can_manage_fees = True
        self.teacher.teacherpermission.save()
        resp = self.client.get(reverse("defaulters"))
        self.assertEqual(resp.status_code, 200)

    def test_sports_dashboard_enforced(self):
        self._login_teacher("sb_t3")
        resp = self.client.get(reverse("module_sports:dashboard"))
        # The module renders its branded Access-Denied card instead of a
        # redirect, but the denial is still server-side.
        self.assertEqual(resp.status_code, 403)
        self.assertIn("Feature access restricted", resp.content.decode())
        self.teacher.teacherpermission.can_access_sports = True
        self.teacher.teacherpermission.save()
        resp = self.client.get(reverse("module_sports:dashboard"))
        self.assertEqual(resp.status_code, 200)

    def test_library_dashboard_enforced(self):
        self._login_teacher("sb_t4")
        resp = self.client.get(reverse("module_library:dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(resp.url, [reverse("module_locked", kwargs={"key": "library"}) + "?reason=perm",
                                 reverse("teacher_dashboard")])
        self.teacher.teacherpermission.can_access_library = True
        self.teacher.teacherpermission.save()
        # Teachers are routed to the teacher-facing Academic hub,
        # not the librarian desk (teachers create, admins approve).
        resp = self.client.get(reverse("module_library:dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("module_library:academic"))


class FeeStructureInvoiceTests(TestCase):
    """Saving a fee structure auto-creates an invoice for every student in the
    selected class: tuition + other fees + other charges (per term), plus any
    balance carried forward from earlier terms — with no duplicates on re-save.
    """

    def setUp(self):
        from datetime import timedelta
        from results.models import SchoolSubscription
        self.school = School.objects.create(name="Fee Struct Academy", code="FS")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=30)},
        )
        self.user = User.objects.create_user(username="fs_admin",
                                             email="fs@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.klass = SchoolClass.objects.create(name="Grade 4",
                                                school=self.school)
        self.s1 = Student.objects.create(school=self.school,
                                         student_class=self.klass,
                                         name="Student One",
                                         student_id="FS/001")
        self.s2 = Student.objects.create(school=self.school,
                                         student_class=self.klass,
                                         name="Student Two",
                                         student_id="FS/002")

    def _post_structure(self, **overrides):
        data = {
            "student_class": self.klass.id,
            "term": "Term 1",
            "academic_year": "2026",
            "effective_from": "2026-01-01",
            "tuition_rate": "day",
            "tuition_day_scholar": "24000",
            "tuition_boarding": "85000",
            "tuition_weekly_boarding": "48000",
            "other_name[]": ["Activity Fee", "Exam Fee"],
            "other_amount[]": ["2000", "2500"],
            "other_remarks[]": ["Co-curricular", "Internal exams"],
            "charge_name[]": ["Transport"],
            "charge_amount[]": ["6000"],
            "charge_remarks[]": ["Per term"],
        }
        data.update(overrides)
        return self.client.post(reverse("fee_structure"), data)

    def test_invoices_generated_for_every_student_in_class(self):
        from results.models import Invoice
        resp = self._post_structure()
        self.assertEqual(resp.status_code, 302)
        invoices = Invoice.objects.filter(term="Term 1",
                                          academic_year=2026)
        self.assertEqual(invoices.count(), 2)
        # 24000 tuition + 2000 + 2500 other fees + 6000 charge = 34500
        for inv in invoices:
            self.assertEqual(inv.tuition, 24000)
            self.assertEqual(inv.other_fees, 10500)
            self.assertEqual(inv.grand_total, 34500)
            self.assertEqual(inv.balance_brought_forward, 0)
            self.assertEqual(inv.status, "Pending")
        self.assertEqual({i.student for i in invoices},
                         {self.s1, self.s2})

    def test_no_duplicate_invoices_when_structure_resaved(self):
        from results.models import Invoice
        self._post_structure()
        # same class/term/year -> structure updated, invoices NOT duplicated
        self._post_structure(tuition_day_scholar="26000")
        invoices = Invoice.objects.filter(term="Term 1", academic_year=2026)
        self.assertEqual(invoices.count(), 2)
        from results.models import FeeStructure
        self.assertEqual(FeeStructure.objects.filter(
            student_class=self.klass, term="Term 1",
            academic_year=2026).count(), 1)
        structure = FeeStructure.objects.get(student_class=self.klass,
                                             term="Term 1",
                                             academic_year=2026)
        self.assertEqual(structure.tuition_day_scholar, 26000)
        # invoices from the first save are untouched (kept, not regenerated)
        self.assertEqual(invoices.first().tuition, 24000)

    def test_balance_brought_forward_included(self):
        from results.models import Invoice
        # existing unpaid invoice for s1 from a previous term/year
        Invoice.objects.create(
            student=self.s1, school=self.school, term="Term 2",
            academic_year=2025, invoice_number="FS-BF-0001",
            tuition=10000, transport=0, other_fees=0,
        )
        self._post_structure()
        inv_s1 = Invoice.objects.get(student=self.s1, term="Term 1",
                                     academic_year=2026)
        inv_s2 = Invoice.objects.get(student=self.s2, term="Term 1",
                                     academic_year=2026)
        self.assertEqual(inv_s1.balance_brought_forward, 10000)
        self.assertEqual(inv_s1.grand_total, 34500 + 10000)
        self.assertEqual(inv_s2.balance_brought_forward, 0)
        self.assertEqual(inv_s2.grand_total, 34500)

    def test_boarding_rate_used_when_selected(self):
        from results.models import Invoice
        # Students now default to Day Scholar, so the form's tuition_rate
        # select only applies to legacy students without an explicit type.
        for student in (self.s1, self.s2):
            student.student_type = ""
            student.save()
        self._post_structure(tuition_rate="boarding")
        inv = Invoice.objects.get(student=self.s1, term="Term 1",
                                  academic_year=2026)
        # 85000 tuition + 10500 other = 95500
        self.assertEqual(inv.tuition, 85000)
        self.assertEqual(inv.grand_total, 95500)

    def test_page_renders_document_sections(self):
        page = self.client.get(reverse("fee_structure"))
        body = page.content.decode()
        self.assertEqual(page.status_code, 200)
        self.assertIn("TUITION FEES (PER TERM)", body)
        self.assertIn("OTHER FEES (PER TERM)", body)
        self.assertIn("OTHER CHARGES (OPTIONAL)", body)
        self.assertIn("Save Fee Structure", body)
        self.assertIn("Fee Struct Academy", body)



class StudentTypeTests(TestCase):
    """Student Type (Day Scholar / Boarding / Weekly Boarding) drives the
    student-list badge, the admission form, and the fee-structure invoice
    tuition column — with all legacy students defaulting to Day Scholar."""

    def setUp(self):
        from datetime import timedelta
        from results.models import SchoolSubscription, Invoice
        self.school = School.objects.create(name="Type Academy", code="TA")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=30)},
        )
        self.user = User.objects.create_user(username="type_admin",
                                             email="type@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.klass = SchoolClass.objects.create(name="Grade 6",
                                                school=self.school)

    def test_new_students_default_to_day_scholar(self):
        student = Student.objects.create(school=self.school,
                                         student_class=self.klass,
                                         name="Default Kid",
                                         student_id="TA/001")
        self.assertEqual(student.student_type, "Day Scholar")
        self.assertEqual(student.student_type_label, "Dayscholar")

    def test_student_type_label_maps_to_boarder_and_dayscholar(self):
        boarding = Student.objects.create(school=self.school,
                                          student_class=self.klass,
                                          name="Boarding Kid",
                                          student_id="TA/002",
                                          student_type="Boarding")
        weekly = Student.objects.create(school=self.school,
                                        student_class=self.klass,
                                        name="Weekly Kid",
                                        student_id="TA/003",
                                        student_type="Weekly Boarding")
        day = Student.objects.create(school=self.school,
                                     student_class=self.klass,
                                     name="Day Kid",
                                     student_id="TA/004",
                                     student_type="Day Scholar")
        self.assertEqual(boarding.student_type_label, "Boarder")
        self.assertEqual(weekly.student_type_label, "Boarder")
        self.assertEqual(day.student_type_label, "Dayscholar")

    def test_student_list_shows_student_type_column(self):
        from results.models import Student
        Student.objects.create(school=self.school, student_class=self.klass,
                               name="Boarding Kid", student_id="TA/005",
                               student_type="Boarding")
        Student.objects.create(school=self.school, student_class=self.klass,
                               name="Day Kid", student_id="TA/006",
                               student_type="Day Scholar")
        resp = self.client.get(reverse("student_list"))
        body = resp.content.decode()
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Student Type", body)
        self.assertIn("Boarder", body)
        self.assertIn("Dayscholar", body)

    def test_add_student_form_saves_student_type(self):
        resp = self.client.post(reverse("add_student"), {
            "name": "Typed Newbie",
            "gender": "Female",
            "student_type": "Boarding",
            "student_class": self.klass.id,
            "date_of_birth": "2015-06-01",
            "parent_name": "Parent",
            "parent_phone": "0700000000",
        })
        self.assertEqual(resp.status_code, 302)
        student = Student.objects.get(name="Typed Newbie")
        self.assertEqual(student.student_type, "Boarding")
        self.assertEqual(student.student_type_label, "Boarder")

    def test_invoice_uses_each_students_own_tuition_column(self):
        from results.models import Invoice, FeeStructure
        s_day = Student.objects.create(school=self.school,
                                       student_class=self.klass,
                                       name="Day Kid", student_id="TA/007",
                                       student_type="Day Scholar")
        s_board = Student.objects.create(school=self.school,
                                         student_class=self.klass,
                                         name="Board Kid",
                                         student_id="TA/008",
                                         student_type="Boarding")
        s_weekly = Student.objects.create(school=self.school,
                                          student_class=self.klass,
                                          name="Weekly Kid",
                                          student_id="TA/009",
                                          student_type="Weekly Boarding")
        resp = self.client.post(reverse("fee_structure"), {
            "student_class": self.klass.id,
            "term": "Term 2",
            "academic_year": "2026",
            "effective_from": "2026-05-01",
            "tuition_rate": "day",
            "tuition_day_scholar": "24000",
            "tuition_boarding": "85000",
            "tuition_weekly_boarding": "48000",
            "other_name[]": ["Activity Fee"],
            "other_amount[]": ["2000"],
            "other_remarks[]": ["Co-curricular"],
            "charge_name[]": [""],
            "charge_amount[]": [""],
            "charge_remarks[]": [""],
        })
        self.assertEqual(resp.status_code, 302)
        invoices = {i.student.student_id: i for i in Invoice.objects.filter(
            term="Term 2", academic_year=2026)}
        self.assertEqual(set(invoices), {"TA/007", "TA/008", "TA/009"})
        # day scholar → day column (24,000), boarding → boarding column (85,000)
        self.assertEqual(invoices["TA/007"].tuition, 24000)
        self.assertEqual(invoices["TA/008"].tuition, 85000)
        self.assertEqual(invoices["TA/009"].tuition, 48000)
        # all share the same other-fee line
        self.assertEqual(invoices["TA/007"].other_fees, 2000)


class FeeInvoiceLinkTests(TestCase):
    """Fee payments auto-link to their Invoice so paid / balance / status stay
    in sync, and exactly ONE Ledger entry is written per payment."""

    def setUp(self):
        from datetime import timedelta
        from decimal import Decimal

        from results.models import (Invoice, Fee, Ledger,
                                    SchoolSubscription)

        self.Decimal = Decimal
        self.school = School.objects.create(name="Link Academy", code="LK")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=30)},
        )
        self.user = User.objects.create_user(username="lk_admin",
                                             email="lk@s.test", password="x",
                                             role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.klass = SchoolClass.objects.create(name="Grade 5",
                                                school=self.school)
        self.student = Student.objects.create(
            school=self.school, student_class=self.klass,
            name="Link Student", student_id="LK/001")
        # 24,000 tuition + 2,000 other fees = 26,000 grand total (Term 1)
        self.invoice = Invoice.objects.create(
            school=self.school, student=self.student, term="Term 1",
            academic_year=2026, invoice_number="LK-INV-0001",
            tuition=self.Decimal("24000.00"),
            other_fees=self.Decimal("2000.00"))

    def test_fee_autolinks_invoice_and_syncs_paid_balance_status(self):
        from results.models import Fee
        fee = Fee.objects.create(school=self.school, student=self.student,
                                 amount=self.Decimal("26000.00"), term="Term 1",
                                 category="Fee", payment_method="Cash")
        self.assertEqual(fee.invoice_id, self.invoice.id)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_amount, self.Decimal("26000.00"))
        self.assertEqual(self.invoice.balance, self.Decimal("0.00"))
        self.assertEqual(self.invoice.status, "Paid")

    def test_partial_payment_sets_partially_paid(self):
        from results.models import Fee
        Fee.objects.create(school=self.school, student=self.student,
                           amount=self.Decimal("10000.00"), term="Term 1",
                           category="Fee", payment_method="Cash")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_amount, self.Decimal("10000.00"))
        self.assertEqual(self.invoice.balance, self.Decimal("16000.00"))
        self.assertEqual(self.invoice.status, "Partially Paid")

    def test_single_ledger_entry_per_payment_with_invoice_link(self):
        from results.models import Fee, Ledger
        Fee.objects.create(school=self.school, student=self.student,
                           amount=self.Decimal("5000.00"), term="Term 1",
                           category="Fee", payment_method="Cash")
        ledger = Ledger.objects.filter(student=self.student,
                                       transaction_type="PAYMENT")
        self.assertEqual(ledger.count(), 1)
        self.assertEqual(ledger.first().invoice_id, self.invoice.id)

    def test_dashboard_payment_post_links_invoice(self):
        from results.models import Fee, Ledger
        resp = self.client.post(reverse("defaulters"), {
            "student": self.student.id,
            "amount": "26000",
            "payment_method": "Cash",
            "category": "Fee",
            "term": "Term 1",
            "date_paid": "2026-01-15",
        })
        self.assertEqual(resp.status_code, 302)
        fee = Fee.objects.get(student=self.student)
        self.assertEqual(fee.invoice_id, self.invoice.id)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_amount, self.Decimal("26000.00"))
        self.assertEqual(self.invoice.status, "Paid")
        self.assertEqual(
            Ledger.objects.filter(student=self.student,
                                  transaction_type="PAYMENT").count(), 1)

    def test_add_fee_post_links_invoice(self):
        from results.models import Fee, Ledger
        resp = self.client.post(reverse("add_fee"), {
            "student": self.student.id,
            "amount": "26000",
            "payment_method": "Cash",
            "category": "Fee",
            "term": "Term 1",
        })
        self.assertEqual(resp.status_code, 302)
        fee = Fee.objects.get(student=self.student)
        self.assertEqual(fee.invoice_id, self.invoice.id)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "Paid")
        self.assertEqual(
            Ledger.objects.filter(student=self.student,
                                  transaction_type="PAYMENT").count(), 1)


class HrStaffDropdownTests(TestCase):
    """The HR contract / leave / payroll dropdowns list every staff member —
    manually added staff AND teachers (who become staff automatically)."""

    def setUp(self):
        from datetime import timedelta
        from decimal import Decimal

        from results.models import (Contract, SchoolSubscription, StaffRecord,
                                    Teacher, TeacherPermission)

        self.Decimal = Decimal
        self.school = School.objects.create(name="HR Academy", code="HR")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=30)},
        )
        self.admin = User.objects.create_user(username="hr_admin",
                                              email="hr@s.test", password="x",
                                              role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

        # A teacher with a login account (becomes staff automatically via the
        # post_save signal on Teacher).
        self.teacher_user = User.objects.create_user(username="hr_teacher",
                                                     email="tch@s.test",
                                                     password="x")
        self.teacher = Teacher.objects.create(school=self.school,
                                              full_name="Teach T. One",
                                              email="tch@s.test",
                                              user=self.teacher_user)

        # A manually added staff member with no login account yet.
        self.staff = StaffRecord.objects.create(
            school=self.school, name="Jane Secretary",
            role="Secretary", email="jane@hr.test", phone="0700000000")

    def test_dropdown_shows_manual_staff_and_teachers(self):
        resp = self.client.get(reverse("hr_dashboard"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Jane Secretary", html)
        self.assertIn("Teach T. One", html)
        self.assertIn('name="staff_id"', html)

    def test_teacher_appears_via_auto_staff_sync(self):
        from results.models import StaffRecord
        rec = StaffRecord.objects.get(teacher=self.teacher)
        self.assertEqual(rec.role, "Teacher")
        self.assertEqual(rec.name, "Teach T. One")

    def test_performance_review_uses_school_staff_records(self):
        from modules.erp.models import StaffPerformanceReview

        resp = self.client.get(reverse("hr_performance_reviews"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Jane Secretary", body)
        self.assertIn("Teach T. One", body)

        resp = self.client.post(reverse("hr_review_add"), {
            "staff_id": self.staff.pk,
            "review_period": "Term 1 2026",
            "overall_rating": "4",
            "strengths": "Reliable",
        })
        self.assertEqual(resp.status_code, 302)
        review = StaffPerformanceReview.objects.get(school=self.school)
        self.assertEqual(review.staff_id, self.staff.pk)
        self.assertEqual(review.staff.name, "Jane Secretary")

    def test_add_contract_with_manual_staff_provisions_user(self):
        from results.models import Contract
        resp = self.client.post(reverse("add_contract"), {
            "staff_id": self.staff.id,
            "contract_type": "permanent",
            "start_date": "2026-01-05",
            "basic_salary": "45000",
            "job_title": "Secretary",
        })
        self.assertEqual(resp.status_code, 302)
        contract = Contract.objects.filter(school=self.school).first()
        self.assertIsNotNone(contract)
        self.assertEqual(contract.basic_salary, self.Decimal("45000"))
        self.assertEqual(contract.user.email, "jane@hr.test")
        self.assertEqual(contract.user.get_full_name(), "Jane Secretary")

    def test_add_contract_with_teacher_uses_teacher_user(self):
        from results.models import Contract, StaffRecord
        rec = StaffRecord.objects.get(teacher=self.teacher)
        resp = self.client.post(reverse("add_contract"), {
            "staff_id": rec.id,
            "contract_type": "contract",
            "start_date": "2026-02-01",
            "basic_salary": "60000",
        })
        self.assertEqual(resp.status_code, 302)
        contract = Contract.objects.filter(school=self.school).first()
        self.assertEqual(contract.user_id, self.teacher_user.id)

    def test_add_leave_request_with_manual_staff(self):
        from results.models import LeaveRequest
        resp = self.client.post(reverse("add_leave_request"), {
            "staff_id": self.staff.id,
            "leave_type": "annual",
            "start_date": "2026-03-01",
            "end_date": "2026-03-05",
            "reason": "Family event",
        })
        self.assertEqual(resp.status_code, 302)
        leave = LeaveRequest.objects.filter(school=self.school).first()
        self.assertIsNotNone(leave)
        self.assertEqual(leave.user.email, "jane@hr.test")
        self.assertEqual(leave.days_count, 5)


class PayrollValidationTests(TestCase):
    """Payroll inputs are clamped so oversized values can never be stored —
    oversized decimals crash the HR page with decimal.InvalidOperation when
    Django reads them back (field max_digits is not enforced on save)."""

    def setUp(self):
        from datetime import timedelta

        from results.models import SchoolSubscription, StaffRecord

        self.school = School.objects.create(name="Payroll Academy", code="PR")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=30)},
        )
        self.admin = User.objects.create_user(username="pr_admin",
                                              email="pr@s.test", password="x",
                                              role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.staff = StaffRecord.objects.create(
            school=self.school, name="Pay Staff",
            role="Accountant", email="pay@pr.test", phone="0700000001")

    def test_generate_payroll_clamps_oversized_inputs(self):
        from decimal import Decimal

        from results.models import PayrollRecord
        resp = self.client.post(reverse("generate_payroll"), {
            "staff_id": self.staff.id,
            "month": "1",
            "year": "2026",
            "basic_salary": "70000",
            "nhif": "8999997788",
            "sacco_loan": "778888",
            "other_deductions": "9999000",
        })
        self.assertEqual(resp.status_code, 302)
        pr = PayrollRecord.objects.get(school=self.school)
        self.assertEqual(pr.nhif, Decimal("99999999"))  # clamped to capacity
        self.assertEqual(pr.sacco_loan, Decimal("778888"))  # small values kept
        self.assertEqual(pr.basic_salary, Decimal("70000"))
        self.assertEqual(pr.gross_salary, Decimal("70000"))

    def test_generate_payroll_negative_inputs_become_zero(self):
        from decimal import Decimal

        from results.models import PayrollRecord
        resp = self.client.post(reverse("generate_payroll"), {
            "staff_id": self.staff.id,
            "month": "2",
            "year": "2026",
            "basic_salary": "90000",
            "paye": "-5000",
        })
        self.assertEqual(resp.status_code, 302)
        pr = PayrollRecord.objects.get(school=self.school)
        self.assertEqual(pr.paye, Decimal("0"))
        self.assertEqual(pr.net_salary, Decimal("90000"))

    def test_hr_page_renders_with_payroll_records(self):
        from results.models import PayrollRecord
        self.client.post(reverse("generate_payroll"), {
            "staff_id": self.staff.id,
            "month": "3",
            "year": "2026",
            "basic_salary": "85000",
            "nhif": "1700",
        })
        self.assertEqual(PayrollRecord.objects.filter(school=self.school).count(), 1)
        resp = self.client.get(reverse("hr_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Pay Staff", resp.content.decode())


class AccountantDashboardTests(TestCase):
    """The merged Accountant Dashboard renders for admins, is permission-gated
    per tab for staff, and its term/year filter feeds the KPIs."""

    def setUp(self):
        from results.models import StaffRecord, Term
        self.school = School.objects.create(name="Acct Academy", code="AA")
        self.admin = User.objects.create_user(username="acct_admin",
                                              email="aa@s.test", password="x",
                                              role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.staff = StaffRecord.objects.create(school=self.school,
                                                name="Acct Staff",
                                                role="Accountant",
                                                email="acc@s.test")
        Term.objects.get_or_create(school=self.school, name="Term 1")

    def _acct_user(self, granted):
        from results.models import StaffPermission
        user = User.objects.create_user(username="acct_user",
                                        email="acc@s.test", password="x",
                                        role="staff")
        user.school = self.school
        user.save()
        sp, _ = StaffPermission.objects.get_or_create(staff=self.staff)
        for key, val in granted.items():
            setattr(sp, key, val)
        sp.save()
        self.client.force_login(user)
        return user

    def test_admin_sees_dashboard_with_all_tabs(self):
        resp = self.client.get(reverse("accountant_dashboard"))
        body = resp.content.decode()
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Accountant", body)
        self.assertIn("Collected", body)
        self.assertIn("Outstanding", body)

    def test_accountant_granted_fees_sees_fee_tabs_only(self):
        self._acct_user({"can_manage_fees": True, "can_manage_accountant": True})
        resp = self.client.get(reverse("accountant_dashboard"))
        body = resp.content.decode()
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Payments", body)
        # un-granted features must not render as visible tab buttons
        self.assertNotIn("showTab('cashbook'", body)
        self.assertNotIn("showTab('expenses'", body)
        self.assertNotIn("showTab('payroll'", body)

    def test_accountant_without_accountant_perm_denied(self):
        self._acct_user({})
        resp = self.client.get(reverse("accountant_dashboard"))
        self.assertEqual(resp.status_code, 302)

    def test_payment_tab_respects_term_filter(self):
        self._acct_user({"can_manage_fees": True, "can_manage_accountant": True})
        resp = self.client.get(reverse("accountant_dashboard") + "?term=Term%201")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Term 1", resp.content.decode())


class AccountantMergedHubTests(TestCase):
    """The Accountant Dashboard is the single central hub for every money
    feature: the moved Fees-Dashboard tabs render, receipt history downloads
    as PDF, the permissions tab is admin-only, and the old sidebar buttons
    (Fees Dashboard / Accounting & Cashbook) are gone."""

    def setUp(self):
        from decimal import Decimal
        from results.models import StaffRecord, Term, SchoolClass, Student, Fee
        self.school = School.objects.create(name="Merged Hub Academy", code="MH")
        self.admin = User.objects.create_user(username="mh_admin",
                                              email="mh@s.test", password="x",
                                              role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.staff = StaffRecord.objects.create(school=self.school,
                                                name="Merged Accountant",
                                                role="Accountant",
                                                email="mhacc@s.test")
        self.cls = SchoolClass.objects.create(name="Form 1", school=self.school)
        self.student = Student.objects.create(school=self.school,
                                              student_id="MH/001",
                                              name="Hub Student",
                                              student_class=self.cls)
        Fee.objects.create(school=self.school, student=self.student,
                           amount=Decimal("12000.00"), term="Term 1",
                           category="Fee", payment_method="Cash",
                           received_by=self.admin)
        Term.objects.get_or_create(school=self.school, name="Term 1")

    def _user(self, granted):
        from results.models import StaffPermission
        user = User.objects.create_user(username="mh_user",
                                        email="mhacc@s.test", password="x",
                                        role="staff")
        user.school = self.school
        user.save()
        sp, _ = StaffPermission.objects.get_or_create(staff=self.staff)
        for key, val in granted.items():
            setattr(sp, key, val)
        sp.save()
        self.client.force_login(user)
        return user

    def test_fees_user_sees_all_moved_tabs(self):
        self._user({"can_manage_fees": True, "can_manage_accountant": True})
        resp = self.client.get(reverse("accountant_dashboard"))
        body = resp.content.decode()
        self.assertEqual(resp.status_code, 200)
        for tab in ["students", "statements", "trends", "receipt_history",
                    "income", "daily", "methods", "store"]:
            self.assertIn(f"showTab('{tab}'", body)
        # student finance records render with the seeded payment
        self.assertIn("Hub Student", body)
        self.assertIn("KES 12000.00", body)

    def test_permissions_tab_is_admin_only(self):
        self._user({"can_manage_fees": True, "can_manage_accountant": True})
        resp = self.client.get(reverse("accountant_dashboard"))
        self.assertNotIn("showTab('permissions'", resp.content.decode())
        # admin sees it
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("accountant_dashboard"))
        self.assertIn("showTab('permissions'", resp.content.decode())

    def test_accountant_with_only_accounting_perm_can_access(self):
        # Accounting-only users still reach the hub (cashbook etc.)
        self._user({"can_manage_accounting": True, "can_manage_accountant": True})
        resp = self.client.get(reverse("accountant_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("showTab('cashbook'", resp.content.decode())

    def test_receipt_history_pdf_downloads_on_hub(self):
        self._user({"can_manage_fees": True, "can_manage_accountant": True})
        resp = self.client.get(reverse("accountant_dashboard"), {"download": "1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_old_sidebar_buttons_removed_hub_kept(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        body = resp.content.decode()
        # old standalone buttons are gone
        self.assertNotIn("Fees Dashboard", body)
        self.assertNotIn("Accounting &amp; Cashbook", body)
        # the single central hub button remains
        self.assertIn(reverse("accountant_dashboard"), body)

    def test_no_money_permission_still_denied(self):
        self._user({})
        resp = self.client.get(reverse("accountant_dashboard"))
        self.assertEqual(resp.status_code, 302)


class AccountantDefaultersTabTests(TestCase):
    """The Defaulters tab must list every student with an unpaid invoice and
    read its balances from the billing records, not from the ledger journal."""

    def setUp(self):
        from decimal import Decimal
        from results.models import SchoolClass, Student, Fee, Invoice, Term
        self.school = School.objects.create(name="Defaulter Academy", code="DA")
        self.admin = User.objects.create_user(username="da_admin",
                                              email="da@s.test", password="x",
                                              role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.cls = SchoolClass.objects.create(name="Form 2", school=self.school)
        self.student = Student.objects.create(school=self.school,
                                              student_id="DA/001",
                                              name="Unpaid Learner",
                                              student_class=self.cls)
        Term.objects.get_or_create(school=self.school, name="Term 1")
        Term.objects.get_or_create(school=self.school, name="Term 2")
        self.invoice = Invoice.objects.create(
            school=self.school, student=self.student, term="Term 1",
            invoice_number="INV-DA-1", academic_year=None,
            tuition=Decimal("50000.00"))
        Fee.objects.create(school=self.school, student=self.student,
                           amount=Decimal("20000.00"), term="Term 1",
                           category="Fee", payment_method="Cash",
                           received_by=self.admin)

    def test_defaulters_tab_lists_student_with_balance(self):
        resp = self.client.get(reverse("accountant_dashboard"))
        body = resp.content.decode()
        self.assertIn('id="tab-defaulters"', body)
        self.assertIn("Unpaid Learner", body)
        self.assertIn("KES 30000", body)      # 50,000 billed - 20,000 paid
        self.assertNotIn("🎉 No defaulters.", body)

    def test_another_terms_payment_does_not_hide_this_terms_defaulter(self):
        # A Term 2 invoice with the money paid in Term 1: the Term 2 balance
        # is still owed, so the term filter must not hide the defaulter.
        from decimal import Decimal
        from results.models import Fee, Invoice, Student
        other = Student.objects.create(school=self.school,
                                       student_id="DA/002",
                                       name="Cross Term Learner",
                                       student_class=self.cls)
        Invoice.objects.create(
            school=self.school, student=other, term="Term 2",
            invoice_number="INV-DA-2", academic_year=None,
            tuition=Decimal("50000.00"))
        Fee.objects.create(school=self.school, student=other,
                           amount=Decimal("50000.00"), term="Term 1",
                           category="Fee", payment_method="Cash",
                           received_by=self.admin)
        resp = self.client.get(reverse("accountant_dashboard"),
                               {"term": "Term 2"})
        body = resp.content.decode()
        self.assertIn("Cross Term Learner", body)
        self.assertIn("KES 50000", body)


class AccountantEntryFormTests(TestCase):
    """The inline Add Expense / Cashbook / Budget modals accept the dates and
    numbers a user actually types — a blank optional date must not 500."""

    def setUp(self):
        from results.models import School
        self.school = School.objects.create(name="Entry Academy", code="EN")
        self.admin = User.objects.create_user(username="en_admin",
                                              email="en@s.test", password="x",
                                              role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def test_expense_saves_with_a_blank_date(self):
        from results.models import Expense
        resp = self.client.post(reverse("accountant_dashboard"), {
            "action": "expense", "category": "utilities", "amount": "1500",
            "description": "Power bill", "date": "",
        })
        self.assertEqual(resp.status_code, 302)
        from django.utils import timezone as dj_timezone
        expense = Expense.objects.get(school=self.school)
        self.assertEqual(float(expense.amount), 1500.0)
        self.assertEqual(expense.date, dj_timezone.localdate())

    def test_expense_without_an_amount_is_rejected(self):
        from results.models import Expense
        resp = self.client.post(reverse("accountant_dashboard"), {
            "action": "expense", "category": "utilities", "amount": "",
            "description": "No amount", "date": "",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Expense.objects.filter(school=self.school).exists())

    def test_cashbook_saves_with_a_blank_date(self):
        from results.models import CashbookEntry
        resp = self.client.post(reverse("accountant_dashboard"), {
            "action": "cashbook", "entry_type": "income", "category": "fees",
            "amount": "2000", "description": "Cash", "date": "",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(CashbookEntry.objects.filter(school=self.school).exists())

    def test_budget_survives_a_blank_fiscal_year(self):
        from results.models import Budget
        resp = self.client.post(reverse("accountant_dashboard"), {
            "action": "budget", "title": "Year plan", "fiscal_year": "",
            "total_income_budget": "100000", "total_expense_budget": "80000",
        })
        self.assertEqual(resp.status_code, 302)
        from django.utils import timezone as dj_timezone
        budget = Budget.objects.get(school=self.school)
        self.assertEqual(budget.fiscal_year, dj_timezone.now().year)
        self.assertEqual(float(budget.total_income_budget), 100000.0)


class ControlTowerGovernanceTests(TestCase):
    """The CEO Control Tower renders group-level KPIs and the CEO governs
    what every school sees (module matrix) and does (suspension) — the
    sidebar permission map enforces both."""

    def setUp(self):
        from datetime import timedelta
        from results.models import SchoolFeatureAccess, SchoolSubscription
        self.ceo = User.objects.create_superuser(
            username="ceo_tower", email="ceo@t.test", password="x")
        self.school = School.objects.create(name="Governed Academy", code="GA")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": date.today() + timedelta(days=30)},
        )
        SchoolFeatureAccess.objects.get_or_create(school=self.school)
        self.admin = User.objects.create_user(
            username="ga_admin", email="ga@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()

    _ALL_MODULES = [
        "students", "teachers", "attendance", "exams", "results", "classes",
        "timetable", "library", "events", "alumni", "export_results",
        "teacher_attendance", "accounts", "documents", "tuition", "assets",
        "hr", "fees", "accounting", "health", "communication", "erp",
        "sports", "analytics", "staff", "elections", "approvals",
    ]

    def test_control_tower_renders_kpis_and_leaderboard(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ceo_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Control Tower", body)
        self.assertIn("Total Schools", body)
        self.assertIn("Governed Academy", body)
        self.assertIn(reverse("ceo_school_control"), body)

        # Redesigned light shell + compact KPI layout, without dropping any
        # KPI, chart, tab, or sidebar action.
        self.assertIn('class="ct-body ct-dashboard"', body)
        self.assertIn("ct-dashboard-kpis", body)
        self.assertIn("ct-dashboard-insights", body)
        for kpi in (
            "Total Schools", "Students", "Teachers", "Revenue",
            "Attendance Rate", "Pass Rate", "Subscriptions", "Active Users",
        ):
            self.assertIn(kpi, body)
        for canvas in (
            "revenueChart", "studentChart", "planChart",
            "attendanceChart", "passChart",
        ):
            self.assertIn(canvas, body)
        for tab in (
            "School Leaderboard", "Finance",
            "Compliance &amp; Operations", "Recent Activity",
        ):
            self.assertIn(tab, body)
        for sidebar_label in (
            "Control Tower", "School Governance", "Schools",
            "Tuition Management", "EduSport", "Finance",
            "Reports &amp; Analytics", "Communication", "News Centre",
            "Communication Report", "Website Management",
            "Curriculum Centre", "Revision Materials", "School Audit",
            "Boardroom &amp; Meetings", "Activity Log", "Docs",
            "System Settings", "Add School", "Add User",
            "Executive Report", "Templates",
            # Bulk SMS is not listed here: it needs a school, and this login
            # has none, so the sidebar hides it (see tests in
            # modules.communication.tests).
        ):
            self.assertIn(sidebar_label, body)

    def test_school_control_page_lists_module_matrix(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ceo_school_control", args=[self.school.id]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        for module in ["Transport", "Hr", "Fees", "Results", "Library", "Health"]:
            self.assertIn(module, body)
        self.assertIn('name="transport"', body)
        self.assertIn('name="hr"', body)

    def test_ceo_disabled_module_shows_locked_in_sidebar(self):
        """Part 8: disabled modules stay visible with a lock icon and route
        to the upgrade page — they are no longer hidden from the sidebar."""
        from results.views import _sidebar_perms
        self.client.force_login(self.ceo)
        data = {f: "on" for f in self._ALL_MODULES if f != "transport"}
        data.update({"action": "features", "school_id": str(self.school.id)})
        resp = self.client.post(reverse("ceo_school_control"), data)
        self.assertEqual(resp.status_code, 302)

        # Enforced in the sidebar permission map for the school admin
        perms = _sidebar_perms(self.admin)
        self.assertTrue(perms["results"])
        self.assertFalse(perms["transport"])

        # The admin dashboard renders Transport as a LOCKED sidebar item
        # pointing at the professional upgrade page (not a 403).
        self.client.force_login(self.admin)
        page = self.client.get(reverse("school_admin_dashboard"))
        body = page.content.decode()
        self.assertIn("Transport &amp; Fleet", body)
        self.assertIn("/upgrade/transport/", body)
        self.assertIn("locked-link", body)
        self.assertIn("Results", body)

        # The upgrade page itself renders (200) and markets the module.
        up = self.client.get(reverse("module_locked", args=["transport"]))
        self.assertEqual(up.status_code, 200)
        self.assertIn("not included in your", up.content.decode().lower())

    def test_suspended_school_loses_all_sidebar_access(self):
        from results.models import SchoolControl
        from results.views import _sidebar_perms
        SchoolControl.objects.update_or_create(
            school=self.school, defaults={"is_suspended": True})
        perms = _sidebar_perms(self.admin)
        self.assertTrue(all(v is False for v in perms.values()))

    def test_non_ceo_blocked_from_control_center(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("ceo_school_control"))
        self.assertEqual(resp.status_code, 302)

    def test_ceo_disabled_module_hides_main_buttons_and_reports(self):
        from results.models import SchoolFeatureAccess
        self.client.force_login(self.ceo)
        acc, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        acc.results = False
        acc.save()

        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        # Main action buttons gated by the results module stay visible but
        # locked (they open the Access-Denied popup instead of navigating)
        # (button classes are unique to the main button-group, unlike the
        # Staff Permissions table headers which reuse the same labels)
        # (CSS rules reuse the bare class names, so assert the full markup)
        self.assertIn('href="/upgrade/results/" class="dashboard-button btn-teal locked-link"', body)   # Exam Results
        self.assertIn('href="/upgrade/results/" class="dashboard-button btn-green locked-link"', body)  # Upload Summary
        # Results KPI card hidden, Students KPI still visible
        self.assertNotIn("<p>Results</p>", body)
        self.assertIn("<p>Students</p>", body)
        # Reports dropdown no longer offers Academic Performance
        # (data-key also appears in the JS helper, so check the export URL)
        self.assertNotIn('/reports/export/academic/', body)
        self.assertIn('/reports/export/fee/', body)

    def test_reports_menu_filters_by_module(self):
        from results.models import SchoolFeatureAccess
        self.client.force_login(self.ceo)
        acc, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        acc.library = False
        acc.save()

        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        # Ungranted reports stay visible but locked (clicks route to the
        # Access-Denied page) — so no export URL may be rendered for them.
        self.assertNotIn('/reports/export/library_borrowings/', body)
        self.assertNotIn('/reports/export/library_overdue/', body)
        self.assertIn('data-key="library_borrowings"', body)
        self.assertIn('data-key="library_overdue"', body)
        self.assertIn('data-locked="1"', body)
        # Enabled modules keep their export links.
        self.assertIn('/reports/export/academic/', body)
        self.assertIn('/reports/export/sports_participation/', body)

    def test_analytics_filter_and_report_cards_gated_by_module(self):
        from results.models import SchoolFeatureAccess
        self.client.force_login(self.ceo)
        acc, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        acc.analytics = False
        acc.save()

        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        # Student/class filters and the per-student report cards disappear
        self.assertNotIn('name="student_id"', body)
        self.assertNotIn('name="class_id"', body)
        self.assertNotIn("Subject Performance", body)
        self.assertNotIn("Weekly Attendance Overview", body)
        # The permissions table and rest of the dashboard remain
        self.assertIn("Staff Permissions", body)

    def test_report_cards_live_in_academic_hub_tab(self):
        """Report Card Generation moved from the main dashboard into the
        Academic Hub as a 'Report Cards' tab right after 'Grading System'.
        Same pickers, same student_report endpoint, same analytics gate."""
        self.client.force_login(self.admin)
        hub = self.client.get(reverse("academic_hub"), {"tab": "reportcards"})
        self.assertEqual(hub.status_code, 200)
        body = hub.content.decode()
        self.assertIn("Report Card Generation", body)
        self.assertIn('name="class_id"', body)
        self.assertIn('name="student_id"', body)
        self.assertIn('name="exam_id"', body)
        # The filter form keeps the user inside the Report Cards tab when a
        # picker auto-submits (regression: it used to bounce back to Classes).
        self.assertIn('name="tab" value="reportcards"', body)

        # With a student picked, the Export Report link targets the
        # same student_report endpoint as before, carrying the filters
        picked = self.client.get(
            reverse("academic_hub"),
            {"tab": "reportcards", "class_id": 1, "student_id": 1, "exam_id": 1},
        ).content.decode()
        self.assertIn(reverse("student_report"), picked)

        # The tab is listed after Grading System
        index_body = self.client.get(reverse("academic_hub")).content.decode()
        self.assertLess(index_body.find("tab=grading"), index_body.find("tab=reportcards"))

        # The main dashboard no longer hosts the report-card pickers or any
        # report-card control: generation is entirely in the Academic Hub.
        dash = self.client.get(reverse("school_admin_dashboard")).content.decode()
        self.assertNotIn('name="student_id"', dash)
        self.assertNotIn("tab=reportcards", dash)


class AccountManagementPrivacyTests(TestCase):
    """Account Management is school-scoped and privacy-safe: global CEO /
    super-admin accounts never appear in a school's list, and roles come
    from the User model (canonical) instead of stale UserProfile rows."""

    def setUp(self):
        from .models import UserProfile
        self.school = School.objects.create(name="Privacy Academy", code="PA")
        # CEO / superuser whose legacy data points at this school
        self.ceo = User.objects.create_superuser(
            username="priv_ceo", email="ceo@p.test", password="x")
        self.ceo.school = self.school
        self.ceo.save()
        UserProfile.objects.update_or_create(
            user=self.ceo, defaults={"role": "student", "school": self.school})
        # School admin whose profile.role is stale ("student")
        self.admin = User.objects.create_user(
            username="priv_admin", email="admin@p.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": "student", "school": self.school})
        # Ordinary teacher with the same stale profile
        self.teacher = User.objects.create_user(
            username="priv_teach", email="t@p.test", password="x", role="teacher")
        self.teacher.school = self.school
        self.teacher.save()
        UserProfile.objects.update_or_create(
            user=self.teacher, defaults={"role": "student", "school": self.school})

    def test_ceo_superuser_hidden_from_school_account_management(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("account_management"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertNotIn("priv_ceo", body)
        self.assertNotIn("ceo@p.test", body)
        self.assertIn("priv_admin", body)

    def test_role_uses_user_model_not_stale_profile(self):
        self.client.force_login(self.admin)
        body = self.client.get(reverse("account_management")).content.decode()
        # Stale profiles say "student"; canonical User.role must win.
        self.assertIn("School Admin", body)
        self.assertIn("Teacher", body)
        self.assertNotIn("badge student", body)
        # Role labels appear next to the right usernames
        idx_admin = body.find("priv_admin")
        idx_teacher = body.find("priv_teach")
        self.assertLess(idx_admin, body.find("School Admin", idx_admin))
        self.assertLess(idx_teacher, body.find("Teacher", idx_teacher))

    def test_live_activity_is_scoped_to_the_admin_school(self):
        from .models import ActiveSession

        online = User.objects.create_user(
            username="priv_online", email="online@p.test", password="x",
            role="teacher", school=self.school,
        )
        ActiveSession.objects.create(
            user=online, session_key="school-live-1", module="documents",
            path="/documents/", ip_address="10.0.0.7",
        )
        other_school = School.objects.create(name="Other Privacy", code="OP")
        outsider = User.objects.create_user(
            username="other_live", email="other@p.test", password="x",
            role="teacher", school=other_school,
        )
        ActiveSession.objects.create(
            user=outsider, session_key="other-live-1", module="transport",
            path="/modules/transport/",
        )

        self.client.force_login(self.admin)
        resp = self.client.get(reverse("account_management"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Live activity in your school", body)
        self.assertIn("priv_online", body)
        self.assertIn("Upload Documents", body)
        self.assertNotIn("other_live", body)

        payload = self.client.get(reverse("school_activity_live")).json()
        usernames = {row["username"] for row in payload["rows"]}
        self.assertIn("priv_online", usernames)
        self.assertNotIn("other_live", usernames)
        self.assertTrue(all(row["school_id"] == self.school.pk
                            for row in payload["rows"]))
        self.assertGreaterEqual(payload["online_users"], 1)

    def test_roster_only_teacher_has_role_label_and_page_renders(self):
        from .models import Teacher
        Teacher.objects.create(
            school=self.school, full_name="Roster Only Teacher",
            email="roster@p.test",
        )
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("account_management"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Roster Only Teacher", body)
        self.assertIn("No login", body)

    def test_ceo_still_visible_in_control_tower(self):
        from .views import _ROLE_LABELS
        self.assertEqual(_ROLE_LABELS["admin"], "School Admin")
        self.assertEqual(_ROLE_LABELS["ceo"], "CEO")
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ceo_dashboard"))
        self.assertEqual(resp.status_code, 200)

    def test_control_tower_edit_user_sets_funzone_rival_gender(self):
        from modules.funzone.rivals import rival_name

        self.client.force_login(self.ceo)
        page = self.client.get(reverse("edit_user", args=[self.teacher.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'name="gender"')
        self.assertContains(page, "Not set")
        self.assertContains(page, "Female")

        response = self.client.post(
            reverse("edit_user", args=[self.teacher.pk]),
            {
                "username": self.teacher.username,
                "email": self.teacher.email,
                "password": "new-pass-123",
                "role": self.teacher.role,
                "school": self.school.pk,
                "gender": "female",
            },
        )
        self.assertRedirects(response, reverse("user_list"))
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.gender, "female")
        self.assertEqual(rival_name(self.teacher), "Rita")


class SubscriptionStatusTests(TestCase):
    """An active subscription opens the school dashboard; expired schools are
    bounced before they can see it. The subscription details themselves live
    on Payment Settings now, not in the dashboard sidebar (see
    ``tests_layout_integrity``), so these only pin access."""

    def setUp(self):
        from datetime import timedelta
        self.school = School.objects.create(name="Sub Status Academy")
        self.admin = User.objects.create_user(
            username="sub_admin", email="sub@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def test_active_subscription_opens_the_dashboard(self):
        from datetime import date, timedelta
        sub = self.school.schoolsubscription
        sub.plan_type = "paid"
        sub.end_date = date.today() + timedelta(days=45)
        sub.save()
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_expiring_subscription_still_opens_the_dashboard(self):
        from datetime import date, timedelta
        sub = self.school.schoolsubscription
        sub.end_date = date.today() + timedelta(days=10)
        sub.save()
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_expired_subscription_redirects_away(self):
        from datetime import date, timedelta
        sub = self.school.schoolsubscription
        # Beyond the 3-day grace window (billing spec), expiry hard-blocks.
        sub.end_date = date.today() - timedelta(days=10)
        sub.save()
        resp = self.client.get(reverse("dashboard"))
        self.assertEqual(resp.status_code, 302)
        # PlanLimitMiddleware funnels expired schools to Payment Settings.
        self.assertIn("payment-settings", resp.url)

    def test_subscription_expired_page_renders(self):
        """The gate page itself must load — it used to raise a 500 because
        results/subscription_expired.html was missing."""
        resp = self.client.get(reverse("subscription_expired"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "subscription has expired")


class DataImportOnboardingTests(TestCase):
    """Upload Data: new schools import their existing records from Excel
    (.xlsx) files prepared with the per-type templates."""

    def setUp(self):
        import io as _io
        from openpyxl import Workbook
        self._io = _io
        self._Workbook = Workbook
        self.school = School.objects.create(name="Import Academy")
        self.admin = User.objects.create_user(
            username="import_admin", email="ia@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def _xlsx(self, rows):
        wb = self._Workbook()
        ws = wb.active
        for row in rows:
            ws.append(row)
        buf = self._io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "upload.xlsx"
        return buf

    def _post(self, data_type, rows):
        return self.client.post(
            reverse("data_import"),
            {"data_type": data_type, "file": self._xlsx(rows)})

    def test_students_import_creates_class_and_updates_on_rerun(self):
        resp = self._post("students", [
            ["Student ID", "Name", "Gender", "Date of Birth", "Class", "Parent Name", "Parent Phone", "Student Type"],
            ["S001", "Alice", "Female", "2010-05-14", "Grade 4", "Mr Test", "0711", "Day Scholar"],
        ])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Student.objects.filter(school=self.school).count(), 1)
        self.assertTrue(SchoolClass.objects.filter(school=self.school, name="Grade 4").exists())
        self._post("students", [
            ["Student ID", "Name", "Gender", "Date of Birth", "Class", "Parent Name", "Parent Phone", "Student Type"],
            ["S001", "Alice B", "Female", "2010-05-14", "Grade 4", "Mr Test", "0711", "Day Scholar"],
        ])
        self.assertEqual(Student.objects.filter(school=self.school).count(), 1)
        self.assertEqual(Student.objects.get(school=self.school, student_id="S001").name, "Alice B")

    def test_attendance_import_keeps_imported_date(self):
        self._post("students", [["Student ID", "Name"], ["S1", "A"]])
        resp = self._post("attendance", [
            ["Student ID", "Date", "Status"],
            ["S1", "2026-08-09", "Present"],
        ])
        self.assertEqual(resp.status_code, 200)
        rec = Attendance.objects.get(student__school=self.school)
        self.assertEqual(rec.date.isoformat(), "2026-08-09")
        self.assertEqual(rec.status, "Present")

    def test_missing_required_column_reported(self):
        resp = self._post("attendance", [["Student ID", "Status"], ["S1", "Present"]])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Missing required column(s)")
        self.assertEqual(Attendance.objects.filter(student__school=self.school).count(), 0)

    def test_unknown_student_row_reported(self):
        resp = self._post("attendance", [
            ["Student ID", "Date", "Status"],
            ["X1", "2026-08-09", "Present"],
        ])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "not found")

    def test_template_download_and_bad_type_404(self):
        resp = self.client.get(reverse("data_import_template", args=["students"]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(
            self.client.get(reverse("data_import_template", args=["bogus"])).status_code,
            404)

    def test_non_admin_blocked_from_import(self):
        from django.test import Client as _Client
        t = User.objects.create_user(
            username="import_teach", email="it@s.test", password="x",
            role="teacher", school=self.school)
        c2 = _Client()
        c2.force_login(t)
        resp = c2.post(reverse("data_import"), {
            "data_type": "students",
            "file": self._xlsx([["Student ID", "Name"], ["S1", "x"]]),
        })
        self.assertEqual(resp.status_code, 302)

    def test_dashboard_renders_upload_dialog(self):
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("Upload Data (New School)", body)
        self.assertIn("uploadDialog", body)
        self.assertIn("fmt_attendance", body)
        self.assertIn("fmt_fees", body)


class ControlTowerActionPagesTests(TestCase):
    """Advanced SaaS pages for the Control Tower: Activity Log, Add User and
    Add School (with auto-provisioning)."""

    def setUp(self):
        from results.plans import seed_default_plans
        seed_default_plans()
        self.ceo = User.objects.create_superuser(
            username="ct_actions_ceo", email="ca@c.test", password="x")
        self.school = School.objects.create(name="Actions Academy")
        self.client.force_login(self.ceo)

    def test_activity_log_renders_with_kpis(self):
        resp = self.client.get(reverse("activity_log"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Total Events", body)
        self.assertIn("Actors", body)
        self.assertIn("Filter", body)

    def test_add_user_renders_and_creates_account(self):
        resp = self.client.get(reverse("add_user"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Create Account", resp.content.decode())
        resp = self.client.post(reverse("add_user"), {
            "username": "new_teacher_act", "email": "nt@act.test",
            "password1": "Str0ngPass!x", "password2": "Str0ngPass!x",
            "role": "teacher", "school": self.school.id,
        })
        self.assertEqual(resp.status_code, 302)
        from django.contrib.auth import get_user_model as _gum
        u = _gum().objects.get(username="new_teacher_act")
        self.assertEqual(u.role, "teacher")  # canonical role kept in sync
        self.assertEqual(u.school, self.school)
        from results.models import UserProfile
        self.assertEqual(UserProfile.objects.get(user=u).role, "teacher")

    def test_add_school_auto_provisions_plan(self):
        from results.models import (SchoolSubscription, SchoolBillingConfig,
                                    SchoolFeatureAccess, SubscriptionPlan)
        resp = self.client.post(reverse("add_school"), {
            "name": "Auto Provision Academy", "address": "1 Main St",
            "phone": "0700000000", "email": "apa@t.test",
            "plan_id": SubscriptionPlan.objects.get(plan_type="starter").id,
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        school = School.objects.get(name="Auto Provision Academy")
        self.assertTrue(school.code and school.code.startswith("SCH"))
        sub = SchoolSubscription.objects.get(school=school)
        self.assertEqual(sub.plan.plan_type, "starter")
        self.assertTrue(sub.is_active)
        billing = SchoolBillingConfig.objects.get(school=school)
        self.assertEqual(billing.subscription_fee, sub.plan.price)
        access = SchoolFeatureAccess.objects.get(school=school)
        self.assertTrue(access.transport)   # Starter includes transport
        self.assertFalse(access.sports)     # Starter does not include sports

    def test_add_user_provisions_tuition_only_client_on_central_plan(self):
        """The Add User page's tuition-only client flow creates the whole
        tenant in one step: standalone tenant + CENTRAL plan + entitlement
        + an admin login that lands in the Tuition Room."""
        from . import tuition_auth
        from .models import (SchoolSubscription, SubscriptionPlan,
                             TuitionEntitlement)
        plan = SubscriptionPlan.objects.filter(
            is_active=True, audience="tuition").first()
        self.assertIsNotNone(plan)
        resp = self.client.post(reverse("add_user"), {
            "form_type": "tuition_client",
            "centre_name": "Kwetu Tuition Centre",
            "centre_code": "",
            "plan_id": str(plan.pk),
            "tuition_plan": "premium",
            "entitlement_status": "active",
            "end_date": "2027-06-30",
            "username": "kwetu_admin",
            "email": "admin@kwetu.test",
            "password1": "Str0ngPass!x",
            "password2": "Str0ngPass!x",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"],
                         reverse("ct_tuition_detail",
                                 args=[School.objects.get(
                                     name="Kwetu Tuition Centre").pk]))

        school = School.objects.get(name="Kwetu Tuition Centre")
        self.assertEqual(school.tenant_mode, "tuition_only")
        self.assertTrue(school.code)  # auto-generated when left blank

        # billing is the CENTRAL catalogue, not a second engine
        sub = SchoolSubscription.objects.get(school=school)
        self.assertEqual(sub.plan_id, plan.pk)
        self.assertTrue(sub.is_active)

        ent = TuitionEntitlement.objects.get(school=school)
        self.assertEqual(ent.status, "active")
        self.assertEqual(ent.plan, "premium")
        self.assertEqual(ent.end_date.isoformat(), "2027-06-30")

        u = User.objects.get(username="kwetu_admin")
        self.assertEqual(u.role, "admin")
        self.assertEqual(u.school, school)
        self.assertTrue(tuition_auth.lands_in_tuition_room(u))

        # the login lands in the Tuition Room, never the school platform
        c2 = Client()
        c2.force_login(u)
        self.assertEqual(
            c2.get(reverse("school_admin_dashboard"))["Location"],
            reverse("tuition_dashboard"))
        self.assertEqual(
            c2.get(reverse("tuition_dashboard")).status_code, 200)

        # the original "user for a school" flow is untouched
        resp = self.client.post(reverse("add_user"), {
            "username": "plain_teacher", "email": "pt@act.test",
            "password1": "Str0ngPass!x", "password2": "Str0ngPass!x",
            "role": "teacher", "school": self.school.id,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            User.objects.get(username="plain_teacher").role, "teacher")

    def test_non_ceo_blocked_from_add_pages(self):
        admin = User.objects.create_user(
            username="ct_actions_admin", email="ca2@s.test", password="x",
            role="admin")
        c2 = Client()
        c2.force_login(admin)
        self.assertEqual(c2.get(reverse("add_school")).status_code, 302)
        self.assertEqual(c2.get(reverse("add_user")).status_code, 302)


class ExecutiveReportsTests(TestCase):
    """Control Tower Reports & Analytics shows live cross-school analytics and
    keeps school admins scoped to their own school."""

    def setUp(self):
        self.ceo = User.objects.create_superuser(
            username="rep_ceo", email="rc@c.test", password="x")
        self.school_a = School.objects.create(name="Report Academy A")
        self.school_b = School.objects.create(name="Report Academy B")
        self.client.force_login(self.ceo)

    def test_ceo_sees_executive_analytics(self):
        resp = self.client.get(reverse("reports"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("School Leaderboard", body)
        self.assertIn("Revenue Trend", body)
        self.assertIn("Report Academy A", body)
        self.assertIn("Report Academy B", body)
        self.assertIn("Report Library", body)

    def test_school_admin_scoped_to_own_school(self):
        admin = User.objects.create_user(
            username="rep_admin", email="ra@s.test", password="x", role="admin")
        admin.school = self.school_a
        admin.save()
        c2 = Client()
        c2.force_login(admin)
        resp = c2.get(reverse("reports"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Report Academy A", body)
        self.assertNotIn("Report Academy B", body)
        self.assertNotIn("All schools", body)  # no cross-school filter for admins

    def test_executive_report_page_ceo_only_and_confidential(self):
        """The Executive Report is a real, CEO-only page — confidential banner,
        live sections, never cached."""
        resp = self.client.get(reverse("ceo_pdf_report"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Cache-Control"], "no-store")
        body = resp.content.decode()
        self.assertIn("CONFIDENTIAL — CEO ONLY", body)
        self.assertIn("Platform Overview", body)
        self.assertIn("Revenue", body)
        self.assertIn("Growth Funnel", body)
        self.assertIn("Schools on the platform", body)
        self.assertIn("Download PDF", body)
        # the tuition product is reported alongside the rest
        self.assertIn("Tuition Management", body)
        self.assertIn("Tuition customers", body)
        self.assertIn("RENEWAL ATTENTION", body.upper())

    def test_executive_report_denied_for_school_admin(self):
        admin = User.objects.create_user(
            username="exec_admin", email="ea@s.test", password="x", role="admin")
        admin.school = self.school_a
        admin.save()
        c2 = Client()
        c2.force_login(admin)
        for name in ("ceo_pdf_report", "ceo_executive_pdf"):
            resp = c2.get(reverse(name))
            self.assertEqual(resp.status_code, 302, name)
            self.assertEqual(resp["Location"], reverse("dashboard"), name)

    def test_executive_pdf_renders_for_ceo(self):
        resp = self.client.get(reverse("ceo_executive_pdf"))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp["Content-Type"].startswith("application/pdf"))
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertEqual(resp["Cache-Control"], "no-store")
        self.assertIn("attachment", resp["Content-Disposition"])


class ExecutiveDeepReportTests(TestCase):
    """The Executive Report digs deep: per-school operations, exam/marks/
    report-card forensics (per school and who generated the most), module
    state across all schools, 6-month trends and the live activity feed."""

    def setUp(self):
        from django.core.cache import cache

        from .models import AuditLog, SchoolFeatureAccess

        cache.clear()  # executive context is cached; start each test fresh
        self.ceo = User.objects.create_superuser(
            username="deep_ceo", email="dc@c.test", password="x")
        self.school = School.objects.create(name="Deep Dive Academy")
        self.shadow = School.objects.create(name="Shadow Academy")
        SchoolFeatureAccess.objects.create(school=self.school)
        SchoolFeatureAccess.objects.create(school=self.shadow)

        subject = Subject.objects.create(name="Mathematics", school=self.school)
        exam = Exam.objects.create(name="Termly", year=2026, school=self.school)
        self.uploader = User.objects.create_user(
            username="uploader_jane", email="uj@c.test", password="x",
            role="teacher", school=self.school)
        for i in range(3):
            student = Student.objects.create(
                school=self.school, student_id=f"DDA{i}",
                name=f"Deep Student {i}")
            Result.objects.create(
                student=student, subject=subject, exam=exam,
                marks=60 + i * 10, school=self.school,
                submitted_by=self.uploader)
        shadow_kid = Student.objects.create(
            school=self.shadow, student_id="S0", name="Shadow Kid")
        Attendance.objects.create(
            student=student, date=date.today(), status="Present")

        # Report-card generation runs — bulk runs log "N student(s)".
        AuditLog.objects.create(
            user=self.uploader, school=self.school,
            action="Generated report cards (print view)",
            action_type="report_card", module="academic_hub",
            model_name="ReportCard", action_details="30 student(s), exam Termly")
        self.prolific = User.objects.create_user(
            username="card_queen", email="cq@c.test", password="x",
            role="teacher", school=self.shadow)
        AuditLog.objects.create(
            user=self.prolific, school=self.shadow,
            action=f"Generated report card (PDF): {shadow_kid.name}",
            action_type="report_card", module="academic_hub",
            model_name="ReportCard", object_id=str(shadow_kid.pk))
        AuditLog.objects.create(
            user=self.prolific, school=self.shadow,
            action="Generated report card (PDF): Another Kid",
            action_type="report_card", module="academic_hub",
            model_name="ReportCard")
        self.client.force_login(self.ceo)

    def test_deep_sections_render_for_ceo(self):
        resp = self.client.get(reverse("ceo_pdf_report"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        for marker in (
            "School Operations — Deep Dive",
            "Marks Uploaded — per School",
            "Report Cards Generated",
            "Module State Across All Schools",
            "Services Across All Schools",
            "6-Month Trends",
            "Live Activity Feed",
            "Deep Dive Academy",
            "Shadow Academy",
        ):
            self.assertIn(marker, body, marker)

    def test_report_card_counts_parsed_and_top_generator_named(self):
        resp = self.client.get(reverse("ceo_pdf_report"))
        rc = {row[0]: row for row in resp.context["rc_school_rows"]}
        # Bulk run of 30 students counts as 30 cards from a single run.
        self.assertEqual(rc["Deep Dive Academy"][1], 1)   # runs
        self.assertEqual(rc["Deep Dive Academy"][2], 30)  # cards
        self.assertEqual(rc["Shadow Academy"][1], 2)      # two single runs
        self.assertEqual(rc["Shadow Academy"][2], 2)
        gens = dict(resp.context["generator_rows"])
        self.assertEqual(gens["card_queen"], 2)
        self.assertEqual(gens["uploader_jane"], 1)
        # The assessment summary panel names the top generator too.
        assessment = dict(resp.context["assessment"])
        self.assertIn("card_queen", assessment["Top report-card generator"])
        self.assertIn("32 cards", assessment["Report cards generated — all time"])

    def test_marks_uploaded_per_school_and_top_uploader(self):
        resp = self.client.get(reverse("ceo_pdf_report"))
        marks = {row[0]: row for row in resp.context["marks_rows"]}
        self.assertEqual(marks["Deep Dive Academy"][1], 3)
        self.assertEqual(resp.context["uploader_rows"][0], ("uploader_jane", 3))

    def test_ops_table_covers_every_school(self):
        from .models import SchoolFeatureAccess

        resp = self.client.get(reverse("ceo_pdf_report"))
        names = [row[0] for row in resp.context["ops_rows"]]
        self.assertIn("Deep Dive Academy", names)
        self.assertIn("Shadow Academy", names)
        row = next(r for r in resp.context["ops_rows"]
                   if r[0] == "Deep Dive Academy")
        self.assertEqual(row[3], 3)   # students
        self.assertEqual(row[6], 3)   # marks, all time
        self.assertEqual(row[8], 1)   # attendance records, last 30 days
        self.assertEqual(row[9], 30)  # report cards
        expected_on = len(
            SchoolFeatureAccess.objects.get(school=self.school).enabled_modules())
        self.assertEqual(row[10], f"{expected_on}/32")  # modules on

    def test_module_state_availability_and_usage(self):
        resp = self.client.get(reverse("ceo_pdf_report"))
        avail = {r[0]: r for r in resp.context["module_avail_rows"]}
        self.assertEqual(avail["Students"][1], 2)  # both schools
        self.assertEqual(avail["Students"][2], 2)  # of two schools total
        acts = {r[0]: r for r in resp.context["service_rows"]}
        self.assertIn("Academic Hub", acts)
        # (label, records, actions-30d, actions-all, schools-active-30d)
        self.assertEqual(acts["Academic Hub"][2], 3)  # 3 report-card events in 30d
        self.assertEqual(acts["Academic Hub"][1], 1)  # one exam on record
        self.assertEqual(acts["Students"][1], 4)      # 3 + 1 students on record

    def test_trends_cover_six_months_with_history(self):
        resp = self.client.get(reverse("ceo_pdf_report"))
        labels = resp.context["trend_labels"]
        self.assertEqual(len(labels), 6)
        rows = resp.context["trend_rows"]
        names = [r[0] for r in rows]
        for expected in ("Students added", "Marks uploaded",
                         "Report cards generated", "Actions logged (all modules)"):
            self.assertIn(expected, names)
        for label, cells in rows:
            self.assertEqual(len(cells), 6, label)
        marks_row = next(r for r in rows if r[0] == "Marks uploaded")
        self.assertEqual(marks_row[1][-1][0], "3")  # this month's uploads
        self.assertTrue(resp.context["feed_rows"])
        self.assertEqual(len(resp.context["feed_rows"][0]), 5)

    def test_pdf_renders_with_deep_tables(self):
        resp = self.client.get(reverse("ceo_executive_pdf"))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertEqual(resp["Cache-Control"], "no-store")

    def test_deep_report_denied_for_school_admin(self):
        admin = User.objects.create_user(
            username="deep_admin", email="da@s.test", password="x",
            role="admin")
        admin.school = self.school
        admin.save()
        c2 = Client()
        c2.force_login(admin)
        self.assertEqual(c2.get(reverse("ceo_pdf_report")).status_code, 302)
        self.assertEqual(c2.get(reverse("ceo_executive_pdf")).status_code, 302)


class ExecutiveWebsiteServicesTests(TestCase):
    """The Executive Report also covers Website Management (demo pipeline,
    CMS content) and every school-facing service module; the context is
    cached for speed and the PDF is CEO-only."""

    def setUp(self):
        from django.core.cache import cache

        from website.models import ContactSection, DemoRequest, FAQ, Testimonial

        from .models import AuditLog

        cache.clear()
        self.ceo = User.objects.create_superuser(
            username="web_ceo", email="wc@c.test", password="x")
        self.school = School.objects.create(name="Web Services Academy")
        DemoRequest.objects.create(
            name="Lead One", email="l1@x.test", phone="0711111111",
            status="new", interests="curriculum,results")
        DemoRequest.objects.create(
            name="Lead Two", email="l2@x.test", phone="0722222222",
            status="converted", interests="finance")
        ContactSection.objects.create(title="Hero", body="x", status="published")
        ContactSection.objects.create(title="Draft", body="x", status="draft")
        FAQ.objects.create(question="Q?", answer="A", is_published=True)
        Testimonial.objects.create(author="Jane", content="Great", status="pending")
        AuditLog.objects.create(
            user=self.ceo, school=self.school,
            action="Teacher viewed results", action_type="view",
            module="teacher_portal")
        self.client.force_login(self.ceo)

    def test_website_section_and_deep_tables_render(self):
        resp = self.client.get(reverse("ceo_pdf_report"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Website &amp; Marketing", body)
        self.assertIn("DEMO PIPELINE", body)
        website = dict(resp.context["website"])
        self.assertEqual(website["Demo requests this month"], "2")
        self.assertEqual(website["Published content sections"], "1 of 2")
        pipeline = dict(resp.context["website_pipeline_rows"])
        self.assertEqual(pipeline["New"], 1)
        self.assertEqual(pipeline["Converted"], 1)
        areas = dict(resp.context["website_area_rows"])
        self.assertEqual(areas["Curriculum Intelligence"], 1)
        content = dict(resp.context["website_content_rows"])
        self.assertIn("1 / 2", content["Content sections published / total"])
        self.assertIn("Lead One", [r[1] for r in resp.context["website_lead_rows"]])

    def test_consultation_pipeline_reported_for_executives(self):
        from django.core.cache import cache

        from website.models import ConsultationRequest

        cache.clear()
        ConsultationRequest.objects.create(
            name="Consult One", email="c1@x.test", organization="Hill School",
            topic="pricing", status="new")
        ConsultationRequest.objects.create(
            name="Consult Two", email="c2@x.test", organization="Valley Academy",
            topic="curriculum", status="scheduled")

        resp = self.client.get(reverse("ceo_pdf_report"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("CONSULTATION PIPELINE", body)
        self.assertIn("RECENT CONSULTATIONS", body)

        pipeline = dict(resp.context["website_consultation_rows"])
        self.assertEqual(pipeline["New"], 1)
        self.assertEqual(pipeline["Scheduled"], 1)
        topics = dict(resp.context["website_consultation_topic_rows"])
        self.assertEqual(topics["Pricing & school quote"], 1)
        self.assertEqual(topics["Curriculum planning"], 1)
        recent = resp.context["website_recent_consultation_rows"]
        self.assertIn("Consult One", [r[1] for r in recent])
        self.assertIn("Consult Two", [r[1] for r in recent])

        # Summary rows + the 6-month trend carry consultations too.
        website = dict(resp.context["website"])
        self.assertEqual(website["Consultation requests this month"], "2")
        trend_names = [r[0] for r in resp.context["trend_rows"]]
        self.assertIn("Consultation requests", trend_names)

        # The confidential PDF includes the consultation tables.
        pdf = self.client.get(reverse("ceo_executive_pdf"))
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_services_table_covers_school_modules(self):
        resp = self.client.get(reverse("ceo_pdf_report"))
        rows = {r[0]: r for r in resp.context["service_rows"]}
        # Modules the executive report never covered before now appear with
        # their records count …
        for label in ("Students", "Teachers & Staff", "Library",
                      "Health & Medical", "Discipline & Behavior",
                      "Transport & Fleet", "Accommodation", "Curriculum & Planning",
                      "Sports & Clubs", "Alumni & Fundraising", "Boardroom & Meetings",
                      "ERP & Operations", "Payroll & HR", "Asset Management",
                      "Tuition", "Calendar & Events", "Elections"):
            self.assertIn(label, rows, label)
            self.assertEqual(len(rows[label]), 5, label)
        self.assertEqual(rows["Students"][1], 0)  # no students yet
        # … and system-only buckets (portals etc.) still show their usage.
        self.assertIn("Teacher Portal", rows)
        self.assertIsNone(rows["Teacher Portal"][1])

    def test_website_reports_page_offers_pdf_export(self):
        resp = self.client.get(reverse("website:ct_reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse("ceo_executive_pdf"))

    def test_exec_context_is_cached_for_speed(self):
        from django.core.cache import cache

        from .views import EXEC_CTX_CACHE_KEY

        self.client.get(reverse("ceo_pdf_report"))
        self.assertIsNotNone(cache.get(EXEC_CTX_CACHE_KEY))
        # Second load (HTML or PDF) is served from the shared cached context.
        resp = self.client.get(reverse("ceo_executive_pdf"))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_website_reports_denied_for_school_admin(self):
        admin = User.objects.create_user(
            username="web_admin", email="wa@s.test", password="x",
            role="admin")
        admin.school = self.school
        admin.save()
        c2 = Client()
        c2.force_login(admin)
        self.assertEqual(c2.get(reverse("ceo_pdf_report")).status_code, 302)


class SubscriptionPlansTests(TestCase):
    """CEO System Settings: the plan catalog is assigned per school and the
    plan is applied across the whole system (subscription, billing, capacity
    limits and module visibility)."""

    def setUp(self):
        from results.plans import seed_default_plans
        seed_default_plans()
        self.ceo = User.objects.create_superuser(
            username="plans_ceo", email="pc@c.test", password="x")
        self.school = School.objects.create(name="Plans Academy")
        self.client.force_login(self.ceo)

    def test_default_plans_seeded_and_page_renders(self):
        from results.models import SubscriptionPlan
        self.assertGreaterEqual(
            SubscriptionPlan.objects.filter(plan_type="enterprise").count(), 1)
        resp = self.client.get(reverse("settings"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Subscription Plans", body)
        self.assertIn("Free Trial", body)
        self.assertIn("Full-school plans", body)
        self.assertIn("Tuition only", body)
        self.assertIn("EduSport-only plans", body)
        self.assertIn("School Assignments", body)
        self.assertIn("Plan Comparison", body)

    def test_non_ceo_blocked_from_settings(self):
        admin = User.objects.create_user(
            username="plans_admin", email="pa@s.test", password="x",
            role="admin")
        c2 = Client()
        c2.force_login(admin)
        self.assertEqual(c2.get(reverse("settings")).status_code, 302)

    def test_assign_plan_applies_across_system(self):
        from results.models import (SubscriptionPlan, SchoolSubscription,
                                    SchoolBillingConfig, SchoolFeatureAccess)
        from results.plans import apply_plan_to_school
        plan = SubscriptionPlan.objects.get(plan_type="growth")
        apply_plan_to_school(plan, self.school,
                             start_date="2026-01-01", end_date="2026-12-31")
        sub = SchoolSubscription.objects.get(school=self.school)
        self.assertEqual(sub.plan, plan)
        self.assertEqual(sub.plan_type, "paid")
        self.assertEqual(str(sub.end_date), "2026-12-31")
        self.assertTrue(sub.is_active)
        billing = SchoolBillingConfig.objects.get(school=self.school)
        self.assertEqual(billing.subscription_fee, plan.price)
        self.assertEqual(billing.max_students, plan.max_students)
        access = SchoolFeatureAccess.objects.get(school=self.school)
        # Modules on the plan are ON; modules outside the plan are OFF.
        self.assertTrue(access.transport)
        self.assertFalse(access.sports)

    def test_tuition_plan_auto_activates_entitlement_and_unlocks_only_tuition(self):
        """A paid tuition plan writes its entitlement in the same activation
        and opens only the tuition product, never the full-school modules."""
        from modules.billing.services.plan_activator import PlanActivator
        from results.models import (AuditLog, Notification, SchoolFeatureAccess,
                                    SchoolSubscription, SubscriptionPlan,
                                    TuitionEntitlement)

        school = School.objects.create(
            name="Sunrise Tuition", tenant_mode="tuition_only")
        plan = SubscriptionPlan.objects.get(plan_type="tuition_standard")

        PlanActivator.activate(school=school, plan=plan,
                               amount_paid=plan.price,
                               payment_method="mpesa")

        sub = SchoolSubscription.objects.get(school=school)
        self.assertEqual(sub.plan, plan)
        self.assertTrue(sub.is_active)
        self.assertGreaterEqual(sub.end_date, date.today())

        entitlement = TuitionEntitlement.objects.get(school=school)
        self.assertEqual(entitlement.status, "active")
        self.assertEqual(entitlement.plan, "standard")
        self.assertEqual(entitlement.start_date, sub.start_date)
        self.assertEqual(entitlement.end_date, sub.end_date)
        self.assertIn(plan.name, entitlement.notes)

        access = SchoolFeatureAccess.objects.get(school=school)
        self.assertTrue(access.tuition)
        self.assertFalse(access.students)
        self.assertFalse(access.finance)
        self.assertFalse(access.sports)

        self.assertTrue(AuditLog.objects.filter(
            school=school, action_type="tuition_activation").exists())
        self.assertTrue(Notification.objects.filter(
            school=school, message__icontains="tuition room is now unlocked"
        ).exists())

    def test_tuition_and_full_school_plans_cannot_cross_products(self):
        from results.models import SubscriptionPlan
        from results.plans import validate_plan_for_school

        full_school = School.objects.create(name="Full School")
        tuition_school = School.objects.create(
            name="Tuition School", tenant_mode="tuition_only")
        school_plan = SubscriptionPlan.objects.get(plan_type="growth")
        tuition_plan = SubscriptionPlan.objects.get(plan_type="tuition_basic")

        with self.assertRaisesMessage(ValueError, "full-school plan"):
            validate_plan_for_school(school_plan, tuition_school)
        with self.assertRaisesMessage(ValueError, "Tuition Management-only"):
            validate_plan_for_school(tuition_plan, full_school)

    def test_settings_creates_and_edits_a_tuition_plan(self):
        from results.models import SubscriptionPlan

        resp = self.client.post(reverse("settings"), {
            "action": "save_plan",
            "audience": "tuition",
            "tuition_tier": "premium",
            "name": "Tuition Flex",
            "description": "A flexible tuition-only plan.",
            "price": "9900",
            "billing_cycle": "monthly",
            "max_students": "0",
            "max_teachers": "0",
            "trial_days": "7",
            "sort_order": "30",
            "support_level": "dedicated",
            "modules": ["tuition"],
            "pdf_enabled": "on",
            "excel_enabled": "on",
            "is_active": "on",
        })
        self.assertRedirects(resp, reverse("settings"))
        plan = SubscriptionPlan.objects.get(name="Tuition Flex")
        self.assertEqual(plan.audience, "tuition")
        self.assertEqual(plan.tuition_tier, "premium")
        self.assertEqual(plan.modules, ["tuition"])

        resp = self.client.post(reverse("settings"), {
            "action": "save_plan",
            "plan_id": str(plan.pk),
            "audience": "tuition",
            "tuition_tier": "basic",
            "name": "Tuition Flex Lite",
            "description": "Edited tuition plan.",
            "price": "10000",
            "billing_cycle": "monthly",
            "max_students": "0",
            "max_teachers": "0",
            "trial_days": "7",
            "sort_order": "30",
            "support_level": "priority",
            "modules": ["tuition"],
            "pdf_enabled": "on",
            "excel_enabled": "on",
            "is_active": "on",
        })
        self.assertRedirects(resp, reverse("settings"))
        plan.refresh_from_db()
        self.assertEqual(plan.name, "Tuition Flex Lite")
        self.assertEqual(plan.tuition_tier, "basic")
        self.assertEqual(str(plan.price), "10000.00")
        self.assertEqual(plan.support_level, "priority")

    def test_settings_creates_and_activates_an_edusport_plan(self):
        from modules.edusport.models import (OrganisationPlan,
                                             SportsOrganisationAuditLog)
        from modules.edusport.services import bootstrap_organisation

        org = bootstrap_organisation(
            name="City Hoops", org_type="club", actor=self.ceo)
        resp = self.client.post(reverse("settings"), {
            "action": "save_edusport_plan",
            "name": "Community Hoops",
            "tier": "professional",
            "monthly_price": "4800",
            "annual_price": "48000",
            "trial_days": "14",
            "sort_order": "40",
            "athlete_limit": "300",
            "club_limit": "12",
            "competition_limit": "6",
            "storage_mb": "2048",
            "features": ["athletes", "competitions", "reports"],
            "description": "A community club plan.",
            "is_active": "on",
        })
        self.assertRedirects(resp, reverse("settings"))
        plan = OrganisationPlan.objects.get(name="Community Hoops")
        self.assertEqual(plan.tier, "professional")
        self.assertEqual(plan.athlete_limit, 300)
        self.assertEqual(set(plan.features),
                         {"athletes", "competitions", "reports"})

        resp = self.client.post(reverse("settings"), {
            "action": "activate_edusport_plan",
            "organisation_id": str(org.pk),
            "plan_id": str(plan.pk),
            "billing_cycle": "monthly",
            "amount_paid": "4800",
            "payment_reference": "MPESA-TEST-1",
        })
        self.assertRedirects(resp, reverse("settings"))
        subscription = org.subscription
        subscription.refresh_from_db()
        self.assertEqual(subscription.plan, plan)
        self.assertEqual(subscription.status, "active")
        self.assertEqual(subscription.billing_cycle, "monthly")
        self.assertEqual(subscription.current_period_end,
                         subscription.current_period_start + timedelta(days=30))
        org.refresh_from_db()
        self.assertEqual(org.status, "active")
        self.assertTrue(SportsOrganisationAuditLog.objects.filter(
            organisation=org, action="subscription.activated").exists())

    def test_plan_limit_enforcement(self):
        from results.models import (SubscriptionPlan, SchoolSubscription,
                                    Student, Teacher)
        from results.plans import apply_plan_to_school, plan_limit_reached
        plan = SubscriptionPlan.objects.get(plan_type="starter")  # 500 students / 40 teachers
        apply_plan_to_school(plan, self.school,
                             start_date="2026-01-01", end_date="2026-12-31")
        self.assertFalse(plan_limit_reached(self.school, "students"))
        for i in range(plan.max_students):
            Student.objects.create(
                school=self.school, name=f"Cap {i}", student_id=f"CAP{i}")
        self.assertTrue(plan_limit_reached(self.school, "students"))
        for i in range(plan.max_teachers):
            Teacher.objects.create(
                school=self.school, full_name=f"T Cap {i}",
                email=f"cap{i}@t.test")
        self.assertTrue(plan_limit_reached(self.school, "teachers"))

    def test_add_student_view_blocks_at_limit(self):
        from results.models import SubscriptionPlan
        from results.plans import apply_plan_to_school
        plan = SubscriptionPlan.objects.get(plan_type="trial")  # 200 students
        apply_plan_to_school(plan, self.school,
                             start_date="2026-01-01", end_date="2026-12-31")
        from results.models import Student
        for i in range(plan.max_students):
            Student.objects.create(
                school=self.school, name=f"Fill {i}", student_id=f"FILL{i}")
        admin = User.objects.create_user(
            username="plans_admin2", email="pa2@s.test", password="x",
            role="admin")
        admin.school = self.school
        admin.save()
        from results.models import SchoolClass
        klass = SchoolClass.objects.create(
            name="Form 1", school=self.school)
        c2 = Client()
        c2.force_login(admin)
        resp = c2.post(reverse("add_student"), {
            "name": "Over Limit", "student_class": klass.pk,
            "gender": "Male", "student_type": "Day Scholar",
            "parent_name": "P", "parent_phone": "0700000000",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Student.objects.filter(
            school=self.school, name="Over Limit").exists())


class CommunicationRecipientsTests(TestCase):
    """Communication & Alerts: Direct Message lists every staff member and
    lets school admins chat with the Control Tower (CEO)."""

    def setUp(self):
        from results.models import StaffRecord
        self.school = School.objects.create(name="Comm Academy")
        self.ceo = User.objects.create_superuser(
            username="comm_ceo", email="ceo@c.test", password="x")
        self.admin = User.objects.create_user(
            username="comm_admin", email="ca@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.staff = StaffRecord.objects.create(
            school=self.school, name="Jane Clerk", role="Secretary",
            email="", phone="0712345678")
        self.client.force_login(self.admin)

    def test_dashboard_lists_staff_and_ceo_recipients(self):
        resp = self.client.get(reverse("module_communication:dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Contact Control Tower", body)
        self.assertIn('value="ceo"', body)
        self.assertIn(f"s:{self.staff.pk}", body)
        self.assertIn("Jane Clerk", body)
        self.assertIn("<optgroup", body)

    def test_recipient_options_show_role_and_school(self):
        # A second user in the same school so the "School Users" group is non-empty
        User.objects.create_user(
            username="comm_teacher", email="ct@s.test", password="x",
            role="teacher", school=self.school)
        body = self.client.get(reverse("module_communication:dashboard")).content.decode()
        # School users appear as Name (Role) — School so the Control Tower can
        # tell schools apart when the same name exists in many schools.
        self.assertIn("comm_teacher (Teacher) — Comm Academy", body)
        # Staff without a login account appear with their role and school too.
        self.assertIn("Jane Clerk (Secretary) — Comm Academy", body)
        # The Control Tower entry keeps its own label (no redundant school).
        self.assertIn("comm_ceo — Control Tower", body)

    def test_direct_message_to_staff_provisions_account(self):
        from results.models import resolve_staff_user
        resp = self.client.post(
            reverse("module_communication:conversation_new_direct"),
            {"user_id": f"s:{self.staff.pk}"})
        self.assertIn(resp.status_code, (200, 302))
        user = resolve_staff_user(self.staff)
        self.assertIsNotNone(user)
        from modules.communication.models import ConversationMember
        conv = ConversationMember.objects.filter(
            user=user, conversation__school=self.school,
            conversation__conversation_type="direct").first()
        self.assertIsNotNone(conv)

    def test_school_admin_can_chat_with_control_tower(self):
        from modules.communication.models import Conversation, ConversationMember, Message
        resp = self.client.post(
            reverse("module_communication:conversation_new_direct"),
            {"user_id": "ceo"})
        self.assertIn(resp.status_code, (200, 302))
        conv = Conversation.objects.filter(
            school=self.school, conversation_type="direct",
            members__user=self.ceo).first()
        self.assertIsNotNone(conv)
        self.assertEqual(
            set(conv.members.values_list("user_id", flat=True)),
            {self.admin.pk, self.ceo.pk})
        # The CEO sees it and can reply (HTML escapes the & in the title)
        from django.test import Client as _Client
        c2 = _Client()
        c2.force_login(self.ceo)
        self.assertContains(
            c2.get(reverse("module_communication:dashboard")),
            conv.title.replace("&", "&amp;"))
        reply = c2.post(
            reverse("module_communication:message_send", args=[conv.pk]),
            {"content": "Hello from the Control Tower"})
        self.assertIn(reply.status_code, (200, 302))
        self.assertTrue(
            Message.objects.filter(
                conversation=conv, sender=self.ceo,
                content="Hello from the Control Tower").exists())

    def test_group_chat_accepts_staff_members(self):
        from modules.communication.models import Conversation, ConversationMember
        resp = self.client.post(
            reverse("module_communication:conversation_new_group"),
            {"title": "Ops Team", "member_ids": [f"s:{self.staff.pk}"]})
        self.assertIn(resp.status_code, (200, 302))
        conv = Conversation.objects.filter(
            school=self.school, conversation_type="group",
            title="Ops Team").first()
        self.assertIsNotNone(conv)
        self.assertEqual(conv.members.count(), 2)  # admin + staff


class ControlTowerCommunicationTests(TestCase):
    """The Control Tower has an executive Communication Center that shows
    every school's conversations (grouped by school) and lets the CEO reply
    without deleting any history."""

    def setUp(self):
        from results.models import StaffRecord
        self.school = School.objects.create(name="CT Comm Academy")
        self.ceo = User.objects.create_superuser(
            username="ct_comm_ceo", email="cc@c.test", password="x")
        self.admin = User.objects.create_user(
            username="ct_comm_admin", email="cma@s.test", password="x",
            role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.ceo)

    def test_ceo_inbox_shows_school_messages_grouped(self):
        from modules.communication.models import (Conversation, ConversationMember,
                                                  Message)
        # School admin starts a chat with the CEO and sends a message
        ac = Client()
        ac.force_login(self.admin)
        ac.post(reverse("module_communication:conversation_new_direct"),
                {"user_id": "ceo"})
        conv = Conversation.objects.filter(
            school=self.school, members__user=self.ceo,
            conversation_type="direct").first()
        self.assertIsNotNone(conv)
        ac.post(reverse("module_communication:message_send", args=[conv.pk]),
                {"content": "Need budget approval please"})

        body = self.client.get(reverse("module_communication:ceo_dashboard")).content.decode()
        self.assertEqual(self.client.get(reverse("module_communication:ceo_dashboard")).status_code, 200)
        self.assertIn(self.school.name, body)
        self.assertIn("Need budget approval please", body)
        self.assertIn("Reply", body)
        self.assertIn("Unread for You", body)

    def test_ceo_reply_preserves_all_messages(self):
        from modules.communication.models import (Conversation, ConversationMember,
                                                  Message)
        ac = Client()
        ac.force_login(self.admin)
        ac.post(reverse("module_communication:conversation_new_direct"),
                {"user_id": "ceo"})
        conv = Conversation.objects.filter(
            school=self.school, members__user=self.ceo,
            conversation_type="direct").first()
        ac.post(reverse("module_communication:message_send", args=[conv.pk]),
                {"content": "Original message from school"})
        before = Message.objects.filter(conversation=conv).count()

        resp = self.client.post(
            reverse("module_communication:message_send", args=[conv.pk]),
            {"content": "Approved from the Control Tower"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Message.objects.filter(conversation=conv).count(), before + 1)
        self.assertTrue(Message.objects.filter(
            conversation=conv, content="Original message from school").exists())

    def test_non_ceo_blocked_from_ceo_inbox(self):
        c2 = Client()
        c2.force_login(self.admin)
        resp = c2.get(reverse("module_communication:ceo_dashboard"))
        self.assertEqual(resp.status_code, 302)

    def test_control_tower_sidebar_links_communication(self):
        body = self.client.get(reverse("ceo_dashboard")).content.decode()
        self.assertIn("/modules/communication/ceo/", body)
        self.assertIn("Communication", body)


class ControlTowerSchoolsDirectoryTests(TestCase):
    """The Control Tower Schools page is a full executive directory with live
    per-school usage, plan, subscription runway and governance actions; the
    main dashboard's Attendance/Pass-by-School charts render real data."""

    def setUp(self):
        self.ceo = User.objects.create_superuser(
            username="ct_dir_ceo", email="dir@c.test", password="x")
        self.school = School.objects.create(
            name="Directory Academy", code="DIR001")
        self.admin = User.objects.create_user(
            username="dir_admin", email="da@s.test", password="x",
            role="admin")
        self.admin.school = self.school
        self.admin.save()

    def test_schools_page_renders_executive_directory_for_ceo(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("schools"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Schools Directory", body)
        self.assertIn("Directory Academy", body)
        self.assertIn("Total Schools", body)
        # Control-tower sidebar present with Schools marked active
        self.assertIn(reverse("schools"), body)
        self.assertIn(reverse("add_school"), body)

    def test_schools_page_scopes_and_searches(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("schools"), {"q": "Directory"})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Directory Academy", body)
        resp2 = self.client.get(reverse("schools"), {"q": "NoSuchSchool"})
        self.assertIn("No schools found", resp2.content.decode())

    def test_schools_page_blocks_non_ceo(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("schools"))
        self.assertEqual(resp.status_code, 302)

    def test_schools_query_count_does_not_grow_per_school(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from .models import Student

        for i in range(8):
            school = School.objects.create(
                name=f"Scale Academy {i}", code=f"SC{i:03d}")
            Student.objects.create(
                school=school, student_id=f"ADM{i}", name=f"Test Student {i}")
        self.client.force_login(self.ceo)
        with CaptureQueriesContext(connection) as queries:
            resp = self.client.get(reverse("schools"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Scale Academy 0", body)
        self.assertIn("Directory Academy", body)
        self.assertLess(len(queries), 60)

    def test_schools_groups_tab_lists_groups(self):
        from .models import SchoolGroup

        SchoolGroup.objects.create(name="Riverside Group", group_type="chain")
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("schools"), {"tab": "groups"})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Riverside Group", body)
        self.assertNotIn("Directory Academy", body)

    def test_schools_groups_counts_are_grouped_and_do_not_grow_per_group(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from .models import SchoolGroup

        director = User.objects.create_user(
            username="grp_director", password="x", role="group_admin")
        main_group = SchoolGroup.objects.create(
            name="Group Zero", group_type="chain", director=director)
        campus = School.objects.create(
            name="Group Campus", code="GRP000", group=main_group)
        User.objects.create_user(
            username="grp_school_user", password="x", school=campus)
        User.objects.create_user(
            username="grp_member", password="x", school_group=main_group)
        User.objects.create_user(
            username="grp_both", password="x", school=campus,
            school_group=main_group)
        for i in range(1, 10):
            group = SchoolGroup.objects.create(
                name=f"Group {i:02d}", group_type="chain")
            campus = School.objects.create(
                name=f"Scale Campus {i}", code=f"GRP{i:03d}", group=group)
            User.objects.create_user(
                username=f"grp_scale_{i}", password="x", school=campus)

        self.client.force_login(self.ceo)
        with CaptureQueriesContext(connection) as queries:
            resp = self.client.get(reverse("schools"), {"tab": "groups"})
        self.assertEqual(resp.status_code, 200)
        row = next(r for r in resp.context["group_rows"]
                   if r["group"].pk == main_group.pk)
        self.assertEqual(row["schools_count"], 1)
        self.assertEqual(row["school_users"], 2)
        self.assertEqual(row["group_users"], 3)
        self.assertEqual(row["total_users"], 4)
        self.assertLess(len(queries), 35)

    def test_dashboard_attendance_pass_charts_push_quoted_names(self):
        """Regression: unquoted school names caused a JS ReferenceError that
        killed the Attendance/Pass-by-School charts on the main dashboard."""
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("ceo_dashboard")).content.decode()
        self.assertIn('names.push("Directory Academy")', body)
        self.assertNotIn("names.push(Directory", body)
        # Both chart canvases present with their builders
        self.assertIn("attendanceChart", body)
        self.assertIn("passChart", body)


class BoardroomMeetingsTests(TestCase):
    """Boardroom & Meetings: scheduling, live La Suite Meet rooms, secretary
    assignment, minutes and role-based scoping for admins and the CEO."""

    def setUp(self):
        from datetime import timedelta
        from results.models import StaffRecord
        self.ceo = User.objects.create_superuser(
            username="br_ceo", email="br@c.test", password="x")
        self.school = School.objects.create(name="Board Academy", code="BRD")
        self.admin = User.objects.create_user(
            username="br_admin", email="ba@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.staff = StaffRecord.objects.create(
            school=self.school, name="Jane Minute", role="Secretary")

    def _create(self, client, title="Board Meeting", days=2, school_id=None,
                attendees=None):
        from datetime import timedelta
        from django.utils import timezone
        data = {
            "title": title, "agenda": "Term review",
            "date": (timezone.now() + timedelta(days=days)).strftime("%Y-%m-%d"),
            "time": "10:00", "duration": "60", "video": "on",
        }
        if school_id:
            data["scope"] = str(school_id)
        if attendees:
            data["attendees"] = attendees
        return client.post(reverse("module_boardroom:meeting_create"), data)

    def test_admin_creates_school_meeting_and_scope_holds(self):
        from modules.boardroom.models import BoardroomMeeting
        self.client.force_login(self.admin)
        resp = self._create(self.client, school_id=self.school.id)
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.filter(title="Board Meeting").first()
        self.assertIsNotNone(m)
        self.assertEqual(m.school_id, self.school.id)
        self.assertTrue(m.room_name.startswith("edudata-"))
        self.assertEqual(m.attendees.filter(user=self.admin, role="chair").count(), 1)
        # Admin list shows own meeting only
        body = self.client.get(reverse("module_boardroom:meetings")).content.decode()
        self.assertIn("Board Meeting", body)

    def test_ceo_creates_control_tower_meeting_and_sees_everything(self):
        from modules.boardroom.models import BoardroomMeeting
        self.client.force_login(self.ceo)
        resp = self._create(self.client, title="CEO Summit", school_id="ct")
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.filter(title="CEO Summit").first()
        self.assertIsNotNone(m)
        self.assertIsNone(m.school)  # control-tower scope
        body = self.client.get(reverse("module_boardroom:meetings")).content.decode()
        self.assertIn("CEO Summit", body)

    def test_room_page_embeds_meet_and_marks_live_attended(self):
        from datetime import timedelta
        from django.utils import timezone
        from modules.boardroom.models import BoardroomMeeting, BoardroomAttendee
        self.client.force_login(self.admin)
        resp = self._create(self.client, school_id=self.school.id)
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.get(title="Board Meeting")
        room = self.client.get(reverse("module_boardroom:meeting_room", args=[m.pk]))
        self.assertEqual(room.status_code, 200)
        body = room.content.decode()
        self.assertIn(m.room_name, body)
        m.refresh_from_db()
        self.assertEqual(m.status, "live")
        att = BoardroomAttendee.objects.get(meeting=m, user=self.admin)
        self.assertEqual(att.status, "attended")

    def test_secretary_assignment_and_minutes(self):
        from datetime import timedelta
        from django.utils import timezone
        from modules.boardroom.models import (BoardroomMeeting,
                                              BoardroomAttendee, MinutesItem)
        self.client.force_login(self.admin)
        resp = self._create(self.client, school_id=self.school.id,
                            attendees=[f"s:{self.staff.pk}"])
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.get(title="Board Meeting")
        # staff attendee (invited by name)
        staff_att = m.attendees.filter(name="Jane Minute").first()
        self.assertIsNotNone(staff_att)
        # assign secretary
        resp = self.client.post(
            reverse("module_boardroom:meeting_set_secretary", args=[m.pk]),
            {"attendee_id": staff_att.pk})
        self.assertIn(resp.status_code, (200, 302))
        staff_att.refresh_from_db()
        self.assertEqual(staff_att.role, "secretary")
        # minutes
        resp = self.client.post(
            reverse("module_boardroom:meeting_minutes_add", args=[m.pk]),
            {"topic": "Approve budget", "decision": "Approved",
             "action_owner": "Jane", "status": "open"})
        self.assertIn(resp.status_code, (200, 302))
        item = MinutesItem.objects.get(meeting=m, topic="Approve budget")
        self.assertEqual(item.decision, "Approved")
        body = self.client.get(
            reverse("module_boardroom:meeting_detail", args=[m.pk])).content.decode()
        self.assertIn("Approve budget", body)
        self.assertIn("Secretary", body)

    def test_admin_cannot_see_other_school_meetings(self):
        from modules.boardroom.models import BoardroomMeeting
        other = School.objects.create(name="Other School", code="OTH")
        from datetime import timedelta
        from django.utils import timezone
        m = BoardroomMeeting.objects.create(
            school=other, title="Other's Meeting", room_name="edudata-other-1",
            host=self.ceo, start=timezone.now() + timedelta(days=1))
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("module_boardroom:meeting_detail", args=[m.pk]))
        self.assertEqual(resp.status_code, 302)  # redirected away
        body = self.client.get(reverse("module_boardroom:meetings")).content.decode()
        self.assertNotIn("Other's Meeting", body)

    def test_sidebar_boardroom_entry_shows_coming_soon(self):
        # The sidebar entry no longer navigates — it announces "coming soon"
        # instead, while the module itself stays reachable directly.
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("ceo_dashboard")).content.decode()
        self.assertIn("Boardroom", body)
        self.assertIn("comingSoon('Boardroom &amp; Meetings')", body)
        self.assertNotIn(
            f'href="{reverse("module_boardroom:meetings")}"', body)
        self.client.force_login(self.admin)
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("Boardroom &amp; Meetings", body)
        self.assertIn("comingSoon('Boardroom &amp; Meetings')", body)
        self.assertNotIn(
            f'href="{reverse("module_boardroom:meetings")}"', body)
        # …and the boardroom module itself still renders when opened directly
        self.assertEqual(
            self.client.get(reverse("module_boardroom:meetings")).status_code,
            200)


class ElectionTests(TestCase):
    """World-class elections: per-school scoping, voting booth, analytics."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from results.models import Election, Candidate, Student
        self.now = timezone.now()
        self.td = timedelta
        self.ceo = User.objects.create_superuser(
            username="el_ceo", email="el@c.test", password="x")
        self.school = School.objects.create(name="Election Academy", code="ELC")
        self.other = School.objects.create(name="Other Academy", code="OTH2")
        self.admin = User.objects.create_user(
            username="el_admin", email="ea@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        Student.objects.create(
            school=self.school, student_id="EL001", name="Voter One")
        Student.objects.create(
            school=self.school, student_id="EL002", name="Voter Two")

    def _election(self, school, title="Head Prefect Elections",
                  start_delta=-1, end_delta=2, etype="student"):
        from results.models import Election
        e = Election.objects.create(
            title=title, election_type=etype, school=school,
            start_date=self.now + self.td(hours=start_delta),
            end_date=self.now + self.td(days=end_delta))
        return e

    def test_admin_sees_own_school_elections_and_creates_one(self):
        e = self._election(self.school)
        self._election(self.other, title="Other School Election")
        self.client.force_login(self.admin)
        body = self.client.get(reverse("election_list")).content.decode()
        self.assertIn("Head Prefect Elections", body)
        self.assertNotIn("Other School Election", body)
        self.assertEqual(e.status, "live")
        self.assertEqual(e.voter_count, 2)

    def test_create_election_assigns_school_and_rejects_bad_dates(self):
        from results.models import Election
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("create_election"), {
            "title": "Green Council",
            "election_type": "student",
            "start_date": (self.now - self.td(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "end_date": (self.now + self.td(days=2)).strftime("%Y-%m-%dT%H:%M"),
        })
        self.assertEqual(resp.status_code, 302)
        e = Election.objects.get(title="Green Council")
        self.assertEqual(e.school, self.school)
        # invalid window is rejected and nothing is saved
        resp = self.client.post(reverse("create_election"), {
            "title": "Bad Window",
            "election_type": "student",
            "start_date": (self.now + self.td(days=3)).strftime("%Y-%m-%dT%H:%M"),
            "end_date": (self.now + self.td(days=1)).strftime("%Y-%m-%dT%H:%M"),
        })
        self.assertFalse(Election.objects.filter(title="Bad Window").exists())

    def test_voting_flow_and_results_analytics(self):
        e = self._election(self.school)
        self.client.force_login(self.admin)
        self.client.post(
            reverse("create_candidate", args=[e.pk]),
            {"name": "Alice", "position": "Head Prefect", "manifesto": "Lead well"})
        self.client.post(
            reverse("create_candidate", args=[e.pk]),
            {"name": "Brian", "position": "Head Prefect", "manifesto": "Sport first"})
        cand = e.candidates.first()
        # vote
        self.client.post(reverse("election_detail", args=[e.pk]),
                         {"candidate_id": cand.pk})
        self.assertEqual(e.votes_cast, 1)
        # results page shows analytics + winner
        body = self.client.get(
            reverse("election_results", args=[e.pk])).content.decode()
        self.assertIn("shareChart", body)
        self.assertIn("Voter Turnout", body)
        self.assertIn("Winner", body)
        # re-voting updates, does not double count
        other = e.candidates.exclude(pk=cand.pk).first()
        self.client.post(reverse("election_detail", args=[e.pk]),
                         {"candidate_id": other.pk})
        self.assertEqual(e.votes_cast, 1)
        self.assertEqual(other.votes.count(), 1)

    def test_voting_blocked_when_not_live(self):
        from results.models import Candidate
        e = self._election(self.school, start_delta=-3, end_delta=-1)  # ended
        c = Candidate.objects.create(election=e, name="Late", position="Rep")
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("election_detail", args=[e.pk]),
            {"candidate_id": c.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(e.votes_cast, 0)

    def test_ceo_sees_all_schools_and_school_field_on_create(self):
        self._election(self.school)
        self._election(self.other, title="Other School Election")
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("election_list")).content.decode()
        self.assertIn("Head Prefect Elections", body)
        self.assertIn("Other School Election", body)
        self.assertIn("All Schools", body)
        body = self.client.get(reverse("create_election")).content.decode()
        self.assertIn('name="school"', body)


class ElectionPortalTests(TestCase):
    """Portal elections: self-service ballots, class reps and parent access."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from modules.payments.models import StudentParentLink
        from results.models import (
            Candidate, Election, ElectionClassRepresentative,
        )
        self.now = timezone.now()
        self.td = timedelta
        self.school = School.objects.create(name="Portal Election School", code="PES")
        self.other = School.objects.create(name="Elsewhere", code="ELS")

        self.admin = User.objects.create_user(
            username="ep_admin", email="epa@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()

        self.teacher_user = User.objects.create_user(
            username="ep_teacher", email="ept@s.test", password="x",
            role="teacher", first_name="Test", last_name="Teacher")
        self.teacher_user.school = self.school
        self.teacher_user.save()
        self.teacher = Teacher.objects.create(
            school=self.school, full_name="Test Teacher",
            email="teacher@pes.test", user=self.teacher_user)

        self.class_a = SchoolClass.objects.create(name="Grade 6A", school=self.school)
        self.class_b = SchoolClass.objects.create(name="Grade 6B", school=self.school)
        self.learner_a = Student.objects.create(
            school=self.school, name="Alice Learner", student_id="PES001",
            student_class=self.class_a)
        self.learner_b = Student.objects.create(
            school=self.school, name="Brian Learner", student_id="PES002",
            student_class=self.class_b)

        self.student_user = User.objects.create_user(
            username="PES001", email="alice@pes.test", password="x", role="student")
        self.student_user.school = self.school
        self.student_user.save()
        self.learner_a.user = self.student_user
        self.learner_a.save()

        self.parent_user = User.objects.create_user(
            username="parent_pes", email="parent@pes.test", password="x", role="parent")
        self.parent_user.school = self.school
        self.parent_user.save()
        StudentParentLink.objects.create(
            student=self.learner_a, parent=self.parent_user)

        self.student_election = Election.objects.create(
            title="Student Council 2026", election_type="student", school=self.school,
            start_date=self.now - self.td(hours=1),
            end_date=self.now + self.td(days=2),
            allow_parent_voting=False,
        )
        self.staff_election = Election.objects.create(
            title="Staff Council 2026", election_type="staff", school=self.school,
            start_date=self.now - self.td(hours=1),
            end_date=self.now + self.td(days=2),
        )
        self.head_a = Candidate.objects.create(
            election=self.student_election, name="Alice Head", position="Head Prefect")
        self.head_b = Candidate.objects.create(
            election=self.student_election, name="Brian Head", position="Head Prefect")
        self.sports_a = Candidate.objects.create(
            election=self.student_election, name="Sports One", position="Sports Captain")
        self.sports_b = Candidate.objects.create(
            election=self.student_election, name="Sports Two", position="Sports Captain")
        self.staff_chair = Candidate.objects.create(
            election=self.staff_election, name="Chair One", position="Chairperson")
        self.staff_welfare = Candidate.objects.create(
            election=self.staff_election, name="Welfare One", position="Welfare Officer")

        ElectionClassRepresentative.objects.create(
            election=self.student_election, school_class=self.class_a,
            teacher=self.teacher)

    def _login(self, user):
        self.client.force_login(user)

    def test_student_portal_lists_only_student_elections(self):
        self._login(self.student_user)
        body = self.client.get(reverse("portal_elections")).content.decode()
        self.assertIn("Student Council 2026", body)
        self.assertNotIn("Staff Council 2026", body)
        self.assertIn(reverse("portal_elections"), body)

    def test_teacher_and_parent_portals_expose_elections_button(self):
        for user, page in (
            (self.teacher_user, "teacher_dashboard"),
            (self.parent_user, "parent_dashboard"),
        ):
            self._login(user)
            body = self.client.get(reverse(page)).content.decode()
            self.assertIn(reverse("portal_elections"), body, page)
            self.assertIn("Elections", body, page)

    def test_teacher_landing_separates_staff_and_class_ballots(self):
        self._login(self.teacher_user)
        body = self.client.get(reverse("portal_elections")).content.decode()
        self.assertIn("Staff elections", body)
        self.assertIn("My class voting", body)
        self.assertIn("Staff Council 2026", body)
        self.assertIn("Student Council 2026", body)

    def test_student_can_vote_once_per_position(self):
        from results.models import Vote
        self._login(self.student_user)
        url = reverse("portal_election_detail", args=[self.student_election.id])
        self.client.post(url, {"position": "Head Prefect", "candidate_id": self.head_a.id})
        vote = Vote.objects.get(
            election=self.student_election, student=self.learner_a,
            position="Head Prefect")
        self.assertEqual(vote.candidate, self.head_a)
        self.assertIsNone(vote.voter)
        # A second attempt is rejected, not treated as a vote change, and the
        # page opens a clear "already voted" alert.
        resp = self.client.post(
            url, {"position": "Head Prefect", "candidate_id": self.head_b.id},
            follow=True,
        )
        body = resp.content.decode()
        self.assertIn("Vote already recorded", body)
        self.assertIn("You have already voted for", body)
        self.assertEqual(Vote.objects.filter(
            election=self.student_election, student=self.learner_a,
            position="Head Prefect").count(), 1)
        self.assertEqual(Vote.objects.get(
            election=self.student_election, student=self.learner_a,
            position="Head Prefect").candidate, self.head_a)
        self.client.post(url, {"position": "Sports Captain", "candidate_id": self.sports_a.id})
        self.assertEqual(Vote.objects.filter(
            election=self.student_election, student=self.learner_a).count(), 2)

    def test_class_only_position_is_limited_to_selected_class(self):
        from results.models import Candidate, Vote
        class_a_rep = Candidate.objects.create(
            election=self.student_election, name="Alice Class Rep",
            position="Class Representative", scope="class",
            eligible_class=self.class_a,
        )
        class_b_rep = Candidate.objects.create(
            election=self.student_election, name="Brian Class Rep",
            position="Class Representative", scope="class",
            eligible_class=self.class_b,
        )
        self._login(self.student_user)
        url = reverse("portal_election_detail", args=[self.student_election.id])
        body = self.client.get(url).content.decode()
        self.assertIn("Class Representative · Grade 6A", body)
        self.assertIn("Class Representative · Grade 6B", body)
        self.assertIn("open only to learners in", body)
        self.client.post(url, {
            "position": "Class Representative",
            "candidate_id": class_b_rep.id,
        })
        self.assertFalse(Vote.objects.filter(
            election=self.student_election, student=self.learner_a,
            position="Class Representative", eligible_class=self.class_b,
        ).exists())
        self.client.post(url, {
            "position": "Class Representative",
            "candidate_id": class_a_rep.id,
        })
        vote = Vote.objects.get(
            election=self.student_election, student=self.learner_a,
            position="Class Representative", eligible_class=self.class_a)
        self.assertEqual(vote.candidate, class_a_rep)

    def test_teacher_rep_cannot_vote_another_class_position(self):
        from results.models import Candidate, Vote
        class_b_rep = Candidate.objects.create(
            election=self.student_election, name="Brian Class Rep",
            position="Class Representative", scope="class",
            eligible_class=self.class_b,
        )
        self._login(self.teacher_user)
        url = reverse("portal_election_detail", args=[self.student_election.id])
        self.client.post(url, {
            "class_id": self.class_a.id,
            "student_id": self.learner_a.id,
            "position": "Class Representative",
            "candidate_id": class_b_rep.id,
        })
        self.assertFalse(Vote.objects.filter(
            election=self.student_election, student=self.learner_a).exists())

    def test_admin_can_create_class_only_position(self):
        from results.models import Candidate
        self._login(self.admin)
        resp = self.client.post(
            reverse("create_candidate", args=[self.student_election.id]),
            {
                "name": "Alice Class Rep",
                "position": "Class Representative",
                "scope": "class",
                "eligible_class": self.class_a.id,
            },
        )
        self.assertEqual(resp.status_code, 302)
        candidate = Candidate.objects.get(
            election=self.student_election, name="Alice Class Rep")
        self.assertEqual(candidate.scope, Candidate.SCOPE_CLASS)
        self.assertEqual(candidate.eligible_class, self.class_a)
        # The same position can run in another class.
        resp = self.client.post(
            reverse("create_candidate", args=[self.student_election.id]),
            {
                "name": "Brian Class Rep",
                "position": "Class Representative",
                "scope": "class",
                "eligible_class": self.class_b.id,
            },
        )
        self.assertEqual(resp.status_code, 302)
        # A whole-school candidate with the same position is rejected, because
        # the audience for one position must stay consistent.
        resp = self.client.post(
            reverse("create_candidate", args=[self.student_election.id]),
            {"name": "Mixed Audience", "position": "Class Representative", "scope": "school"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Candidate.objects.filter(
            election=self.student_election, name="Mixed Audience").exists())

    def test_parent_cannot_vote_until_school_enables_it(self):
        from results.models import Vote
        self._login(self.parent_user)
        url = reverse("portal_election_detail", args=[self.student_election.id])
        self.client.post(url, {
            "child_id": self.learner_a.id,
            "position": "Head Prefect",
            "candidate_id": self.head_a.id,
        })
        self.assertFalse(Vote.objects.filter(
            election=self.student_election, student=self.learner_a).exists())

        self.student_election.allow_parent_voting = True
        self.student_election.save(update_fields=["allow_parent_voting"])
        self.client.post(url, {
            "child_id": self.learner_a.id,
            "position": "Head Prefect",
            "candidate_id": self.head_a.id,
        })
        vote = Vote.objects.get(
            election=self.student_election, student=self.learner_a,
            position="Head Prefect")
        self.assertEqual(vote.cast_by, self.parent_user)

    def test_teacher_rep_can_vote_for_assigned_class_only(self):
        from results.models import Vote
        self._login(self.teacher_user)
        url = reverse("portal_election_detail", args=[self.student_election.id])
        self.client.post(url, {
            "class_id": self.class_a.id,
            "student_id": self.learner_a.id,
            "position": "Head Prefect",
            "candidate_id": self.head_a.id,
        })
        self.assertTrue(Vote.objects.filter(
            election=self.student_election, student=self.learner_a,
            position="Head Prefect").exists())
        self.client.post(url, {
            "class_id": self.class_a.id,
            "student_id": self.learner_b.id,
            "position": "Head Prefect",
            "candidate_id": self.head_b.id,
        })
        self.assertFalse(Vote.objects.filter(
            election=self.student_election, student=self.learner_b).exists())

    def test_teacher_can_view_ended_election_without_template_errors(self):
        self.staff_election.end_date = self.now - self.td(hours=1)
        self.staff_election.save(update_fields=["end_date"])
        self._login(self.teacher_user)
        resp = self.client.get(
            reverse("portal_election_detail", args=[self.staff_election.id]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Voting has closed", body)
        self.assertIn("Chair One", body)

    def test_teacher_can_vote_in_staff_election_positions(self):
        from results.models import Vote
        self._login(self.teacher_user)
        url = reverse("portal_election_detail", args=[self.staff_election.id])
        self.client.post(url, {"position": "Chairperson", "candidate_id": self.staff_chair.id})
        self.client.post(url, {"position": "Welfare Officer", "candidate_id": self.staff_welfare.id})
        votes = Vote.objects.filter(
            election=self.staff_election, voter=self.teacher_user)
        self.assertEqual(votes.count(), 2)

    def test_admin_monitor_shows_teacher_assisted_ballots(self):
        from results.models import Vote
        Vote.objects.create(
            election=self.student_election, candidate=self.head_a,
            position="Head Prefect", student=self.learner_a,
            cast_by=self.teacher_user)
        self._login(self.admin)
        body = self.client.get(reverse(
            "election_monitor", args=[self.student_election.id])).content.decode()
        self.assertIn("Student Voting Monitor", body)
        self.assertIn("Alice Learner", body)
        self.assertIn("Test Teacher", body)
        self.assertIn("Teacher-Assisted", body)

    def test_class_rep_page_requires_every_class(self):
        from results.models import ElectionClassRepresentative
        Teacher.objects.create(school=self.school, full_name="Registry Only")
        self._login(self.admin)
        url = reverse("election_class_reps", args=[self.student_election.id])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Registry Only", resp.content.decode())
        self.client.post(url, {
            f"teacher_{self.class_a.id}": self.teacher.id,
            "allow_parent_voting": "on",
        })
        self.assertFalse(ElectionClassRepresentative.objects.filter(
            election=self.student_election, school_class=self.class_b).exists())
        self.client.post(url, {
            f"teacher_{self.class_a.id}": self.teacher.id,
            f"teacher_{self.class_b.id}": self.teacher.id,
            "allow_parent_voting": "on",
        })
        self.assertEqual(ElectionClassRepresentative.objects.filter(
            election=self.student_election).count(), 2)
        self.student_election.refresh_from_db()
        self.assertTrue(self.student_election.allow_parent_voting)

    def test_results_are_grouped_by_position(self):
        from results.models import Vote
        Vote.objects.create(
            election=self.student_election, candidate=self.head_a,
            position="Head Prefect", student=self.learner_a)
        self._login(self.admin)
        body = self.client.get(reverse(
            "election_results", args=[self.student_election.id])).content.decode()
        self.assertIn("Head Prefect", body)
        self.assertIn("Sports Captain", body)
        self.assertIn("Leading by position", body)


class StudentPhotoTests(TestCase):
    """Student photo feature: upload via add/edit forms, render in the
    students dashboard table, and graceful fallback when absent."""

    def setUp(self):
        self.school = School.objects.create(name="Photo Academy")
        self.user = User.objects.create_superuser(
            username="photo_admin", email="p@s.test", password="x"
        )
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def _payload(self, **overrides):
        data = {
            "name": "Alice Wanjiru",
            "gender": "Female",
            "student_type": "Day Scholar",
            "date_of_birth": "2010-05-01",
            "parent_name": "Grace Wanjiru",
            "parent_phone": "254700111222",
            "prefect_of_class": "on",
        }
        data.update(overrides)
        return data

    def test_add_student_with_photo_upload(self):
        from PIL import Image
        import io

        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(buf, format="JPEG")
        buf.name = "alice.jpg"
        buf.seek(0)

        resp = self.client.post(
            reverse("add_student"),
            {**self._payload(), "photo": buf},
            format="multipart",
        )
        self.assertRedirects(resp, reverse("student_list"))
        student = Student.objects.get(name="Alice Wanjiru")
        self.assertTrue(student.photo)
        self.assertTrue(student.photo.name.startswith("student_photos/"))

    def test_student_list_shows_photo_column(self):
        resp = self.client.get(reverse("student_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "adm-ava")  # avatar inside merged Student cell

    def test_student_list_shows_uploaded_photo(self):
        from PIL import Image
        import io

        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(buf, format="JPEG")
        buf.name = "bob.jpg"
        buf.seek(0)
        self.client.post(
            reverse("add_student"),
            {**self._payload(name="Bob Kimani"), "photo": buf},
            format="multipart",
        )
        student = Student.objects.get(name="Bob Kimani")
        resp = self.client.get(reverse("student_list"))
        self.assertContains(resp, student.photo.url)

    def test_student_without_photo_shows_avatar_fallback(self):
        Student.objects.create(school=self.school, name="No Photo", student_id="STU1")
        resp = self.client.get(reverse("student_list"))
        self.assertEqual(resp.status_code, 200)
        # Avatar placeholder div, not an <img>
        self.assertContains(resp, "adm-ava ph")
        self.assertNotContains(resp, "<img src=\"/media/student_photos/")

    def test_edit_student_replace_photo(self):
        from PIL import Image
        import io

        student = Student.objects.create(
            school=self.school, name="Cara Otieno", student_id="STU2"
        )
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "blue").save(buf, format="JPEG")
        buf.name = "cara.jpg"
        buf.seek(0)
        resp = self.client.post(
            reverse("edit_student", args=[student.id]),
            {**self._payload(name="Cara Otieno"), "photo": buf},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 302)
        student.refresh_from_db()
        self.assertTrue(student.photo)


class PayrollRunsTests(TestCase):
    """Advanced Payroll & HR sidebar interface: payroll run CRUD, close
    protection, snapshotting, and access rules."""

    def setUp(self):
        from results.models import Contract, SchoolSubscription, StaffRecord
        from datetime import timedelta
        self.school = School.objects.create(name="Payroll Academy", code="PA")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=30)},
        )
        self.admin = User.objects.create_user(
            username="pr_admin", email="pr@s.test", password="x", role="admin"
        )
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

        self.staff = StaffRecord.objects.create(
            school=self.school, name="Payee One", email="payee@pa.test",
            phone="254700000002",
        )
        self.payee_user = User.objects.create_user(
            username="payee", email="payee@pa.test", password="x"
        )
        self.staff.user = self.payee_user
        self.staff.save()
        Contract.objects.create(
            user=self.payee_user, school=self.school, contract_type="permanent",
            start_date=date.today(), basic_salary=50000,
        )

    def test_runs_page_requires_login(self):
        self.client.logout()
        resp = self.client.get(reverse("payroll_runs"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)

    def test_create_run_with_auto_name_and_snapshot(self):
        resp = self.client.post(reverse("payroll_run_create"), {
            "name": "",
            "start_date": "2026-10-01",
            "end_date": "2026-10-31",
        })
        self.assertEqual(resp.status_code, 302)
        from results.models import PayrollRun
        run = PayrollRun.objects.get(school=self.school)
        self.assertEqual(run.name, "2026 October")
        self.assertFalse(run.is_closed)
        # Active contract snapshotted at its basic salary
        record = PayrollRecord.objects.filter(
            school=self.school, month=10, year=2026
        ).first()
        self.assertIsNotNone(record)
        self.assertEqual(record.basic_salary, 50000)
        self.assertEqual(record.payroll_run, run)

    def test_duplicate_run_name_rejected(self):
        from results.models import PayrollRun
        PayrollRun.objects.create(
            school=self.school, name="2026 October",
            start_date=date(2026, 10, 1), end_date=date(2026, 10, 31),
        )
        resp = self.client.post(reverse("payroll_run_create"), {
            "name": "2026 October",
            "start_date": "2026-10-01",
            "end_date": "2026-10-31",
        }, follow=True)
        self.assertEqual(
            PayrollRun.objects.filter(school=self.school).count(), 1
        )
        messages_list = list(resp.context["messages"])
        self.assertTrue(any("already exists" in str(m) for m in messages_list))

    def test_end_before_start_rejected(self):
        resp = self.client.post(reverse("payroll_run_create"), {
            "name": "Backwards",
            "start_date": "2026-10-31",
            "end_date": "2026-10-01",
        }, follow=True)
        self.assertFalse(
            PayrollRun.objects.filter(school=self.school).exists()
        )

    def test_close_blocks_edit_and_delete_then_reopen_allows(self):
        from results.models import PayrollRun
        run = PayrollRun.objects.create(
            school=self.school, name="2026 May",
            start_date=date(2026, 5, 1), end_date=date(2026, 5, 31),
        )
        self.client.post(reverse("payroll_run_close", args=[run.pk]))
        run.refresh_from_db()
        self.assertTrue(run.is_closed)
        # Delete blocked while closed
        self.client.post(reverse("payroll_run_delete", args=[run.pk]))
        self.assertTrue(PayrollRun.objects.filter(pk=run.pk).exists())
        # Edit blocked while closed
        resp = self.client.post(reverse("payroll_run_edit", args=[run.pk]), {
            "name": "Hacked", "start_date": "2026-05-01", "end_date": "2026-05-31",
        })
        run.refresh_from_db()
        self.assertEqual(run.name, "2026 May")
        # Reopen -> delete works
        self.client.post(reverse("payroll_run_close", args=[run.pk]))
        self.client.post(reverse("payroll_run_delete", args=[run.pk]))
        self.assertFalse(PayrollRun.objects.filter(pk=run.pk).exists())

    def test_runs_table_renders_columns_and_actions(self):
        from results.models import PayrollRun
        PayrollRun.objects.create(
            school=self.school, name="2018 May",
            start_date=date(2018, 5, 1), end_date=date(2018, 5, 31),
        )
        resp = self.client.get(reverse("payroll_runs"))
        body = resp.content.decode()
        self.assertIn("2018 May", body)
        for header in ["Name", "Starting Date", "Ending Date", "Closed", "Actions"]:
            self.assertIn(header, body)
        self.assertIn("btn-view", body)
        self.assertIn("btn-edit", body)
        self.assertIn("btn-del", body)
        # Count badge shows the number of runs
        self.assertIn('count-badge', body)

    def test_tenant_isolation_other_school_run_hidden(self):
        from results.models import PayrollRun, School as S
        other = S.objects.create(name="Other Academy", code="OA")
        PayrollRun.objects.create(
            school=other, name="Secret Run",
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
        )
        resp = self.client.get(reverse("payroll_runs"))
        self.assertNotContains(resp, "Secret Run")
        # Direct URL also 404s
        run = PayrollRun.objects.get(name="Secret Run")
        resp = self.client.get(reverse("payroll_run_detail", args=[run.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_hr_dashboard_and_payroll_are_school_scoped(self):
        from results.models import LeaveRequest, PayrollRun, School as S
        other = S.objects.create(name="Other Payroll Academy", code="OPA")
        PayrollRun.objects.create(
            school=other, name="Foreign Secret Run",
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
        )
        foreign_user = User.objects.create_user(
            username="foreign_pay", email="fp@opa.test", password="x")
        LeaveRequest.objects.create(
            user=foreign_user, school=other, leave_type="annual",
            start_date=date(2026, 2, 1), end_date=date(2026, 2, 2),
            days_count=2, reason="Foreign secret leave",
        )
        body = self.client.get(reverse("hr_dashboard")).content.decode()
        self.assertNotIn("Foreign Secret Run", body)
        self.assertNotIn("Foreign secret leave", body)

    def test_payslip_does_not_read_another_schools_staff_metadata(self):
        from results.models import School as S, StaffRecord
        other = S.objects.create(name="Metadata Academy", code="MDA")
        foreign_user = User.objects.create_user(
            username="foreign_meta", email="fm@mda.test", password="x")
        StaffRecord.objects.create(
            school=other, name="Foreign Metadata", user=foreign_user,
            payroll_number="SECRET-PAYROLL-999",
        )
        record = PayrollRecord.objects.create(
            user=foreign_user, school=self.school, month=8, year=2026,
            basic_salary=50000, net_salary=45000,
        )
        body = self.client.get(
            reverse("payslip_view", args=[record.pk])).content.decode()
        self.assertNotIn("SECRET-PAYROLL-999", body)

    def test_data_import_centre_renders_with_school_templates(self):
        resp = self.client.get(reverse("data_import"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Imports &amp; Exports", body)
        self.assertIn("Students", body)
        self.assertIn("Download template", body)
        self.assertIn(reverse("data_import_template", args=["students"]), body)

    def test_edit_staff_requires_staff_management_permission(self):
        from results.models import StaffRecord
        plain = User.objects.create_user(
            username="plain_staff", email="plain@pa.test", password="x",
            role="staff", school=self.school,
        )
        before = self.staff.name
        self.client.force_login(plain)
        resp = self.client.post(
            reverse("edit_staff", args=[self.staff.pk]),
            {"name": "Hijacked Name", "role": self.staff.role},
        )
        self.assertEqual(resp.status_code, 302)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.name, before)

    def test_salary_advance_workflow(self):
        resp = self.client.post(reverse("salary_advance_add"), {
            "staff_id": self.staff.id, "amount": "10000",
            "installments": "2", "reason": "School fees",
        })
        self.assertEqual(resp.status_code, 302)
        from results.models import SalaryAdvance
        adv = SalaryAdvance.objects.get(school=self.school)
        self.assertEqual(adv.status, "pending")
        self.client.post(reverse("salary_advance_decide", args=[adv.pk]),
                         {"decision": "approved"})
        adv.refresh_from_db()
        self.assertEqual(adv.status, "approved")
        self.assertEqual(adv.decided_by, self.admin)
        self.client.post(reverse("salary_advance_decide", args=[adv.pk]),
                         {"decision": "repaid"})
        adv.refresh_from_db()
        self.assertEqual(adv.status, "repaid")

    def test_zero_amount_advance_rejected(self):
        self.client.post(reverse("salary_advance_add"), {
            "staff_id": self.staff.id, "amount": "0", "installments": "1",
        })
        self.assertFalse(
            SalaryAdvance.objects.filter(school=self.school).exists()
        )

    def test_department_crud(self):
        resp = self.client.post(reverse("department_add"), {
            "name": "Science", "head_id": "", "description": "Lab crew",
        })
        self.assertEqual(resp.status_code, 302)
        dep = StaffDepartment.objects.get(school=self.school, name="Science")
        self.assertEqual(dep.description, "Lab crew")
        # Duplicate rejected
        self.client.post(reverse("department_add"), {"name": "Science"})
        self.assertEqual(
            StaffDepartment.objects.filter(school=self.school).count(), 1
        )
        self.client.post(reverse("department_delete", args=[dep.pk]))
        self.assertFalse(
            StaffDepartment.objects.filter(pk=dep.pk).exists()
        )

    def test_biometric_csv_import(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from results.models import BiometricScan
        csv_content = (
            "staff_email,direction,scanned_at,device_id\n"
            f"{self.payee_user.email},in,2026-09-18T07:55:00,BIO-1\n"
            f"{self.payee_user.email},out,2026-09-18T17:02:00,BIO-1\n"
            "unknown@x.test,in,2026-09-18T08:00:00,BIO-1\n"
        ).encode()
        upload = SimpleUploadedFile("scans.csv", csv_content, content_type="text/csv")
        self.client.post(reverse("biometric_import"), {"csv_file": upload})
        self.assertEqual(
            BiometricScan.objects.filter(school=self.school).count(), 2
        )
        scan = BiometricScan.objects.filter(direction="in").first()
        self.assertEqual(scan.device_id, "BIO-1")

    def test_hr_dashboard_renders_new_sections(self):
        resp = self.client.get(reverse("hr_dashboard"))
        body = resp.content.decode()
        self.assertNotIn('class="tab-nav', body)  # old top tabs removed
        self.assertIn('id="advances"', body)
        self.assertIn('id="departments"', body)
        self.assertIn('id="biometric"', body)
        self.assertIn("hr-sub-sidebar", body)


def _pdf_page_count(data):
    """Page count of generated PDF bytes (pypdf when available)."""
    try:
        import io
        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(data)).pages)
    except Exception:
        import re
        return len(re.findall(rb"/Type\s*/Page[^s]", data))


class ReportCardBulkPrintTests(TestCase):
    """Bulk Report Cards.

    One report design serves both the individual Export and the bulk print:
    the bulk document must contain the *same* card markup, exactly one A4 page
    per student, in ONE document / ONE PDF — and every query must stay inside
    the signed-in administrator's school.
    """

    def setUp(self):
        self.school = School.objects.create(name="Bulk Academy", code="BKA",
                                            address="P.O. Box 7, Nairobi",
                                            phone="0711000000", email="bulk@ac.ke")
        self.other = School.objects.create(name="Other Academy", code="OTA")
        self.stream = Stream.objects.create(school=self.school, name="East")
        self.teacher = Teacher.objects.create(school=self.school, full_name="Ms. Achieng")
        self.cls = SchoolClass.objects.create(name="Grade 9", stream=self.stream,
                                              school=self.school, teacher=self.teacher)
        self.term = Term.objects.create(name="Term 1", school=self.school,
                                        start_date=date(2026, 1, 5),
                                        end_date=date(2026, 4, 10))
        self.exam = Exam.objects.create(name="End Year Exam", year=2026, term=self.term,
                                        school=self.school, max_score=100)
        self.subjects = [Subject.objects.create(school=self.school, name=n)
                         for n in ("CAS", "CRE", "ENG", "MAT")]

        self.students = []
        for i, (name, marks) in enumerate(zip(
                ("Cynthia Tebian", "Brian Otieno", "Mary Achieng"),
                ([90, 85, 70, 40], [60, 55, 50, 45], [30, 25, 20, 15]))):
            student = Student.objects.create(
                school=self.school, student_id=f"BKA/00{i}", name=name,
                gender="Female", student_class=self.cls,
                date_of_birth=date(2011, 5, 27))
            for subject, mark in zip(self.subjects, marks):
                Result.objects.create(student=student, subject=subject, exam=self.exam,
                                      marks=mark, school=self.school)
            self.students.append(student)

        self.admin = User.objects.create_user(username="bulk_admin", email="b@a.test",
                                              password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    # ------------------------------------------------------------------ helpers
    def _ids(self, *students):
        return ",".join(str(s.id) for s in (students or self.students))

    def _print(self, **params):
        return self.client.get(reverse("report_cards_bulk_print"), params)

    def _pdf(self, **params):
        return self.client.get(reverse("report_cards_bulk_pdf"), params)

    def _students_json(self, **params):
        resp = self.client.get(reverse("report_cards_bulk_students"), params)
        return resp.status_code, resp.json()

    # ------------------------------------------------------------------ filters
    def test_students_json_is_live_and_school_scoped(self):
        status, data = self._students_json(class_name="Grade 9", exam_id=self.exam.id)
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 3)
        self.assertEqual({s["name"] for s in data["students"]},
                         {"Cynthia Tebian", "Brian Otieno", "Mary Achieng"})
        self.assertTrue(all(s["has_results"] for s in data["students"]))

    def test_stream_filter_narrows_the_selection(self):
        west = Stream.objects.create(school=self.school, name="West")
        west_cls = SchoolClass.objects.create(name="Grade 9", stream=west, school=self.school)
        Student.objects.create(school=self.school, student_id="BKA/900", name="West Kid",
                               student_class=west_cls)
        _, data = self._students_json(class_name="Grade 9", stream_id=self.stream.id,
                                      exam_id=self.exam.id)
        self.assertEqual(data["count"], 3)
        self.assertNotIn("West Kid", {s["name"] for s in data["students"]})

    # ------------------------------------------------------------------ document
    def test_print_document_holds_one_card_per_student_in_one_document(self):
        resp = self._print(class_name="Grade 9", exam_id=self.exam.id)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        # ONE document, one card per student (no tab/window per student).
        self.assertEqual(body.count('class="bulk-report-card"'), 3)
        self.assertIn("<!DOCTYPE html>", body)
        self.assertIn("size: A4 portrait", body)
        for name in ("Cynthia Tebian", "Brian Otieno", "Mary Achieng"):
            self.assertIn(name, body)

    def test_bulk_card_uses_the_same_design_as_the_individual_report(self):
        body = self._print(class_name="Grade 9", exam_id=self.exam.id).content.decode()
        for section in ("STUDENT ACADEMIC REPORT", "STUDENT DETAILS", "OVERALL PERFORMANCE",
                        "QUICK SUMMARY", "SUBJECT PERFORMANCE", "PERFORMANCE ANALYSIS",
                        "GRADE DISTRIBUTION (CLASS)", "TERM COMPARISON", "TEACHER'S COMMENT",
                        "PRINCIPAL'S REMARK", "GRADING SYSTEM"):
            self.assertIn(section, body)

    def test_bulk_uses_the_shared_report_card_calculations(self):
        """The bulk page carries the exact values from the shared builder."""
        from .report_cards import build_report_card_context

        student = self.students[0]
        ctx = build_report_card_context(student, self.exam, self.school)
        body = self._print(class_name="Grade 9", exam_id=self.exam.id,
                           student_ids=str(student.id)).content.decode()

        self.assertEqual(body.count('class="bulk-report-card"'), 1)
        self.assertIn(ctx["report_no"], body)
        self.assertIn(f">{ctx['overall_pl']}<", body)              # grade chip
        self.assertIn(ctx["teacher_comment"], body)
        self.assertIn(ctx["principal_remark"], body)
        self.assertIn(f"{ctx['position_class']} / {ctx['class_size']}", body)
        self.assertIn(f"{ctx['avg_pct']}%", body)
        self.assertIn(f"{ctx['total_marks']} / {ctx['total_out_of']}", body)

    def test_selected_subset_only_prints_those_students(self):
        student = self.students[1]
        body = self._print(class_name="Grade 9", exam_id=self.exam.id,
                           student_ids=str(student.id)).content.decode()
        self.assertEqual(body.count('class="bulk-report-card"'), 1)
        self.assertIn("Brian Otieno", body)
        self.assertNotIn("Cynthia Tebian", body)
        pdf = self._pdf(class_name="Grade 9", exam_id=self.exam.id, student_ids=str(student.id))
        self.assertEqual(_pdf_page_count(pdf.content), 1)

    # ------------------------------------------------------------------ PDF
    def test_pdf_has_one_a4_page_per_selected_student(self):
        for count in (1, 3):
            students = self.students[:count]
            pdf = self._pdf(class_name="Grade 9", exam_id=self.exam.id,
                            student_ids=self._ids(*students))
            self.assertEqual(pdf.status_code, 200)
            self.assertEqual(pdf["Content-Type"], "application/pdf")
            self.assertEqual(_pdf_page_count(pdf.content), count,
                             f"{count} selected students should give {count} pages")

    def test_pdf_filename_is_dynamic_and_includes_stream_when_selected(self):
        pdf = self._pdf(class_name="Grade 9", exam_id=self.exam.id)
        self.assertIn('filename="Grade_9_Term_1_2026_Report_Cards.pdf"',
                      pdf["Content-Disposition"])
        streamed = self._pdf(class_name="Grade 9", stream_id=self.stream.id, exam_id=self.exam.id)
        self.assertIn('filename="Grade_9_East_Term_1_2026_Report_Cards.pdf"',
                      streamed["Content-Disposition"])

    # ------------------------------------------------------------------ states
    def test_no_students_reports_empty_state_and_disables_generation(self):
        _, data = self._students_json(class_name="Grade 12", exam_id=self.exam.id)
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 0)

        body = self._print(class_name="Grade 12", exam_id=self.exam.id).content.decode()
        self.assertIn("No students found for the selected criteria.", body)
        self.assertEqual(body.count('class="bulk-report-card"'), 0)
        self.assertEqual(self._pdf(class_name="Grade 12", exam_id=self.exam.id).status_code, 404)

    def test_missing_exam_is_reported_not_rendered(self):
        resp = self._print(class_name="Grade 9")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content.decode().count('class="bulk-report-card"'), 0)
        _, data = self._students_json(class_name="Grade 9")
        self.assertFalse(data["ok"])
        self.assertIn("examination", data["error"].lower())

    def test_student_without_marks_is_reported_not_printed_blank(self):
        Student.objects.create(school=self.school, student_id="BKA/099", name="No Marks Kid",
                               student_class=self.cls)
        resp = self._print(class_name="Grade 9", exam_id=self.exam.id)
        body = resp.content.decode()
        self.assertEqual(body.count('class="bulk-report-card"'), 3)
        self.assertIn("could not be generated", body)
        self.assertIn("No Marks Kid", body)
        # The other students are still generated — one failure never voids the run.
        pdf = self._pdf(class_name="Grade 9", exam_id=self.exam.id)
        self.assertEqual(_pdf_page_count(pdf.content), 3)

    # ------------------------------------------------------------------ security
    def test_cross_school_cannot_reach_another_schools_students(self):
        other_admin = User.objects.create_user(username="other_admin_bulk", email="o@a.test",
                                              password="x", role="admin")
        other_admin.school = self.other
        other_admin.save()
        client = Client()
        client.force_login(other_admin)

        # Their own exam (so the failure is not merely "exam not available").
        other_exam = Exam.objects.create(name="Other Exam", year=2026, school=self.other,
                                        max_score=100)

        # Same class name — must still return nothing.
        status, data = (lambda r: (r.status_code, r.json()))(
            client.get(reverse("report_cards_bulk_students"),
                       {"class_name": "Grade 9", "exam_id": other_exam.id}))
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 0)

        # Explicitly naming this school's student ids must not leak them.
        status, data = (lambda r: (r.status_code, r.json()))(
            client.get(reverse("report_cards_bulk_students"),
                       {"exam_id": other_exam.id, "student_ids": self._ids()}))
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 0)

        # This school's exam id is rejected outright.
        status, data = (lambda r: (r.status_code, r.json()))(
            client.get(reverse("report_cards_bulk_students"),
                       {"exam_id": self.exam.id, "student_ids": self._ids()}))
        self.assertFalse(data["ok"])
        self.assertEqual(data["count"], 0)

        # The print document renders no cards for them.
        body = client.get(reverse("report_cards_bulk_print"),
                          {"class_name": "Grade 9", "exam_id": other_exam.id,
                           "stream_id": self.stream.id,
                           "student_ids": self._ids()}).content.decode()
        self.assertEqual(body.count('class="bulk-report-card"'), 0)

        # And the PDF is refused.
        pdf = client.get(reverse("report_cards_bulk_pdf"),
                         {"class_name": "Grade 9", "exam_id": other_exam.id,
                          "student_ids": self._ids()})
        self.assertEqual(pdf.status_code, 404)

    # ------------------------------------------------------------------ UI
    def test_bulk_modal_lives_on_the_report_cards_page(self):
        body = self.client.get(reverse("academic_hub"), {"tab": "reportcards"}).content.decode()
        for needle in ("Print Bulk", "Print Bulk Report Cards", "Academic Year",
                       "Students Found", "Select All", "Cancel", "Preview",
                       "Print All", "Download PDF",
                       reverse("report_cards_bulk_students"),
                       reverse("report_cards_bulk_print"),
                       reverse("report_cards_bulk_pdf")):
            self.assertIn(needle, body)


class LockedModulePopupTests(TestCase):
    """Locked modules stay visible in the sidebar; clicking opens the
    Access-Denied upgrade popup (AJAX card) instead of navigating away.
    Direct visits still get the full upgrade page."""

    def setUp(self):
        self.school = School.objects.create(name="Popup Academy")
        self.admin = User.objects.create_user(
            username="popup_admin", email="p@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def test_direct_visit_renders_full_upgrade_page(self):
        resp = self.client.get(reverse("module_locked", args=["transport"]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("not included in your", body.lower())

    def test_ajax_visit_renders_popup_card(self):
        resp = self.client.get(
            reverse("module_locked", args=["transport"]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Access Denied", body)
        self.assertIn("lm-overlay", body)
        self.assertNotIn("<html", body.lower())

    def test_sidebar_locked_links_carry_click_intercept_class(self):
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("locked-link", body)
        self.assertIn("openLockModal", body)


class AttendanceOverviewMarkingTests(TestCase):
    """Attendance Overview lets the school admin mark the student register
    (class + stream + date) using the same Attendance records as the former
    Students Attendance page, so marks reflect across the system."""

    def setUp(self):
        self.school = School.objects.create(name="Register Academy")
        self.admin = User.objects.create_user(
            username="reg_admin", email="r@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.stream_a = Stream.objects.create(school=self.school, name="Blue")
        self.stream_b = Stream.objects.create(school=self.school, name="Green")
        self.cls_a = SchoolClass.objects.create(name="Grade 9 Blue", school=self.school,
                                                stream=self.stream_a)
        self.cls_b = SchoolClass.objects.create(name="Grade 9 Green", school=self.school,
                                                stream=self.stream_b)
        self.s1 = Student.objects.create(school=self.school, student_id="RG/001",
                                         name="AMY Student", gender="Female",
                                         student_class=self.cls_a)
        self.s2 = Student.objects.create(school=self.school, student_id="RG/002",
                                         name="BRIAN Student", gender="Male",
                                         student_class=self.cls_a)
        self.s3 = Student.objects.create(school=self.school, student_id="RG/003",
                                         name="CINDY Student", gender="Female",
                                         student_class=self.cls_b)

    def test_register_loads_with_stream_filter(self):
        url = (reverse("admin_attendance_overview")
               + f"?tab=students&mark_class={self.cls_a.id}&stream={self.stream_a.id}")
        body = self.client.get(url).content.decode()
        self.assertIn("Mark Attendance Register", body)
        self.assertIn("AMY Student", body)
        self.assertNotIn("CINDY Student", body)  # other stream's class

    def test_marked_attendance_persists_and_reflects_in_overview(self):
        url = reverse("admin_attendance_overview")
        resp = self.client.post(url, {
            "mark_class": str(self.cls_a.id),
            "date": "2026-09-21",
            f"status_{self.s1.id}": "Present",
            f"status_{self.s2.id}": "Late",
        })
        self.assertEqual(resp.status_code, 302)
        a1 = Attendance.objects.get(student=self.s1, date=date(2026, 9, 21))
        a2 = Attendance.objects.get(student=self.s2, date=date(2026, 9, 21))
        self.assertEqual(a1.status, "Present")
        self.assertEqual(a2.status, "Late")
        self.assertEqual(a1.updated_by, self.admin)

    def test_remark_same_date_updates_instead_of_duplicating(self):
        url = reverse("admin_attendance_overview")
        self.client.post(url, {"mark_class": str(self.cls_a.id),
                               "date": "2026-09-21",
                               f"status_{self.s1.id}": "Absent"})
        self.client.post(url, {"mark_class": str(self.cls_a.id),
                               "date": "2026-09-21",
                               f"status_{self.s1.id}": "Present"})
        self.assertEqual(Attendance.objects.filter(
            student=self.s1, date=date(2026, 9, 21)).count(), 1)
        self.assertEqual(Attendance.objects.get(
            student=self.s1, date=date(2026, 9, 21)).status, "Present")

    def test_attendance_date_field_accepts_backdating(self):
        # Regression guard for auto_now_add (which silently overwrote dates).
        a = Attendance.objects.create(student=self.s1, date=date(2026, 9, 1),
                                      status="Present")
        self.assertEqual(a.date, date(2026, 9, 1))

    def test_students_attendance_sidebar_button_removed(self):
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertNotIn("Students Attendance", body)
        self.assertIn("Attendance Overview", body)


class PublishResultsSlicedQuerysetTests(TestCase):
    """Regression: /school-admin/publish-results/?class=&exam= crashed with
    'Cannot filter a query once a slice has been taken'."""

    def setUp(self):
        self.school = School.objects.create(name="Publish Academy")
        self.admin = User.objects.create_user(
            username="pub_admin", email="p2@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.cls = SchoolClass.objects.create(name="Grade 8", school=self.school)
        self.exam = Exam.objects.create(school=self.school, name="Opener", year=2026)

    def test_publish_results_with_class_and_exam_returns_200(self):
        url = (reverse("admin_publish_results")
               + f"?class={self.cls.id}&exam={self.exam.id}")
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)


class PublishResultsStreamTests(TestCase):
    """Regression: publishing a whole stream crashed with
    IntegrityError - NOT NULL constraint failed:
    results_resultpublication.school_class_id because the view passed
    school_class=None for stream targets. ResultPublication.school_class
    is NOT NULL, so a stream publish fans out into one publication per
    class in the stream."""

    def setUp(self):
        from .models import ResultApproval, ResultNotification, ResultPublication
        self.ResultApproval = ResultApproval
        self.ResultNotification = ResultNotification
        self.ResultPublication = ResultPublication
        self.school = School.objects.create(name="Stream Academy")
        self.admin = User.objects.create_user(
            username="stream_admin", email="s3@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.stream = Stream.objects.create(school=self.school, name="Red")
        self.cls_a = SchoolClass.objects.create(name="8A", school=self.school, stream=self.stream)
        self.cls_b = SchoolClass.objects.create(name="8B", school=self.school, stream=self.stream)
        self.exam = Exam.objects.create(school=self.school, name="Opener", year=2026)
        self.subj = Subject.objects.create(school=self.school, name="MAT")
        for klass in (self.cls_a, self.cls_b):
            s = Student.objects.create(
                school=self.school, student_id=f"S-{klass.name}",
                name=f"Learner {klass.name}", student_class=klass)
            r = Result.objects.create(
                student=s, subject=self.subj, exam=self.exam,
                marks=70.0, school=self.school)
            self.ResultApproval.objects.create(
                result=r, submitted_by=self.admin, status="approved",
                approved_by=self.admin)

    def test_stream_publish_creates_one_publication_per_class(self):
        resp = self.client.post(reverse("admin_publish_confirm"), {
            "stream": self.stream.id, "exam": self.exam.id,
        })
        self.assertEqual(resp.status_code, 302)
        pubs = self.ResultPublication.objects.filter(school=self.school)
        self.assertEqual(pubs.count(), 2)
        self.assertEqual(
            set(pubs.values_list("school_class_id", flat=True)),
            {self.cls_a.id, self.cls_b.id})
        self.assertFalse(pubs.filter(school_class__isnull=True).exists())
        # One notification row per student per channel (sms/email/in_app)
        self.assertEqual(self.ResultNotification.objects.count(), 2 * 3)

    def test_stream_publish_blocked_until_all_approved(self):
        self.ResultApproval.objects.filter(
            result__student__student_class=self.cls_b).delete()
        resp = self.client.post(reverse("admin_publish_confirm"), {
            "stream": self.stream.id, "exam": self.exam.id,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(
            self.ResultPublication.objects.filter(school=self.school).exists())


class LockedModuleKeyCoverageTests(TestCase):
    """Every module key the sidebar can link to must resolve to the
    Access-Denied experience — never a 404 'Unknown module'."""

    def setUp(self):
        self.school = School.objects.create(name="Key Cover Academy")
        self.admin = User.objects.create_user(
            username="kc_admin", email="kc@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def test_every_sidebar_module_key_resolves(self):
        # Keys actually used by the school-admin sidebar templates.
        for key in ("accommodation", "alumni", "communication", "discipline",
                    "erp", "health", "library", "sports", "transport"):
            resp = self.client.get(reverse("module_locked", args=[key]))
            self.assertEqual(resp.status_code, 200, f"{key} -> {resp.status_code}")
            body = resp.content.decode()
            self.assertIn("Access Denied", body, key)
            self.assertNotIn("Unknown module", body, key)

    def test_unknown_key_gets_generic_access_denied_card(self):
        resp = self.client.get(reverse("module_locked", args=["something_new"]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Access Denied", body)
        self.assertNotIn("Unknown module", body)


class LockedMainButtonsTests(TestCase):
    """The main dashboard action buttons stay visible when the CEO denies
    their module; clicking opens the Access-Denied popup instead."""

    def setUp(self):
        self.school = School.objects.create(name="Main Buttons Academy")
        self.admin = User.objects.create_user(
            username="mb_admin", email="mb@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def test_denied_modules_render_locked_buttons(self):
        from results.models import SchoolFeatureAccess
        acc, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        acc.analytics = False
        acc.teachers = False
        acc.attendance = False
        acc.elections = False
        acc.approvals = False
        acc.save()
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        for key, cls in (("analytics", "btn-indigo"), ("teachers", "btn-red"),
                         ("attendance", "btn-purple"), ("elections", "btn-blue"),
                         ("approvals", "btn-blue")):
            needle = f'href="/upgrade/{key}/" class="dashboard-button {cls} locked-link"'
            self.assertIn(needle, body, key)
        # Results still enabled -> normal links, not locked
        self.assertIn('class="dashboard-button btn-teal">Exam Results</a>', body)

    def test_every_main_button_module_key_has_popup(self):
        for key in ("analytics", "results", "teachers", "attendance",
                    "elections", "approvals"):
            resp = self.client.get(reverse("module_locked", args=[key]))
            self.assertEqual(resp.status_code, 200, key)
            self.assertIn("Access Denied", resp.content.decode(), key)


class TuitionPhase1PagesTests(TestCase):
    """Phase 1 tuition pages must render for tuition staff (template regression)."""

    def setUp(self):
        self.school = School.objects.create(name="Test Academy")
        self.user = User.objects.create_superuser(username="tuition_p1", email="p1@s.test", password="x")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

    def test_phase1_pages_render(self):
        for name in ["tuition_parent_admin", "tuition_student_admin",
                     "tuition_notifications_log", "tuition_import"]:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, f"{name} -> {resp.status_code}")

    def test_parent_and_student_portals_reject_wrong_roles(self):
        # Parent portal is parent-only; student portal is student-only.
        resp = self.client.get(reverse("tuition_parent_portal"))
        self.assertEqual(resp.status_code, 404)
        resp = self.client.get(reverse("tuition_student_portal"))
        self.assertEqual(resp.status_code, 404)


class ApprovalRowActionTests(TestCase):
    """Exam Approval table: every entry gets working Edit and Delete actions,
    and the Boardroom & Meetings sidebar entries show 'Coming soon' instead
    of navigating (Control Tower + school admin dashboard)."""

    def setUp(self):
        from .models import ResultApproval
        self.ResultApproval = ResultApproval

        self.school = School.objects.create(name="Row Actions Academy")
        self.other_school = School.objects.create(name="Neighbour Academy")
        self.admin = User.objects.create_user(
            username="row_actions_admin", email="ra@a.test",
            password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.ceo = User.objects.create_superuser(
            username="row_actions_ceo", email="re@a.test", password="x")

        self.stream = Stream.objects.create(school=self.school, name="Blue")
        self.cls = SchoolClass.objects.create(
            name="8A", school=self.school, stream=self.stream)
        self.exam = Exam.objects.create(
            school=self.school, name="Opener", year=2026)
        self.subj = Subject.objects.create(school=self.school, name="MAT")
        self.student = Student.objects.create(
            school=self.school, student_id="S-41", name="Amina Otieno",
            student_class=self.cls)
        self.result = Result.objects.create(
            student=self.student, subject=self.subj, exam=self.exam,
            marks=68.0, school=self.school)
        self.approval = self.ResultApproval.objects.create(
            result=self.result, submitted_by=self.admin,
            status="approved", approved_by=self.admin)

    def _other_school_approval(self):
        o_stream = Stream.objects.create(school=self.other_school, name="Green")
        o_cls = SchoolClass.objects.create(
            name="7B", school=self.other_school, stream=o_stream)
        o_exam = Exam.objects.create(
            school=self.other_school, name="Opener", year=2026)
        o_subj = Subject.objects.create(school=self.other_school, name="MAT")
        o_student = Student.objects.create(
            school=self.other_school, student_id="N-1",
            name="Other Learner", student_class=o_cls)
        o_result = Result.objects.create(
            student=o_student, subject=o_subj, exam=o_exam,
            marks=55.0, school=self.other_school)
        return self.ResultApproval.objects.create(
            result=o_result, submitted_by=self.admin, status="pending")

    def test_row_renders_edit_and_delete_buttons(self):
        resp = self.client.get(reverse("approval_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn(reverse("edit_approval", args=[self.approval.pk]), body)
        self.assertIn(reverse("delete_approval", args=[self.approval.pk]), body)
        self.assertIn("✏️ Edit", body)
        self.assertIn("🗑 Delete", body)

    def test_edit_updates_marks_date_and_remarks(self):
        resp = self.client.post(
            reverse("edit_approval", args=[self.approval.pk]),
            {"marks": "81.5", "exam_date": "2026-03-04",
             "remarks": "Recount applied", "filter_qs": ""})
        self.assertEqual(resp.status_code, 302)
        self.result.refresh_from_db()
        self.approval.refresh_from_db()
        self.assertEqual(self.result.marks, 81.5)
        self.assertEqual(self.result.exam_date, date(2026, 3, 4))
        self.assertEqual(self.approval.remarks, "Recount applied")

    def test_edit_clears_remarks_and_rejects_bad_marks(self):
        resp = self.client.post(
            reverse("edit_approval", args=[self.approval.pk]),
            {"marks": "90", "exam_date": "",
             "remarks": "", "filter_qs": ""})
        self.assertEqual(resp.status_code, 302)
        self.result.refresh_from_db()
        self.approval.refresh_from_db()
        self.assertIsNone(self.result.exam_date)
        self.assertIsNone(self.approval.remarks)

        for bad in ("", "abc", "150", "-5"):
            self.client.post(
                reverse("edit_approval", args=[self.approval.pk]),
                {"marks": bad, "exam_date": "", "remarks": "x",
                 "filter_qs": ""})
            self.result.refresh_from_db()
            self.assertEqual(self.result.marks, 90.0,
                             f"invalid marks {bad!r} must not be saved")

    def test_delete_removes_row_and_its_result(self):
        resp = self.client.post(
            reverse("delete_approval", args=[self.approval.pk]),
            {"filter_qs": ""})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(
            self.ResultApproval.objects.filter(pk=self.approval.pk).exists())
        self.assertFalse(Result.objects.filter(pk=self.result.pk).exists())

    def test_edit_and_delete_are_scoped_to_own_school(self):
        other = self._other_school_approval()
        for name in ("edit_approval", "delete_approval"):
            resp = self.client.post(
                reverse(name, args=[other.pk]),
                {"marks": "99", "exam_date": "", "remarks": "",
                 "filter_qs": ""})
            self.assertEqual(resp.status_code, 404, name)
        self.assertTrue(
            self.ResultApproval.objects.filter(pk=other.pk).exists())
        self.assertEqual(other.result.marks, 55.0)

    def test_school_admin_sidebar_boardroom_is_coming_soon(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("comingSoon('Boardroom &amp; Meetings')", body)
        self.assertIn("cs-mini", body)
        self.assertNotIn(
            f'href="{reverse("module_boardroom:meetings")}"', body)

    def test_control_tower_sidebars_boardroom_is_coming_soon(self):
        self.client.force_login(self.ceo)
        for name in ("ceo_dashboard", "activity_log", "add_user"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, f"{name} -> {resp.status_code}")
            body = resp.content.decode()
            self.assertIn("comingSoon('Boardroom &amp; Meetings')", body, name)
            self.assertNotIn(
                f'href="{reverse("module_boardroom:meetings")}"', body, name)


class SchoolDataPrivacyTests(TestCase):
    """School staff must never receive another school's pupils, exams or
    attendance, even when they guess a record id or query parameter."""

    def setUp(self):
        self.school = School.objects.create(name="Privacy Primary")
        self.other = School.objects.create(name="Other Secondary")
        self.user = User.objects.create_user(
            username="privacy_admin", email="p@s.test", password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

        self.own_student = Student.objects.create(
            school=self.school, name="Own Learner", student_id="PRIV-001")
        self.foreign_student = Student.objects.create(
            school=self.other, name="Foreign Learner", student_id="PRIV-999")
        Attendance.objects.create(
            student=self.own_student, date=date.today(), status="Present")
        Attendance.objects.create(
            student=self.foreign_student, date=date.today(), status="Absent")

    def test_weekly_overview_only_renders_own_school_students(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        captured = {}

        class _Template:
            def render(self, context):
                captured.update(context)
                return "<html></html>"

        today = date.today().isoformat()
        with patch("results.views.get_template", return_value=_Template()), \
                patch("results.views.pisa.CreatePDF",
                      return_value=SimpleNamespace(err=False)):
            resp = self.client.get(
                reverse("download_weekly_overview"),
                {"start_date": today, "end_date": today})

        self.assertEqual(resp.status_code, 200)
        names = [student.name for student in captured["students"]]
        self.assertIn("Own Learner", names)
        self.assertNotIn("Foreign Learner", names)
        self.assertEqual(len(captured["attendance_lookup"]), 1)

    def test_export_selector_only_lists_own_school_exams(self):
        Exam.objects.create(name="Own Mock", year=2026, school=self.school)
        Exam.objects.create(name="Foreign Mock", year=2026, school=self.other)
        resp = self.client.get(reverse("export_selection_page"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Own Mock")
        self.assertNotContains(resp, "Foreign Mock")

    def test_foreign_receipts_and_statements_are_not_found(self):
        from decimal import Decimal
        from .views import Fee

        foreign_fee = Fee.objects.create(
            school=self.other, student=self.foreign_student,
            amount=Decimal("1000.00"))
        for name in ("generate_receipt", "generate_receipt_pdf"):
            resp = self.client.get(reverse(name, args=[foreign_fee.pk]))
            self.assertEqual(resp.status_code, 404, name)
        resp = self.client.get(
            reverse("student_statement", args=[self.foreign_student.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_staff_attendance_report_is_school_scoped(self):
        self.user.first_name = "Own"
        self.user.last_name = "Teacher"
        self.user.is_staff = True
        self.user.save()
        foreign = User.objects.create_user(
            username="foreign_teacher", email="f@other.test", password="x",
            role="teacher", first_name="Foreign", last_name="Teacher")
        foreign.school = self.other
        foreign.save()
        TeacherAttendance.objects.create(teacher=self.user, status="Present")
        TeacherAttendance.objects.create(teacher=foreign, status="Present")

        resp = self.client.get(reverse("admin_attendance_report"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Own Teacher")
        self.assertNotContains(resp, "Foreign Teacher")
