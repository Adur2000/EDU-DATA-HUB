"""Issue reports: a school reports a problem, Control Tower tracks it.

One report is one ``Issue``. Every reply, internal note, status change and
notification is an ``IssueEvent``, so the whole story of a report is kept
in one place and nothing is overwritten.
"""
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

#: First reply target, in hours, by severity.
RESPONSE_HOURS = {"critical": 1, "high": 4, "medium": 24, "low": 48}


def response_target_hours(severity):
    return RESPONSE_HOURS.get(severity, 24)


class Issue(models.Model):
    SEVERITY = [
        ("low", "Low"),
        ("medium", "Medium"),
        ("high", "High"),
        ("critical", "Critical"),
    ]
    STATUS = [
        ("new", "New"),
        ("triaged", "Triaged"),
        ("in_progress", "In progress"),
        ("waiting", "Waiting for school"),
        ("resolved", "Resolved"),
    ]
    OPEN_STATUSES = ("new", "triaged", "in_progress", "waiting")

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="issues")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="issues_reported")
    reference = models.CharField(max_length=20, unique=True, blank=True)
    title = models.CharField(max_length=200)
    trying = models.TextField(help_text="What were you trying to do?")
    happened = models.TextField(help_text="What happened instead?")
    expected = models.TextField(blank=True)
    severity = models.CharField(max_length=10, choices=SEVERITY, default="medium")
    status = models.CharField(max_length=12, choices=STATUS, default="new")
    page_url = models.CharField(max_length=300, blank=True)
    device = models.CharField(max_length=200, blank=True)
    plan = models.CharField(max_length=100, blank=True)
    error_ref = models.CharField(max_length=50, blank=True)
    screenshot = models.FileField(upload_to="issue_shots/%Y/%m/", blank=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="issues_assigned")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    first_response_at = models.DateTimeField(null=True, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["school", "status"]),
            models.Index(fields=["status", "severity"]),
        ]

    def __str__(self):
        return f"{self.reference or self.pk} · {self.title[:50]}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.reference:
            self.reference = f"ISS-{self.pk:04d}"
            super().save(update_fields=["reference"])

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    @property
    def response_target_hours(self):
        return response_target_hours(self.severity)

    @property
    def response_deadline(self):
        return self.created_at + timedelta(hours=self.response_target_hours)

    @property
    def is_past_target(self):
        return (self.is_open and self.first_response_at is None
                and self.response_deadline < timezone.now())

    @property
    def severity_rank(self):
        return {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(
            self.severity, 4)

    @property
    def reporter_name(self):
        return self.reporter.get_full_name().strip() or self.reporter.username

    @property
    def assigned_name(self):
        if not self.assigned_to:
            return ""
        return (self.assigned_to.get_full_name().strip()
                or self.assigned_to.username)


class IssueEvent(models.Model):
    KINDS = [
        ("report", "Reported"),
        ("reply", "Reply to school"),
        ("internal", "Internal note"),
        ("status", "Status change"),
        ("assign", "Assignment"),
        ("notify", "Reporter notified"),
    ]
    issue = models.ForeignKey(
        Issue, on_delete=models.CASCADE, related_name="events")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="issue_events")
    kind = models.CharField(max_length=12, choices=KINDS, default="reply")
    body = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.issue_id} · {self.kind}"

    @property
    def author_name(self):
        if not self.author:
            return "System"
        return self.author.get_full_name().strip() or self.author.username
