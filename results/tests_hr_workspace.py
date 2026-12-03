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
