"""Billing module tests: ledger invariants, idempotency, detection layers,
activation, plan limits, reconciliation and access control."""
from datetime import date, timedelta
from decimal import Decimal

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
