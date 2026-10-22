"""Models for the public website, demo booking pipeline and the Control
Tower's Website & Marketing module.

Scope:
  * DemoRequest / DemoNote      — public demo pipeline with staff workflow
  * ContactSection / SectionRevision — CMS content with publish workflow
  * FAQ                          — public FAQ catalogue
  * Testimonial                  — moderated public testimonials
  * MediaItem                    — validated media library for the public site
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
