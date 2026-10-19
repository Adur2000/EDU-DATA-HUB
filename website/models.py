"""Models for the Control Tower Website & Marketing module.

These are the objects the CMS stores: demo requests, content sections, FAQs,
testimonials and media assets.
"""

from django.db import models


class DemoRequest(models.Model):
    """A prospect who requested a product demo."""

    STATUS_CHOICES = [
        ("new", "New"),
        ("scheduled", "Scheduled"),
        ("converted", "Converted"),
        ("contacted", "Contacted"),
        ("closed", "Closed"),
    ]

    name = models.CharField(max_length=200)
    email = models.EmailField()
    company = models.CharField(max_length=255, blank=True)
    location = models.CharField(max_length=200, blank=True)
    demo_date = models.DateField(null=True, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES,
                              default="new")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-requested_at"]

    def __str__(self):
        return f"{self.name} — {self.get_status_display()}"


class ContactSection(models.Model):
    """Retrievable content block served by the CMS (home / tour sections)."""

    title = models.CharField(max_length=255)
    body = models.TextField()
    published = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return self.title


class FAQ(models.Model):
    """Frequently-asked questions surfaced on the public site."""

    question = models.CharField(max_length=500)
    answer = models.TextField()
    category = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "question"]

    def __str__(self):
        return self.question


class Testimonial(models.Model):
    """Public customer testimonials."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]

    author = models.CharField(max_length=300)
    role = models.CharField(max_length=255, blank=True)
    content = models.TextField()
    status = models.CharField(max_length=20,
                              choices=STATUS_CHOICES, default="pending")
    source = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.author} ({self.get_status_display()})"


class MediaItem(models.Model):
    """Uploaded media asset for the public site."""

    name = models.CharField(max_length=255)
    file = models.FileField(upload_to="website_media/")
    mime_type = models.CharField(max_length=100, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.name
