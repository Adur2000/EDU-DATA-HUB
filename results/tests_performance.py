"""Performance regression tests for the hottest EduData Hub pages.

Each test loads representative data (40 students, 30 sessions, 300 attendance
rows, 60 payments, 10 assessments) and asserts that a full page render stays
within a sane SQL query budget — the guard that keeps per-row N+1 loops
(e.g. ``{{ session.fee_structures.count }}`` inside a table) from creeping
back in. Latency is printed but not asserted (CI machines vary).
"""
import time

from datetime import time as clock_time, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import (
    AuditLog, Expense, Fee, FeeItem, FeeStructure, Invoice, SchoolClass,
    StaffDepartment, StaffRecord, Stream, Student, Subject, Teacher,
    TeacherPermission, TimeSlot, Timetable, TuitionAttendanceRecord,
    TuitionRoomAssessment, TuitionRoomPayment, TuitionRoomSession,
    TuitionRoomStudent,
)
from .tests_tuition_security import TuitionBase

TODAY = timezone.localdate()

# (label, url name) → max SQL queries for one full GET.
BUDGETS = {
    "tuition_dashboard": 40,
    "tuition_students": 35,
    "tuition_finance": 35,
    "tuition_analytics": 45,
    "tuition_attendance": 30,
    "tuition_assessment": 35,
    "tuition_admin_room": 30,
    # The dashboard's analytics, selectors, permission summary and header
    # subscription are cached per tenant for 60 s. The 25-query target was
    # met before the compact staff-permission summary was added; that summary
    # and the permission lookup behind it cost four single-row reads (the
    # login user's profile, teacher row, staff row and feature access). 29 is
    # the measured warm count with no per-row loop, so the guard sits at 30.
    "school_admin_dashboard": 30,
    "hr_dashboard": 45,
    "payroll_runs": 25,
    "payroll_reports": 25,
}


class AssetBudgetTests(TuitionBase):
    """A 205 KB chart library must not ride along on pages that draw none."""

    def test_chartjs_is_only_loaded_where_a_chart_is_drawn(self):
        self.client.force_login(self.admin_a)
        for name in ("tuition_dashboard", "tuition_assessment",
                     "tuition_students", "tuition_finance"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertNotIn("chart.umd", html, f"{name} loads Chart.js")
        analytics = self.client.get(reverse("tuition_analytics")).content.decode()
        self.assertIn("chart.umd", analytics)

    def test_dashboard_chart_library_does_not_block_parsing(self):
        """The 205 KB chart bundle must load deferred on the school dashboard.

        It sits in the middle of a 300 KB document; loaded synchronously the
        browser stops parsing the rest of the page until the library has
        downloaded, which measured ~1.3 s of blocked first render on a slow
        (400 kbps / 400 ms) connection.
        """
        import re
        self.client.force_login(self.admin_a)
        html = self.client.get(reverse("school_admin_dashboard")).content.decode()
        tag = re.search(r'<script[^>]*chart\.umd[^>]*>', html)
        self.assertIsNotNone(tag, "dashboard does not load the chart library")
        self.assertIn("defer", tag.group(0),
                      "chart library loads synchronously and blocks page parsing")


class AuditFeedIndexTests(TuitionBase):
    """The dashboard activity feed must cost O(rows shown), not O(table size).

    AuditLog is keep-forever and gains a row per page view, so its "latest 8"
    query has to be answered by an index. Filtering it through the actor's
    school (a join) silently dropped the (school, -timestamp) index and made
    every dashboard load scan the whole table and sort it.
    """

    def test_activity_feed_uses_the_per_school_timestamp_index(self):
        if connection.vendor != "sqlite":
            self.skipTest("query-plan assertion is SQLite-specific")
        AuditLog.objects.bulk_create([
            AuditLog(user=self.admin_a, school=self.school_a,
                     action=f"bulk-view-{index}", action_type="view")
            for index in range(400)
        ])
        self.client.force_login(self.admin_a)
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(reverse("school_admin_dashboard"))
        plans = []
        for query in ctx.captured_queries:
            if "results_auditlog" not in query["sql"] or "SELECT" not in query["sql"]:
                continue
            with connection.cursor() as cursor:
                cursor.execute("EXPLAIN QUERY PLAN " + query["sql"])
                plans.extend(row[3] for row in cursor.fetchall())
        self.assertTrue(
            any("auditlog_school_ts_idx" in plan for plan in plans),
            "dashboard audit feed no longer uses the (school, -timestamp) "
            f"index: {plans}",
        )


class PerformanceBudgetTests(TuitionBase):
    """Page-render query budgets on data volumes a real tuition centre hits."""

    def setUp(self):
        super().setUp()
        students = TuitionRoomStudent.objects.bulk_create([
            TuitionRoomStudent(school=self.school_a, name=f"Bulk Kid {i}",
                               date_registered=TODAY)
            for i in range(40)])
        sessions = TuitionRoomSession.objects.bulk_create([
            TuitionRoomSession(school=self.school_a, session_type="evening",
                               date=TODAY + timedelta(days=i % 14),
                               teacher=self.tutor)
            for i in range(30)])
        # (student, session, date) is UNIQUE — build non-colliding rows.
        TuitionAttendanceRecord.objects.bulk_create([
            TuitionAttendanceRecord(
                student=students[((i // 30) * 7) % 40],
                session=sessions[i % 30],
                date=TODAY - timedelta(days=i % 30),
                status="Present" if i % 3 else "Absent")
            for i in range(300)])
        TuitionRoomPayment.objects.bulk_create([
            TuitionRoomPayment(school=self.school_a,
                               student=students[i % 40],
                               session=sessions[i % 30],
                               item="Term fee", amount=1000)
            for i in range(60)])
        TuitionRoomAssessment.objects.bulk_create([
            TuitionRoomAssessment(school=self.school_a, name=f"Quiz {i}",
                                  date=TODAY + timedelta(days=i))
            for i in range(10)])
        # HR pages: a realistic staff size, so the teacher→staff registry
        # sync (which used to cost ~2 queries + a photo copy PER teacher on
        # every HR page load) can never creep back into per-row work.
        from .models import User
        users = User.objects.bulk_create([
            User(username=f"hr_t{i}", email=f"hr_t{i}@x.test",
                 role="teacher", school=self.school_a)
            for i in range(30)])
        Teacher.objects.bulk_create([
            Teacher(school=self.school_a, full_name=f"HR Teacher {i}",
                     email=f"hr_t{i}@x.test", user=u)
            for i, u in enumerate(users)])

    def _assert_budget(self, url_name, user=None):
        self.client.force_login(user or self.admin_a)
        url = reverse(url_name)
        self.client.get(url)  # warm-up
        t0 = time.perf_counter()
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(url)
        ms = (time.perf_counter() - t0) * 1000
        budget = BUDGETS[url_name]
        self.assertEqual(resp.status_code, 200,
                         f"{url_name} returned {resp.status_code}")
        self.assertLessEqual(
            len(ctx), budget,
            f"{url_name}: {len(ctx)} queries exceeds budget {budget} "
            f"({ms:.0f}ms) — likely an N+1 loop in the template.\nFirst: "
            + "\n".join(q["sql"][:160] for q in ctx.captured_queries[:10]))
        print(f"PERF {url_name:28s} {len(ctx):3d}/{budget} queries {ms:6.1f} ms")

    def test_tuition_dashboard_budget(self):
        self._assert_budget("tuition_dashboard")

    def test_tuition_students_budget(self):
        self._assert_budget("tuition_students")

    def test_tuition_finance_budget(self):
        self._assert_budget("tuition_finance")

    def test_tuition_analytics_budget(self):
        self._assert_budget("tuition_analytics")

    def test_tuition_attendance_budget(self):
        self._assert_budget("tuition_attendance")

    def test_tuition_assessment_budget(self):
        self._assert_budget("tuition_assessment")

    def test_tuition_admin_room_budget(self):
        self._assert_budget("tuition_admin_room")

    def test_school_admin_dashboard_budget(self):
        self._assert_budget("school_admin_dashboard")

    def test_hr_dashboard_budget(self):
        self._assert_budget("hr_dashboard")

    def test_payroll_runs_budget(self):
        self._assert_budget("payroll_runs")

    def test_payroll_reports_budget(self):
        self._assert_budget("payroll_reports")

    def test_pages_render_successfully(self):
        """Every probed page must return 200 for an entitled school admin."""
        self.client.force_login(self.admin_a)
        for name in BUDGETS:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, name)

class MainPagesQueryBudgetTests(TuitionBase):
    """Accountant, timetable and staff directory must not grow per-row work.

    Each page is rendered with enough rows to expose a per-row lookup:
    several invoices/students, 30 lessons across 8 streams, and 8 linked
    teachers/staff. The original loops cost 85, 72, 308 and 38 queries
    respectively on the live database.
    """

    def setUp(self):
        super().setUp()
        from decimal import Decimal

        from .models import User

        streams = [Stream.objects.create(
            school=self.school_a, name=f"Stream {i}") for i in range(8)]
        classes = [SchoolClass.objects.create(
            school=self.school_a, name=f"Class {i}", stream=streams[i])
            for i in range(8)]
        subjects = [Subject.objects.create(
            school=self.school_a, name=f"Subject {i}") for i in range(8)]
        slots = [TimeSlot.objects.create(
            school=self.school_a, day=day,
            start_time=clock_time(8, 0), end_time=clock_time(9, 0))
            for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")]

        department = StaffDepartment.objects.create(
            school=self.school_a, name="Academics")
        teachers = []
        for i in range(8):
            user = User.objects.create_user(
                username=f"main_t{i}", email=f"main_t{i}@x.test",
                password="x", role="teacher")
            user.school = self.school_a
            user.save()
            teacher = Teacher.objects.create(
                school=self.school_a, full_name=f"Main Teacher {i}",
                email=f"main_t{i}@x.test", user=user)
            TeacherPermission.objects.get_or_create(teacher=teacher)
            staff, _ = StaffRecord.objects.update_or_create(
                teacher=teacher,
                defaults={"school": self.school_a, "user": user,
                          "name": f"Main Teacher {i}", "role": "Teacher",
                          "department": department},
            )
            teachers.append(teacher)

        for class_index in range(6):
            for slot_index, slot in enumerate(slots):
                Timetable.objects.create(
                    school=self.school_a, class_obj=classes[class_index],
                    stream=streams[class_index],
                    subject=subjects[(class_index + slot_index) % 8],
                    teacher=teachers[(class_index + slot_index * 6) % 8],
                    timeslot=slot)

        learners = [Student.objects.create(
            school=self.school_a, student_id=f"MP-{i}",
            name=f"Main Learner {i}", student_class=classes[i])
            for i in range(3)]
        structure = FeeStructure.objects.create(
            school=self.school_a, student_class=classes[0],
            academic_year=TODAY.year, term="Term 1")
        FeeItem.objects.create(
            fee_structure=structure, item_name="Books",
            amount=Decimal("250.00"), category="other_fee")
        FeeItem.objects.create(
            fee_structure=structure, item_name="Activity",
            amount=Decimal("150.00"), category="other_charge")
        for index, learner in enumerate(learners):
            invoice = Invoice.objects.create(
                school=self.school_a, student=learner,
                invoice_number=f"MP-INV-{index}", term="Term 1",
                tuition=Decimal("1000.00"))
            Fee.objects.create(
                school=self.school_a, student=learner,
                amount=Decimal("500.00"), term="Term 1",
                payment_method=("Cash", "M-Pesa", "Bank")[index],
                date_paid=timezone.now() - timedelta(days=index))
            Expense.objects.create(
                school=self.school_a, category="utilities",
                amount=Decimal("200.00"), description="Power",
                date=TODAY - timedelta(days=index))

    def _assert_page_budget(self, url_name, budget):
        self.client.force_login(self.admin_a)
        url = reverse(url_name)
        self.client.get(url)  # warm-up
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200,
                         f"{url_name} returned {resp.status_code}")
        self.assertLessEqual(
            len(ctx), budget,
            f"{url_name}: {len(ctx)} queries exceeds budget {budget} — "
            "a query loop came back.\nFirst: "
            + "\n".join(q["sql"][:160] for q in ctx.captured_queries[:12]),
        )
        print(f"PERF {url_name:28s} {len(ctx):3d}/{budget} queries")

    def test_accountant_dashboard_budget(self):
        self._assert_page_budget("accountant_dashboard", 60)

    def test_timetable_grid_budget(self):
        self._assert_page_budget("timetable_grid", 25)

    def test_timetable_list_budget(self):
        self._assert_page_budget("timetable_list", 20)

    def test_teachers_and_staff_budget(self):
        self._assert_page_budget("teachers_and_staff", 30)


class TeacherListQueryTests(TuitionBase):
    """The teachers list must not run one subject or stream query per teacher."""

    def test_teacher_list_prefetches_classes_streams_and_subjects(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from .models import SchoolClass, Stream, Subject, Teacher

        subjects = [Subject.objects.create(
            school=self.school_a, name=f"Perf Subject {i}") for i in range(3)]
        for i in range(8):
            stream = Stream.objects.create(
                school=self.school_a, name=f"Perf Stream {i}")
            teacher = Teacher.objects.create(
                school=self.school_a, full_name=f"Perf Teacher {i}")
            teacher.subjects.set(subjects[:2])
            SchoolClass.objects.create(
                school=self.school_a, name=f"Perf Class {i}",
                stream=stream, teacher=teacher)

        self.client.force_login(self.admin_a)
        self.client.get(reverse("teacher_list"))  # warm
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse("teacher_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Perf Teacher 7")
        subject_queries = [q["sql"] for q in ctx.captured_queries
                           if 'FROM "results_subject"' in q["sql"]]
        stream_queries = [q["sql"] for q in ctx.captured_queries
                          if 'FROM "results_stream"' in q["sql"]]
        self.assertLessEqual(len(subject_queries), 1,
                             "subjects must be prefetched, not queried per teacher")
        self.assertLessEqual(len(stream_queries), 1,
                             "class streams must be joined in the class prefetch")
        self.assertLessEqual(len(ctx), 22)


class StudentListQueryTests(TuitionBase):
    """The register header counts come from one grouped aggregate query."""

    def test_student_register_counts_are_aggregated_not_per_card(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from .models import SchoolClass, Student

        klass = SchoolClass.objects.create(name="Perf Class", school=self.school_a)
        for i in range(20):
            Student.objects.create(
                school=self.school_a, student_class=klass,
                student_id=f"SP-{i:03d}", name=f"Student Perf {i:02d}",
                gender="Male" if i % 2 else "Female",
                student_type="Boarding" if i % 3 == 0 else "Day Scholar",
                enrolment_state="active" if i < 15 else "graduated",
            )
        self.client.force_login(self.admin_a)
        self.client.get(reverse("student_list"))  # warm
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse("student_list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["all_students"], 20)
        self.assertEqual(response.context["male_count"], 10)
        self.assertEqual(response.context["female_count"], 10)
        self.assertEqual(response.context["boarder_count"], 7)
        self.assertEqual(response.context["state_counts"]["active"], 15)
        self.assertEqual(response.context["state_counts"]["graduated"], 5)
        school_queries = [q["sql"] for q in ctx.captured_queries
                          if 'FROM "results_school"' in q["sql"]]
        stream_queries = [q["sql"] for q in ctx.captured_queries
                          if 'FROM "results_stream"' in q["sql"]]
        class_queries = [q["sql"] for q in ctx.captured_queries
                         if 'FROM "results_schoolclass"' in q["sql"]]
        student_count_queries = [
            q["sql"] for q in ctx.captured_queries
            if 'SELECT COUNT(*) AS "__count" FROM "results_student"' in q["sql"]]
        self.assertLessEqual(len(school_queries), 1,
                             "the school must be loaded once, not per row")
        self.assertLessEqual(len(stream_queries), 1,
                             "streams must come from one read, not per class")
        self.assertLessEqual(len(class_queries), 1,
                             "classes and the edit form must share one read")
        self.assertEqual(student_count_queries, [],
                         "the header aggregate count must be reused")
        group_queries = [q["sql"] for q in ctx.captured_queries
                         if 'FROM "results_schoolgroup"' in q["sql"]]
        self.assertEqual(group_queries, [],
                         "the school and its group must arrive with the login")
        self.assertLessEqual(len(ctx), 24)


class ControlTowerPerformanceTests(TuitionBase):
    """The Control Tower dashboard must not grow a query per school.

    The leaderboard is built from grouped aggregates, so 12 schools cost the
    same handful of queries as two. This budget is the guard against anyone
    reintroducing the per-school loop (~11 extra queries per tenant).
    """

    def test_control_tower_dashboard_budget_across_many_schools(self):
        from datetime import date, timedelta

        from django.contrib.auth import get_user_model

        from .models import School, SchoolSubscription

        for i in range(12):
            school = School.objects.create(name=f"Tower Perf School {i:02d}")
            SchoolSubscription.objects.update_or_create(
                school=school,
                defaults={"is_active": True,
                          "end_date": date.today() + timedelta(days=60)},
            )

        owner = get_user_model().objects.create_superuser(
            username="tower-perf-owner", password="test-password",
            email="tower-perf@example.test",
        )
        self.client.force_login(owner)
        url = reverse("dashboard")
        self.client.get(url)  # warm-up (template + cache)
        t0 = time.perf_counter()
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(url)
        ms = (time.perf_counter() - t0) * 1000

        budget = 90
        self.assertEqual(resp.status_code, 200)
        self.assertLessEqual(
            len(ctx), budget,
            f"control tower dashboard: {len(ctx)} queries exceeds {budget} "
            f"({ms:.0f}ms) — a per-school loop probably came back.\nFirst: "
            + "\n".join(q["sql"][:160] for q in ctx.captured_queries[:12]),
        )
        print(f"PERF {'control_tower_dashboard':28s} {len(ctx):3d}/{budget} "
              f"queries {ms:6.1f} ms  (12 schools)")
