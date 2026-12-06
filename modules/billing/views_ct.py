"""Control Tower billing views — revenue, drill-down, reconciliation,
pending activations and the activation log. Super-admin access only."""
import csv
import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from results.help_reachout import is_control_tower

from .models import (
    LedgerEntry, PaymentAttempt, PendingActivation, PlanActivationLog,
    SubscriptionInvoice,
)

logger = logging.getLogger(__name__)

PAGE_SIZE = 15  # financial tables paginate at 15 rows per the spec


def _month_bounds():
    now = timezone.localtime()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if now.month == 12:
        nxt = now.replace(year=now.year + 1, month=1, day=1)
    else:
        nxt = now.replace(month=now.month + 1, day=1)
    return start, nxt


def _ct(request):
    if not is_control_tower(request.user):
        messages.error(request, "Control Tower access required.")
        return None
    return request


# --------------------------------------------------------------------------
# View A — Revenue dashboard (month-to-date)
# --------------------------------------------------------------------------
@login_required
def revenue_dashboard(request):
    if not _ct(request):
        return redirect("dashboard")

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

    # Recovery: failed attempts later followed by a success for the same
    # invoice + school.
    recovered = PaymentAttempt.objects.filter(
        status="succeeded",
        school__in=failed_mtd.values("school_id"),
        invoice__in=failed_mtd.exclude(invoice=None).values("invoice_id"),
        initiated_at__gte=m_start,
    ).values("invoice_id").distinct().count()
    failed_with_invoice = failed_mtd.exclude(invoice=None).values(
        "invoice_id").distinct().count()
    recovery_rate = round(100 * recovered / failed_with_invoice, 1) if failed_with_invoice else 0.0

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
        "school", "group", "plan").order_by("-activated_at")[:6]
    pending_count = PendingActivation.objects.filter(status="pending").count()

    return render(request, "billing/revenue_dashboard.html", {
        "mtd_revenue": mtd_revenue, "collected": collected,
        "outstanding": outstanding, "failed_count": failed_count,
        "recovery_rate": recovery_rate, "breakdown": breakdown,
        "recent_activations": recent_activations,
        "pending_count": pending_count,
        "month_label": m_start.strftime("%B %Y"),
    })


# --------------------------------------------------------------------------
# View B — School drill-down (ledger / attempts / invoices, 3 tabs)
# --------------------------------------------------------------------------
@login_required
def school_ledger(request, school_id):
    if not _ct(request):
        return redirect("dashboard")

    from results.models import School

    school = get_object_or_404(School, pk=school_id)
    tab = request.GET.get("tab", "ledger")

    if tab == "attempts":
        rows = PaymentAttempt.objects.filter(school=school).order_by("-initiated_at")
    elif tab == "invoices":
        rows = SubscriptionInvoice.objects.filter(school=school).order_by("-issued_at")
    else:
        tab = "ledger"
        rows = LedgerEntry.objects.filter(school=school).order_by("-posted_at")

    total = request.GET.get("all") == "1"
    rows = list(rows[: None if total else PAGE_SIZE])

    return render(request, "billing/school_ledger.html", {
        "school": school, "tab": tab, "rows": rows,
        "page_size": PAGE_SIZE, "show_all": total,
    })


# --------------------------------------------------------------------------
# View C — Reconciliation (upload a settlement CSV, match by transaction_id)
# --------------------------------------------------------------------------
@login_required
def reconciliation(request):
    if not _ct(request):
        return redirect("dashboard")

    result = None
    if request.method == "POST" and request.FILES.get("settlement"):
        file = request.FILES["settlement"]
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
            result = {
                "matched": matched, "orphaned": orphaned,
                "in_ledger_only": in_ledger_only[:50],
                "counts": (len(matched), len(orphaned), len(in_ledger_only)),
            }
        except Exception as exc:  # noqa: BLE001 — user-facing error
            messages.error(request, f"Reconciliation failed: {exc}")
        return redirect("module_billing:reconciliation")

    return render(request, "billing/reconciliation.html", {"result": result})


# --------------------------------------------------------------------------
# View D — Pending activation queue
# --------------------------------------------------------------------------
@login_required
def pending_activations(request):
    if not _ct(request):
        return redirect("dashboard")

    rows = PendingActivation.objects.filter(status="pending").select_related(
        "school", "plan", "invoice").order_by("-created_at")

    if request.method == "POST":
        # The Finance hub tabbed page posts here with return_to set; keep the
        # user on that page instead of bouncing to the standalone URL.
        success_redirect = (
            redirect("/finance/?tab=pending")
            if request.POST.get("return_to") == "finance_hub"
            else redirect("module_billing:pending_activations")
        )
        row = get_object_or_404(PendingActivation, pk=request.POST.get("pk"),
                                status="pending")
        action = request.POST.get("action")
        if action == "reject":
            row.status = "rejected"
            row.resolved_by = request.user
            row.resolved_at = timezone.now()
            row.notes = (request.POST.get("notes") or row.notes)[:2000]
            row.save()
            messages.success(request, "Payment rejected and archived.")
            return success_redirect

        if action == "resolve":
            from results.models import School, SubscriptionPlan
            from .services.plan_activator import PlanActivator

            school = School.objects.filter(pk=request.POST.get("school")).first()
            plan = SubscriptionPlan.objects.filter(pk=request.POST.get("plan"), is_active=True).first()
            if school is None or plan is None:
                messages.error(request, "Pick both a school and a plan to resolve.")
                return success_redirect
            try:
                PlanActivator.activate(
                    school=school, plan=plan, invoice=row.invoice,
                    amount_paid=row.amount or Decimal("0"),
                    activated_by=str(request.user.pk), payment_method="manual",
                )
            except Exception as exc:  # noqa: BLE001
                messages.error(request, f"Activation failed: {exc}")
                return success_redirect
            row.status = "resolved"
            row.school = school
            row.plan = plan
            row.resolved_by = request.user
            row.resolved_at = timezone.now()
            row.save()
            messages.success(request, f"Activated {plan.name} for {school.name}.")
            return success_redirect

    from results.models import School, SubscriptionPlan

    return render(request, "billing/pending_activations.html", {
        "rows": rows,
        "schools": School.objects.order_by("name"),
        "plans": SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order"),
    })


# --------------------------------------------------------------------------
# View E — Activation log
# --------------------------------------------------------------------------
@login_required
def activation_log(request):
    if not _ct(request):
        return redirect("dashboard")

    rows = PlanActivationLog.objects.select_related(
        "school", "group", "plan", "previous_plan", "invoice",
        "payment_attempt",
    ).order_by("-activated_at")
    if request.GET.get("all") != "1":
        rows = rows[:PAGE_SIZE]
    return render(request, "billing/activation_log.html", {
        "rows": rows, "show_all": request.GET.get("all") == "1",
        "page_size": PAGE_SIZE,
    })


# --------------------------------------------------------------------------
# View F — Attempt list for the drill-down "Payment Attempts" tab (JSON API
# used by the finance dashboard's failed-payments card drill-through)
# --------------------------------------------------------------------------
@login_required
def failed_attempts_api(request):
    if not _ct(request):
        return JsonResponse({"error": "forbidden"}, status=403)
    m_start, m_end = _month_bounds()
    rows = PaymentAttempt.objects.filter(
        status="failed", initiated_at__gte=m_start, initiated_at__lt=m_end,
    ).select_related("school", "invoice").order_by("-initiated_at")[:50]
    return JsonResponse({"rows": [
        {
            "school": r.school.name,
            "amount": str(r.amount),
            "method": r.payment_method,
            "reason": r.failure_reason,
            "at": r.initiated_at.strftime("%d %b %Y %H:%M"),
        } for r in rows
    ]})

