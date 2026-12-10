"""School store tests: units, no negative stock, fixed assets, adjustments.

These cover the rules the kitchen relies on:
  * consumption never takes available stock below zero,
  * a stale read cannot oversell (the balance is re-read under a row lock),
  * fixed assets are never consumed,
  * quantities always carry their unit,
  * corrections are explicit, reasoned and audited,
  * every query and write stays inside the caller's school.
"""
from decimal import Decimal

import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import get_resolver, reverse
from django.urls.resolvers import URLPattern, URLResolver

from .desk_access import (
    OFFICE_NAMESPACES, OFFICE_PATHS, OFFICE_PREFIXES, is_office_namespace,
    is_office_path,
)
from .models import (
    AuditLog,
    School,
    SchoolSubscription,
    StaffRecord,
    StoreAdjustment,
    StoreConsumption,
    StoreItem,
    StorePurchase,
)
from .store_services import record_consumption, stock_issues

User = get_user_model()


class StoreTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Kitchen Academy")
        self.other_school = School.objects.create(name="Other Academy")

        self.admin = User.objects.create_user(
            username="store_admin", email="admin@x.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()

        self.staff = User.objects.create_user(
            username="store_staff", email="staff@x.test", password="x", role="staff")
        self.staff.school = self.school
        self.staff.save()

        self.flour = StoreItem.objects.create(
            school=self.school, name="Maize flour", category="kitchen",
            unit="kg", unit_value=Decimal("60"), reorder_level=Decimal("20"),
            is_consumable=True)
        self.oil = StoreItem.objects.create(
            school=self.school, name="Cooking oil", category="kitchen",
            unit="litre", unit_value=Decimal("300"), reorder_level=Decimal("10"),
            is_consumable=True)
        self.projector = StoreItem.objects.create(
            school=self.school, name="Projector", category="electronics",
            unit="piece", unit_value=Decimal("50000"), is_consumable=False)
        self.foreign_item = StoreItem.objects.create(
            school=self.other_school, name="Foreign beans", category="kitchen",
            unit="kg", unit_value=Decimal("90"), is_consumable=True)

        self.client.force_login(self.admin)

    def buy(self, item, quantity, unit_cost="50"):
        return StorePurchase.objects.create(
            school=item.school, item=item, quantity=Decimal(str(quantity)),
            unit_cost=Decimal(unit_cost))

    def consume(self, item, quantity, used_for="FOOD", notes=""):
        return self.client.post(reverse("add_consumption"), {
            "item": item.pk, "quantity": str(quantity),
            "used_for": used_for, "notes": notes,
        }, follow=True)


class UnitOfMeasureTests(StoreTestBase):
    def test_unit_defaults_to_piece_for_existing_rows(self):
        item = StoreItem.objects.create(
            school=self.school, name="Chalk boxes", category="bookstore")
        self.assertEqual(item.unit, "piece")
        self.assertEqual(item.qty_label(Decimal("12")), "12 piece")

    def test_inventory_and_ledgers_show_the_unit(self):
        self.buy(self.flour, 12, "60")
        StoreConsumption.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("2"),
            used_for="FOOD")

        body = self.client.get(reverse("store_dashboard")).content.decode()
        self.assertIn("12 kg", body)   # purchased
        self.assertIn("10 kg", body)   # available

    def test_add_and_edit_forms_offer_the_unit(self):
        add_page = self.client.get(reverse("store_dashboard")).content.decode()
        self.assertIn('name="unit"', add_page)
        self.assertIn('<option value="kg"', add_page)

        edit_page = self.client.get(
            reverse("edit_store_item", args=[self.flour.pk])).content.decode()
        self.assertIn('name="unit"', edit_page)
        self.assertIn("Unit of measure", edit_page)

    def test_adding_an_item_stores_its_unit(self):
        self.client.post(reverse("add_store_item"), {
            "name": "Beans", "category": "kitchen", "quantity": "40",
            "unit_value": "90", "unit": "kg", "condition": "GOOD",
            "is_consumable": "True",
        })
        self.assertEqual(
            StoreItem.objects.get(school=self.school, name="Beans").unit, "kg")


class NegativeStockTests(StoreTestBase):
    def test_over_consumption_is_rejected_with_the_available_amount(self):
        self.buy(self.flour, 59, "60")
        response = self.consume(self.flour, 60)

        self.assertContains(response, "Only 59 kg available")
        self.assertEqual(StoreConsumption.objects.count(), 0)

    def test_a_stale_read_cannot_oversell(self):
        """Two entries from the same starting balance: the second must fail."""
        self.buy(self.flour, 10, "60")
        # Both clerks read 10 kg available at the same moment.
        StoreConsumption.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("8"),
            used_for="FOOD")

        response = self.consume(self.flour, 5)

        self.assertContains(response, "Only 2 kg available")
        self.assertEqual(StoreConsumption.objects.count(), 1)

    def test_the_service_rechecks_inside_the_transaction(self):
        self.buy(self.flour, 3, "60")
        from .store_services import StockError

        StoreConsumption.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("3"),
            used_for="FOOD")
        with self.assertRaises(StockError):
            record_consumption(
                school=self.school, item_id=self.flour.pk, quantity="1",
                used_for="FOOD", user=self.admin)

    def test_stock_value_is_never_negative(self):
        self.buy(self.flour, 1, "60")
        StoreConsumption.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("5"),
            used_for="FOOD")

        response = self.client.get(reverse("store_dashboard"))
        self.assertEqual(response.context["total_value"], Decimal("0"))
        self.assertEqual(response.context["negative_count"], 1)
        self.assertContains(response, "negative stock")
        # A later sale/purchase is still possible; the warning stays visible.
        self.assertContains(response, "Negative — needs adjustment")

    def test_consumption_records_who_entered_it(self):
        self.buy(self.flour, 5, "60")
        self.consume(self.flour, 2)
        entry = StoreConsumption.objects.get()
        self.assertEqual(entry.recorded_by, self.admin)


class FixedAssetTests(StoreTestBase):
    def test_a_fixed_asset_cannot_be_consumed(self):
        self.buy(self.projector, 1, "50000")
        response = self.consume(self.projector, 1)

        self.assertContains(response, "fixed asset")
        self.assertEqual(StoreConsumption.objects.count(), 0)

    def test_fixed_assets_are_hidden_from_the_consumption_form(self):
        body = self.client.get(reverse("store_dashboard")).content.decode()
        start = body.index('id="con-item"')
        select_html = body[start:body.index("</select>", start)]
        self.assertNotIn(f'<option value="{self.projector.pk}">', select_html)
        self.assertIn(f'<option value="{self.flour.pk}">', select_html)


class AdjustmentTests(StoreTestBase):
    def test_adjustment_is_recorded_and_audited(self):
        self.buy(self.flour, 10, "60")
        response = self.client.post(reverse("store_adjustment"), {
            "item": self.flour.pk, "quantity": "-3",
            "reason": "Spoiled in the store", "notes": "Rain leak",
        }, follow=True)

        adjustment = StoreAdjustment.objects.get()
        self.assertEqual(adjustment.quantity, Decimal("-3"))
        self.assertEqual(adjustment.reason, "Spoiled in the store")
        self.assertEqual(adjustment.created_by, self.admin)

        audit = AuditLog.objects.get(model_name="StoreAdjustment")
        self.assertEqual(audit.school, self.school)
        self.assertIn("Maize flour", audit.action)
        self.assertIn("Spoiled in the store", audit.action_details)
        self.assertEqual(Decimal(audit.before["available"]), Decimal("10"))
        self.assertEqual(Decimal(audit.after["available"]), Decimal("7"))

        self.assertContains(response, "Adjustment recorded")

        dashboard = self.client.get(reverse("store_dashboard"))
        self.assertEqual(dashboard.context["negative_count"], 0)
        row = next(r for r in dashboard.context["store_data"]
                   if r["id"] == self.flour.pk)
        self.assertEqual(row["available"], Decimal("7.00"))
        self.assertEqual(row["available_display"], "7 kg")

    def test_a_reason_is_required(self):
        response = self.client.post(reverse("store_adjustment"), {
            "item": self.flour.pk, "quantity": "2", "reason": "  ",
        }, follow=True)
        self.assertContains(response, "A reason is required")
        self.assertEqual(StoreAdjustment.objects.count(), 0)

    def test_a_positive_adjustment_clears_negative_stock(self):
        self.buy(self.flour, 1, "60")
        StoreConsumption.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("4"),
            used_for="FOOD")
        self.assertEqual(stock_issues(self.school)["total"], 1)

        self.client.post(reverse("store_adjustment"), {
            "item": self.flour.pk, "quantity": "3", "reason": "Stock count",
        })
        issues = stock_issues(self.school)
        self.assertEqual(issues["negative"], [])
        self.assertEqual(issues["total"], 0)


class StockIssuesReportTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.buy(self.flour, 1, "60")
        StoreConsumption.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("4"),
            used_for="FOOD")
        StoreConsumption.objects.create(
            school=self.school, item=self.projector, quantity=Decimal("1"),
            used_for="OTHER")
        # Another school's problem must never appear here.
        StorePurchase.objects.create(
            school=self.other_school, item=self.foreign_item,
            quantity=Decimal("1"), unit_cost=Decimal("90"))
        StoreConsumption.objects.create(
            school=self.other_school, item=self.foreign_item,
            quantity=Decimal("5"), used_for="FOOD")

    def test_report_lists_bad_records_with_numbers(self):
        response = self.client.get(reverse("store_stock_issues"))
        self.assertEqual(response.status_code, 200)

        self.assertContains(response, "Maize flour")
        self.assertContains(response, "-3 kg")       # 1 bought − 4 used
        self.assertContains(response, "4 kg")        # consumed

        self.assertContains(response, "Projector")
        self.assertContains(response, "1 piece")     # asset consumption

        self.assertNotContains(response, "Foreign beans")

    def test_report_is_admin_only(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("store_stock_issues"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("store_dashboard"))

    def test_stock_issues_service_does_not_change_rows(self):
        before = list(StoreConsumption.objects.values_list("pk", "quantity"))
        stock_issues(self.school)
        after = list(StoreConsumption.objects.values_list("pk", "quantity"))
        self.assertEqual(before, after)
        self.assertEqual(StoreAdjustment.objects.count(), 0)


class TenantIsolationTests(StoreTestBase):
    def test_consumption_cannot_target_another_schools_item(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("add_consumption"), {
            "item": self.foreign_item.pk, "quantity": "1", "used_for": "FOOD",
        }, follow=True)

        self.assertContains(response, "not in this school")
        self.assertEqual(StoreConsumption.objects.count(), 0)

    def test_adjustment_cannot_target_another_schools_item(self):
        response = self.client.post(reverse("store_adjustment"), {
            "item": self.foreign_item.pk, "quantity": "5", "reason": "Correction",
        }, follow=True)

        self.assertContains(response, "not in this school")
        self.assertEqual(StoreAdjustment.objects.count(), 0)

    def test_dashboard_only_counts_the_callers_school(self):
        StorePurchase.objects.create(
            school=self.other_school, item=self.foreign_item,
            quantity=Decimal("10"), unit_cost=Decimal("90"))
        StorePurchase.objects.create(
            school=self.school, item=self.flour,
            quantity=Decimal("2"), unit_cost=Decimal("60"))

        response = self.client.get(reverse("store_dashboard"))
        self.assertEqual(response.context["total_items"], 3)
        self.assertNotContains(response, "Foreign beans")


class CampusDeskIsolationTests(TestCase):
    """A campus persona keeps its own desk and never opens another one."""

    FINANCE_PAGES = ("fee_report", "fee_structure", "add_fee",
                     "generate_invoice")

    #: Finance-only pages the audit found open to a store or kitchen login.
    FINANCE_ONLY_PAGES = ("export_defaulters_pdf",
                          "module_documentation:payment_settings",
                          "module_documentation:branding_settings")

    def setUp(self):
        self.school = School.objects.create(name="Campus Desk Academy")
        self.personas = {}
        for suffix, role in (("store", "Store Manager"),
                             ("acct", "Accountant"),
                             ("chef", "School Chef")):
            user = User.objects.create_user(
                username=f"campus_{suffix}", password="x", role="staff",
                school=self.school)
            StaffRecord.objects.create(
                user=user, school=self.school, name=role, role=role)
            self.personas[suffix] = user

    def test_store_manager_keeps_the_store_and_never_opens_finance(self):
        self.client.force_login(self.personas["store"])
        self.assertEqual(
            self.client.get(reverse("store_dashboard")).status_code, 200)

        for name in self.FINANCE_PAGES + ("accountant_dashboard",):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response["Location"],
                    reverse("module_erp:store_dashboard"))

    def test_wrong_desk_message_names_both_desks(self):
        from django.contrib.messages import get_messages

        self.client.force_login(self.personas["store"])
        response = self.client.get(reverse("fee_report"))
        self.assertEqual(response.status_code, 302)
        said = " ".join(
            str(message) for message in get_messages(response.wsgi_request))
        self.assertIn("belongs to the finance desk", said)
        self.assertIn("fees, invoices and receipts", said)
        self.assertIn("opens the store desk", said)
        self.assertIn("sent back there", said)

        self.client.force_login(self.personas["chef"])
        response = self.client.get(reverse("store_dashboard"))
        said = " ".join(
            str(message) for message in get_messages(response.wsgi_request))
        self.assertIn("belongs to the store desk", said)
        self.assertIn("opens the kitchen console", said)

    def test_accountant_keeps_finance_and_never_opens_the_store(self):
        self.client.force_login(self.personas["acct"])
        for name in self.FINANCE_PAGES + ("accountant_dashboard",):
            with self.subTest(page=name):
                self.assertEqual(
                    self.client.get(reverse(name)).status_code, 200)

        for name in ("store_dashboard", "export_store_pdf"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response["Location"], reverse("accountant_dashboard"))

    def test_store_manager_is_sent_back_from_the_finance_only_pages(self):
        self.client.force_login(self.personas["store"])
        for name in self.FINANCE_ONLY_PAGES:
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response["Location"],
                    reverse("module_erp:store_dashboard"))

    def test_chef_is_sent_back_from_the_finance_only_pages(self):
        self.client.force_login(self.personas["chef"])
        for name in self.FINANCE_ONLY_PAGES:
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response["Location"], reverse("module_erp:chef_home"))

    def test_expired_school_can_still_open_payment_settings(self):
        """The renewal page must stay open when the plan gate blocks the desk.

        PlanLimitMiddleware sends an expired school to Payment Settings and
        blocks the store and kitchen pages. If the finance gate also sent the
        reader back to its desk, the two gates would loop forever.
        """
        from datetime import date, timedelta

        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "trial", "is_active": True,
                      "end_date": date.today() - timedelta(days=10)})
        for suffix, home in (("store", "module_erp:store_dashboard"),
                             ("chef", "module_erp:chef_home")):
            with self.subTest(persona=suffix):
                self.client.force_login(self.personas[suffix])
                page = self.client.get(
                    reverse("module_documentation:payment_settings"))
                self.assertEqual(page.status_code, 200)
                # The desk home is blocked, which is why the page must open.
                blocked = self.client.get(reverse(home))
                self.assertEqual(blocked.status_code, 302)
                self.assertIn("payment-settings", blocked["Location"])

    def test_store_manager_and_chef_are_sent_back_from_pay_fees(self):
        for suffix, home in (("store", "module_erp:store_dashboard"),
                             ("chef", "module_erp:chef_home")):
            with self.subTest(persona=suffix):
                self.client.force_login(self.personas[suffix])
                response = self.client.get(
                    reverse("module_payments:parent_payment_home"))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse(home))

    def test_parent_and_student_still_open_the_pay_fees_page(self):
        for role in ("parent", "student"):
            with self.subTest(role=role):
                user = User.objects.create_user(
                    username=f"campus_{role}", password="x", role=role,
                    school=self.school)
                self.client.force_login(user)
                response = self.client.get(
                    reverse("module_payments:parent_payment_home"))
                self.assertEqual(response.status_code, 200)

    def test_chef_keeps_the_kitchen_and_opens_neither_desk(self):
        self.client.force_login(self.personas["chef"])

        for name in (("store_dashboard", "export_store_pdf", "accountant_dashboard")
                     + self.FINANCE_PAGES):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response["Location"], reverse("module_erp:chef_home"))

        # The kitchen console the chef owns stays open (a subscription gate may
        # bounce it, but never back to a sign-in page).
        kitchen = self.client.get(
            reverse("module_erp:dashboard") + "?section=kitchen&tab=today")
        self.assertIn(kitchen.status_code, (200, 302))
        if kitchen.status_code == 302:
            self.assertNotIn("/login", kitchen["Location"])


class OfficeDeskGateTests(TestCase):
    """The school office pages belong to the office, not to another desk.

    The audit found office pages open to a campus or group store manager,
    accountant and chef. Each one now sends those three logins back to their
    own desk, and the message names both desks.

    The gate resolves the URL and follows its name and app namespace, so a
    new library, alumni or boardroom page is gated without a list entry. The
    path sets remain a fallback, and the URL-conf walk below covers every
    page that carries an ID.
    """

    def setUp(self):
        self.school = School.objects.create(name="Office Gate Academy")
        self.personas = {}
        for suffix, role in (("store", "Store Manager"),
                             ("acct", "Accountant"),
                             ("chef", "School Chef")):
            user = User.objects.create_user(
                username=f"office_{suffix}", password="x", role="staff",
                school=self.school)
            StaffRecord.objects.create(
                user=user, school=self.school, name=role, role=role)
            self.personas[suffix] = user

    def _assert_sent_back(self, persona, home_name):
        self.client.force_login(self.personas[persona])
        for path in sorted(OFFICE_PATHS):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse(home_name))

    #: Detail and edit URLs under the same areas. The rows do not exist, but the
    #: middleware answers before the view, so a missing row still proves the gate.
    DETAIL_PATHS = (
        "/modules/library/book/1/",
        "/modules/library/book/1/copy/add/",
        "/modules/alumni/alumni/1/",
        "/modules/alumni/alumni/1/edit/",
        "/students/1/",
        "/school-admin/teachers/1/edit/",
    )

    def test_detail_and_edit_pages_are_sent_back(self):
        for suffix, home in (("store", "module_erp:store_dashboard"),
                             ("acct", "accountant_dashboard"),
                             ("chef", "module_erp:chef_home")):
            self.client.force_login(self.personas[suffix])
            for path in self.DETAIL_PATHS:
                with self.subTest(persona=suffix, path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response["Location"], reverse(home))

    @staticmethod
    def _concrete(pattern):
        """A requestable path from a URL pattern, with every value filled."""
        samples = {"int": "1", "slug": "sample", "str": "sample",
                   "uuid": "0" * 32}

        def swap(match):
            kind = match.group(1).split(":", 1)[0]
            return samples.get(kind, "sample")

        path = re.sub(r"<([^>]+)>", swap, str(pattern))
        return path if path.startswith("/") else "/" + path

    @classmethod
    def _office_area_paths(cls):
        """Every office URL the router knows, including pages with an ID.

        This walks the real URL conf, so a new detail or edit page under an
        office area is part of the audit without being added to a test list.
        """
        paths = set()

        def walk(patterns, prefix=""):
            for entry in patterns:
                if isinstance(entry, URLResolver):
                    walk(entry.url_patterns, prefix + str(entry.pattern))
                elif isinstance(entry, URLPattern):
                    path = cls._concrete(prefix + str(entry.pattern))
                    if "(" in path or "^" in path:
                        continue  # regex mount such as media/
                    paths.add(path)

        walk(get_resolver().url_patterns)
        office = []
        for path in sorted(paths):
            if path.startswith("/teacher/communication/"):
                continue  # private school life, open to every role
            if path.startswith(OFFICE_PREFIXES):
                office.append(path)
                continue
            try:
                from django.urls import resolve

                match = resolve(path)
            except Exception:
                continue
            if match.namespace in OFFICE_NAMESPACES:
                office.append(path)
        return office

    def test_every_office_route_with_an_id_is_gated(self):
        """Walk the URL conf, IDs included, for all three specialist logins."""
        paths = self._office_area_paths()
        self.assertIn("/modules/library/book/1/", paths)
        self.assertIn("/school-admin/students/1/edit/", paths)
        self.assertIn("/students/1/", paths)

        for suffix, home in (("store", "module_erp:store_dashboard"),
                             ("acct", "accountant_dashboard"),
                             ("chef", "module_erp:chef_home")):
            self.client.force_login(self.personas[suffix])
            for path in paths:
                with self.subTest(persona=suffix, path=path):
                    response = self.client.get(path)
                    self.assertEqual(
                        response.status_code, 302,
                        f"{path} is open to a {suffix} login")
                    self.assertEqual(response["Location"], reverse(home))

    def test_a_new_app_area_is_office_until_it_says_otherwise(self):
        """The gate must not depend on a list knowing the area first."""
        self.assertTrue(is_office_namespace("module_library"))
        self.assertTrue(is_office_namespace("brand_new_office"))
        self.assertFalse(is_office_namespace("module_erp"))
        self.assertFalse(is_office_namespace("module_payments"))

    def test_a_brand_new_office_area_is_gated_with_no_list_entry(self):
        """Prove it with a real URL area the lists never name."""
        from django.test import override_settings

        with override_settings(ROOT_URLCONF="results.tests_guard_urls"):
            path = "/brand-new-office/page/"
            self.assertTrue(is_office_path(path))

            for suffix, home in (("store", "module_erp:store_dashboard"),
                                 ("acct", "accountant_dashboard"),
                                 ("chef", "module_erp:chef_home")):
                with self.subTest(persona=suffix):
                    self.client.force_login(self.personas[suffix])
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response["Location"], reverse(home))

    def test_new_detail_page_in_an_office_app_needs_no_list_entry(self):
        """The app namespace gates a route the path list never named."""
        for path in ("/modules/library/revision/1/",
                     "/modules/alumni/alumni/1/verify/",
                     "/modules/boardroom/1/room/"):
            with self.subTest(path=path):
                self.assertTrue(is_office_path(path))

    def test_store_manager_is_sent_back_from_every_office_page(self):
        self._assert_sent_back("store", "module_erp:store_dashboard")

    def test_accountant_is_sent_back_from_every_office_page(self):
        self._assert_sent_back("acct", "accountant_dashboard")

    def test_chef_is_sent_back_from_every_office_page(self):
        self._assert_sent_back("chef", "module_erp:chef_home")

    def test_office_page_refusal_names_both_desks(self):
        from django.contrib.messages import get_messages

        self.client.force_login(self.personas["store"])
        response = self.client.get("/students/")
        said = " ".join(
            str(message) for message in get_messages(response.wsgi_request))
        self.assertIn("belongs to the school office desk", said)
        self.assertIn("opens the store desk", said)

    def test_teacher_still_opens_the_office_pages(self):
        teacher = User.objects.create_user(
            username="office_teacher", password="x", role="teacher",
            school=self.school)
        StaffRecord.objects.create(
            user=teacher, school=self.school, name="Office Teacher",
            role="Teacher")
        self.client.force_login(teacher)
        desk_homes = {reverse("module_erp:store_dashboard"),
                      reverse("module_erp:chef_home"),
                      reverse("accountant_dashboard")}
        for path in ("/students/", "/teachers/", "/modules/email/compose/",
                     "/calendar/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertNotIn(response.get("Location", ""), desk_homes)


class NoDeadDeskLinkTests(CampusDeskIsolationTests):
    """A page must not offer a link that sends the reader to another desk.

    The store and the fee desk cross-link in several templates. A persona who
    clicks such a link lands on a redirect, not on the page named by the link,
    so those links are removed or pointed at the reader's own desk.
    """

    def test_accountant_fee_page_has_no_store_or_admin_link(self):
        self.client.force_login(self.personas["acct"])
        body = self.client.get(reverse("fee_report")).content.decode()

        self.assertNotIn('/store/"', body)
        self.assertNotIn("/fees/defaulters/", body.replace(
            reverse("accountant_dashboard"), ""))
        self.assertIn(reverse("accountant_dashboard"), body)
        self.assertNotIn("/modules/communication/whatsapp/inbox/", body)

    def test_accountant_fee_page_offers_no_store_pane(self):
        self.client.force_login(self.personas["acct"])
        # The page may ask for a fee structure before it renders; whatever it
        # shows, it must not offer the store pane.
        response = self.client.get(reverse("defaulters"), follow=True)
        self.assertNotIn("Open Store Dashboard", response.content.decode())

    def test_chef_kitchen_page_offers_no_store_link(self):
        self.client.force_login(self.personas["chef"])
        response = self.client.get(
            reverse("module_erp:dashboard") + "?section=kitchen&tab=today")
        if response.status_code != 200:
            self.skipTest("kitchen console not open for this test school")

        self.assertNotIn('/store/"', response.content.decode())

    def test_store_manager_page_still_links_its_own_desk(self):
        self.client.force_login(self.personas["store"])
        response = self.client.get(reverse("store_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(reverse("export_store_pdf"), response.content.decode())
