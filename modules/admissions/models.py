"""Admissions & Enrolment Management Centre.

Additive models only: nothing here replaces ``results.Student``, the fee
engine, the parent/student portal or the existing student registration flow.
An approved application is converted into a normal ``results.Student`` — the
same record every other module already consumes.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone


# ---------------------------------------------------------------------------
# Lifecycle vocabulary
# ---------------------------------------------------------------------------
STATUS_ENQUIRY = "enquiry"
STATUS_DRAFT = "draft"
STATUS_SUBMITTED = "submitted"
STATUS_RECEIVED = "received"
STATUS_UNDER_REVIEW = "under_review"
STATUS_DOCUMENTS_REQUIRED = "documents_required"
STATUS_ASSESSMENT_SCHEDULED = "assessment_scheduled"
STATUS_INTERVIEW_SCHEDULED = "interview_scheduled"
STATUS_WAITLISTED = "waitlisted"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_OFFER_ISSUED = "offer_issued"
STATUS_OFFER_ACCEPTED = "offer_accepted"
STATUS_OFFER_DECLINED = "offer_declined"
STATUS_REGISTRATION_PENDING = "registration_pending"
STATUS_PAYMENT_PENDING = "payment_pending"
STATUS_PAYMENT_VERIFIED = "payment_verified"
STATUS_ENROLLED = "enrolled"
STATUS_WITHDRAWN = "withdrawn"
STATUS_TRANSFERRED = "transferred"
STATUS_COMPLETED = "completed"

APPLICATION_STATUSES = [
    (STATUS_ENQUIRY, "Enquiry"),
    (STATUS_DRAFT, "Draft"),
    (STATUS_SUBMITTED, "Submitted"),
    (STATUS_RECEIVED, "Received"),
    (STATUS_UNDER_REVIEW, "Under review"),
    (STATUS_DOCUMENTS_REQUIRED, "Documents required"),
    (STATUS_ASSESSMENT_SCHEDULED, "Assessment scheduled"),
    (STATUS_INTERVIEW_SCHEDULED, "Interview scheduled"),
    (STATUS_WAITLISTED, "Waitlisted"),
    (STATUS_APPROVED, "Approved"),
    (STATUS_REJECTED, "Rejected"),
    (STATUS_OFFER_ISSUED, "Offer issued"),
    (STATUS_OFFER_ACCEPTED, "Offer accepted"),
    (STATUS_OFFER_DECLINED, "Offer declined"),
    (STATUS_REGISTRATION_PENDING, "Registration pending"),
    (STATUS_PAYMENT_PENDING, "Payment pending"),
    (STATUS_PAYMENT_VERIFIED, "Payment verified"),
    (STATUS_ENROLLED, "Enrolled"),
    (STATUS_WITHDRAWN, "Withdrawn"),
    (STATUS_TRANSFERRED, "Transferred"),
    (STATUS_COMPLETED, "Completed"),
]

STATUS_LABELS = dict(APPLICATION_STATUSES)

#: Statuses that must never be moved on by an automated reconciliation.
LOCKED_STATUSES = {
    STATUS_APPROVED, STATUS_REJECTED, STATUS_OFFER_ISSUED,
    STATUS_OFFER_ACCEPTED, STATUS_OFFER_DECLINED, STATUS_REGISTRATION_PENDING,
    STATUS_PAYMENT_PENDING, STATUS_PAYMENT_VERIFIED, STATUS_ENROLLED,
    STATUS_WITHDRAWN, STATUS_TRANSFERRED, STATUS_COMPLETED,
}

TERMINAL_STATUSES = {
    STATUS_REJECTED, STATUS_OFFER_DECLINED, STATUS_WITHDRAWN,
    STATUS_TRANSFERRED, STATUS_COMPLETED,
}

#: The single authoritative transition map. Every status change in the module
#: goes through :func:`modules.admissions.services.set_status`.
STATUS_TRANSITIONS = {
    STATUS_ENQUIRY: [STATUS_DRAFT, STATUS_SUBMITTED, STATUS_REJECTED, STATUS_WITHDRAWN],
    STATUS_DRAFT: [STATUS_SUBMITTED, STATUS_ENQUIRY, STATUS_WITHDRAWN],
    STATUS_SUBMITTED: [STATUS_RECEIVED, STATUS_UNDER_REVIEW, STATUS_DOCUMENTS_REQUIRED,
                       STATUS_REJECTED, STATUS_WITHDRAWN],
    STATUS_RECEIVED: [STATUS_UNDER_REVIEW, STATUS_DOCUMENTS_REQUIRED,
                      STATUS_REJECTED, STATUS_WITHDRAWN],
    STATUS_UNDER_REVIEW: [STATUS_DOCUMENTS_REQUIRED, STATUS_ASSESSMENT_SCHEDULED,
                          STATUS_INTERVIEW_SCHEDULED, STATUS_WAITLISTED,
                          STATUS_APPROVED, STATUS_REJECTED, STATUS_WITHDRAWN],
    STATUS_DOCUMENTS_REQUIRED: [STATUS_UNDER_REVIEW, STATUS_ASSESSMENT_SCHEDULED,
                                STATUS_INTERVIEW_SCHEDULED, STATUS_REJECTED,
                                STATUS_WITHDRAWN],
    STATUS_ASSESSMENT_SCHEDULED: [STATUS_INTERVIEW_SCHEDULED, STATUS_UNDER_REVIEW,
                                  STATUS_WAITLISTED, STATUS_APPROVED,
                                  STATUS_REJECTED, STATUS_WITHDRAWN],
    STATUS_INTERVIEW_SCHEDULED: [STATUS_UNDER_REVIEW, STATUS_WAITLISTED,
                                 STATUS_APPROVED, STATUS_REJECTED, STATUS_WITHDRAWN],
    STATUS_WAITLISTED: [STATUS_UNDER_REVIEW, STATUS_APPROVED, STATUS_REJECTED,
                        STATUS_WITHDRAWN],
    STATUS_APPROVED: [STATUS_OFFER_ISSUED, STATUS_REGISTRATION_PENDING,
                      STATUS_ENROLLED, STATUS_REJECTED, STATUS_WITHDRAWN],
    STATUS_REJECTED: [STATUS_UNDER_REVIEW],
    STATUS_OFFER_ISSUED: [STATUS_OFFER_ACCEPTED, STATUS_OFFER_DECLINED,
                          STATUS_REGISTRATION_PENDING, STATUS_WITHDRAWN, STATUS_REJECTED],
    STATUS_OFFER_ACCEPTED: [STATUS_REGISTRATION_PENDING, STATUS_PAYMENT_PENDING,
                            STATUS_PAYMENT_VERIFIED, STATUS_ENROLLED,
                            STATUS_WITHDRAWN],
    STATUS_OFFER_DECLINED: [STATUS_UNDER_REVIEW, STATUS_WITHDRAWN],
    STATUS_REGISTRATION_PENDING: [STATUS_PAYMENT_PENDING, STATUS_PAYMENT_VERIFIED,
                                  STATUS_ENROLLED, STATUS_WITHDRAWN],
    STATUS_PAYMENT_PENDING: [STATUS_PAYMENT_VERIFIED, STATUS_ENROLLED, STATUS_WITHDRAWN],
    STATUS_PAYMENT_VERIFIED: [STATUS_ENROLLED, STATUS_WITHDRAWN],
    STATUS_ENROLLED: [STATUS_WITHDRAWN, STATUS_TRANSFERRED, STATUS_COMPLETED],
    STATUS_WITHDRAWN: [STATUS_UNDER_REVIEW, STATUS_ENROLLED],
    STATUS_TRANSFERRED: [],
    STATUS_COMPLETED: [STATUS_ENROLLED],
}

SOURCE_NATIVE = "native"
SOURCE_GOOGLE_FORMS = "google_forms"
SOURCE_IMPORT = "import"
SOURCE_WALK_IN = "walk_in"
#: A learner already in the student register — the Centre mirrors the register.
SOURCE_STUDENT_REGISTER = "student_register"
SOURCE_CHOICES = [
    (SOURCE_NATIVE, "EduData Hub application"),
    (SOURCE_GOOGLE_FORMS, "Google Forms"),
    (SOURCE_IMPORT, "Imported"),
    (SOURCE_WALK_IN, "Walk-in / phone enquiry"),
    (SOURCE_STUDENT_REGISTER, "Student register"),
]

CONNECTION_STATUSES = [
    ("draft", "Draft — setup not finished"),
    ("active", "Active"),
    ("paused", "Paused"),
    ("error", "Error — needs attention"),
    ("disconnected", "Disconnected"),
]


class AdmissionSettings(models.Model):
    """One row per school: landing-page copy and registration policy."""

    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE,
        related_name="admission_settings",
    )
    landing_headline = models.CharField(max_length=180, blank=True)
    landing_intro = models.TextField(blank=True)
    instructions = models.TextField(blank=True)
    privacy_note = models.TextField(blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)

    application_prefix = models.CharField(max_length=12, default="APP")
    offer_validity_days = models.PositiveIntegerField(default=14)
    registration_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"))
    requires_payment_before_enrolment = models.BooleanField(default=False)
    requires_offer_acceptance = models.BooleanField(default=True)
    allow_public_applications = models.BooleanField(default=True)
    notify_email = models.EmailField(blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Admissions settings — {self.school}"


class AdmissionIntake(models.Model):
    """An open admission window (category + year + class + method)."""

    METHOD_NATIVE = "native"
    METHOD_GOOGLE_FORM = "google_form"
    METHOD_BOTH = "both"
    METHOD_CHOICES = [
        (METHOD_NATIVE, "EduData Hub application form"),
        (METHOD_GOOGLE_FORM, "External Google Form"),
        (METHOD_BOTH, "Both (Google Form and native form)"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="admission_intakes",
    )
    name = models.CharField(max_length=120)
    academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_intakes",
    )
    target_class = models.ForeignKey(
        "results.SchoolClass", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_intakes",
    )
    target_stream = models.ForeignKey(
        "results.Stream", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_intakes",
    )
    application_method = models.CharField(
        max_length=20, choices=METHOD_CHOICES, default=METHOD_NATIVE)
    google_form_url = models.URLField(blank=True)
    opens_on = models.DateField(null=True, blank=True)
    closes_on = models.DateField(null=True, blank=True)
    instructions = models.TextField(blank=True)
    registration_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"))
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name", "academic_year"],
                name="unique_admission_intake_per_school",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.school})"

    @property
    def is_open(self):
        today = timezone.localdate()
        if not self.is_active:
            return False
        if self.opens_on and today < self.opens_on:
            return False
        if self.closes_on and today > self.closes_on:
            return False
        return True


class AdmissionFormConnection(models.Model):
    """A school's connected Google Form (never a rebuilt copy of it)."""

    METHOD_APPS_SCRIPT = "apps_script"
    METHOD_SHEETS_API = "sheets_api"
    METHOD_CHOICES = [
        (METHOD_APPS_SCRIPT, "Google Apps Script (recommended)"),
        (METHOD_SHEETS_API, "Google Sheets API (OAuth)"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="admission_form_connections",
    )
    name = models.CharField(max_length=140)
    form_url = models.URLField()
    form_id = models.CharField(max_length=120, blank=True)
    category = models.CharField(max_length=120, blank=True)
    academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_form_connections",
    )
    target_class = models.ForeignKey(
        "results.SchoolClass", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_form_connections",
    )
    target_stream = models.ForeignKey(
        "results.Stream", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_form_connections",
    )
    intake = models.ForeignKey(
        AdmissionIntake, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="connections",
    )
    spreadsheet_id = models.CharField(max_length=200, blank=True)
    spreadsheet_url = models.URLField(blank=True)
    integration_method = models.CharField(
        max_length=20, choices=METHOD_CHOICES, default=METHOD_APPS_SCRIPT)

    status = models.CharField(
        max_length=20, choices=CONNECTION_STATUSES, default="draft",
        db_index=True,
    )
    #: Fernet token — the raw signing secret is never stored in plain text and
    #: is only shown once, when it is created or rotated.
    secret_token = models.TextField(blank=True)
    secret_hint = models.CharField(max_length=24, blank=True)
    last_secret_rotated_at = models.DateTimeField(null=True, blank=True)

    #: Question titles read from the Google Form itself, so the mapping screen
    #: works before the first submission has arrived.
    question_titles = models.JSONField(default=list, blank=True)

    #: Field targets that must be present before a submission is accepted.
    required_fields = models.JSONField(default=list, blank=True)
    auto_create_applications = models.BooleanField(default=True)

    #: Whether the school is accepting applications on this form right now.
    #: Closing keeps the form, the connection and every mapping: new responses
    #: are recorded as ignored instead of becoming applications.
    applications_open = models.BooleanField(default=True)
    applications_window_changed_at = models.DateTimeField(null=True, blank=True)

    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_submission_at = models.DateTimeField(null=True, blank=True)
    last_error_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    test_status = models.CharField(max_length=20, blank=True)
    tested_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_connections_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.name} — {self.school}"

    @property
    def is_active(self):
        return self.status == "active"

    @property
    def is_accepting_applications(self):
        """Open only when the school has not closed it and its intake allows it."""
        if not self.applications_open:
            return False
        if self.intake_id and not self.intake.is_open:
            return False
        return True

    @property
    def applications_window_note(self):
        """Why the window is closed, so staff see the reason on screen."""
        if not self.applications_open:
            return "Applications were closed by the school."
        intake = self.intake
        if intake is None or intake.is_open:
            return ""
        if not intake.is_active:
            return f"Intake “{intake.name}” is switched off."
        today = timezone.localdate()
        if intake.opens_on and today < intake.opens_on:
            return f"Intake “{intake.name}” opens on {intake.opens_on:%d %b %Y}."
        if intake.closes_on and today > intake.closes_on:
            return f"Intake “{intake.name}” closed on {intake.closes_on:%d %b %Y}."
        return ""


class AdmissionFieldMapping(models.Model):
    """One Google Form question -> one EduData Hub application field."""

    connection = models.ForeignKey(
        AdmissionFormConnection, on_delete=models.CASCADE,
        related_name="mappings",
    )
    question_title = models.CharField(max_length=300)
    question_key = models.CharField(max_length=200, blank=True)
    target_field = models.CharField(max_length=40)
    is_required = models.BooleanField(default=False)
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["target_field", "question_title"]
        constraints = [
            models.UniqueConstraint(
                fields=["connection", "question_title"],
                name="unique_admission_mapping_question",
            ),
        ]

    def __str__(self):
        return f"{self.question_title} → {self.target_field}"


class AdmissionApplication(models.Model):
    """The single admissions record for one applicant, whatever the source."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="admission_applications",
    )
    reference = models.CharField(max_length=40, db_index=True)
    intake = models.ForeignKey(
        AdmissionIntake, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="applications",
    )
    academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_applications",
    )
    category = models.CharField(max_length=120, blank=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_NATIVE)
    status = models.CharField(
        max_length=32, choices=APPLICATION_STATUSES, default=STATUS_ENQUIRY,
        db_index=True,
    )

    # Applicant
    full_name = models.CharField(max_length=255)
    gender = models.CharField(max_length=10, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    previous_school = models.CharField(max_length=255, blank=True)
    student_type = models.CharField(max_length=20, blank=True)
    target_class = models.ForeignKey(
        "results.SchoolClass", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_applications",
    )
    target_stream = models.ForeignKey(
        "results.Stream", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_applications",
    )

    # Parent / guardian
    parent_name = models.CharField(max_length=200, blank=True)
    parent_relationship = models.CharField(max_length=60, blank=True)
    parent_email = models.EmailField(blank=True)
    parent_phone = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)

    #: Source identifiers used for duplicate detection and reconciliation.
    external_form_id = models.CharField(max_length=120, blank=True, db_index=True)
    external_response_id = models.CharField(max_length=200, blank=True, db_index=True)

    notes = models.TextField(blank=True)
    #: Restricted information. Never copied into Student profile fields.
    medical_notes = models.TextField(blank=True)
    #: The original submitted answers, kept verbatim for authorised review.
    submitted_answers = models.JSONField(default=dict, blank=True)

    assigned_officer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_applications_assigned",
    )
    decision_reason = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_decisions",
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    # Registration / payment — distinct from tuition and platform billing.
    registration_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"))
    payment_status = models.CharField(
        max_length=20,
        choices=[("not_required", "Not required"), ("pending", "Pending"),
                 ("verified", "Verified"), ("rejected", "Rejected")],
        default="not_required",
    )
    payment_reference = models.CharField(max_length=120, blank=True)
    payment_verified_at = models.DateTimeField(null=True, blank=True)
    payment_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_payments_verified",
    )
    invoice = models.ForeignKey(
        "results.Invoice", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_applications",
    )

    # Enrolment / lifecycle
    student = models.ForeignKey(
        "results.Student", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_applications",
    )
    enrolled_at = models.DateTimeField(null=True, blank=True)
    onboarded_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawal_reason = models.TextField(blank=True)
    transfer_school = models.CharField(max_length=255, blank=True)
    transferred_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    reenrolled_at = models.DateTimeField(null=True, blank=True)

    submitted_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_applications_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "reference"],
                name="unique_admission_reference_per_school",
            ),
        ]
        indexes = [
            models.Index(fields=["school", "status"]),
            models.Index(fields=["school", "source"]),
            # Register <-> Centre lookups: one learner's applications, and
            # the backfill's "which learners have no application yet".
            models.Index(fields=["school", "student"]),
            # Queues and "Latest applications" order by created_at; the
            # index lets the database read the newest rows directly.
            models.Index(fields=["school", "created_at"]),
        ]

    def __str__(self):
        return f"{self.reference} — {self.full_name}"

    @property
    def status_label(self):
        return STATUS_LABELS.get(self.status, self.status.replace("_", " ").title())

    @property
    def is_locked(self):
        return self.status in LOCKED_STATUSES

    @property
    def allowed_statuses(self):
        return STATUS_TRANSITIONS.get(self.status, [])

    @property
    def offer(self):
        return getattr(self, "_offer", None) or AdmissionOffer.objects.filter(
            application=self).first()


class AdmissionApplicationEvent(models.Model):
    """Immutable application history: status changes, decisions and offers."""

    application = models.ForeignKey(
        AdmissionApplication, on_delete=models.CASCADE,
        related_name="events",
    )
    event_type = models.CharField(max_length=40)
    from_status = models.CharField(max_length=32, blank=True)
    to_status = models.CharField(max_length=32, blank=True)
    note = models.TextField(blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True,
    )
    meta = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.event_type} — {self.application.reference}"


class AdmissionDocument(models.Model):
    """A verification document. Files are served only by a checked view."""

    STATUSES = [
        ("pending", "Pending verification"),
        ("verified", "Verified"),
        ("rejected", "Rejected"),
    ]

    application = models.ForeignKey(
        AdmissionApplication, on_delete=models.CASCADE,
        related_name="documents",
    )
    kind = models.CharField(max_length=80, default="Supporting document")
    file = models.FileField(upload_to="admissions/documents/%Y/%m/", blank=True)
    original_name = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=120, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUSES, default="pending")
    notes = models.TextField(blank=True)
    source = models.CharField(max_length=30, default="upload")
    source_file_id = models.CharField(max_length=200, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_documents_verified",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return f"{self.kind} — {self.application.reference}"


class AdmissionAssessment(models.Model):
    KINDS = [("assessment", "Assessment / entrance test"),
             ("interview", "Interview")]
    OUTCOMES = [("pending", "Pending"), ("passed", "Passed"),
                ("failed", "Not passed"), ("hold", "Hold")]

    application = models.ForeignKey(
        AdmissionApplication, on_delete=models.CASCADE,
        related_name="assessments",
    )
    kind = models.CharField(max_length=20, choices=KINDS, default="assessment")
    scheduled_for = models.DateTimeField(null=True, blank=True)
    mode = models.CharField(max_length=20, default="in_person")
    location = models.CharField(max_length=200, blank=True)
    assessor_name = models.CharField(max_length=140, blank=True)
    score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    outcome = models.CharField(max_length=20, choices=OUTCOMES, default="pending")
    notes = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_assessments_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["scheduled_for", "-id"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.application.reference}"


class AdmissionOffer(models.Model):
    STATUSES = [
        ("issued", "Issued"),
        ("accepted", "Accepted"),
        ("declined", "Declined"),
        ("expired", "Expired"),
        ("withdrawn", "Withdrawn"),
    ]

    application = models.OneToOneField(
        AdmissionApplication, on_delete=models.CASCADE,
        related_name="offer_record",
    )
    reference = models.CharField(max_length=40)
    status = models.CharField(max_length=20, choices=STATUSES, default="issued")
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="admission_offers_issued",
    )
    issued_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    conditions = models.TextField(blank=True)
    letter_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-issued_at", "-id"]

    def __str__(self):
        return f"{self.reference} ({self.status})"

    @property
    def is_expired(self):
        return bool(self.expires_at and self.status == "issued"
                    and timezone.now() >= self.expires_at)


class AdmissionSubmission(models.Model):
    """One delivery from Google Forms, with its processing outcome."""

    STATUSES = [
        ("received", "Received"),
        ("processed", "Processed"),
        ("duplicate", "Duplicate — ignored"),
        ("reconciled", "Reconciled with existing application"),
        ("failed", "Failed"),
        ("ignored", "Ignored"),
    ]

    connection = models.ForeignKey(
        AdmissionFormConnection, on_delete=models.CASCADE,
        related_name="submissions",
    )
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="admission_submissions",
    )
    google_response_id = models.CharField(max_length=200, blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUSES, default="received")
    error = models.TextField(blank=True)
    attempts = models.PositiveIntegerField(default=1)
    application = models.ForeignKey(
        AdmissionApplication, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="submissions",
    )
    signature_fingerprint = models.CharField(max_length=32, blank=True)
    source_ip = models.CharField(max_length=64, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["connection", "google_response_id"],
                condition=~models.Q(google_response_id=""),
                name="unique_google_response_per_connection",
            ),
        ]

    def __str__(self):
        return f"{self.connection_id} / {self.google_response_id or self.pk}"


class AdmissionRequirement(models.Model):
    """A configurable requirement applied before an application can proceed."""

    STAGES = [
        ("documents", "Documents"),
        ("assessment", "Assessment / interview"),
        ("registration", "Registration"),
        ("payment", "Payment"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="admission_requirements",
    )
    intake = models.ForeignKey(
        AdmissionIntake, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="requirements",
    )
    key = models.CharField(max_length=60)
    label = models.CharField(max_length=160)
    stage = models.CharField(max_length=20, choices=STAGES, default="documents")
    is_required = models.BooleanField(default=True)
    applies_to_category = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["stage", "label"]

    def __str__(self):
        return f"{self.label} ({self.get_stage_display()})"
