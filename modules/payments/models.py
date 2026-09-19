"""Payment models for EduData Hub.

Extends the existing fee/finance architecture (results app) without touching
it. Successful M-Pesa payments create regular ``results.Fee`` records so the
existing ledger, invoice-sync and receipting engines keep working unchanged.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q

from .crypto import decrypt_secret, encrypt_secret


class PlatformPaymentConfiguration(models.Model):
    """Global (platform-wide) payment provider credentials.

    Singleton per provider: only one active configuration may exist for a
    given provider. Secrets are encrypted at rest and are never exposed in
    templates or API responses. Managed exclusively by Super Admins from the
    Control Tower.
    """

    PROVIDER_CHOICES = [
        ("mpesa_daraja", "M-Pesa (Safaricom Daraja)"),
    ]
    ENVIRONMENT_CHOICES = [
        ("sandbox", "Sandbox"),
        ("production", "Production"),
    ]

    provider = models.CharField(max_length=40, choices=PROVIDER_CHOICES, default="mpesa_daraja")
    environment = models.CharField(max_length=20, choices=ENVIRONMENT_CHOICES, default="sandbox")

    # Encrypted at rest (Fernet). Use the set_/get_ helpers, never read directly.
    consumer_key_encrypted = models.TextField(blank=True)
    consumer_secret_encrypted = models.TextField(blank=True)
    passkey_encrypted = models.TextField(blank=True)

    callback_url = models.URLField(max_length=300, blank=True)
    token_cache_seconds = models.PositiveIntegerField(default=3500)
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_payment_configs",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="updated_payment_configs",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider"], condition=Q(is_active=True),
                name="unique_active_config_per_provider",
            ),
        ]

    def __str__(self):
        return f"{self.get_provider_display()} ({self.environment})"

    # -- Secret helpers ------------------------------------------------
    def set_consumer_key(self, raw): self.consumer_key_encrypted = encrypt_secret(raw) if raw else ""
    def set_consumer_secret(self, raw): self.consumer_secret_encrypted = encrypt_secret(raw) if raw else ""
    def set_passkey(self, raw): self.passkey_encrypted = encrypt_secret(raw) if raw else ""

    @property
    def consumer_key(self): return decrypt_secret(self.consumer_key_encrypted) if self.consumer_key_encrypted else ""

    @property
    def consumer_secret(self): return decrypt_secret(self.consumer_secret_encrypted) if self.consumer_secret_encrypted else ""

    @property
    def passkey(self): return decrypt_secret(self.passkey_encrypted) if self.passkey_encrypted else ""

    @property
    def is_complete(self):
        return all([self.consumer_key, self.consumer_secret, self.passkey, self.callback_url])


class SchoolPaymentSettings(models.Model):
    """Per-school payment switches and public identifiers.

    Deliberately holds NO secrets - consumer key/secret/passkey/callback are
    always read from the active PlatformPaymentConfiguration. Adding a new
    provider means adding a new provider code here (data, not schema).
    """

    PROVIDER_CHOICES = [
        ("mpesa_daraja", "M-Pesa (Safaricom Daraja)"),
        ("airtel_money", "Airtel Money"),
        ("pesapal", "Pesapal"),
        ("flutterwave", "Flutterwave"),
        ("stripe", "Stripe"),
        ("paypal", "PayPal"),
    ]

    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE, related_name="payment_settings",
    )
    provider = models.CharField(max_length=40, choices=PROVIDER_CHOICES, default="mpesa_daraja")
    payments_enabled = models.BooleanField(default=False)

    paybill_number = models.CharField(max_length=20, blank=True)
    till_number = models.CharField(max_length=20, blank=True)
    business_short_code = models.CharField(max_length=20, blank=True)

    # Template like "{student_id}" or "ADM-{student_id}" rendered per student.
    account_reference_format = models.CharField(max_length=120, default="{student_id}")
    default_payment_description = models.CharField(max_length=200, default="School fees payment")
    receipt_prefix = models.CharField(max_length=10, blank=True)

    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_school_payment_settings",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="updated_school_payment_settings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["school__name"]

    def __str__(self):
        return f"{self.school.name} - {self.get_provider_display()}"

    @property
    def effective_short_code(self):
        """Daraja BusinessShortCode: explicit override, else the PayBill."""
        return self.business_short_code or self.paybill_number

    def account_reference_for(self, student):
        """Render the account reference template for a student."""
        if student is None:
            return "SUBSCRIPTION"
        try:
            return self.account_reference_format.format(
                student_id=student.student_id or "",
                student_name=student.name or "",
                admission_no=student.student_id or "",
            )[:100] or "FEES"
        except (KeyError, IndexError, AttributeError):
            return student.student_id or "FEES"


class PaymentTransaction(models.Model):
    """A single online fee-payment attempt (M-Pesa STK push or future providers)."""

    STATUS_CHOICES = [
        ("processing", "Processing"),
        ("success", "Success"),
        ("failed", "Failed"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="payment_transactions",
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="payment_transactions",
    )
    invoice = models.ForeignKey(
        "results.Invoice", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="payment_transactions",
    )
    parent = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="payment_transactions",
    )
    # Denormalised snapshot so the feed keeps history even if links change.
    parent_name = models.CharField(max_length=200, blank=True)
    parent_phone = models.CharField(max_length=20, blank=True)

    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default="KES")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="processing")

    reference = models.CharField(max_length=40, unique=True, help_text="Internal reference, e.g. EDU-PAY-000012")

    # Provider references (Daraja STK push)
    checkout_request_id = models.CharField(max_length=60, blank=True, db_index=True)
    merchant_request_id = models.CharField(max_length=60, blank=True, db_index=True)
    mpesa_receipt_number = models.CharField(max_length=40, blank=True)
    result_code = models.IntegerField(null=True, blank=True)
    result_description = models.CharField(max_length=255, blank=True)
    provider = models.CharField(max_length=40, default="mpesa_daraja")

    # Raw callback for the audit trail (no secrets involved).
    callback_payload = models.JSONField(default=dict, blank=True)

    initiated_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-initiated_at"]
        indexes = [
            models.Index(fields=["school", "-initiated_at"]),
            models.Index(fields=["school", "status"]),
        ]

    def __str__(self):
        return f"{self.reference} - {self.student} - {self.amount} ({self.status})"

    @property
    def elapsed_seconds(self):
        if not self.completed_at:
            return None
        return max(0, int((self.completed_at - self.initiated_at).total_seconds()))

    def to_feed_payload(self, previous_status=""):
        """Canonical payload used by the accountant real-time feed."""
        return {
            "transaction_id": self.reference,
            "pk": self.pk,
            "student_name": self.student.name,
            "parent_name": self.parent_name,
            "amount": str(self.amount),
            "currency": self.currency,
            "status": self.status,
            "previous_status": previous_status,
            "payment_date": self.completed_at.strftime("%Y-%m-%d") if self.completed_at else "",
            "initiated_at": self.initiated_at.strftime("%Y-%m-%d %H:%M:%S"),
            "completion_time": self.completed_at.strftime("%Y-%m-%d %H:%M:%S") if self.completed_at else "",
            "elapsed_seconds": self.elapsed_seconds if self.elapsed_seconds is not None else "",
            "receipt_number": self.mpesa_receipt_number or "",
        }


class PaymentEvent(models.Model):
    """Append-only event stream for the real-time accountant feed.

    Consumers track the last seen event id (cursor) and fetch anything newer,
    which gives duplicate suppression, catch-up after reconnect, and works on
    plain WSGI today while remaining a drop-in source for Channels layers.
    """

    EVENT_TYPES = [
        ("new_payment_pending", "New payment pending"),
        ("status_update", "Payment status update"),
    ]

    transaction = models.ForeignKey(
        PaymentTransaction, on_delete=models.CASCADE, related_name="events",
    )
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="payment_events",
    )
    event_type = models.CharField(max_length=40, choices=EVENT_TYPES)
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.event_type} #{self.transaction.reference}"


class StudentParentLink(models.Model):
    """Links a portal user (role=parent) to a student for online payments.

    The core Student model stores parent_name/parent_phone strings only, so
    this module-local link table maps portal accounts to students. Staff can
    manage it; a sensible fallback matches by parent phone number.
    """

    student = models.OneToOneField(
        "results.Student", on_delete=models.CASCADE, related_name="payment_parent_link",
    )
    parent = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="payment_student_links",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_student_parent_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["parent__username", "student__name"]

    def __str__(self):
        return f"{self.parent} -> {self.student}"
