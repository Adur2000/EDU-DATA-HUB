# Backfill: link existing Fee payments to their matching Invoice and recompute
# each invoice's paid / balance / status so historic data matches the new
# auto-linking behaviour introduced in Fee.save().
from decimal import Decimal

from django.db import migrations
from django.db.models import Sum


def backfill_fee_invoice_links(apps, schema_editor):
    Fee = apps.get_model("results", "Fee")
    Invoice = apps.get_model("results", "Invoice")

    # 1) Link every unlinked fee to its student + term invoice (fallback latest)
    for fee in Fee.objects.filter(invoice_id__isnull=True).select_related("student").iterator():
        linked = (
            Invoice.objects.filter(
                student_id=fee.student_id, term=fee.term
            ).order_by("-id").first()
        )
        if linked is None:
            linked = (
                Invoice.objects.filter(student_id=fee.student_id)
                .order_by("-id")
                .first()
            )
        if linked is not None:
            fee.invoice_id = linked.id
            fee.save(update_fields=["invoice_id"])

    # 2) Recompute paid / balance / status for every invoice
    for inv in Invoice.objects.iterator():
        paid = (
            Fee.objects.filter(invoice_id=inv.id)
            .aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        inv.paid_amount = paid
        inv.balance = inv.grand_total - paid
        if inv.balance <= 0:
            inv.status = "Paid"
            inv.balance = Decimal("0.00")
        elif paid > 0:
            inv.status = "Partially Paid"
        else:
            inv.status = "Pending"
        inv.save(update_fields=["paid_amount", "balance", "status"])


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0044_student_student_type"),
    ]

    operations = [
        migrations.RunPython(backfill_fee_invoice_links, noop),
    ]
