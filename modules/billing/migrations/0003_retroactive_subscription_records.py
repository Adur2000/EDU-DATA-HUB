"""Retroactive billing records for historical subscription payments.

Reads existing SubscriptionPayment rows (the pre-ledger renewal trail),
creates a SubscriptionInvoice per school + amount when none exists, and posts
the matching double-entry (cash_mpesa → revenue) so the ledger starts with
complete history. School denormalised fields are left exactly as they are.
"""
import uuid
from decimal import Decimal

from django.db import migrations
from django.utils import timezone as dj_tz


def _first_active_plan(apps):
    SubscriptionPlan = apps.get_model("results", "SubscriptionPlan")

    return SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order").first()


def backfill(apps, schema_editor):
    SubscriptionPayment = apps.get_model("module_documentation", "SubscriptionPayment")

    from modules.billing.models import LedgerEntry, SubscriptionInvoice

    plan = _first_active_plan(apps)
    seen = set()
    for payment in SubscriptionPayment.objects.filter(status="success").order_by("created_at"):
        school_id = payment.school_id
        year = payment.created_at.year
        # One retroactive invoice per school per year with the same amount.
        key = (school_id, year, str(payment.amount))
        invoice = None
        if key in seen:
            invoice = SubscriptionInvoice.objects.filter(
                school_id=school_id, amount=payment.amount,
                issued_at__year=year, status="paid").order_by("issued_at").first()
        else:
            seen.add(key)
            invoice = SubscriptionInvoice.objects.filter(
                school_id=school_id, amount=payment.amount,
                issued_at__year=year, status="paid").order_by("issued_at").first()
            if invoice is None:
                invoice = SubscriptionInvoice.objects.create(
                    invoice_number=f"INV-{year}-R{str(uuid.uuid4())[:5].upper()}",
                    payment_reference=f"SUB-{school_id}-{plan.pk if plan else 0}-"
                                      f"{int(payment.created_at.timestamp())}",
                    school_id=school_id, plan=plan,
                    amount=Decimal(str(payment.amount)),
                    currency=payment.currency or "KES",
                    billing_cycle=(plan.billing_cycle if plan else "monthly"),
                    status="paid",
                    issued_at=payment.created_at,
                    paid_at=payment.created_at,
                    description="Retroactive record — imported from renewal history",
                    line_items=[{"label": "Historical subscription payment",
                                 "qty": 1, "unit_amount": str(payment.amount),
                                 "total": str(payment.amount)}],
                )

        # Ledger double-entry keyed on the provider receipt so re-runs skip.
        transaction_id = (payment.checkout_request_id or payment.reference)[:64]
        if not transaction_id:
            continue
        if LedgerEntry.objects.filter(transaction_id=transaction_id).exists():
            continue
        try:
            LedgerEntry.create_double_entry(
                school=payment.school,
                debit_account="cash_mpesa", credit_account="revenue",
                amount=payment.amount,
                reference_type="subscription", reference_id=str(invoice.pk),
                method="mpesa_stk", transaction_id=transaction_id,
                description=f"Retroactive ledger entry — {invoice.invoice_number}",
                currency=payment.currency or "KES",
                created_by=payment.initiated_by,
            )
        except ValueError:
            continue  # zero-amount or malformed historical rows


def unbackfill(apps, schema_editor):
    """Data migrations are one-way for financial records — nothing is removed."""


class Migration(migrations.Migration):

    dependencies = [
        ("module_billing", "0002_paymentattempt_meta_upgradedowngrade"),
        ("module_documentation", "0002_fix_published_visibility"),
    ]

    operations = [
        migrations.RunPython(backfill, unbackfill),
    ]
