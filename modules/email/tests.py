"""Tests for the email channel module.

Covers: recipient dedupe, idempotent payment receipts, feature-flag hiding,
provider-failure isolation (chat/SMS/payments never break), tenant isolation,
and chat regression (message_send works untouched).
"""
from unittest import mock

from django.test import TestCase

from modules.communication.models import Conversation, ConversationMember, Message
from results.models import Fee, Invoice, School, SchoolClass, StaffRecord, Student, User

from .models import (
    EmailLog, EmailOutbox, EmailSettings, EmailSuppression, SchoolEmailSettings,
)
from . import services


class EmailTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Email Academy")
        cls.other_school = School.objects.create(name="Other Academy")
        cls.admin = User.objects.create_user(
            username="emailadmin", password="pass12345", role="admin", school=cls.school,
        )
        cls.teacher_user = User.objects.create_user(
            username="emailteacher", password="pass12345", role="teacher", school=cls.school,
        )
        cls.klass = SchoolClass.objects.create(school=cls.school, name="Grade 4A")
        cls.student_a = Student.objects.create(
            school=cls.school, name="Alice Wanjiku", student_class=cls.klass,
            student_id="EA-001",
            parent_name="Grace Wanjiku",
            father_email="grace@example.com", mother_email="mary@example.com",
        )
        cls.student_b = Student.objects.create(
            school=cls.school, name="Brian Wanjiku", student_class=cls.klass,
            student_id="EA-002",
            parent_name="Grace Wanjiku",
            father_email="grace@example.com",  # same parent as Alice (sibling)
        )
        cls.other_student = Student.objects.create(
            school=cls.other_school, name="Zawadi Other", student_id="OA-001",
            parent_name="Other Parent", father_email="other@example.com",
        )
        cls.staff = StaffRecord.objects.create(
            school=cls.school, name="Bob Staff", role="Teacher", email="bob@example.com",
        )

    def setUp(self):
        EmailSettings.objects.all().delete()
        EmailLog.objects.all().delete()
        EmailSuppression.objects.all().delete()
        SchoolEmailSettings.objects.all().delete()
        self.settings_row = EmailSettings.objects.create(
            provider="smtp", smtp_host="smtp.test.local", channel_enabled=True,
        )
        self.settings_row.set_smtp_username("user")
        self.settings_row.set_smtp_password("secret")
        self.settings_row.save()
        SchoolEmailSettings.objects.create(school=self.school, email_enabled=True)
        SchoolEmailSettings.objects.create(school=self.other_school, email_enabled=True)


class FeatureFlagTests(EmailTestBase):
    def test_disabled_globally_hides_channel(self):
        self.settings_row.channel_enabled = False
        self.settings_row.save()
        self.assertFalse(services.email_enabled_for(self.school))

    def test_disabled_per_school_hides_channel(self):
        SchoolEmailSettings.objects.filter(school=self.school).update(email_enabled=False)
        self.assertFalse(services.email_enabled_for(self.school))
        self.assertTrue(services.email_enabled_for(self.other_school))

    def test_unconfigured_provider_disables_channel(self):
        self.settings_row.smtp_host = ""  # simulate missing host on the solo row
        self.settings_row.save()
        self.assertFalse(services.email_enabled_for(self.school))


class DedupeTests(EmailTestBase):
    def test_sibling_deduplication(self):
        students = Student.objects.filter(school=self.school)
        recipients = services.parent_emails_for_students(students)
        emails = [r[0] for r in recipients]
        self.assertEqual(sorted(emails), ["grace@example.com", "mary@example.com"])
        # Sibling names merged onto the shared address
        grace = next(r for r in recipients if r[0] == "grace@example.com")
        self.assertIn("Alice Wanjiku", grace[2])
        self.assertIn("Brian Wanjiku", grace[2])

    def test_bulk_queue_creates_one_log_per_unique_email(self):
        created = services.queue_bulk(
            school=self.school, sender=self.admin, audience="students_all",
            audience_id=None, subject="Hello", body="Body",
        )
        self.assertEqual(len(created), 2)  # grace + mary (deduped)
        to_emails = {c.to_email for c in created}
        self.assertEqual(to_emails, {"grace@example.com", "mary@example.com"})

    def test_tenant_isolation(self):
        created = services.queue_bulk(
            school=self.school, sender=self.admin, audience="students_all",
            audience_id=None, subject="Hi", body="Body",
        )
        to_emails = {c.to_email for c in created}
        self.assertNotIn("other@example.com", to_emails)  # other school's parent excluded

    def test_suppressed_email_excluded(self):
        EmailSuppression.objects.create(email="grace@example.com", reason="hard_bounce")
        preview = services.recipients_preview(self.school, "students_all")
        self.assertEqual([r[0] for r in preview["recipients"]], ["mary@example.com"])


class IdempotencyTests(EmailTestBase):
    def test_duplicate_payment_key_creates_single_log(self):
        log1, created1 = services.enqueue_email(
            school=self.school, sender=None, to_email="g@example.com",
            subject="s", body="b", source="payment",
            idempotency_key="payreceipt-1-100",
        )
        log2, created2 = services.enqueue_email(
            school=self.school, sender=None, to_email="g@example.com",
            subject="s", body="b", source="payment",
            idempotency_key="payreceipt-1-100",
        )
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(log1.pk, log2.pk)
        self.assertEqual(EmailLog.objects.filter(idempotency_key="payreceipt-1-100").count(), 1)

    def test_payment_confirmation_idempotent_key_format(self):
        invoice = Invoice.objects.create(school=self.school, student=self.student_a)
        fee = Fee.objects.create(
            school=self.school, student=self.student_a, invoice=invoice,
            amount=1500, payment_method="M-Pesa",
        )
        log = services.queue_payment_confirmation(fee)
        self.assertIsNotNone(log)
        self.assertEqual(log.idempotency_key, f"payreceipt-{self.school.pk}-{fee.pk}")
        # Same fee again → same log (webhook retry scenario)
        log2 = services.queue_payment_confirmation(fee)
        self.assertEqual(log.pk, log2.pk)


class ProviderIsolationTests(EmailTestBase):
    def test_provider_failure_marks_failed_and_does_not_raise(self):
        log, _ = services.enqueue_email(
            school=self.school, sender=self.admin, to_email="g@example.com",
            subject="s", body="b", skip_flag_check=True,
        )
        EmailOutbox.objects.create(email_log=log)
        with mock.patch("modules.email.services.send_email", side_effect=services.EmailProviderError("down")):
            with mock.patch("modules.email.services._effective_settings") as eff:
                platform = EmailSettings.get_solo()
                eff.return_value = (platform, {"from_name": "x", "from_email": "f@e.com", "reply_to": ""})
                sent, failed = services.process_outbox(limit=5)
        log.refresh_from_db()
        self.assertEqual(sent, 0)
        self.assertEqual(log.attempts, 1)
        self.assertIn("down", log.error)
        # First failure → still queued for retry (3 attempts with backoff)
        self.assertEqual(log.status, "queued")

    def test_send_inline_failure_returns_false(self):
        log, _ = services.enqueue_email(
            school=self.school, sender=self.admin, to_email="g@example.com",
            subject="s", body="b", skip_flag_check=True,
        )
        with mock.patch("modules.email.services.send_email", side_effect=services.EmailProviderError("boom")):
            with mock.patch("modules.email.services._effective_settings") as eff:
                platform = EmailSettings.get_solo()
                eff.return_value = (platform, {"from_name": "x", "from_email": "f@e.com", "reply_to": ""})
                ok = services.send_inline(log)
        self.assertFalse(ok)
        log.refresh_from_db()
        self.assertEqual(log.status, "failed")


class ChatRegressionTests(EmailTestBase):
    def test_message_send_untouched_when_email_off(self):
        self.settings_row.channel_enabled = False
        self.settings_row.save()
        conv = Conversation.objects.create(school=self.school, created_by=self.admin)
        ConversationMember.objects.create(conversation=conv, user=self.admin)
        ConversationMember.objects.create(conversation=conv, user=self.teacher_user)
        self.client.login(username="emailadmin", password="pass12345")
        response = self.client.post(
            f"/modules/communication/conversation/{conv.pk}/send/",
            {"content": "hello team", "send_sms": "on", "send_email": "on"},
        )
        self.assertIn(response.status_code, (200, 302))
        self.assertEqual(Message.objects.filter(conversation=conv).count(), 1)
        self.assertEqual(EmailLog.objects.count(), 0)  # flag off → no email attempt

    def test_chat_saves_even_when_email_provider_explodes(self):
        conv = Conversation.objects.create(school=self.school, created_by=self.admin)
        ConversationMember.objects.create(conversation=conv, user=self.admin)
        ConversationMember.objects.create(conversation=conv, user=self.teacher_user)
        self.client.login(username="emailadmin", password="pass12345")
        with mock.patch("modules.email.services.process_outbox", side_effect=RuntimeError("provider exploded")):
            response = self.client.post(
                f"/modules/communication/conversation/{conv.pk}/send/",
                {"content": "chat must survive", "send_email": "on"},
            )
        self.assertIn(response.status_code, (200, 302))
        self.assertEqual(Message.objects.filter(conversation=conv, content="chat must survive").count(), 1)


class EnqueueFilteringTests(EmailTestBase):
    def test_invalid_email_rejected(self):
        log, created = services.enqueue_email(
            school=self.school, sender=None, to_email="not-an-email",
            subject="s", body="b", skip_flag_check=True,
        )
        self.assertIsNone(log)
        self.assertFalse(created)

    def test_flag_off_blocks_unless_transactional(self):
        SchoolEmailSettings.objects.filter(school=self.school).update(email_enabled=False)
        log, created = services.enqueue_email(
            school=self.school, sender=None, to_email="g@example.com",
            subject="s", body="b",
        )
        self.assertIsNone(log)  # marketing send blocked

        # Transactional (payment) send still allowed with skip_flag_check
        log2, created2 = services.enqueue_email(
            school=self.school, sender=None, to_email="g@example.com",
            subject="s", body="b", source="payment", skip_flag_check=True,
        )
        self.assertIsNotNone(log2)
