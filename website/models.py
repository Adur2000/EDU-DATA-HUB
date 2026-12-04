"""Models for the public website, demo booking pipeline and the Control
Tower's Website & Marketing module.

Scope:
  * DemoRequest / DemoNote      — public demo pipeline with staff workflow
  * ConsultationRequest          — public consultation pipeline (kept separate
                                   from demos so the two workflows never merge)
  * ContactSection / SectionRevision — CMS content with publish workflow
  * FAQ                          — public FAQ catalogue
  * Testimonial                  — moderated public testimonials
  * MediaItem                    — validated media library for the public site
  * SitePage                     — WordPress-style page editor for the public
                                   site (staged edits, publish/unpublish)
"""

from django.conf import settings as dj_settings
from django.db import models


class DemoRequest(models.Model):
    """A prospect who requested a product demo via the public website."""

    STATUS_CHOICES = [
        ("new", "New"),
        ("contacted", "Contacted"),
        ("scheduled", "Scheduled"),
        ("completed", "Completed"),
        ("follow_up", "Follow-up"),
        ("converted", "Converted"),
        ("closed", "Closed"),
    ]

    AREA_CHOICES = [
        ("curriculum", "Curriculum Intelligence"),
        ("results", "Academic results & report cards"),
        ("finance", "Fees & accounting"),
        ("attendance", "Attendance & staff management"),
        ("analytics", "Analytics & reporting"),
        ("everything", "The full platform"),
    ]

    FORMAT_CHOICES = [
        ("online", "Video call (online)"),
        ("onsite", "On-site visit"),
        ("contact", "Contact me to arrange"),
    ]

    STUDENT_RANGE_CHOICES = [
        ("under-200", "Under 200 students"),
        ("200-500", "200 – 500 students"),
        ("500-1000", "500 – 1,000 students"),
        ("over-1000", "Over 1,000 students"),
    ]

    # ── Visitor-supplied (public form) ───────────────────────────────
    name = models.CharField("Full name", max_length=200)
    email = models.EmailField("Work email")
    phone = models.CharField("Phone number", max_length=40, blank=True)
    organization = models.CharField(
        "School or organization name", max_length=255, blank=True
    )
    role = models.CharField("Professional role", max_length=200, blank=True)
    student_range = models.CharField(
        "Approximate student population", max_length=20,
        choices=STUDENT_RANGE_CHOICES, blank=True,
    )
    interests = models.CharField(
        "Areas of interest (comma-separated codes)", max_length=300, blank=True
    )
    demo_format = models.CharField(
        "Preferred demo format", max_length=20,
        choices=FORMAT_CHOICES, default="contact",
    )
    preferred_date = models.DateField(
        "Preferred date/time (or contact-to-arrange)", null=True, blank=True
    )
    message = models.TextField("Optional message", max_length=2000, blank=True)
    privacy_ack = models.BooleanField(
        "Privacy policy acknowledged", default=False
    )
    marketing_optin = models.BooleanField(
        "Optional marketing consent", default=False
    )

    # ── System bookkeeping (anti-abuse + workflow) ───────────────────
    source = models.CharField(max_length=50, default="website", editable=False)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # ── Staff workflow ───────────────────────────────────────────────
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="new"
    )
    demo_date = models.DateField(null=True, blank=True)
    assigned_to = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="assigned_demo_requests",
    )
    follow_up_date = models.DateField(null=True, blank=True)
    outcome_notes = models.TextField(
        "Demo outcome / follow-up notes", max_length=2000, blank=True
    )
    notes = models.TextField("Internal notes", max_length=5000, blank=True)

    # ── Granted platform access ────────────────────────────────────
    # Set by the Control Tower's "Grant access" action: a School Admin
    # account (with its own demo school + 30-day trial) is provisioned for
    # this prospect. Revoking access deactivates the account but keeps the
    # link for the audit trail.
    access_user = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="granted_demo_requests",
        verbose_name="Provisioned account",
    )
    access_granted_at = models.DateTimeField(null=True, blank=True)
    # Plaintext copy of the temporary password issued at grant time, kept so
    # the Control Tower can re-display the full credentials in the access
    # card (password hashes are one-way). Cleared on revoke; the prospect
    # replaces it at first login via must_change_password.
    access_temp_password = models.CharField(
        "Temporary password", max_length=128, blank=True, default=""
    )

    class Meta:
        ordering = ["-requested_at"]
        permissions = [("manage_demo_leads", "Can manage demo leads")]

    def __str__(self):
        return f"{self.name} — {self.get_status_display()}"

    def interest_labels(self):
        """Human-readable labels for the CSV interest codes."""
        lookup = dict(self.AREA_CHOICES)
        out = []
        for raw in (self.interests or "").split(","):
            code = raw.strip()
            if code:
                out.append(lookup.get(code, code))
        return out


class DemoNote(models.Model):
    """A timestamped internal contact-history entry on a demo request."""

    demo = models.ForeignKey(
        DemoRequest, on_delete=models.CASCADE, related_name="contact_history"
    )
    author = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="demo_notes_written",
    )
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Note on #{self.demo_id} at {self.created_at:%Y-%m-%d %H:%M}"


class ContactSection(models.Model):
    """Retrievable content block served by the CMS (home / tour sections)."""

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("published", "Published"),
        ("archived", "Archived"),
    ]

    title = models.CharField(max_length=255)
    body = models.TextField(max_length=5000)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="draft"
    )
    sort_order = models.IntegerField(default=0)
    updated_by = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="content_sections_edited",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"

    @property
    def is_public(self):
        return self.status == "published"


class SectionRevision(models.Model):
    """A snapshot of a content section, kept for publication history."""

    section = models.ForeignKey(
        ContactSection, on_delete=models.CASCADE, related_name="revisions"
    )
    title = models.CharField(max_length=255)
    body = models.TextField(max_length=5000)
    status = models.CharField(max_length=20)
    saved_by = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="section_revisions_saved",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Revision of {self.section.title} — {self.created_at:%Y-%m-%d %H:%M}"


class FAQ(models.Model):
    """Frequently-asked questions surfaced on the public site."""

    question = models.CharField(max_length=500)
    answer = models.TextField(max_length=3000)
    category = models.CharField(max_length=150, blank=True)
    is_published = models.BooleanField("Visible on public site", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "question"]

    def __str__(self):
        return self.question


class Testimonial(models.Model):
    """Public customer testimonials — always pending until staff approved."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]

    author = models.CharField(max_length=300)
    role = models.CharField(max_length=255, blank=True)
    content = models.TextField(max_length=3000)
    consent = models.BooleanField(
        "Author consented to publication", default=False
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="pending"
    )
    source = models.URLField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="testimonials_reviewed",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.author} ({self.get_status_display()})"


class MediaItem(models.Model):
    """Uploaded media asset for the public site (images / screenshots)."""

    name = models.CharField(max_length=255)
    alt_text = models.CharField("Alternative text", max_length=255, blank=True)
    file = models.FileField(upload_to="website_media/")
    mime_type = models.CharField(max_length=100, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="media_uploads",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.name


class ConsultationRequest(models.Model):
    """A school leader who booked a consultation via the public website.

    Deliberately a separate workflow from ``DemoRequest``: consultations are
    advisory conversations (pricing, migration, set-up), demos are product
    walkthroughs. They keep separate statuses and separate Control Tower
    queues so neither is ever silently converted into the other.
    """

    STATUS_CHOICES = [
        ("new", "New"),
        ("contacted", "Contacted"),
        ("scheduled", "Scheduled"),
        ("completed", "Completed"),
        ("follow_up", "Follow-up"),
        ("closed", "Closed"),
    ]

    TOPIC_CHOICES = [
        ("pricing", "Pricing & school quote"),
        ("curriculum", "Curriculum planning"),
        ("results", "Results & report cards"),
        ("finance", "Fees & finance"),
        ("migration", "Moving from another system"),
        ("onboarding", "Set-up & onboarding"),
        ("other", "Something else"),
    ]

    # Same three formats as demos — online / on-site / contact-to-arrange.
    FORMAT_CHOICES = DemoRequest.FORMAT_CHOICES
    STUDENT_RANGE_CHOICES = DemoRequest.STUDENT_RANGE_CHOICES

    # ── Visitor-supplied (public form) ───────────────────────────────
    name = models.CharField("Full name", max_length=200)
    email = models.EmailField("Work email")
    phone = models.CharField("Phone number", max_length=40, blank=True)
    organization = models.CharField(
        "School or organization name", max_length=255, blank=True
    )
    role = models.CharField("Professional role", max_length=200, blank=True)
    student_range = models.CharField(
        "Approximate student population", max_length=20,
        choices=STUDENT_RANGE_CHOICES, blank=True,
    )
    topic = models.CharField(
        "Consultation topic", max_length=30, choices=TOPIC_CHOICES,
        default="other",
    )
    consult_format = models.CharField(
        "Preferred session format", max_length=20,
        choices=FORMAT_CHOICES, default="contact",
    )
    preferred_date = models.DateField(
        "Preferred date (or contact-to-arrange)", null=True, blank=True
    )
    message = models.TextField(
        "What should we cover?", max_length=2000, blank=True
    )
    privacy_ack = models.BooleanField(
        "Privacy policy acknowledged", default=False
    )
    marketing_optin = models.BooleanField(
        "Optional marketing consent", default=False
    )

    # ── System bookkeeping (anti-abuse + workflow) ───────────────────
    source = models.CharField(max_length=50, default="website", editable=False)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # ── Staff workflow (Control Tower → Website Management) ──────────
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="new"
    )
    scheduled_date = models.DateField(
        "Consultation date", null=True, blank=True
    )
    assigned_to = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="assigned_consultation_requests",
    )
    outcome_notes = models.TextField(
        "Consultation outcome / follow-up notes", max_length=2000, blank=True
    )
    notes = models.TextField("Internal notes", max_length=5000, blank=True)

    class Meta:
        ordering = ["-requested_at"]

    def __str__(self):
        return f"{self.name} — {self.get_status_display()}"


class ContactMessage(models.Model):
    """A general enquiry sent from the public /contact/ page.

    Deliberately separate from ``DemoRequest`` and ``ConsultationRequest``: a
    message may be a support question, a billing query or a partnership note,
    and it carries no booking details to schedule. Nothing here is invented —
    the visitor's own words are stored as written.
    """

    TOPIC_CHOICES = [
        ("sales", "Pricing & school quote"),
        ("support", "Product support"),
        ("training", "Training & onboarding"),
        ("partnership", "Partnerships"),
        ("other", "Something else"),
    ]

    name = models.CharField("Full name", max_length=200)
    email = models.EmailField("Email address")
    phone = models.CharField("Phone number", max_length=40, blank=True)
    organization = models.CharField(
        "School or organization", max_length=255, blank=True
    )
    topic = models.CharField(
        "What is this about?", max_length=30, choices=TOPIC_CHOICES,
        default="other",
    )
    message = models.TextField("Message", max_length=3000)
    privacy_ack = models.BooleanField(
        "Privacy policy acknowledged", default=False
    )

    # Anti-abuse bookkeeping — the same IP cooldown the other public forms use.
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_handled = models.BooleanField("Marked handled", default=False)

    # Staff-only scratchpad: what was said and who replied, recorded before
    # the message is marked handled. Never shown on the public site.
    internal_note = models.TextField(
        "Internal note", blank=True, max_length=1000,
        help_text="What was said and who replied. Staff only.",
    )

    # Convenience aliases — callers (and older code) may use any of these
    # names for the same field.
    @property
    def internal_notes(self):
        return self.internal_note

    @internal_notes.setter
    def internal_notes(self, value):
        self.internal_note = value

    @property
    def notes(self):
        return self.internal_note

    @notes.setter
    def notes(self, value):
        self.internal_note = value

    @property
    def note(self):
        return self.internal_note

    @note.setter
    def note(self, value):
        self.internal_note = value

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if update_fields:
            translated = []
            for field in update_fields:
                if field in {"internal_notes", "notes", "note", "admin_note",
                             "admin_notes", "staff_note"}:
                    translated.append("internal_note")
                else:
                    translated.append(field)
            kwargs["update_fields"] = list(dict.fromkeys(translated))
        super().save(*args, **kwargs)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} — {self.get_topic_display()}"


class SitePage(models.Model):
    """A page of the public marketing website, editable from the Control
    Tower's Content tab like a mini WordPress.

    Edits are staged in ``draft`` and go live only on publish. While a page
    has never been published (or is unpublished) the public templates serve
    their built-in defaults, so visitors always see sensible content.
    Output stays plain text — Django templates escape it on render.
    """

    STATUS_CHOICES = [
        ("draft", "Draft"),        # public site renders built-in defaults
        ("published", "Published"),  # public site renders `content`
    ]

    #: Editable columns offered for every page — deliberately small and
    #: plain-text; the site design handles the presentation.
    FIELDS = ("hero_heading", "hero_text", "seo_title", "seo_description")
    MAX_LEN = {
        "hero_heading": 200,
        "hero_text": 2000,
        "seo_title": 70,
        "seo_description": 200,
    }

    #: Every real page of the public site (key → label → path).
    REGISTRY = [
        ("home", "Home", "/"),
        ("tour", "Product tour", "/tour/"),
        # One entry per module page (/platform/<slug>/). Add the next module by
        # adding its content in website/module_pages.py and a row here.
        ("module_curriculum", "Curriculum Intelligence (module page)",
         "/platform/curriculum/"),
        ("book_demo", "Book a Demo", "/book-demo/"),
        ("book_consultation", "Book a Consultation", "/book-consultation/"),
        ("pricing", "Pricing", "/pricing/"),
        ("contact", "Contact", "/contact/"),
        ("testimonial", "Share a Testimonial", "/testimonial/"),
        ("privacy", "Privacy policy", "/privacy/"),
        ("terms", "Terms of service", "/terms/"),
    ]

    key = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    path = models.CharField(max_length=120)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="draft"
    )
    content = models.JSONField(default=dict, blank=True)  # live values
    draft = models.JSONField(default=dict, blank=True)    # staged edits
    updated_by = models.ForeignKey(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="site_pages_edited",
    )
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"{self.name} ({self.get_status_display()})"

    @classmethod
    def ensure_all(cls):
        """Create any registry pages missing from the table (idempotent)."""
        for key, name, path in cls.REGISTRY:
            cls.objects.get_or_create(
                key=key, defaults={"name": name, "path": path}
            )
        return cls.objects.all()

    @property
    def staged(self):
        """Values a publish would push live (staged draft over live copy)."""
        return {**self.content, **(self.draft or {})}

    @property
    def pending_changes(self):
        """Field names edited since the last publish (empty = up to date)."""
        staged = self.staged
        return [
            f for f in self.FIELDS
            if (staged.get(f) or "") != (self.content.get(f) or "")
        ]
