"""The Store Manager portal: one sidebar, the store desk, and real approvals.

These tests pin what the school relies on after giving someone the Store
Manager role:

* the login lands on the store desk (not the generic staff hub);
* the ERP & Operations sections are rows of the portal's ONE sidebar, and the
  module pages open inside that same portal shell;
* the store manager can approve a kitchen requisition and issue it;
* an ordinary staff login without ERP permissions is turned away.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.models import (
    School,
    SchoolSubscription,
    StaffPermission,
    StaffRecord,
    StoreItem,
)

from . import kitchen as kt
from .models import KitchenRequisition, KitchenRequisitionLine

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


class StoreManagerPortalTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Store Academy")
        _subscription(self.school)

        self.manager = User.objects.create_user(
            username="store_manager_k", email="store@academy.test",
            password="x", role="staff")
        self.manager.school = self.school
        self.manager.save()
        self.record = StaffRecord.objects.create(
            school=self.school, user=self.manager, name="Kiptoo Store Manager",
            role="Store Manager")
        perm, _ = StaffPermission.objects.get_or_create(staff=self.record)
        perm.can_access_erp = True
        perm.can_manage_assets = True
        perm.save()

        self.item = StoreItem.objects.create(
            school=self.school, name="Maize flour", category="kitchen",
            quantity=Decimal("12"), reorder_level=Decimal("20"),
            unit_value=Decimal("185"), unit="kg")
        # The store holds 30 kg bought in: approval reads the ledger, not the
        # StoreItem.quantity field.
        from results.models import StorePurchase
        StorePurchase.objects.create(
            school=self.school, item=self.item, quantity=Decimal("30"),
            unit_cost=Decimal("185"))
        self.client.force_login(self.manager)

    # ── landing ─────────────────────────────────────────────────────────
    def test_home_is_the_store_desk(self):
        from results.portal_views import _home_for_role_live
        self.assertEqual(_home_for_role_live(self.manager),
                         "module_erp:store_dashboard")

    def test_sidebar_lists_only_the_store_desk_and_school_life(self):
        from results.portal import portal_nav
        labels = [item["label"] for item in portal_nav("staff", self.manager)]
        self.assertEqual(labels, [
            "Store overview", "Stock ledger", "Stock issues",
            "School Calendar", "Communication", "News Centre", "FunZone",
        ])

    # ── one sidebar ─────────────────────────────────────────────────────
    def test_store_desk_renders_in_the_portal_with_erp_sections(self):
        response = self.client.get(reverse("module_erp:store_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()

        # The store overview itself.
        self.assertIn("Store overview", body)
        self.assertIn("Your work queue", body)
        self.assertIn("Reorder suggestions", body)
        self.assertIn("Stock health: days of cover", body)
        self.assertIn("Maize flour", body)

        # …and the ERP sections are rows of the portal's single sidebar.
        self.assertIn('id="portalSidebar"', body)
        self.assertIn("ERP &amp; Operations", body)
        self.assertIn('data-ws="erp-assets"', body)
        self.assertIn('data-ws="erp-kitchen-requisitions"', body)

        # No second navigation.
        self.assertNotIn('class="acct-side"', body)
        self.assertNotIn('class="erp-nav"', body)

    def test_sidebar_puts_the_erp_group_after_the_store_desk(self):
        """The store desk reads first, the ERP console next, school life last.

        The ERP rows used to trail the whole sidebar, after "My school", so
        the manager's own tools were split across the two ends of the menu.
        """
        response = self.client.get(reverse("module_erp:store_dashboard"))
        html = response.content.decode()
        sidebar = html[html.index('id="portalSidebar"'):]
        sidebar = sidebar[:sidebar.index("</aside>")]

        store = sidebar.index("Store desk")
        erp = sidebar.index("ERP &amp; Operations")
        school = sidebar.index("My school")
        self.assertLess(store, erp)
        self.assertLess(erp, school)

    def test_erp_sections_open_inside_the_same_portal_shell(self):
        response = self.client.get(
            reverse("module_erp:dashboard"), {"section": "assets", "tab": "register"})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('id="portalSidebar"', body)
        # The opened sub-tab is the lit row of that sidebar.
        self.assertIn('data-ws="erp-assets-register"', body)

    # ── approvals ───────────────────────────────────────────────────────
    def _requisition(self):
        menu_day = date.today()
        req = KitchenRequisition.objects.create(
            school=self.school, number="REQ-9001", date=menu_day,
            meal="lunch", requested_by=self.manager, status="awaiting_approval")
        KitchenRequisitionLine.objects.create(
            requisition=req, item=self.item, requested_qty=Decimal("5"))
        return req

    def test_store_manager_approves_a_requisition_below_the_limit(self):
        req = self._requisition()
        kt.approve_requisition(school=self.school, user=self.manager, pk=req.pk)
        req.refresh_from_db()
        self.assertEqual(req.status, "ready_to_issue")
        self.assertEqual(req.decided_by_id, self.manager.pk)

    def test_store_manager_approves_above_the_limit_too(self):
        req = self._requisition()
        # 5 kg × 185 = KES 925 at store prices; raise the value past the limit.
        self.item.unit_value = Decimal("9000")
        self.item.save(update_fields=["unit_value"])
        self.assertGreater(req.total_value, kt.APPROVAL_LIMIT)
        kt.approve_requisition(school=self.school, user=self.manager, pk=req.pk)
        req.refresh_from_db()
        self.assertEqual(req.status, "ready_to_issue")

    def test_work_queue_offers_the_approval_action(self):
        req = self._requisition()
        response = self.client.get(reverse("module_erp:store_dashboard"))
        body = response.content.decode()
        self.assertIn("waiting for approval", body)
        self.assertIn(
            reverse("module_erp:kitchen_requisition_approve", args=[req.pk]), body)

    # ── permissions ─────────────────────────────────────────────────────
    def test_staff_without_erp_permission_cannot_open_the_store_desk(self):
        other = User.objects.create_user(
            username="support_staff", email="support@academy.test",
            password="x", role="staff")
        other.school = self.school
        other.save()
        StaffRecord.objects.create(
            school=self.school, user=other, name="Support Person",
            role="Support Staff")

        client = self.client
        client.force_login(other)
        response = client.get(reverse("module_erp:store_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("dashboard"))


class StoreManagerFullAccessTests(TestCase):
    """The Store Manager is the centre of ERP & Operations.

    Nothing in the school admin's ERP & Operations (stock, assets, procurement,
    the kitchen and its requisition approvals) may be hidden from them, even
    when the per-staff permission checkboxes were never ticked.
    """

    def setUp(self):
        self.school = School.objects.create(name="Access Academy")
        _subscription(self.school)
        self.manager = User.objects.create_user(
            username="store_no_perms", email="store2@academy.test",
            password="x", role="staff")
        self.manager.school = self.school
        self.manager.save()
        self.record = StaffRecord.objects.create(
            school=self.school, user=self.manager, name="No Perms Manager",
            role="Store Manager")
        # Deliberately no StaffPermission row at all.
        self.item = StoreItem.objects.create(
            school=self.school, name="Beans", category="kitchen",
            quantity=Decimal("10"), reorder_level=Decimal("5"),
            unit_value=Decimal("120"), unit="kg")
        from results.models import StorePurchase
        StorePurchase.objects.create(
            school=self.school, item=self.item, quantity=Decimal("40"),
            unit_cost=Decimal("120"))
        self.client.force_login(self.manager)

    def test_every_erp_section_is_in_the_sidebar(self):
        body = self.client.get(reverse("module_erp:store_dashboard")).content.decode()
        for key in ("erp-assets", "erp-procurement", "erp-inventory",
                    "erp-kitchen", "erp-kitchen-requisitions",
                    "erp-kitchen-reports", "erp-overview"):
            self.assertIn(f'data-ws="{key}"', body, key)

    def test_every_erp_page_opens(self):
        for section, tab in (("overview", ""), ("assets", "register"),
                             ("assets", "maintenance"),
                             ("procurement", "suppliers"),
                             ("procurement", "purchase-orders"),
                             ("inventory", "stock-alerts"),
                             ("kitchen", "today"), ("kitchen", "requisitions"),
                             ("kitchen", "reports")):
            with self.subTest(section=section, tab=tab):
                response = self.client.get(
                    reverse("module_erp:dashboard"),
                    {"section": section, "tab": tab})
                self.assertEqual(response.status_code, 200, f"{section}:{tab}")

    def test_can_approve_a_requisition_through_the_page(self):
        requisition = KitchenRequisition.objects.create(
            school=self.school, number="REQ-9100", date=date.today(),
            meal="lunch", requested_by=self.manager, status="awaiting_approval")
        KitchenRequisitionLine.objects.create(
            requisition=requisition, item=self.item, requested_qty=Decimal("5"))
        response = self.client.post(
            reverse("module_erp:kitchen_requisition_approve",
                    args=[requisition.pk]), {})
        self.assertEqual(response.status_code, 302)
        requisition.refresh_from_db()
        self.assertEqual(requisition.status, "ready_to_issue")


class StoreOverviewNumbersTests(TestCase):
    """The overview must read the ledgers, not a second copy of the stock."""

    def setUp(self):
        self.school = School.objects.create(name="Ledger Academy")
        self.item = StoreItem.objects.create(
            school=self.school, name="Cooking oil", category="kitchen",
            quantity=Decimal("99"), reorder_level=Decimal("10"),
            unit_value=Decimal("310"), unit="litre")

    def test_available_stock_comes_from_the_ledger(self):
        from results.models import StorePurchase
        from results.store_services import record_consumption
        from .store_manager import stock_rows

        StorePurchase.objects.create(
            school=self.school, item=self.item, quantity=Decimal("20"),
            unit_cost=Decimal("310"))
        record_consumption(school=self.school, item_id=self.item.pk,
                           quantity=Decimal("8"), used_for="FOOD")

        rows = stock_rows(self.school)
        row = next(r for r in rows if r["item"].pk == self.item.pk)
        # 20 bought − 8 used = 12, even though StoreItem.quantity still says 99.
        self.assertEqual(row["available"], Decimal("12"))
        self.assertEqual(row["status"], "ok")
        # …and the value follows the ledger balance, not the stale field.
        self.assertEqual(row["value"], Decimal("12") * Decimal("310"))
        # Cover comes from the real draw (8 over 30 days → 12 / 0.27 ≈ 46 days).
        self.assertGreaterEqual(row["cover"], 40)
        # Enough stock for the window, so nothing is suggested yet.
        self.assertEqual(row["suggest"], Decimal("0"))
