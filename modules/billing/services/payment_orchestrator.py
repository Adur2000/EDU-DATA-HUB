"""PaymentOrchestrator — the single doorway for every subscription payment.

Views/tasks never call provider adapters directly:

    initiate_payment(school, invoice, phone)   → attempt + adapter STK push
    handle_callback(provider_name, payload)    → settlement + ledger + activation

Idempotency: one PaymentAttempt per (invoice, initiation) via a unique
idempotency key, and callbacks re-check status under ``select_for_update``
so duplicate provider notifications can never settle twice.
"""
import hashlib
import logging
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from ..models import (
    LedgerEntry, PaymentAttempt, PaymentProviderConfig, PendingActivation,
    SubscriptionInvoice,
)
from .registry import get_adapter, get_adapter_by_name
from .providers.base import PaymentAdapterError

logger = logging.getLogger(__name__)

#: dunning ladder for failed pushes (hours until the next automatic retry)
RETRY_LADDER_HOURS = [1, 24, 72]


class PaymentOrchestrator:
    # ------------------------------------------------------------------ read
    @staticmethod
    def get_active_providers():
        """Active providers ordered by priority (lower = tried first)."""
        return list(
            PaymentProviderConfig.objects.filter(is_active=True).order_by("priority", "name")
        )

    # -------------------------------------------------------------- initiate
    @classmethod
    def initiate_payment(cls, school, invoice, phone, method=None, user=None):
        """Start a collection for an invoice. Returns a unified dict:

        ``{success, message, attempt_id, provider_reference}``

        ``school`` may be ``None`` for a group invoice: the billing subject is
        then the invoice's group, and the attempts/ledger rows are booked
        against it rather than against an arbitrary campus.
        """
        group = invoice.group
        school = school or invoice.school
        amount = Decimal(str(invoice.amount))
        if amount <= 0:
            return {"success": False, "message": "Invoice amount is zero — nothing to collect.",
                    "attempt_id": "", "provider_reference": ""}

        idempotency_key = hashlib.sha256(
            f"{invoice.pk}-{int(timezone.now().timestamp())}".encode()
        ).hexdigest()[:60]

        attempt = PaymentAttempt.objects.create(
            school=school, group=group, invoice=invoice, amount=amount,
            currency=invoice.currency or "KES",
            payment_method=method or "mpesa_stk",
            status="initiated",
            idempotency_key=idempotency_key,
            initiated_by=user,
        )

        provider = cls._pick_provider(invoice.currency or "KES", method)
        if provider is None:
            cls._fail(attempt, "No active payment provider supports this currency.")
            return {"success": False, "message": "Online payments are not configured yet.",
                    "attempt_id": str(attempt.pk), "provider_reference": ""}

        attempt.provider = provider.name
        attempt.payment_method = get_adapter(provider).payment_method or attempt.payment_method
        attempt.status = "pending"
        attempt.save(update_fields=["provider", "payment_method", "status"])

        adapter = get_adapter(provider)
        callback_url = provider.config.get("callback_url", "")
        try:
            result = adapter.initiate_stk_push(
                phone=phone, amount=amount, invoice_ref=invoice.payment_reference,
                callback_url=callback_url,
            )
        except PaymentAdapterError as exc:
            cls._fail(attempt, str(exc))
            return {"success": False, "message": str(exc),
                    "attempt_id": str(attempt.pk), "provider_reference": ""}
        except Exception as exc:  # noqa: BLE001 — provider/config failures must
            # never surface as a raw traceback or a generic "try later" to the
            # school: record the technical cause on the attempt and return a
            # readable, actionable message.
            logger.exception("Payment initiation failed for attempt %s", attempt.pk)
            cls._fail(attempt, f"{type(exc).__name__}: {exc}"[:255])
            return {
                "success": False,
                "message": ("This payment method is unavailable right now. "
                            "Please choose the other payment option or contact "
                            "support."),
                "attempt_id": str(attempt.pk), "provider_reference": "",
            }

        attempt.provider_reference = result.get("provider_reference", "")
        attempt.provider_response = result.get("raw", {})
        attempt.save(update_fields=["provider_reference", "provider_response"])
        return {
            "success": True,
            "message": f"Payment prompt sent. Approve it on your phone (ref {invoice.payment_reference}).",
            "attempt_id": str(attempt.pk),
            "provider_reference": attempt.provider_reference,
        }

    @staticmethod
    def _pick_provider(currency, method=None):
        """First active provider supporting the currency (and method hint)."""
        name_by_method = {
            "mpesa_stk": "daraja", "mpesa_c2b": "daraja",
            "kcb_stk": "kcb_buni", "stripe": "stripe",
        }
        if method and method in name_by_method:
            forced = PaymentProviderConfig.objects.filter(
                name=name_by_method[method], is_active=True).first()
            if forced:
                return forced
        for row in PaymentOrchestrator.get_active_providers():
            currencies = row.supported_currencies or ["KES"]
            if currency in currencies or not currencies:
                return row
        return None

    @staticmethod
    def _fail(attempt, reason):
        attempt.status = "failed"
        attempt.failure_reason = (reason or "")[:255]
        attempt.completed_at = timezone.now()
        attempt.retry_count = attempt.retry_count + 1
        attempt.next_retry_at = timezone.now() + timedelta(
            hours=RETRY_LADDER_HOURS[min(attempt.retry_count - 1,
                                         len(RETRY_LADDER_HOURS) - 1)])
        attempt.save(update_fields=["status", "failure_reason", "completed_at",
                                    "retry_count", "next_retry_at"])

    # -------------------------------------------------------------- callback
    @classmethod
    def handle_callback(cls, provider_name, payload):
        """Settle a provider callback. Returns a small status dict.

        Idempotent: once an attempt is succeeded/failed, later notifications
        are acknowledged without side effects.
        """
        adapter = get_adapter_by_name(provider_name)
        neutral = adapter.handle_callback(payload)
        reference = neutral.get("provider_reference") or ""

        attempt = PaymentAttempt.objects.filter(provider_reference=reference).first()
        if attempt is None:
            logger.warning("Callback for unknown provider_reference %s (%s)", reference, provider_name)
            return {"matched": False, "reason": "unknown_reference", "neutral": neutral}

        if attempt.status in ("succeeded", "failed", "cancelled"):
            return {"matched": True, "reason": f"already_{attempt.status}", "neutral": neutral}

        with transaction.atomic():
            locked = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
            if locked.status in ("succeeded", "failed", "cancelled"):
                return {"matched": True, "reason": f"already_{locked.status}", "neutral": neutral}

            if neutral.get("success"):
                locked.status = "succeeded"
                locked.completed_at = timezone.now()
                locked.provider_response = neutral.get("raw") or locked.provider_response
                locked.save(update_fields=["status", "completed_at", "provider_response"])
                cls._settle_success(locked, neutral)
            else:
                cls._fail(locked, neutral.get("failure_reason") or "Provider reported failure.")

        return {"matched": True, "reason": locked.status, "neutral": neutral,
                "attempt_id": str(locked.pk)}

    # -------------------------------------------------------------- settle
    @classmethod
    def _settle_success(cls, attempt, neutral):
        """Post exactly ONE cash→revenue double-entry per successful payment
        and mark the invoice paid. Runs inside the caller's atomic block.

        The receivable leg is handled by invoice issuance (a future
        InvoiceService posting) — booking a second revenue pair here would
        double-count income for the same KES.
        """
        invoice = attempt.invoice
        if invoice is not None:
            # Lock the invoice too: the PaymentAttempt row alone does not
            # protect a shared invoice during racing callbacks, and settling
            # must happen exactly once even while a plan edit is in flight.
            invoice = SubscriptionInvoice.objects.select_for_update().get(
                pk=invoice.pk)

        method = attempt.payment_method
        cash_account = {
            "mpesa_stk": "cash_mpesa", "mpesa_c2b": "cash_mpesa",
            "kcb_stk": "cash_kcb", "stripe": "cash_stripe",
            "bank_transfer": "cash_kcb",
        }.get(method, "adjustment")

        transaction_id = neutral.get("transaction_id") or attempt.provider_reference
        # One billing subject per movement: the group when this was a group
        # invoice, otherwise the school. An attempt with no subject at all
        # (an unmatched manual payment) is queued for review below instead of
        # booking revenue against nothing.
        has_subject = bool(attempt.school_id or attempt.group_id)
        if has_subject:
            LedgerEntry.create_double_entry(
                school=attempt.school,
                group=attempt.group if attempt.school_id is None else None,
                debit_account=cash_account,
                credit_account="revenue",
                amount=attempt.amount,
                reference_type="subscription",
                reference_id=str(invoice.pk) if invoice else str(attempt.pk),
                method=method,
                transaction_id=transaction_id,
                description=(f"Subscription payment — "
                             f"{invoice.invoice_number if invoice else attempt.pk}"),
                currency=attempt.currency,
            )
        else:
            logger.warning(
                "Attempt %s has no school or group — revenue not booked",
                attempt.pk)

        if invoice is not None:
            invoice.status = "paid"
            invoice.paid_at = timezone.now()
            invoice.save(update_fields=["status", "paid_at"])

        # Detection + activation live here so the webhook never blocks on them
        # longer than the DB work; they are quick indexed lookups.
        from .plan_activator import PlanActivator
        from .plan_detector import PlanDetector

        detection = PlanDetector.detect_plan({
            "payment_reference": invoice.payment_reference if invoice else "",
            "provider_reference": attempt.provider_reference,
            "amount": attempt.amount,
            "currency": attempt.currency,
            "transaction_id": transaction_id,
        })
        if detection.get("group") and detection.get("plan"):
            # A group payment covers every campus: one activation cascades the
            # plan to all member schools.
            PlanActivator.activate_group(
                group=detection["group"], plan=detection["plan"],
                invoice=detection.get("invoice") or invoice,
                payment_attempt=attempt, amount_paid=attempt.amount,
                payment_method=method,
            )
        elif detection.get("school") and detection.get("plan"):
            PlanActivator.activate(
                school=detection["school"], plan=detection["plan"],
                invoice=detection.get("invoice") or invoice,
                payment_attempt=attempt, amount_paid=attempt.amount,
                payment_method=method,
            )
        else:
            PendingActivation.objects.get_or_create(
                provider=attempt.provider,
                status="pending",
                defaults={
                    "raw_payload": neutral.get("raw") or {},
                    "amount": attempt.amount,
                    "invoice": invoice,
                    "notes": f"Auto-detection failed: {detection.get('reason', 'none')}",
                },
            )
