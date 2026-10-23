"""Billing module tests: ledger invariants, idempotency, detection layers,
activation, plan limits, reconciliation and access control."""
import json
import os
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from results.models import School, SchoolSubscription, SubscriptionPlan

from .models import (
    LedgerEntry, PaymentAttempt, PendingActivation, PlanActivationLog,
    SubscriptionInvoice,
)

User = get_user_model()


def make_user(username, role="admin", school=None, superuser=False):
    if superuser:
        return User.objects.create_superuser(username=username, email=f"{username}@x.test",
                                             password="pw12345!")
    user = User.objects.create_user(username=username, password="pw12345!", role=role)
    if school is not None:
        user.school = school
        user.save()
    return user


class BillingTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plan = SubscriptionPlan.objects.create(
            name="Ledger Test Plan", plan_type="custom", price=Decimal("15000"),
            billing_cycle="term", max_students=500, max_teachers=50,
            modules=["students", "results"], is_active=True,
        )
        cls.school = School.objects.create(name="Ledger Test Academy")

    def make_invoice(self, school=None, plan=None):
        return SubscriptionInvoice.create_for(
            school=school or type(self).school, plan=plan or type(self).plan)


class LedgerEntryTests(BillingTestBase):
    def test_double_entry_creates_exactly_two_rows(self):
        debit, credit = LedgerEntry.create_double_entry(
            school=self.school, debit_account="cash_mpesa", credit_account="revenue",
            amount=Decimal("15000"), reference_type="subscription", reference_id="x",
            method="mpesa_stk", transaction_id="TX-1", description="d")
        self.assertEqual(LedgerEntry.objects.count(), 2)
        self.assertEqual(debit.debit_amount, Decimal("15000"))
        self.assertEqual(credit.credit_amount, Decimal("15000"))

    def test_debits_equal_credits(self):
        LedgerEntry.create_double_entry(
            school=self.school, debit_account="cash_mpesa", credit_account="revenue",
            amount=Decimal("99.99"), reference_type="subscription", reference_id="x",
            transaction_id="TX-2")
        totals = LedgerEntry.objects.aggregate(
            d=__import__("django.db.models", fromlist=["Sum"]).Sum("debit_amount"),
            c=__import__("django.db.models", fromlist=["Sum"]).Sum("credit_amount"))
        self.assertEqual(totals["d"], totals["c"])

    def test_ledger_is_immutable(self):
        debit, _ = LedgerEntry.create_double_entry(
            school=self.school, debit_account="cash_mpesa", credit_account="revenue",
            amount=Decimal("10"), reference_type="subscription", reference_id="x",
            transaction_id="TX-3")
        debit.debit_amount = Decimal("999")
        with self.assertRaises(Exception):
            debit.save()

    def test_ledger_delete_blocked(self):
        debit, _ = LedgerEntry.create_double_entry(
            school=self.school, debit_account="cash_mpesa", credit_account="revenue",
            amount=Decimal("10"), reference_type="subscription", reference_id="x",
            transaction_id="TX-4")
        with self.assertRaises(Exception):
            debit.delete()

    def test_zero_and_negative_amounts_rejected(self):
        with self.assertRaises(ValueError):
            LedgerEntry.create_double_entry(
                school=self.school, debit_account="cash_mpesa", credit_account="revenue",
                amount=Decimal("0"), reference_type="subscription", reference_id="x",
                transaction_id="TX-5")

    def test_same_accounts_rejected(self):
        with self.assertRaises(ValueError):
            LedgerEntry.create_double_entry(
                school=self.school, debit_account="revenue", credit_account="revenue",
                amount=Decimal("10"), reference_type="subscription", reference_id="x",
                transaction_id="TX-6")


class PaymentAttemptTests(BillingTestBase):
    def test_idempotency_key_unique(self):
        PaymentAttempt.objects.create(
            school=self.school, amount=Decimal("10"), status="initiated",
            idempotency_key="idem-1")
        with self.assertRaises(Exception):
            PaymentAttempt.objects.create(
                school=self.school, amount=Decimal("10"), status="initiated",
                idempotency_key="idem-1")


class PlanDetectorTests(BillingTestBase):
    def test_layer1_reference_lookup_high_confidence(self):
        invoice = self.make_invoice()
        result = __import__("modules.billing.services.plan_detector",
                            fromlist=["PlanDetector"]).PlanDetector.detect_plan({
                                "payment_reference": invoice.payment_reference,
                                "amount": invoice.amount})
        self.assertEqual(result["confidence"], "high")
        self.assertEqual(result["school"].pk, self.school.pk)
        self.assertEqual(result["plan"].pk, self.plan.pk)

    def test_layer2_unique_amount_match_medium_confidence(self):
        from modules.billing.services.plan_detector import PlanDetector

        result = PlanDetector.detect_plan({"amount": Decimal("15000")})
        self.assertEqual(result["confidence"], "medium")
        self.assertEqual(result["plan"].pk, self.plan.pk)

    def test_layer3_no_match_returns_none(self):
        from modules.billing.services.plan_detector import PlanDetector

        result = PlanDetector.detect_plan({"amount": Decimal("123456.78")})
        self.assertEqual(result["confidence"], "none")


class PlanActivatorTests(BillingTestBase):
    def test_activation_updates_subscription_and_logs(self):
        from modules.billing.services.plan_activator import PlanActivator

        invoice = self.make_invoice()
        log = PlanActivator.activate(school=self.school, plan=self.plan,
                                     invoice=invoice, amount_paid=invoice.amount)
        sub = SchoolSubscription.objects.get(school=self.school)
        self.assertEqual(sub.plan, self.plan)
        self.assertTrue(sub.is_active)
        # apply_plan_to_school syncs the denormalised cache fields.
        self.school.refresh_from_db()
        self.assertEqual(self.school.subscription_expiry, sub.end_date)
        self.assertEqual(
            log.new_expiry.date(), sub.end_date,
            "audit new_expiry must match the subscription end date")
        self.assertEqual(PlanActivationLog.objects.count(), 1)

    def test_renewal_extends_from_current_expiry(self):
        from datetime import date, timedelta

        from modules.billing.services.plan_activator import PlanActivator

        PlanActivator.activate(school=self.school, plan=self.plan, amount_paid=0)
        first_end = SchoolSubscription.objects.get(school=self.school).end_date
        log = PlanActivator.activate(school=self.school, plan=self.plan, amount_paid=0)
        second_end = SchoolSubscription.objects.get(school=self.school).end_date
        # term = 120 days; allow the +1-day boundary case when the first
        # activation ran late in the day and the second on the next date.
        self.assertIn(second_end, (first_end + timedelta(days=120),
                                   first_end + timedelta(days=121)))
        self.assertEqual(log.previous_plan, self.plan)

    def test_activation_blocked_when_over_capacity(self):
        from modules.billing.services.plan_activator import PlanActivator, PlanLimitExceeded
        from results.models import Student

        # Fill the plan to its 500-student cap.
        Student.objects.bulk_create([
            Student(school=self.school, name=f"S{i}", student_id=f"A{i:05d}",
                    student_class=None)
            for i in range(500)
        ])
        small_plan = SubscriptionPlan.objects.create(
            name="Tiny Plan", plan_type="custom2", price=Decimal("1000"),
            billing_cycle="monthly", max_students=10, modules=[], is_active=True)
        with self.assertRaises(PlanLimitExceeded):
            PlanActivator.activate(school=self.school, plan=small_plan, amount_paid=0)


class OrchestratorCallbackTests(BillingTestBase):
    def _callback_payload(self, attempt):
        return {"Body": {"stkCallback": {
            "MerchantRequestID": "MR-1",
            "CheckoutRequestID": attempt.provider_reference,
            "ResultCode": 0,
            "ResultDesc": "ok",
            "CallbackMetadata": {"Item": [
                {"Name": "Amount", "Value": float(attempt.amount)},
                {"Name": "MpesaReceiptNumber", "Value": "RECEIPT777"},
            ]},
        }}}

    def test_success_sets_exactly_two_ledger_entries(self):
        from modules.billing.services.payment_orchestrator import PaymentOrchestrator

        invoice = self.make_invoice()
        attempt = PaymentAttempt.objects.create(
            school=self.school, invoice=invoice, amount=invoice.amount,
            status="pending", payment_method="mpesa_stk", provider="daraja",
            idempotency_key="cb-1", provider_reference="ws_CO_DEMO_1")
        PaymentOrchestrator.handle_callback("daraja", self._callback_payload(attempt))
        attempt.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(attempt.status, "succeeded")
        self.assertEqual(invoice.status, "paid")
        self.assertEqual(
            LedgerEntry.objects.filter(transaction_id="RECEIPT777").count(), 2)

    def test_duplicate_callback_is_idempotent(self):
        from modules.billing.services.payment_orchestrator import PaymentOrchestrator

        invoice = self.make_invoice()
        attempt = PaymentAttempt.objects.create(
            school=self.school, invoice=invoice, amount=invoice.amount,
            status="pending", payment_method="mpesa_stk", provider="daraja",
            idempotency_key="cb-2", provider_reference="ws_CO_DEMO_2")
        payload = self._callback_payload(attempt)
        PaymentOrchestrator.handle_callback("daraja", payload)
        PaymentOrchestrator.handle_callback("daraja", payload)  # duplicate IPN
        self.assertEqual(
            LedgerEntry.objects.filter(transaction_id="RECEIPT777").count(), 2,
            "duplicate callback must not create extra ledger entries")

    def test_failed_callback_marks_failed_and_schedules_retry(self):
        from modules.billing.services.payment_orchestrator import PaymentOrchestrator

        invoice = self.make_invoice()
        attempt = PaymentAttempt.objects.create(
            school=self.school, invoice=invoice, amount=invoice.amount,
            status="pending", payment_method="mpesa_stk", provider="daraja",
            idempotency_key="cb-3", provider_reference="ws_CO_DEMO_3")
        payload = {"Body": {"stkCallback": {
            "CheckoutRequestID": attempt.provider_reference, "ResultCode": 1032,
            "ResultDesc": "Request cancelled by user"}}}
        PaymentOrchestrator.handle_callback("daraja", payload)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "failed")
        self.assertEqual(attempt.retry_count, 1)
        self.assertIsNotNone(attempt.next_retry_at)

    def test_unmatched_reference_goes_to_pending_queue(self):
        from modules.billing.services.payment_orchestrator import PaymentOrchestrator

        # An attempt with no invoice and an amount matching no plan.
        attempt = PaymentAttempt.objects.create(
            school=self.school, amount=Decimal("77777"), status="pending",
            payment_method="mpesa_stk", provider="daraja",
            idempotency_key="cb-4", provider_reference="ws_CO_DEMO_4")
        payload = {"Body": {"stkCallback": {
            "CheckoutRequestID": attempt.provider_reference, "ResultCode": 0,
            "CallbackMetadata": {"Item": [
                {"Name": "Amount", "Value": 77777},
                {"Name": "MpesaReceiptNumber", "Value": "RECEIPT888"}]}}}}
        PaymentOrchestrator.handle_callback("daraja", payload)
        self.assertTrue(PendingActivation.objects.filter(
            amount=Decimal("77777"), status="pending").exists())


class ControlTowerViewTests(BillingTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ceo = make_user("ct_ceo", superuser=True)
        cls.admin = make_user("ct_admin", school=cls.school)

    def setUp(self):
        self.ceo_client = Client()
        self.ceo_client.force_login(self.ceo)
        self.admin_client = Client()
        self.admin_client.force_login(self.admin)

    def test_revenue_dashboard_renders_for_ct(self):
        response = self.ceo_client.get(reverse("module_billing:revenue_dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_billing_pages_forbid_school_admin(self):
        for name in ["revenue_dashboard", "pending_activations", "activation_log",
                     "reconciliation"]:
            url = reverse(f"module_billing:{name}")
            response = self.admin_client.get(url)
            self.assertIn(response.status_code, (302, 403),
                          f"{name} must not be readable by school admins")

    def test_activation_log_lists_entries(self):
        from modules.billing.services.plan_activator import PlanActivator

        PlanActivator.activate(school=self.school, plan=self.plan, amount_paid=0)
        response = self.ceo_client.get(reverse("module_billing:activation_log"))
        self.assertContains(response, self.school.name)

    def test_pending_resolve_activates_plan(self):
        PendingActivation.objects.create(
            provider="daraja", amount=Decimal("15000"),
            raw_payload={"demo": True})
        response = self.ceo_client.post(
            reverse("module_billing:pending_activations"),
            {"pk": PendingActivation.objects.first().pk, "action": "resolve",
             "school": self.school.pk, "plan": self.plan.pk})
        self.assertEqual(response.status_code, 302)
        row = PendingActivation.objects.first()
        self.assertEqual(row.status, "resolved")
        self.assertTrue(PlanActivationLog.objects.exists())

    def test_reconciliation_upload_matches_receipts(self):
        csv_body = "transaction_id,amount\nRECEIPT-OK-1,100\nRECEIPT-ORPHAN,200\n"
        LedgerEntry.create_double_entry(
            school=self.school, debit_account="cash_mpesa", credit_account="revenue",
            amount=Decimal("100"), reference_type="subscription", reference_id="r",
            transaction_id="RECEIPT-OK-1")
        upload = SimpleUploadedFile("settlement.csv", csv_body.encode(), content_type="text/csv")
        response = self.ceo_client.post(
            reverse("module_billing:reconciliation"), {"settlement": upload})
        self.assertEqual(response.status_code, 302)
        # Re-open the page: nothing persisted, but the flow must not error.
        self.assertEqual(
            self.ceo_client.get(reverse("module_billing:reconciliation")).status_code, 200)


class PlanLimitMiddlewareTests(BillingTestBase):
    def test_expired_school_redirected_to_payment_settings(self):
        client = Client()
        user = make_user("mid_user", school=self.school)
        client.force_login(user)
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "plan_type": "paid",
                      "end_date": date.today() - timedelta(days=30),
                      "is_active": True})
        response = client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("payment-settings", response.url)

    def test_grace_period_still_allows_access(self):
        from datetime import date as date_cls, timedelta

        client = Client()
        user = make_user("grace_user", school=self.school)
        client.force_login(user)
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "plan_type": "paid",
                      "end_date": date_cls.today() - timedelta(days=2),
                      "is_active": True})
        response = client.get(reverse("dashboard"))
        self.assertNotEqual(response.status_code, 302)


class StudentLimitTests(BillingTestBase):
    def test_student_capped_by_plan(self):
        """501st student on a 500-student plan is blocked."""
        from modules.billing.services.plan_activator import PlanActivator
        from results.models import Student

        PlanActivator.activate(school=self.school, plan=self.plan, amount_paid=0)
        Student.objects.bulk_create([
            Student(school=self.school, name=f"Cap{i}", student_id=f"C{i:05d}",
                    student_class=None)
            for i in range(500)
        ])
        with self.assertRaises(Exception):
            Student.objects.create(school=self.school, name="501st",
                                   student_id="C-501", student_class=None)


class InvoiceServiceTests(BillingTestBase):
    def test_invoice_reference_format(self):
        invoice = self.make_invoice()
        self.assertTrue(invoice.payment_reference.startswith(
            f"SUB-{self.school.pk}-{self.plan.pk}-"))
        self.assertTrue(invoice.invoice_number.startswith("INV-"))

    def test_invoice_numbers_increment(self):
        first = self.make_invoice()
        second = self.make_invoice()
        self.assertNotEqual(first.invoice_number, second.invoice_number)


class KcbBuniAdapterTests(BillingTestBase):
    """KCB Buni adapter: OAuth2 client-credentials auth, static-key fallback,
    env-var fallbacks, STK payload shape and missing-config errors."""

    CONFIG = {
        "environment": "production",
        "api_base": "https://buni.kcbbank.com",
        "token_url": "https://accounts.buni.kcbgroup.com/oauth2/token",
        "consumer_key": "ck-123",
        "consumer_secret": "cs-456",
        "merchant_code": "MCH001",
    }

    #: real KCB_* vars may exist in the workspace env — mask them so the
    #: config values under test are the ones actually resolved.
    ENV_MASK = {
        "KCB_CONSUMER_KEY": "", "KCB_CONSUMER_SECRET": "",
        "KCB_API_KEY": "", "KCB_MERCHANT_CODE": "",
        "KCB_API_BASE": "", "KCB_STK_PATH": "", "KCB_TOKEN_URL": "",
    }

    def _adapter(self, **overrides):
        from .models import PaymentProviderConfig
        from .services.providers.kcb import KcbBuniAdapter

        row, _ = PaymentProviderConfig.objects.update_or_create(
            name="kcb_buni",
            defaults={
                "display_name": "KCB Buni", "provider_type": "bank",
                "supported_currencies": ["KES"],
                "config": {**self.CONFIG, **overrides},
            },
        )
        return KcbBuniAdapter(row)

    @staticmethod
    def _resp(payload, status=200):
        resp = Mock()
        resp.status_code = status
        resp.raise_for_status = Mock()
        resp.json = Mock(return_value=payload)
        return resp

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_oauth2_client_credentials_token_is_used_and_cached(self):
        adapter = self._adapter()
        with patch.dict(os.environ, self.ENV_MASK):
            with patch("modules.billing.services.providers.kcb.requests.post") as post:
                post.return_value = self._resp({"access_token": "tok-1", "expires_in": 3599})
                headers = adapter._headers()
            self.assertEqual(headers["Authorization"], "Bearer tok-1")
            args, kwargs = post.call_args
            self.assertEqual(args[0], "https://accounts.buni.kcbgroup.com/oauth2/token")
            self.assertEqual(kwargs["data"], {"grant_type": "client_credentials"})
            self.assertEqual(kwargs["auth"], ("ck-123", "cs-456"))
            # Second call is served from cache — no extra HTTP round-trip.
            with patch("modules.billing.services.providers.kcb.requests.post") as post2:
                self.assertEqual(adapter._headers()["Authorization"], "Bearer tok-1")
            post2.assert_not_called()

    #: real KCB_* vars may exist in the workspace env — mask them so each
    #: test exercises only the source it is about (config or env).
    ENV_MASK = {
        "KCB_CONSUMER_KEY": "", "KCB_CONSUMER_SECRET": "",
        "KCB_API_KEY": "", "KCB_MERCHANT_CODE": "",
    }

    def test_static_api_key_fallback_without_oauth_creds(self):
        adapter = self._adapter(consumer_key="", consumer_secret="",
                                api_key="static-key")
        with patch.dict(os.environ, self.ENV_MASK):
            with patch("modules.billing.services.providers.kcb.requests.post") as post:
                headers = adapter._headers()
        self.assertEqual(headers["Authorization"], "Bearer static-key")
        post.assert_not_called()

    def test_env_var_fallback_for_secrets(self):
        adapter = self._adapter(consumer_key="", consumer_secret="", api_key="")
        with patch.dict(os.environ, {**self.ENV_MASK, "KCB_API_KEY": "env-key"}):
            self.assertEqual(adapter._headers()["Authorization"], "Bearer env-key")

    def test_stk_push_payload_shape(self):
        adapter = self._adapter()
        with patch.dict(os.environ, self.ENV_MASK):
            with patch("modules.billing.services.providers.kcb.requests.post") as post:
                post.side_effect = [
                    self._resp({"access_token": "tok-1", "expires_in": 3599}),
                    self._resp({"merchantRequestID": "MRQ-9", "status": "SUCCESS"}),
                ]
                result = adapter.initiate_stk_push(
                    phone="0712345678", amount=Decimal("150"),
                    invoice_ref="SUB-1-2-3",
                    callback_url="https://x.test/modules/payments/callback/kcb/",
                )
        # Call 1 = token exchange, call 2 = the STK push itself.
        self.assertEqual(post.call_count, 2)
        args, kwargs = post.call_args
        self.assertEqual(
            args[0],
            "https://buni.kcbbank.com/v1/kcb_adapter/express/price",
        )
        payload = kwargs["json"]
        self.assertEqual(payload["merchantCode"], "MCH001")
        self.assertEqual(payload["phoneNumber"], "254712345678")
        self.assertEqual(payload["invoiceNumber"], "SUB-1-2-3")
        self.assertEqual(payload["amount"], 150.0)
        self.assertEqual(payload["callbackUrl"],
                         "https://x.test/modules/payments/callback/kcb/")
        self.assertEqual(result["provider_reference"], "MRQ-9")

    def test_stk_path_and_base_are_configurable_for_uat(self):
        """UAT (uat.buni.kcbgroup.com/mm/api/request/1.0.0) and production
        can each be targeted via config without code changes."""
        adapter = self._adapter(
            api_base="https://uat.buni.kcbgroup.com",
            stk_path="/mm/api/request/1.0.0",
        )
        with patch.dict(os.environ, self.ENV_MASK):
            with patch("modules.billing.services.providers.kcb.requests.post") as post:
                post.side_effect = [
                    self._resp({"access_token": "tok-1", "expires_in": 3599}),
                    self._resp({"merchantRequestID": "MRQ-U", "status": "SUCCESS"}),
                ]
                adapter.initiate_stk_push(phone="0712345678", amount=Decimal("10"),
                                          invoice_ref="SUB-9-9-1",
                                          callback_url="https://x.test/cb/")
        args, _kwargs = post.call_args
        self.assertEqual(args[0],
                         "https://uat.buni.kcbgroup.com/mm/api/request/1.0.0")

    def test_missing_merchant_code_fails_clearly(self):
        adapter = self._adapter(merchant_code="")
        with patch.dict(os.environ, {"KCB_MERCHANT_CODE": ""}):
            with self.assertRaises(Exception) as ctx:
                adapter.initiate_stk_push("0712345678", 10, "R", "")
        self.assertIn("merchant_code", str(ctx.exception))


class KcbCallbackEndpointTests(BillingTestBase):
    """/modules/payments/callback/kcb/ — always ACKs, settles matched attempts."""

    def test_callback_settles_attempt_and_books_cash_kcb(self):
        invoice = self.make_invoice()
        attempt = PaymentAttempt.objects.create(
            school=self.school, invoice=invoice, amount=invoice.amount,
            currency="KES", payment_method="kcb_stk", provider="kcb_buni",
            status="pending", idempotency_key="kcb-cb-1",
            provider_reference="MRQ-77",
        )
        payload = {"body": {"transaction": {
            "status": "SUCCESS", "merchantRequestID": "MRQ-77",
            "transactionId": "KCBT123", "amount": str(invoice.amount),
        }}}
        res = self.client.post(reverse("module_payments:kcb_callback"),
                               data=json.dumps(payload),
                               content_type="application/json")
        self.assertEqual(res.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "succeeded")
        self.assertTrue(
            LedgerEntry.objects.filter(transaction_id="KCBT123",
                                       account="cash_kcb",
                                       debit_amount__gt=0).exists()
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "paid")
        # Automatic unlock: the matching plan is activated for the school.
        self.assertTrue(
            PlanActivationLog.objects.filter(school=self.school,
                                             plan=self.plan).exists(),
            "settled payment did not auto-activate the matching plan",
        )

    def test_unknown_reference_still_acks(self):
        payload = {"body": {"transaction": {
            "status": "SUCCESS", "merchantRequestID": "NOPE-1",
        }}}
        res = self.client.post(reverse("module_payments:kcb_callback"),
                               data=json.dumps(payload),
                               content_type="application/json")
        self.assertEqual(res.status_code, 200)

    def test_invalid_json_still_acks(self):
        res = self.client.post(reverse("module_payments:kcb_callback"),
                               data="not json",
                               content_type="application/json")
        self.assertEqual(res.status_code, 200)

    def test_failed_status_fails_attempt(self):
        invoice = self.make_invoice()
        attempt = PaymentAttempt.objects.create(
            school=self.school, invoice=invoice, amount=invoice.amount,
            currency="KES", payment_method="kcb_stk", provider="kcb_buni",
            status="pending", idempotency_key="kcb-cb-2",
            provider_reference="MRQ-88",
        )
        payload = {"body": {"transaction": {
            "status": "FAILED", "merchantRequestID": "MRQ-88",
            "message": "Cancelled by user",
        }}}
        res = self.client.post(reverse("module_payments:kcb_callback"),
                               data=json.dumps(payload),
                               content_type="application/json")
        self.assertEqual(res.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "failed")


class KcbBuniSettingsTests(BillingTestBase):
    """Control Tower KcbBuniSettings: encryption at rest, adapter fallback."""

    ENV_MASK = {
        "KCB_CONSUMER_KEY": "", "KCB_CONSUMER_SECRET": "",
        "KCB_API_KEY": "", "KCB_MERCHANT_CODE": "",
        "KCB_API_BASE": "", "KCB_STK_PATH": "",
    }

    def _adapter_row(self, config=None):
        from .models import PaymentProviderConfig

        row, _ = PaymentProviderConfig.objects.update_or_create(
            name="kcb_buni",
            defaults={"display_name": "KCB Buni", "provider_type": "bank",
                      "supported_currencies": ["KES"],
                      "config": config or {}},
        )
        return row

    def test_secrets_encrypted_at_rest(self):
        from .models import KcbBuniSettings

        row = KcbBuniSettings.objects.create(
            enabled=True, environment="uat", merchant_code="MCH-CT")
        row.set_api_key("super-secret-key")
        row.save()
        row.refresh_from_db()
        self.assertNotIn("super-secret-key", row.api_key_encrypted)
        self.assertEqual(row.api_key, "super-secret-key")
        self.assertTrue(row.is_configured)

    def test_adapter_falls_back_to_ct_settings(self):
        from .models import KcbBuniSettings
        from .services.providers.kcb import KcbBuniAdapter

        row = KcbBuniSettings.objects.create(
            enabled=True, environment="uat", merchant_code="MCH-CT")
        row.set_api_key("ct-key")
        row.save()
        adapter = KcbBuniAdapter(self._adapter_row(config={}))
        with patch.dict(os.environ, self.ENV_MASK):
            self.assertEqual(
                adapter._setting("merchant_code", "KCB_MERCHANT_CODE"), "MCH-CT")
            self.assertEqual(adapter._base_url(), "https://uat.buni.kcbgroup.com")
            self.assertEqual(adapter._stk_path(), "/mm/api/request/1.0.0/stkpush")
            self.assertEqual(adapter._headers()["Authorization"], "Bearer ct-key")

    def test_disabled_ct_settings_ignored(self):
        from .models import KcbBuniSettings
        from .services.providers.kcb import KcbBuniAdapter

        row = KcbBuniSettings.objects.create(
            enabled=False, environment="uat", merchant_code="MCH-CT")
        row.set_api_key("ct-key")
        row.save()
        adapter = KcbBuniAdapter(self._adapter_row(config={}))
        with patch.dict(os.environ, self.ENV_MASK):
            self.assertEqual(
                adapter._setting("api_key", "KCB_API_KEY"), "")
            self.assertEqual(
                adapter._setting("merchant_code", "KCB_MERCHANT_CODE"), "")


class KcbSettingsViewTests(BillingTestBase):
    """Control Tower → System Settings → Integrations → KCB Buni form."""

    def test_ceo_saves_kcb_config(self):
        from .models import KcbBuniSettings

        ceo = make_user("kcb_ceo", superuser=True)
        self.client.force_login(ceo)
        res = self.client.post(reverse("settings"), {
            "action": "save_kcb_config",
            "kcb_enabled": "on",
            "kcb_environment": "uat",
            "account_kind": "paybill",
            "account_number": "123456",
            "bank_name": "KCB Bank Kenya",
            "merchant_code": "MCH123",
            "kcb_api_key": "new-api-key",
        })
        self.assertEqual(res.status_code, 302)
        row = KcbBuniSettings.objects.first()
        self.assertIsNotNone(row)
        self.assertTrue(row.enabled)
        self.assertEqual(row.environment, "uat")
        self.assertEqual(row.account_kind, "paybill")
        self.assertEqual(row.account_number, "123456")
        self.assertEqual(row.merchant_code, "MCH123")
        self.assertNotIn("new-api-key", row.api_key_encrypted)
        self.assertEqual(row.api_key, "new-api-key")

        from results.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(
            model_name="KcbBuniSettings", user=ceo).exists())

    def test_school_admin_cannot_save_kcb_config(self):
        from .models import KcbBuniSettings

        admin = make_user("kcb_plain", role="admin", school=self.school)
        self.client.force_login(admin)
        res = self.client.post(reverse("settings"), {
            "action": "save_kcb_config", "kcb_enabled": "on",
        })
        self.assertEqual(res.status_code, 302)
        self.assertFalse(KcbBuniSettings.objects.filter(enabled=True).exists())


class SchoolRenewalKcbRoutingTests(BillingTestBase):
    """Payment Settings → Pay with KCB Buni routes through the KCB adapter."""

    ENV_MASK = {
        "KCB_CONSUMER_KEY": "", "KCB_CONSUMER_SECRET": "",
        "KCB_API_KEY": "", "KCB_MERCHANT_CODE": "",
        "KCB_API_BASE": "", "KCB_STK_PATH": "",
    }

    def test_renew_with_kcb_stk_creates_kcb_attempt(self):
        from .models import KcbBuniSettings

        row = KcbBuniSettings.objects.create(
            enabled=True, environment="uat", merchant_code="MCH-CT")
        row.set_api_key("ct-key")
        row.save()
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "is_active": True},
        )

        admin = make_user("kcb_school_admin", role="admin", school=self.school)
        self.client.force_login(admin)
        with patch.dict(os.environ, self.ENV_MASK):
            with patch("modules.billing.services.providers.kcb.requests.post") as post:
                post.side_effect = [
                    self._resp({"merchantRequestID": "MRQ-K", "status": "SUCCESS"}),
                ]
                res = self.client.post(
                    reverse("module_documentation:payment_settings"),
                    {"action": "renew", "phone_number": "0712345678",
                     "amount": "1500", "payment_method": "kcb_stk"},
                )
        self.assertEqual(res.status_code, 302)
        attempt = PaymentAttempt.objects.filter(provider="kcb_buni").first()
        self.assertIsNotNone(attempt, "KCB renewal did not create a KCB attempt")
        self.assertEqual(attempt.payment_method, "kcb_stk")
        self.assertEqual(attempt.status, "pending")
        self.assertEqual(attempt.provider_reference, "MRQ-K")
        # The push hit the UAT MpesaExpress endpoint with the merchant code.
        args, kwargs = post.call_args
        self.assertEqual(
            args[0],
            "https://uat.buni.kcbgroup.com/mm/api/request/1.0.0/stkpush")
        self.assertEqual(kwargs["json"]["merchantCode"], "MCH-CT")

    @staticmethod
    def _resp(payload, status=200):
        resp = Mock()
        resp.status_code = status
        resp.raise_for_status = Mock()
        resp.json = Mock(return_value=payload)
        return resp


class NoPlanNoticeTests(BillingTestBase):
    """Amount → plan matching: auto-unlock on match, professional
    'No plan for this amount' reason + school-facing popup when unmatched."""

    def setUp(self):
        from .services.plan_detector import clear_plan_cache

        clear_plan_cache()

    def test_unique_amount_match_returns_plan(self):
        from .services.plan_detector import PlanDetector

        result = PlanDetector.detect_plan({"amount": self.plan.price})
        self.assertEqual(result["confidence"], "medium")
        self.assertEqual(result["plan"].pk, self.plan.pk)

    def test_amount_below_cheapest_plan_gives_professional_reason(self):
        from .services.plan_detector import PlanDetector

        result = PlanDetector.detect_plan({"amount": Decimal("1")})
        self.assertEqual(result["confidence"], "none")
        self.assertIn("No plan for this amount", result["reason"])
        self.assertIn("below the cheapest plan", result["reason"])

    def test_payment_settings_shows_no_plan_popup(self):
        from .models import PendingActivation

        PendingActivation.objects.create(
            school=self.school, provider="kcb_buni", amount=Decimal("500"),
            status="pending",
            notes="No plan for this amount — KES 500 paid is below the "
                  "cheapest plan (KES 15000).",
        )
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "is_active": True},
        )
        admin = make_user("noplan_admin", role="admin", school=self.school)
        self.client.force_login(admin)
        res = self.client.get(reverse("module_documentation:payment_settings"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "noPlanModal")
        self.assertContains(res, "No plan for that amount")
        self.assertContains(res, "No plan for this amount")
        self.assertContains(res, "KES 500")

    def test_no_popup_when_no_pending_payments(self):
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "is_active": True},
        )
        admin = make_user("clean_admin", role="admin", school=self.school)
        self.client.force_login(admin)
        res = self.client.get(reverse("module_documentation:payment_settings"))
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, "noPlanModal")


class PaymentRailFallbackTests(BillingTestBase):
    """Unconfigured providers fail readably (never a generic error), stale
    forms fall back to a working rail, and the form only offers what is
    actually configured."""

    ENV_MASK = {
        "KCB_CONSUMER_KEY": "", "KCB_CONSUMER_SECRET": "",
        "KCB_API_KEY": "", "KCB_MERCHANT_CODE": "",
        "KCB_API_BASE": "", "KCB_STK_PATH": "",
    }

    def _enable_kcb(self):
        from .models import KcbBuniSettings

        row = KcbBuniSettings.objects.create(
            enabled=True, environment="uat", merchant_code="MCH-CT")
        row.set_api_key("ct-key")
        row.save()
        return row

    def _renew(self, extra=None):
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "is_active": True},
        )
        payload = {"action": "renew", "phone_number": "0712345678",
                   "amount": "1500"}
        payload.update(extra or {})
        return self.client.post(
            reverse("module_documentation:payment_settings"), payload)

    def test_incomplete_daraja_fails_with_friendly_message(self):
        """No M-Pesa config → attempt fails with an actionable message, not
        the old generic 'try again shortly' traceback swallow."""
        # Mirror production: the Daraja provider row exists (it is seeded by
        # script in dev) but its PlatformPaymentConfiguration is incomplete.
        from .models import PaymentProviderConfig

        PaymentProviderConfig.objects.update_or_create(
            name="daraja",
            defaults={"display_name": "M-Pesa (Daraja)",
                      "provider_type": "mobile_money", "priority": 10,
                      "supported_currencies": ["KES"], "config": {}},
        )
        admin = make_user("rail_admin", role="admin", school=self.school)
        self.client.force_login(admin)
        res = self._renew({"payment_method": "mpesa_stk"})
        self.assertEqual(res.status_code, 302)
        attempt = PaymentAttempt.objects.filter(
            payment_method="mpesa_stk").first()
        self.assertIsNotNone(attempt)
        self.assertEqual(attempt.status, "failed")
        self.assertIn("PaymentConfigurationError", attempt.failure_reason)
        page = self.client.get(
            reverse("module_documentation:payment_settings"))
        self.assertContains(page, "unavailable right now")

    def test_stale_default_form_falls_back_to_kcb(self):
        """A page rendered before KCB was saved still routes its default
        M-Pesa submission to the configured KCB rail."""
        self._enable_kcb()
        admin = make_user("rail_admin2", role="admin", school=self.school)
        self.client.force_login(admin)
        with patch.dict(os.environ, self.ENV_MASK):
            with patch("modules.billing.services.providers.kcb.requests.post") as post:
                post.return_value = Mock(
                    status_code=200, raise_for_status=Mock(),
                    json=Mock(return_value={"merchantRequestID": "MRQ-F",
                                            "status": "SUCCESS"}))
                res = self._renew({"payment_method": "mpesa_stk"})
        self.assertEqual(res.status_code, 302)
        attempt = PaymentAttempt.objects.filter(provider="kcb_buni").first()
        self.assertIsNotNone(attempt, "stale default did not fall back to KCB")
        self.assertEqual(attempt.status, "pending")

    def test_form_offers_only_configured_rails(self):
        """With Daraja unconfigured and KCB live, the select offers only KCB."""
        self._enable_kcb()
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "is_active": True},
        )
        admin = make_user("rail_admin3", role="admin", school=self.school)
        self.client.force_login(admin)
        res = self.client.get(
            reverse("module_documentation:payment_settings"))
        self.assertContains(res, 'value="kcb_stk"')
        self.assertNotContains(res, 'value="mpesa_stk"')
