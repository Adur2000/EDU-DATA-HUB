"""Discipline & Behavior module models.

Tenant-specific behavior categories, behavior records with an approval
workflow and audit trail, escalation rules that drive progressive-discipline
automation, intervention plans, and probation records.
"""
from django.conf import settings
from django.db import models


class BehaviorCategory(models.Model):
    """Tenant-specific behavior category, e.g. "Academic Excellence"."""

    TYPE_CHOICES = [("Merit", "Merit"), ("Demerit", "Demerit")]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="behavior_categories"
    )
    name = models.CharField(max_length=100)
    type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    default_points = models.IntegerField(default=1, help_text="e.g. +5 merit, -3 demerit")
    description = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    # Serious categories route records straight to the school admin queue.
    is_serious = models.BooleanField(
        default=False, help_text="Auto-routes records to the School Admin for review."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["type", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name"], name="uniq_behavior_category_per_school"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.type})"


class BehaviorRecord(models.Model):
    """A merit or demerit logged against a student."""

    STATUS_CHOICES = [
        ("Pending", "Pending"),
        ("Approved", "Approved"),
        ("Rejected", "Rejected"),
        ("Under Appeal", "Under Appeal"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="behavior_records"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="behavior_records"
    )
    category = models.ForeignKey(
        BehaviorCategory, on_delete=models.PROTECT, related_name="records"
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name="behavior_records_made",
    )
    points = models.IntegerField(help_text="Positive for merits, negative for demerits")
    description = models.TextField()
    location = models.CharField(max_length=100, blank=True, default="")
    witness = models.CharField(max_length=100, blank=True, default="")
    timestamp = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="Pending")
    attachments = models.FileField(
        upload_to="behavior_evidence/", blank=True, null=True
    )
    parent_acknowledged = models.BooleanField(default=False)
    # Set when the parent appeals; admin resolves by approving/rejecting.
    appeal_note = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["school", "-timestamp"], name="discipline_school_recent_idx"),
            models.Index(fields=["school", "status"], name="discipline_school_status_idx"),
            models.Index(fields=["student", "-timestamp"], name="discipline_student_recent_idx"),
        ]

    def __str__(self):
        return f"{self.category.name}: {self.student.name} ({self.points:+d})"

    @property
    def is_merit(self):
        return self.points >= 0

    def log_audit(self, user, action, details=""):
        BehaviorAuditLog.objects.create(
            school=self.school, record=self, acted_by=user,
            action=action, details=details or "",
        )


class BehaviorAuditLog(models.Model):
    """Every status change / edit on a BehaviorRecord is logged here."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="behavior_audit_logs"
    )
    record = models.ForeignKey(
        BehaviorRecord, on_delete=models.CASCADE, related_name="audit_logs"
    )
    acted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name="behavior_audit_actions",
    )
    action = models.CharField(max_length=100)
    details = models.TextField(blank=True, default="")
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["record", "-timestamp"], name="discipline_audit_record_idx"),
        ]

    def __str__(self):
        return f"{self.action} on {self.record_id} by {self.acted_by}"


class EscalationRule(models.Model):
    """Progressive-discipline trigger for a cumulative demerit total."""

    ACTION_CHOICES = [
        ("Teacher-Parent Meeting", "Teacher-Parent Meeting"),
        ("Counseling Referral", "Counseling Referral"),
        ("Principal Warning Letter", "Principal Warning Letter"),
        ("Suspension Workflow", "Suspension Workflow"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="escalation_rules"
    )
    threshold_points = models.IntegerField(
        help_text="Cumulative (negative) point total that triggers the action"
    )
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    notify_parent = models.BooleanField(default=True)
    notify_counselor = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["threshold_points"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "threshold_points"],
                name="uniq_escalation_threshold_per_school",
            )
        ]

    def __str__(self):
        return f"{self.school.name}: at {self.threshold_points:+d} → {self.action}"


class InterventionPlan(models.Model):
    """Counseling / BIP / mediation / community-service plan."""

    TYPE_CHOICES = [
        ("Counseling", "Counseling"),
        ("Behavior Improvement Plan (BIP)", "Behavior Improvement Plan (BIP)"),
        ("Mediation", "Mediation"),
        ("Community Service", "Community Service"),
    ]
    STATUS_CHOICES = [
        ("Active", "Active"),
        ("Completed", "Completed"),
        ("Cancelled", "Cancelled"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="intervention_plans"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="interventions"
    )
    type = models.CharField(max_length=40, choices=TYPE_CHOICES)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="assigned_interventions",
    )
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    progress_notes = models.TextField(blank=True, default="")
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="Active")
    outcome = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.type}: {self.student.name}"


class ProbationRecord(models.Model):
    """Formal probation placement."""

    STATUS_CHOICES = [
        ("Active", "Active"),
        ("Completed", "Completed"),
        ("Failed", "Failed"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="probation_records"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="probations"
    )
    reason = models.TextField()
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="Active")
    improvement_notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Probation: {self.student.name}"


class EscalationRun(models.Model):
    """One fired escalation (idempotency guard + dashboard surface)."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="escalation_runs"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="escalation_runs"
    )
    rule = models.ForeignKey(
        EscalationRule, on_delete=models.SET_NULL, null=True, related_name="runs"
    )
    threshold_points = models.IntegerField()
    action = models.CharField(max_length=40)
    total_points = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    completed = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.name}: {self.action} @ {self.threshold_points:+d}"
