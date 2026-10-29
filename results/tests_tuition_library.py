"""Tuition Management UX/integration tests.

Covers this round's features:
  * Control Tower Tuition page renders the compact metric groups.
  * Tuition-only tenants (and tuition-only logins) land in the Tuition Room
    on sign-in — never the School Admin Dashboard.
  * Library opened from the Tuition Room stays inside the Tuition Room shell
    (shared with the school for full-school tenants, the tenant's own library
    for standalone centres) and never bounces to the school dashboard.
  * Admin Room "Tuition Room logins" creates linked tutor accounts whose
    sections are enforced by the flags.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    School, SchoolFeatureAccess, SchoolSubscription, TuitionRoomTeacher,
    TuitionTeacherAccess,
)
from .tests_tuition_security import TuitionBase, _fix_schooladmin

User = get_user_model()
TODAY = timezone.localdate()


def _paid(school):
    SchoolSubscription.objects.update_or_create(
        school=school,
        defaults={"plan_type": "paid", "is_active": True,
                  "end_date": TODAY + timedelta(days=30)},
    )


class CtTuitionRedesignTests(TuitionBase):
    def test_compact_metric_groups_render(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ct_tuition"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("tuition-kpis", html)          # page-scoped compact CSS
        self.assertIn("Customers & entitlements", html)
        self.assertIn("Scale & renewals", html)
        # all 11 metric cards still present
        for label in ("Tuition customers", "Active subscriptions", "Trials",
                      "Expired", "Suspended", "Full-school add-ons",
                      "Tuition-only centres", "Legacy access",
                      "Tuition students", "Tuition teachers",
                      "Renewals ≤ 30 days"):
            self.assertIn(label, html)


class TuitionLoginLandingTests(TuitionBase):
    def test_standalone_admin_lands_in_tuition_room(self):
        resp = self.client.post(reverse("login"), {
            "username": "tut_admin_c", "password": "x"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("tuition_dashboard"))

    def test_full_school_admin_still_lands_on_school_dashboard(self):
        resp = self.client.post(reverse("login"), {
            "username": "tut_admin_a", "password": "x"})
        self.assertEqual(resp["Location"],
                         reverse("school_admin_dashboard"))

    def test_school_teacher_landing_unchanged(self):
        resp = self.client.post(reverse("login"), {
            "username": "tut_teacher_a", "password": "x"})
        self.assertEqual(resp["Location"], reverse("teacher_dashboard"))


class AdminRoomLoginTests(TuitionBase):
    def _create_login(self, **extra):
        self.client.force_login(self.admin_a)
        payload = {"action": "create_login", "tutor_name": "New Tutor",
                   "tutor_email": "newtutor@tsa.test",
                   "username": "tut_new", "password": "secret123"}
        payload.update(extra)
        return self.client.post(reverse("tuition_admin_room"), payload)

    def test_creates_linked_tuition_only_account(self):
        resp = self._create_login()
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(username="tut_new")
        self.assertEqual(user.role, "teacher")
        self.assertEqual(user.school, self.school_a)
        tutor = TuitionRoomTeacher.objects.get(user=user)
        self.assertEqual(tutor.school, self.school_a)
        self.assertTrue(
            TuitionTeacherAccess.objects.filter(teacher=tutor).exists())
        # duplicate usernames are refused
        again = self._create_login(tutor_name="Other Tutor")
        self.assertFalse(User.objects.filter(username="tut_new").count() > 1)

    def test_created_login_lands_in_tuition_and_is_flag_gated(self):
        self._create_login()
        tutor = TuitionRoomTeacher.objects.get(
            user__username="tut_new")

        # No section flags yet → the tutor may not enter the room at all.
        self.client.logout()
        resp = self.client.post(reverse("login"), {
            "username": "tut_new", "password": "secret123"})
        self.assertEqual(resp["Location"], reverse("tuition_dashboard"))
        denied = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(denied.status_code, 302)

        # Admin grants Attendance only.
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_admin_room"), {
            f"can_attendance_{tutor.pk}": "on"})

        self.client.logout()
        self.client.force_login(User.objects.get(username="tut_new"))
        # First login is held on the change-password screen by design
        # (ForcePasswordChangeMiddleware) — complete it, which then lands
        # the tutor in the Tuition Room.
        change = self.client.post(reverse("change_password_first_login"), {
            "new_password": "tutorpass1", "confirm_password": "tutorpass1"})
        self.assertEqual(change.status_code, 302)
        self.assertEqual(change["Location"], reverse("tuition_dashboard"))
        self.assertFalse(
            User.objects.get(username="tut_new").must_change_password)
        self.assertEqual(
            self.client.get(reverse("tuition_attendance")).status_code, 200)
        # Finance stays closed — URL typing must bounce back to the room.
        denied = self.client.get(reverse("tuition_finance"))
        self.assertEqual(denied.status_code, 302)
        self.assertEqual(denied["Location"], reverse("tuition_dashboard"))


class TuitionLibraryShellTests(TuitionBase):
    """Library opened from the Tuition Room never bounces to the school."""

    def test_full_school_entry_and_navigation_keep_tuition_shell(self):
        _paid(self.school_a)
        self.client.force_login(self.admin_a)
        entry = self.client.get(reverse("tuition_library"))
        self.assertEqual(entry.status_code, 200)
        self.assertEqual(entry.context["shell_base"],
                         "results/tuition/base.html")
        # normal library navigation keeps the shell (session-sticky)
        catalog = self.client.get(reverse("module_library:catalog"))
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual(catalog.context["shell_base"],
                         "results/tuition/base.html")
        # leaving the library restores the school shell
        dash = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(dash.context["shell_base"], "base.html")
        school = self.client.get(reverse("module_library:catalog"))
        self.assertEqual(school.context["shell_base"], "base.html")

    def test_standalone_tenant_library_works_without_platform_subscription(
            self):
        SchoolSubscription.objects.filter(school=self.centre_c).update(
            plan_type="expired", is_active=False)
        self.client.force_login(self.admin_c)
        entry = self.client.get(reverse("tuition_library"))
        self.assertEqual(entry.status_code, 200)
        self.assertEqual(entry.context["shell_base"],
                         "results/tuition/base.html")
        # navigation inside the library also stays in the tuition shell
        catalog = self.client.get(reverse("module_library:catalog"))
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual(catalog.context["shell_base"],
                         "results/tuition/base.html")

    def test_tuition_sidebar_links_to_the_tuition_library(self):
        _paid(self.school_a)
        self.client.force_login(self.admin_a)
        html = self.client.get(reverse("tuition_dashboard")).content.decode()
        self.assertIn(f'href="{reverse("tuition_library")}"', html)
        self.assertNotIn(f'href="{reverse("module_library:dashboard")}"', html)

    def test_school_library_side_unaffected_for_non_tuition_entry(self):
        _paid(self.school_a)
        self.client.force_login(self.admin_a)
        school_side = self.client.get(reverse("module_library:dashboard"))
        self.assertEqual(school_side.status_code, 200)
        # school entry keeps the school shell (portal_shell's default value)
        self.assertEqual(school_side.context["shell_base"], "base.html")
