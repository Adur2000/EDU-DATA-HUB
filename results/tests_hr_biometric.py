"""Biometric attendance dashboard: filters, history and PDF export."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (
    BiometricScan,
    Contract,
    LeaveRequest,
    School,
    StaffRecord,
    TeacherAttendance,
    User,
)


@override_settings(ALLOWED_HOSTS=["testserver"], SECURE_SSL_REDIRECT=False)
class BiometricDashboardTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Attendance School", code="ATT")
        self.admin = User.objects.create_user(
            username="att-admin", password="test-password",
            role="admin", school=self.school, first_name="Ada", last_name="Admin",
        )
        self.teacher = User.objects.create_user(
            username="att-teacher", password="test-password",
            role="teacher", school=self.school, first_name="Tom", last_name="Teacher",
        )
        self.staff_user = User.objects.create_user(
            username="att-staff", password="test-password",
            role="admin", school=self.school, first_name="Sam", last_name="Store",
        )
        StaffRecord.objects.create(
            school=self.school, user=self.teacher, name="Tom Teacher",
            role="Teacher", payroll_number="PAY-T-1", national_id="ID-111",
        )
        StaffRecord.objects.create(
            school=self.school, user=self.staff_user, name="Sam Store",
            role="Store Manager", payroll_number="PAY-S-2", national_id="ID-222",
        )
        Contract.objects.create(
            school=self.school, user=self.teacher, start_date=date(2024, 1, 1),
            basic_salary=Decimal("40000"), department="Sciences",
            job_title="Teacher",
        )
        Contract.objects.create(
            school=self.school, user=self.staff_user, start_date=date(2024, 1, 1),
            basic_salary=Decimal("20000"), department="Stores",
            job_title="Store Manager",
        )
        today = timezone.localdate()
        TeacherAttendance.objects.create(
            teacher=self.teacher, date=today, status="Present",
            login_time=timezone.make_aware(datetime.combine(today, datetime.min.time())) + timedelta(hours=7, minutes=45),
            logout_time=timezone.make_aware(datetime.combine(today, datetime.min.time())) + timedelta(hours=17),
        )
        BiometricScan.objects.create(
            school=self.school, user=self.staff_user,
            scanned_at=timezone.now(), direction="in", device_id="READER-1",
        )
        LeaveRequest.objects.create(
            school=self.school, user=self.teacher, leave_type="annual",
            start_date=today, end_date=today, days_count=1,
            reason="Family", status="approved",
        )
        self.client.force_login(self.admin)

    def _get(self, query=""):
        return self.client.get(reverse("hr_biometric") + query)

    def test_dashboard_merges_scan_portal_and_leave_events(self):
        body = self._get().content.decode()
        self.assertIn("Biometric Attendance", body)
        self.assertIn("Tom Teacher", body)
        self.assertIn("Sam Store", body)
        for source in ("Biometric", "Teachers portal", "Off duty"):
            self.assertIn(source, body)

    def test_filters_narrow_the_summary_and_the_pdf(self):
        body = self._get("?q=Sam").content.decode()
        self.assertIn("Sam Store", body)
        self.assertNotIn("Tom Teacher", body)

        body = self._get("?payroll=PAY-T-1").content.decode()
        self.assertIn("Tom Teacher", body)
        self.assertNotIn("Sam Store", body)

        body = self._get("?department=Stores").content.decode()
        self.assertIn("Sam Store", body)
        self.assertNotIn("Tom Teacher", body)

        body = self._get("?id_number=ID-111").content.decode()
        self.assertIn("Tom Teacher", body)
        self.assertNotIn("Sam Store", body)

        body = self._get("?kind=staff").content.decode()
        self.assertIn("Sam Store", body)
        self.assertNotIn("Tom Teacher", body)

    def test_pdf_export_respects_the_same_filter(self):
        response = self.client.get(reverse("hr_biometric_pdf") + "?q=Sam")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_another_school_never_appears(self):
        other = School.objects.create(name="Other Attendance School", code="OAT")
        outsider = User.objects.create_user(
            username="att-outsider", password="test-password",
            role="teacher", school=other, first_name="Out", last_name="Sider",
        )
        StaffRecord.objects.create(
            school=other, user=outsider, name="Out Sider", role="Teacher",
            payroll_number="PAY-X-9",
        )
        body = self._get().content.decode()
        self.assertNotIn("Out Sider", body)
        self.assertNotIn("PAY-X-9", body)

    def test_requires_hr_permission(self):
        outsider = User.objects.create_user(
            username="no-hr", password="test-password", role="parent",
        )
        self.client.force_login(outsider)
        response = self._get()
        self.assertEqual(response.status_code, 302)
