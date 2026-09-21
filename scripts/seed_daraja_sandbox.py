"""Seed the Safaricom *public sandbox* Daraja platform config so the
payment pipeline is runnable end-to-end in development.

The public sandbox credentials below are published by Safaricom for developer
testing (not secrets). Production credentials are entered in Control Tower →
Payments → Platform Configuration and overwrite this row.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from modules.payments.models import PlatformPaymentConfiguration  # noqa: E402

# Safaricom public sandbox (developer documentation values — not secrets).
SANDBOX = {
    "consumer_key": "GSpYnFZGLn5bxgJmXNGCxgdlGRnfnaQi",
    "consumer_secret": "FhMQEvZWzbAYCTGC",
    "passkey": "bfb279f9aa9bdbcf158e97dd71a467cd2e0c893059b10f78e6b72ada1ed2c919",
    "shortcode": "174379",
}

row = PlatformPaymentConfiguration.objects.filter(provider="mpesa_daraja").first()
if row is None:
    row = PlatformPaymentConfiguration(provider="mpesa_daraja")
row.environment = "sandbox"
row.is_active = True
row.callback_url = row.callback_url or "https://example.test/callback/mpesa/"
row.set_consumer_key(SANDBOX["consumer_key"])
row.set_consumer_secret(SANDBOX["consumer_secret"])
row.set_passkey(SANDBOX["passkey"])
row.save()
print("seeded sandbox Daraja config; is_complete =", row.is_complete)

# Also seed the billing-module orchestration row that points at the same
# provider so PaymentOrchestrator routes subscription payments to Daraja.
from modules.billing.models import PaymentProviderConfig  # noqa: E402

brow, created = PaymentProviderConfig.objects.get_or_create(
    name="daraja",
    defaults={
        "display_name": "M-Pesa (Daraja)",
        "provider_type": "mobile_money",
        "is_active": True,
        "priority": 10,
        # The collection shortcode lives here so CT-initiated subscription
        # pushes have a PayBill even when a school has none configured.
        "config": {"callback_url": row.callback_url,
                   "shortcode": SANDBOX["shortcode"]},
        "supported_currencies": ["KES"],
    },
)
if not created:
    brow.config = {**brow.config, "shortcode": SANDBOX["shortcode"],
                   "callback_url": row.callback_url}
    brow.save()
print("billing provider row:", "created" if created else "updated", brow.name)
