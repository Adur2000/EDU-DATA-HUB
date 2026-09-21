"""End-to-end demo of the payment → detection → activation pipeline.

    DJANGO_DEBUG=True uv run python manage.py seed_plan_automation_demo

Creates a demo school + invoice, simulates a successful provider callback
through PaymentOrchestrator.handle_callback (no HTTP, no provider), and
prints the resulting state: ledger entries, activation log, queued emails.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from modules.billing.models import (
    LedgerEntry, PaymentAttempt, PlanActivationLog, SubscriptionInvoice,
)
from modules.billing.services.payment_orchestrator import PaymentOrchestrator
from results.models import School, SchoolSubscription, SubscriptionPlan


class Command(BaseCommand):
    help = "Seed a full plan-automation demo and print the state changes."

    def add_arguments(self, parser):
        parser.add_argument("--school-name", default="Automation Demo Academy")

    def handle(self, *args, **opts):
        school, _ = School.objects.get_or_create(
            name=opts["school_name"],
            defaults={"email": "demo@edudatahub.test"},
        )
        plan = SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order").first()
        if plan is None:
            self.stderr.write("No active plans exist — seed plans first.")
            return

        invoice = SubscriptionInvoice.create_for(
            school=school, plan=plan,
            description="Demo invoice for the automation pipeline",
        )
        self.stdout.write(f"✔ invoice {invoice.invoice_number} "
                          f"(ref {invoice.payment_reference}, KES {invoice.amount})")

        # Simulate the provider callback for this attempt. The push itself is
        # not made (no credentials in a demo); we craft the attempt directly.
        from django.db import transaction
        attempt = PaymentAttempt.objects.create(
            school=school, invoice=invoice, amount=invoice.amount,
            payment_method="mpesa_stk", provider="daraja", status="pending",
            idempotency_key=f"demo-{invoice.pk}-{int(timezone.now().timestamp())}",
            provider_reference=f"DEMO-{invoice.payment_reference[-12:]}",
        )
        payload = {
            "Body": {"stkCallback": {
                "MerchantRequestID": "DEMO-MR-1",
                "CheckoutRequestID": attempt.provider_reference,
                "ResultCode": 0,
                "ResultDesc": "The service request is processed successfully.",
                "CallbackMetadata": {"Item": [
                    {"Name": "Amount", "Value": float(invoice.amount)},
                    {"Name": "MpesaReceiptNumber", "Value": f"DEMO{timezone.now():%H%M%S}"},
                    {"Name": "PhoneNumber", "Value": 254700000000},
                ]},
            }},
        }

        before = (LedgerEntry.objects.count(), PlanActivationLog.objects.count())
        outcome = PaymentOrchestrator.handle_callback("daraja", payload)
        after = (LedgerEntry.objects.count(), PlanActivationLog.objects.count())

        attempt.refresh_from_db()
        invoice.refresh_from_db()
        sub = SchoolSubscription.objects.filter(school=school).select_related("plan").first()

        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("STATE CHANGES"))
        self.stdout.write(f"callback outcome        : {outcome.get('reason')}")
        self.stdout.write(f"payment attempt         : {attempt.status}")
        self.stdout.write(f"invoice status          : {invoice.status}")
        self.stdout.write(f"school subscription     : "
                          f"{sub.plan.name if sub and sub.plan else '—'} until "
                          f"{sub.end_date if sub else '—'}")
        self.stdout.write(f"ledger entries          : {before[0]} → {after[0]} "
                          f"(+{after[0] - before[0]}, 2 expected)")
        self.stdout.write(f"activation logs         : {before[1]} → {after[1]}")

        entries = LedgerEntry.objects.filter(school=school)
        for e in entries[:4]:
            self.stdout.write(f"   · {e.account} D{e.debit_amount}/C{e.credit_amount} "
                              f"tx={e.transaction_id}")
        from modules.email.models import EmailLog
        emails = EmailLog.objects.filter(
            idempotency_key__startswith=f"billing-confirm-").order_by("-created_at")[:3]
        self.stdout.write(f"confirmation emails     : "
                          f"{', '.join(str(e.pk)[:8] + ' ' + e.status for e in emails) or 'none'}")
        self.stdout.write(self.style.SUCCESS("✔ demo complete"))
