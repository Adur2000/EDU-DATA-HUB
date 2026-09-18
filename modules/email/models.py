"""Email channel models.

All new, separate tables — no existing table is altered destructively.
Mirrors the SMS module architecture: encrypted settings singleton, outbox
queue with retries, per-tenant logs, usage tracking, and consent/suppression
records.
"""
from django.conf import settings
from django.db import models

from .crypto import decrypt_secret, encrypt_secret


def _uuid_key():
    import uuid
    return uuid.uuid4().hex


class EmailSettings(models.Model):
    """Global email provider credentials (Control Tower managed).

    SMTP is the universal provider (works with Mailgun, SES, SendGrid,
    Postmark, or any relay). Mailgun API optional. Secrets encrypted at rest
    and never exposed in templates or API responses.
    """

    PROVIDER_CHOICES = [
        ("smtp", "SMTP (any provider — Mailgun/SES/SendGrid/Postmark/…)"),
        ("mailgun_api", "Mailgun API"),
    ]

    provider = models.CharField(max_length=30, choices=PROVIDER_CHOICES, default="smtp")

    # SMTP credentials (encrypted)
    smtp_host = models.CharField(max_length=255, blank=True, default="")
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_username_encrypted = models.TextField(blank=True, default="")
    smtp_password_encrypted = models.TextField(blank=True, default="")
    smtp_use_tls = models.BooleanField(default=True)

    # Mailgun API credentials (encrypted)
    mailgun_api_key_encrypted = models.TextField(blank=True, default="")
    mailgun_domain = models.CharField(max_length=255, blank=True, default="")

    # Platform-level sender defaults (tenant branding overrides per school)
    default_from_email = models.EmailField(blank=True, default="noreply@edudatahub.app")
    default_from_name = models.CharField(max_length=120, blank=True, default="EduData Hub")
    reply_to = models.EmailField(blank=True, default="")

    # Feature flags
    channel_enabled = models.BooleanField(
        default=False,
        db_column="email_channel_enabled",
        help_text="Global master switch for the email channel",
    )
    payment_receipts_enabled = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_email_settings",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="updated_email_settings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Email settings"
        verbose_name_plural = "Email settings"

    def __str__(self):
        return f"Email settings ({self.get_provider_display()})"

    @classmethod
    def get_solo(cls):
        return cls.objects.first() or cls()

    @property
    def is_configured(self):
        if self.provider == "smtp":
            return bool(self.smtp_host and self.smtp_username_encrypted)
        if self.provider == "mailgun_api":
            return bool(self.mailgun_api_key_encrypted and self.mailgun_domain)
        return False

    @property
    def is_active(self):
        return self.channel_enabled and self.is_configured

    # -- Secrets -----------------------------------------------------------
    def set_smtp_username(self, raw): self.smtp_username_encrypted = encrypt_secret(raw) if raw else ""
    def set_smtp_password(self, raw): self.smtp_password_encrypted = encrypt_secret(raw) if raw else ""
    def set_mailgun_api_key(self, raw): self.mailgun_api_key_encrypted = encrypt_secret(raw) if raw else ""

    @property
    def smtp_username(self): return decrypt_secret(self.smtp_username_encrypted)
    @property
    def smtp_password(self): return decrypt_secret(self.smtp_password_encrypted)
    @property
    def mailgun_api_key(self): return decrypt_secret(self.mailgun_api_key_encrypted)


class SchoolEmailSettings(models.Model):
    """Per-school (tenant) email settings and branding.

    Complements — never replaces — EmailSettings. Adds email_enabled flag and
    white-label sender identity.
    """

    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE, related_name="email_settings",
    )
    email_enabled = models.BooleanField(default=False, help_text="Per-tenant email channel flag")
    from_name = models.CharField(max_length=120, blank=True, default="")
    from_email = models.EmailField(blank=True, default="")
    reply_to = models.EmailField(blank=True, default="")
    logo = models.ImageField(upload_to="email_branding/", null=True, blank=True)
    footer_text = models.TextField(blank=True, default="")

    # Tenant credentials (optional — falls back to platform credentials)
    use_own_credentials = models.BooleanField(default=False)
    provider = models.CharField(max_length=30, choices=EmailSettings.PROVIDER_CHOICES, default="smtp")
    smtp_host = models.CharField(max_length=255, blank=True, default="")
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_username_encrypted = models.TextField(blank=True, default="")
    smtp_password_encrypted = models.TextField(blank=True, default="")
    smtp_use_tls = models.BooleanField(default=True)
    mailgun_api_key_encrypted = models.TextField(blank=True, default="")
    mailgun_domain = models.CharField(max_length=255, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "School email settings"
        verbose_name_plural = "School email settings"

    def __str__(self):
        return f"Email settings — {self.school.name}"

    @classmethod
    def for_school(cls, school):
        return cls.objects.get_or_create(school=school)[0]

    @property
    def is_configured(self):
        if not self.use_own_credentials:
            return True  # falls back to platform settings
        if self.provider == "smtp":
            return bool(self.smtp_host and self.smtp_username_encrypted)
        if self.provider == "mailgun_api":
            return bool(self.mailgun_api_key_encrypted and self.mailgun_domain)
        return False

    # -- Secrets -----------------------------------------------------------
    def set_smtp_username(self, raw): self.smtp_username_encrypted = encrypt_secret(raw) if raw else ""
    def set_smtp_password(self, raw): self.smtp_password_encrypted = encrypt_secret(raw) if raw else ""
    def set_mailgun_api_key(self, raw): self.mailgun_api_key_encrypted = encrypt_secret(raw) if raw else ""

    @property
    def smtp_username(self): return decrypt_secret(self.smtp_username_encrypted)
    @property
    def smtp_password(self): return decrypt_secret(self.smtp_password_encrypted)
    @property
    def mailgun_api_key(self): return decrypt_secret(self.mailgun_api_key_encrypted)


class EmailTemplate(models.Model):
    """Stored email templates with placeholder support.

    Placeholders: {student_name} {parent_name} {amount_paid} {balance}
    {payment_date} {school_name} {receipt_no} — plus free-form templates.
    """

    KIND_CHOICES = [
        ("payment_receipt", "Payment receipt"),
        ("announcement", "Announcement"),
        ("general", "General"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="email_templates", help_text="Null = platform-wide default",
    )
    kind = models.CharField(max_length=30, choices=KIND_CHOICES, default="general")
    name = models.CharField(max_length=200)
    subject = models.CharField(max_length=255)
    body = models.TextField(help_text="Supports {placeholders} and plain text (or HTML)")
    is_html = models.BooleanField(default=False)
    is_default = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "name"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.name}"


class EmailLog(models.Model):
    """One row per send attempt (mirrors SmsLog).

    Status lifecycle: queued → sent | failed → delivered | bounced | complained.
    """

    STATUS_CHOICES = [
        ("queued", "Queued"),
        ("sent", "Sent"),
        ("failed", "Failed"),
        ("delivered", "Delivered"),
        ("bounced", "Bounced"),
        ("complained", "Complaint (spam)"),
    ]

    idempotency_key = models.CharField(max_length=120, unique=True, db_index=True)
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="email_logs",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="emails_sent",
    )
    to_email = models.EmailField()
    to_name = models.CharField(max_length=200, blank=True, default="")
    subject = models.CharField(max_length=255)
    body = models.TextField()
    is_html = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="queued")
    provider = models.CharField(max_length=30, blank=True, default="")
    provider_message_id = models.CharField(max_length=255, blank=True, default="")
    error = models.TextField(blank=True, default="")
    attempts = models.PositiveIntegerField(default=0)
    source = models.CharField(
        max_length=30, blank=True, default="",
        help_text="compose | chat | announcement | payment | manual_receipt | test",
    )
    related_object_id = models.CharField(max_length=60, blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["school", "-created_at"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"{self.to_email} — {self.subject} ({self.status})"


class EmailOutbox(models.Model):
    """Queue for background sending (bulk + scheduled sends)."""

    email_log = models.OneToOneField(EmailLog, on_delete=models.CASCADE, related_name="outbox_entry")
    scheduled_for = models.DateTimeField(null=True, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Email outbox entry"
        verbose_name_plural = "Email outbox"

    def __str__(self):
        return f"Outbox → {self.email_log.to_email}"


class EmailAttachment(models.Model):
    """Files attached to an email (e.g. PDF receipt)."""

    email_log = models.ForeignKey(EmailLog, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="email_attachments/")
    filename = models.CharField(max_length=255)

    def __str__(self):
        return self.filename


class EmailUsage(models.Model):
    """Per-tenant monthly email volume tracking."""

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="email_usage")
    period = models.CharField(max_length=7, help_text="YYYY-MM")
    count = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("school", "period")]
        verbose_name = "Email usage"
        verbose_name_plural = "Email usage"

    def __str__(self):
        return f"{self.school.name} {self.period}: {self.count}"


class EmailConsent(models.Model):
    """Marketing consent proof (Suggestion F)."""

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True, blank=True)
    email = models.EmailField()
    consented = models.BooleanField(default=True)
    source = models.CharField(max_length=120, blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["email"])]

    def __str__(self):
        return f"{self.email} ({'consented' if self.consented else 'revoked'})"


class EmailSuppression(models.Model):
    """Hard bounces and complaints — never email these addresses again."""

    REASON_CHOICES = [("hard_bounce", "Hard bounce"), ("complaint", "Spam complaint")]

    email = models.EmailField(unique=True)
    reason = models.CharField(max_length=20, choices=REASON_CHOICES)
    school = models.ForeignKey("results.School", on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.email} ({self.get_reason_display()})"


class EmailUnsubscribe(models.Model):
    """Per-channel opt-outs from the preference centre."""

    email = models.EmailField(db_index=True)
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True, blank=True)
    channel = models.CharField(
        max_length=20, default="marketing",
        choices=[("marketing", "Marketing"), ("announcements", "Announcements")],
    )
    token = models.CharField(max_length=64, unique=True, default=_uuid_key)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("email", "school", "channel")]

    def __str__(self):
        return f"{self.email} — no {self.channel}"
