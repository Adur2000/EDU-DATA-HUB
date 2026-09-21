"""M-Pesa Daraja adapter.

Delegates the actual HTTP work to the proven ``modules.payments`` Daraja
provider (token cache, STK payload, error handling) so the existing
integration keeps working unchanged — this adapter only translates between
the orchestrator's neutral calls and that provider's interface.

Callbacks: Daraja posts ``Body.stkCallback`` to the existing
``/modules/payments/callback/mpesa/`` endpoint; the payments view now also
forwards subscription attempts into the billing orchestrator, and this
adapter's ``handle_callback`` is what turns the payload neutral.
"""
import logging

from .base import PaymentAdapterError, PaymentProviderInterface

logger = logging.getLogger(__name__)


class DarajaAdapter(PaymentProviderInterface):
    code = "daraja"
    payment_method = "mpesa_stk"

    # ------------------------------------------------------------------ STK
    def initiate_stk_push(self, phone, amount, invoice_ref, callback_url):
        from modules.payments.providers import PaymentProviderError, MpesaDarajaProvider
        from modules.payments.services import get_active_platform_config, get_school_settings

        msisdn = self.normalize_phone(phone)
        if not msisdn:
            raise PaymentAdapterError("Enter a valid Safaricom number, e.g. 07XX or 2547XX…")

        platform = get_active_platform_config("mpesa_daraja")
        if callback_url and not platform.callback_url:
            # The orchestrator passes an explicit callback URL (e.g. tests);
            # the platform config normally already carries it.
            platform.callback_url = callback_url

        school = self.config.get("school")
        school_settings = get_school_settings(school) if school else None

        class _Shim:
            """Attributes the existing Daraja provider reads off a transaction."""
            amount = self.to_decimal(amount)
            parent_phone = msisdn
            currency = "KES"
            student = None
            reference = invoice_ref

        shim = _Shim()
        if school_settings is None:
            # Minimal settings shim so a config-driven push still works when a
            # school row is not attached to this provider config (CT-initiated
            # pushes). Uses the platform shortcode as the collection account.
            from types import SimpleNamespace
            env = getattr(platform, "environment", "sandbox")
            shortcode = self.config.get("shortcode") or platform.consumer_key[:0] or ""
            school_settings = SimpleNamespace(
                is_active=True, payments_enabled=True, till_number="",
                paybill_number=shortcode or self.config.get("paybill", ""),
                effective_short_code=shortcode or self.config.get("paybill", ""),
                default_payment_description=f"Subscription {invoice_ref}",
                account_reference_for=lambda student: invoice_ref,
            )

        provider = MpesaDarajaProvider()
        try:
            data = provider.initiate_stk_push(
                transaction=shim, school_settings=school_settings,
                platform_config=platform,
            )
        except PaymentProviderError as exc:
            raise PaymentAdapterError(str(exc)) from exc

        return {
            "provider_reference": data.get("checkout_request_id", ""),
            "merchant_request_id": data.get("merchant_request_id", ""),
            "raw": data.get("raw", {}),
        }

    # ------------------------------------------------------------- callback
    def handle_callback(self, payload):
        """Translate a Daraja stkCallback body into the neutral shape."""
        callback = (payload.get("Body") or {}).get("stkCallback") or {}
        items = {}
        for item in callback.get("CallbackMetadata", {}).get("Item", []) or []:
            items[item.get("Name")] = item.get("Value")

        result_code = callback.get("ResultCode", 1)
        success = str(result_code) == "0"
        return {
            "success": success,
            "provider_reference": str(callback.get("CheckoutRequestID") or ""),
            "transaction_id": str(items.get("MpesaReceiptNumber") or ""),
            "amount": self.to_decimal(items.get("Amount")),
            "failure_reason": "" if success else str(callback.get("ResultDesc") or "")[:255],
            "raw": payload,
        }

    # ---------------------------------------------------------------- query
    def query_status(self, provider_reference):
        """Daraja STK status query (best effort — raises nothing)."""
        import requests  # local import keeps the module importable everywhere

        from modules.payments.services import get_active_platform_config

        platform = get_active_platform_config("mpesa_daraja")
        cfg = self.config.get("query", {})
        shortcode = cfg.get("shortcode") or ""
        if not (shortcode and platform.is_complete):
            return {"known": False}
        try:
            from modules.payments.providers import MpesaDarajaProvider
            token = MpesaDarajaProvider()._access_token(platform)
            timestamp = MpesaDarajaProvider._timestamp()
            import base64
            password = base64.b64encode(
                f"{shortcode}{platform.passkey}{timestamp}".encode()).decode()
            resp = requests.post(
                f"{MpesaDarajaProvider()._base_url(platform)}/mpesa/stkpushquery/v1/query",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "BusinessShortCode": shortcode,
                    "Password": password,
                    "Timestamp": timestamp,
                    "CheckoutRequestID": provider_reference,
                },
                timeout=20,
            )
            data = resp.json()
        except Exception as exc:  # never break the request cycle on a query
            logger.info("Daraja status query failed: %s", exc)
            return {"known": False}
        return {
            "known": True,
            "success": str(data.get("ResultCode", "1")) == "0",
            "raw": data,
        }
