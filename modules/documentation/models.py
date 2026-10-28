from django.conf import settings
from django.db import models
from django.utils import timezone


class DocumentationArticle(models.Model):
    """A help/documentation article written in Markdown.

    Lifecycle: Control Tower drafts it (auto-seeded from the codebase or
    written by hand), publishes it for schools, archives it when superseded.
    """

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("published", "Published"),
        ("archived", "Archived"),
    ]

    MODULE_CHOICES = [
        ("getting_started", "Getting Started"),
        ("students", "Students & Admissions"),
        ("attendance", "Attendance"),
        ("academics", "Academics (Classes, Exams, Results)"),
        ("grading", "Grading System"),
        ("curriculum", "Curriculum & Planning"),
        ("finance", "Finance & Fees"),
        ("tuition", "Tuition Management"),
        ("payroll", "Payroll & HR"),
        ("communication", "Communication (SMS, Email, Chat)"),
        ("accommodation", "Accommodation"),
        ("discipline", "Discipline & Behavior"),
        ("library", "Library"),
        ("health", "Health & Medical"),
        ("transport", "Transport & Fleet"),
        ("alumni", "Alumni & Fundraising"),
        ("sports", "Sports & Clubs"),
        ("boardroom", "Boardroom & Meetings"),
        ("erp", "ERP & Operations"),
        ("payments", "Online Payments"),
        ("reports", "Reports & Exports"),
        ("settings", "Settings"),
        ("control_tower", "Control Tower (Super Admin)"),
        ("teachers", "Teacher Portal"),
        ("parents", "Parent Portal"),
    ]

    title = models.CharField(max_length=250)
    slug = models.SlugField(max_length=250, unique=True)
    module = models.CharField(max_length=40, choices=MODULE_CHOICES)
    content = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    version = models.PositiveIntegerField(default=1)
    visible_to_schools = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="documentation_articles",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["module", "order", "title"]
        indexes = [
            models.Index(fields=["module", "status"]),
            models.Index(fields=["slug"]),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.status == "published" and self.published_at is None:
            self.published_at = timezone.now()
        super().save(*args, **kwargs)

    @property
    def school_visible(self):
        return self.status == "published" and self.visible_to_schools


class DocumentationVersion(models.Model):
    """Immutable snapshot created every time a published article is edited."""

    article = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name="versions"
    )
    version_number = models.PositiveIntegerField()
    content_snapshot = models.TextField()
    title_snapshot = models.CharField(max_length=250, blank=True)
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="documentation_edits",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version_number"]
        unique_together = ("article", "version_number")

    def __str__(self):
        return f"{self.article.slug} v{self.version_number}"


class DocumentationView(models.Model):
    """Analytics row per article view (school-scoped)."""

    article = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name="views"
    )
    school = models.ForeignKey(
        "results.School", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="documentation_views",
    )
    viewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="documentation_views",
    )
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-viewed_at"]
        indexes = [models.Index(fields=["article", "viewed_at"])]


class DocumentationFeedback(models.Model):
    """'Was this helpful?' votes from school users."""

    article = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name="feedback"
    )
    helpful = models.BooleanField()
    comment = models.TextField(blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="documentation_feedback",
    )
    school = models.ForeignKey(
        "results.School", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="documentation_feedback",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class SchoolBranding(models.Model):
    """Per-school branding with live preview in Settings."""

    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE, related_name="branding"
    )
    logo = models.ImageField(upload_to="branding/logos/", null=True, blank=True)
    favicon = models.ImageField(upload_to="branding/favicons/", null=True, blank=True)
    school_name_display = models.CharField(max_length=255, blank=True)
    primary_color = models.CharField(max_length=9, default="#0f2749")
    secondary_color = models.CharField(max_length=9, default="#2563eb")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="branding_updates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Branding: {self.school.name}"


class SubscriptionRenewalSettings(models.Model):
    """School preferences for subscription renewal (phone + reminders)."""

    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE, related_name="renewal_settings"
    )
    phone_number = models.CharField(max_length=20, blank=True)
    auto_renew_enabled = models.BooleanField(default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="renewal_setting_updates",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Renewal settings: {self.school.name}"


class SubscriptionPayment(models.Model):
    """A platform-subscription payment attempt (renewal via STK push).

    Deliberately separate from student fee PaymentTransaction: fee flows are
    untouched. Provider references (checkout id etc.) let callbacks match the
    confirmation; the school's subscription dates advance only on success.
    """

    STATUS_CHOICES = [
        ("processing", "Processing"),
        ("success", "Success"),
        ("failed", "Failed"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="subscription_payments"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default="KES")
    phone_number = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="processing")
    reference = models.CharField(max_length=40, unique=True)
    provider = models.CharField(max_length=40, default="mpesa_daraja")
    checkout_request_id = models.CharField(max_length=100, blank=True)
    merchant_request_id = models.CharField(max_length=100, blank=True)
    result_description = models.CharField(max_length=255, blank=True)
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="subscription_payments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.school.name} — {self.reference} ({self.status})"
