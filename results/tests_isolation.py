"""Tenant-isolation regression tests.

Every school must see only its own data. The only content shared across
schools is what Control Tower publishes platform-wide (documentation guides
and published scheme templates), never another tenant's live records.
"""
from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse

from modules.health.models import Allergy, HealthPassport

from .models import (
    School, SchoolControl, SchoolFeatureAccess, SchoolSubscription, Student,
)


class TenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Alpha Academy")
        self.school_b = School.objects.create(name="Beta Academy")

        # School creation already provisions a subscription row via signals.
        for school in (self.school_a, self.school_b):
            SchoolSubscription.objects.update_or_create(
                school=school,
                defaults={
                    "is_active": True,
                    "end_date": date.today() + timedelta(days=90),
                },
            )

        self.admin_a = self._user("admin-a", "admin", self.school_a)
        self.admin_b = self._user("admin-b", "admin", self.school_b)
        self.no_school_admin = self._user("admin-none", "admin", None)

        self.student_a = Student.objects.create(
            school=self.school_a, student_id="A/001", name="Alpha Learner",
        )
        self.student_b = Student.objects.create(
            school=self.school_b, student_id="B/001", name="Beta Learner",
        )
        self.client.force_login(self.admin_a)

    def _user(self, username, role, school):
        from django.contrib.auth import get_user_model

        return get_user_model().objects.create_user(
            username=username, password="test-password", role=role, school=school,
        )

    # ── Dashboard ────────────────────────────────────────────────────────────

    def test_admin_without_a_school_never_sees_another_schools_dashboard(self):
        self.client.force_login(self.no_school_admin)
        response = self.client.get(reverse("school_admin_dashboard"))
        self.assertRedirects(
            response, reverse("no_school"), fetch_redirect_response=False,
        )

    def test_dashboard_shows_only_the_callers_school_data(self):
        response = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Alpha Learner", body)
        self.assertNotIn("Beta Learner", body)

    def test_school_dashboard_is_not_reachable_by_guessing_another_id(self):
        forbidden = self.client.get(
            reverse("school_dashboard", args=[self.school_b.pk])
        )
        self.assertEqual(forbidden.status_code, 404)

        own = self.client.get(reverse("school_dashboard", args=[self.school_a.pk]))
        self.assertEqual(own.status_code, 200)

    # ── Control Tower only surfaces ──────────────────────────────────────────

    def test_school_admin_cannot_open_the_platform_user_directory(self):
        for name in ("user_list", "add_user"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name), follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "Beta Academy")

    def test_school_admin_cannot_delete_or_edit_another_schools_user(self):
        response = self.client.post(reverse("delete_user", args=[self.admin_b.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            type(self.admin_b).objects.filter(pk=self.admin_b.pk).exists()
        )

        response = self.client.get(reverse("edit_user", args=[self.admin_b.pk]))
        self.assertEqual(response.status_code, 302)

    def test_school_admin_cannot_change_another_schools_feature_access(self):
        response = self.client.post(
            reverse("school_feature_access", args=[self.school_b.pk]),
            {"curriculum": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            SchoolFeatureAccess.objects.filter(school=self.school_b).exists()
        )

    def test_school_admin_cannot_suspend_or_activate_schools(self):
        response = self.client.get(reverse("suspend_school", args=[self.school_b.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            SchoolControl.objects.filter(
                school=self.school_b, is_suspended=True
            ).exists()
        )

    # ── Fees / staff / exam filters leak no other tenant ─────────────────────

    def test_filters_do_not_list_other_schools(self):
        for name in ("fee_report", "teacher_history", "exam_history"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("Beta Academy", response.content.decode())

    # ── Health records ───────────────────────────────────────────────────────

    def test_health_passport_of_another_school_is_not_reachable(self):
        passport_a = HealthPassport.objects.create(
            school=self.school_a, student=self.student_a, created_by=self.admin_a,
        )
        passport_b = HealthPassport.objects.create(
            school=self.school_b, student=self.student_b, created_by=self.admin_b,
        )

        own = self.client.get(
            reverse("module_health:passport_detail", args=[passport_a.pk])
        )
        self.assertEqual(own.status_code, 200)

        forbidden = self.client.get(
            reverse("module_health:passport_detail", args=[passport_b.pk])
        )
        self.assertEqual(forbidden.status_code, 404)

    def test_school_linked_account_keeps_tower_style_role_inside_its_school(self):
        """A role name must never widen the tenant boundary.

        Health, transport, ERP and communication resolve the tenant from the
        account's school first; only a genuinely school-less Control Tower
        account reads across schools. An account created with a Control
        Tower-style role but attached to a school stays pinned to it.
        """
        branch_ceo = self._user("ceo-branch", "ceo", self.school_b)
        passport_a = HealthPassport.objects.create(
            school=self.school_a, student=self.student_a, created_by=self.admin_a,
        )

        self.client.force_login(branch_ceo)
        response = self.client.get(
            reverse("module_health:passport_detail", args=[passport_a.pk])
        )
        self.assertEqual(response.status_code, 404)

    # ── Audit analytics ──────────────────────────────────────────────────────

    def test_audit_analytics_are_control_tower_only(self):
        for name, args in (
            ("audit_overview", []),
            ("audit_school_detail", [self.school_b.pk]),
            ("audit_user_timeline", [self.admin_b.pk]),
        ):
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=args))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.url, reverse("activity_log"))

    def test_audit_school_csv_of_another_school_is_refused(self):
        response = self.client.get(
            reverse("audit_school_csv", args=[self.school_b.pk])
        )
        self.assertEqual(response.status_code, 302)

    # ── Messaging ────────────────────────────────────────────────────────────

    def test_conversation_of_another_school_is_not_reachable(self):
        from modules.communication.models import Conversation

        foreign = Conversation.objects.create(
            school=self.school_b, title="Beta staff room",
            conversation_type="group", created_by=self.admin_b,
        )
        response = self.client.get(
            reverse("module_communication:conversation_detail", args=[foreign.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            foreign.messages.exists()
        )

    # ── Control Tower dashboard ──────────────────────────────────────────────

    def test_control_tower_dashboard_still_renders_for_platform_owner(self):
        from django.contrib.auth import get_user_model

        owner = get_user_model().objects.create_superuser(
            username="platform-owner", password="test-password",
            email="owner@example.test",
        )
        self.client.force_login(owner)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Alpha Academy", body)
        self.assertIn("Beta Academy", body)

    def test_health_child_record_of_another_school_cannot_be_deleted(self):
        passport_b = HealthPassport.objects.create(
            school=self.school_b, student=self.student_b, created_by=self.admin_b,
        )
        allergy_b = Allergy.objects.create(
            passport=passport_b, allergy_type="food", description="Peanuts",
        )

        response = self.client.post(
            reverse("module_health:allergy_delete", args=[allergy_b.pk])
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Allergy.objects.filter(pk=allergy_b.pk).exists())
