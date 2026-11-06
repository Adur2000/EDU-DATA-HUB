"""Payment provider abstraction (Strategy pattern).

Adding a new provider (Airtel Money, Pesapal, Flutterwave, ...) means adding a
new subclass of PaymentProvider and registering it in PROVIDERS - the rest of
the payment workflow never changes.
"""
import logging

logger = logging.getLogger(__name__)


class PaymentProviderError(Exception):
    """Raised for provider-side failures (network, API errors, bad config)."""


class PaymentProvider:
    """Interface every payment provider must implement."""

    code = "abstract"

    def initiate_stk_push(self, *, transaction, school_settings, platform_config):
        """Start a collection request. Returns dict with at least
        ``checkout_request_id`` and ``merchant_request_id``."""
        raise NotImplementedError


class MpesaDarajaProvider(PaymentProvider):
    """Safaricom Daraja M-Pesa Express (STK push / Lipa na M-Pesa Online)."""

    code = "mpesa_daraja"

    SANDBOX_BASE = "https://sandbox.safaricom.co.ke"
    PRODUCTION_BASE = "https://api.safaricom.co.ke"

    _token_cache = {}  # {(code, environment): (token, expires_at_monotonic)}

    def _base_url(self, platform_config):
        return (
            self.PRODUCTION_BASE
            if platform_config.environment == "production"
            else self.SANDBOX_BASE
        )

    def _access_token(self, platform_config):
        """Fetch and cache a Daraja OAuth token (cache TTL is configurable)."""
        import time

        key = (self.code, platform_config.environment)
        cached = self._token_cache.get(key)
        ttl = max(60, platform_config.token_cache_seconds)
        if cached and cached[1] > time.monotonic():
            return cached[0]

        import base64

        import requests

        credentials = base64.b64encode(
            f"{platform_config.consumer_key}:{platform_config.consumer_secret}".encode()
        ).decode()
        try:
            response = requests.get(
                f"{self._base_url(platform_config)}/oauth/v1/generate?grant_type=client_credentials",
                headers={"Authorization": f"Basic {credentials}"},
                timeout=20,
            )
            response.raise_for_status()
            token = response.json().get("access_token")
        except Exception as exc:
            raise PaymentProviderError(f"Daraja token request failed: {exc}") from exc
        if not token:
            raise PaymentProviderError("Daraja token response contained no access_token")

        expires_in = int(response.json().get("expires_in") or 3600)
        self._token_cache[key] = (token, time.monotonic() + min(ttl, expires_in - 60))
        return token

    @staticmethod
    def _timestamp():
        from django.utils import timezone

        return timezone.localtime().strftime("%Y%m%d%H%M%S")

    def initiate_stk_push(self, *, transaction, school_settings, platform_config):
        import requests

        if not platform_config.is_complete:
            raise PaymentProviderError(
                "Platform payment configuration is incomplete (consumer key/secret/passkey/callback)."
            )
        if not school_settings.effective_short_code:
            raise PaymentProviderError("School has no PayBill / Business ShortCode configured.")

        timestamp = self._timestamp()
        password = (
            f"{school_settings.effective_short_code}"
            f"{platform_config.passkey}{timestamp}"
        ).encode()
        import base64

        payload = {
            "BusinessShortCode": school_settings.effective_short_code,
            "Password": base64.b64encode(password).decode(),
            "Timestamp": timestamp,
            "TransactionType": (
                "CustomerBuyGoodsOnline" if school_settings.till_number else "CustomerPayBillOnline"
            ),
            "Amount": int(transaction.amount),
            "PartyA": transaction.parent_phone,
            "PartyB": school_settings.till_number or school_settings.paybill_number,
            "PhoneNumber": transaction.parent_phone,
            "CallBackURL": platform_config.callback_url,
            "AccountReference": school_settings.account_reference_for(transaction.student),
            "TransactionDesc": (school_settings.default_payment_description or "School fees")[:100],
        }
        try:
            response = requests.post(
                f"{self._base_url(platform_config)}/mpesa/stkpush/v1/processrequest",
                headers={
                    "Authorization": f"Bearer {self._access_token(platform_config)}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=30,
            )
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            raise PaymentProviderError(f"STK push request failed: {exc}") from exc

        if data.get("ResponseCode") != "0":
            raise PaymentProviderError(
                f"STK push rejected: {data.get('ResponseDescription') or data}"
            )
        return {
            "checkout_request_id": data.get("CheckoutRequestID", ""),
            "merchant_request_id": data.get("MerchantRequestID", ""),
            "raw": data,
        }


PROVIDERS = {
    provider.code: provider
    for provider in (MpesaDarajaProvider(),)
}


def get_provider(code):
    provider = PROVIDERS.get(code)
    if not provider:
        raise PaymentProviderError(f"Unsupported payment provider: {code}")
    return provider
