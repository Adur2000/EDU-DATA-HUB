"""
Module 5: Advanced Communication & Alerts System
All models are school-scoped following project conventions.
"""
from django.db import models
from django.utils import timezone


class WhatsAppSettings(models.Model):
    """Global Meta WhatsApp Cloud API credentials (Control Tower singleton).

    Mirrors the SmsSettings pattern: secrets are stored encrypted at rest and
    only exposed through decrypting properties. School admins never set these —
    every school reuses the Control Tower's Cloud API connection.
    """

    token_encrypted = models.TextField(
        blank=True, help_text="WHATSAPP_TOKEN — permanent system-user access token"
    )
    phone_number_id = models.CharField(
        max_length=80, blank=True,
        help_text="WHATSAPP_PHONE_NUMBER_ID — the WhatsApp business phone's ID",
    )
    verify_token_encrypted = models.TextField(
        blank=True, help_text="WHATSAPP_VERIFY_TOKEN — webhook verification string",
    )
    updated_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="whatsapp_settings_updated",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "WhatsApp Cloud API Settings"

    @classmethod
    def load(cls):
        """Return the singleton row, creating it on first access."""
        obj = cls.objects.first()
        return obj or cls.objects.create()

    def set_token(self, raw):
        from modules.sms.crypto import encrypt_secret
        self.token_encrypted = encrypt_secret(raw) if raw else ""

    def set_verify_token(self, raw):
        from modules.sms.crypto import encrypt_secret
        self.verify_token_encrypted = encrypt_secret(raw) if raw else ""

    @property
    def token(self):
        from modules.sms.crypto import decrypt_secret
        return decrypt_secret(self.token_encrypted) if self.token_encrypted else ""

    @property
    def verify_token(self):
        from modules.sms.crypto import decrypt_secret
        return decrypt_secret(self.verify_token_encrypted) if self.verify_token_encrypted else ""

    @property
    def is_configured(self):
        return bool(self.token and self.phone_number_id)


# ─── MESSAGING ───────────────────────────────────────────────────────────────

class Conversation(models.Model):
    TYPE_CHOICES = [
        ("direct", "Direct Message"),
        ("group", "Group Chat"),
        ("broadcast", "Broadcast / Announcement"),
    ]
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="conversations"
    )
    title = models.CharField(max_length=200, blank=True, help_text="Required for group/broadcast")
    conversation_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default="direct")
    created_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True,
        related_name="conversations_created"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title or f"{self.get_conversation_type_display()} ({self.pk})"

    @property
    def last_message(self):
        # Views batch-prefetch this via _annotate_conversations; fall back
        # to the per-row query only when rendered outside those views.
        prefetched = getattr(self, "_prefetched_last_message", None)
        if prefetched is not None:
            return prefetched
        if hasattr(self, "_prefetched_last_message"):
            return None  # prefetched as "no messages" — don't re-query
        return self.messages.filter(is_deleted=False).order_by("-created_at").first()

    @property
    def member_count(self):
        prefetched = getattr(self, "_prefetched_member_count", None)
        if prefetched is not None:
            return prefetched
        return self.members.count()


class ConversationMember(models.Model):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="members"
    )
    user = models.ForeignKey(
        "results.User", on_delete=models.CASCADE, related_name="conversation_memberships"
    )
    joined_at = models.DateTimeField(auto_now_add=True)
    is_admin = models.BooleanField(default=False)
    last_seen = models.DateTimeField(null=True, blank=True)
    is_muted = models.BooleanField(default=False)

    class Meta:
        unique_together = [("conversation", "user")]
        ordering = ["joined_at"]

    def __str__(self):
        return f"{self.user} in {self.conversation}"

    def unread_count(self):
        return self.conversation.messages.filter(
            is_deleted=False,
            created_at__gt=self.last_seen or timezone.datetime.min.replace(tzinfo=timezone.UTC)
        ).exclude(sender=self.user).count()


class Message(models.Model):
    TYPE_CHOICES = [
        ("text", "Text"),
        ("image", "Image"),
        ("document", "Document"),
        ("system", "System"),
    ]
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="messages"
    )
    sender = models.ForeignKey(
        "results.User", on_delete=models.CASCADE, related_name="comm_sent_messages"
    )
    content = models.TextField(blank=True)
    message_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default="text")
    is_pinned = models.BooleanField(default=False)
    parent_message = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="replies"
    )
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.sender.username}: {self.content[:50]}"

    def mark_read_by(self, user):
        MessageReadStatus.objects.get_or_create(message=self, user=user)

    @property
    def read_count(self):
        return self.read_statuses.count()


class MessageAttachment(models.Model):
    message = models.ForeignKey(
        Message, on_delete=models.CASCADE, related_name="attachments"
    )
    file = models.FileField(upload_to="communication/attachments/%Y/%m/")
    filename = models.CharField(max_length=255)
    file_size = models.PositiveIntegerField(null=True, blank=True, help_text="Size in bytes")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.filename


class MessageReadStatus(models.Model):
    message = models.ForeignKey(
        Message, on_delete=models.CASCADE, related_name="read_statuses"
    )
    user = models.ForeignKey(
        "results.User", on_delete=models.CASCADE, related_name="read_messages"
    )
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("message", "user")]

    def __str__(self):
        return f"{self.user} read msg {self.message_id}"


# ─── ALERT TRIGGERS ───────────────────────────────────────────────────────────

class AlertTrigger(models.Model):
    TRIGGER_TYPE_CHOICES = [
        ("academic", "Academic Performance"),
        ("attendance", "Attendance"),
        ("financial", "Financial / Fees"),
        ("health", "Health / Clinic"),
        ("behavior", "Behavior / Discipline"),
        ("custom", "Custom"),
    ]
    ACTION_CHOICES = [
        ("in_app", "In-App Notification"),
        ("email", "Email"),
        ("sms", "SMS"),
        ("all", "All Channels"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="alert_triggers"
    )
    trigger_name = models.CharField(max_length=200)
    trigger_type = models.CharField(max_length=20, choices=TRIGGER_TYPE_CHOICES)
    description = models.TextField(blank=True)
    action_type = models.CharField(max_length=20, choices=ACTION_CHOICES, default="in_app")
    message_template = models.TextField(
        help_text="Use {student_name}, {school_name}, {date}, {detail} as placeholders"
    )
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True,
        related_name="alert_triggers_created"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["trigger_type", "trigger_name"]

    def __str__(self):
        return f"{self.trigger_name} ({self.get_trigger_type_display()})"


class AlertLog(models.Model):
    STATUS_CHOICES = [
        ("sent", "Sent"),
        ("pending", "Pending"),
        ("failed", "Failed"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="alert_logs"
    )
    trigger = models.ForeignKey(
        AlertTrigger, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="logs"
    )
    title = models.CharField(max_length=255)
    message = models.TextField()
    recipient = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="alert_logs_received"
    )
    recipient_label = models.CharField(
        max_length=200, blank=True,
        help_text="Name/label when recipient is not a system user"
    )
    channel = models.CharField(max_length=20, default="in_app")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="sent")
    sent_at = models.DateTimeField(auto_now_add=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ["-sent_at"]

    def __str__(self):
        return f"{self.title} → {self.recipient or self.recipient_label}"


# ─── NOTIFICATIONS ────────────────────────────────────────────────────────────

class Notification(models.Model):
    TYPE_CHOICES = [
        ("info", "Info"),
        ("success", "Success"),
        ("warning", "Warning"),
        ("alert", "Alert"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="notifications"
    )
    user = models.ForeignKey(
        "results.User", on_delete=models.CASCADE, related_name="notifications"
    )
    title = models.CharField(max_length=255)
    body = models.TextField()
    notification_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default="info")
    is_read = models.BooleanField(default=False)
    action_url = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} → {self.user}"


class NotificationPreference(models.Model):
    DIGEST_CHOICES = [
        ("instant", "Instant"),
        ("daily", "Daily Digest"),
        ("weekly", "Weekly Digest"),
    ]

    user = models.OneToOneField(
        "results.User", on_delete=models.CASCADE, related_name="notification_preference"
    )
    sms_enabled = models.BooleanField(default=True)
    email_enabled = models.BooleanField(default=True)
    in_app_enabled = models.BooleanField(default=True)
    digest_type = models.CharField(max_length=20, choices=DIGEST_CHOICES, default="instant")
    fee_reminders = models.BooleanField(default=True)
    attendance_alerts = models.BooleanField(default=True)
    academic_alerts = models.BooleanField(default=True)
    health_alerts = models.BooleanField(default=True)

    def __str__(self):
        return f"Prefs for {self.user}"
