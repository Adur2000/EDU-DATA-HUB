"""Configure M-Pesa (Safaricom Daraja) from environment variables.

Credentials never live in the repository: the sandbox and the production
deployment read the same variable names, so the only places a secret exists
are the workspace ``.env.local`` (development) and the hosting environment
(production).

    DARAJA_CONSUMER_KEY   Daraja app consumer key
    DARAJA_CONSUMER_SECRET  Daraja app consumer secret
    DARAJA_PASSKEY        Lipa na M-Pesa Online passkey
    DARAJA_ENVIRONMENT    sandbox (default) or production
    DARAJA_SHORTCODE      BusinessShortCode / PayBill used for collections
    DARAJA_CALLBACK_URL   optional; defaults to
                          <PUBLIC_SITE_URL>/modules/payments/callback/mpesa/
    DARAJA_SCHOOL_ID      optional school to enable online collections for

Usage::

    python manage.py configure_mpesa
    python manage.py configure_mpesa --check

``--check`` requests a Daraja OAuth token, which verifies the key/secret pair
against Safaricom without charging anyone. Secrets are never printed — only
masked previews.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from results.models import AuditLog, School

from ...models import PlatformPaymentConfiguration, SchoolPaymentSettings

SANDBOX = "sandbox"
PRODUCTION = "production"


def _mask(value, keep=4):
    if not value:
        return "(not set)"
    if len(value) <= keep:
        return value[:1] + "*" * max(3, len(value) - 1)
    return value[:keep] + "*" * max(4, len(value) - keep)


class Command(BaseCommand):
    help = "Load M-Pesa Daraja credentials from the environment into the active config."

    def add_arguments(self, parser):
        parser.add_argument(
            "--check", action="store_true",
            help="Request a Daraja OAuth token to verify the credentials.",
        )

    def handle(self, *args, **options):
        import os

        environment = (os.environ.get("DARAJA_ENVIRONMENT") or SANDBOX).strip().lower()
        if environment not in (SANDBOX, PRODUCTION):
            raise CommandError("DARAJA_ENVIRONMENT must be 'sandbox' or 'production'.")

        consumer_key = (os.environ.get("DARAJA_CONSUMER_KEY") or "").strip()
        consumer_secret = (os.environ.get("DARAJA_CONSUMER_SECRET") or "").strip()
        passkey = (os.environ.get("DARAJA_PASSKEY") or "").strip()
        shortcode = (os.environ.get("DARAJA_SHORTCODE") or "").strip()
        school_id = (os.environ.get("DARAJA_SCHOOL_ID") or "").strip()
        callback_url = (os.environ.get("DARAJA_CALLBACK_URL") or "").strip()
        if not callback_url:
            base = (getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
            callback_url = f"{base}/modules/payments/callback/mpesa/"

        config = PlatformPaymentConfiguration.objects.filter(
            provider="mpesa_daraja", is_active=True,
        ).first()
        created = config is None
        if created:
            config = PlatformPaymentConfiguration(provider="mpesa_daraja")

        config.environment = environment
        config.callback_url = callback_url
        config.is_active = True
        # Only overwrite secrets that were actually supplied, so a plain
        # re-run (e.g. after a deploy) never clears a working config.
        if consumer_key:
            config.set_consumer_key(consumer_key)
        if consumer_secret:
            config.set_consumer_secret(consumer_secret)
        if passkey:
            config.set_passkey(passkey)
        config.save()

        verb = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {config.get_provider_display()} configuration "
            f"({config.environment})."
        ))
        self.stdout.write(f"  consumer key    {_mask(config.consumer_key)}")
        self.stdout.write(f"  consumer secret {_mask(config.consumer_secret)}")
        self.stdout.write(f"  passkey         {_mask(config.passkey)}")
        self.stdout.write(f"  callback url    {config.callback_url or '(not set)'}")

        if school_id:
            school = School.objects.filter(pk=school_id).first() if school_id.isdigit() else None
            if school is None:
                raise CommandError(f"School {school_id} does not exist.")
            row, _ = SchoolPaymentSettings.objects.get_or_create(school=school)
            row.provider = "mpesa_daraja"
            row.payments_enabled = True
            row.is_active = True
            if shortcode:
                row.paybill_number = shortcode
            row.save()
            self.stdout.write(self.style.SUCCESS(
                f"Enabled online payments for {school.name} "
                f"(PayBill {row.paybill_number or '(none)'})."
            ))
        elif shortcode:
            self.stdout.write(self.style.WARNING(
                "DARAJA_SHORTCODE was set but DARAJA_SCHOOL_ID was not, so no "
                "school was enabled for collections."
            ))

        if not config.is_complete:
            self.stdout.write(self.style.WARNING(
                "Configuration is still incomplete: consumer key, consumer "
                "secret, passkey and callback URL are all required."
            ))
            return

        audit_user = None
        AuditLog.objects.create(
            user=audit_user, school=None,
            action=f"Loaded Daraja configuration from environment ({config.environment})",
            action_type="payment_config",
            model_name="PlatformPaymentConfiguration",
            object_id=str(config.pk),
        )

        if options.get("check"):
            from ...providers import get_provider

            self.stdout.write("Requesting a Daraja OAuth token…")
            try:
                token = get_provider("mpesa_daraja")._access_token(config)
            except Exception as exc:  # surface the provider message, not a trace
                raise CommandError(f"Daraja rejected the credentials: {exc}")
            if not token:
                raise CommandError("Daraja returned no access token.")
            self.stdout.write(self.style.SUCCESS(
                f"Daraja accepted the credentials at {timezone.now():%Y-%m-%d %H:%M}."
            ))
