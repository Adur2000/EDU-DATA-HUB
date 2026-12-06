"""A group subscription payment settles, activates and unlocks every campus.

The money path here is the same one a school uses: invoice → provider callback
→ PaymentOrchestrator → PlanActivator. Only the billing subject changes (the
SchoolGroup instead of one School).
"""

from decimal import Decimal

from django.test import TestCase

from results.models import (
    School,
    SchoolFeatureAccess,
    SchoolGroup,
    SchoolSubscription,
    SubscriptionPlan,
    User,
)

from .models import (
    LedgerEntry,
    PaymentAttempt,
    PlanActivationLog,
    SubscriptionInvoice,
)
from .services.payment_orchestrator import PaymentOrchestrator
from .services.plan_activator import PlanActivator
from .services.plan_detector import PlanDetector


def callback_payload(attempt, receipt="GRP-RECEIPT-1"):
    return {"Body": {"stkCallback": {
        "MerchantRequestID": "MR-GRP",
        "CheckoutRequestID": attempt.provider_reference,
        "ResultCode": 0,
        "ResultDesc": "ok",
        "CallbackMetadata": {"Item": [
            {"Name": "Amount", "Value": float(attempt.amount)},
            {"Name": "MpesaReceiptNumber", "Value": receipt},
        ]},
    }}}


class GroupBillingBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plan = SubscriptionPlan.objects.create(
            name="Group Test Plan", plan_type="group_test",
            price=Decimal("45000"), billing_cycle="term",
            max_students=600, max_teachers=50, max_schools=3,
            audience="group",
            modules=["students", "results", "transport"],
            is_active=True,
        )
        cls.group = SchoolGroup.objects.create(
            name="Group Billing Network", group_type="chain")
        cls.school_a = School.objects.create(
            name="Group Billing Alpha", group=cls.group)
        cls.school_b = School.objects.create(
            name="Group Billing Beta", group=cls.group)

    def make_group_invoice(self, plan=None):
        return SubscriptionInvoice.create_for_group(
            group=self.group, plan=plan or type(self).plan)

    def make_attempt(self, invoice, reference):
        return PaymentAttempt.objects.create(
            group=self.group, invoice=invoice, amount=invoice.amount,
            status="pending", payment_method="mpesa_stk", provider="daraja",
            idempotency_key=f"grp-{reference}", provider_reference=reference)


class GroupInvoiceTests(GroupBillingBase):
    def test_group_invoice_is_issued_against_the_group(self):
        invoice = self.make_group_invoice()
        self.assertIsNone(invoice.school_id)
        self.assertEqual(invoice.group, self.group)
        self.assertEqual(invoice.amount, Decimal("45000"))
        self.assertTrue(invoice.payment_reference.startswith("GRP-"))
        self.assertEqual(invoice.status, "sent")
        self.assertEqual(invoice.billing_name, self.group.name)

    def test_detector_resolves_a_group_reference(self):
        invoice = self.make_group_invoice()
        result = PlanDetector.detect_plan(
            {"payment_reference": invoice.payment_reference,
             "amount": invoice.amount})
        self.assertEqual(result["confidence"], "high")
        self.assertEqual(result["group"], self.group)
        self.assertIsNone(result["school"])
        self.assertEqual(result["plan"], self.plan)


class GroupCallbackActivationTests(GroupBillingBase):
    def test_paid_group_invoice_unlocks_every_school(self):
        invoice = self.make_group_invoice()
        attempt = self.make_attempt(invoice, "ws_GRP_DEMO_1")

        PaymentOrchestrator.handle_callback(
            "daraja", callback_payload(attempt, "GRP-RECEIPT-1"))

        invoice.refresh_from_db()
        self.group.refresh_from_db()
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "succeeded")
        self.assertEqual(invoice.status, "paid")
        self.assertEqual(self.group.plan, self.plan)
        self.assertEqual(self.group.status, "active")
        self.assertTrue(self.group.is_valid())

        for school in (self.school_a, self.school_b):
            sub = SchoolSubscription.objects.get(school=school)
            self.assertEqual(sub.plan, self.plan)
            self.assertTrue(sub.is_valid())
            access = SchoolFeatureAccess.objects.get(school=school)
            self.assertTrue(access.students)
            self.assertTrue(access.results)
            self.assertTrue(access.transport)

        # One activation row for the group — the amount was paid once.
        log = PlanActivationLog.objects.get()
        self.assertIsNone(log.school_id)
        self.assertEqual(log.group, self.group)
        self.assertEqual(log.amount_paid, Decimal("45000"))

        # Revenue is booked against the group, never an arbitrary campus.
        entries = LedgerEntry.objects.all()
        self.assertEqual(entries.count(), 2)
        self.assertTrue(all(entry.group == self.group for entry in entries))
        self.assertTrue(all(entry.school_id is None for entry in entries))

    def test_duplicate_callback_does_not_charge_or_activate_twice(self):
        invoice = self.make_group_invoice()
        attempt = self.make_attempt(invoice, "ws_GRP_DEMO_2")
        payload = callback_payload(attempt, "GRP-RECEIPT-2")

        PaymentOrchestrator.handle_callback("daraja", payload)
        PaymentOrchestrator.handle_callback("daraja", payload)

        self.assertEqual(LedgerEntry.objects.count(), 2)
        self.assertEqual(PlanActivationLog.objects.count(), 1)

    def test_renewal_extends_the_group_from_its_current_expiry(self):
        invoice = self.make_group_invoice()
        PaymentOrchestrator.handle_callback(
            "daraja", callback_payload(self.make_attempt(invoice, "ws_GRP_3"),
                                       "GRP-RECEIPT-3"))
        first_end = SchoolGroup.objects.get(pk=self.group.pk).end_date

        renewal = self.make_group_invoice()
        PaymentOrchestrator.handle_callback(
            "daraja", callback_payload(self.make_attempt(renewal, "ws_GRP_4"),
                                       "GRP-RECEIPT-4"))
        second_end = SchoolGroup.objects.get(pk=self.group.pk).end_date

        from datetime import timedelta

        from .services.plan_activator import CYCLE_DAYS
        # A renewal restarts the day after the paid period ends, so no days
        # are lost and no overlap is granted.
        self.assertEqual(
            second_end, first_end + timedelta(days=CYCLE_DAYS["term"] + 1))
        self.assertEqual(PlanActivationLog.objects.count(), 2)

    def test_group_beyond_the_plan_allowance_is_never_activated(self):
        from results.groups import GroupPlanError

        single = SubscriptionPlan.objects.create(
            name="One Campus Plan", plan_type="group_one", price=Decimal("9000"),
            billing_cycle="term", max_schools=1, audience="group",
            modules=["students"], is_active=True)
        invoice = self.make_group_invoice(plan=single)
        attempt = self.make_attempt(invoice, "ws_GRP_5")

        with self.assertRaises(GroupPlanError):
            # The seat guardrail fires before any campus is touched.
            PlanActivator.activate_group(
                group=self.group, plan=single, invoice=invoice,
                payment_attempt=attempt, amount_paid=attempt.amount)

        self.group.refresh_from_db()
        self.assertIsNone(self.group.plan_id)
        self.assertFalse(
            SchoolSubscription.objects.filter(plan=single).exists())


class GroupInvoiceControlTowerTests(GroupBillingBase):
    def test_group_page_issues_an_invoice_with_a_reference(self):
        ceo = User.objects.create_superuser(
            username="gt_ceo", email="gt@x.test", password="pw12345!")
        self.client.force_login(ceo)
        response = self.client.post(
            f"/ceo/groups/{self.group.pk}/",
            {"action": "create_invoice", "invoice_plan": self.plan.pk})
        self.assertEqual(response.status_code, 302)

        invoice = SubscriptionInvoice.objects.get(group=self.group)
        self.assertIsNone(invoice.school_id)
        self.assertEqual(invoice.plan, self.plan)
        page = self.client.get(f"/ceo/groups/{self.group.pk}/")
        self.assertContains(page, invoice.payment_reference)
