"""KCB Buni adapter (Buni API — B2C/STK collection).

Maps the orchestrator's neutral calls onto KCB Buni's endpoints:
  - POST {base}/v1/kcb_adapter/express/price  (STK push)
  - Buni posts the result to our callback URL; ``handle_callback`` translates
    both the immediate synchronous response and the async notification shape.

Credentials come from PaymentProviderConfig.config:
    api_base, api_key, merchant_code, callback_url, environment
"""
import logging

import requests

from .base import PaymentAdapterError, PaymentProviderInterface

logger = logging.getLogger(__name__)


class KcbBuniAdapter(PaymentProviderInterface):
    code = "kcb_buni"
    payment_method = "kcb_stk"

    SANDBOX_BASE = "https://buni.kcbbank.com:4443"
    PRODUCTION_BASE = "https://buni.kcbbank.com"

    def _base_url(self):
        return (
            self.config.get("api_base")
            or (self.PRODUCTION_BASE if self.config_row.provider_type == "bank"
                and (self.config or {}).get("environment") == "production"
                else self.SANDBOX_BASE)
        )

    def _headers(self):
        token = self.config.get("api_key") or ""
        if not token:
            raise PaymentAdapterError("KCB Buni api_key is not configured.")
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

        merchant = self.config.get("merchant_code")
        if not merchant:
            raise PaymentAdapterError("KCB Buni merchant_code is not configured.")

        payload = {
            "amount": float(amount_dec),
            "phoneNumber": msisdn,
            # Buni's invoice reference — carries our SUB-… token for detection.
            "invoiceNumber": invoice_ref[:40],
            "merchantCode": merchant,
            "callbackUrl": callback_url or self.config.get("callback_url", ""),
            "description": f"EduDataHub subscription {invoice_ref}"[:60],
        }
        try:
            response = requests.post(
                f"{self._base_url()}/v1/kcb_adapter/express/price",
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
                f"{self._base_url()}/v1/kcb_adapter/express/status/{provider_reference}",
                headers=self._headers(),
                timeout=20,
            )
            data = response.json()
        except Exception as exc:
            logger.info("KCB status query failed: %s", exc)
            return {"known": False}
        return {"known": True, "success": data.get("status", "").upper() == "SUCCESS", "raw": data}
