"""Send one real email through the configured mailer, so delivery is proved.

Settings use AnyMail's Resend backend as soon as ``RESEND_API_KEY`` is set, and
fall back to the console backend otherwise. That fallback writes messages to the
log, so a site can look healthy while no password reset, receipt or reminder
ever leaves the server. This command sends one message and reports exactly what
happened, including the provider's own error text.

    python manage.py send_test_email you@example.com
"""
from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError

from results.readiness import backend_name, email_status


class Command(BaseCommand):
    help = "Send one test email through the configured backend and report the result."

    def add_arguments(self, parser):
        parser.add_argument(
            "to", help="Address that should receive the test message.")
        parser.add_argument(
            "--fail-silently", action="store_true",
            help="Do not exit non-zero when the provider rejects the message.")

    def handle(self, *args, **options):
        to_address = (options["to"] or "").strip()
        if "@" not in to_address:
            raise CommandError(f"'{to_address}' is not an email address.")

        status = email_status()
        sender = getattr(settings, "DEFAULT_FROM_EMAIL", "") or ""
        self.stdout.write(f"Backend:  {settings.EMAIL_BACKEND}")
        self.stdout.write(f"Delivers: {'yes' if status['delivers_mail'] else 'no'}")
        self.stdout.write(f"From:     {sender}")
        self.stdout.write(f"To:       {to_address}")
        if not status["delivers_mail"]:
            self.stdout.write(self.style.WARNING(
                "This backend writes to the log and sends nothing. Set "
                "RESEND_API_KEY to deliver real mail."))

        try:
            sent = send_mail(
                subject="EduData Hub test email",
                message=(
                    "This is a test message from EduData Hub.\n\n"
                    "If you can read this, password resets, receipts and "
                    "notifications will reach your users."
                ),
                from_email=sender or None,
                recipient_list=[to_address],
                fail_silently=False,
            )
        except Exception as exc:  # noqa: BLE001 — the provider text is the point
            message = (
                f"Send failed: {exc.__class__.__name__}: {exc}\n"
                "Check RESEND_API_KEY, and that DEFAULT_FROM_EMAIL uses a "
                "domain verified in Resend."
            )
            if options["fail_silently"]:
                self.stdout.write(self.style.ERROR(message))
                return
            raise CommandError(message) from exc

        if sent:
            self.stdout.write(self.style.SUCCESS(
                f"Accepted by {backend_name(settings.EMAIL_BACKEND)} for "
                f"{to_address}. Open that inbox to confirm arrival."))
        else:
            self.stdout.write(self.style.WARNING(
                "The mailer reported that no message was sent."))
