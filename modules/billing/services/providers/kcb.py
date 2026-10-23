"""KCB Buni adapter (Buni API — B2C/STK collection).

Maps the orchestrator's neutral calls onto KCB Buni's endpoints:
  - POST {base}/v1/kcb_adapter/express/price  (STK push)
  - Buni posts the result to our callback URL; ``handle_callback`` translates
    both the immediate synchronous response and the async notification shape.

Authentication (production Buni is OAuth2):
  1. Preferred — Consumer Key + Consumer Secret are exchanged at the OAuth2
     token endpoint (client_credentials grant) for a short-lived bearer
     token, cached until just before it expires.
  2. Fallback — a long-lived portal "API Key" is sent as a static bearer.

Config resolution order (each key, first hit wins):
  1. environment variables (KCB_*) — deployment-level overrides
  2. Control Tower → System Settings → Integrations (KcbBuniSettings, if
     enabled) — the operator UI for credentials + settlement account
  3. PaymentProviderConfig.config JSON — seeded defaults
"""
import logging
import os

import requests

from .base import PaymentAdapterError, PaymentProviderInterface

logger = logging.getLogger(__name__)

#: Production OAuth2 token endpoint shown on the Buni portal
#: ("Production OAuth2 Keys → Key Configurations → Token Endpoint").
DEFAULT_TOKEN_URL = "https://accounts.buni.kcbgroup.com/oauth2/token"


class KcbBuniAdapter(PaymentProviderInterface):
    code = "kcb_buni"
    payment_method = "kcb_stk"

    SANDBOX_BASE = "https://buni.kcbbank.com:4443"
    PRODUCTION_BASE = "https://buni.kcbbank.com"

    # ---------------------------------------------------------- credentials
    def _ct_setting(self, key):
        """Control Tower KcbBuniSettings singleton (DB), if configured.

        Values entered in Control Tower → System Settings → Integrations
        become effective immediately without redeploying env vars.
        """
        try:
            from ...models import KcbBuniSettings

            row = KcbBuniSettings.objects.first()
            if row is None or not row.enabled:
                return ""
            cfg = row.effective_config()
            return cfg.get(key, "") or ""
        except Exception:  # pragma: no cover - settings lookup must never break
            return ""

    def _setting(self, key, env_key):
        """Environment variable (deployment override), then Control Tower
        settings (System Settings → Integrations UI), then the provider
        config row (seeded defaults)."""
        value = os.environ.get(env_key, "")
        if value:
            return value
        value = self._ct_setting(key)
        if value:
            return value
        return (self.config or {}).get(key, "")

    def _base_url(self):
        return (
            self._setting("api_base", "KCB_API_BASE")
            or (self.PRODUCTION_BASE
                if getattr(self.config_row, "provider_type", "") == "bank"
                and self._setting("environment", "KCB_ENVIRONMENT") == "production"
                else self.SANDBOX_BASE)
        )

    def _token_url(self):
        return self._setting("token_url", "KCB_TOKEN_URL") or DEFAULT_TOKEN_URL

    def _stk_path(self):
        """STK push path — Buni's MpesaExpressAPIService uses
        /mm/api/request/1.0.0; older KCB docs use /v1/kcb_adapter/express/price.
        Configurable so UAT and production can differ."""
        return (self._setting("stk_path", "KCB_STK_PATH")
                or "/v1/kcb_adapter/express/price")

    def _status_path(self, provider_reference):
        template = (self._setting("status_path", "KCB_STATUS_PATH")
                    or "/v1/kcb_adapter/express/status/{reference}")
        return template.format(reference=provider_reference)

    def _access_token(self):
        """OAuth2 client-credentials token (cached), else the static API key."""
        consumer_key = self._setting("consumer_key", "KCB_CONSUMER_KEY")
        consumer_secret = self._setting("consumer_secret", "KCB_CONSUMER_SECRET")
        static_key = self._setting("api_key", "KCB_API_KEY")

        if not (consumer_key and consumer_secret):
            return static_key

        cache_key = f"kcb_buni_token:{consumer_key}"
        try:
            from django.core.cache import cache

            cached = cache.get(cache_key)
            if cached:
                return cached
        except Exception:  # pragma: no cover - cache is best effort
            pass

        try:
            response = requests.post(
                self._token_url(),
                data={"grant_type": "client_credentials"},
                auth=(consumer_key, consumer_secret),
                timeout=20,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            # A stale/expired static API key still beats a hard outage — fall
            # back to it so the push attempt surfaces the bank's own error.
            if static_key:
                logger.warning("KCB OAuth2 token fetch failed (%s); using static api_key", exc)
                return static_key
            raise PaymentAdapterError(f"KCB Buni token request failed: {exc}") from exc

        token = payload.get("access_token") or ""
        if not token:
            if static_key:
                return static_key
            raise PaymentAdapterError("KCB Buni token response contained no access_token.")
        try:
            from django.core.cache import cache

            # expires_in is seconds (typically 3599); refresh a minute early.
            ttl = max(60, int(payload.get("expires_in", 3599)) - 60)
            cache.set(cache_key, token, ttl)
        except Exception:  # pragma: no cover - cache is best effort
            pass
        return token

    def _headers(self):
        token = self._access_token()
        if not token:
            raise PaymentAdapterError(
                "KCB Buni is not configured — set the OAuth2 consumer key/secret "
                "or a static api_key."
            )
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------ STK
    def initiate_stk_push(self, phone, amount, invoice_ref, callback_url):
        amount_dec = self.to_decimal(amount)
        if not amount_dec or amount_dec <= 0:
            raise PaymentAdapterError("Invalid STK push amount.")
        msisdn = self.normalize_phone(phone)
        if not msisdn:
            raise PaymentAdapterError("Enter a valid mobile number, e.g. 07XX or 2547XX…")

        merchant = self._setting("merchant_code", "KCB_MERCHANT_CODE")
        if not merchant:
            raise PaymentAdapterError("KCB Buni merchant_code is not configured.")

        payload = {
            "amount": float(amount_dec),
            "phoneNumber": msisdn,
            # Buni's invoice reference — carries our SUB-… token for detection.
            "invoiceNumber": invoice_ref[:40],
            "merchantCode": merchant,
            "callbackUrl": callback_url or self._setting("callback_url", "KCB_CALLBACK_URL"),
            "description": f"EduDataHub subscription {invoice_ref}"[:60],
        }
        try:
            response = requests.post(
                f"{self._base_url()}{self._stk_path()}",
                headers=self._headers(),
                json=payload,
                timeout=30,
            )
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            raise PaymentAdapterError(f"KCB Buni STK push failed: {exc}") from exc

        reference = (
            data.get("merchantRequestID")
            or data.get("MerchantRequestID")
            or data.get("requestId")
            or ""
        )
        if data.get("status", data.get("responseCode", "0")) in ("1", "ERROR", "FAILED"):
            raise PaymentAdapterError(str(data.get("message") or data)[:255])

        return {
            "provider_reference": str(reference),
            "merchant_request_id": str(data.get("merchantRequestID", "")),
            "raw": data,
        }

    # ------------------------------------------------------------- callback
    def handle_callback(self, payload):
        """Translate a Buni callback/notification into the neutral shape.

        Buni sends both flat notifications and nested ``body.transaction``
        objects; both are handled here.
        """
        body = payload.get("body") or payload.get("Body") or payload
        txn = body.get("transaction") or body

        status = str(
            txn.get("status")
            or txn.get("Status")
            or ("SUCCESS" if str(txn.get("resultCode", txn.get("ResultCode", "0"))) == "0" else "FAILED")
        ).upper()

        success = status in ("SUCCESS", "COMPLETED", "00", "0")
        return {
            "success": success,
            "provider_reference": str(
                txn.get("merchantRequestID")
                or txn.get("MerchantRequestID")
                or txn.get("requestId")
                or ""
            ),
            "transaction_id": str(txn.get("transactionId") or txn.get("receiptNumber") or ""),
            "amount": self.to_decimal(txn.get("amount") or txn.get("Amount")),
            "failure_reason": "" if success else str(txn.get("message") or status)[:255],
            "raw": payload,
        }

    # ---------------------------------------------------------------- query
    def query_status(self, provider_reference):
        try:
            response = requests.get(
                f"{self._base_url()}{self._status_path(provider_reference)}",
                headers=self._headers(),
                timeout=20,
            )
            data = response.json()
        except Exception as exc:
            logger.info("KCB status query failed: %s", exc)
            return {"known": False}
        return {"known": True, "success": data.get("status", "").upper() == "SUCCESS", "raw": data}
