"""The School Chef portal: the kitchen console, and nothing a chef does not run.

These tests pin what the school asked for:

* a login with the School Chef role lands on the chef's own portal;
* the sidebar is exactly the kitchen tabs plus the school's three shared
  pages — no Overview, Assets, Procurement, Inventory or People;
* the kitchen console opens inside that same single sidebar, with the service
  board, the cook-readiness card and tomorrow's forecast;
* a chef cannot open stock/procurement pages or approve a requisition;
* People has left ERP & Operations and its exit requests live in HR & Payroll.
"""
from datetime import date, timedelta
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import (
    School,
    SchoolSubscription,
    StaffPermission,
    StaffRecord,
)

from .models import ExitRequest, KitchenMenu, KitchenRequisition

User = get_user_model()


def _subscription(school):
    SchoolSubscription.objects.update_or_create(
        school=school,
        defaults={
            "plan_type": "trial",
            "start_date": date.today() - timedelta(days=1),
            "end_date": date.today() + timedelta(days=30),
            "is_active": True,
        },
    )


class ChefPortalTests(TestCase):
    def tearDown(self):
        cache.clear()


    def setUp(self):
        # The landing destination is cached per (pk, role, school); test
        # databases reuse ids, so a stale entry from an earlier class would
        # otherwise answer for this user.
        cache.clear()
        self.school = School.objects.create(name="Kitchen Academy")
        _subscription(self.school)

        self.chef = User.objects.create_user(
            username="chef_k", email="chef@academy.test", password="Chef@2026",
            role="staff", first_name="Mary", last_name="Cook")
        self.chef.school = self.school
        self.chef.save()
        self.record = StaffRecord.objects.create(
            school=self.school, user=self.chef, name="Mary Cook",
            role="School Chef")
        perm, _ = StaffPermission.objects.get_or_create(staff=self.record)
        perm.can_access_erp = True
        perm.save()

        self.dish = KitchenMenu.objects.create(
            school=self.school, date=timezone.localdate(), meal="lunch",
            dish="Lunch - Ugali, beans and sukuma wiki",
            expected_students=175, boarders=240, expected_staff=35,
            status="preparing")

    def _kitchen_url(self, tab="today"):
        return f"{reverse('module_erp:dashboard')}?section=kitchen&tab={tab}"

    def test_chef_login_lands_on_the_chef_console(self):
        response = self.client.post(
            reverse("login"),
            {"username": "chef_k", "password": "Chef@2026"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn((reverse("module_erp:chef_home"), 302), response.redirect_chain)
        self.assertEqual(response.request["PATH_INFO"], reverse("module_erp:dashboard"))
        self.assertEqual(response.request["QUERY_STRING"], "section=kitchen&tab=today")

    def test_chef_home_redirects_to_today(self):
        self.client.force_login(self.chef)
        response = self.client.get(reverse("module_erp:chef_home"))
        self.assertRedirects(
            response, self._kitchen_url("today"),
            fetch_redirect_response=False)

    def test_sidebar_is_the_kitchen_and_nothing_else(self):
        self.client.force_login(self.chef)
        body = self.client.get(self._kitchen_url()).content.decode()

        for label in ("Today", "Menu planner", "Requisitions", "Meals served",
                      "Recipes", "Waste log", "Reports", "School Calendar",
                      "Communication", "News Centre"):
            self.assertIn(f">{label}<", body, f"{label} is missing from the sidebar")

        for label in ("Overview", "Assets", "Procurement", "Inventory", "People"):
            self.assertNotIn(f">{label}<", body, f"{label} must not be in the chef sidebar")

        # The kitchen tabs are the sidebar's own rows (one sidebar, no pill
        # strip repeated on the page).
        self.assertIn('data-ws="today"', body)
        self.assertIn('data-ws="requisitions"', body)

    def test_console_shows_service_board_readiness_and_forecast(self):
        self.client.force_login(self.chef)
        body = self.client.get(self._kitchen_url()).content.decode()
        self.assertIn("Service board", body)
        self.assertIn("Can we cook it?", body)
        self.assertIn("Tomorrow's forecast", body)
        self.assertIn("Mark served", body)
        self.assertIn("Forecast lunch", body)

    def test_chef_cannot_open_store_or_procurement_pages(self):
        self.client.force_login(self.chef)
        for query in ("?section=assets&tab=register",
                      "?section=procurement&tab=suppliers",
                      "?section=inventory&tab=stock-alerts",
                      "?section=people&tab=exits"):
            response = self.client.get(reverse("module_erp:dashboard") + query)
            self.assertEqual(response.status_code, 302, query)
            self.assertEqual(response["Location"], reverse("module_erp:chef_home"), query)

    def test_chef_cannot_approve_a_requisition(self):
        requisition = KitchenRequisition.objects.create(
            school=self.school, number="REQ-0001", date=self.dish.date,
            meal="lunch", requested_by=self.chef,
            status="awaiting_approval")
        self.client.force_login(self.chef)
        response = self.client.post(
            reverse("module_erp:kitchen_requisition_approve", args=[requisition.pk]),
            {"decision": "approve"}, follow=True)
        requisition.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(requisition.status, "awaiting_approval")

    def test_store_manager_sidebar_has_no_people_tab(self):
        manager = User.objects.create_user(
            username="store_manager_chef", email="sm@academy.test",
            password="x", role="staff")
        manager.school = self.school
        manager.save()
        record = StaffRecord.objects.create(
            school=self.school, user=manager, name="Store Manager",
            role="Store Manager")
        perm, _ = StaffPermission.objects.get_or_create(staff=record)
        perm.can_access_erp = True
        perm.can_manage_assets = True
        perm.save()

        self.client.force_login(manager)
        body = self.client.get(reverse("module_erp:store_dashboard")).content.decode()
        self.assertNotIn(">People<", body)
        self.assertNotIn("section=people", body)


class HrExitRequestsTests(TestCase):
    """Exit requests moved from ERP & Operations > People to HR & Payroll."""

    def setUp(self):
        self.school = School.objects.create(name="People Academy")
        _subscription(self.school)
        self.admin = User.objects.create_user(
            username="hr_admin", email="hr@academy.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        leaving = User.objects.create_user(
            username="leaving_teacher", email="leave@academy.test", password="x",
            role="staff", first_name="Ann", last_name="Leaver")
        leaving.school = self.school
        leaving.save()
        # Exits point at the HR staff registry (StaffRecord), the same list
        # the Employee dropdown is built from.
        self.staff = StaffRecord.objects.create(
            school=self.school, user=leaving, name="Ann Leaver", role="Teacher")

    def test_employee_menu_lists_a_staff_record_without_a_login(self):
        no_login = StaffRecord.objects.create(
            school=self.school, user=None, name="Nora No Login", role="Teacher")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("hr_workspace_slug", args=["exits"]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        start = body.index('id="hrexStaff"')
        menu = body[start:body.index("</select>", start)]
        self.assertIn(f'value="{no_login.pk}"', menu)
        self.assertIn("Nora No Login", menu)

    def test_completed_exit_hides_employee_from_exit_menu_and_payroll(self):
        from results.models import Contract, PayrollRecord, PayrollRun

        contract = Contract.objects.create(
            school=self.school, user=self.staff.user, contract_type="permanent",
            start_date=date.today(), basic_salary=50000,
        )
        exit_req = ExitRequest.objects.create(
            school=self.school, staff=self.staff, exit_type="resignation",
            requested_exit_date=timezone.localdate(), reason="Relocating",
            status="submitted",
        )
        self.client.force_login(self.admin)
        before = self.client.get(reverse("hr_workspace_slug", args=["exits"]))
        self.assertContains(before, "Ann Leaver")

        self.client.post(reverse("hr_exit_complete", args=[exit_req.pk]))

        contract.refresh_from_db()
        self.assertFalse(contract.is_active)
        self.assertEqual(contract.end_date, exit_req.requested_exit_date)

        after = self.client.get(reverse("hr_workspace_slug", args=["exits"]))
        body = after.content.decode()
        start = body.index('id="hrexStaff"')
        menu = body[start:body.index("</select>", start)]
        self.assertNotIn("Ann Leaver", menu)

        payroll = self.client.get(reverse("hr_workspace_slug", args=["payroll-centre"]))
        self.assertNotContains(payroll, "Ann Leaver")
        dashboard = self.client.get(reverse("hr_dashboard"))
        dashboard_body = dashboard.content.decode()
        start = dashboard_body.index('id="addPayrollModal"')
        select_start = dashboard_body.index('name="staff_id"', start)
        payroll_menu = dashboard_body[
            select_start:dashboard_body.index("</select>", select_start)
        ]
        self.assertNotIn("Ann Leaver", payroll_menu)

        self.client.post(reverse("payroll_run_create"), {
            "name": "After exit",
            "start_date": str(timezone.localdate()),
            "end_date": str(timezone.localdate() + timedelta(days=30)),
        })
        self.assertTrue(PayrollRun.objects.filter(
            school=self.school, name="After exit").exists())
        self.assertFalse(PayrollRecord.objects.filter(
            school=self.school, user=self.staff.user).exists())

    def test_hr_workspace_lists_exit_requests(self):
        ExitRequest.objects.create(
            school=self.school, staff=self.staff, exit_type="resignation",
            requested_exit_date=timezone.localdate(), reason="Relocating")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("hr_workspace_slug", args=["exits"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Exit Requests")
        self.assertContains(response, "Ann Leaver")

    def test_submit_approve_and_complete_from_hr(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("hr_exit_add"), {
            "staff_id": self.staff.pk,
            "exit_type": "resignation",
            "requested_exit_date": str(timezone.localdate()),
            "reason": "New job",
        })
        exit_req = ExitRequest.objects.get(school=self.school, staff=self.staff)
        self.assertEqual(exit_req.status, "submitted")

        self.client.post(reverse("hr_exit_approve", args=[exit_req.pk]))
        exit_req.refresh_from_db()
        self.assertEqual(exit_req.status, "approved")
        self.assertEqual(exit_req.approved_by, self.admin)

        self.client.post(reverse("hr_exit_complete", args=[exit_req.pk]))
        exit_req.refresh_from_db()
        self.assertEqual(exit_req.status, "completed")
        self.assertTrue(exit_req.clearance_completed)

    def test_erp_people_section_is_gone(self):
        from modules.erp.views import SECTIONS

        self.assertNotIn("people", [section["key"] for section in SECTIONS])


class CompletedExitContractBackfillMigrationTests(TestCase):
    """Migration 0006 closes active contracts for exits completed before it."""

    def setUp(self):
        self.school = School.objects.create(name="Backfill Academy")
        self.leaver = User.objects.create_user(
            username="old_leaver", email="old.leaver@academy.test", password="x",
            role="staff")
        self.leaver.school = self.school
        self.leaver.save()
        self.leaver_record = StaffRecord.objects.create(
            school=self.school, user=self.leaver, name="Old Leaver", role="Teacher")
        self.stayer = User.objects.create_user(
            username="still_here", email="still.here@academy.test", password="x",
            role="staff")
        self.stayer.school = self.school
        self.stayer.save()
        self.stayer_record = StaffRecord.objects.create(
            school=self.school, user=self.stayer, name="Still Here", role="Teacher")

    def _run_backfill(self):
        import importlib
        from django.apps import apps

        migration = importlib.import_module(
            "modules.erp.migrations.0006_end_contracts_for_completed_exits")
        migration.end_contracts_for_completed_exits(apps, None)

    def test_old_completed_exit_ends_active_contracts_with_exit_date(self):
        from results.models import Contract

        exit_date = date(2025, 3, 31)
        open_ended = Contract.objects.create(
            school=self.school, user=self.leaver, contract_type="permanent",
            start_date=date(2024, 1, 1), basic_salary=50000, is_active=True,
            end_date=None,
        )
        ends_later = Contract.objects.create(
            school=self.school, user=self.leaver, contract_type="permanent",
            start_date=date(2024, 1, 1), basic_salary=50000, is_active=True,
            end_date=date(2026, 12, 31),
        )
        ends_earlier = Contract.objects.create(
            school=self.school, user=self.leaver, contract_type="permanent",
            start_date=date(2024, 1, 1), basic_salary=50000, is_active=True,
            end_date=date(2025, 2, 28),
        )
        ExitRequest.objects.create(
            school=self.school, staff=self.leaver_record, exit_type="resignation",
            requested_exit_date=exit_date, reason="Old completed exit",
            status="completed",
        )

        self._run_backfill()

        for contract in (open_ended, ends_later, ends_earlier):
            contract.refresh_from_db()
            self.assertFalse(contract.is_active)
        self.assertEqual(open_ended.end_date, exit_date)
        self.assertEqual(ends_later.end_date, exit_date)
        # An earlier recorded end date is kept, not pushed forward.
        self.assertEqual(ends_earlier.end_date, date(2025, 2, 28))

    def test_backfill_leaves_unfinished_exits_and_ended_contracts_alone(self):
        from results.models import Contract

        still_active = Contract.objects.create(
            school=self.school, user=self.stayer, contract_type="permanent",
            start_date=date(2024, 1, 1), basic_salary=50000, is_active=True,
        )
        ExitRequest.objects.create(
            school=self.school, staff=self.stayer_record, exit_type="resignation",
            requested_exit_date=date(2025, 4, 30), reason="Still working",
            status="submitted",
        )
        already_ended = Contract.objects.create(
            school=self.school, user=self.leaver, contract_type="contract",
            start_date=date(2024, 1, 1), basic_salary=40000, is_active=False,
            end_date=None,
        )
        ExitRequest.objects.create(
            school=self.school, staff=self.leaver_record, exit_type="resignation",
            requested_exit_date=date(2025, 3, 31), reason="Old completed exit",
            status="completed",
        )

        self._run_backfill()

        still_active.refresh_from_db()
        already_ended.refresh_from_db()
        self.assertTrue(still_active.is_active)
        self.assertIsNone(still_active.end_date)
        self.assertFalse(already_ended.is_active)
        self.assertIsNone(already_ended.end_date)
