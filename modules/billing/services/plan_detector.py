"""PlanDetector — resolve an incoming payment to (school, plan, invoice).

Three layers, first match wins:
  1. Reference lookup   — invoice.payment_reference   (confidence: high)
  2. Amount matching    — unique active plan price     (confidence: medium)
  3. Manual review      — PendingActivation queue      (confidence: none)
"""
import logging

from django.core.cache import cache
from django.db import transaction

from ..models import PendingActivation, SubscriptionInvoice

logger = logging.getLogger(__name__)

PLAN_CACHE_KEY = "billing.active_plans"
PLAN_CACHE_TTL = 300  # 5 minutes, per the performance spec


def active_plans():
    """Cached list of active plans (SubscriptionPlan rows)."""
    from results.models import SubscriptionPlan

    plans = cache.get(PLAN_CACHE_KEY)
    if plans is None:
        plans = list(SubscriptionPlan.objects.filter(is_active=True))
        cache.set(PLAN_CACHE_KEY, plans, PLAN_CACHE_TTL)
    return plans


def clear_plan_cache():
    cache.delete(PLAN_CACHE_KEY)


class PlanDetector:
    @classmethod
    def detect_plan(cls, payment_payload):
        """Return ``{school, plan, invoice, confidence, reason}``.

        ``payment_payload`` keys used: payment_reference, amount, currency,
        provider_reference, transaction_id (all optional but amount/currency
        power layer 2).
        """
        # ---- Layer 1: reference lookup (high confidence) ------------------
        reference = (payment_payload.get("payment_reference") or "").strip()
        if reference:
            invoice = (
                SubscriptionInvoice.objects
                .select_related("school", "group", "plan")
                .filter(payment_reference=reference).first()
            )
            if invoice and invoice.plan and invoice.status != "void":
                return {
                    "school": invoice.school,
                    "group": invoice.group,
                    "plan": invoice.plan,
                    "invoice": invoice,
                    "confidence": "high",
                    "reason": f"invoice {invoice.invoice_number} matched by payment_reference",
                }
            if invoice and not invoice.plan:
                # Invoice without a plan — still trusted for its subject.
                return {
                    "school": invoice.school, "group": invoice.group,
                    "plan": None, "invoice": invoice,
                    "confidence": "medium",
                    "reason": "invoice matched but has no plan attached",
                }

        # ---- Layer 2: unique amount match (medium confidence) -------------
        amount = payment_payload.get("amount")
        currency = payment_payload.get("currency") or "KES"
        if amount is not None:
            try:
                amount = __import__("decimal").Decimal(str(amount))
            except Exception:
                amount = None
        if amount is not None:
            matches = [p for p in active_plans() if p.price == amount]
            # Only meaningful when the plans share the paid currency (KES by
            # default); multi-currency setups add a currency field to plans.
            if len(matches) == 1:
                return {
                    "school": None, "group": None, "plan": matches[0],
                    "invoice": None, "confidence": "medium",
                    "reason": f"unique active plan priced at {amount} {currency}",
                }
            if len(matches) > 1:
                return {
                    "school": None, "group": None, "plan": None,
                    "invoice": None, "confidence": "ambiguous",
                    "reason": f"{len(matches)} active plans share price {amount} {currency} — pick one in Pending Activations",
                }

            # ---- Layer 2b: exact unpaid-invoice match (mid-cycle price edits)
            # An invoice keeps the amount it was issued at. If the admin
            # changed a plan's price after an invoice went out, the payment
            # still resolves to that invoice's school + plan instead of
            # failing closed. Only unpaid invoices qualify, so this can never
            # double-settle a paid one (paid ones hit Layer 1 by reference).
            inv_qs = SubscriptionInvoice.objects.filter(
                amount=amount, status__in=("sent", "overdue"),
                plan__isnull=False,
            ).exclude(school__isnull=True, group__isnull=True)
            inv_count = inv_qs.count()
            if inv_count == 1:
                inv = inv_qs.select_related("school", "group", "plan").get()
                return {
                    "school": inv.school, "group": inv.group,
                    "plan": inv.plan, "invoice": inv,
                    "confidence": "medium",
                    "reason": (f"unpaid invoice {inv.invoice_number} matched "
                               f"by amount {amount} {currency}"),
                }
            if inv_count > 1:
                return {
                    "school": None, "group": None, "plan": None,
                    "invoice": None, "confidence": "ambiguous",
                    "reason": (f"{inv_count} unpaid invoices share amount "
                               f"{amount} {currency} — pick one in Pending "
                               "Activations"),
                }

            # No exact match — say precisely why, so Control Tower and the
            # school-facing notice read professionally.
            prices = [p.price for p in active_plans() if p.price is not None]
            cheapest = min(prices) if prices else None
            if cheapest is not None and amount < cheapest:
                reason = (f"No plan for this amount — KES {amount} paid is below the "
                          f"cheapest plan (KES {cheapest}).")
            elif prices:
                reason = (f"No plan for this amount — KES {amount} does not match "
                          f"any active plan price.")
            else:
                reason = "No active plans exist to match this payment."
            return {
                "school": None, "group": None, "plan": None,
                "invoice": None, "confidence": "none", "reason": reason,
            }

        return {"school": None, "group": None, "plan": None, "invoice": None,
                "confidence": "none",
                "reason": "payload carried no usable reference or amount"}

    # -------------------------------------------------------- manual queue
    @classmethod
    @transaction.atomic
    def queue_for_review(cls, payment_payload, provider="", amount=None, school=None):
        """Layer 3 — park the payment for Control Tower resolution."""
        from results.help_reachout import get_help_reachout

        row = PendingActivation.objects.create(
            school=school, raw_payload=payment_payload, provider=provider,
            amount=amount,
            notes=str(payment_payload.get("reason") or "")[:500],
        )
        cls._alert_control_tower(row)
        return row

    @staticmethod
    def _alert_control_tower(row):
        """Audit-log alert now, email queued without blocking the caller."""
        try:
            from results.models import AuditLog
            AuditLog.objects.create(
                user=None, school=None,
                action=(f"Unmatched payment of {row.amount or '?'} via "
                        f"{row.provider or 'unknown'} — manual review required"),
                action_type="pending_activation",
                model_name="PendingActivation", object_id=str(row.pk),
            )
        except Exception:
            logger.exception("In-app pending-activation alert failed")

        from ..tasks import queue_control_tower_unmatched_email
        queue_control_tower_unmatched_email(row.pk)
