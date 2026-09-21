"""Control Tower Finance hub — one page, tabbed UI.

Tabs: Overview | Revenue (MTD) | Pending Activations | Activation Log |
Reconciliation | Platform Config.

Read-only data comes straight from the billing/payments models. Write
operations (pending-activation resolve/reject, platform credential save) POST
to the owning modules' views, which honour a ``return_to`` field so the user
lands back on the tab they were on — no financial logic is duplicated here.
(The settlement-CSV matching is the one exception: it is re-implemented below,
mirroring modules.billing.views_ct.reconciliation, so results can render
immediately on this page.)
"""
import csv
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.db.models import Sum
from django.shortcuts import render
from django.utils import timezone

from .models import SchoolSubscription

TABS = ("overview", "revenue", "pending", "activations", "recon", "platform")

PAGE_SIZE = 15  # financial tables paginate at 15 rows per the billing spec


def _month_bounds():
    now = timezone.localtime()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if now.month == 12:
        nxt = now.replace(year=now.year + 1, month=1, day=1)
    else:
        nxt = now.replace(month=now.month + 1, day=1)
    return start, nxt


def _mask(value, keep=3):
    """Same masking shape as modules.payments.views._mask."""
    value = value or ""
    if not value:
        return ""
    return value[:keep] + "*" * max(4, len(value) - keep)


def finance(request):
    from modules.billing.models import (
        LedgerEntry, PaymentAttempt, PendingActivation, PlanActivationLog,
    )
    from modules.payments.models import PlatformPaymentConfiguration
    from results.models import School, SubscriptionPlan

    tab = request.GET.get("tab", "overview")
    if tab not in TABS:
        tab = "overview"

    # ---- Overview tab (legacy subscription table) --------------------------
    subscriptions = SchoolSubscription.objects.select_related("school", "plan").all()
    total_collected = 0
    active_count = 0
    expired_count = 0
    for sub in subscriptions:
        if sub.end_date and sub.end_date >= date.today():
            sub.status = "Active"
            active_count += 1
        else:
            sub.status = "Expired"
            expired_count += 1
        sub.days_left = (sub.end_date - date.today()).days if sub.end_date else 0
        sub.amount_paid = getattr(sub, "amount_paid", 0)
        total_collected += sub.amount_paid

    # ---- Revenue (MTD) tab — mirrors billing.views_ct.revenue_dashboard ----
    m_start, m_end = _month_bounds()
    mtd_revenue = LedgerEntry.objects.filter(
        account="revenue", posted_at__gte=m_start, posted_at__lt=m_end,
    ).aggregate(v=Sum("credit_amount"))["v"] or Decimal("0")

    collected = LedgerEntry.objects.filter(
        account__startswith="cash_", debit_amount__gt=0,
        posted_at__gte=m_start, posted_at__lt=m_end,
    ).aggregate(v=Sum("debit_amount"))["v"] or Decimal("0")

    ar = LedgerEntry.objects.filter(account="accounts_receivable").aggregate(
        d=Sum("debit_amount"), c=Sum("credit_amount"))
    outstanding = (ar["d"] or Decimal("0")) - (ar["c"] or Decimal("0"))

    failed_mtd = PaymentAttempt.objects.filter(
        status="failed", initiated_at__gte=m_start, initiated_at__lt=m_end)
    failed_count = failed_mtd.count()
    recovered = PaymentAttempt.objects.filter(
        status="succeeded",
        school__in=failed_mtd.values("school_id"),
        invoice__in=failed_mtd.exclude(invoice=None).values("invoice_id"),
        initiated_at__gte=m_start,
    ).values("invoice_id").distinct().count()
    failed_with_invoice = failed_mtd.exclude(invoice=None).values(
        "invoice_id").distinct().count()
    recovery_rate = (
        round(100 * recovered / failed_with_invoice, 1) if failed_with_invoice else 0.0
    )

    by_method = (
        LedgerEntry.objects.filter(
            account__startswith="cash_", debit_amount__gt=0,
            posted_at__gte=m_start, posted_at__lt=m_end,
        ).values("payment_method").annotate(total=Sum("debit_amount"))
        .order_by("-total")
    )
    method_total = sum((row["total"] for row in by_method), Decimal("0")) or Decimal("1")
    breakdown = [
        {
            "method": (row["payment_method"] or "other").replace("_", " ").title(),
            "total": row["total"],
            "pct": round(100 * row["total"] / method_total, 1),
        }
        for row in by_method
    ]

    recent_activations = PlanActivationLog.objects.select_related(
        "school", "plan").order_by("-activated_at")[:6]
    pending_count = PendingActivation.objects.filter(status="pending").count()

    # ---- Pending Activations tab -------------------------------------------
    pending_rows = PendingActivation.objects.filter(status="pending").select_related(
        "school", "plan", "invoice").order_by("-created_at")
    schools = School.objects.order_by("name")
    plans = SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order")

    # ---- Activation Log tab --------------------------------------------------
    activation_rows = PlanActivationLog.objects.select_related(
        "school", "plan", "previous_plan", "invoice", "payment_attempt",
    ).order_by("-activated_at")
    show_all = request.GET.get("all") == "1"
    if not show_all:
        activation_rows = activation_rows[:PAGE_SIZE]

    # ---- Reconciliation tab — mirrors views_ct.reconciliation ---------------
    recon_result = None
    if request.method == "POST" and request.POST.get("action") == "recon_upload":
        tab = "recon"  # stay on the tab that was submitted from
        file = request.FILES.get("settlement")
        if not file:
            messages.error(request, "Choose a settlement CSV to upload.")
        else:
            try:
                text = file.read().decode("utf-8-sig", errors="replace")
                reader = csv.DictReader(text.splitlines())
                column = next(
                    (c for c in (reader.fieldnames or [])
                     if c and c.strip().lower() in
                     ("transaction_id", "receipt", "receipt_number", "mpesa_receipt_number",
                      "transaction id", "trans_id", "transactionid", "ref", "reference")),
                    None,
                )
                if not column:
                    raise ValueError(
                        "No transaction-id column found. Expected a header like "
                        "'transaction_id', 'receipt' or 'reference'.")
                settlement_ids = []
                for row in reader:
                    value = (row.get(column) or "").strip()
                    if value:
                        settlement_ids.append(value)

                ledger_ids = LedgerEntry.transaction_ids_for()
                matched = [t for t in settlement_ids if t in ledger_ids]
                orphaned = [t for t in settlement_ids if t not in ledger_ids]
                in_ledger_only = sorted(ledger_ids - set(settlement_ids))
                recon_result = {
                    "matched": matched, "orphaned": orphaned,
                    "in_ledger_only": in_ledger_only[:50],
                    "counts": (len(matched), len(orphaned), len(in_ledger_only)),
                }
            except Exception as exc:  # noqa: BLE001 — user-facing error
                messages.error(request, f"Reconciliation failed: {exc}")

    # ---- Platform Config tab -------------------------------------------------
    pay_config = PlatformPaymentConfiguration.objects.filter(is_active=True).first()
    masked = {}
    if pay_config:
        masked = {
            "consumer_key": _mask(pay_config.consumer_key),
            "consumer_secret": _mask(pay_config.consumer_secret),
            "passkey": _mask(pay_config.passkey),
        }

    return render(request, "results/finance.html", {
        "tab": tab,
        # overview
        "subscriptions": subscriptions,
        "total_collected": total_collected,
        "active_count": active_count,
        "expired_count": expired_count,
        # revenue (MTD)
        "mtd_revenue": mtd_revenue, "collected": collected,
        "outstanding": outstanding, "failed_count": failed_count,
        "recovery_rate": recovery_rate, "breakdown": breakdown,
        "recent_activations": recent_activations,
        "pending_count": pending_count,
        "month_label": m_start.strftime("%B %Y"),
        # pending activations
        "pending_rows": pending_rows, "schools": schools, "plans": plans,
        # activation log
        "activation_rows": activation_rows,
        "show_all": show_all, "page_size": PAGE_SIZE,
        # reconciliation
        "recon_result": recon_result,
        # platform config
        "pay_config": pay_config, "masked": masked,
    })
