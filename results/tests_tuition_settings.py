"""Tuition Room → Settings: sidebar countdown, subscription payment, methods.

Covers the tenant-admin surface added on top of the existing money stack:
the plan/days-left card under the sidebar logo, paying the platform through
the same SubscriptionInvoice + PaymentOrchestrator path the school admin's
Payment Settings page uses, and the centre's own client payment methods.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    School,
    SchoolFeatureAccess,
    SchoolSubscription,
    Teacher,
    TeacherPermission,
    TuitionEntitlement,
    TuitionRoomTeacher,
    TuitionTeacherAccess,
)

User = get_user_model()
TODAY = timezone.localdate()


def _fix_schooladmin(user, school):
    profile = getattr(user, "schooladmin", None)
    if profile is not None and profile.school_id != school.pk:
        profile.school = school
        profile.save(update_fields=["school"])


class TuitionSettingsBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Settings Centre", code="SETC")
        SchoolFeatureAccess.objects.create(school=self.school)

        self.admin = User.objects.create_user(
            username="set_admin", email="admin@set.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        _fix_schooladmin(self.admin, self.school)

        self.tutor_user = User.objects.create_user(
            username="set_tutor", email="tutor@set.test", password="x", role="teacher")
        self.tutor_user.school = self.school
        self.tutor_user.save()
        teacher = Teacher.objects.create(
            school=self.school, full_name="Settings Tutor",
            email="tutor@set.test", user=self.tutor_user)
        perm, _ = TeacherPermission.objects.get_or_create(teacher=teacher)
        perm.can_manage_tuition = True
        perm.save(update_fields=["can_manage_tuition"])
        tutor = TuitionRoomTeacher.objects.create(
            school=self.school, name="Settings Tutor", email="tutor@set.test",
            user=self.tutor_user)
        # Attendance only — no can_admin, so Settings must stay closed.
        TuitionTeacherAccess.objects.create(teacher=tutor, can_attendance=True)


class SidebarCountdownTests(TuitionSettingsBase):
    def test_sidebar_shows_plan_and_days_left(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("tr-sub", body)
        self.assertIn("Free Trial", body)          # signal creates a trial sub
        self.assertIn("days left", body)
        self.assertIn(reverse("tuition_settings"), body)

    def test_countdown_falls_back_to_the_tuition_entitlement(self):
        """A centre with no platform subscription still sees a countdown."""
        SchoolSubscription.objects.filter(school=self.school).delete()
        TuitionEntitlement.objects.create(
            school=self.school, status="active", plan="premium",
            start_date=TODAY, end_date=TODAY + timedelta(days=5))
        self.client.force_login(self.admin)
        body = self.client.get(reverse("tuition_dashboard")).content.decode()
        self.assertIn("Tuition · Premium", body)
        self.assertIn("5 days left", body)


class SettingsPageTests(TuitionSettingsBase):
    def test_admin_sees_both_sections(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("tuition_settings"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Client payment methods")
        self.assertContains(resp, "Pay / Renew subscription")
        self.assertContains(resp, "Payment history")

    def test_tutor_without_can_admin_is_denied(self):
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_settings"))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("/tuition/settings", resp["Location"])

    def test_anonymous_is_sent_to_login(self):
        resp = self.client.get(reverse("tuition_settings"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    def test_client_payment_methods_save_for_the_tenant(self):
        from modules.payments.models import SchoolPaymentSettings

        self.client.force_login(self.admin)
        resp = self.client.post(reverse("tuition_settings"), {
            "action": "save_client_payments",
            "provider": "mpesa_daraja",
            "payments_enabled": "on",
            "paybill_number": "522522",
            "till_number": "5123456",
            "business_short_code": "400200",
            "account_reference_format": "ADM-{student_id}",
            "default_payment_description": "Tuition fees payment",
            "receipt_prefix": "BFC",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("tuition_settings"))

        row = SchoolPaymentSettings.objects.get(school=self.school)
        self.assertTrue(row.payments_enabled)
        self.assertEqual(row.paybill_number, "522522")
        self.assertEqual(row.till_number, "5123456")
        self.assertEqual(row.account_reference_format, "ADM-{student_id}")
        self.assertEqual(row.receipt_prefix, "BFC")
        self.assertEqual(row.updated_by, self.admin)

    def test_renewal_without_a_plan_explains_itself(self):
        """No plan attached → a readable message, never a broken invoice."""
        from modules.billing.models import SubscriptionInvoice

        self.client.force_login(self.admin)
        resp = self.client.post(reverse("tuition_settings"), {
            "action": "renew", "phone_number": "0712345678", "amount": "1500",
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "No subscription plan is attached")
        self.assertFalse(SubscriptionInvoice.objects.filter(school=self.school).exists())

    def test_auto_renew_toggles_off(self):
        from modules.documentation.models import SubscriptionRenewalSettings

        self.client.force_login(self.admin)
        self.client.post(reverse("tuition_settings"), {"action": "toggle_auto_renew"})
        row = SubscriptionRenewalSettings.objects.get(school=self.school)
        self.assertTrue(row.auto_renew_enabled)

        self.client.post(reverse("tuition_settings"), {"action": "toggle_auto_renew"})
        row.refresh_from_db()
        self.assertFalse(row.auto_renew_enabled)
