"""SMS models: settings, logs, and outbox queue.

SMS is an additional channel layered on top of the existing in-app chat -
chat tables are never touched. Every message attempt is logged in SmsLog
with tenant isolation (school FK) and provider status.
"""
from django.conf import settings
from django.db import models

from .crypto import decrypt_secret, encrypt_secret


class SmsSettings(models.Model):
    """Global Celcom Africa credentials (Control Tower managed).

    Singleton row. Secrets are stored encrypted; never exposed in templates
    or API responses.
    """

    partner_id_encrypted = models.TextField(blank=True)
    api_key_encrypted = models.TextField(blank=True)
    shortcode_encrypted = models.TextField(blank=True)

    payments_enabled = models.BooleanField(default=False, help_text="Payment-confirmation SMS trigger")
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_sms_settings",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="updated_sms_settings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "SMS settings"
        verbose_name_plural = "SMS settings"

    def __str__(self):
        return "Celcom Africa SMS settings"

    @classmethod
    def get_solo(cls):
        return cls.objects.first() or cls()

    # -- Secrets ---------------------------------------------------------
    def set_partner_id(self, raw): self.partner_id_encrypted = encrypt_secret(raw) if raw else ""
    def set_api_key(self, raw): self.api_key_encrypted = encrypt_secret(raw) if raw else ""
    def set_shortcode(self, raw): self.shortcode_encrypted = encrypt_secret(raw) if raw else ""

    @property
    def partner_id(self): return decrypt_secret(self.partner_id_encrypted) if self.partner_id_encrypted else ""

    @property
    def api_key(self): return decrypt_secret(self.api_key_encrypted) if self.api_key_encrypted else ""

    @property
    def shortcode(self): return decrypt_secret(self.shortcode_encrypted) if self.shortcode_encrypted else ""

    @property
    def is_configured(self):
        return bool(self.partner_id and self.api_key and self.shortcode)


class SmsLog(models.Model):
    """Every SMS attempt, with tenant isolation and provider status."""

    STATUS_CHOICES = [
        ("queued", "Queued"),
        ("sent", "Sent"),
        ("failed", "Failed"),
    ]
    SOURCE_CHOICES = [
        ("direct", "Direct"),
        ("bulk_parents", "Bulk to parents"),
        ("bulk_staff", "Bulk to staff"),
        ("chat", "Chat 'also send as SMS'"),
        ("payment_confirmation", "Payment confirmation"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="sms_logs",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sent_sms",
    )
    recipient_name = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=20)
    message = models.TextField()
    source = models.CharField(max_length=40, choices=SOURCE_CHOICES, default="direct")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="queued")
    provider_message_id = models.CharField(max_length=80, blank=True)
    error_message = models.CharField(max_length=255, blank=True)
    students = models.ManyToManyField(
        "results.Student", blank=True, related_name="sms_logs",
    )

    queued_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-queued_at"]
        indexes = [models.Index(fields=["school", "-queued_at"])]

    def __str__(self):
        return f"{self.phone} ({self.status})"


class SmsOutbox(models.Model):
    """Pending sends so bulk jobs can be processed in batches without
    blocking the request that created them."""

    log = models.OneToOneField(SmsLog, on_delete=models.CASCADE, related_name="outbox_entry")

    class Meta:
        verbose_name = "SMS outbox entry"
