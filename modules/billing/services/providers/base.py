"""Provider adapter interface for the billing orchestrator.

Every adapter translates the orchestrator's neutral request into the
provider's API and translates callbacks back into a neutral shape:

    initiate_stk_push(phone, amount, invoice_ref, callback_url) -> dict
    handle_callback(payload) -> dict
    query_status(provider_reference) -> dict

Adapters never touch Django models — they are pure protocol translations so
they can be unit-tested without a database. Neutral callback result shape:

    {
        "success": bool,
        "provider_reference": str,   # CheckoutRequestID / MerchantRequestID
        "transaction_id": str,       # provider receipt number (M-PesaReceipt…)
        "amount": Decimal | None,
        "failure_reason": str,
        "raw": dict,                 # untouched provider payload (audit)
    }
"""
from decimal import Decimal, InvalidOperation


class PaymentAdapterError(Exception):
    """Raised for provider-side failures (network, API errors, bad config)."""


class PaymentProviderInterface:
    """Abstract interface every payment adapter must implement."""

    code = "abstract"           # PaymentProviderConfig.name
    payment_method = ""         # LedgerEntry/PaymentAttempt payment_method

    def __init__(self, config_row):
        """``config_row`` is a PaymentProviderConfig instance."""
        self.config_row = config_row
        self.config = config_row.config or {}

    # -- neutral requests ----------------------------------------------------
    def initiate_stk_push(self, phone, amount, invoice_ref, callback_url):
        raise NotImplementedError

    def handle_callback(self, payload):
        raise NotImplementedError

    def query_status(self, provider_reference):
        raise NotImplementedError

    # -- shared helpers ------------------------------------------------------
    @staticmethod
    def to_decimal(value):
        try:
            return Decimal(str(value)).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            return None

    @staticmethod
    def normalize_phone(raw):
        """2547XXXXXXXX — the common Kenyan mobile-money MSISDN format."""
        digits = "".join(ch for ch in (raw or "") if ch.isdigit())
        if digits.startswith("0") and len(digits) == 10:
            return "254" + digits[1:]
        if digits.startswith("7") and len(digits) == 9:
            return "254" + digits
        if digits.startswith("254"):
            return digits
        return ""
