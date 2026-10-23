"""Register the KCB Buni payment provider (production endpoints).

Non-secret configuration only — credentials are resolved by the adapter
from environment variables (KCB_CONSUMER_KEY / KCB_CONSUMER_SECRET /
KCB_API_KEY / KCB_MERCHANT_CODE), so no keys are ever committed to the
database or the repository.
"""
from django.db import migrations


def register_kcb_buni(apps, schema_editor):
    PaymentProviderConfig = apps.get_model("module_billing", "PaymentProviderConfig")
    PaymentProviderConfig.objects.get_or_create(
        name="kcb_buni",
        defaults={
            "display_name": "KCB Buni",
            "provider_type": "bank",
            "is_active": True,
            "priority": 20,
            "supported_currencies": ["KES"],
            "config": {
                "environment": "production",
                "api_base": "https://buni.kcbbank.com",
                "token_url": "https://accounts.buni.kcbgroup.com/oauth2/token",
            },
        },
    )


def unregister_kcb_buni(apps, schema_editor):
    PaymentProviderConfig = apps.get_model("module_billing", "PaymentProviderConfig")
    PaymentProviderConfig.objects.filter(name="kcb_buni").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("module_billing", "0003_retroactive_subscription_records"),
    ]

    operations = [
        migrations.RunPython(register_kcb_buni, unregister_kcb_buni),
    ]
