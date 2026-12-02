"""End-to-end kitchen requisition: chef asks, store approves, store issues.

The walk goes through the real pages as the two people involved, then checks
the store's ledger and both dashboards, because a requisition that never moves
stock (or a dashboard that never notices it moved) is the failure users see.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from results.models import (
    School, SchoolSubscription, StaffPermission, StaffRecord, StoreConsumption,
    StoreItem, StorePurchase, User,
)
from results.store_services import stock_totals

from .models import KitchenMenu, KitchenRecipe, KitchenRequisition


def _subscription(school):
    SchoolSubscription.objects.update_or_create(
        school=school, defaults={"plan_type": "premium", "is_active": True})


def _staff(username, staff_role, school, perms=()):
    user = User.objects.create_user(
        username=username, email=f"{username}@academy.test", password="x",
        role="staff")
    user.school = school
    user.save()
    record = StaffRecord.objects.create(
        school=school, user=user, name=username.title(), role=staff_role)
    row, _ = StaffPermission.objects.get_or_create(staff=record)
    for field in perms:
        setattr(row, field, True)
    row.save()
    return user


class RequisitionFlowTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Kitchen Flow Academy")
        _subscription(self.school)
        self.chef = _staff("flow_chef", "School Chef", self.school,
                           ["can_access_erp"])
        self.manager = _staff("flow_store", "Store Manager", self.school,
                              ["can_access_erp"])
        self.item = StoreItem.objects.create(
            school=self.school, name="Rice", category="kitchen",
            quantity=Decimal("0"), reorder_level=Decimal("5"),
            unit_value=Decimal("150"), unit="kg")
        # 30 kg in the store, bought in at 150/kg.
        StorePurchase.objects.create(
            school=self.school, item=self.item, quantity=Decimal("30"),
            unit_cost=Decimal("150"))

    # ── helpers ─────────────────────────────────────────────────────────
    def _login(self, user):
        client = self.client_class()
        client.force_login(user)
        return client

    def _available(self):
        return stock_totals(self.school)[self.item.pk]["available"]

    def _open(self):
        return KitchenRequisition.objects.get(school=self.school)

    # ── the walk ────────────────────────────────────────────────────────
    def test_chef_requests_store_approves_and_issues(self):
        chef = self._login(self.chef)
        store = self._login(self.manager)

        # 1. The chef opens the kitchen and files a request for 8 kg of rice.
        listing = chef.get(reverse("module_erp:dashboard"),
                           {"section": "kitchen", "tab": "requisitions"})
        self.assertEqual(listing.status_code, 200)
        # The store item the chef is about to ask for is in the form's picker.
        self.assertContains(listing, f'<option value="{self.item.pk}"')
        created = chef.post(reverse("module_erp:kitchen_requisition_new"), {
            "date": date.today().isoformat(),
            "meal": "lunch",
            "note": "Lunch for the boarders",
            "item_1": self.item.pk,
            "qty_1": "8",
        })
        self.assertEqual(created.status_code, 302)
        request = self._open()
        self.assertEqual(request.status, "awaiting_approval")
        self.assertEqual(request.requested_by, self.chef)
        self.assertEqual(request.lines.count(), 1)
        self.assertEqual(request.lines.first().requested_qty, Decimal("8.00"))

        detail_url = reverse("module_erp:kitchen_requisition_detail",
                             args=[request.pk])
        detail = chef.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Awaiting approval")

        # 2. The request lands on the store manager's desk.
        board = store.get(reverse("module_erp:store_dashboard"))
        self.assertEqual(board.status_code, 200)
        self.assertContains(board, request.number)
        self.assertContains(
            board, reverse("module_erp:kitchen_requisition_approve",
                           args=[request.pk]))

        # 3. The store manager approves at the requested quantity.
        approved = store.post(
            reverse("module_erp:kitchen_requisition_approve", args=[request.pk]),
            {"approved_%s" % request.lines.first().pk: "8"})
        self.assertEqual(approved.status_code, 302)
        request.refresh_from_db()
        self.assertEqual(request.status, "ready_to_issue")
        self.assertEqual(request.decided_by, self.manager)
        self.assertEqual(request.lines.first().approved_qty, Decimal("8.00"))
        # Approval alone must not move stock.
        self.assertEqual(self._available(), Decimal("30"))

        # The approved request offers the store the issue action.
        ready = store.get(reverse("module_erp:kitchen_requisition_detail",
                                  args=[request.pk]))
        self.assertEqual(ready.status_code, 200)
        self.assertContains(
            ready, reverse("module_erp:kitchen_requisition_issue",
                           args=[request.pk]))

        # 4. The store manager issues it, which is when stock actually moves.
        issued = store.post(
            reverse("module_erp:kitchen_requisition_issue", args=[request.pk]))
        self.assertEqual(issued.status_code, 302)
        request.refresh_from_db()
        self.assertEqual(request.status, "received")
        self.assertEqual(request.issued_by, self.manager)
        self.assertIsNotNone(request.issued_at)
        self.assertEqual(self._available(), Decimal("22"))

        consumption = StoreConsumption.objects.filter(
            school=self.school, item=self.item, used_for="FOOD")
        self.assertEqual(consumption.count(), 1)
        self.assertEqual(consumption.first().quantity, Decimal("8.00"))
        self.assertIn(request.number, consumption.first().notes or "")

        # 5. The dashboards agree with the ledger.
        kitchen = chef.get(reverse("module_erp:dashboard"),
                           {"section": "kitchen", "tab": "requisitions"})
        self.assertEqual(kitchen.status_code, 200)
        self.assertNotContains(
            kitchen, reverse("module_erp:kitchen_requisition_approve",
                             args=[request.pk]))
        received = chef.get(reverse("module_erp:kitchen_requisition_detail",
                                    args=[request.pk]))
        self.assertContains(received, "Received")

        daily = chef.get(reverse("module_erp:dashboard"),
                         {"section": "kitchen", "tab": "today"})
        self.assertEqual(daily.status_code, 200)

        board = store.get(reverse("module_erp:store_dashboard"))
        self.assertEqual(board.status_code, 200)
        # The kitchen dashboard now sees today's food cost.
        from . import kitchen as kt
        cost = kt.today_cost(self.school, date.today())
        self.assertEqual(cost["value"], Decimal("1200.00"))
        # Work queue is empty again and the ledger holds 22 kg.
        self.assertNotContains(
            board, reverse("module_erp:kitchen_requisition_approve",
                           args=[request.pk]))
        self.assertEqual(self._available(), Decimal("22"))

    def test_menu_generated_request_only_issues_the_approved_quantity(self):
        # The chef's usual path: pick today's lunch dish and let the recipe
        # decide the quantities, then the store trims one line and issues.
        recipe = KitchenRecipe.objects.create(
            school=self.school, name="Rice and beans", meal_type="lunch",
            base_portions=100)
        recipe.ingredients.create(item=self.item, quantity=Decimal("10"))
        menu = KitchenMenu.objects.create(
            school=self.school, date=date.today(), meal="lunch",
            dish="Rice and beans", recipe=recipe, expected_students=80)

        chef = self._login(self.chef)
        chef.post(reverse("module_erp:kitchen_requisition_new"), {
            "date": date.today().isoformat(), "meal": "lunch",
            "menu": menu.pk,
        })
        request = self._open()
        line = request.lines.get()
        # 10 kg for 100 portions scaled to 80 portions.
        self.assertEqual(line.requested_qty, Decimal("8.00"))

        store = self._login(self.manager)
        store.post(reverse("module_erp:kitchen_requisition_approve",
                           args=[request.pk]),
                   {"approved_%s" % line.pk: "6"})
        request.refresh_from_db()
        self.assertEqual(request.status, "ready_to_issue")
        self.assertEqual(request.lines.get().approved_qty, Decimal("6.00"))

        store.post(reverse("module_erp:kitchen_requisition_issue",
                           args=[request.pk]))
        request.refresh_from_db()
        self.assertEqual(request.status, "received")
        self.assertEqual(self._available(), Decimal("24"))
        self.assertEqual(
            StoreConsumption.objects.get(school=self.school, item=self.item)
            .quantity, Decimal("6.00"))

    def test_chef_cannot_approve_or_issue_their_own_request(self):
        chef = self._login(self.chef)
        chef.post(reverse("module_erp:kitchen_requisition_new"), {
            "date": date.today().isoformat(), "meal": "lunch",
            "item_1": self.item.pk, "qty_1": "8",
        })
        request = self._open()
        approver = reverse("module_erp:kitchen_requisition_approve",
                           args=[request.pk])
        chef.post(approver)
        request.refresh_from_db()
        self.assertEqual(request.status, "awaiting_approval")

    def test_the_kitchen_cannot_issue_stock_to_itself(self):
        # Approving is the store's decision; issuing is the store's handover.
        # The chef must not be able to walk the rice out of the store alone.
        chef = self._login(self.chef)
        request = KitchenRequisition.objects.create(
            school=self.school, number="REQ-7800", date=date.today(),
            meal="lunch", requested_by=self.chef, status="ready_to_issue")
        request.lines.create(item=self.item, requested_qty=Decimal("8"),
                             approved_qty=Decimal("8"))
        detail = chef.get(reverse("module_erp:kitchen_requisition_detail",
                                  args=[request.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(
            detail, reverse("module_erp:kitchen_requisition_issue",
                            args=[request.pk]))
        chef.post(reverse("module_erp:kitchen_requisition_issue",
                          args=[request.pk]))
        request.refresh_from_db()
        self.assertEqual(request.status, "ready_to_issue")
        self.assertEqual(self._available(), Decimal("30"))

    def test_issue_refuses_when_the_store_ran_out(self):
        store = self._login(self.manager)
        request = KitchenRequisition.objects.create(
            school=self.school, number="REQ-7700", date=date.today(),
            meal="lunch", requested_by=self.chef, status="ready_to_issue")
        request.lines.create(item=self.item, requested_qty=Decimal("8"),
                             approved_qty=Decimal("8"))
        # The rice was issued to someone else in the meantime.
        StorePurchase.objects.create(
            school=self.school, item=self.item, quantity=Decimal("1"),
            unit_cost=Decimal("150"))
        StoreConsumption.objects.create(
            school=self.school, item=self.item, quantity=Decimal("29"),
            used_for="FOOD", notes="Someone else's kitchen day")
        response = store.post(
            reverse("module_erp:kitchen_requisition_issue", args=[request.pk]))
        self.assertEqual(response.status_code, 302)
        request.refresh_from_db()
        self.assertEqual(request.status, "ready_to_issue")
        self.assertEqual(self._available(), Decimal("2"))
