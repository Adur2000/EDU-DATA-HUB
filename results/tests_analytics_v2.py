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

    def test_single_card_pdf_does_not_render_chart_images(self):
        """Report PDFs carry tables and insights only, never chart images."""
        from unittest.mock import patch

        with patch("results.analytics._chart_data_uri", return_value="") as chart:
            resp = self.client.get(reverse("analytics_pdf"),
                                   {"section": "exam_trend"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(chart.call_count, 0,
                         "report PDFs must not render chart images")

    def test_pdf_denied_for_other_school_admins_missing_feature_is_graceful(self):
        f = SchoolFeatureAccess.objects.get(school=self.school)
        f.analytics = False
        f.save()
        resp = self.client.get(reverse("analytics_pdf"),
                               {"section": "class_league"})
        # Renders the disabled note as a PDF rather than crashing.
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"%PDF"))


class AnalyticsChartTypeTests(AnalyticsV2Base):
    """Exports keep the card's own chart type instead of defaulting to bars."""

    def test_each_chart_type_uses_its_own_renderer(self):
        from unittest.mock import patch

        from results import analytics

        cases = {
            "bar": "_axis_chart",
            "line": "_axis_chart",
            "doughnut": "_pie_chart",
            "pie": "_pie_chart",
            "scatter": "_scatter_chart",
        }
        for kind, expected in cases.items():
            data = ([{"x": 1, "y": 2}] if kind == "scatter" else [1, 2])
            section = {"chart": {"type": kind, "labels": ["A", "B"],
                                 "datasets": [{"label": "n", "data": data}]}}
            with patch.object(analytics, "_axis_chart", return_value=b"axis") as axis, \
                 patch.object(analytics, "_pie_chart", return_value=b"pie") as pie, \
                 patch.object(analytics, "_scatter_chart", return_value=b"scatter") as scatter:
                rendered = analytics._chart_png(section)
            self.assertIsNotNone(rendered, kind)
            renderers = {"_axis_chart": axis, "_pie_chart": pie,
                         "_scatter_chart": scatter}
            self.assertEqual(renderers[expected].called, True, kind)

    def test_a_doughnut_card_is_not_drawn_as_bars(self):
        import io

        from PIL import Image

        from results.analytics import _chart_png

        png = _chart_png({"title": "Fee Collection", "chart": {
            "type": "doughnut", "labels": ["Collected", "Outstanding"],
            "datasets": [{"label": "Fees", "data": [75, 25],
                          "colors": ["#10b981", "#ef4444"]}]}})
        self.assertTrue(png.startswith(b"\x89PNG"))
        image = Image.open(io.BytesIO(png)).convert("RGB")
        # The ring's centre is the white hole; a bar chart never has one.
        self.assertEqual(image.getpixel((58 + 105, 50 + 105)), (255, 255, 255))

    def test_table_reports_follow_their_shape_not_a_default_bar(self):
        from results.analytics import _table_series

        dated = _table_series({"headers": ["Date", "Amount"],
                               "rows": [["2026-01-01", "10"],
                                        ["2026-01-02", "20"]]})
        self.assertEqual(dated[1][0]["kind"], "line")

        categorical = _table_series({"headers": ["Class", "Amount"],
                                     "rows": [["F1", "10"], ["F2", "20"]]})
        self.assertEqual(categorical[1][0]["kind"], "bar")


class AnalyticsPermissionTests(AnalyticsV2Base):
    """School-wide analytics (fees, payroll, discipline) needs an explicit grant."""

    def test_teacher_without_the_grant_is_sent_to_access_denied(self):
        from .models import User

        teacher = User.objects.create_user(
            username="analytics_denied", password="x", role="teacher",
            school=self.school,
        )
        self.client.force_login(teacher)
        for url in (reverse("analytics_dashboard"), reverse("analytics_pdf"),
                    reverse("analytics_export_xlsx"), reverse("analytics_export_csv"),
                    reverse("analytics_export_png")):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertIn("/upgrade/", resp["Location"])
                self.assertIn("reason=perm", resp["Location"])

    def test_admin_keeps_the_whole_board(self):
        self.assertEqual(self.client.get(reverse("analytics_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("analytics_export_csv")).status_code, 200)


class AnalyticsExportVisualsTests(AnalyticsV2Base):
    """Report exports keep tables and filters without embedded chart images."""

    def test_png_chart_endpoint_returns_a_chart_and_respects_filters(self):
        import io

        from PIL import Image

        plain = self.client.get(reverse("analytics_export_png"),
                                {"section": "exam_trend"})
        self.assertEqual(plain.status_code, 200)
        self.assertEqual(plain["Content-Type"], "image/png")
        self.assertTrue(plain.content.startswith(b"\x89PNG"))
        self.assertEqual(Image.open(io.BytesIO(plain.content)).size, (880, 320))

        filtered = self.client.get(reverse("analytics_export_png"),
                                   {"section": "exam_trend",
                                    "class": str(self.klass2.pk)})
        self.assertEqual(filtered.status_code, 200)
        self.assertNotEqual(filtered.content, plain.content,
                            "the chart must be redrawn for the filtered scope")

    def test_png_chart_endpoint_404s_for_an_unknown_card(self):
        resp = self.client.get(reverse("analytics_export_png"),
                               {"section": "does_not_exist"})
        self.assertEqual(resp.status_code, 404)

    def test_pdf_has_no_chart_image(self):
        resp = self.client.get(reverse("analytics_pdf"), {"section": "exam_trend"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content.count(b"/Subtype /Image"), 0,
                         "PDF export must not embed a chart image")

    def test_xlsx_has_no_chart_image(self):
        import io
        import zipfile

        resp = self.client.get(reverse("analytics_export_xlsx"),
                               {"section": "exam_trend"})
        self.assertEqual(resp.status_code, 200)
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        self.assertFalse(any(n.startswith("xl/media/image") for n in names),
                         "workbook must not embed a chart image")

    def test_csv_zip_has_no_charts_and_the_filter_line(self):
        import io
        import zipfile

        resp = self.client.get(reverse("analytics_export_csv"),
                               {"class": str(self.klass2.pk)})
        self.assertEqual(resp.status_code, 200)
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        names = zf.namelist()
        self.assertIn("filters.txt", names)
        self.assertFalse(any(n.startswith("charts/") for n in names),
                         "CSV bundle must not ship chart PNGs")
        filters_text = zf.read("filters.txt").decode()
        self.assertIn("Class: Grade 5", filters_text)
        self.assertNotIn("Charts:", filters_text)

    def test_builder_export_links_keep_filters_and_focus_the_card(self):
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "class": str(self.klass2.pk)})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        preview_key = resp.context["preview"]["key"]
        self.assertIn(f"section={preview_key}", body)
        self.assertIn(f"class={self.klass2.pk}", body)
        self.assertIn(reverse("analytics_export_png"), body)
        self.assertIn("Chart image (PNG)", body)


class SchoolAdminAnalyticsDirectExportTests(AnalyticsV2Base):
    """School admin Analytics page shows direct PDF and Excel export buttons."""

    def test_analytics_page_has_direct_pdf_and_excel_links_with_filters(self):
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "finance", "class": str(self.klass2.pk)})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('id="anaPdfTopBtn"', body)
        self.assertIn('id="anaXlsxTopBtn"', body)
        self.assertIn(f'{reverse("analytics_pdf")}?class={self.klass2.pk}', body)
        self.assertIn(f'{reverse("analytics_export_xlsx")}?class={self.klass2.pk}', body)
        pdf = self.client.get(reverse("analytics_pdf"),
                              {"class": str(self.klass2.pk)})
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        xlsx = self.client.get(reverse("analytics_export_xlsx"),
                               {"class": str(self.klass2.pk)})
        self.assertEqual(xlsx.status_code, 200)
        self.assertEqual(
            xlsx["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def test_dashboard_analytics_summary_enables_pdf_and_excel(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Analytics Summary (PDF &amp; Excel)", body)
        self.assertIn(reverse("analytics_export_xlsx"), body)
        self.assertNotIn("PDF-only", body)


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


class AnalyticsPreferencesTests(AnalyticsV2Base):
    """The Modify Analytics tab: hide cards, hide columns, add statistical
    modules — saved per school and honoured by the dashboard and PDF."""

    def _prefs(self):
        return SchoolFeatureAccess.objects.get(school=self.school)

    def _cards(self):
        resp = self.client.get(reverse("analytics_dashboard"), {"tab": "modify"})
        self.assertEqual(resp.status_code, 200)
        return resp, [c for g in resp.context["catalog"] for c in g["cards"]]

    def _form_data(self, cards, keep=()):
        """Every built-in card visible + every column visible, minus `keep`."""
        data = {"show_section": [c["key"] for c in cards
                                 if not c["extra"] and c["key"] not in keep]}
        for c in cards:
            if c["headers"]:
                data[f"col_{c['key']}"] = [str(i) for i in range(len(c["headers"]))]
        return data

    def test_modify_tab_lists_the_catalogue_and_statistical_modules(self):
        resp, cards = self._cards()
        body = resp.content.decode()
        self.assertIn("Custom analytics", body)
        self.assertIn("Class League Table", body)
        self.assertIn("Descriptive Statistics by Subject", body)
        self.assertIn("Statistical", body)
        self.assertIn('name="show_section"', body)
        self.assertIn('name="extra_stat_descriptives"', body)
        keys = {c["key"] for c in cards}
        self.assertIn("class_league", keys)
        self.assertIn("stat_descriptives", keys)
        # The settings tab does not render the normal section grid.
        self.assertNotIn('<div class="ana-grid">', body)

    def test_removing_a_card_hides_it_and_restoring_brings_it_back(self):
        _resp, cards = self._cards()
        resp = self.client.post(reverse("analytics_preferences"),
                                self._form_data(cards, keep=("class_league",)))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._prefs().analytics_hidden_sections,
                         ["class_league"])

        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics"})
        self.assertNotIn("class_league", self._sections(resp))
        self.assertNotIn("Class League Table", resp.content.decode())

        resp = self.client.post(reverse("analytics_preferences"),
                                self._form_data(cards))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._prefs().analytics_hidden_sections, [])
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics"})
        self.assertIn("class_league", self._sections(resp))

    def test_hiding_a_column_drops_it_from_headers_rows_and_pdf(self):
        _resp, cards = self._cards()
        league = next(c for c in cards if c["key"] == "class_league")
        data = self._form_data(cards)
        data["col_class_league"] = [str(i) for i in range(len(league["headers"]))
                                    if i != 1]
        self.client.post(reverse("analytics_preferences"), data)
        self.assertEqual(self._prefs().analytics_hidden_columns,
                         {"class_league": [1]})

        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics"})
        section = self._sections(resp)["class_league"]
        self.assertEqual(len(section["headers"]), len(league["headers"]) - 1)
        self.assertEqual(section["ncols"], len(section["headers"]))
        for row in section["rows"]:
            self.assertEqual(len(row), len(section["headers"]))
        self.assertEqual(
            self.client.get(reverse("analytics_pdf"),
                            {"section": "class_league"}).status_code, 200)

    def test_statistical_modules_are_off_until_enabled(self):
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics"})
        self.assertNotIn("stat_descriptives", self._sections(resp))

        _resp, cards = self._cards()
        data = self._form_data(cards)
        data["extra_stat_descriptives"] = "on"
        data["extra_stat_correlation"] = "on"
        data["extra_stat_outliers"] = "on"
        self.client.post(reverse("analytics_preferences"), data)
        self.assertEqual(self._prefs().analytics_extra_modules, [
            "stat_correlation", "stat_descriptives", "stat_outliers"])

        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics"})
        sections = self._sections(resp)
        for key in ("stat_descriptives", "stat_correlation", "stat_outliers"):
            self.assertIn(key, sections)
        desc = sections["stat_descriptives"]
        self.assertEqual(len(desc["headers"]), len(desc["rows"][0]))
        self.assertTrue(desc["insights"])
        body = resp.content.decode()
        self.assertIn("Descriptive Statistics by Subject", body)
        self.assertIn("Subject Correlation Matrix", body)

    def test_removed_card_is_flagged_in_the_preview(self):
        _resp, cards = self._cards()
        self.client.post(reverse("analytics_preferences"),
                         self._form_data(cards, keep=("class_league",)))
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "preview": "class_league"})
        preview = resp.context["preview"]
        self.assertEqual(preview["key"], "class_league")
        self.assertFalse(preview["included"])
        self.assertIn("Removed from this view", resp.content.decode())

    def test_hidden_column_disappears_from_the_preview(self):
        _resp, cards = self._cards()
        league = next(c for c in cards if c["key"] == "class_league")
        data = self._form_data(cards)
        data["col_class_league"] = [str(i) for i in range(len(league["headers"]))
                                    if i != 1]
        self.client.post(reverse("analytics_preferences"), data)
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "preview": "class_league"})
        preview = resp.context["preview"]
        self.assertEqual([h["i"] for h in preview["headers"]],
                         [i for i in range(len(league["headers"])) if i != 1])
        self.assertNotIn(league["headers"][1],
                         [h["v"] for h in preview["headers"]])

    def test_preferences_are_per_school_and_need_the_results_grant(self):
        _resp, cards = self._cards()
        self.client.post(reverse("analytics_preferences"),
                         self._form_data(cards, keep=("class_league",)))

        self.client.force_login(self.other_admin)
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify"})
        hidden = [c["hidden"] for g in resp.context["catalog"]
                  for c in g["cards"] if c["key"] == "class_league"]
        self.assertEqual(hidden, [False],
                         "another school must not inherit this school's board")

        teacher = User.objects.create_user(
            username="ana_prefs_denied", password="x", role="teacher")
        teacher.school = self.school
        teacher.save()
        self.client.force_login(teacher)
        resp = self.client.post(reverse("analytics_preferences"),
                                {"show_section": ["class_league"]})
        self.assertIn(resp.status_code, (302, 403))
        self.assertEqual(self._prefs().analytics_hidden_sections,
                         ["class_league"])


class AnalyticsBuilderPreviewTests(AnalyticsV2Base):
    """Custom analytics: tab strip visibility and the live report preview."""

    def test_tab_strip_shows_every_section_and_badges_custom_analytics(self):
        resp = self.client.get(reverse("analytics_dashboard"), {"tab": "modify"})
        body = resp.content.decode()
        for label in ("Academics", "Learners", "Attendance", "Finance",
                      "Discipline", "Operations", "Health Score", "Custom analytics"):
            self.assertIn(label, body)
        self.assertIn("ana-tabnew", body)
        self.assertIn("Start from", body)
        self.assertIn("Report preview", body)
        self.assertIn("Saved reports", body)
        # Tabs wrap instead of scrolling out of sight.
        self.assertIn("flex-wrap: wrap", body)

    def test_preview_defaults_to_a_visible_card_and_follows_focus(self):
        resp = self.client.get(reverse("analytics_dashboard"), {"tab": "modify"})
        preview = resp.context["preview"]
        self.assertFalse(preview["empty"])
        self.assertTrue(preview["key"])

        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "preview": "class_league"})
        preview = resp.context["preview"]
        self.assertEqual(preview["key"], "class_league")
        self.assertTrue(preview["headers"])
        self.assertTrue(preview["rows"])
        self.assertTrue(preview["totals"])
        self.assertIn("Class League Table", resp.content.decode())

    def test_preview_endpoint_returns_just_the_focused_card(self):
        resp = self.client.get(reverse("analytics_preview"),
                               {"card": "fin_collection"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["key"], "fin_collection")
        self.assertIn("Fee Collection", data["title"] or "")
        self.assertIn("ana-previewcard", data["html"])
        self.assertNotIn("ana-tabs", data["html"])

    def test_preview_totals_only_add_numeric_columns(self):
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "preview": "fin_aging"})
        preview = resp.context["preview"]
        labels = [t["label"] for t in preview["tiles"]]
        self.assertIn("Balance", labels)
        self.assertNotIn("Share", labels)
        self.assertTrue(any("KES" in cell["v"] for cell in preview["totals"]))

        # Grouping columns and averages are never added up.
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "preview": "class_league"})
        labels = [t["label"] for t in resp.context["preview"]["tiles"]]
        for label in ("Class", "Rank", "Average", "Grade", "Movement"):
            self.assertNotIn(label, labels)

    def test_filter_step_survives_a_term_filter(self):
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "term": self.term.name})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["scope_label"], f"Term: {self.term.name}")

    def test_preview_endpoint_needs_the_results_grant(self):
        teacher = User.objects.create_user(
            username="ana_preview_denied", password="x", role="teacher")
        teacher.school = self.school
        teacher.save()
        self.client.force_login(teacher)
        resp = self.client.get(reverse("analytics_preview"),
                               {"card": "fin_collection"})
        self.assertIn(resp.status_code, (302, 403))


class AnalyticsViewsAndExportsTests(AnalyticsV2Base):
    """Saved board views (My view / custom / shared) and spreadsheet exports."""

    def _cards(self, view=None):
        params = {"tab": "modify"}
        if view is not None:
            params["view"] = str(view.pk)
        resp = self.client.get(reverse("analytics_dashboard"), params)
        self.assertEqual(resp.status_code, 200)
        return [c for g in resp.context["catalog"] for c in g["cards"]]

    def _form_data(self, cards, keep=()):
        data = {"show_section": [c["key"] for c in cards
                                 if not c["extra"] and c["key"] not in keep]}
        for c in cards:
            if c["headers"]:
                data[f"col_{c['key']}"] = [str(i) for i in range(len(c["headers"]))]
        return data

    def test_view_controls_and_new_statistics_are_visible(self):
        resp = self.client.get(reverse("analytics_dashboard"), {"tab": "modify"})
        body = resp.content.decode()
        self.assertIn("Cards in this view", body)
        self.assertIn("Statistical modules", body)
        self.assertIn("Board summary", body)
        self.assertIn("New view", body)
        self.assertIn("Pass-Rate Confidence Intervals", body)
        self.assertIn("Effect Size Between Classes", body)
        self.assertIn("Subject Difficulty Index", body)
        self.assertIn('name="extra_stat_pass_ci"', body)
        self.assertIn('name="extra_stat_effect"', body)
        self.assertIn('name="extra_stat_difficulty"', body)

    def test_create_save_and_share_a_view(self):
        from .models import AnalyticsView

        resp = self.client.post(reverse("analytics_view_create"),
                                {"name": "Board pack", "source": "school"})
        self.assertEqual(resp.status_code, 302)
        view = AnalyticsView.objects.get(school=self.school, name="Board pack")
        self.assertEqual(view.owner, self.admin)
        self.assertFalse(view.is_shared)

        cards = self._cards(view)
        data = self._form_data(cards, keep=("class_league",))
        data.update({"view": str(view.pk), "extra_stat_effect": "on"})
        resp = self.client.post(reverse("analytics_preferences"), data)
        self.assertEqual(resp.status_code, 302)

        view.refresh_from_db()
        self.assertIn("class_league", view.config["hidden_sections"])
        self.assertIn("stat_effect", view.config["extra_modules"])
        feature = SchoolFeatureAccess.objects.get(school=self.school)
        self.assertEqual(feature.analytics_hidden_sections, [],
                         "a custom view must not overwrite the school default")

        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics", "view": str(view.pk)})
        self.assertNotIn("class_league", self._sections(resp))
        self.assertIn("stat_effect", self._sections(resp))

        # A private view is invisible to a colleague until it is shared.
        peer = User.objects.create_user(
            username="peer_admin", password="x", role="admin")
        peer.school = self.school
        peer.save()
        self.client.force_login(peer)
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "view": str(view.pk)})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(str(view.pk), [v["id"] for v in resp.context["views"]])

        self.client.force_login(self.admin)
        self.client.post(reverse("analytics_view_share"), {"view": str(view.pk)})
        view.refresh_from_db()
        self.assertTrue(view.is_shared)
        self.client.force_login(peer)
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "modify", "view": str(view.pk)})
        self.assertIn(str(view.pk), [v["id"] for v in resp.context["views"]
                                     if v["shared"]])
        self.assertEqual(resp.context["view_name"], "Board pack")

    def test_my_view_is_private_and_does_not_touch_school_default(self):
        cards = self._cards()
        data = self._form_data(cards, keep=("movers",))
        data.update({"view": "my", "extra_stat_descriptives": "on"})
        resp = self.client.post(reverse("analytics_preferences"), data)
        self.assertEqual(resp.status_code, 302)

        from .models import AnalyticsView
        mine = AnalyticsView.objects.get(
            school=self.school, owner=self.admin, name="My view")
        self.assertIn("movers", mine.config["hidden_sections"])
        feature = SchoolFeatureAccess.objects.get(school=self.school)
        self.assertEqual(feature.analytics_hidden_sections, [])

        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics", "view": "my"})
        self.assertNotIn("movers", self._sections(resp))
        self.assertIn("stat_descriptives", self._sections(resp))

        # Once saved, the personal board is the default (no ?view= needed).
        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics"})
        self.assertNotIn("movers", self._sections(resp))
        self.assertIn("stat_descriptives", self._sections(resp))

    def test_xlsx_and_csv_exports_follow_the_selected_view(self):
        from io import BytesIO
        import zipfile
        from openpyxl import load_workbook
        from .models import AnalyticsView

        self.client.post(reverse("analytics_view_create"),
                         {"name": "No league", "source": "school"})
        view = AnalyticsView.objects.get(school=self.school, name="No league")
        cards = self._cards(view)
        data = self._form_data(cards, keep=("class_league",))
        data["view"] = str(view.pk)
        self.client.post(reverse("analytics_preferences"), data)

        resp = self.client.get(reverse("analytics_export_xlsx"),
                               {"view": str(view.pk)})
        self.assertEqual(resp.status_code, 200)
        wb = load_workbook(BytesIO(resp.content))
        self.assertIn("Summary", wb.sheetnames)
        self.assertNotIn("Class League Table", wb.sheetnames)
        self.assertIn("Grade Distribution", wb.sheetnames)

        resp = self.client.get(reverse("analytics_export_csv"),
                               {"view": str(view.pk)})
        self.assertEqual(resp.status_code, 200)
        zf = zipfile.ZipFile(BytesIO(resp.content))
        names = zf.namelist()
        self.assertIn("summary.csv", names)
        self.assertFalse(any("class_league" in n for n in names))
        self.assertTrue(any("grade_distribution" in n for n in names))

    def test_new_statistical_modules_render_when_enabled(self):
        cards = self._cards()
        data = self._form_data(cards)
        for key in ("stat_pass_ci", "stat_effect", "stat_difficulty"):
            data[f"extra_{key}"] = "on"
        self.client.post(reverse("analytics_preferences"), data)

        resp = self.client.get(reverse("analytics_dashboard"),
                               {"tab": "academics"})
        sections = self._sections(resp)
        for key in ("stat_pass_ci", "stat_effect", "stat_difficulty"):
            self.assertIn(key, sections)
        self.assertEqual(len(sections["stat_difficulty"]["headers"]), 7,
                         "statistical tables must keep all their columns")
        body = resp.content.decode()
        self.assertIn("Pass-Rate Confidence Intervals", body)
        self.assertIn("Subject Difficulty Index", body)

    def test_board_pack_pdf_survives_a_view_with_every_card_removed(self):
        # Empty show_section hides every built-in card; the pack must still
        # render (grading legend only) instead of crashing on groups[0].
        self.client.post(reverse("analytics_preferences"),
                         {"view": "my", "show_section": []})
        resp = self.client.get(reverse("analytics_pdf"), {"view": "my"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"%PDF"))
