"""Public website & marketing models.

Kept deliberately dependency-free (no CMS package):

* ``SiteSection`` — editable homepage/marketing copy blocks with a
  draft → preview → publish → archive workflow plus revision history.
* ``FAQ``           — published question & answer pairs.
* ``Testimonial``   — quotes that must be approved by staff before publication.
* ``MediaAsset``    — validated screenshots/banners with alt text.
* ``DemoRequest``   — public demo bookings and their sales workflow.
* ``DemoActivity``  — contact history / internal notes against a request.
* ``ContentRevision`` — publication history enabling restore of earlier content.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxLengthValidator,
    RegexValidator,
    validate_email,
)
from django.db import models
from django.urls import reverse
from django.utils import timezone

# ---------------------------------------------------------------------------
# Choices shared across the app
# ---------------------------------------------------------------------------

class SectionStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"
    ARCHIVED = "archived", "Archived"


class TestimonialStatus(models.TextChoices):
    PENDING = "pending", "Pending review"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"


class DemoStatus(models.TextChoices):
    NEW = "new", "New"
    CONTACTED = "contacted", "Contacted"
    SCHEDULED = "scheduled", "Scheduled"
    COMPLETED = "completed", "Completed"
    FOLLOW_UP = "follow_up", "Follow-up"
    CLOSED = "closed", "Closed"


DEMO_STATUS_WORKFLOW = list(DemoStatus.choices)

phone_validator = RegexValidator(
    regex=r"^\+?[0-9\s\-().]{7,20}$",
    message="Enter a valid phone number (digits, spaces, +, - only).",
)

slug_validator = RegexValidator(
    regex=r"^[a-z0-9-]+$",
    message="Use lowercase letters, numbers and hyphens only.",
)


# ---------------------------------------------------------------------------
# Media library
# ---------------------------------------------------------------------------

def _media_upload_path(instance, filename: str) -> str:
    """Store uploads under media/website/<yyyy>/<mm>/<uuid>-<safe-name>."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    stamp = timezone.now()
    return f"website/{stamp:%Y/%m}/{uuid.uuid4().hex[:12]}.{ext}"


class MediaAsset(models.Model):
    """A validated image uploaded for public marketing use."""

    KIND_CHOICES = [
        ("screenshot", "Product screenshot"),
        ("banner", "Promotional banner"),
        ("logo", "Logo"),
        ("image", "General image"),
    ]
    # Extensions we accept. SVG is deliberately excluded (XSS risk when
    # rendered directly); everything is verified with Pillow after upload.
    ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif"}
    MAX_UPLOAD_BYTES = 4 * 1024 * 1024  # 4 MB

    title = models.CharField(max_length=150)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="screenshot")
    file = models.ImageField(upload_to=_media_upload_path, max_length=400)
    alt_text = models.CharField(
        max_length=200,
        validators=[MaxLengthValidator(200)],
        help_text="Describe the image for screen readers and SEO.",
    )
    caption = models.CharField(max_length=250, blank=True)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    is_public = models.BooleanField(
        default=True,
        help_text="Public assets may be shown on the marketing site.",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="website_media_uploads",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.title

    def clean(self):
        super().clean()
        name = getattr(self.file, "name", "") or ""
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext and ext not in self.ALLOWED_EXTENSIONS:
            raise ValidationError(
                {"file": f"Unsupported file type '.{ext}'. "
                         f"Allowed: {', '.join(sorted(self.ALLOWED_EXTENSIONS))}."}
            )
        if self.file and hasattr(self.file, "size") and self.file.size:
            if self.file.size > self.MAX_UPLOAD_BYTES:
                raise ValidationError(
                    {"file": f"Image is {self.file.size / 1024 / 1024:.1f} MB — "
                             "the maximum is 4 MB. Please compress it first."}
                )
        if not (self.alt_text or "").strip():
            raise ValidationError({"alt_text": "Alt text is required for accessibility."})


# ---------------------------------------------------------------------------
# Editable content sections (homepage copy, feature blurbs, contact, SEO)
# ---------------------------------------------------------------------------

class SiteSection(models.Model):
    """A named block of marketing copy that staff can draft/publish/archive.

    Templates call ``SiteSection.published("hero-title", "Fallback")`` so the
    public site keeps working (with safe defaults) even when nothing has been
    published yet.
    """

    key = models.SlugField(
        max_length=60,
        unique=True,
        validators=[slug_validator],
        help_text="Stable identifier used by templates, e.g. 'home-hero'.",
    )
    title = models.CharField(max_length=180, blank=True)
    body = models.TextField(
        blank=True,
        validators=[MaxLengthValidator(6000)],
        help_text="Plain text (line breaks preserved). HTML is escaped on render.",
    )
    image = models.ForeignKey(
        MediaAsset,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sections",
    )
    seo_title = models.CharField(
        max_length=70, blank=True,
        help_text="Fallback page title for SEO (max 70 chars).",
    )
    seo_description = models.CharField(
        max_length=160, blank=True,
        help_text="Meta description (max 160 chars).",
    )
    status = models.CharField(
        max_length=12, choices=SectionStatus.choices, default=SectionStatus.DRAFT,
        db_index=True,
    )
    sort_order = models.IntegerField(default=0)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="website_sections_edited",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "key"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.key} ({self.status})"

    # -- public helper ------------------------------------------------------
    @classmethod
    def published_text(cls, key: str, default: str = "") -> str:
        """Return the published body for *key*, or *default* when unpublished."""
        row = cls.objects.filter(key=key, status=SectionStatus.PUBLISHED).first()
        return (row.body if row and row.body else default)

    @classmethod
    def published_title(cls, key: str, default: str = "") -> str:
        row = cls.objects.filter(key=key, status=SectionStatus.PUBLISHED).first()
        return (row.title if row and row.title else default)


# ---------------------------------------------------------------------------
# FAQ
# ---------------------------------------------------------------------------

class FAQ(models.Model):
    question = models.CharField(max_length=200)
    answer = models.TextField(validators=[MaxLengthValidator(3000)])
    sort_order = models.IntegerField(default=0)
    is_published = models.BooleanField(default=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]
        verbose_name = "FAQ"
        verbose_name_plural = "FAQs"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.question


# ---------------------------------------------------------------------------
# Testimonials (staff-moderated; never auto-published)
# ---------------------------------------------------------------------------

class Testimonial(models.Model):
    quote = models.TextField(validators=[MaxLengthValidator(1200)])
    author_name = models.CharField(max_length=120)
    author_role = models.CharField(
        max_length=120, blank=True,
        help_text="e.g. 'Principal', 'Deputy Head — Academics'.",
    )
    school_name = models.CharField(max_length=160, blank=True)
    email = models.EmailField(
        blank=True,
        help_text="Private — used only to confirm consent, never published.",
    )
    consent_given = models.BooleanField(
        default=False,
        help_text="The author agreed to publication of this quote.",
    )
    status = models.CharField(
        max_length=12, choices=TestimonialStatus.choices,
        default=TestimonialStatus.PENDING, db_index=True,
    )
    photo = models.ForeignKey(
        MediaAsset, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="testimonials",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="testimonials_reviewed",
    )
    review_note = models.CharField(max_length=300, blank=True)
    submitted_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.author_name} ({self.status})"

    def clean(self):
        super().clean()
        if not self.consent_given:
            raise ValidationError(
                "Consent must be given before a testimonial can be saved."
            )


# ---------------------------------------------------------------------------
# Demo requests & workflow
# ---------------------------------------------------------------------------

DEMO_POPULATION_CHOICES = [
    ("under_100", "Under 100 students"),
    ("100_300", "100 – 300 students"),
    ("300_600", "300 – 600 students"),
    ("600_1000", "600 – 1,000 students"),
    ("over_1000", "Over 1,000 students"),
]

DEMO_INTEREST_CHOICES = [
    ("results", "Academic results & report cards"),
    ("curriculum", "Curriculum Intelligence"),
    ("fees", "Fees & accounting"),
    ("attendance", "Attendance"),
    ("staff", "Staff management"),
    ("analytics", "Analytics & reporting"),
    ("transport", "Transport live tracking"),
    ("health", "Health records"),
    ("discipline", "Discipline & behaviour tracking"),
    ("library", "Library"),
    ("sms_comm", "SMS & communication"),
    ("other", "Something else"),
]

DEMO_FORMAT_CHOICES = [
    ("online", "Online meeting"),
    ("phone", "Phone call"),
    ("in_person", "In person"),
]


class DemoRequest(models.Model):
    """A public demo booking. Never visible to non Control-Tower users."""

    full_name = models.CharField(max_length=120)
    work_email = models.EmailField(validators=[validate_email])
    phone = models.CharField(max_length=20, validators=[phone_validator])
    school_name = models.CharField(max_length=160)
    professional_role = models.CharField(max_length=100)
    student_population = models.CharField(
        max_length=20, choices=DEMO_POPULATION_CHOICES,
    )
    # Comma-separated interest codes from DEMO_INTEREST_CHOICES (portable,
    # filterable with contains lookups, no M2M table needed for this size).
    interests = models.TextField(blank=True)
    demo_format = models.CharField(
        max_length=20, choices=DEMO_FORMAT_CHOICES, default="online",
    )
    preferred_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Visitor's preferred date/time (not confirmed until staff schedule it).",
    )
    contact_to_arrange = models.BooleanField(
        default=False,
        help_text="Visitor prefers that we contact them to arrange a time.",
    )
    message = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    marketing_consent = models.BooleanField(default=False)

    # -- workflow -----------------------------------------------------------
    status = models.CharField(
        max_length=16, choices=DemoStatus.choices,
        default=DemoStatus.NEW, db_index=True,
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="demo_requests_assigned",
    )
    scheduled_at = models.DateTimeField(
        null=True, blank=True,
        help_text="The confirmed demo time set by staff.",
    )
    converted_school = models.ForeignKey(
        "results.School", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="converted_demo_requests",
        help_text="Set when this prospect's school is onboarded (link the "
                  "existing school record — never create a duplicate).",
    )
    converted_at = models.DateTimeField(null=True, blank=True)

    # -- lead source (captured silently at submission for reporting) ----------
    referrer = models.CharField(
        max_length=500, blank=True,
        help_text="Referring page (HTTP_REFERER) when the form was submitted.",
    )
    utm_source = models.CharField(
        max_length=80, blank=True,
        help_text="e.g. google, facebook, newsletter.",
    )
    utm_medium = models.CharField(max_length=80, blank=True)
    utm_campaign = models.CharField(max_length=120, blank=True)

    # -- anti-abuse metadata (never shown to the visitor) --------------------
    submitted_ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.full_name} — {self.school_name} ({self.status})"

    def get_absolute_url(self) -> str:
        return reverse("website:ct_demo_detail", args=[self.pk])

    def interest_list(self) -> list[str]:
        return [i.strip() for i in (self.interests or "").split(",") if i.strip()]

    def interest_labels(self) -> list[str]:
        lookup = dict(DEMO_INTEREST_CHOICES)
        return [lookup.get(code, code) for code in self.interest_list()]

    def source_label(self) -> str:
        """Human-readable acquisition source used by reports & CSV export."""
        if self.utm_source:
            bits = [self.utm_source]
            if self.utm_medium:
                bits.append(self.utm_medium)
            if self.utm_campaign:
                bits.append(self.utm_campaign)
            return " / ".join(bits)
        if self.referrer:
            host = urlparse(self.referrer).netloc
            return host or "Referral"
        return "Direct"

    @property
    def is_overdue_follow_up(self) -> bool:
        """Follow-up items untouched for 3+ days are flagged in the CT view."""
        if self.status != DemoStatus.FOLLOW_UP:
            return False
        cutoff = timezone.now() - timedelta(days=3)
        last = self.activities.order_by("-created_at").first()
        ref = last.created_at if last else self.updated_at
        return ref < cutoff


class DemoActivity(models.Model):
    """Contact history / internal notes against a demo request."""

    KIND_CHOICES = [
        ("note", "Internal note"),
        ("call", "Call"),
        ("email", "Email"),
        ("meeting", "Meeting"),
        ("status", "Status change"),
        ("schedule", "Scheduled"),
        ("convert", "Converted"),
    ]

    demo_request = models.ForeignKey(
        DemoRequest, on_delete=models.CASCADE, related_name="activities",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="demo_activities",
    )
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default="note")
    body = models.TextField(validators=[MaxLengthValidator(2000)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.get_kind_display()} on #{self.demo_request_id}"


# ---------------------------------------------------------------------------
# Content revision history (restore previous published copy)
# ---------------------------------------------------------------------------

class ContentRevision(models.Model):
    """Snapshot of a SiteSection/FAQ at save-time, for restore/audit."""

    ACTION_CHOICES = [
        ("create", "Created"),
        ("update", "Updated"),
        ("publish", "Published"),
        ("archive", "Archived"),
        ("restore", "Restored"),
    ]

    section = models.ForeignKey(
        SiteSection, null=True, blank=True,
        on_delete=models.CASCADE, related_name="revisions",
    )
    faq = models.ForeignKey(
        FAQ, null=True, blank=True,
        on_delete=models.CASCADE, related_name="revisions",
    )
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    snapshot = models.JSONField(default=dict)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="content_revisions",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        target = self.section or self.faq
        return f"{target} · {self.action} @ {self.created_at:%Y-%m-%d %H:%M}"
