"""Tests for the rebuilt analytics dashboard + branded section/board-pack PDFs.

Covers: tab rendering, KPI hero, per-section export, school isolation
(HTML), the feature gate (grading context must survive it), permission
denial, the learner drill-down, insights presence, and a query-budget
guard that fails if aggregation ever degrades into per-learner N+1 work.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .grading_tests import GradingTestBase
from .models import (
    Attendance,
    DisciplineRecord,
    Exam,
    Fee,
    Invoice,
    Result,
    SchoolClass,
    SchoolFeatureAccess,
    Student,
    Subject,
    TeacherAttendance,
    Term,
    User,
)


class AnalyticsV2Base(GradingTestBase):
    """School A fixtures: two exams, two classes, fees, attendance,
    discipline — plus a rival school for isolation checks."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        for sch in (cls.school, cls.other_school):
            f, _ = SchoolFeatureAccess.objects.get_or_create(school=sch)
            f.analytics = True
            f.save()

        cls.klass2 = SchoolClass.objects.create(name="Grade 5", school=cls.school)
        cls.b_student = Student.objects.create(
            name="Alice Otieno", school=cls.school, student_class=cls.klass2,
            student_id="STU/G/0002", gender="Female",
        )
        cls.subject2 = Subject.objects.create(name="English", school=cls.school)
        cls.exam2 = Exam.objects.create(
            name="Midterm", school=cls.school, term=cls.term,
            year=2026, max_score=100,
        )

        # Opener exam results.
        Result.objects.create(student=cls.student, subject=cls.subject,
                              exam=cls.exam, marks=82, school=cls.school)
        Result.objects.create(student=cls.student, subject=cls.subject2,
                              exam=cls.exam, marks=76, school=cls.school)
        Result.objects.create(student=cls.b_student, subject=cls.subject,
                              exam=cls.exam, marks=64, school=cls.school)
        Result.objects.create(student=cls.b_student, subject=cls.subject2,
                              exam=cls.exam, marks=58, school=cls.school)
        # Midterm (latest): Test Kid improves, Alice drops → movers both ways.
        Result.objects.create(student=cls.student, subject=cls.subject,
                              exam=cls.exam2, marks=90, school=cls.school)
        Result.objects.create(student=cls.student, subject=cls.subject2,
                              exam=cls.exam2, marks=88, school=cls.school)
        Result.objects.create(student=cls.b_student, subject=cls.subject,
                              exam=cls.exam2, marks=45, school=cls.school)
        Result.objects.create(student=cls.b_student, subject=cls.subject2,
                              exam=cls.exam2, marks=52, school=cls.school)

        # Rival school fixtures (must never appear in school-A pages).
        cls.klass_b = SchoolClass.objects.create(
            name="Grade 9B", school=cls.other_school)
        cls.subject_b = Subject.objects.create(
            name="Physics", school=cls.other_school)
        cls.term_b = Term.objects.create(name="Term 1", school=cls.other_school)
        cls.exam_b = Exam.objects.create(
            name="Rival Opener", school=cls.other_school, term=cls.term_b,
            year=2026, max_score=100,
        )
        cls.student_b = Student.objects.create(
            name="Zed Phantom", school=cls.other_school,
            student_class=cls.klass_b, student_id="RIV/9/0001",
            gender="Male",
        )
        Result.objects.create(student=cls.student_b, subject=cls.subject_b,
                              exam=cls.exam_b, marks=99,
                              school=cls.other_school)

        # Attendance: Test Kid 10/10 present; Alice 4/8 → chronic flag.
        today = timezone.localdate()
        for i in range(10):
            Attendance.objects.create(
                student=cls.student, date=today - timedelta(days=i),
                status="Present")
        for i in range(8):
            Attendance.objects.create(
                student=cls.b_student, date=today - timedelta(days=i),
                status="Present" if i % 2 else "Absent")

        # Fees: one invoice + one M-Pesa payment.
        cls.invoice = Invoice.objects.create(
            school=cls.school, student=cls.student, term="Term 1",
            invoice_number="INV-AN-0001", tuition=Decimal("10000.00"),
            grand_total=Decimal("10000.00"),
        )
        Fee.objects.create(
            school=cls.school, student=cls.student, invoice=cls.invoice,
            amount=Decimal("4000.00"), payment_method="M-Pesa",
            category="Fee", term="Term 1", date_paid=timezone.now(),
        )

        # Discipline: two cases for Alice (repeat-case section).
        DisciplineRecord.objects.create(
            school=cls.school, student=cls.b_student,
            incident_date=today - timedelta(days=5),
            offence="Late coming", severity="Minor", status="Open",
            action_taken="Warning",
        )
        DisciplineRecord.objects.create(
            school=cls.school, student=cls.b_student,
            incident_date=today - timedelta(days=40),
            offence="Late coming", severity="Minor", status="Closed",
            action_taken="Warning", parent_contacted=True,
        )

        # Staff attendance (date is auto_now_add → lands inside 30d window).
        cls.staff_user = User.objects.create_user(
            username="analytics_teacher", password="x", role="teacher")
        cls.staff_user.school = cls.school
        cls.staff_user.save()
        TeacherAttendance.objects.create(teacher=cls.staff_user,
                                         status="Present")

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def _sections(self, resp):
        return {s["key"]: s for s in resp.context["sections"]}


class AnalyticsDashboardTests(AnalyticsV2Base):

    def test_all_tabs_render_with_kpis(self):
        for tab in ("academics", "learners", "attendance", "finance",
                    "discipline", "operations", "health"):
            resp = self.client.get(reverse("analytics_dashboard"),
                                   {"tab": tab})
            self.assertEqual(resp.status_code, 200, tab)
            body = resp.content.decode()
            self.assertIn("Mean Score", body, tab)
            self.assertIn("ana-tab active", body, tab)
            self.assertIn('name="term"', body, tab)
        # Finance tab actually carries its sections.
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "finance"})
        body = resp.content.decode()
        self.assertIn("Fee Collection", body)
        self.assertIn("Receivables Ageing", body)
        # Discipline + operations + health sections are present too.
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "operations"})
        self.assertIn("Library Circulation", resp.content.decode())
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "health"})
        self.assertIn("School Health Score", resp.content.decode())

    def test_grade_distribution_and_legend_context(self):
        resp = self.client.get(reverse("analytics_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("grading_legend", resp.context)
        self.assertIn("grading_rules", resp.context)
        sections = self._sections(resp)
        self.assertIn("grade_distribution", sections)
        self.assertTrue(sections["grade_distribution"]["rows"])

    def test_class_league_carries_insights(self):
        resp = self.client.get(reverse("analytics_dashboard"))
        sections = self._sections(resp)
        self.assertIn("class_league", sections)
        self.assertTrue(sections["class_league"]["insights"],
                        "decision sections must explain themselves")

    def test_earners_tab_student_breakdown(self):
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "learners",
                                "student": self.student.pk})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Subject Progress", body)
        self.assertIn("Test Kid", body)
        self.assertIn("Learner Attendance", body)

    def test_feature_off_shows_gate_but_keeps_grading_context(self):
        f = SchoolFeatureAccess.objects.get(school=self.school)
        f.analytics = False
        f.save()
        resp = self.client.get(reverse("analytics_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Analytics module is switched off", body)
        self.assertNotIn("Class League Table", body)
        # Grading contract (results.grading_tests) survives the gate.
        self.assertIn("grading_legend", resp.context)
        self.assertIn("grading_rules", resp.context)
        self.assertIn("trend", resp.context)

    def test_permission_denied_without_results_grant(self):
        teacher = User.objects.create_user(
            username="ana_denied", password="x", role="teacher")
        teacher.school = self.school
        teacher.save()
        self.client.force_login(teacher)
        for url in (reverse("analytics_dashboard"),
                    reverse("analytics_pdf")):
            resp = self.client.get(url)
            self.assertIn(resp.status_code, (302, 403), url)


class AnalyticsSchoolIsolationTests(AnalyticsV2Base):

    def test_html_scoped_to_own_school(self):
        self.client.force_login(self.other_admin)
        resp = self.client.get(reverse("analytics_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Zed Phantom", body)
        self.assertNotIn("Test Kid", body)
        self.assertNotIn("Alice Otieno", body)
        self.assertNotIn("Grading Academy", body)
        self.assertNotIn("Grade 4", body)

    def test_crafted_class_id_cannot_widen_scope(self):
        # School A's class id requested by school B's admin → empty, not A's data.
        self.client.force_login(self.other_admin)
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"class": self.klass.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("Test Kid", resp.content.decode())


class AnalyticsPdfTests(AnalyticsV2Base):

    def test_section_export_is_branded_pdf(self):
        resp = self.client.get(reverse("analytics_pdf"),
                               {"section": "class_league"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("class_league.pdf", resp["Content-Disposition"])
        self.assertIn("inline", resp["Content-Disposition"])
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_board_pack_pdf(self):
        resp = self.client.get(reverse("analytics_pdf"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("analytics_board_pack.pdf", resp["Content-Disposition"])
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_unknown_section_404(self):
        resp = self.client.get(reverse("analytics_pdf"),
                               {"section": "does_not_exist"})
        self.assertEqual(resp.status_code, 404)

    def test_pdf_denied_for_other_school_admins_missing_feature_is_graceful(self):
        f = SchoolFeatureAccess.objects.get(school=self.school)
        f.analytics = False
        f.save()
        resp = self.client.get(reverse("analytics_pdf"),
                               {"section": "class_league"})
        # Renders the disabled note as a PDF rather than crashing.
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"%PDF"))


class AnalyticsPerformanceTests(AnalyticsV2Base):

    def test_query_budget_does_not_scale_with_learners(self):
        url = reverse("analytics_dashboard")
        with CaptureQueriesContext(connection) as first:
            resp = self.client.get(url, {"tab": "academics"})
        self.assertEqual(resp.status_code, 200)
        n_first = len(first.captured_queries)

        # Grow the cohort 3× — aggregate budgets must not move.
        klass3 = SchoolClass.objects.create(name="Grade 6", school=self.school)
        for i in range(4):
            st = Student.objects.create(
                name=f"Load Student {i}", school=self.school,
                student_class=klass3, student_id=f"STU/L/{i:04d}",
                gender="Male" if i % 2 else "Female")
            Result.objects.create(student=st, subject=self.subject,
                                  exam=self.exam, marks=50 + i,
                                  school=self.school)
            Result.objects.create(student=st, subject=self.subject,
                                  exam=self.exam2, marks=55 + i,
                                  school=self.school)
        with CaptureQueriesContext(connection) as second:
            resp = self.client.get(url, {"tab": "academics"})
        self.assertEqual(resp.status_code, 200)
        n_second = len(second.captured_queries)

        self.assertLessEqual(abs(n_second - n_first), 2,
                             f"query count moved {n_first} → {n_second} when "
                             "learners were added — aggregation regressed")
        # Generous absolute ceiling for the whole page (aggregates + chrome).
        self.assertLessEqual(n_second, 60,
                             f"academics tab used {n_second} queries")
