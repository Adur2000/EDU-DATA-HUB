"""Settings → Payment Settings.

Two jobs on one page, both reusing the existing money stack instead of a
second billing engine:

* **Platform subscription** — plan, expiry, and renewal through
  ``SubscriptionInvoice`` + ``PaymentOrchestrator`` (the M-Pesa/KCB STK push
  path). The renewal is recorded as a SubscriptionPayment so history survives
  provider retries, and the school's SchoolSubscription dates advance on
  success.
* **Client payment methods** — the school's own ``SchoolPaymentSettings`` row
  (provider, paybill/till/short code, reference format, description, receipt
  prefix) so its parents and students know where to send fees. Same form the
  tuition centre's settings page uses; provider credentials always stay with
  the platform.
"""
import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from results.models import SchoolSubscription, School

from .models import SubscriptionPayment, SubscriptionRenewalSettings

logger = logging.getLogger(__name__)


def _is_control(user):
    return user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")


@login_required
def payment_settings(request):
    school = getattr(request.user, "school", None)
    if school is None and _is_control(request.user):
        school = School.objects.order_by("name").first()
    if school is None:
        messages.error(request, "Your account is not linked to a school.")
        return redirect("dashboard")

    from modules.payments.models import SchoolPaymentSettings

    subscription = SchoolSubscription.objects.filter(school=school).select_related("plan").first()
    history = SubscriptionPayment.objects.filter(school=school).order_by("-created_at")[:20]
    # The school's own collection details — always the signed-in tenant's row.
    client_settings, _ = SchoolPaymentSettings.objects.get_or_create(
        school=school, defaults={"created_by": request.user},
    )

    # Which payment rails are actually usable right now — the form only
    # offers what is configured, and stale/default submissions fall back to
    # a rail that works instead of crashing on an incomplete one.
    kcb_available, kcb_label = False, "KCB Buni"
    try:
        from modules.billing.models import KcbBuniSettings

        _kcb = KcbBuniSettings.objects.first()
        kcb_available = bool(_kcb and _kcb.enabled and _kcb.is_configured)
        if kcb_available:
            kcb_label = (
                "KCB Buni" if _kcb.account_kind == "bank_account"
                else _kcb.get_account_kind_display()
            )
    except Exception:  # pragma: no cover - never block the settings page
        kcb_available = False

    daraja_available = False
    try:
        from modules.payments.models import PlatformPaymentConfiguration

        _dp = PlatformPaymentConfiguration.objects.filter(
            is_active=True, provider="mpesa_daraja").first()
        daraja_available = bool(_dp and _dp.is_complete)
    except Exception:  # pragma: no cover - never block the settings page
        daraja_available = False

    # Subscription & Offers Centre — claims are handled before the billing
    # actions below so a claim can never fall through into a renewal flow.
    from results.offer_claims import handle_school_claim_post, school_offer_context

    _claim_response = handle_school_claim_post(request)
    if _claim_response is not None:
        return _claim_response

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_client_payments":
            _save_client_payments(request, school, client_settings)
            return redirect("module_documentation:payment_settings")

        if action == "toggle_auto_renew":
            profile = SubscriptionRenewalSettings.objects.get_or_create(school=school)[0]
            profile.auto_renew_enabled = not profile.auto_renew_enabled
            profile.phone_number = request.POST.get("phone_number", profile.phone_number)
            profile.updated_by = request.user
            profile.save()
            messages.success(
                request,
                f"Auto-renewal reminders {'enabled' if profile.auto_renew_enabled else 'disabled'}.",
            )
            return redirect("module_documentation:payment_settings")

        if action == "renew":
            # Preferred path: the billing orchestrator (creates a Subscription
            # Invoice with a machine-readable payment_reference, then an STK
            # push through the selected provider adapter).
            from modules.billing.models import SubscriptionInvoice
            from modules.billing.services.payment_orchestrator import PaymentOrchestrator

            phone = (request.POST.get("phone_number") or "").strip()
            amount_raw = (request.POST.get("amount") or "").strip()
            profile, _ = SubscriptionRenewalSettings.objects.get_or_create(school=school)
            profile.phone_number = phone
            profile.updated_by = request.user
            profile.save()

            plan = getattr(subscription, "plan", None)
            amount = None
            if amount_raw:
                try:
                    amount = Decimal(amount_raw)
                except Exception:
                    amount = None
            if not amount or amount <= 0:
                amount = getattr(plan, "price", None) or Decimal("0")

            if amount <= 0:
                messages.error(
                    request,
                    "No renewal price is configured for your plan. Ask the Control Tower "
                    "to set a plan price, or enter an amount.",
                )
                return redirect("module_documentation:payment_settings")

            try:
                invoice = SubscriptionInvoice.create_for(
                    school=school, plan=plan, amount=amount,
                    description=f"Subscription renewal — {school.name}",
                )
                method = request.POST.get("payment_method", "mpesa_stk")
                if method not in ("mpesa_stk", "kcb_stk"):
                    method = "mpesa_stk"
                # Stale form or default selection: fall back to a rail that is
                # actually configured instead of failing on an incomplete one.
                if method == "mpesa_stk" and not daraja_available and kcb_available:
                    method = "kcb_stk"
                elif method == "kcb_stk" and not kcb_available and daraja_available:
                    method = "mpesa_stk"
                result = PaymentOrchestrator.initiate_payment(
                    school=school, invoice=invoice, phone=phone, user=request.user,
                    method=method,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            except Exception as exc:  # never leak raw errors to users
                logger.exception("Subscription renewal push failed")
                messages.error(
                    request,
                    "We could not start the payment right now. Please try again shortly.",
                )
            else:
                if result.get("success"):
                    channel = "KCB prompt" if method == "kcb_stk" else "M-Pesa prompt"
                    messages.success(
                        request,
                        f"A {channel} was sent to {phone}. Approve it to renew "
                        f"(invoice {invoice.invoice_number}).",
                    )
                else:
                    messages.error(request, result.get("message", "Payment could not be started."))
            return redirect("module_documentation:payment_settings")

    status_badge = "Inactive"
    if subscription:
        if subscription.is_valid():
            status_badge = "Active"
        elif subscription.end_date and subscription.end_date < timezone.localdate():
            status_badge = "Expired"

    renewal_settings, _ = SubscriptionRenewalSettings.objects.get_or_create(school=school)

    # Human-readable plan name for the subscription summary card. Plans can be
    # deleted (SET_NULL), so fall back to the stored plan_type label instead of
    # showing an empty card.
    plan_label = "No plan"
    if subscription is not None:
        plan_label = (
            subscription.plan.name if subscription.plan_id
            else subscription.get_plan_type_display()
        )

    # Payments that arrived but matched no plan — surfaced as a professional
    # "no plan for that amount" popup + banner so the school knows their
    # money is recorded while the Control Tower resolves the activation.
    from django.db.models import Q as _Q
    from modules.billing.models import PendingActivation

    pending_notices = list(
        PendingActivation.objects.filter(status="pending")
        .filter(_Q(school=school) | _Q(invoice__school=school))
        .select_related("invoice")[:3]
    )

    return render(request, "documentation/payment_settings.html", {
        **school_offer_context(school),
        "school": school,
        "subscription": subscription,
        "plan_label": plan_label,
        "status_badge": status_badge,
        "history": history,
        "renewal_settings": renewal_settings,
        "default_amount": getattr(getattr(subscription, "plan", None), "price", None) or "",
        "kcb_available": kcb_available,
        "kcb_label": kcb_label or "KCB Buni",
        "daraja_available": daraja_available,
        "pending_notices": pending_notices,
        "client_settings": client_settings,
        "providers": SchoolPaymentSettings.PROVIDER_CHOICES,
    })


def _save_client_payments(request, school, row):
    """Store the school's own collection details (no provider secrets here).

    Mirrors the tuition centre's settings form: the tenant only publishes the
    identifiers parents pay into, while credentials stay in the platform
    payment configuration.
    """
    fields = (
        "provider", "payments_enabled", "paybill_number", "till_number",
        "business_short_code", "account_reference_format",
        "default_payment_description", "receipt_prefix",
    )
    before = {name: getattr(row, name) for name in fields}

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

    after = {name: getattr(row, name) for name in fields}

    from results.audit import EVENT_TYPE_UPDATE, log_event

    event = log_event(
        request.user, school, "Updated client payment methods",
        action_type=EVENT_TYPE_UPDATE, module="payments",
        model_name="SchoolPaymentSettings", object_id=row.pk, request=request,
    )
    if event is not None:
        event.before = before
        event.after = after
        event.save(update_fields=["before", "after"])

    messages.success(
        request,
        "Client payment methods saved. Parents and students will see these "
        "details wherever your collection information is shown.",
    )
