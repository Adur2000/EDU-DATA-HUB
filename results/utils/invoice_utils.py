from django.db.models import Max
from datetime import datetime
from results.models import Invoice


def generate_invoice_number():
    year = datetime.now().year

    last_invoice = Invoice.objects.filter(
        invoice_number__startswith=f"INV-{year}"
    ).aggregate(Max("id"))["id__max"]

    next_id = (last_invoice or 0) + 1

    return f"INV-{year}-{next_id:05d}"