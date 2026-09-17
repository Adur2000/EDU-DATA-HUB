"""Tests for the SMS module.

Covers: phone normalisation, recipient deduplication, outbox queue
processing, provider failure isolation, coming-soon behaviour, payment
confirmation triggers, tenant isolation, and chat non-interference.
"""
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from results.models import Fee, Invoice, Ledger, School, SchoolClass, StaffRecord, Student, User

from .crypto import decrypt_secret, encrypt_secret
from .models import SmsLog, SmsOutbox, SmsSettings
from .services import (
    enqueue_bulk, enqueue_sms, normalize_phone, payment_confirmation_context,
    process_outbox, queue_payment_confirmation, recipients_for_students,
    render_payment_sms,
)


class SmsTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="SMS Test School")
        cls.admin = User.objects.create_user(
            username="sms-admin", password="safe-test-password", role="admin",
            school=cls.school,
        )
        cls.ceo = User.objects.create_superuser(
            username="sms-ceo", password="safe-test-password",
        )
        cls.teacher_user = User.objects.create_user(
            username="sms-teacher", password="safe-test-password", role="teacher",
            school=cls.school,
        )
        cls.class_a = SchoolClass.objects.create(school=cls.school, name="Grade 4A")
        # Three students; s1 and s2 share a parent phone (dedup case).
        cls.s1 = Student.objects.create(
            school=cls.school, student_id="ADM-2001", name="Kid One",
            parent_phone="0711000111", student_class=cls.class_a,
        )
        cls.s2 = Student.objects.create(
            school=cls.school, student_id="ADM-2002", name="Kid Two",
            parent_phone="0711000111", student_class=cls.class_a,
        )
        cls.s3 = Student.objects.create(
            school=cls.school, student_id="ADM-2003", name="Kid Three",
            parent_phone="0722000222",
        )
        cls.staff = StaffRecord.objects.create(
            school=cls.school, name="Teacher Joe", role="teacher",
            phone="0733000333",
        )
        cls.invoice = Invoice.objects.create(
            school=cls.school, student=cls.s1, term="Term 1",
            invoice_number="INV-SMS-1", tuition=Decimal("4000"),
        )
        cls.fee = Fee.objects.create(
            school=cls.school, student=cls.s1, invoice=cls.invoice,
            amount=Decimal("1500"), payment_method="M-Pesa",
            transaction_code="QK12TEST99", term="Term 1",
        )


class CryptoAndPhoneTests(SmsTestBase):
    def test_crypto_roundtrip(self):
        token = encrypt_secret("celcom-secret")
        self.assertNotIn("celcom-secret", token)
        self.assertEqual(decrypt_secret(token), "celcom-secret")

    def test_normalize_phone(self):
        self.assertEqual(normalize_phone("0711 000 111"), "254711000111")
        self.assertEqual(normalize_phone("254711000111"), "254711000111")
        self.assertEqual(normalize_phone("711000111"), "254711000111")
        self.assertEqual(normalize_phone("bogus"), "")


class RecipientTests(SmsTestBase):
    def test_dedup_shared_parent_phone(self):
        recipients = recipients_for_students([self.s1, self.s2, self.s3])
        phones = [phone for phone, _ in recipients]
        self.assertEqual(len(phones), 2)  # shared number collapses to one
        self.assertIn("254711000111", phones)
        self.assertIn("254722000222", phones)

    def test_students_without_phone_are_skipped(self):
        self.s3.parent_phone = ""
        self.s3.save()
        recipients = recipients_for_students([self.s3])
        self.assertEqual(recipients, [])

    def test_staff_recipients(self):
        from .services import recipients_for_staff

        recipients = recipients_for_staff(self.school)
        self.assertEqual([p for p, _ in recipients], ["254733000333"])


class QueueTests(SmsTestBase):
    def test_enqueue_and_process_success(self):
        settings_row = SmsSettings.get_solo()
        settings_row.is_active = True
        settings_row.set_partner_id("pid")
        settings_row.set_api_key("key")
        settings_row.set_shortcode("SHORTCODE")
        settings_row.save()

        enqueue_sms(
            school=self.school, sender=self.admin, phone="254711000111",
            recipient_name="Parent", message="Hello", source="direct",
        )
        self.assertEqual(SmsOutbox.objects.count(), 1)
        with mock.patch("modules.sms.providers.requests.post") as post:
            post.return_value.json.return_value = {"status-code": 200, "message-id": "ABC123"}
            post.return_value.raise_for_status = lambda: None
            sent, failed = process_outbox()
        self.assertEqual((sent, failed), (1, 0))
        log = SmsLog.objects.get()
        self.assertEqual(log.status, "sent")
        self.assertEqual(log.provider_message_id, "ABC123")
        self.assertEqual(SmsOutbox.objects.count(), 0)
        # Payload correctness (Celcom Africa spec)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["partnerID"], "pid")
        self.assertEqual(payload["apikey"], "key")
        self.assertEqual(payload["mobile"], "254711000111")
        self.assertEqual(payload["shortcode"], "SHORTCODE")
        self.assertEqual(payload["pass_type"], "plain")

    def test_provider_failure_isolated(self):
        settings_row = SmsSettings.get_solo()
        settings_row.is_active = True
        settings_row.set_partner_id("pid")
        settings_row.set_api_key("key")
        settings_row.set_shortcode("SC")
        settings_row.save()

        enqueue_sms(
            school=self.school, sender=self.admin, phone="254711000111",
            recipient_name="Parent", message="Hello", source="direct",
        )
        with mock.patch("modules.sms.providers.requests.post") as post:
            post.side_effect = Exception("connection refused")
            sent, failed = process_outbox()
        self.assertEqual((sent, failed), (0, 1))
        self.assertEqual(SmsLog.objects.get().status, "failed")

    def test_unconfigured_provider_skips_outbox(self):
        enqueue_sms(
            school=self.school, sender=self.admin, phone="254711000111",
            recipient_name="Parent", message="Hello", source="direct",
        )
        sent, failed = process_outbox()
        self.assertEqual((sent, failed), (0, 0))
        # Still queued for later when keys arrive.
        self.assertEqual(SmsLog.objects.get().status, "queued")


class PaymentTemplateTests(SmsTestBase):
    def test_context_and_render(self):
        context = payment_confirmation_context(self.fee)
        self.assertEqual(context["student_name"], "Kid One")
        self.assertEqual(context["amount_paid"], "1,500.00")
        # Balance mirrors the existing invoice engine's computed balance.
        self.assertEqual(context["balance"], f"{self.invoice.balance:,.2f}")
        self.assertIn("SMS Test School", render_payment_sms(context))

    def test_custom_template_placeholders(self):
        context = payment_confirmation_context(self.fee)
        text = render_payment_sms(
            context, template="{student_name} paid {amount_paid}. Receipt {receipt_no}"
        )
        self.assertIn("Kid One paid 1,500.00", text)
        self.assertIn("QK12TEST99", text)

    def test_queue_payment_confirmation_respects_toggle(self):
        log = queue_payment_confirmation(self.fee)
        self.assertIsNone(log)  # payments_enabled=False by default

        settings_row = SmsSettings.get_solo()
        settings_row.payments_enabled = True
        settings_row.is_active = True
        settings_row.set_partner_id("p")
        settings_row.set_api_key("k")
        settings_row.set_shortcode("s")
        settings_row.save()
        log = queue_payment_confirmation(self.fee)
        self.assertIsNotNone(log)
        self.assertIn(self.s1, log.students.all())


class ComposeViewTests(SmsTestBase):
    def test_admin_can_open_compose(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("module_sms:compose"))
        self.assertEqual(response.status_code, 200)

    def test_teacher_cannot_open_compose(self):
        self.client.force_login(self.teacher_user)
        response = self.client.get(reverse("module_sms:compose"))
        self.assertEqual(response.status_code, 302)

    def test_send_bulk_coming_soon_without_keys(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("module_sms:send_bulk"), {
            "audience": "parents", "message": "Test message",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertTrue(data["coming_soon"])

    def test_send_bulk_with_keys_queues_and_sends(self):
        settings_row = SmsSettings.get_solo()
        settings_row.is_active = True
        settings_row.set_partner_id("pid")
        settings_row.set_api_key("key")
        settings_row.set_shortcode("SC")
        settings_row.save()
        self.client.force_login(self.admin)
        response = self.client.post(reverse("module_sms:send_bulk"), {
            "audience": "parents", "class_id": str(self.class_a.id),
            "message": "Parents meeting Friday.",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["queued"], 1)  # class has s1+s2, dedup to 1

    def test_recipients_preview_dedup(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("module_sms:recipients_preview"),
            {"audience": "parents", "class_id": self.class_a.id},
        )
        self.assertEqual(response.json()["count"], 1)


class PaymentSmsButtonTests(SmsTestBase):
    def test_send_payment_sms_coming_soon(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("module_sms:send_payment_sms", args=[self.fee.id]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["coming_soon"])

    def test_send_payment_sms_with_keys(self):
        settings_row = SmsSettings.get_solo()
        settings_row.payments_enabled = True
        settings_row.is_active = True
        settings_row.set_partner_id("p")
        settings_row.set_api_key("k")
        settings_row.set_shortcode("s")
        settings_row.save()
        self.client.force_login(self.admin)
        with mock.patch("modules.sms.providers.requests.post") as post:
            post.return_value.json.return_value = {"status-code": 200, "message-id": "M1"}
            post.return_value.raise_for_status = lambda: None
            response = self.client.post(reverse("module_sms:send_payment_sms", args=[self.fee.id]))
        self.assertTrue(response.json()["ok"])
        log = SmsLog.objects.get(source="payment_confirmation")
        self.assertEqual(log.status, "sent")
        self.assertIn("254711000111", log.phone)

    def test_tenant_isolation(self):
        other_school = School.objects.create(name="Other School")
        other_admin = User.objects.create_user(
            username="other-admin", password="safe-test-password", role="admin",
            school=other_school,
        )
        self.client.force_login(other_admin)
        response = self.client.post(reverse("module_sms:send_payment_sms", args=[self.fee.id]))
        self.assertEqual(response.status_code, 403)


class SettingsViewTests(SmsTestBase):
    def test_ceo_can_save_settings(self):
        self.client.force_login(self.ceo)
        response = self.client.post(reverse("module_sms:settings"), {
            "partner_id": "PARTNER1", "api_key": "KEY1",
            "shortcode": "EDUHUB", "is_active": "on",
        })
        self.assertEqual(response.status_code, 302)
        settings_row = SmsSettings.get_solo()
        self.assertEqual(settings_row.partner_id, "PARTNER1")
        self.assertEqual(settings_row.api_key, "KEY1")
        self.assertNotIn("KEY1", settings_row.api_key_encrypted)

    def test_admin_cannot_open_settings(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("module_sms:settings"))
        self.assertEqual(response.status_code, 302)


class ChatNonInterferenceTests(SmsTestBase):
    def test_fee_save_with_sms_down_still_works(self):
        """The critical non-interference guarantee: a payment saves even when
        the SMS provider is misconfigured or down."""
        settings_row = SmsSettings.get_solo()
        settings_row.payments_enabled = True
        settings_row.is_active = True
        settings_row.set_partner_id("p")
        settings_row.set_api_key("k")
        settings_row.set_shortcode("s")
        settings_row.save()
        ledger_before = Ledger.objects.count()
        with mock.patch(
            "modules.sms.services.queue_payment_confirmation",
            side_effect=Exception("provider exploded"),
        ):
            fee = Fee.objects.create(
                school=self.school, student=self.s2, amount=Decimal("100"),
                payment_method="Cash", term="Term 1",
            )
        self.assertIsNotNone(fee.pk)
        self.assertEqual(Ledger.objects.count(), ledger_before + 1)
