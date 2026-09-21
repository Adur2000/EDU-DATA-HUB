"""Stripe adapter — intentional stub.

TODO(billing-v2): implement full Stripe Checkout + webhook handling when card
payments go live outside Kenya. The interface is complete so the orchestrator
can already route to it once ``PaymentProviderConfig(name='stripe')`` is
activated with real keys; until then it raises PaymentAdapterError and the
orchestrator falls through to the next provider by priority.
"""
from .base import PaymentAdapterError, PaymentProviderInterface


class StripeAdapter(PaymentProviderInterface):
    code = "stripe"
    payment_method = "stripe"

    def _require_keys(self):
        if not self.config.get("secret_key"):
            raise PaymentAdapterError("Stripe secret_key is not configured yet.")

    def initiate_stk_push(self, phone, amount, invoice_ref, callback_url):
        # TODO: create a Stripe Checkout Session (mode=payment,
        #  success_url=callback_url + ?ref=..., client_reference_id=invoice_ref)
        #  and return {"provider_reference": session.id, "raw": session}.
        self._require_keys()
        raise PaymentAdapterError("Stripe payments are not enabled yet.")

    def handle_callback(self, payload):
        # TODO: verify the webhook signature, translate event types
        #  (checkout.session.completed / payment_intent.payment_failed).
        return {"success": False, "provider_reference": "", "transaction_id": "",
                "amount": None, "failure_reason": "stripe adapter stub", "raw": payload}

    def query_status(self, provider_reference):
        # TODO: PaymentIntent.retrieve / Checkout Session retrieve.
        return {"known": False}
