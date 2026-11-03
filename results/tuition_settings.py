"""Tuition Room → Settings (tenant administrators).

Two jobs on one page, both reusing the existing money stack instead of a
second billing engine:

* **Platform subscription** — plan, live days-left countdown, renewal through
  ``SubscriptionInvoice`` + ``PaymentOrchestrator`` (the same M-Pesa/KCB STK
  push path the school admin's Payment Settings page uses), the auto-renew
  preference, and recent subscription payments. Paying here is paying the
  Control Tower.
* **Client payment methods** — the centre's own ``SchoolPaymentSettings`` row
  (provider, paybill/till/short code, reference format, description, receipt
  prefix) so its parents and students know where to send fees.

Authorization is enforced at the URL layer with ``tuition_guard("admin")``:
the tenant comes from the signed-in user, never from the request body, and a
tutor or portal account cannot reach the view at all.
"""

import logging

from django.contrib import messages
from django.shortcuts import redirect, render

from .audit import EVENT_TYPE_UPDATE, log_event

logger = logging.getLogger(__name__)

#: Keep the history table short — the Control Tower owns the full ledger.
_HISTORY_ROWS = 10


def _payment_rails():
    """Which provider rails are actually usable right now.

    A stale form or default selection must never fail on an incomplete rail;
    the view falls back to one that is configured.
    """
    kcb_available, kcb_label = False, "KCB Buni"
    try:
        from modules.billing.models import KcbBuniSettings

        row = KcbBuniSettings.objects.first()
        kcb_available = bool(row and row.enabled and row.is_configured)
        if kcb_available:
            kcb_label = ("KCB Buni" if row.account_kind == "bank_account"
                         else row.get_account_kind_display())
    except Exception:  # pragma: no cover - never block the settings page
        kcb_available = False

    daraja_available = False
    try:
        from modules.payments.models import PlatformPaymentConfiguration

        row = PlatformPaymentConfiguration.objects.filter(
            is_active=True, provider="mpesa_daraja").first()
        daraja_available = bool(row and row.is_complete)
    except Exception:  # pragma: no cover - never block the settings page
        daraja_available = False

    return daraja_available, kcb_available, kcb_label


def tuition_settings(request):
    school = getattr(request.user, "school", None)
    if school is None:
        messages.error(request, "Your account is not linked to a tuition centre.")
        return redirect("tuition_dashboard")

    from modules.documentation.models import (
        SubscriptionPayment, SubscriptionRenewalSettings)
    from modules.payments.models import SchoolPaymentSettings
    from results.models import SchoolSubscription

    subscription = (SchoolSubscription.objects.filter(school=school)
                    .select_related("plan").first())
    renewal_settings, _ = SubscriptionRenewalSettings.objects.get_or_create(school=school)
    client_settings, _ = SchoolPaymentSettings.objects.get_or_create(school=school)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "save_client_payments":
            _save_client_payments(request, school, client_settings)
            return redirect("tuition_settings")
        if action == "toggle_auto_renew":
            _toggle_auto_renew(request, school, renewal_settings)
            return redirect("tuition_settings")
        if action == "renew":
            _renew(request, school, subscription, renewal_settings)
            return redirect("tuition_settings")

    daraja_available, kcb_available, kcb_label = _payment_rails()
    plan = getattr(subscription, "plan", None)

    history = (SubscriptionPayment.objects.filter(school=school)
               .order_by("-created_at")[:_HISTORY_ROWS])

    # Payments that arrived but matched no plan — surfaced the same way the
    # school admin page does, so nobody thinks their money vanished.
    from django.db.models import Q as _Q

    from modules.billing.models import PendingActivation

    pending_notices = list(
        PendingActivation.objects.filter(status="pending")
        .filter(_Q(school=school) | _Q(invoice__school=school))
        .select_related("invoice")[:3]
    )

    from .tuition_context import sidebar_subscription

    return render(request, "results/tuition/settings.html", {
        "section": "settings",
        "school": school,
        "subscription": subscription,
        "plan": plan,
        "side_sub": sidebar_subscription(school),
        "renewal_settings": renewal_settings,
        "client_settings": client_settings,
        "providers": SchoolPaymentSettings.PROVIDER_CHOICES,
        "history": history,
        "default_amount": getattr(plan, "price", None) or "",
        "daraja_available": daraja_available,
        "kcb_available": kcb_available,
        "kcb_label": kcb_label,
        "pending_notices": pending_notices,
    })


def _renew(request, school, subscription, renewal_settings):
    """Start a renewal collection for the platform subscription."""
    from decimal import Decimal

    from modules.billing.models import SubscriptionInvoice
    from modules.billing.services.payment_orchestrator import PaymentOrchestrator

    phone = (request.POST.get("phone_number") or "").strip()
    renewal_settings.phone_number = phone
    renewal_settings.updated_by = request.user
    renewal_settings.save()

    plan = getattr(subscription, "plan", None)
    if plan is None:
        messages.error(
            request,
            "No subscription plan is attached to this centre yet. The Control "
            "Tower sets the plan and price before a renewal can be paid here.",
        )
        return

    raw_amount = (request.POST.get("amount") or "").strip()
    amount = None
    try:
        amount = Decimal(raw_amount) if raw_amount else None
    except Exception:
        amount = None
    if not amount or amount <= 0:
        amount = getattr(plan, "price", None) or Decimal("0")
    if amount <= 0:
        messages.error(
            request,
            "No renewal price is configured for your plan. Ask the Control "
            "Tower to set a plan price, or enter an amount.",
        )
        return
    if not phone:
        messages.error(request, "Enter the phone number that should receive the prompt.")
        return

    from modules.payments.models import PlatformPaymentConfiguration
    from modules.billing.models import KcbBuniSettings

    daraja_available = bool(PlatformPaymentConfiguration.objects.filter(
        is_active=True, provider="mpesa_daraja").first())
    kcb_available = bool(KcbBuniSettings.objects.first())

    method = (request.POST.get("payment_method") or "mpesa_stk").strip()
    if method not in ("mpesa_stk", "kcb_stk"):
        method = "mpesa_stk"
    if method == "mpesa_stk" and not daraja_available and kcb_available:
        method = "kcb_stk"
    elif method == "kcb_stk" and not kcb_available and daraja_available:
        method = "mpesa_stk"

    try:
        invoice = SubscriptionInvoice.create_for(
            school=school, plan=plan, amount=amount,
            description=f"Subscription renewal — {school.name}",
        )
        result = PaymentOrchestrator.initiate_payment(
            school=school, invoice=invoice, phone=phone, user=request.user,
            method=method,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return
    except Exception:
        logger.exception("Tuition subscription renewal failed")
        messages.error(
            request,
            "We could not start the payment right now. Please try again shortly.",
        )
        return

    if result.get("success"):
        channel = "KCB prompt" if method == "kcb_stk" else "M-Pesa prompt"
        messages.success(
            request,
            f"A {channel} was sent to {phone}. Approve it to renew "
            f"(invoice {invoice.invoice_number}).",
        )
    else:
        messages.error(request, result.get("message", "Payment could not be started."))


def _toggle_auto_renew(request, school, renewal_settings):
    renewal_settings.auto_renew_enabled = not renewal_settings.auto_renew_enabled
    renewal_settings.updated_by = request.user
    renewal_settings.save()
    messages.success(
        request,
        "Auto-renewal reminders "
        f"{'enabled' if renewal_settings.auto_renew_enabled else 'disabled'}.",
    )


def _save_client_payments(request, school, row):
    """Store the centre's own collection details (no provider secrets here).

    Mirrors the Control Tower's school payment settings form, but the school
    is always the signed-in tenant's own.
    """
    before = {
        "provider": row.provider,
        "payments_enabled": row.payments_enabled,
        "paybill_number": row.paybill_number,
        "till_number": row.till_number,
        "business_short_code": row.business_short_code,
        "account_reference_format": row.account_reference_format,
        "default_payment_description": row.default_payment_description,
        "receipt_prefix": row.receipt_prefix,
    }

    row.provider = (request.POST.get("provider") or row.provider).strip()
    row.payments_enabled = request.POST.get("payments_enabled") == "on"
    row.paybill_number = (request.POST.get("paybill_number") or "").strip()
    row.till_number = (request.POST.get("till_number") or "").strip()
    row.business_short_code = (request.POST.get("business_short_code") or "").strip()
    row.account_reference_format = (
        request.POST.get("account_reference_format") or "{student_id}").strip()
    row.default_payment_description = (
        request.POST.get("default_payment_description")
        or "School fees payment").strip()
    row.receipt_prefix = (request.POST.get("receipt_prefix") or "").strip()[:10]
    row.is_active = True
    row.updated_by = request.user
    row.save()

    after = {
        "provider": row.provider,
        "payments_enabled": row.payments_enabled,
        "paybill_number": row.paybill_number,
        "till_number": row.till_number,
        "business_short_code": row.business_short_code,
        "account_reference_format": row.account_reference_format,
        "default_payment_description": row.default_payment_description,
        "receipt_prefix": row.receipt_prefix,
    }
    event = log_event(
        request.user, school,
        "Updated the centre's client payment methods",
        action_type=EVENT_TYPE_UPDATE, module="tuition",
        model_name="SchoolPaymentSettings", object_id=row.pk, request=request,
    )
    if event is not None:
        event.before = before
        event.after = after
        event.save(update_fields=["before", "after"])

    messages.success(
        request,
        "Payment methods saved. Parents and students will see these details "
        "wherever the centre's collection information is shown.",
    )
