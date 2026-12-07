"""
Module 5: Advanced Communication & Alerts System
All models are school-scoped following project conventions.
"""
import re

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


# ═══════════════════════════════════════════════════════════════════════════
# EDUCATION NEWS CENTRE
# Central publishing for the Control Tower, read by school admins & teachers.
# Lives inside the Communication module — no separate app, no second
# notification system (published stories reuse `Notification` above).
# ═══════════════════════════════════════════════════════════════════════════

from django.conf import settings as django_settings
from django.utils.text import slugify


class NewsCategory(models.Model):
    """Editorial taxonomy for education news (seeded with the Kenyan
    education beat list; editors can add/disable categories at runtime)."""

    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=140, unique=True, blank=True)
    description = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "category"
            slug, n = base, 2
            while NewsCategory.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug, n = f"{base}-{n}", n + 1
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class NewsArticleQuerySet(models.QuerySet):
    """Live = published *and* inside its publication window.

    Scheduled stories become visible on their own the moment
    ``scheduled_at`` passes (lazy publication), so readers never see a
    story early and nothing depends on a cron being configured.
    ``publish_scheduled_news`` later materialises the status + notifications.
    """

    def live(self, now=None):
        now = now or timezone.now()
        return self.filter(
            models.Q(status="published", published_at__isnull=False, published_at__lte=now)
            | models.Q(status="scheduled", scheduled_at__isnull=False, scheduled_at__lte=now)
        )

    def for_reader(self, user):
        """Only stories this user is entitled to read (role + tenant)."""
        qs = self.live()
        role = getattr(user, "role", "")
        if getattr(user, "is_superuser", False) or role in ("ceo", "super_admin"):
            return qs.distinct()
        from results.group_access import has_school_admin_rights

        if role == "admin" or has_school_admin_rights(user):
            qs = qs.filter(audience_role__in=("all", "admins"))
        elif role == "teacher":
            qs = qs.filter(audience_role__in=("all", "teachers"))
        elif role == "staff":
            # Non-teaching staff read school-wide stories, never the
            # admins-only or teachers-only ones.
            qs = qs.filter(audience_role="all")
        else:
            return qs.none()
        school = getattr(user, "school", None)
        if school is None:
            return qs.none()
        # School-specific stories stay inside the selected tenant; the
        # M2M join needs distinct() to avoid duplicated rows.
        return qs.filter(
            models.Q(audience_scope="all_schools")
            | models.Q(audience_scope="selected_schools", schools=school)
        ).distinct()


class NewsArticle(models.Model):
    """One published story. Four content modes (original writing, pasted
    text, external link, official notice) share one record so listings,
    search and reading history never split the same story in two.
    """

    CONTENT_TYPES = [
        ("original", "Original article"),
        ("pasted", "Pasted text / report"),
        ("external", "External news link"),
        ("notice", "Official circular / notice"),
    ]
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("scheduled", "Scheduled"),
        ("published", "Published"),
        ("archived", "Archived"),
    ]
    AUDIENCE_ROLES = [
        ("all", "Administrators & teachers"),
        ("admins", "School administrators"),
        ("teachers", "Teachers"),
    ]
    AUDIENCE_SCOPES = [
        ("all_schools", "All eligible schools"),
        ("selected_schools", "Selected schools"),
    ]

    headline = models.CharField(max_length=300)
    slug = models.SlugField(max_length=320, unique=True, blank=True)
    summary = models.TextField(blank=True, help_text="Standfirst / short summary shown on cards and at the top of the story.")
    body = models.TextField(blank=True, help_text="Sanitised HTML — paragraphs, headings, lists and links only.")
    content_type = models.CharField(max_length=20, choices=CONTENT_TYPES, default="original")

    category = models.ForeignKey(
        NewsCategory, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="articles",
    )
    tags = models.CharField(max_length=255, blank=True, help_text="Comma-separated tags.")

    # ── Attribution ────────────────────────────────────────────────────
    source_name = models.CharField(max_length=200, blank=True)
    source_url = models.URLField(max_length=500, blank=True)
    source_published_at = models.DateTimeField(null=True, blank=True)
    byline = models.CharField(max_length=120, blank=True, help_text="Shown instead of the account name when set.")
    author = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="news_authored",
    )
    editor_note = models.TextField(blank=True, help_text="Editor's note / why this link matters — kept separate from the source's own words.")
    attachment = models.FileField(upload_to="news_attachments/", blank=True, null=True)

    featured_image = models.ImageField(upload_to="news_images/", null=True, blank=True)
    image_caption = models.CharField(max_length=255, blank=True)
    image_attribution = models.CharField(max_length=200, blank=True)

    # ── Workflow ───────────────────────────────────────────────────────
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft", db_index=True)
    is_featured = models.BooleanField(default=False, help_text="Lead story in the Featured Education News slot.")
    is_important = models.BooleanField(default=False, help_text="Show in the Important Updates band.")
    notify_audience = models.BooleanField(default=False, help_text="Send one in-app notification when this is published.")
    notified_at = models.DateTimeField(null=True, blank=True)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True, db_index=True)

    # ── Audience ───────────────────────────────────────────────────────
    audience_role = models.CharField(max_length=20, choices=AUDIENCE_ROLES, default="all")
    audience_scope = models.CharField(max_length=20, choices=AUDIENCE_SCOPES, default="all_schools")
    schools = models.ManyToManyField("results.School", blank=True, related_name="news_articles")

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="news_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NewsArticleQuerySet.as_manager()

    class Meta:
        ordering = ["-published_at", "-created_at"]
        verbose_name = "education news article"
        indexes = [
            models.Index(fields=["status", "-published_at"], name="news_status_pub_idx"),
            models.Index(fields=["category", "status"], name="news_cat_status_idx"),
            models.Index(fields=["status", "scheduled_at"], name="news_sched_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.headline)[:280] or "story"
            slug, n = base, 2
            while NewsArticle.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug, n = f"{base}-{n}", n + 1
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self):
        return self.headline

    # ── Reader-facing helpers ──────────────────────────────────────────
    @property
    def is_live(self):
        now = timezone.now()
        if self.status == "published":
            return bool(self.published_at and self.published_at <= now)
        if self.status == "scheduled":
            return bool(self.scheduled_at and self.scheduled_at <= now)
        return False

    @property
    def display_date(self):
        return self.published_at or self.scheduled_at or self.created_at

    @property
    def reading_minutes(self):
        words = len((self.summary + " " + re.sub(r"<[^>]+>", " ", self.body)).split())
        return max(1, round(words / 200))

    @property
    def audience_label(self):
        role = dict(self.AUDIENCE_ROLES).get(self.audience_role, self.audience_role)
        if self.audience_scope == "selected_schools":
            n = self.schools.count()
            return f"{role} · {n} school{'s' if n != 1 else ''}"
        return f"{role} · all schools"

    @property
    def author_label(self):
        """Safe byline — never touches a missing FK (templates choke on that)."""
        if self.byline:
            return self.byline
        for account in (self.author, self.created_by):
            if account is None:
                continue
            name = (account.get_full_name() or "").strip()
            if name:
                return name
            if account.username:
                return account.username
        return "EduData Hub newsroom"

    @property
    def source_type_label(self):
        """How this story relates to the original reporting — shown to readers."""
        return dict(self.CONTENT_TYPES).get(self.content_type, self.content_type)


class NewsRead(models.Model):
    """Per-user read marker — unique per (user, article) so re-opening a
    story never duplicates history rows."""

    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="news_reads",
    )
    article = models.ForeignKey(
        NewsArticle, on_delete=models.CASCADE, related_name="reads",
    )
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "article"], name="news_read_unique"),
        ]
        indexes = [models.Index(fields=["user", "-read_at"], name="news_read_user_idx")]

    def __str__(self):
        return f"{self.user} read {self.article_id}"


class NewsBookmark(models.Model):
    """Saved-for-later list, same idempotency guarantee as reads."""

    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="news_bookmarks",
    )
    article = models.ForeignKey(
        NewsArticle, on_delete=models.CASCADE, related_name="bookmarks",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "article"], name="news_bookmark_unique"),
        ]
        indexes = [models.Index(fields=["user", "-created_at"], name="news_bookmark_user_idx")]
        verbose_name_plural = "news bookmarks"

    def __str__(self):
        return f"{self.user} ★ {self.article_id}"


class NewsEditor(models.Model):
    """Explicit editorial grant: who besides Control Tower staff may write,
    publish and archive central education news."""

    user = models.OneToOneField(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="news_editor_access",
    )
    granted_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="news_grants_given",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "news editors"

    def __str__(self):
        return f"Editor: {self.user}"
