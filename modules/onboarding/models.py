"""Client Onboarding — digital contract and client activation centre.

Everything here hangs off the existing ``results.School``,
``results.SchoolSubscription`` and ``results.SubscriptionPlan`` records: this
module never creates a parallel school or subscription. An onboarding case is
attached to an existing school when the school already exists, and the existing
subscription is only switched on by the explicit Control Tower activation
action after the contract is executed.
"""
import hashlib
import secrets

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

# ---------------------------------------------------------------------------
# Document catalogue (14 documents required by the onboarding programme)
# ---------------------------------------------------------------------------
DOC_TYPES = [
    ("master_saas", "Master SaaS Subscription & Services Agreement"),
    ("order_form", "School Subscription Order Form"),
    ("dpa", "Data Processing Agreement"),
    ("dpa_schedule", "Data Processing Schedule"),
    ("subprocessor_register", "Subprocessor Register"),
    ("security", "Security & Confidentiality Agreement"),
    ("sla", "Service Level Agreement"),
    ("implementation", "Implementation & Data Migration Form"),
    ("authorised_admin", "Authorised Administrator Form"),
    ("go_live", "Go-Live Acceptance Form"),
    ("change_request", "Change Request Form"),
    ("renewal_cancellation", "Renewal & Cancellation Form"),
    ("data_return", "Data Return & Deletion Certificate"),
    ("signature_record", "Electronic Signature & Contract Execution Record"),
]
DOC_TYPE_KEYS = [key for key, _label in DOC_TYPES]

JURISDICTIONS = [
    ("kenya", "Kenya"),
    ("international", "International (configurable)"),
    ("eu", "European Union / EEA"),
    ("uk", "United Kingdom"),
    ("us", "United States"),
    ("other", "Other jurisdiction (addendum)"),
]

CUSTOMER_TYPES = [
    ("school", "School"),
    ("group", "School group / multi-campus"),
    ("tuition", "Standalone tuition centre"),
    ("institution", "Other educational institution"),
]


class OnboardingStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    INTERNAL_REVIEW = "INTERNAL_REVIEW", "Internal review"
    READY_TO_SEND = "READY_TO_SEND", "Ready to send"
    SENT_TO_CLIENT = "SENT_TO_CLIENT", "Sent to client"
    CLIENT_VIEWED = "CLIENT_VIEWED", "Client viewed"
    AWAITING_CLIENT_SIGNATURE = "AWAITING_CLIENT_SIGNATURE", "Awaiting client signature"
    PARTIALLY_SIGNED = "PARTIALLY_SIGNED", "Partially signed"
    CLIENT_SIGNED = "CLIENT_SIGNED", "Client signed"
    AWAITING_PROVIDER_APPROVAL = "AWAITING_PROVIDER_APPROVAL", "Awaiting provider approval"
    PROVIDER_COUNTERSIGNED = "PROVIDER_COUNTERSIGNED", "Provider countersigned"
    FULLY_EXECUTED = "FULLY_EXECUTED", "Fully executed"
    IMPLEMENTATION_IN_PROGRESS = "IMPLEMENTATION_IN_PROGRESS", "Implementation in progress"
    AWAITING_GO_LIVE_ACCEPTANCE = "AWAITING_GO_LIVE_ACCEPTANCE", "Awaiting go-live acceptance"
    APPROVED = "APPROVED", "Approved"
    ONBOARDED = "ONBOARDED", "Onboarded"
    ACTIVE = "ACTIVE", "Active client"
    REJECTED = "REJECTED", "Rejected"
    NEEDS_CORRECTION = "NEEDS_CORRECTION", "Needs correction"
    EXPIRED = "EXPIRED", "Expired"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"
    CANCELLED = "CANCELLED", "Cancelled"
    TERMINATED = "TERMINATED", "Terminated"


DOC_STATUSES = [
    ("draft", "Draft"),
    ("sent", "Sent to client"),
    ("viewed", "Viewed by client"),
    ("signed_uploaded", "Signed copy uploaded"),
    ("approved", "Approved"),
    ("rejected", "Rejected"),
    ("superseded", "Superseded"),
]

SIGNATURE_METHODS = [
    ("wet", "Wet signature, scanned and returned"),
    ("electronic", "Electronic acceptance (audited)"),
]


class DocumentTemplate(models.Model):
    """A versioned legal template. Published versions are immutable: editing a
    published template creates a new version instead of overwriting it, so an
    agreement already sent to a client can never silently change."""

    key = models.SlugField(max_length=80, db_index=True)
    doc_type = models.CharField(max_length=40, choices=DOC_TYPES, db_index=True)
    title = models.CharField(max_length=255)
    jurisdiction = models.CharField(max_length=30, choices=JURISDICTIONS, default="kenya", db_index=True)
    customer_type = models.CharField(max_length=30, choices=CUSTOMER_TYPES, default="school")
    version = models.PositiveIntegerField(default=1)
    body = models.TextField(help_text="HTML body with {{placeholders}}")
    status = models.CharField(
        max_length=20, default="draft",
        choices=[("draft", "Draft"), ("published", "Published"), ("archived", "Archived")],
        db_index=True,
    )
    effective_date = models.DateField(null=True, blank=True)
    review_date = models.DateField(null=True, blank=True)
    legal_reviewer = models.CharField(max_length=150, blank=True)
    approved_by = models.ForeignKey(
        "results.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_templates_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        "results.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_templates_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["doc_type", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["doc_type", "jurisdiction", "version"],
                name="uniq_onboarding_template_version",
            ),
        ]
        indexes = [models.Index(fields=["doc_type", "jurisdiction", "status"])]

    def __str__(self):
        return f"{self.title} v{self.version} ({self.get_jurisdiction_display()})"

    @property
    def is_published(self):
        return self.status == "published"


class OnboardingTeamMember(models.Model):
    """Extra onboarding authority layered on top of the existing user roles.

    CEO / Super Admin always have full authority; this table grants narrower
    rights (legal, finance, onboarding officer) without widening anyone's
    global Control Tower role.
    """

    ROLES = [
        ("legal", "Legal / Compliance Administrator"),
        ("finance", "Finance Administrator"),
        ("officer", "Client Onboarding Officer"),
    ]
    user = models.OneToOneField("results.User", on_delete=models.CASCADE, related_name="onboarding_team")
    role = models.CharField(max_length=20, choices=ROLES)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user} — {self.get_role_display()}"


def make_reference(prefix="EDH"):
    stamp = timezone.now().strftime("%Y%m")
    return f"{prefix}-{stamp}-{secrets.token_hex(3).upper()}"


def make_document_reference():
    return make_reference("DOC")


class ClientOnboarding(models.Model):
    """One client relationship from application to activation."""

    reference = models.CharField(max_length=40, unique=True, default=make_reference)
    school = models.ForeignKey(
        "results.School", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_cases",
        help_text="Existing tenant this case belongs to (null until matched).",
    )
    legal_name = models.CharField(max_length=255, help_text="Registered school / institution name")
    trading_name = models.CharField(max_length=255, blank=True)
    registration_number = models.CharField(max_length=120, blank=True)
    country = models.CharField(max_length=80, default="Kenya")
    customer_type = models.CharField(max_length=30, choices=CUSTOMER_TYPES, default="school")
    physical_address = models.CharField(max_length=255, blank=True)
    postal_address = models.CharField(max_length=255, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=60, blank=True)
    website = models.URLField(blank=True)
    campuses = models.PositiveIntegerField(default=1)
    representative_name = models.CharField(max_length=150, blank=True)
    representative_title = models.CharField(max_length=120, blank=True)
    representative_email = models.EmailField(blank=True)

    # Commercial terms
    plan = models.ForeignKey(
        "results.SubscriptionPlan", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_cases",
    )
    selected_modules = models.JSONField(default=list, blank=True)
    student_count = models.PositiveIntegerField(default=0)
    teacher_count = models.PositiveIntegerField(default=0)
    admin_count = models.PositiveIntegerField(default=0)
    billing_frequency = models.CharField(max_length=20, default="yearly")
    currency = models.CharField(max_length=8, default="KES")
    subscription_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    implementation_fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    payment_method = models.CharField(max_length=80, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    # Legal configuration (never hard-coded to Kenya for foreign clients)
    governing_law = models.CharField(max_length=120, default="Kenya")
    dispute_resolution_location = models.CharField(max_length=120, default="Nairobi, Kenya")
    data_hosting_location = models.CharField(max_length=120, blank=True)

    status = models.CharField(
        max_length=40, choices=OnboardingStatus.choices,
        default=OnboardingStatus.DRAFT, db_index=True,
    )
    notes = models.TextField(blank=True)
    internal_notes = models.TextField(blank=True, help_text="Never shown to the client.")

    created_by = models.ForeignKey(
        "results.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_cases_created",
    )
    assigned_to = models.ForeignKey(
        "results.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_cases_assigned",
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["country", "status"]),
        ]

    def __str__(self):
        return f"{self.reference} — {self.legal_name}"

    # -- client portal token -------------------------------------------------
    def ensure_token(self, days=30):
        """Create (or rotate) the expiring client-portal link for this case."""
        expires = timezone.now() + timezone.timedelta(days=days)
        token = secrets.token_urlsafe(32)
        OnboardingAccessToken.objects.update_or_create(
            case=self, defaults={"token": token, "expires_at": expires},
        )
        self.token_expires_at = expires
        self.save(update_fields=["token_expires_at"])
        return token

    @property
    def token_valid(self):
        return bool(self.token_expires_at and self.token_expires_at > timezone.now())

    # -- derived figures -----------------------------------------------------
    @property
    def tax_amount(self):
        return (self.subscription_amount or 0) * (self.tax_rate or 0) / 100

    @property
    def total_first_invoice(self):
        return (self.subscription_amount or 0) + (self.implementation_fee or 0) + self.tax_amount

    @property
    def required_docs(self):
        return self.documents.exclude(status="superseded")

    def progress(self):
        docs = list(self.required_docs)
        total = len(docs) or 1
        approved = sum(1 for d in docs if d.status == "approved")
        return int(round(approved / total * 100))

    def set_status(self, new_status, actor=None, note=""):
        from .services import transition
        return transition(self, new_status, actor=actor, note=note)


# The access token lives in its own tiny model so nothing sensitive is exposed
# by listing onboarding cases in a template.
class OnboardingAccessToken(models.Model):
    case = models.OneToOneField(ClientOnboarding, on_delete=models.CASCADE, related_name="portal_token")
    token = models.CharField(max_length=80, unique=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def valid(self):
        return self.expires_at > timezone.now()


class OnboardingDocument(models.Model):
    """A client-specific generated document. Once sent, its rendered body and
    PDF are immutable — regenerating creates a new version."""

    case = models.ForeignKey(ClientOnboarding, on_delete=models.CASCADE, related_name="documents")
    template = models.ForeignKey(
        DocumentTemplate, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="documents",
    )
    doc_type = models.CharField(max_length=40, choices=DOC_TYPES, db_index=True)
    title = models.CharField(max_length=255)
    reference = models.CharField(max_length=60, unique=True, default=make_document_reference)
    version = models.PositiveIntegerField(default=1)
    jurisdiction = models.CharField(max_length=30, choices=JURISDICTIONS, default="kenya")
    body = models.TextField(help_text="Rendered HTML, frozen after sending")
    signed_file = models.FileField(upload_to="onboarding/signed/", null=True, blank=True)
    signed_filename = models.CharField(max_length=255, blank=True)
    content_hash = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=20, choices=DOC_STATUSES, default="draft", db_index=True)
    generated_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    signed_uploaded_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        "results.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_documents_approved",
    )
    rejection_reason = models.TextField(blank=True)
    email_log_id = models.CharField(max_length=40, blank=True)
    generated_by = models.ForeignKey(
        "results.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="onboarding_documents_generated",
    )

    class Meta:
        ordering = ["doc_type", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["case", "doc_type", "version"],
                name="uniq_onboarding_document_version",
            ),
        ]
        indexes = [models.Index(fields=["case", "doc_type"])]

    def __str__(self):
        return f"{self.title} v{self.version} ({self.reference})"

    def compute_hash(self):
        self.content_hash = hashlib.sha256(self.body.encode("utf-8")).hexdigest()
        return self.content_hash

    def save(self, *args, **kwargs):
        if self.pk:
            old = OnboardingDocument.objects.filter(pk=self.pk).values("body", "status").first()
            if old and old["status"] != "draft" and old["body"] != self.body:
                raise ValidationError(
                    "A document that has been sent can never be edited. "
                    "Generate a new version instead."
                )
        super().save(*args, **kwargs)


class DocumentSignature(models.Model):
    """Every signing event (client or provider). Append-only."""

    document = models.ForeignKey(OnboardingDocument, on_delete=models.CASCADE, related_name="signatures")
    signer_type = models.CharField(max_length=20, choices=[("client", "Client"), ("provider", "EduData Hub")])
    name = models.CharField(max_length=150)
    designation = models.CharField(max_length=120, blank=True)
    email = models.EmailField(blank=True)
    method = models.CharField(max_length=20, choices=SIGNATURE_METHODS, default="wet")
    authority_confirmed = models.BooleanField(default=False)
    accepted = models.BooleanField(default=False)
    document_hash = models.CharField(max_length=64, blank=True)
    signed_at = models.DateTimeField(default=timezone.now)
    timezone_name = models.CharField(max_length=64, blank=True)
    evidence = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-signed_at"]

    def save(self, *args, **kwargs):
        if self.pk and DocumentSignature.objects.filter(pk=self.pk).exists():
            raise ValidationError("Signature records are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Signature records cannot be deleted.")


class Subprocessor(models.Model):
    STATUS = [("active", "Active"), ("inactive", "Inactive"), ("under_review", "Under review")]
    name = models.CharField(max_length=150, unique=True)
    service_provided = models.CharField(max_length=200)
    country = models.CharField(max_length=80)
    storage_location = models.CharField(max_length=120, blank=True)
    data_categories = models.CharField(max_length=255, blank=True)
    processing_purpose = models.CharField(max_length=255, blank=True)
    transfer_details = models.CharField(max_length=255, blank=True)
    safeguards = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="active", db_index=True)
    last_reviewed = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(
        "results.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="subprocessors_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class DataProcessingActivity(models.Model):
    """One row of the Data Processing Schedule for a client."""

    case = models.ForeignKey(ClientOnboarding, on_delete=models.CASCADE, related_name="processing_activities")
    category = models.CharField(max_length=150)
    purpose = models.CharField(max_length=255, blank=True)
    data_subjects = models.CharField(max_length=255, blank=True)
    data_categories = models.CharField(max_length=255, blank=True)
    operations = models.CharField(max_length=255, blank=True)
    authorised_roles = models.CharField(max_length=200, blank=True)
    retention_period = models.CharField(max_length=120, blank=True)
    storage_location = models.CharField(max_length=120, blank=True)
    instructions = models.TextField(blank=True)
    safeguards = models.CharField(max_length=255, blank=True)
    is_children_data = models.BooleanField(default=False)

    class Meta:
        ordering = ["category"]

    def __str__(self):
        return f"{self.case.reference} — {self.category}"


class ImplementationProject(models.Model):
    case = models.OneToOneField(ClientOnboarding, on_delete=models.CASCADE, related_name="implementation")
    go_live_target = models.DateField(null=True, blank=True)
    migrated_students = models.PositiveIntegerField(default=0)
    migrated_staff = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def percent(self):
        tasks = list(self.tasks.all())
        if not tasks:
            return 0
        done = sum(1 for t in tasks if t.status == "complete")
        return int(round(done / len(tasks) * 100))


TASK_STATUS = [("pending", "Pending"), ("in_progress", "In progress"), ("complete", "Complete"), ("blocked", "Blocked")]


class ImplementationTask(models.Model):
    project = models.ForeignKey(ImplementationProject, on_delete=models.CASCADE, related_name="tasks")
    key = models.CharField(max_length=60)
    label = models.CharField(max_length=150)
    status = models.CharField(max_length=20, choices=TASK_STATUS, default="pending")
    owner = models.CharField(max_length=120, blank=True)
    due_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    is_client_task = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["project", "key"], name="uniq_implementation_task"),
        ]

    def __str__(self):
        return f"{self.project.case.reference} — {self.label}"


class OnboardingApproval(models.Model):
    case = models.ForeignKey(ClientOnboarding, on_delete=models.CASCADE, related_name="approvals")
    stage = models.CharField(max_length=60)
    decision = models.CharField(max_length=20, choices=[("approved", "Approved"), ("rejected", "Rejected")])
    approver = models.ForeignKey("results.User", null=True, blank=True, on_delete=models.SET_NULL)
    comments = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ContractRenewal(models.Model):
    TYPES = [("renewal", "Renewal"), ("cancellation", "Cancellation")]
    case = models.ForeignKey(ClientOnboarding, on_delete=models.CASCADE, related_name="renewals")
    request_type = models.CharField(max_length=20, choices=TYPES, default="renewal")
    decision = models.CharField(max_length=120, blank=True)
    requested_plan = models.ForeignKey(
        "results.SubscriptionPlan", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    requested_modules = models.JSONField(default=list, blank=True)
    requested_termination_date = models.DateField(null=True, blank=True)
    reason = models.TextField(blank=True)
    outstanding_payments = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    data_export_required = models.BooleanField(default=False)
    status = models.CharField(
        max_length=20, default="submitted",
        choices=[("submitted", "Submitted"), ("approved", "Approved"), ("rejected", "Rejected"), ("completed", "Completed")],
    )
    approved_by = models.ForeignKey("results.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey("results.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ContractChangeRequest(models.Model):
    case = models.ForeignKey(ClientOnboarding, on_delete=models.CASCADE, related_name="change_requests")
    description = models.TextField()
    business_reason = models.TextField(blank=True)
    requested_completion = models.DateField(null=True, blank=True)
    cost_impact = models.CharField(max_length=120, blank=True)
    security_impact = models.CharField(max_length=255, blank=True)
    implementation_impact = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=20, default="submitted",
        choices=[("submitted", "Submitted"), ("approved", "Approved"), ("rejected", "Rejected"), ("delivered", "Delivered")],
    )
    approved_by = models.ForeignKey("results.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey("results.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class DataReturnCertificate(models.Model):
    case = models.ForeignKey(ClientOnboarding, on_delete=models.CASCADE, related_name="data_returns")
    export_requested_at = models.DateField(null=True, blank=True)
    export_completed_at = models.DateField(null=True, blank=True)
    export_format = models.CharField(max_length=80, blank=True)
    categories_exported = models.TextField(blank=True)
    delivery_method = models.CharField(max_length=120, blank=True)
    receipt_confirmed_at = models.DateField(null=True, blank=True)
    deletion_date = models.DateField(null=True, blank=True)
    backup_retention = models.CharField(max_length=255, blank=True)
    legal_exceptions = models.TextField(blank=True)
    status = models.CharField(
        max_length=20, default="in_progress",
        choices=[("in_progress", "In progress"), ("completed", "Completed"), ("certified", "Certified")],
    )
    certified_by = models.ForeignKey("results.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class OnboardingAuditEvent(models.Model):
    """Append-only audit trail for the onboarding module."""

    case = models.ForeignKey(
        ClientOnboarding, null=True, blank=True, on_delete=models.CASCADE,
        related_name="audit_events",
    )
    document = models.ForeignKey(
        OnboardingDocument, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    actor = models.ForeignKey("results.User", null=True, blank=True, on_delete=models.SET_NULL)
    actor_label = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=120)
    previous_status = models.CharField(max_length=60, blank=True)
    new_status = models.CharField(max_length=60, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["case", "-created_at"])]

    def save(self, *args, **kwargs):
        if self.pk and OnboardingAuditEvent.objects.filter(pk=self.pk).exists():
            raise ValidationError("Audit records are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit records cannot be deleted.")


class OnboardingSettings(models.Model):
    """Company-side legal details used to resolve contract placeholders.

    Left blank on purpose: nothing here is invented. The Control Tower must
    enter the real registered company details before publishing contracts that
    use them (the document generator refuses to emit unresolved placeholders).
    """

    singleton_key = models.CharField(max_length=20, default="platform", unique=True)
    legal_name = models.CharField(max_length=255, blank=True)
    registration_number = models.CharField(max_length=120, blank=True)
    registered_address = models.CharField(max_length=255, blank=True)
    country = models.CharField(max_length=80, blank=True)
    support_email = models.EmailField(blank=True)
    support_phone = models.CharField(max_length=60, blank=True)
    default_currency = models.CharField(max_length=8, default="KES")
    default_governing_law = models.CharField(max_length=120, default="Kenya")
    default_dispute_location = models.CharField(max_length=120, default="Nairobi, Kenya")
    data_hosting_location = models.CharField(max_length=120, blank=True)
    sla_uptime_target = models.CharField(max_length=20, default="99.5%")
    sla_support_hours = models.CharField(max_length=120, default="Mon–Fri, 08:00–17:00 EAT")
    sla_response_target = models.CharField(max_length=120, default="4 business hours (Sev 1)")
    sla_resolution_target = models.CharField(max_length=120, default="2 business days (Sev 1)")
    retention_summary = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Onboarding settings"

    def __str__(self):
        return "Onboarding settings"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(singleton_key="platform")
        return obj


class OnboardingEmailTemplate(models.Model):
    """Editable email bodies for the 16 onboarding notifications."""

    key = models.SlugField(max_length=60, unique=True)
    label = models.CharField(max_length=150)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["label"]

    def __str__(self):
        return self.label
