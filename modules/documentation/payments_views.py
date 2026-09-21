"""Settings → Payment Settings.

Shows the school's subscription card (plan, price, expiry, status), collects
the billing phone number, and renews via the existing payments module's
provider stack (M-Pesa STK push; KCB-compatible provider selection). The
renewal is recorded as a SubscriptionPayment so history survives provider
retries, and the school's SchoolSubscription dates advance on success.
"""
import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from results.models import AuditLog, SchoolSubscription, School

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

    subscription = SchoolSubscription.objects.filter(school=school).select_related("plan").first()
    history = SubscriptionPayment.objects.filter(school=school).order_by("-created_at")[:20]

    if request.method == "POST":
        action = request.POST.get("action")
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
                result = PaymentOrchestrator.initiate_payment(
                    school=school, invoice=invoice, phone=phone, user=request.user,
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
                    messages.success(
                        request,
                        f"An M-Pesa prompt was sent to {phone}. Approve it to renew "
                        f"(invoice {invoice.invoice_number}).",
                    )
                else:
                    messages.error(request, result.get("message", "Payment could not be started."))
            return redirect("module_documentation:payment_settings")

    status_badge = "Inactive"
    if subscription:
        if subscription.is_valid():
            status_badge = "Active"
        elif subscription.plan_type == "expired" or (
            subscription.end_date and str(subscription.end_date) < str(subscription.end_date)
        ):
            status_badge = "Expired"
        else:
            status_badge = "Inactive"

    renewal_settings, _ = SubscriptionRenewalSettings.objects.get_or_create(school=school)
    return render(request, "documentation/payment_settings.html", {
        "school": school,
        "subscription": subscription,
        "status_badge": status_badge,
        "history": history,
        "renewal_settings": renewal_settings,
        "default_amount": getattr(getattr(subscription, "plan", None), "price", None) or "",
    })
