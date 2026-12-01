"""Kitchen console: menu → requisition → store ledger.

The kitchen asks; the store approves and issues. These tests pin that contract:
requisition numbers, stock never going negative, the shortfall purchase order,
and the seven tabs rendering on the caller's own school.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import (
    School, StaffPermission, StaffRecord, StoreConsumption, StoreItem, StorePurchase,
)

from . import kitchen as kt
from .models import (
    KitchenApprovalSetting, KitchenMealService, KitchenMenu, KitchenRecipe,
    KitchenRecipeIngredient, KitchenRequisition, KitchenRequisitionLine,
    KitchenWasteLog, PurchaseOrder,
)

User = get_user_model()


def kitchen_url(tab="", **params):
    url = f"{reverse('module_erp:dashboard')}?section=kitchen"
    if tab:
        url += f"&tab={tab}"
    for key, value in params.items():
        url += f"&{key}={value}"
    return url


def make_user(school, username, *, role="staff", erp=True):
    user = User.objects.create_user(
        username=username, email=f"{username}@x.test", password="x", role=role)
    user.school = school
    user.save()
    if role == "staff":
        record = StaffRecord.objects.create(
            school=school, user=user, name=username.title(), role="Store Keeper",
            email=user.email)
        perm = StaffPermission.objects.get(staff=record)
        perm.can_access_erp = erp
        perm.save()
        record.refresh_from_db()
    return user


class KitchenBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Kitchen Academy")
        self.other_school = School.objects.create(name="Other Academy")
        self.admin = make_user(self.school, "kitchen_admin", role="admin")
        self.store_keeper = make_user(self.school, "store_keeper")
        self.client.force_login(self.admin)

        self.maize = StoreItem.objects.create(
            school=self.school, name="Maize flour", category="kitchen",
            unit="kg", unit_value=Decimal("60"))
        self.beans = StoreItem.objects.create(
            school=self.school, name="Beans", category="kitchen",
            unit="kg", unit_value=Decimal("110"))
        self.oil = StoreItem.objects.create(
            school=self.school, name="Cooking oil", category="kitchen",
            unit="litre", unit_value=Decimal("280"), is_consumable=True)
        for item, qty in ((self.maize, "62"), (self.beans, "22"), (self.oil, "0")):
            StorePurchase.objects.create(
                school=self.school, item=item, quantity=Decimal(qty),
                unit_cost=item.unit_value)

        self.recipe = KitchenRecipe.objects.create(
            school=self.school, name="Ugali and beans", meal_type="lunch",
            base_portions=100)
        KitchenRecipeIngredient.objects.create(
            recipe=self.recipe, item=self.maize, quantity=Decimal("15"))
        KitchenRecipeIngredient.objects.create(
            recipe=self.recipe, item=self.beans, quantity=Decimal("10"))
        KitchenRecipeIngredient.objects.create(
            recipe=self.recipe, item=self.oil, quantity=Decimal("2"))

        self.today = timezone.localdate()
        self.menu = KitchenMenu.objects.create(
            school=self.school, date=self.today, meal="lunch",
            dish="Ugali, beans and sukuma wiki", recipe=self.recipe,
            expected_students=400, expected_staff=12)
        self.req = KitchenRequisition.objects.create(
            school=self.school, number="REQ-0001", menu=self.menu,
            date=self.today, meal="lunch", requested_by=self.store_keeper,
            status="awaiting_approval")
        self.line_maize = KitchenRequisitionLine.objects.create(
            requisition=self.req, item=self.maize, requested_qty=Decimal("62"))
        self.line_beans = KitchenRequisitionLine.objects.create(
            requisition=self.req, item=self.beans, requested_qty=Decimal("40"))
        self.line_oil = KitchenRequisitionLine.objects.create(
            requisition=self.req, item=self.oil, requested_qty=Decimal("10"))


class KitchenTabsTests(KitchenBase):
    def test_every_kitchen_tab_renders(self):
        for tab in ("today", "menu", "requisitions", "meals", "recipes", "waste", "reports"):
            with self.subTest(tab=tab):
                resp = self.client.get(kitchen_url(tab))
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, "Kitchen")

    def test_tab_labels_and_header_actions(self):
        resp = self.client.get(kitchen_url("today"))
        for label in ("Today", "Menu planner", "Requisitions", "Meals served",
                      "Recipes", "Waste log", "Reports"):
            self.assertContains(resp, label)
        self.assertContains(resp, "+ Log meals")
        self.assertContains(resp, "+ New requisition")

    def test_requisition_tab_shows_badge_and_rows(self):
        resp = self.client.get(kitchen_url("requisitions"))
        self.assertContains(resp, "REQ-0001")
        self.assertContains(resp, "Awaiting approval")
        self.assertEqual(resp.context["erp_tab_badges"]["requisitions"], 1)

    def test_today_shows_menu_and_stock_watch(self):
        resp = self.client.get(kitchen_url("today"))
        self.assertContains(resp, "Ugali, beans and sukuma wiki")
        self.assertContains(resp, "Maize flour")
        self.assertEqual(resp.context["kitchen"]["awaiting_count"], 1)
        self.assertGreaterEqual(resp.context["kitchen"]["short_week"], 1)

    def test_other_school_data_is_not_shown(self):
        foreign = StoreItem.objects.create(
            school=self.other_school, name="Foreign rice", category="kitchen", unit="kg")
        resp = self.client.get(kitchen_url("recipes"))
        self.assertNotContains(resp, "Foreign rice")


class RequisitionFlowTests(KitchenBase):
    def test_create_from_menu_scales_the_recipe(self):
        self.client.force_login(self.store_keeper)
        resp = self.client.post(reverse("module_erp:kitchen_requisition_new"), {
            "date": self.today.isoformat(), "meal": "lunch", "menu": self.menu.pk,
        })
        self.assertEqual(resp.status_code, 302)
        new = KitchenRequisition.objects.exclude(pk=self.req.pk).get()
        self.assertEqual(new.number, "REQ-0002")
        self.assertEqual(new.lines.count(), 3)
        maize = new.lines.get(item=self.maize)
        # 412 portions of a 100-portion recipe → 15 × 4.12 = 61.8 kg
        self.assertEqual(maize.requested_qty, Decimal("61.80"))

    def test_approving_above_stock_is_rejected(self):
        response = self.client.post(
            reverse("module_erp:kitchen_requisition_approve", args=[self.req.pk]),
            {"approved_%s" % self.line_maize.pk: "62",
             "approved_%s" % self.line_beans.pk: "40",
             "approved_%s" % self.line_oil.pk: "10"},
            follow=True,
        )
        self.assertContains(response, "Cooking oil")
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "awaiting_approval")
        self.assertIsNone(self.line_oil.approved_qty)

    def test_approve_then_issue_moves_stock(self):
        self.client.post(
            reverse("module_erp:kitchen_requisition_approve", args=[self.req.pk]),
            {"approved_%s" % self.line_maize.pk: "12",
             "approved_%s" % self.line_beans.pk: "22",
             "approved_%s" % self.line_oil.pk: "0"},
        )
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "ready_to_issue")

        self.client.post(reverse("module_erp:kitchen_requisition_issue", args=[self.req.pk]))
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "received")
        # The oil line is approved at zero, so it is deliberately not issued.
        self.assertEqual(
            StoreConsumption.objects.filter(school=self.school).count(), 2)
        self.assertEqual(kt.item_available(self.maize), Decimal("50.00"))
        self.assertEqual(kt.item_available(self.beans), Decimal("0.00"))

    def test_issue_rolls_back_when_stock_disappears(self):
        self.client.post(
            reverse("module_erp:kitchen_requisition_approve", args=[self.req.pk]),
            {"approved_%s" % self.line_maize.pk: "60",
             "approved_%s" % self.line_beans.pk: "20",
             "approved_%s" % self.line_oil.pk: "0"},
        )
        # Someone else consumes the flour before the store issues.
        StoreConsumption.objects.create(
            school=self.school, item=self.maize, quantity=Decimal("20"),
            used_for="FOOD")
        self.client.post(reverse("module_erp:kitchen_requisition_issue", args=[self.req.pk]))
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "ready_to_issue")
        self.assertEqual(StoreConsumption.objects.filter(school=self.school).count(), 1)

    def test_large_requisition_needs_a_school_admin(self):
        self.line_maize.requested_qty = Decimal("400")  # 400 × 60 = 24,000
        self.line_maize.save()
        self.client.force_login(self.store_keeper)
        resp = self.client.post(
            reverse("module_erp:kitchen_requisition_approve", args=[self.req.pk]),
            follow=True,
        )
        self.assertContains(resp, "school admin")
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "awaiting_approval")

    def test_purchase_request_orders_only_the_shortfall(self):
        resp = self.client.post(
            reverse("module_erp:kitchen_requisition_purchase", args=[self.req.pk]),
            follow=True,
        )
        self.assertContains(resp, "purchase order")
        self.req.refresh_from_db()
        order = PurchaseOrder.objects.get(school=self.school)
        self.assertEqual(order.status, "draft")
        items = {i.item_name: i.quantity_ordered for i in order.items.all()}
        # Beans: 40 requested but only 22 on the shelf → 18 short.
        self.assertEqual(items, {"Beans": 18, "Cooking oil": 10})
        self.assertEqual(self.req.purchase_order_id, order.pk)

    def test_detail_page_shows_stepper_and_lines(self):
        resp = self.client.get(
            reverse("module_erp:kitchen_requisition_detail", args=[self.req.pk]))
        self.assertEqual(resp.status_code, 200)
        for label in ("Items requested", "Check before approving", "History",
                      "Requested", "Approval", "Issued by store"):
            self.assertContains(resp, label)
        self.assertContains(resp, "Cooking oil")

    def test_detail_of_another_school_is_refused(self):
        foreign_school_owner = make_user(self.other_school, "other_admin", role="admin")
        foreign_item = StoreItem.objects.create(
            school=self.other_school, name="Foreign beans", category="kitchen", unit="kg")
        foreign = KitchenRequisition.objects.create(
            school=self.other_school, number="REQ-9000", date=self.today,
            meal="lunch", requested_by=foreign_school_owner)
        resp = self.client.get(reverse("module_erp:kitchen_requisition_detail", args=[foreign.pk]))
        self.assertEqual(resp.status_code, 302)


class KitchenRecordsTests(KitchenBase):
    def test_meals_are_upserted_per_meal(self):
        for students in ("410", "412"):
            self.client.post(reverse("module_erp:kitchen_meals_log"), {
                "date": self.today.isoformat(), "meal": "lunch",
                "students": students, "staff": "14", "boarders": "0",
            })
        self.assertEqual(KitchenMealService.objects.filter(school=self.school).count(), 1)
        service = KitchenMealService.objects.get(school=self.school)
        self.assertEqual(service.students, 412)
        self.assertEqual(service.total_served, 426)

    def test_menu_plan_updates_the_same_slot(self):
        self.client.post(reverse("module_erp:kitchen_menu_plan"), {
            "date": self.today.isoformat(), "meal": "lunch",
            "dish": "Rice and cabbage stew", "students": "412", "staff": "14",
        })
        self.assertEqual(
            KitchenMenu.objects.filter(school=self.school, date=self.today, meal="lunch").count(), 1)
        self.assertEqual(
            KitchenMenu.objects.get(school=self.school, date=self.today, meal="lunch").dish,
            "Rice and cabbage stew")

    def test_recipe_with_ingredients(self):
        resp = self.client.post(reverse("module_erp:kitchen_recipe_add"), {
            "name": "Uji and bread", "meal_type": "breakfast", "base_portions": "100",
            "item[]": [str(self.maize.pk), str(self.oil.pk)],
            "quantity[]": ["8", "1.5"],
        })
        self.assertEqual(resp.status_code, 302)
        recipe = KitchenRecipe.objects.get(school=self.school, name="Uji and bread")
        self.assertEqual(recipe.base_portions, 100)
        self.assertEqual(recipe.ingredients.count(), 2)
        self.assertEqual(recipe.ingredients.get(item=self.oil).quantity_for(50), Decimal("0.75"))

    def test_waste_records_a_value_from_the_store_price(self):
        self.client.post(reverse("module_erp:kitchen_waste_add"), {
            "date": self.today.isoformat(), "item": self.maize.pk,
            "quantity": "2", "reason": "spoiled",
        })
        entry = KitchenWasteLog.objects.get(school=self.school)
        self.assertEqual(entry.estimated_value, Decimal("120.00"))
        self.assertEqual(entry.unit, "kg")

    def test_budget_and_reports(self):
        resp = self.client.post(reverse("module_erp:kitchen_budget_set"), {
            "academic_year": str(self.today.year), "term": "Term 2", "amount": "100000",
        })
        self.assertEqual(resp.status_code, 302)
        resp = self.client.get(kitchen_url("reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "100,000")

    def test_csv_exports(self):
        for kind in ("requisitions", "waste", "consumption"):
            with self.subTest(kind=kind):
                resp = self.client.get(
                    reverse("module_erp:kitchen_export", args=[kind]))
                self.assertEqual(resp.status_code, 200)
                self.assertIn("text/csv", resp["Content-Type"])

    def test_store_keeper_without_erp_cannot_open_the_kitchen(self):
        blocked = make_user(self.school, "no_erp", erp=False)
        self.client.force_login(blocked)
        resp = self.client.get(kitchen_url("today"))
        self.assertEqual(resp.status_code, 302)

    def test_meal_chart_scales_to_the_busiest_day(self):
        KitchenMealService.objects.create(
            school=self.school, date=self.today, meal="lunch",
            students=400, staff=20)
        chart = kt.week_meal_chart(self.school, self.today)
        today_row = [row for row in chart if row["date"] == self.today][0]
        # Bars scale to the busiest day's total (400 students + 20 staff).
        self.assertEqual(today_row["students_pct"], 95)
        self.assertEqual(today_row["staff_pct"], 4)


class ApproverRoutingTests(KitchenBase):
    """The school admin names the desk that approves kitchen requisitions."""

    def _approve_url(self):
        return reverse("module_erp:kitchen_requisition_approve", args=[self.req.pk])

    def test_school_admin_assigns_an_approver(self):
        self.client.force_login(self.admin)
        resp = self.client.get(kitchen_url("requisitions"))
        self.assertContains(resp, "Who approves requisitions")
        self.client.post(
            reverse("module_erp:kitchen_approvers_set"),
            {"approvers": [self.store_keeper.pk]}, follow=True,
        )
        setting = KitchenApprovalSetting.objects.get(school=self.school)
        self.assertEqual(
            list(setting.approvers.values_list("id", flat=True)),
            [self.store_keeper.pk],
        )

    def test_named_approver_approves_and_others_cannot(self):
        setting = KitchenApprovalSetting.objects.create(school=self.school)
        setting.approvers.set([self.store_keeper])

        outsider = make_user(self.school, "outsider")
        self.client.force_login(outsider)
        resp = self.client.post(self._approve_url(), follow=True)
        self.assertContains(resp, "approvers your school admin")
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "awaiting_approval")

        self.client.force_login(self.store_keeper)
        self.client.post(self._approve_url(), {
            "approved_%s" % self.line_maize.pk: "12",
            "approved_%s" % self.line_beans.pk: "22",
            "approved_%s" % self.line_oil.pk: "0",
        })
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "ready_to_issue")

    def test_only_a_school_admin_can_change_approvers(self):
        self.client.force_login(self.store_keeper)
        self.client.post(
            reverse("module_erp:kitchen_approvers_set"),
            {"approvers": [self.store_keeper.pk]}, follow=True,
        )
        self.assertFalse(
            KitchenApprovalSetting.objects.filter(school=self.school).exists())


class KitchenNavigationTests(KitchenBase):
    """Buttons must land where they say they will."""

    def test_requisition_links_open_the_detail_page(self):
        detail = reverse("module_erp:kitchen_requisition_detail", args=[self.req.pk])
        resp = self.client.get(kitchen_url("requisitions"))
        self.assertContains(resp, detail)
        resp = self.client.get(kitchen_url("today"))
        self.assertContains(resp, detail)

    def test_decisions_redirect_back_to_the_requisition(self):
        resp = self.client.post(
            reverse("module_erp:kitchen_requisition_approve", args=[self.req.pk]),
            {"approved_%s" % self.line_maize.pk: "12",
             "approved_%s" % self.line_beans.pk: "22",
             "approved_%s" % self.line_oil.pk: "0"},
        )
        self.assertRedirects(
            resp, reverse("module_erp:kitchen_requisition_detail", args=[self.req.pk]),
            fetch_redirect_response=False,
        )

    def test_today_buttons_move_the_menu_forward(self):
        url = f"{reverse('module_erp:kitchen_menu_plan')}?menu_id={self.menu.pk}&status=preparing"
        resp = self.client.post(url)
        self.assertRedirects(
            resp, kitchen_url("today"), fetch_redirect_response=False)
        self.menu.refresh_from_db()
        self.assertEqual(self.menu.status, "preparing")

        url = f"{reverse('module_erp:kitchen_menu_plan')}?menu_id={self.menu.pk}&status=served"
        self.client.post(url)
        self.menu.refresh_from_db()
        self.assertEqual(self.menu.status, "served")
        self.assertEqual(self.menu.served_portions, self.menu.expected_portions)
