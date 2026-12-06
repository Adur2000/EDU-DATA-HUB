"""School groups: one plan and one payment covering many campuses."""

from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse

from . import groups as group_engine
from .forms import CustomUserCreationForm
from .models import (
    School,
    SchoolFeatureAccess,
    SchoolGroup,
    SchoolSubscription,
    Student,
    SubscriptionPlan,
    Teacher,
    User,
)
from .plans import apply_plan_to_school, seed_default_plans


class GroupBase(TestCase):
    def setUp(self):
        seed_default_plans()
        self.ceo = User.objects.create_user(
            username="groupceo", password="pass", role="ceo",
            is_superuser=True)
        self.group = SchoolGroup.objects.create(
            name="Riverside Group", group_type="chain")
        self.school_a = School.objects.create(name="Riverside Alpha")
        self.school_b = School.objects.create(name="Riverside Beta")
        self.school_c = School.objects.create(name="Riverside Gamma")
        self.plan = SubscriptionPlan.objects.get(plan_type="group_starter")

    def attach(self, group=None, *schools):
        group = group or self.group
        for school in schools:
            group_engine.attach_school(group, school)

    def login_ceo(self):
        self.client.force_login(self.ceo)


class GroupPlanCatalogTests(GroupBase):
    def test_group_plans_seeded_with_school_allowance(self):
        self.assertEqual(self.plan.audience, "group")
        self.assertEqual(self.plan.max_schools, 3)
        self.assertEqual(self.plan.schools_display, "3")

    def test_school_plan_cannot_be_assigned_to_a_group(self):
        school_plan = SubscriptionPlan.objects.get(plan_type="starter")
        with self.assertRaises(group_engine.GroupPlanError):
            group_engine.validate_plan_for_group(school_plan, self.group)

    def test_group_plan_never_reaches_a_standalone_school(self):
        with self.assertRaises(ValueError):
            apply_plan_to_school(self.plan, self.school_a)


class GroupPaymentTests(GroupBase):
    def setUp(self):
        super().setUp()
        self.attach(self.group, self.school_a, self.school_b)

    def test_payment_unlocks_every_school_in_the_group(self):
        group_engine.apply_plan_to_group(
            self.plan, self.group, amount_paid=45000,
            payment_reference="MPESA123", updated_by=self.ceo)

        self.group.refresh_from_db()
        self.assertEqual(self.group.status, "active")
        self.assertEqual(self.group.last_payment_reference, "MPESA123")
        self.assertTrue(self.group.is_valid())

        for school in (self.school_a, self.school_b):
            sub = SchoolSubscription.objects.get(school=school)
            self.assertEqual(sub.plan, self.plan)
            self.assertTrue(sub.is_active)
            access = SchoolFeatureAccess.objects.get(school=school)
            self.assertTrue(access.students)
            self.assertTrue(access.transport)
            # Grouped schools are never billed the group price a second time.
            from .models import SchoolBillingConfig
            billing = SchoolBillingConfig.objects.get(school=school)
            self.assertEqual(billing.subscription_fee, 0)

    def test_plan_allowance_is_a_hard_cap_on_campuses(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_c)  # 3 of 3 allowed
        fourth = School.objects.create(name="Riverside Delta")
        with self.assertRaises(group_engine.GroupPlanError):
            group_engine.attach_school(self.group, fourth)
        self.assertIsNone(fourth.group_id)

    def test_school_joining_a_live_group_is_unlocked_immediately(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        group_engine.attach_school(self.group, self.school_c)
        sub = SchoolSubscription.objects.get(school=self.school_c)
        self.assertEqual(sub.plan, self.plan)
        self.assertTrue(sub.is_valid())

    def test_detaching_keeps_the_schools_own_records(self):
        group_engine.detach_school(self.group, self.school_a)
        self.school_a.refresh_from_db()
        self.assertIsNone(self.school_a.group_id)
        self.assertTrue(
            SchoolSubscription.objects.filter(school=self.school_a).exists())


class GroupAdminAccountTests(GroupBase):
    def test_group_admin_requires_a_group(self):
        form = CustomUserCreationForm(data={
            "username": "director", "email": "d@example.com",
            "password1": "Str0ngPass!23", "password2": "Str0ngPass!23",
            "role": "group_admin", "school_group": "",
        })
        self.assertFalse(form.is_valid())

    def test_group_admin_is_scoped_to_its_group_and_lands_on_the_console(self):
        form = CustomUserCreationForm(data={
            "username": "director", "email": "director@example.com",
            "password1": "Str0ngPass!23", "password2": "Str0ngPass!23",
            "role": "group_admin", "school_group": self.group.pk,
        })
        self.assertTrue(form.is_valid(), form.errors)
        director = form.save()
        self.assertEqual(director.role, "group_admin")
        self.assertEqual(director.school_group, self.group)
        self.assertIsNone(director.school_id)

        from .portal_views import _home_for_role_live
        self.assertEqual(_home_for_role_live(director), "group_console")

        self.client.force_login(director)
        response = self.client.get(reverse("group_console"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Riverside Group")


class GroupControlTowerTests(GroupBase):
    def test_create_group_from_the_control_tower(self):
        self.login_ceo()
        response = self.client.post(reverse("ct_groups"), {
            "name": "Lakeside Network", "group_type": "network",
            "plan_id": self.plan.pk,
        })
        created = SchoolGroup.objects.get(name="Lakeside Network")
        self.assertRedirects(
            response, reverse("ct_group_detail", args=[created.pk]))
        # A paid group plan applied at creation is active straight away.
        self.assertEqual(created.status, "active")
        self.assertEqual(created.plan, self.plan)
        self.assertIsNotNone(created.end_date)
        self.assertTrue(created.code.startswith("GRP"))

    def test_group_pages_and_settings_render(self):
        self.attach(self.group, self.school_a)
        self.login_ceo()
        for url in (reverse("ct_groups"),
                    reverse("ct_group_detail", args=[self.group.pk]),
                    reverse("add_school"),
                    reverse("add_user"),
                    reverse("settings")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
        detail = self.client.get(
            reverse("ct_group_detail", args=[self.group.pk]))
        # The group's plan allowance and its member school are both shown.
        self.assertContains(detail, "Riverside Alpha")
        self.assertContains(detail, "Group Starter")

    def test_activating_a_plan_on_the_group_page_unlocks_schools(self):
        self.attach(self.group, self.school_a)
        self.login_ceo()
        response = self.client.post(
            reverse("ct_group_detail", args=[self.group.pk]),
            {"action": "assign_plan", "plan_id": self.plan.pk,
             "amount_paid": "45000", "payment_reference": "BANK-9",
             "start_date": date.today().isoformat(),
             "end_date": (date.today() + timedelta(days=120)).isoformat()})
        self.assertEqual(response.status_code, 302)
        self.group.refresh_from_db()
        self.assertEqual(self.group.plan, self.plan)
        sub = SchoolSubscription.objects.get(school=self.school_a)
        self.assertEqual(sub.plan, self.plan)

    def test_add_school_page_refuses_a_school_beyond_the_allowance(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a, self.school_b, self.school_c)
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Epsilon", "group_id": self.group.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(School.objects.filter(name="Riverside Epsilon").exists())

    def test_add_school_defaults_to_standalone(self):
        self.attach(self.group, self.school_a)
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Standalone",
            "school_scope": "standalone",
            "group_id": self.group.pk,  # ignored for a standalone customer
        })
        self.assertEqual(response.status_code, 302)
        created = School.objects.get(name="Riverside Standalone")
        self.assertIsNone(created.group_id)
        self.assertIsNotNone(SchoolSubscription.objects.get(
            school=created).plan_id)

    def test_add_school_can_join_a_group_explicitly(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a)
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Delta",
            "school_scope": "group", "group_id": self.group.pk,
        })
        self.assertEqual(response.status_code, 302)
        created = School.objects.get(name="Riverside Delta")
        self.assertEqual(created.group_id, self.group.pk)
        sub = SchoolSubscription.objects.get(school=created)
        self.assertEqual(sub.plan, self.plan)

    def test_add_school_as_group_requires_a_group(self):
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Orphan", "school_scope": "group",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            School.objects.filter(name="Riverside Orphan").exists())

    def test_portfolio_shows_every_group_in_one_place(self):
        from decimal import Decimal

        from modules.billing.models import LedgerEntry

        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a, self.school_b)
        Student.objects.create(
            school=self.school_a, student_id="PA-1", name="Alpha One")
        Student.objects.create(
            school=self.school_b, student_id="PB-1", name="Beta Two")
        Teacher.objects.create(
            school=self.school_a, full_name="Teacher One")
        LedgerEntry.create_double_entry(
            group=self.group, debit_account="cash_mpesa",
            credit_account="revenue", amount=Decimal("45000"),
            reference_type="subscription", reference_id="x",
            transaction_id="TX-PORT-1")

        self.login_ceo()
        response = self.client.get(reverse("ct_groups"))
        self.assertContains(response, "Group Portfolio")
        self.assertContains(response, self.group.name)
        self.assertContains(response, "Group Starter")
        portfolio = response.context["portfolio"]
        self.assertEqual(portfolio["groups"], 1)
        self.assertEqual(portfolio["schools"], 2)
        self.assertEqual(portfolio["students"], 2)
        self.assertEqual(portfolio["teachers"], 1)
        self.assertEqual(portfolio["revenue"], Decimal("45000"))

    def test_group_console_is_not_reachable_for_a_group_less_login(self):
        teacher = User.objects.create_user(
            username="plainteacher", password="pass", role="teacher",
            school=self.school_a)
        self.client.force_login(teacher)
        response = self.client.get(reverse("group_console"))
        self.assertEqual(response.status_code, 302)
