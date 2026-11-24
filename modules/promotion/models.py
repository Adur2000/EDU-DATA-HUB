"""Student Promotion & Class Transition Management.

Additive only. This app never creates a second student record and never edits
``results.Result`` rows: it moves an existing ``results.Student`` to the next
class and keeps an immutable ledger of every class placement. Historical
results, attendance and fee rows stay attached to the learner and keep the
year/class they were recorded in.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

OUTCOME_PROMOTE = "promote"
OUTCOME_RETAIN = "retain"
OUTCOME_GRADUATE = "graduate"
OUTCOME_EXCEPTIONAL = "exceptional"
OUTCOME_PENDING_REVIEW = "pending_review"

OUTCOME_CHOICES = [
    (OUTCOME_PROMOTE, "Promote to next class"),
    (OUTCOME_RETAIN, "Retain in the same class"),
    (OUTCOME_GRADUATE, "Graduate / complete"),
    (OUTCOME_EXCEPTIONAL, "Exceptional placement"),
    (OUTCOME_PENDING_REVIEW, "Pending review"),
]

BATCH_DRAFT = "draft"
BATCH_PENDING = "pending_approval"
BATCH_APPROVED = "approved"
BATCH_APPLIED = "applied"
BATCH_CANCELLED = "cancelled"

BATCH_STATUS_CHOICES = [
    (BATCH_DRAFT, "Draft"),
    (BATCH_PENDING, "Waiting for approval"),
    (BATCH_APPROVED, "Approved — ready to apply"),
    (BATCH_APPLIED, "Applied"),
    (BATCH_CANCELLED, "Cancelled"),
]

RECORD_STATUS_CHOICES = [
    ("draft", "Draft"),
    ("pending_approval", "Waiting for approval"),
    ("approved", "Approved"),
    ("rejected", "Rejected"),
    ("applied", "Applied"),
    ("cancelled", "Cancelled"),
]

PLACEMENT_SOURCES = [
    ("enrolment", "Enrolment"),
    ("promotion", "Promotion"),
    ("retention", "Retention"),
    ("exceptional", "Exceptional placement"),
    ("manual", "Manual adjustment"),
    ("import", "Imported history"),
]


class PromotionPeriod(models.Model):
    """A school's promotion window and the rules used inside it.

    Every school configures its own window, which academic years it moves
    between and whether an administrator must approve a batch before it can be
    applied. Nothing in this app promotes or retains a learner without the
    batch being explicitly approved and applied.
    """

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="promotion_periods",
    )
    name = models.CharField(max_length=120)
    from_academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_periods_from",
    )
    to_academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_periods_to",
    )
    opens_on = models.DateField(null=True, blank=True)
    closes_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    requires_approval = models.BooleanField(
        default=True,
        help_text="An administrator must approve a batch before it can be applied.",
    )
    allow_retention = models.BooleanField(default=True)
    max_retention_years = models.PositiveSmallIntegerField(
        default=1,
        help_text="A learner already retained this many times goes to pending review.",
    )
    block_on_arrears = models.BooleanField(
        default=False,
        help_text="Flag learners with an outstanding invoice balance in the preview.",
    )
    notes = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_periods_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name"],
                name="unique_promotion_period_per_school",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.school.name})"

    @property
    def window_state(self):
        today = timezone.localdate()
        if not self.is_active:
            return "paused"
        if self.opens_on and today < self.opens_on:
            return "scheduled"
        if self.closes_on and today > self.closes_on:
            return "closed"
        return "open"

    @property
    def is_open(self):
        return self.window_state == "open"

    @property
    def window_label(self):
        return {
            "paused": "Paused",
            "scheduled": "Scheduled",
            "closed": "Closed",
            "open": "Open",
        }[self.window_state]


class PromotionBatch(models.Model):
    """One reviewed set of promotion decisions for a period."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="promotion_batches",
    )
    period = models.ForeignKey(
        PromotionPeriod, on_delete=models.PROTECT,
        related_name="batches",
    )
    reference = models.CharField(max_length=40)
    source_class = models.ForeignKey(
        "results.SchoolClass", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_batches",
    )
    status = models.CharField(
        max_length=20, choices=BATCH_STATUS_CHOICES, default=BATCH_DRAFT,
        db_index=True,
    )
    notes = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_batches_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_batches_submitted",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_batches_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_batches_applied",
    )
    applied_at = models.DateTimeField(null=True, blank=True)
    approval_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "reference"],
                name="unique_promotion_batch_reference_per_school",
            ),
        ]
        indexes = [
            models.Index(fields=["school", "status"]),
        ]

    def __str__(self):
        return f"{self.reference} — {self.period.name}"

    @property
    def total(self):
        return self.records.count()

    @property
    def applied_total(self):
        return self.records.filter(status="applied").count()

    @property
    def can_edit(self):
        return self.status in {BATCH_DRAFT, BATCH_PENDING}

    @property
    def can_apply(self):
        return self.status == BATCH_APPROVED


class PromotionRecord(models.Model):
    """A decision for one learner inside a batch.

    ``balance_snapshot`` records the learner's finance position at decision
    time so the audit trail can explain why an arrears flag was shown without
    ever touching the invoice itself.
    """

    batch = models.ForeignKey(
        PromotionBatch, on_delete=models.CASCADE, related_name="records",
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE,
        related_name="promotion_records",
    )
    from_class = models.ForeignKey(
        "results.SchoolClass", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    from_stream = models.ForeignKey(
        "results.Stream", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    from_academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    to_class = models.ForeignKey(
        "results.SchoolClass", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    to_stream = models.ForeignKey(
        "results.Stream", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    to_academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    outcome = models.CharField(
        max_length=20, choices=OUTCOME_CHOICES, default=OUTCOME_PROMOTE,
        db_index=True,
    )
    status = models.CharField(
        max_length=20, choices=RECORD_STATUS_CHOICES, default="draft",
        db_index=True,
    )
    repeat_count = models.PositiveSmallIntegerField(default=0)
    balance_snapshot = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"),
    )
    requires_placement = models.BooleanField(
        default=False,
        help_text="The next level has several streams and needs a manual choice.",
    )
    note = models.TextField(blank=True)
    decision_note = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_records_decided",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="promotion_records_applied",
    )
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["student__name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "student"],
                name="unique_promotion_record_per_batch",
            ),
        ]

    def __str__(self):
        return f"{self.student} — {self.get_outcome_display()}"

    @property
    def is_actionable(self):
        return self.status in {"draft", "pending_approval", "approved"}


class StudentClassPlacement(models.Model):
    """Immutable-in-spirit history of where a learner sat, and when.

    Existing rows are closed (``is_current=False`` and an ``ended_on`` date),
    never deleted or rewritten, when a learner moves. Results, attendance and
    fees keep pointing at the learner, so their historical year is untouched.
    """

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="class_placements",
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE,
        related_name="class_placements",
    )
    school_class = models.ForeignKey(
        "results.SchoolClass", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="placements",
    )
    stream = models.ForeignKey(
        "results.Stream", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="placements",
    )
    academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="class_placements",
    )
    source = models.CharField(
        max_length=20, choices=PLACEMENT_SOURCES, default="promotion",
    )
    promotion_record = models.ForeignKey(
        PromotionRecord, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="placements",
    )
    started_on = models.DateField(default=timezone.localdate)
    ended_on = models.DateField(null=True, blank=True)
    is_current = models.BooleanField(default=True, db_index=True)
    note = models.CharField(max_length=255, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="class_placements_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-started_on", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["student"],
                condition=models.Q(is_current=True),
                name="unique_current_placement_per_student",
            ),
        ]
        indexes = [
            models.Index(fields=["school", "academic_year"]),
            models.Index(fields=["student", "is_current"]),
        ]

    def __str__(self):
        return f"{self.student} — {self.school_class or 'no class'} ({self.academic_year or '—'})"


class PromotionEvent(models.Model):
    """Batch-level audit trail shown on the dashboard and batch page."""

    batch = models.ForeignKey(
        PromotionBatch, on_delete=models.CASCADE, related_name="events",
    )
    record = models.ForeignKey(
        PromotionRecord, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="events",
    )
    kind = models.CharField(max_length=40)
    note = models.TextField(blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.kind} — {self.batch.reference}"
