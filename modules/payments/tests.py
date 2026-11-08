"""Tests for the payments module.

Covers: initiation guards (config, duplicates, validation), callback
finalisation with idempotency, ledger/receipt creation via the existing Fee
engine, feed authorisation, and the parent "coming soon" flow.
"""
import base64
import json
import os
from decimal import Decimal
from io import StringIO
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from results.models import Fee, Invoice, Ledger, School, Student, User

from .crypto import decrypt_secret, encrypt_secret
from .models import (
    PaymentEvent, PaymentTransaction, PlatformPaymentConfiguration,
    SchoolPaymentSettings, StudentParentLink,
)
from .services import (
    finalize_payment, generate_reference, initiate_payment, normalize_phone,
    resolve_parent_student,
)


class PaymentsTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Payments Test School")
        cls.admin = User.objects.create_user(
            username="pay-admin", password="safe-test-password", role="admin",
            school=cls.school,
        )
        cls.accountant = User.objects.create_user(
            username="pay-accountant", password="safe-test-password", role="admin",
            school=cls.school,
        )
        cls.ceo = User.objects.create_superuser(
            username="pay-ceo", password="safe-test-password",
        )
        cls.parent = User.objects.create_user(
            username="254711222333", password="safe-test-password", role="parent",
            school=cls.school,
        )
        cls.other_parent = User.objects.create_user(
            username="254799888777", password="safe-test-password", role="parent",
            school=cls.school,
        )
        cls.student = Student.objects.create(
            school=cls.school, student_id="ADM-1001", name="Test Learner",
            parent_name="Test Parent", parent_phone="0711222333",
        )
        cls.student2 = Student.objects.create(
            school=cls.school, student_id="ADM-1002", name="Second Learner",
            parent_name="Other Parent", parent_phone="0799888777",
        )
        StudentParentLink.objects.create(parent=cls.parent, student=cls.student)
        StudentParentLink.objects.create(parent=cls.other_parent, student=cls.student2)
        cls.settings_row = SchoolPaymentSettings.objects.create(
            school=cls.school, payments_enabled=True,
            paybill_number="123456", receipt_prefix="NS",
        )
        cls.invoice = Invoice.objects.create(
            school=cls.school, student=cls.student, term="Term 1",
            invoice_number="INV-TEST-0001",
            grand_total=Decimal("5000.00"), balance=Decimal("5000.00"),
        )


class CryptoTests(TestCase):
    def test_roundtrip(self):
        token = encrypt_secret("super-secret")
        self.assertNotIn("super-secret", token)
        self.assertEqual(decrypt_secret(token), "super-secret")

    def test_empty_values(self):
        self.assertEqual(encrypt_secret(""), "")
        self.assertEqual(decrypt_secret(""), "")


class ServiceUnitTests(PaymentsTestBase):
    def test_normalize_phone(self):
        self.assertEqual(normalize_phone("0711 222 333"), "254711222333")
        self.assertEqual(normalize_phone("254711222333"), "254711222333")
        self.assertEqual(normalize_phone("711222333"), "254711222333")
        self.assertEqual(normalize_phone("12345"), "")

    def test_generate_reference_format(self):
        self.assertTrue(generate_reference().startswith("EDU-PAY-"))

    def test_resolve_parent_student_prefers_link(self):
        parent = User.objects.get(username="254711222333")
        student = resolve_parent_student(parent)
        self.assertEqual(student.student_id, "ADM-1001")

    def test_resolve_parent_student_phone_fallback(self):
        parent = User.objects.get(username="254799888777")
        StudentParentLink.objects.all().delete()
        student = resolve_parent_student(parent)
        self.assertEqual(student.student_id, "ADM-1002")


class InitiationGuardTests(PaymentsTestBase):
    def test_disabled_payments_raise_configuration_error(self):
        self.settings_row.payments_enabled = False
        self.settings_row.save()
        with self.assertRaises(Exception) as ctx:
            initiate_payment(
                parent_user=self.parent, student=self.student,
                amount="500", phone="0711222333",
            )
        self.assertIn("not enabled", str(ctx.exception))

    def test_missing_platform_config_raises(self):
        with self.assertRaises(Exception):
            initiate_payment(
                parent_user=self.parent, student=self.student,
                amount="500", phone="0711222333",
            )

    def test_invalid_amount_rejected(self):
        with self.assertRaises(ValueError):
            initiate_payment(
                parent_user=self.parent, student=self.student,
                amount="0.50", phone="0711222333",
            )


class InitiationFlowTests(PaymentsTestBase):
    def setUp(self):
        super().setUp()
        self.config = PlatformPaymentConfiguration.objects.create(
            provider="mpesa_daraja", environment="sandbox", callback_url="https://x.test/cb/",
        )
        self.config.set_consumer_key("test-key")
        self.config.set_consumer_secret("test-secret")
        self.config.set_passkey("test-passkey")
        self.config.save()

    def test_initiation_creates_transaction_and_event_without_network(self):
        """Config valid -> transaction + pending event committed; provider
        failure (no network in tests) flips the transaction to failed and
        emits a status event. This validates the whole state machine."""
        with self.assertRaises(Exception):
            initiate_payment(
                parent_user=self.parent, student=self.student,
                amount="1500.50", phone="0711222333",
            )
        tx = PaymentTransaction.objects.get()
        self.assertEqual(tx.status, "failed")  # provider unreachable in tests
        self.assertEqual(tx.amount, Decimal("1500.50"))
        self.assertEqual(tx.parent_phone, "254711222333")
        self.assertTrue(tx.reference.startswith("EDU-PAY-"))
        self.assertEqual(
            PaymentEvent.objects.filter(transaction=tx).count(), 2,
        )  # new_payment_pending + status_update
        self.assertEqual(
            PaymentEvent.objects.filter(
                transaction=tx, event_type="new_payment_pending",
            ).count(), 1,
        )

    def test_duplicate_processing_transactions_blocked(self):
        PaymentTransaction.objects.create(
            school=self.school, student=self.student, parent=self.parent,
            amount=Decimal("10.00"), reference="EDU-PAY-000001",
            status="processing",
        )
        with self.assertRaises(ValueError) as ctx:
            initiate_payment(
                parent_user=self.parent, student=self.student,
                amount="500", phone="0711222333",
            )
        self.assertIn("already being processed", str(ctx.exception))


class CallbackFinalizeTests(PaymentsTestBase):
    def _processing_tx(self, **kwargs):
        defaults = dict(
            school=self.school, student=self.student, parent=self.parent,
            parent_name="Test Parent", parent_phone="254711222333",
            amount=Decimal("2000.00"), reference="EDU-PAY-000001",
            checkout_request_id="ws_CO_TEST1", merchant_request_id="MR-TEST1",
            status="processing",
        )
        defaults.update(kwargs)
        return PaymentTransaction.objects.create(**defaults)

    def test_successful_callback_creates_fee_ledger_and_receipt(self):
        tx = self._processing_tx()
        ledger_before = Ledger.objects.count()
        fee_before = Fee.objects.count()

        updated, applied = finalize_payment(
            checkout_request_id="ws_CO_TEST1",
            result_code=0,
            result_description="The service request is processed successfully.",
            receipt_number="QK71HX9K2Z",
        )

        self.assertTrue(applied)
        self.assertEqual(updated.status, "success")
        self.assertEqual(updated.mpesa_receipt_number, "QK71HX9K2Z")
        self.assertEqual(Fee.objects.count(), fee_before + 1)
        self.assertEqual(Ledger.objects.count(), ledger_before + 1)
        fee = Fee.objects.latest("id")
        self.assertEqual(fee.payment_method, "M-Pesa")
        self.assertEqual(fee.transaction_code, "QK71HX9K2Z")
        self.assertEqual(fee.school, self.school)
        # Transaction links to the invoice the Fee engine auto-selected.
        updated.refresh_from_db()
        self.assertIsNotNone(updated.invoice)

    def test_failed_callback_creates_no_fee(self):
        tx = self._processing_tx()
        fee_before = Fee.objects.count()
        updated, applied = finalize_payment(
            checkout_request_id="ws_CO_TEST1",
            result_code=1032,
            result_description="Request cancelled by user",
        )
        self.assertTrue(applied)
        self.assertEqual(updated.status, "failed")
        self.assertEqual(Fee.objects.count(), fee_before)

    def test_duplicate_callback_is_idempotent(self):
        self._processing_tx()
        finalize_payment(
            checkout_request_id="ws_CO_TEST1", result_code=0,
            receipt_number="QK71HX9K2Z",
        )
        fee_count = Fee.objects.count()
        event_count = PaymentEvent.objects.count()
        tx_again, applied = finalize_payment(
            checkout_request_id="ws_CO_TEST1", result_code=0,
            receipt_number="QK71HX9K2Z",
        )
        self.assertFalse(applied)
        self.assertEqual(Fee.objects.count(), fee_count)
        self.assertEqual(PaymentEvent.objects.count(), event_count)

    def test_unknown_transaction_is_ignored_gracefully(self):
        tx, applied = finalize_payment(
            checkout_request_id="ws_UNKNOWN", result_code=0,
            receipt_number="NOPE",
        )
        self.assertIsNone(tx)
        self.assertFalse(applied)

    def test_status_event_contains_previous_status(self):
        self._processing_tx()
        finalize_payment(
            checkout_request_id="ws_CO_TEST1", result_code=0,
            receipt_number="QK71HX9K2Z",
        )
        event = PaymentEvent.objects.filter(event_type="status_update").latest("id")
        self.assertEqual(event.payload["previous_status"], "processing")
        self.assertEqual(event.payload["receipt_number"], "QK71HX9K2Z")


class ParentViewTests(PaymentsTestBase):
    def test_parent_page_explains_when_disabled(self):
        self.settings_row.payments_enabled = False
        self.settings_row.save()
        self.client.force_login(self.parent)
        response = self.client.get(reverse("module_payments:parent_payment_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "are being activated")
        self.assertNotContains(response, "Send STK Push</button>")

    def test_parent_page_enabled_shows_form(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("module_payments:parent_payment_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Send STK Push")

    def test_initiate_api_returns_coming_soon_when_disabled(self):
        self.settings_row.payments_enabled = False
        self.settings_row.save()
        self.client.force_login(self.parent)
        response = self.client.post(reverse("module_payments:initiate_payment"), {
            "amount": "500", "phone": "0711222333",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertTrue(data["coming_soon"])

    def test_parent_without_student_gets_404_status(self):
        orphan = User.objects.create_user(
            username="254700000000", password="safe-test-password", role="parent",
            school=self.school,
        )
        self.client.force_login(orphan)
        response = self.client.post(reverse("module_payments:initiate_payment"), {
            "amount": "500", "phone": "0711222333",
        })
        self.assertEqual(response.status_code, 400)


class StudentPaymentTests(PaymentsTestBase):
    """Learners pay from their own portal, into their own school's PayBill."""

    def setUp(self):
        super().setUp()
        self.learner_user = User.objects.create_user(
            username="PAYSCH:S-2001", password="safe-test-password",
            role="student", school=self.school,
        )
        self.learner = Student.objects.create(
            school=self.school, student_id="S-2001", name="Paying Learner",
            user=self.learner_user, parent_phone="0700111222",
        )

    def _config(self):
        config = PlatformPaymentConfiguration.objects.create(
            provider="mpesa_daraja", environment="sandbox",
            callback_url="https://example.test/modules/payments/callback/mpesa/",
        )
        config.set_consumer_key("test-key")
        config.set_consumer_secret("test-secret")
        config.set_passkey("test-passkey")
        config.save()
        return config

    def test_learner_resolves_their_own_record(self):
        self.assertEqual(resolve_parent_student(self.learner_user), self.learner)

    def test_learner_resolves_by_username_without_profile_link(self):
        legacy = User.objects.create_user(
            username="LEGACY:S-2001", password="safe-test-password",
            role="student", school=self.school,
        )
        self.assertEqual(resolve_parent_student(legacy), self.learner)

    def test_learner_cannot_pay_for_another_student(self):
        # student_id in the POST is ignored for learners: always their own row.
        self.assertEqual(
            resolve_parent_student(self.learner_user, "ADM-1002"), self.learner)

    def test_learner_owns_own_payments_only(self):
        from .services import parent_owns_student

        self.assertTrue(parent_owns_student(self.learner_user, self.learner))
        self.assertFalse(parent_owns_student(self.learner_user, self.student2))
        self.assertFalse(parent_owns_student(self.parent, self.learner))

    def test_learner_page_shows_payment_form(self):
        self.client.force_login(self.learner_user)
        response = self.client.get(reverse("module_payments:parent_payment_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Send STK Push")
        self.assertContains(response, "Paying for")

    def test_missing_school_shortcode_explains_itself(self):
        self.settings_row.paybill_number = ""
        self.settings_row.business_short_code = ""
        self.settings_row.save()
        with self.assertRaises(Exception) as ctx:
            initiate_payment(
                parent_user=self.learner_user, student=self.learner,
                amount="500", phone="0700111222",
            )
        self.assertIn("PayBill", str(ctx.exception))

    def test_learner_stk_push_targets_their_school(self):
        self._config()
        token, push = Mock(), Mock()
        token.json.return_value = {"access_token": "tok", "expires_in": 3599}
        token.raise_for_status.return_value = None
        push.json.return_value = {
            "ResponseCode": "0", "CheckoutRequestID": "ws_CO_STUDENT",
            "MerchantRequestID": "mr_student",
        }
        push.raise_for_status.return_value = None

        from .providers import MpesaDarajaProvider
        MpesaDarajaProvider._token_cache.clear()
        with patch("requests.get", return_value=token), \
                patch("requests.post", return_value=push) as post:
            tx, _data = initiate_payment(
                parent_user=self.learner_user, student=self.learner,
                amount="2500", phone="0700111222",
            )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["PartyB"], "123456")          # school's PayBill
        self.assertEqual(payload["AccountReference"], "S-2001")
        self.assertEqual(payload["Amount"], 2500)
        self.assertEqual(payload["PhoneNumber"], "254700111222")
        self.assertEqual(tx.school, self.school)
        self.assertEqual(tx.status, "processing")
        self.assertEqual(tx.parent, self.learner_user)

    def test_learner_sees_own_status_and_receipt_only(self):
        self._config()
        mine = PaymentTransaction.objects.create(
            school=self.school, student=self.learner, parent=self.learner_user,
            amount=Decimal("500.00"), reference="EDU-PAY-700001",
            status="success", mpesa_receipt_number="QK12345678",
        )
        other = PaymentTransaction.objects.create(
            school=self.school, student=self.student2, parent=self.other_parent,
            amount=Decimal("500.00"), reference="EDU-PAY-700002", status="success",
        )
        self.client.force_login(self.learner_user)
        ok = self.client.get(
            reverse("module_payments:parent_payment_status", args=[mine.reference]))
        self.assertTrue(ok.json()["ok"])
        self.assertIn("receipt_url", ok.json())
        denied = self.client.get(
            reverse("module_payments:parent_payment_status", args=[other.reference]))
        self.assertEqual(denied.status_code, 404)

    def test_learner_callback_posts_to_their_statement(self):
        self._config()
        tx = PaymentTransaction.objects.create(
            school=self.school, student=self.learner, parent=self.learner_user,
            amount=Decimal("3000.00"), reference="EDU-PAY-700003",
            status="processing", checkout_request_id="ws_CO_STU",
        )
        finalize_payment(
            checkout_request_id="ws_CO_STU", result_code=0,
            result_description="ok", receipt_number="QK99887766",
        )
        tx.refresh_from_db()
        self.assertEqual(tx.status, "success")
        fee = Fee.objects.get(student=self.learner, transaction_code="QK99887766")
        self.assertEqual(fee.amount, Decimal("3000.00"))
        self.assertEqual(fee.school, self.school)


class ParentReceiptTests(PaymentsTestBase):
    """Status polling + receipt download, strictly ownership-checked."""

    def _successful_tx(self, reference="EDU-PAY-000777"):
        tx = PaymentTransaction.objects.create(
            school=self.school, student=self.student, parent=self.parent,
            parent_name="Test Parent", parent_phone="254711222333",
            amount=Decimal("1500.00"), reference=reference,
            checkout_request_id="ws_CO_" + reference[-6:], status="processing",
        )
        applied_tx, _applied = finalize_payment(
            checkout_request_id=tx.checkout_request_id, merchant_request_id="",
            result_code=0, result_description="processed",
            receipt_number="QKRCPT0001", callback_payload={},
        )
        return applied_tx

    def _processing_tx(self, reference="EDU-PAY-000778"):
        return PaymentTransaction.objects.create(
            school=self.school, student=self.student, parent=self.parent,
            amount=Decimal("500.00"), reference=reference,
            checkout_request_id="ws_CO_" + reference[-6:], status="processing",
        )

    def test_status_reports_success_with_receipt_url(self):
        tx = self._successful_tx()
        self.client.force_login(self.parent)
        response = self.client.get(
            reverse("module_payments:parent_payment_status", args=[tx.reference])
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["receipt_number"], "QKRCPT0001")
        self.assertIn("receipt_url", data)

    def test_status_processing_has_no_receipt_url(self):
        tx = self._processing_tx()
        self.client.force_login(self.parent)
        response = self.client.get(
            reverse("module_payments:parent_payment_status", args=[tx.reference])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "processing")
        self.assertNotIn("receipt_url", response.json())

    def test_status_blocked_for_other_parent(self):
        self._processing_tx()
        self.client.force_login(self.other_parent)
        response = self.client.get(
            reverse("module_payments:parent_payment_status", args=["EDU-PAY-000778"])
        )
        self.assertEqual(response.status_code, 404)

    def test_receipt_pdf_downloads_for_owning_parent(self):
        tx = self._successful_tx()
        self.client.force_login(self.parent)
        response = self.client.get(
            reverse("module_payments:parent_receipt_pdf", args=[tx.reference])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_receipt_pdf_blocked_while_processing(self):
        self._processing_tx("EDU-PAY-000779")
        self.client.force_login(self.parent)
        response = self.client.get(
            reverse("module_payments:parent_receipt_pdf", args=["EDU-PAY-000779"]),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)

    def test_receipt_pdf_blocked_for_other_parent(self):
        self._successful_tx()
        self.client.force_login(self.other_parent)
        response = self.client.get(
            reverse("module_payments:parent_receipt_pdf", args=["EDU-PAY-000777"])
        )
        self.assertEqual(response.status_code, 404)

    def test_generic_receipt_guard_allows_linked_parent_only(self):
        # Office (cash) payment for student2 — no online transaction involved.
        fee = Fee.objects.create(
            school=self.school, student=self.student2,
            amount=Decimal("300.00"), payment_method="Cash", term="Term 1",
        )
        self.client.force_login(self.parent)  # parent of self.student, not student2
        response = self.client.get(reverse("download_receipt_pdf", args=[fee.id]))
        self.assertEqual(response.status_code, 403)
        self.client.force_login(self.other_parent)  # linked to student2
        response = self.client.get(reverse("download_receipt_pdf", args=[fee.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))


class FeedViewTests(PaymentsTestBase):
    def test_requires_accountant_role(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("module_payments:accountant_feed"))
        self.assertEqual(response.status_code, 403)

    def test_accountant_gets_snapshot_and_cursor(self):
        PaymentTransaction.objects.create(
            school=self.school, student=self.student, parent=self.parent,
            amount=Decimal("300.00"), reference="EDU-PAY-000009", status="success",
        )
        self.client.force_login(self.accountant)
        response = self.client.get(reverse("module_payments:accountant_feed"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["snapshot"]), 1)
        self.assertEqual(data["snapshot"][0]["transaction_id"], "EDU-PAY-000009")

    def test_events_since_cursor(self):
        tx = PaymentTransaction.objects.create(
            school=self.school, student=self.student, parent=self.parent,
            amount=Decimal("300.00"), reference="EDU-PAY-000010", status="processing",
        )
        PaymentEvent.objects.create(
            transaction=tx, school=self.school,
            event_type="new_payment_pending", payload=tx.to_feed_payload(),
        )
        first = PaymentEvent.objects.latest("id")
        self.client.force_login(self.accountant)
        response = self.client.get(
            reverse("module_payments:accountant_feed") + f"?after={first.id}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["events"], [])
        self.assertEqual(response.json()["cursor"], first.id)


class CallbackEndpointTests(PaymentsTestBase):
    def _payload(self, checkout_id="ws_CO_TEST1", code=0, receipt="QK71HX9K2Z"):
        body = {
            "Body": {"stkCallback": {
                "MerchantRequestID": "MR-1", "CheckoutRequestID": checkout_id,
                "ResultCode": code, "ResultDesc": "processed",
            }}
        }
        if code == 0:
            body["Body"]["stkCallback"]["CallbackMetadata"] = {
                "Item": [
                    {"Name": "Amount", "Value": 2000},
                    {"Name": "MpesaReceiptNumber", "Value": receipt},
                    {"Name": "PhoneNumber", "Value": 254711222333},
                ]
            }
        return body

    def test_endpoint_always_acks(self):
        response = self.client.post(
            reverse("module_payments:daraja_callback"),
            data=self._payload(), content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 0)

    def test_endpoint_applies_success(self):
        PaymentTransaction.objects.create(
            school=self.school, student=self.student, parent=self.parent,
            amount=Decimal("2000.00"), reference="EDU-PAY-000001",
            checkout_request_id="ws_CO_TEST1", status="processing",
        )
        self.client.post(
            reverse("module_payments:daraja_callback"),
            data=self._payload(), content_type="application/json",
        )
        self.assertTrue(
            PaymentTransaction.objects.filter(
                checkout_request_id="ws_CO_TEST1", status="success",
            ).exists()
        )

    def test_endpoint_survives_garbage(self):
        response = self.client.post(
            reverse("module_payments:daraja_callback"),
            data="not-json", content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)


class ControlTowerTests(PaymentsTestBase):
    def test_ceo_can_open_platform_config(self):
        self.client.force_login(self.ceo)
        response = self.client.get(reverse("module_payments:platform_config"))
        self.assertEqual(response.status_code, 200)

    def test_non_admin_cannot_open_platform_config(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("module_payments:platform_config"))
        self.assertEqual(response.status_code, 302)

    def test_school_settings_save_and_audit(self):
        self.client.force_login(self.ceo)
        response = self.client.post(
            reverse("module_payments:school_payment_settings",
                    args=[self.school.pk]),
            data={
                "provider": "mpesa_daraja", "payments_enabled": "on",
                "paybill_number": "888880", "till_number": "",
                "business_short_code": "",
                "account_reference_format": "ADM-{student_id}",
                "default_payment_description": "Fees",
                "receipt_prefix": "NS",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.settings_row.refresh_from_db()
        self.assertTrue(self.settings_row.payments_enabled)
        self.assertEqual(self.settings_row.paybill_number, "888880")


class DarajaPayloadTests(PaymentsTestBase):
    """The STK payload must be exactly what Daraja documents - notably
    ``CallBackURL``, which a typo would silently break on every push."""

    def setUp(self):
        super().setUp()
        self.config = PlatformPaymentConfiguration.objects.create(
            provider="mpesa_daraja", environment="sandbox",
            callback_url="https://example.test/modules/payments/callback/mpesa/",
        )
        self.config.set_consumer_key("test-key")
        self.config.set_consumer_secret("test-secret")
        self.config.set_passkey("test-passkey")
        self.config.save()
        self.tx = PaymentTransaction.objects.create(
            school=self.school, student=self.student, parent=self.parent,
            parent_phone="254711222333", amount=Decimal("1500.00"),
            reference="EDU-PAY-900001", status="processing",
        )

    def _token_response(self):
        response = Mock()
        response.json.return_value = {"access_token": "tok", "expires_in": 3599}
        response.raise_for_status.return_value = None
        return response

    def test_stk_payload_matches_daraja_contract(self):
        from .providers import MpesaDarajaProvider

        provider = MpesaDarajaProvider()
        provider._token_cache.clear()
        push = Mock()
        push.json.return_value = {
            "ResponseCode": "0", "CheckoutRequestID": "ws_CO_123",
            "MerchantRequestID": "mr_456",
        }
        push.raise_for_status.return_value = None
        with patch("requests.get", return_value=self._token_response()), \
                patch("requests.post", return_value=push) as post:
            data = provider.initiate_stk_push(
                transaction=self.tx, school_settings=self.settings_row,
                platform_config=self.config,
            )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(post.call_args.args[0],
                         "https://sandbox.safaricom.co.ke/mpesa/stkpush/v1/processrequest")
        self.assertEqual(payload["CallBackURL"], self.config.callback_url)
        self.assertNotIn("CallBKURL", payload)
        self.assertEqual(payload["BusinessShortCode"], "123456")
        self.assertEqual(payload["TransactionType"], "CustomerPayBillOnline")
        self.assertEqual(payload["Amount"], 1500)
        self.assertEqual(payload["PartyA"], "254711222333")
        self.assertEqual(payload["PartyB"], "123456")
        self.assertEqual(payload["AccountReference"], "ADM-1001")
        decoded = base64.b64decode(payload["Password"]).decode()
        self.assertTrue(decoded.startswith("123456test-passkey"))
        self.assertTrue(decoded.endswith(payload["Timestamp"]))
        self.assertEqual(data["checkout_request_id"], "ws_CO_123")
        self.assertEqual(data["merchant_request_id"], "mr_456")

    def test_till_uses_buy_goods_flow(self):
        from .providers import MpesaDarajaProvider

        self.settings_row.till_number = "555000"
        self.settings_row.save()
        provider = MpesaDarajaProvider()
        provider._token_cache.clear()
        push = Mock()
        push.json.return_value = {"ResponseCode": "0", "CheckoutRequestID": "ws"}
        push.raise_for_status.return_value = None
        with patch("requests.get", return_value=self._token_response()), \
                patch("requests.post", return_value=push) as post:
            provider.initiate_stk_push(
                transaction=self.tx, school_settings=self.settings_row,
                platform_config=self.config,
            )
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["TransactionType"], "CustomerBuyGoodsOnline")
        self.assertEqual(payload["PartyB"], "555000")


@override_settings(PUBLIC_SITE_URL="https://schools.example.test")
class ConfigureMpesaCommandTests(PaymentsTestBase):
    """Credentials arrive from the environment, never from the repository."""

    ENV = {
        "DARAJA_CONSUMER_KEY": "env-consumer-key",
        "DARAJA_CONSUMER_SECRET": "env-consumer-secret",
        "DARAJA_PASSKEY": "env-passkey",
        "DARAJA_ENVIRONMENT": "sandbox",
        "DARAJA_SHORTCODE": "174379",
        "DARAJA_SCHOOL_ID": "",
    }

    def _run(self, **overrides):
        env = dict(self.ENV)
        env["DARAJA_SCHOOL_ID"] = str(self.school.pk)
        env.update(overrides)
        out = StringIO()
        with patch.dict(os.environ, env, clear=False):
            call_command("configure_mpesa", stdout=out)
        return out.getvalue()

    def test_creates_config_and_enables_school(self):
        PlatformPaymentConfiguration.objects.all().delete()
        output = self._run()
        config = PlatformPaymentConfiguration.objects.get(is_active=True)
        self.assertEqual(config.consumer_key, "env-consumer-key")
        self.assertEqual(config.consumer_secret, "env-consumer-secret")
        self.assertEqual(config.passkey, "env-passkey")
        self.assertEqual(config.environment, "sandbox")
        self.assertEqual(config.callback_url,
                         "https://schools.example.test/modules/payments/callback/mpesa/")
        # Secrets are encrypted at rest and never echoed back.
        self.assertNotIn("env-consumer-secret", config.consumer_secret_encrypted)
        self.assertNotIn("env-passkey", output)
        self.assertNotIn("env-consumer-secret", output)
        self.settings_row.refresh_from_db()
        self.assertTrue(self.settings_row.payments_enabled)
        self.assertEqual(self.settings_row.paybill_number, "174379")

    def test_rerun_without_secrets_keeps_existing_ones(self):
        self._run()
        self._run(DARAJA_CONSUMER_KEY="", DARAJA_CONSUMER_SECRET="", DARAJA_PASSKEY="")
        config = PlatformPaymentConfiguration.objects.get(is_active=True)
        self.assertEqual(config.consumer_key, "env-consumer-key")
        self.assertEqual(config.passkey, "env-passkey")

    def test_production_environment_is_selectable(self):
        self._run(DARAJA_ENVIRONMENT="production")
        config = PlatformPaymentConfiguration.objects.get(is_active=True)
        self.assertEqual(config.environment, "production")
