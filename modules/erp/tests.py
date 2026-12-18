"""Tests for the merged ERP & Operations module (Assets + ERP).

Covers the Stage-1 wiring contract: the legacy asset URLs keep working, the
sidebar shows exactly one entry for every permission combination, each
section enforces its own grant, and the shared asset-value figure is the same
everywhere.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse

from results.models import (
    Asset, AssetAssignment, MaintenanceSchedule, School, SchoolFeatureAccess,
    Staff, StaffPermission, StaffRecord, StoreItem, StorePurchase,
)
from results.utils.assets import format_kes

from .models import ExitRequest, PurchaseOrder, StaffPerformanceReview, Supplier

User = get_user_model()


def _erp(section="", tab=""):
    url = reverse("module_erp:dashboard")
    params = []
    if section:
        params.append(f"section={section}")
    if tab:
        params.append(f"tab={tab}")
    return f"{url}?{'&'.join(params)}" if params else url


def make_staff(school, username, *, assets=False, erp=False, hr=False):
    """A non-admin login backed by a StaffPermission row."""
    user = User.objects.create_user(
        username=username, email=f"{username}@x.test", password="x", role="staff")
    user.school = school
    user.save()
    record = StaffRecord.objects.create(
        school=school, user=user, name=username.replace("_", " ").title(),
        role="Support Staff", email=user.email)
    perm = StaffPermission.objects.get(staff=record)
    perm.can_manage_assets = assets
    perm.can_access_erp = erp
    perm.can_manage_hr = hr
    perm.save()
    # The record cached the permission row when it was created, so drop that
    # cache before the new grant is read back.
    record.refresh_from_db()
    return user


class MergeTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Merge Academy")
        self.other_school = School.objects.create(name="Other School")
        self.admin = User.objects.create_user(
            username="merge_admin", email="a@x.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.laptop = Asset.objects.create(
            school=self.school, asset_id="AST-001", name="Staff laptop",
            category="laptop", purchase_cost=Decimal("120000"),
            current_value=Decimal("90000"), status="available")
        self.van = Asset.objects.create(
            school=self.school, asset_id="AST-002", name="School van",
            category="vehicle", purchase_cost=Decimal("2500000"),
            current_value=Decimal("1800000"), status="assigned")
        self.foreign_asset = Asset.objects.create(
            school=self.other_school, asset_id="AST-999", name="Other school truck",
            category="vehicle", purchase_cost=Decimal("99"), current_value=Decimal("99"))
        self.supplier = Supplier.objects.create(
            school=self.school, name="Nairobi Books Ltd", category="books")
        self.foreign_supplier = Supplier.objects.create(
            school=self.other_school, name="Foreign Supplier", category="other")
        self.po = PurchaseOrder.objects.create(
            school=self.school, supplier=self.supplier, order_date=date(2026, 2, 1),
            created_by=self.admin, status="submitted")
        self.client.force_login(self.admin)


class LegacyAssetUrlTests(MergeTestBase):
    def test_asset_dashboard_redirects_into_the_assets_section(self):
        resp = self.client.get(reverse("asset_dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], _erp("assets", "register"))

    def test_asset_posts_still_work_and_land_on_their_tab(self):
        # add
        resp = self.client.post(reverse("add_asset"), {
            "asset_id": "AST-003", "name": "Projector", "category": "projector",
            "purchase_cost": "60000", "current_value": "60000",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], _erp("assets", "register"))
        asset = Asset.objects.get(school=self.school, asset_id="AST-003")

        # edit
        resp = self.client.post(reverse("edit_asset", args=[asset.pk]), {
            "asset_id": "AST-003", "name": "Projector (HD)", "category": "projector",
            "purchase_cost": "60000", "current_value": "55000", "status": "available",
        })
        self.assertEqual(resp["Location"], _erp("assets", "register"))
        asset.refresh_from_db()
        self.assertEqual(asset.name, "Projector (HD)")

        # assign
        resp = self.client.post(reverse("assign_asset", args=[asset.pk]), {
            "assigned_to_name": "Jane Doe", "date_assigned": "2026-02-10",
        })
        self.assertEqual(resp["Location"], _erp("assets", "assignments"))
        asset.refresh_from_db()
        self.assertEqual(asset.status, "assigned")
        self.assertEqual(asset.assignments.count(), 1)

        # return
        resp = self.client.post(reverse("return_asset", args=[asset.pk]), {})
        self.assertEqual(resp["Location"], _erp("assets", "assignments"))
        asset.refresh_from_db()
        self.assertEqual(asset.status, "available")

        # maintenance add
        resp = self.client.post(reverse("add_maintenance", args=[asset.pk]), {
            "maintenance_type": "Bulb replacement", "scheduled_date": "2026-03-01",
        })
        self.assertEqual(resp["Location"], _erp("assets", "maintenance"))
        asset.refresh_from_db()
        self.assertEqual(asset.status, "under_maintenance")
        job = MaintenanceSchedule.objects.get(asset=asset)

        # maintenance complete
        resp = self.client.post(reverse("complete_maintenance", args=[job.pk]), {})
        self.assertEqual(resp["Location"], _erp("assets", "maintenance"))
        job.refresh_from_db()
        self.assertEqual(job.status, "completed")

        # delete
        resp = self.client.post(reverse("delete_asset", args=[asset.pk]), {})
        self.assertEqual(resp["Location"], _erp("assets", "register"))
        self.assertFalse(Asset.objects.filter(pk=asset.pk).exists())


class SidebarEntryTests(MergeTestBase):
    """One merged sidebar entry for every permission combination.

    The school-admin sidebar renders for admins, whose ERP/Assets visibility is
    trimmed by the CEO feature matrix — so the four combinations are driven by
    SchoolFeatureAccess. Staff grants feed the same ``sidebar_perms`` keys
    (asserted separately) and gate the module itself in the access tests.
    """

    def _sidebar(self, *, assets=True, erp=True):
        SchoolFeatureAccess.objects.update_or_create(
            school=self.school, defaults={"assets": assets, "erp": erp})
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def _assert_single_entry(self, body):
        self.assertEqual(body.count(f'href="{reverse("module_erp:dashboard")}"'), 1)
        self.assertEqual(body.count(f'href="{reverse("module_locked", args=["erp"])}"'), 0)
        # The old Asset Management link is gone everywhere.
        self.assertEqual(body.count(f'href="{reverse("asset_dashboard")}"'), 0)

    def _assert_locked(self, body):
        self.assertEqual(body.count(f'href="{reverse("module_erp:dashboard")}"'), 0)
        self.assertEqual(body.count(f'href="{reverse("module_locked", args=["erp"])}"'), 1)
        self.assertEqual(body.count(f'href="{reverse("asset_dashboard")}"'), 0)

    def test_assets_only(self):
        self._assert_single_entry(self._sidebar(assets=True, erp=False))

    def test_erp_only(self):
        self._assert_single_entry(self._sidebar(assets=False, erp=True))

    def test_both_grants(self):
        self._assert_single_entry(self._sidebar(assets=True, erp=True))

    def test_neither_grant_shows_one_locked_link(self):
        self._assert_locked(self._sidebar(assets=False, erp=False))

    def test_staff_grants_feed_the_same_sidebar_keys(self):
        from results.views import _sidebar_perms

        assets_only = make_staff(self.school, "sb_assets", assets=True)
        erp_only = make_staff(self.school, "sb_erp", erp=True)
        self.assertTrue(_sidebar_perms(assets_only)["assets"])
        self.assertFalse(_sidebar_perms(assets_only)["erp"])
        self.assertTrue(_sidebar_perms(erp_only)["erp"])
        self.assertFalse(_sidebar_perms(erp_only)["assets"])


class SectionAccessTests(MergeTestBase):
    def test_assets_only_user_opens_assets_and_is_denied_operations(self):
        user = make_staff(self.school, "assets_scope", assets=True)
        self.client.force_login(user)
        self.assertEqual(
            self.client.get(_erp("assets", "register")).status_code, 200)
        self.assertEqual(
            self.client.get(_erp("assets", "depreciation")).status_code, 200)
        for section, tab in [("procurement", "suppliers"),
                             ("procurement", "purchase-orders"),
                             ("inventory", "stock-alerts")]:
            resp = self.client.get(_erp(section, tab))
            self.assertEqual(resp.status_code, 302, f"{section}:{tab}")

    def test_ops_only_user_opens_operations_and_is_denied_assets(self):
        user = make_staff(self.school, "ops_scope", erp=True)
        self.client.force_login(user)
        for section, tab in [("procurement", "suppliers"),
                             ("procurement", "purchase-orders"),
                             ("inventory", "stock-alerts")]:
            self.assertEqual(
                self.client.get(_erp(section, tab)).status_code, 200,
                f"{section}:{tab}")
        for tab in ("register", "assignments", "maintenance", "depreciation"):
            resp = self.client.get(_erp("assets", tab))
            self.assertEqual(resp.status_code, 302, tab)

    def test_user_without_either_grant_gets_no_module(self):
        self.client.force_login(make_staff(self.school, "no_scope"))
        resp = self.client.get(reverse("module_erp:dashboard"))
        self.assertEqual(resp.status_code, 302)

    def test_nav_only_lists_allowed_sections(self):
        self.client.force_login(make_staff(self.school, "nav_assets", assets=True))
        body = self.client.get(reverse("module_erp:dashboard")).content.decode()
        self.assertIn("Assets", body)
        self.assertNotIn(f'href="{_erp("procurement", "suppliers")}"', body)
        self.assertNotIn(f'href="{_erp("inventory", "stock-alerts")}"', body)


class OverviewTests(MergeTestBase):
    def test_asset_total_value_is_identical_everywhere(self):
        expected = Asset.objects.filter(school=self.school).aggregate(
            total=Sum("current_value"))["total"]
        resp = self.client.get(reverse("module_erp:dashboard"))
        self.assertEqual(resp.context["asset_summary"]["current_value"], expected)
        self.assertContains(resp, format_kes(expected))
        # Depreciation tab reads the same asset base.
        dep = self.client.get(_erp("assets", "depreciation"))
        self.assertEqual(
            set(dep.context["all_assets"].values_list("pk", flat=True)),
            set(Asset.objects.filter(school=self.school).values_list("pk", flat=True)))

    def test_kes_format_has_no_ksh_variants(self):
        for url in [reverse("module_erp:dashboard"),
                    _erp("assets", "register"), _erp("assets", "depreciation"),
                    _erp("procurement", "suppliers"),
                    _erp("procurement", "purchase-orders"),
                    _erp("inventory", "stock-alerts")]:
            body = self.client.get(url).content.decode()
            self.assertNotIn("KSh", body, url)
            self.assertNotIn("Ksh", body, url)
        self.assertContains(self.client.get(reverse("module_erp:dashboard")),
                            format_kes(Decimal("1890000")))

    def test_hides_kpis_the_user_cannot_open(self):
        self.client.force_login(make_staff(self.school, "kpi_assets", assets=True))
        body = self.client.get(reverse("module_erp:dashboard")).content.decode()
        self.assertIn("Total assets", body)
        self.assertNotIn("Active suppliers", body)

        self.client.force_login(make_staff(self.school, "kpi_ops", erp=True))
        body = self.client.get(reverse("module_erp:dashboard")).content.decode()
        self.assertIn("Active suppliers", body)
        self.assertNotIn("Total assets", body)

    def test_needs_attention_and_quick_access_are_wired(self):
        resp = self.client.get(reverse("module_erp:dashboard"))
        self.assertContains(resp, "Needs attention")
        self.assertContains(resp, "1 purchase order")
        self.assertContains(resp, reverse("store_dashboard"))
        self.assertContains(resp, reverse("hr_dashboard"))
        self.assertContains(resp, reverse("accounting_dashboard"))
        # The old Asset Management quick-access chip is gone; assets are a nav
        # section instead.
        self.assertNotContains(resp, f'href="{reverse("asset_dashboard")}"')


class TenantIsolationTests(MergeTestBase):
    def test_lists_only_show_the_users_school(self):
        body = self.client.get(_erp("assets", "register")).content.decode()
        self.assertIn("AST-001", body)
        self.assertNotIn("AST-999", body)

        body = self.client.get(_erp("procurement", "suppliers")).content.decode()
        self.assertIn("Nairobi Books Ltd", body)
        self.assertNotIn("Foreign Supplier", body)

        body = self.client.get(_erp("procurement", "purchase-orders")).content.decode()
        self.assertIn(self.po.po_number, body)

    def test_overview_counts_are_scoped_to_the_school(self):
        resp = self.client.get(reverse("module_erp:dashboard"))
        self.assertEqual(resp.context["asset_summary"]["count"], 2)
        self.assertEqual(resp.context["kpi_ops"][0]["value"], 1)

    def test_foreign_rows_cannot_be_edited_or_deleted(self):
        """A guessed id from another school is a 404 on every write route."""
        foreign_po = PurchaseOrder.objects.create(
            school=self.other_school, supplier=self.foreign_supplier,
            order_date=date(2026, 2, 1), created_by=self.admin, status="draft")
        for url, payload in (
            (reverse("module_erp:supplier_edit", args=[self.foreign_supplier.pk]),
             {"name": "Hijacked"}),
            (reverse("module_erp:supplier_delete", args=[self.foreign_supplier.pk]), {}),
            (reverse("module_erp:po_detail", args=[foreign_po.pk]), {}),
            (reverse("module_erp:po_approve", args=[foreign_po.pk]), {}),
            (reverse("module_erp:po_cancel", args=[foreign_po.pk]), {}),
            (reverse("module_erp:depreciation_calculate"),
             {"asset_id": self.foreign_asset.pk}),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, payload).status_code, 404)
        self.foreign_supplier.refresh_from_db()
        self.assertEqual(self.foreign_supplier.name, "Foreign Supplier")
        foreign_po.refresh_from_db()
        self.assertEqual(foreign_po.status, "draft")

    def test_write_routes_enforce_the_erp_grant(self):
        nobody = make_staff(self.school, "erp_nobody", assets=False, erp=False)
        self.client.force_login(nobody)
        resp = self.client.post(
            reverse("module_erp:supplier_edit", args=[self.supplier.pk]),
            {"name": "Renamed"},
        )
        self.assertEqual(resp.status_code, 302)
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.name, "Nairobi Books Ltd")

    def test_school_less_account_sees_no_erp(self):
        orphan = User.objects.create_user(
            username="orphan_admin", email="o@x.test", password="x", role="admin")
        self.client.force_login(orphan)
        resp = self.client.get(_erp("assets", "register"))
        self.assertEqual(resp.status_code, 302)
        # The school-guard middleware sends the account away before the module
        # (or any school's rows) can render.
        self.assertTrue(
            "/no-school/" in resp["Location"] or "/login/" in resp["Location"],
            resp["Location"],
        )


class ErpSectionContentTests(MergeTestBase):
    def setUp(self):
        super().setUp()
        alice = User.objects.create_user(
            username="alice", email="alice@x.test", password="x", role="teacher",
            first_name="Alice", last_name="Teacher")
        alice.school = self.school
        alice.save()
        staff_record = StaffRecord.objects.create(
            user=alice, school=self.school, name="Alice Teacher", role="Teacher",
            email="alice@x.test")
        self.staff = staff_record
        self.review = StaffPerformanceReview.objects.create(
            school=self.school, staff=staff_record, review_period="Term 1 2026",
            overall_rating=4, reviewed_by=self.admin)
        self.exit_request = ExitRequest.objects.create(
            school=self.school, staff=staff_record, exit_type="resignation",
            requested_exit_date=date(2026, 4, 30), reason="Relocation")

    def test_people_section_is_gone_and_exits_live_in_hr(self):
        # ERP & Operations is stock and assets; People moved to HR & Payroll,
        # so the old section no longer opens (and is not in the nav).
        self.assertEqual(self.client.get(_erp("people", "exits")).status_code, 302)
        body = self.client.get(reverse("module_erp:dashboard")).content.decode()
        self.assertNotIn(">People<", body)
        self.assertNotIn("section=people", body)
        # The same exit requests are the HR workspace's register.
        resp = self.client.get(reverse("hr_workspace_slug", args=["exits"]))
        self.assertContains(resp, "Relocation")
        self.assertContains(resp, "Alice Teacher")
        # Reviews moved to HR & Payroll too; ERP no longer offers the tab.
        self.assertNotIn("Performance Reviews", body)
        self.assertNotIn("tab=reviews", body)

    def test_dashboard_staff_list_uses_the_staff_registry(self):
        response = self.client.get(reverse("module_erp:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.staff, list(response.context["staff_list"]))

    def test_po_detail_renders_inside_the_shell(self):
        resp = self.client.get(reverse("module_erp:po_detail", args=[self.po.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "ERP &amp; Operations")
        self.assertContains(resp, self.po.po_number)

    def test_asset_assignments_and_maintenance_tabs_render(self):
        AssetAssignment.objects.create(
            asset=self.laptop, assigned_to_name="Jane Doe", date_assigned=date(2026, 1, 5))
        MaintenanceSchedule.objects.create(
            asset=self.van, maintenance_type="Service", scheduled_date=date(2026, 5, 1))
        self.assertContains(self.client.get(_erp("assets", "assignments")), "Jane Doe")
        self.assertContains(self.client.get(_erp("assets", "maintenance")), "Service")


class KitchenSectionTests(MergeTestBase):
    """The Kitchen tab reads the store ledger and never another school's."""

    def setUp(self):
        super().setUp()
        self.flour = StoreItem.objects.create(
            school=self.school, name="Maize flour", category="kitchen",
            unit="kg", unit_value=Decimal("60"), reorder_level=Decimal("20"))
        StorePurchase.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("12"),
            unit_cost=Decimal("60"))
        StoreItem.objects.create(
            school=self.other_school, name="Foreign flour", category="kitchen",
            unit="kg", unit_value=Decimal("60"))

    def test_every_kitchen_tab_renders(self):
        for tab in ("today", "menu", "requisitions", "meals", "recipes", "waste", "reports"):
            with self.subTest(tab=tab):
                response = self.client.get(_erp("kitchen", tab))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Kitchen")

    def test_kitchen_stock_shows_units_and_hides_other_schools(self):
        resp = self.client.get(_erp("kitchen", "today"))
        body = resp.content.decode()
        self.assertIn("Maize flour", body)
        names = [item.name for item in resp.context["kitchen_items"]]
        self.assertIn("Maize flour", names)
        self.assertNotIn("Foreign flour", names)
        rows = {row["item"].name: row for row in resp.context["kitchen"]["rows"]}
        self.assertEqual(rows["Maize flour"]["available_display"], "12 kg")
        self.assertEqual(rows["Maize flour"]["target_display"], "20 kg")

    def test_kitchen_tab_requires_the_erp_grant(self):
        self.client.force_login(make_staff(self.school, "kitchen_assets", assets=True))
        self.assertEqual(self.client.get(_erp("kitchen", "today")).status_code, 302)

    def test_low_stock_is_counted_on_the_console(self):
        StorePurchase.objects.create(
            school=self.school, item=self.flour, quantity=Decimal("2"),
            unit_cost=Decimal("60"))
        resp = self.client.get(_erp("kitchen", "today"))
        self.assertContains(resp, "Needs attention")
        self.assertContains(resp, "Maize flour")
        self.assertEqual(resp.context["kitchen"]["low_count"], 1)


class HrPerformanceReviewsTests(MergeTestBase):
    """Performance reviews are an HR & Payroll feature, not an ERP one."""

    def setUp(self):
        super().setUp()
        self.hr_user = User.objects.create_user(
            username="hr_alice", email="hr.alice@x.test", password="x",
            role="teacher", first_name="Alice", last_name="Teacher")
        self.hr_user.school = self.school
        self.hr_user.save()
        self.staff = StaffRecord.objects.create(
            user=self.hr_user, school=self.school, name="Alice Teacher",
            role="Teacher", email="hr.alice@x.test")
        self.review = StaffPerformanceReview.objects.create(
            school=self.school, staff=self.staff, review_period="Term 1 2026",
            overall_rating=4, reviewed_by=self.admin)

    def test_page_lists_reviews_and_is_reachable_from_hr(self):
        resp = self.client.get(reverse("hr_performance_reviews"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Term 1 2026")
        self.assertContains(resp, "Alice Teacher")
        self.assertContains(resp, reverse("hr_dashboard"))
        # The HR shell links the page from its dashboard and sub-sidebar.
        self.assertContains(self.client.get(reverse("hr_dashboard")),
                            reverse("hr_performance_reviews"))

    def test_page_requires_hr_permission(self):
        self.client.force_login(make_staff(self.school, "no_hr_grant"))
        self.assertEqual(
            self.client.get(reverse("hr_performance_reviews")).status_code, 302)

    def test_add_edit_and_delete_from_hr(self):
        resp = self.client.post(reverse("hr_review_add"), {
            "staff_id": self.staff.pk, "review_period": "Term 2 2026",
            "overall_rating": "5", "review_date": "2026-06-30",
            "strengths": "Great with parents",
        })
        self.assertEqual(resp.status_code, 302)
        created = StaffPerformanceReview.objects.get(
            staff=self.staff, review_period="Term 2 2026")
        self.assertEqual(created.school, self.school)
        self.assertEqual(created.overall_rating, 5)

        resp = self.client.post(reverse("hr_review_edit", args=[created.pk]), {
            "overall_rating": "3", "strengths": "Steady",
            "staff_acknowledged": "on",
        })
        self.assertEqual(resp.status_code, 302)
        created.refresh_from_db()
        self.assertEqual(created.overall_rating, 3)
        self.assertTrue(created.staff_acknowledged)

        resp = self.client.post(reverse("hr_review_delete", args=[created.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(
            StaffPerformanceReview.objects.filter(pk=created.pk).exists())

    def test_reviews_are_scoped_to_the_school(self):
        other_user = User.objects.create_user(
            username="foreign_teacher", email="foreign@x.test", password="x",
            role="teacher", first_name="Foreign", last_name="Teacher")
        other_staff = StaffRecord.objects.create(
            user=other_user, school=self.other_school, name="Foreign Teacher",
            role="Teacher", email="foreign@x.test")
        StaffPerformanceReview.objects.create(
            school=self.other_school, staff=other_staff,
            review_period="Term 1 2026", overall_rating=2, reviewed_by=self.admin)
        body = self.client.get(reverse("hr_performance_reviews")).content.decode()
        self.assertIn("Alice Teacher", body)
        self.assertNotIn("Foreign Teacher", body)
        self.assertEqual(
            self.client.post(reverse("hr_review_delete",
                                     args=[StaffPerformanceReview.objects.get(
                                         staff=other_staff).pk])).status_code, 403)
