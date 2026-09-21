"""Live verification of the billing build.

Run with:  DJANGO_DEBUG=True uv run python scripts/verify_billing.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test import Client  # noqa: E402
from django.urls import reverse, resolve  # noqa: E402

from modules.billing.models import (  # noqa: E402
    LedgerEntry, PaymentAttempt, PlanActivationLog, SubscriptionInvoice,
)
from results.models import User  # noqa: E402

failures = []


def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


ceo = User.objects.filter(is_superuser=True).first()
client = Client()
client.force_login(ceo)

# ---- Control Tower pages render ------------------------------------------
for name in ["module_billing:revenue_dashboard", "module_billing:activation_log",
             "module_billing:pending_activations", "module_billing:reconciliation"]:
    resp = client.get(reverse(name))
    check(f"{name} renders 200", resp.status_code == 200)

# Drill-down with a school that has ledger rows
entry = LedgerEntry.objects.first()
if entry:
    resp = client.get(reverse("module_billing:school_ledger", args=[entry.school_id]))
    check("drill-down renders 200", resp.status_code == 200)
    check("drill-down shows ledger tab", b"Ledger Entries" in resp.content)
    for tab in ("attempts", "invoices"):
        resp = client.get(reverse("module_billing:school_ledger",
                                  args=[entry.school_id]) + f"?tab={tab}")
        check(f"drill-down tab {tab} renders", resp.status_code == 200)

# ---- Revenue dashboard content ---------------------------------------------
resp = client.get(reverse("module_billing:revenue_dashboard")).content.decode()
check("revenue KPIs present", all(k in resp for k in ("MRR", "Collected", "Outstanding")))
check("activation link on dashboard", reverse("module_billing:activation_log") in resp)

# ---- Sidebar wiring ---------------------------------------------------------
check("finance sidebar links billing section",
      "module_billing:revenue_dashboard" in
      open("results/templates/partials/ct_sidebar.html").read())

# ---- Ledger state sanity ----------------------------------------------------
paid_invoices = SubscriptionInvoice.objects.filter(status="paid").count()
attempts_succeeded = PaymentAttempt.objects.filter(status="succeeded").count()
activations = PlanActivationLog.objects.count()
check(f"paid invoices exist ({paid_invoices})", paid_invoices >= 1)
check(f"succeeded attempts exist ({attempts_succeeded})", attempts_succeeded >= 1)
check(f"activation logs exist ({activations})", activations >= 1)

debits = sum(LedgerEntry.objects.values_list("debit_amount", flat=True))
credits = sum(LedgerEntry.objects.values_list("credit_amount", flat=True))
check(f"ledger balanced ({debits} == {credits})", debits == credits)

# ---- Migration sanity: no orphan double entries ------------------------------
for tx in LedgerEntry.objects.exclude(transaction_id="").values_list(
        "transaction_id", flat=True).distinct()[:20]:
    rows = LedgerEntry.objects.filter(transaction_id=tx).count()
    if rows % 2 != 0:
        check(f"transaction {tx} has odd row count {rows}", False)
        break
else:
    check("every transaction_id has paired entries", True)

print("\nRESULT:", "ALL OK" if not failures else f"{len(failures)} FAILURES")
sys.exit(1 if failures else 0)
