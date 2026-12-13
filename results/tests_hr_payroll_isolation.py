"""HR and payroll tenant isolation.

School B must never read or change School A's staff register, leave requests,
payroll runs or payslips — on a list page, by a typed URL, or through a POST.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    LeaveRequest,
    PayrollRecord,
    PayrollRun,
    School,
    StaffRecord,
)

User = get_user_model()


def _fix_schooladmin(user, school):
    """The legacy post_save signal back-fills SchoolAdmin with the FIRST
    school in the DB; tests with two tenants must pin the real one."""
    profile = getattr(user, "schooladmin", None)
    if profile is not None and profile.school_id != school.pk:
        profile.school = school
        profile.save(update_fields=["school"])


class HrPayrollTenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="HR Tenant A", code="HRA")
        self.school_b = School.objects.create(name="HR Tenant B", code="HRB")

        self.admin_a = self._admin("hra_admin", self.school_a)
        self.admin_b = self._admin("hrb_admin", self.school_b)
        self.staff_a_user = self._admin("hra_employee", self.school_a, role="staff")

        # School A records.
        self.staff_a = StaffRecord.objects.create(
            school=self.school_a, name="Secret Staff A", user=self.staff_a_user,
            payroll_number="SECRET-PAY-001",
        )
        self.run_a = PayrollRun.objects.create(
            school=self.school_a, name="A Secret Run",
            start_date=date(2026, 5, 1), end_date=date(2026, 5, 31),
        )
        self.record_a = PayrollRecord.objects.create(
            user=self.staff_a_user, school=self.school_a, month=5, year=2026,
            basic_salary=80000, net_salary=60000, payroll_run=self.run_a,
            verification_code="AAAA-AAAA-AAAA",
        )
        self.leave_a = LeaveRequest.objects.create(
            user=self.staff_a_user, school=self.school_a, leave_type="annual",
            start_date=date(2026, 6, 1), end_date=date(2026, 6, 2),
            days_count=2, reason="A Secret Leave Reason",
        )

        # School B records (the caller's own tenant).
        self.run_b = PayrollRun.objects.create(
            school=self.school_b, name="B Own Run",
            start_date=date(2026, 5, 1), end_date=date(2026, 5, 31),
        )

        self.client.force_login(self.admin_b)

    def _admin(self, username, school, role="admin"):
        user = User.objects.create_user(
            username=username, email=f"{username}@hr.test", password="x",
            role=role, school=school,
        )
        _fix_schooladmin(user, school)
        return user

    def test_hr_dashboard_shows_only_this_schools_records(self):
        page = self.client.get(reverse("hr_dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "A Secret Leave Reason")
        self.assertNotContains(page, "Secret Staff A")

    def test_payroll_runs_page_lists_only_this_school(self):
        page = self.client.get(reverse("payroll_runs"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "B Own Run")
        self.assertNotContains(page, "A Secret Run")

    def test_other_schools_run_detail_is_not_reachable(self):
        page = self.client.get(
            reverse("payroll_run_detail", args=[self.run_a.pk]))
        self.assertEqual(page.status_code, 404)

    def test_other_schools_run_cannot_be_edited_closed_or_deleted(self):
        self.assertEqual(
            self.client.get(
                reverse("payroll_run_edit", args=[self.run_a.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("payroll_run_close", args=[self.run_a.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("payroll_run_delete", args=[self.run_a.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("hr_payroll_finalise", args=[self.run_a.pk])).status_code,
            404,
        )
        self.run_a.refresh_from_db()
        self.assertFalse(self.run_a.is_closed)
        self.assertIsNone(self.run_a.finalised_at)
        self.assertTrue(PayrollRun.objects.filter(pk=self.run_a.pk).exists())

    def test_other_schools_payslip_is_not_reachable(self):
        for name in ("payslip_view", "payslip_pdf"):
            with self.subTest(name=name):
                page = self.client.get(
                    reverse(name, args=[self.record_a.pk]))
                self.assertEqual(page.status_code, 404, name)

    def test_other_schools_leave_cannot_be_approved(self):
        response = self.client.post(
            reverse("approve_leave", args=[self.leave_a.pk]))
        self.assertEqual(response.status_code, 404)
        self.leave_a.refresh_from_db()
        self.assertEqual(self.leave_a.status, "pending")
