"""The single-page HR workspace: routing, partials and tenant isolation."""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .hr_workspaces import NAV
from .models import (
    Contract, LeaveRequest, SalaryAdvance, School, StaffRecord, User,
)


class HRWorkspaceTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Workspace School")
        self.admin = User.objects.create_user(
            username="hr-workspace-admin", password="test-password",
            role="admin", school=self.school,
        )
        self.teacher = User.objects.create_user(
            username="hr-workspace-teacher", password="test-password",
            role="teacher", school=self.school, email="hrw-teacher@example.test",
        )
        self.staff = StaffRecord.objects.create(
            school=self.school, user=self.teacher, name="Workspace Teacher",
            role="teacher", payroll_number="PAY-001",
        )
        self.contract = Contract.objects.create(
            school=self.school, user=self.teacher, start_date=date(2025, 1, 6),
            basic_salary=Decimal("50000.00"), department="Sciences",
            job_title="Teacher",
        )
        LeaveRequest.objects.create(
            school=self.school, user=self.teacher, leave_type="annual",
            start_date=date(2026, 1, 12), end_date=date(2026, 1, 14),
            days_count=3, reason="Family",
        )
        SalaryAdvance.objects.create(
            school=self.school, user=self.teacher, amount=Decimal("12000.00"),
            installments=4,
        )

    def test_every_sidebar_entry_renders_its_workspace(self):
        self.client.force_login(self.admin)
        for item in NAV:
            with self.subTest(slug=item["slug"]):
                response = self.client.get(
                    reverse("hr_workspace_slug", args=[item["slug"]])
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'id="hrWorkspace"')
                self.assertContains(response, item["label"], html=True)

    def test_panel_fetch_returns_only_the_workspace_body(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("hr_workspace_slug", args=["payroll-centre"]) + "?panel=1",
            HTTP_X_HR_PANEL="1",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "hrw-panel")
        self.assertNotContains(response, "hrw-side")

    def test_panel_url_without_the_loader_gets_the_full_shell(self):
        # A refresh, a bookmark or a redirect that kept ?panel=1 used to render
        # the fragment on its own — headings with no stylesheet. It now goes
        # back to the designed page.
        self.client.force_login(self.admin)
        url = reverse("hr_workspace_slug", args=["payroll-centre"]) + "?panel=1"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"],
            reverse("hr_workspace_slug", args=["payroll-centre"]),
        )

        page = self.client.get(response["Location"])
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "hrw-side")
        self.assertContains(page, "stylesheet")

    def test_selected_entry_is_marked_active_for_direct_visits(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("hr_workspace_slug", args=["leave-management"])
        )
        self.assertContains(response, 'data-slug="leave-management"')
        self.assertContains(response, "is-active")

    def test_default_route_opens_the_payroll_centre(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("hr_workspace"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Payroll Centre")

    def test_unknown_workspace_is_a_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(reverse("hr_workspace_slug", args=["nope"])).status_code,
            404,
        )

    def test_teacher_without_hr_permission_is_refused(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("hr_workspace"))
        self.assertEqual(response.status_code, 302)

    def test_another_school_never_sees_this_schools_staff(self):
        other = School.objects.create(name="Other Workspace School")
        outsider = User.objects.create_user(
            username="hr-workspace-other", password="test-password",
            role="admin", school=other,
        )
        self.client.force_login(outsider)
        response = self.client.get(
            reverse("hr_workspace_slug", args=["employees"])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Workspace Teacher")
        self.assertNotContains(response, "PAY-001")


class LeaveManagementTests(TestCase):
    """HR designs the leave days; staff see the same figures on their portal."""

    def setUp(self):
        from django.utils import timezone

        from .models import LeaveEntitlement, TeacherAttendance

        self.year = timezone.localdate().year
        self.school = School.objects.create(name="Leave School")
        self.admin = User.objects.create_user(
            username="leave-admin", password="x", role="admin",
            school=self.school)
        self.teacher = User.objects.create_user(
            username="leave-teacher", password="x", role="teacher",
            school=self.school)
        StaffRecord.objects.create(
            school=self.school, user=self.teacher, name="Ann Wanjiku",
            role="teacher")
        # One approved sick leave this year, one pending annual request.
        LeaveRequest.objects.create(
            school=self.school, user=self.teacher, leave_type="sick",
            start_date=date(self.year, 3, 2), end_date=date(self.year, 3, 4),
            days_count=3, reason="Flu", status="approved")
        LeaveRequest.objects.create(
            school=self.school, user=self.teacher, leave_type="annual",
            start_date=date(self.year, 8, 3), end_date=date(self.year, 8, 4),
            days_count=2, reason="Family")
        TeacherAttendance.objects.create(teacher=self.teacher, status="OffDuty")
        LeaveEntitlement.objects.create(
            school=self.school, leave_type="sick", year=self.year, days=12)

    def test_the_admin_sets_the_days_for_every_leave_type(self):
        from .models import LeaveEntitlement

        self.client.force_login(self.admin)
        payload = {"year": self.year}
        for key, _label in LeaveRequest.LEAVE_TYPE_CHOICES:
            payload[f"days_{key}"] = 21 if key != "unpaid" else 0
        response = self.client.post(reverse("hr_leave_policy"), payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            LeaveEntitlement.objects.filter(school=self.school, year=self.year).count(),
            len(LeaveRequest.LEAVE_TYPE_CHOICES))
        self.assertEqual(
            LeaveEntitlement.objects.get(
                school=self.school, leave_type="annual", year=self.year).days, 21)
        page = self.client.get(reverse("hr_workspace_slug", args=["leave-management"]))
        self.assertContains(page, "Leave days saved")

    def test_the_staff_table_shows_remaining_days_and_offduty(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("hr_workspace_slug", args=["leave-management"]))
        self.assertContains(page, "Ann Wanjiku")
        self.assertContains(page, "Sick Leave")
        self.assertContains(page, "Off-duty")
        # 12 sick days allowed, 3 taken, so 9 remain; one OffDuty mark.
        self.assertContains(page, "9")

    def test_a_teacher_cannot_change_the_policy(self):
        from .models import LeaveEntitlement

        self.client.force_login(self.teacher)
        self.client.post(
            reverse("hr_leave_policy"), {"year": self.year, "days_annual": 99})
        # The access guard may send the teacher to the locked page; either
        # way the policy must stay untouched.
        self.assertFalse(
            LeaveEntitlement.objects.filter(leave_type="annual").exists())

    def test_a_decision_returns_to_the_workspace_that_sent_it(self):
        leave = LeaveRequest.objects.get(leave_type="annual")
        self.client.force_login(self.admin)
        target = reverse("hr_workspace_slug", args=["leave-management"])
        response = self.client.post(
            reverse("approve_leave", args=[leave.pk]), {"next": target})
        self.assertRedirects(response, target)
        leave.refresh_from_db()
        self.assertEqual(leave.status, "approved")

    def test_the_teacher_portal_shows_the_leave_and_sick_summary(self):
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("teacher_hr_services"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Leave summary")
        self.assertContains(page, "Sick leave left")
        self.assertContains(page, "Days off-duty")
