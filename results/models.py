import secrets as py_secrets

from django.db import models
from django.contrib.auth.models import AbstractUser, Group, Permission
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.timezone import now
from django.conf import settings
from django.utils import timezone
from datetime import date
from django.conf import settings


# =========================================================
# IMPORTS
# =========================================================
from decimal import Decimal
from django.db import models
from django.conf import settings
from django.db.models import Q, Sum
from django.utils import timezone


# =========================================================
# SCHOOL
# =========================================================
class School(models.Model):

    SUBSCRIPTION_PLANS = [
        ("trial", "Free Trial"),
        ("custom", "Custom Access"),
        ("paid", "Paid Plan"),
        ("expired", "Expired"),
    ]

    # Tenant operating mode. Existing schools use the full EdudataHub
    # system; standalone tuition centers get ONLY the Tuition Room.
    # Only the Control Tower may set or change this (school admins and
    # staff can never edit it).
    TENANT_MODES = [
        ("full_school", "Full School (entire EdudataHub system)"),
        ("tuition_only", "Standalone Tuition Center (Tuition Room only)"),
    ]

    tenant_mode = models.CharField(
        max_length=20,
        choices=TENANT_MODES,
        default="full_school",
        db_index=True,
        help_text="Control-Tower-managed. 'tuition_only' tenants see only the Tuition Room.",
    )

    name = models.CharField(max_length=255)

    # Short unique identifier for the school (e.g. "SCH0001").
    # Backfilled for existing rows by a data migration.
    code = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True
    )

    # System-generated sharing key for the school. Shown right below the
    # school code in the School Admin sidebar (click-to-copy together with
    # the code) and required — alongside the code — by the Tuition Room's
    # "Import from School" lookup, so only someone who can already see the
    # school's own admin sidebar can pull its people into the Tuition Room.
    # Generated automatically for every school that is created (see save()).
    import_secret = models.CharField(
        max_length=40,
        unique=True,
        null=True,
        blank=True,
        help_text="System-generated key. Present it with the school code to import records into the Tuition Room.",
    )

    @staticmethod
    def generate_import_secret():
        """24-char unambiguous token (no 0/O/1/I/l)."""
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        return "".join(py_secrets.choice(alphabet) for _ in range(24))

    def save(self, *args, **kwargs):
        # Every school gets a key the moment it exists — new ones on create,
        # legacy ones the first time they are saved after the migration.
        if not self.import_secret:
            self.import_secret = self.generate_import_secret()
        super().save(*args, **kwargs)

    def ensure_import_secret(self):
        """Return the key, minting (and persisting) one if a legacy row has none."""
        if not self.import_secret:
            self.import_secret = self.generate_import_secret()
            # bypass this save() only for columns the caller may not own
            type(self).objects.filter(pk=self.pk).update(import_secret=self.import_secret)
        return self.import_secret

    # School-admin-managed WhatsApp number where portal messages can also
    # land outside the in-app inbox (optional; best-effort forwarding).
    whatsapp_receive_number = models.CharField(
        max_length=40, blank=True,
        help_text="Digits or + format. Portal WhatsApp messages are forwarded here when set.",
    )

    # Denormalized subscription info. SchoolSubscription remains the
    # source of truth; these fields mirror it for quick access and are
    # nullable so existing rows/flows are untouched.
    subscription_plan = models.CharField(
        max_length=20,
        choices=SUBSCRIPTION_PLANS,
        null=True,
        blank=True
    )

    subscription_expiry = models.DateField(
        null=True,
        blank=True
    )

    logo = models.ImageField(
        upload_to="school_logos/",
        null=True,
        blank=True
    )

    address = models.TextField(null=True, blank=True)

    phone = models.CharField(
        max_length=20,
        null=True,
        blank=True
    )

    email = models.EmailField(
        null=True,
        blank=True
    )

    admin = models.ForeignKey(
        "User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="schools"
    )

    # Optional management layer (school group / education organisation).
    # NULL is the default and means a standalone school, which keeps every
    # existing behaviour byte-identical. A school can belong to at most one
    # organisation (a single FK); only an ACTIVE organisation is honoured by
    # the resolver, so suspending the organisation detaches its schools
    # without rewriting a single row.
    organisation = models.ForeignKey(
        "Organisation",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="schools",
        db_index=True,
        help_text="Management organisation this school belongs to (optional).",
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return self.name


# =========================================================
# STUDENT
# =========================================================
class Student(models.Model):

    GENDER_CHOICES = [
        ("Male", "Male"),
        ("Female", "Female"),
    ]

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE
    )

    student_id = models.CharField(
        max_length=30
    )

    name = models.CharField(
        max_length=255
    )

    gender = models.CharField(
        max_length=10,
        choices=GENDER_CHOICES,
        default="Male",
        null=True,
        blank=True
    )

    date_of_birth = models.DateField(
        null=True,
        blank=True
    )

    student_class = models.ForeignKey(
        "SchoolClass",
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    # Additive: student portrait, stored under MEDIA_ROOT/student_photos/.
    photo = models.ImageField(
        upload_to="student_photos/",
        blank=True,
        null=True,
        verbose_name="Student photo",
    )

    # Additive: optional portal login account for the student dashboard
    # (created by results.portal.provision_student_account).
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_profile",
        verbose_name="Portal login user",
    )

    parent_name = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    parent_phone = models.CharField(
        max_length=20,
        null=True,
        blank=True
    )

    # Additive (email channel): parent email addresses, nullable — no
    # existing column or behaviour is touched.
    father_email = models.EmailField(
        null=True,
        blank=True
    )

    mother_email = models.EmailField(
        null=True,
        blank=True
    )

    STUDENT_TYPE_CHOICES = [
        ("Day Scholar", "Day Scholar"),
        ("Boarding", "Boarding"),
        ("Weekly Boarding", "Weekly Boarding"),
    ]

    student_type = models.CharField(
        max_length=20,
        choices=STUDENT_TYPE_CHOICES,
        default="Day Scholar",
        null=True,
        blank=True,
    )

    prefect_of_class = models.BooleanField(
        default=False
    )

    # ── Admissions lifecycle (additive) ──
    # Enrolment, re-enrolment, transfer, graduation and withdrawal in the
    # Admissions Centre write these fields, so the action is visible in the
    # student register itself instead of only on the application record.
    ENROLMENT_STATE_CHOICES = [
        ("active", "Active"),
        ("graduated", "Graduated"),
        ("transferred", "Transferred"),
        ("withdrawn", "Left / withdrawn"),
    ]

    enrolment_state = models.CharField(
        max_length=20,
        choices=ENROLMENT_STATE_CHOICES,
        default="active",
        db_index=True,
    )
    enrolment_state_changed_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    enrolment_state_note = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    date_joined = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        # Student IDs are unique per school, so each school can run its own
        # numbering (e.g. "S001" in school A and "S001" in school B) without
        # collisions — essential for multi-tenant hosting & data privacy.
        constraints = [
            models.UniqueConstraint(
                fields=["school", "student_id"],
                name="unique_student_id_per_school"
            )
        ]
        indexes = [
            # The register's lifecycle filter is always school + state.
            models.Index(fields=["school", "enrolment_state"],
                         name="student_school_state_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.student_id})"

    @property
    def student_type_label(self):
        """Boarder for boarding/weekly boarding, Dayscholar for day scholars."""
        if self.student_type in ("Boarding", "Weekly Boarding"):
            return "Boarder"
        return "Dayscholar"

    @property
    def current_bed_allocation(self):
        """The live boarding bed for this student, if any (accommodation)."""
        return (
            self.bed_allocations.filter(is_active=True)
            .select_related("bed", "bed__room", "bed__room__dormitory")
            .first()
        )

    # =====================================================
    # FINANCIAL TOTALS (AUTO COMPUTED)
    # =====================================================

    @property
    def total_invoiced(self):
        total = self.invoices.aggregate(
            total=Sum("grand_total")
        )["total"]

        return Decimal(total or 0)

    @property
    def total_paid(self):
        total = self.payments.aggregate(
            total=Sum("amount")
        )["total"]

        return Decimal(total or 0)

    @property
    def balance(self):
        return self.total_invoiced - self.total_paid

    @property
    def status(self):
        """
        Improved financial status logic
        """

        if self.total_invoiced == 0:
            return "No Invoice"

        if self.balance <= 0:
            return "Cleared"

        if self.total_paid > 0 and self.balance > 0:
            return "Partial"

        return "Pending"

    # =====================================================
    # HELPER METHODS (VERY IMPORTANT FOR YOUR SYSTEM)
    # =====================================================

    @property
    def is_defaulter(self):
        return self.balance > 0 and self.total_invoiced > 0

    def refresh_financials(self):
        """
        Optional future hook if you later move to cached fields
        """
        return {
            "invoiced": self.total_invoiced,
            "paid": self.total_paid,
            "balance": self.balance,
            "status": self.status
        }

    # =====================================================
    # STRING
    # =====================================================
    def __str__(self):
        return f"{self.name} ({self.student_id})"


# =========================================================
# FEE STRUCTURE
# =========================================================
class FeeStructure(models.Model):

    TERM_CHOICES = [
        ("Term 1", "Term 1"),
        ("Term 2", "Term 2"),
        ("Term 3", "Term 3"),
    ]

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE
    )

    student_class = models.ForeignKey(
        "SchoolClass",
        on_delete=models.CASCADE
    )

    academic_year = models.IntegerField()

    term = models.CharField(
        max_length=20,
        choices=TERM_CHOICES
    )

    is_active = models.BooleanField(
        default=True
    )

    tuition_day_scholar = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    tuition_boarding = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    tuition_weekly_boarding = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    effective_from = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def total_amount(self):

        total = self.items.aggregate(
            total=Sum("amount")
        )["total"]

        return total or Decimal("0.00")

    def tuition_amount(self, boarding_type="day"):
        """Tuition per term for a boarding type: day / boarding / weekly."""
        return {
            "day": self.tuition_day_scholar,
            "boarding": self.tuition_boarding,
            "weekly": self.tuition_weekly_boarding,
        }.get(boarding_type, self.tuition_day_scholar)

    def other_fees_total(self):
        total = self.items.filter(category="other_fee").aggregate(
            total=Sum("amount")
        )["total"]
        return total or Decimal("0.00")

    def other_charges_total(self):
        total = self.items.filter(category="other_charge").aggregate(
            total=Sum("amount")
        )["total"]
        return total or Decimal("0.00")

    def invoice_total(self, boarding_type="day"):
        """What one student pays: tuition + other fees + other charges."""
        return (self.tuition_amount(boarding_type)
                + self.other_fees_total()
                + self.other_charges_total())

    def __str__(self):

        return f"{self.student_class.name} - {self.term}"




from decimal import Decimal
from django.db import models
from django.db.models import Sum

class Invoice(models.Model):

    TERM_CHOICES = [
        ("Term 1", "Term 1"),
        ("Term 2", "Term 2"),
        ("Term 3", "Term 3"),
    ]

    STATUS_CHOICES = [
        ("Pending", "Pending"),
        ("Partially Paid", "Partially Paid"),
        ("Paid", "Paid"),
    ]

    school = models.ForeignKey(School, on_delete=models.CASCADE)

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="invoices"
    )

    # ================= TERM (NEW) =================
    term = models.CharField(
        max_length=10,
        choices=TERM_CHOICES,
        default="Term 1"
    )

    invoice_number = models.CharField(max_length=100, unique=True)

    academic_year = models.IntegerField(null=True, blank=True)
    balance_brought_forward = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    fee_structure = models.ForeignKey(
        "FeeStructure",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="invoices"
    )

    tuition = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    transport = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    other_fees = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    grand_total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    balance = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    due_date = models.DateField(null=True, blank=True)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="Pending"
    )

    notes = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    # =====================================================
    # SAVE OVERRIDE (IMPROVED - TERM SAFE)
    # =====================================================
    def save(self, *args, **kwargs):

        tuition = Decimal(self.tuition or 0)
        transport = Decimal(self.transport or 0)
        other = Decimal(self.other_fees or 0)
        brought_forward = Decimal(self.balance_brought_forward or 0)

        # ================= CALCULATE TOTAL =================
        self.grand_total = tuition + transport + other + brought_forward

        super().save(*args, **kwargs)

        # ================= GET PAYMENTS =================
        payments_total = self.payments.aggregate(
            total=Sum("amount")
        )["total"] or Decimal("0.00")

        self.paid_amount = payments_total
        self.balance = self.grand_total - self.paid_amount

        # ================= STATUS LOGIC =================
        if self.grand_total <= 0:
            self.status = "Pending"

        elif self.balance <= 0:
            self.status = "Paid"
            self.balance = Decimal("0.00")

        elif self.paid_amount > 0:
            self.status = "Partially Paid"

        else:
            self.status = "Pending"

        super().save(update_fields=["paid_amount", "balance", "status"])

    def __str__(self):
        return f"{self.invoice_number} - {self.student.name} - {self.term}"
    
from decimal import Decimal
from django.db import models, transaction
from django.db.models import Sum
from django.conf import settings
from django.utils import timezone


# =========================================================
# PAYMENT / FEES MODEL (UPDATED WITH TERM)
# =========================================================
class Fee(models.Model):

    PAYMENT_METHODS = [
        ("Cash", "Cash"),
        ("M-Pesa", "M-Pesa"),
        ("Bank", "Bank"),
        ("Cheque", "Cheque"),
    ]

    CATEGORY_CHOICES = [
        ("Fee", "Fee"),
        ("Transport", "Transport"),
        ("Lunch", "Lunch"),
        ("Books", "Books"),
        ("Exam", "Exam"),
    ]

    TERM_CHOICES = [
        ("Term 1", "Term 1"),
        ("Term 2", "Term 2"),
        ("Term 3", "Term 3"),
    ]

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    student = models.ForeignKey(
        "Student",
        on_delete=models.CASCADE,
        related_name="payments"
    )

    invoice = models.ForeignKey(
        "Invoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="payments"
    )

    amount = models.DecimalField(max_digits=10, decimal_places=2)

    # =========================
    # NEW FIELD: TERM
    # =========================
    term = models.CharField(
        max_length=10,
        choices=TERM_CHOICES,
        default="Term 1"
    )

    category = models.CharField(
        max_length=50,
        choices=CATEGORY_CHOICES,
        default="Fee"
    )

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHODS,
        default="Cash"
    )

    transaction_code = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    notes = models.TextField(null=True, blank=True)

    date_paid = models.DateTimeField(default=timezone.now)

    created_at = models.DateTimeField(auto_now_add=True)

    # =========================================================
    # SAVE METHOD (SAFE + LEDGER + TERM READY + INVOICE AUTO-LINK)
    # =========================================================
    def save(self, *args, **kwargs):

        is_new = self.pk is None

        # Auto-assign school from student
        if self.student and not self.school:
            self.school = self.student.school

        # Auto-link the matching invoice for this student + term
        # (falling back to the student's latest invoice) so the
        # invoice's paid / balance / status stay in sync.
        if not self.invoice_id and self.student_id:
            invoice_qs = Invoice.objects.filter(
                student_id=self.student_id,
                term=self.term,
            )
            if self.school_id:
                invoice_qs = invoice_qs.filter(school_id=self.school_id)
            linked_invoice = invoice_qs.order_by("-id").first()
            if not linked_invoice:
                linked_invoice = (
                    Invoice.objects.filter(student_id=self.student_id)
                    .order_by("-id")
                    .first()
                )
            if linked_invoice:
                self.invoice_id = linked_invoice.id

        with transaction.atomic():
            super().save(*args, **kwargs)

            # =====================================================
            # SYNC INVOICE - full save recomputes paid_amount,
            # balance and status from all linked Fee payments.
            # =====================================================
            if self.invoice_id:
                linked_invoice = Invoice.objects.filter(
                    id=self.invoice_id
                ).first()
                if linked_invoice:
                    linked_invoice.save()

            # =====================================================
            # LEDGER ENTRY (ONLY ON NEW PAYMENT, LINKS THE INVOICE)
            # =====================================================
            if is_new:

                Ledger.objects.create(
                    school=self.school,
                    student=self.student,
                    invoice=self.invoice,
                    transaction_type="PAYMENT",
                    amount=self.amount,
                    description=f"{self.term} payment received from {self.student.name}",
                    payment_method=self.payment_method
                )

    def __str__(self):
        return f"{self.student.name} - {self.amount} ({self.term})"




# =========================================================
# USER
# =========================================================
class User(AbstractUser):
    ROLES = [
        ("ceo", "CEO"),
        ("super_admin", "Super Admin"),
        ("admin", "School Admin"),
        ("teacher", "Teacher"),
        ("staff", "Staff"),
        ("student", "Student"),
        ("parent", "Parent"),
    ]

    role = models.CharField(max_length=20, choices=ROLES, default="teacher")
    school = models.ForeignKey(School, on_delete=models.SET_NULL, null=True, blank=True)
    last_activity = models.DateTimeField(null=True, blank=True)
    image = models.ImageField(upload_to="profile_pics/", null=True, blank=True)

    # First-login privacy: when True the middleware forces a password
    # change before any other page is reachable. Set at account creation
    # (teachers/staff) and whenever an admin resets the password.
    must_change_password = models.BooleanField(default=False)

    groups = models.ManyToManyField(Group, related_name="results_user_set", blank=True)
    user_permissions = models.ManyToManyField(Permission, related_name="results_user_permissions_set", blank=True)

    def __str__(self):
        return f"{self.username} ({self.role})"


# =========================================================
# SCHOOL ADMIN
# =========================================================
class SchoolAdmin(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    def __str__(self):
        return f"{self.user.username}"





class Teacher(models.Model):

    TEACHER_TYPE = [
        ("school", "School Teacher"),
        ("contract", "Contract Teacher"),
    ]

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    full_name = models.CharField(max_length=200, null=True, blank=True)
    email = models.EmailField(unique=True, null=True, blank=True)

    # TSC (Teachers Service Commission) number for official documents,
    # e.g. the scheme-of-work header box.
    tsc_number = models.CharField(max_length=30, null=True, blank=True)

    # OPTIONAL: link to login user (recommended but not required)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    teacher_type = models.CharField(
        max_length=20,
        choices=TEACHER_TYPE,
        default="school"
    )

    subjects = models.ManyToManyField("Subject", blank=True)

    # Additive: profile photo for the teacher portal (Part 6)
    photo = models.ImageField(
        upload_to="teacher_photos/", null=True, blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    date_left = models.DateField(null=True, blank=True)

    def __str__(self):
        return self.full_name or "Unnamed"


# =========================================================
# SCHOOL CLASS (UPDATED FIX)
# =========================================================
class SchoolClass(models.Model):

    name = models.CharField(max_length=100)

    stream = models.ForeignKey(
        "Stream",
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    # ✅ FIX: added related_name for reverse access
    teacher = models.ForeignKey(
        Teacher,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="classes"
    )

    prefect = models.ForeignKey(
        Student,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="prefect_in_classes"
    )

    # Additive: explicit position in the school's promotion ladder. Set on the
    # Promotion & transition screen; when every class has one, the promotion
    # preview follows this order instead of inferring it from class names.
    # Lets a school model CBC (PP1, PP2, Grade 1…) or 8-4-4 exactly.
    promotion_order = models.PositiveIntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Optional order on the promotion ladder (1, 2, 3…).",
    )

    def __str__(self):
        return f"{self.name} {self.stream or ''}".strip()

# =========================================================
# SUBJECT
# =========================================================
class Subject(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name




class Exam(models.Model):

    name = models.CharField(max_length=100)

    year = models.PositiveIntegerField()

    # ✅ ADD TERM (NEW)
    term = models.ForeignKey(
        "Term",
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE
    )

    max_score = models.PositiveIntegerField(
        default=100,
        help_text="Maximum marks allowed per subject for this exam"
    )

    is_active = models.BooleanField(
        default=True,
        help_text="Only active exams appear in the upload marks dropdown"
    )

    class Meta:
        unique_together = ("name", "year", "school", "term")

    def __str__(self):
        return f"{self.name} - {self.term} ({self.year})"
    
from django.db import models
from django.utils import timezone

# =========================================================
# RESULT MODEL
# =========================================================
class GradingSystem(models.Model):
    """A configurable grading system owned by a school (or global template).

    school=NULL rows are the platform's built-in templates; they are managed
    by the CEO/Super Admin only. School rows are copies the school may edit.
    Historical results keep pointing at the exact system used, so changing
    rules never rewrites issued reports.
    """

    GRADING_TYPES = [
        ("percentage", "Percentage / Letter"),
        ("competency", "Competency-based (CBC)"),
        ("descriptor", "Descriptor-based"),
        ("custom", "Custom"),
    ]
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("active", "Active"),
        ("archived", "Archived"),
    ]

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="grading_systems",
        null=True, blank=True,
        help_text="Empty = global template owned by the platform.",
    )
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    grading_type = models.CharField(max_length=20, choices=GRADING_TYPES, default="percentage")
    max_mark = models.PositiveIntegerField(default=100)
    passing_mark = models.PositiveIntegerField(default=50)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="draft")
    version = models.PositiveIntegerField(default=1)
    based_on = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="derived_systems",
        help_text="Template this system was created from, if any.",
    )
    created_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="grading_systems_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["school", "-updated_at"]
        constraints = [
            # Name is unique per school per VERSION: new versions of the same
            # system intentionally share a name (historical safety), but two
            # unrelated v1 systems may not.
            models.UniqueConstraint(
                fields=["school", "name", "version"],
                name="uniq_grading_system_name_per_school",
            ),
            # Only one ACTIVE system per school (global templates exempt).
            models.UniqueConstraint(
                fields=["school"], condition=Q(status="active"),
                name="uniq_active_grading_system_per_school",
            ),
        ]

    def __str__(self):
        owner = self.school.name if self.school_id else "Template"
        return f"{self.name} ({owner}) v{self.version}"

    @property
    def is_template(self):
        return self.school_id is None

    def rules_ordered(self):
        return self.rules.order_by("-min_mark")


class GradingRule(models.Model):
    """One grade band inside a GradingSystem."""

    grading_system = models.ForeignKey(
        GradingSystem, on_delete=models.CASCADE, related_name="rules"
    )
    min_mark = models.DecimalField(max_digits=6, decimal_places=2)
    max_mark = models.DecimalField(max_digits=6, decimal_places=2)
    grade_code = models.CharField(max_length=20)
    grade_name = models.CharField(max_length=120, blank=True, default="")
    points = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    remark = models.CharField(max_length=200, blank=True, default="")
    is_pass = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)
    color = models.CharField(max_length=9, blank=True, default="",
                             help_text="Optional hex color for charts/badges.")

    class Meta:
        ordering = ["-min_mark"]
        # NOTE: duplicate grade codes are NOT blocked by a DB constraint —
        # drafts must be savable while temporarily invalid (e.g. renaming A→A+
        # before the old A is deleted). Duplicates are rejected by
        # validate_grading_system() and can never be activated.

    def __str__(self):
        return f"{self.grade_code} ({self.min_mark:g}\u2013{self.max_mark:g})"


class Result(models.Model):

    @property
    def grade_code(self):
        """Grade code via the configurable engine (this result's recorded
        system, or the legacy CBC fallback). Safe in templates."""
        from .grading import calculate_grade
        return calculate_grade(self.marks, grading_system=self.grading_system)["grade_code"]


    student = models.ForeignKey(
        "Student",
        on_delete=models.CASCADE
    )

    subject = models.ForeignKey(
        "Subject",
        on_delete=models.CASCADE
    )

    exam = models.ForeignKey(
        "Exam",
        on_delete=models.CASCADE
    )

    # ✅ KEPT as requested
    exam_date = models.DateField(
        null=True,
        blank=True
    )

    marks = models.FloatField()

    submitted_by = models.ForeignKey(
        "User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE
    )

    # Historical grading: the exact system this result was graded with.
    # NULL = legacy result graded with the original built-in CBC rules.
    grading_system = models.ForeignKey(
        "GradingSystem", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="results",
    )

    is_submitted = models.BooleanField(default=True)

    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = ("student", "subject", "exam")

    def __str__(self):
        return f"{self.student.name} - {self.subject.name} - {self.exam.name}"

    # =========================================================
    # HELPER PROPERTIES (FOR ANALYTICS)
    # =========================================================

    @property
    def term(self):
        """Access term through exam"""
        return self.exam.term if self.exam else None

    @property
    def year(self):
        """Access year through exam"""
        return self.exam.year if self.exam else None


class ResultUpload(models.Model):
    """One Excel marks upload, kept for system-administration visibility.

    The marks themselves live in ``Result``. This row is the audit/preview
    record around the import: who uploaded it, the original workbook, the
    exam/class scope, the parsed rows and the issue log. It lets Upload
    Summary show recent imports long after the browser session has ended.
    """

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="result_uploads"
    )
    exam = models.ForeignKey(
        "Exam", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="result_uploads",
    )
    exam_name = models.CharField(max_length=200, blank=True, default="")
    uploaded_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="result_uploads",
    )
    original_filename = models.CharField(max_length=255, blank=True, default="")
    file = models.FileField(
        upload_to="result_uploads/%Y/%m/", null=True, blank=True
    )
    scope_label = models.CharField(max_length=255, blank=True, default="")
    subject_headers = models.JSONField(default=list, blank=True)
    results = models.JSONField(default=list, blank=True)
    error_log = models.JSONField(default=list, blank=True)
    saved_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["school", "-created_at"],
                         name="result_upload_school_ts_idx"),
        ]

    def __str__(self):
        return self.original_filename or f"Marks upload {self.pk}"

    @property
    def student_count(self):
        return len(self.results or [])

    @property
    def issue_count(self):
        return len(self.error_log or [])

    @property
    def uploader_name(self):
        if self.uploaded_by is None:
            return "System"
        return (self.uploaded_by.get_full_name()
                or self.uploaded_by.username or "System")


class AcademicYear(models.Model):
    """
    A school-scoped academic year (e.g. "2026"). New modules should FK
    to this instead of storing loose integer year fields.
    """

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE,
        related_name="academic_years"
    )

    name = models.CharField(max_length=20)  # e.g. "2026"

    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    is_current = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name"],
                name="unique_academic_year_per_school"
            )
        ]
        ordering = ["-name"]

    def __str__(self):
        return f"{self.name} ({self.school.name})"


class Term(models.Model):

    name = models.CharField(
        max_length=20
    )  # e.g. Term 1, Term 2, Term 3

    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="terms"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["school", "academic_year", "name"],
                name="unique_term_per_school_year"
            )
        ]

    def __str__(self):
        return self.name


# =========================================================
# ATTENDANCE
# =========================================================
class Attendance(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE)
    # Not auto_now_add: admins can back-date a register (e.g. mark yesterday);
    # the saving view always passes the date explicitly.
    date = models.DateField()
    status = models.CharField(max_length=10, choices=[("Present", "Present"), ("Absent", "Absent"), ("Late", "Late")])
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        # Analytics + chronic-absenteeism queries are date-window scans
        # (30/90/365 days) grouped by learner — index the window column.
        indexes = [
            models.Index(fields=["date"], name="attendance_date_idx"),
            # The dashboard week grid and per-learner history read one
            # student's dates: the composite covers both columns.
            models.Index(fields=["student", "date"],
                         name="attendance_student_date_idx"),
        ]


class TeacherPermission(models.Model):
    teacher = models.OneToOneField(Teacher, on_delete=models.CASCADE)

    # Core permissions
    can_upload_marks = models.BooleanField(default=False)
    can_view_results = models.BooleanField(default=False)

    # FIX: missing fields causing your error
    can_manage_students = models.BooleanField(default=False)
    can_manage_exams = models.BooleanField(default=False)

    can_manage_fees = models.BooleanField(default=False)
    can_view_analytics = models.BooleanField(default=False)
    can_mark_attendance = models.BooleanField(default=False)
    can_view_fee_records = models.BooleanField(default=False)
    can_view_exam_results = models.BooleanField(default=False)
    can_view_teacher_records = models.BooleanField(default=False)
    can_view_attendance_records = models.BooleanField(default=False)
    can_manage_elections = models.BooleanField(default=False)
    can_upload_summary = models.BooleanField(default=False)
    can_add_fee_payment = models.BooleanField(default=False)
    can_log_attendance = models.BooleanField(default=False)
    can_apply_off_duty = models.BooleanField(default=False)

    can_manage_staff = models.BooleanField(default=False)
    can_manage_teachers = models.BooleanField(default=False)
    can_access_library = models.BooleanField(default=False)
    can_view_timetable = models.BooleanField(default=False)
    can_manage_classes = models.BooleanField(default=False)
    can_manage_subjects = models.BooleanField(default=False)
    can_manage_streams = models.BooleanField(default=False)
    can_view_events = models.BooleanField(default=False)
    can_access_alumni = models.BooleanField(default=False)
    can_export_results = models.BooleanField(default=False)
    can_view_teacher_attendance = models.BooleanField(default=False)
    can_manage_accounts = models.BooleanField(default=False)
    can_upload_documents = models.BooleanField(default=False)
    can_manage_tuition = models.BooleanField(default=False)
    can_manage_assets = models.BooleanField(default=False)
    can_manage_hr = models.BooleanField(default=False)
    can_manage_accounting = models.BooleanField(default=False)
    can_manage_accountant = models.BooleanField(default=False)
    can_access_transport = models.BooleanField(default=False)
    can_access_health = models.BooleanField(default=False)
    can_access_communication = models.BooleanField(default=False)
    can_access_erp = models.BooleanField(default=False)
    can_access_sports = models.BooleanField(default=False)
    can_manage_approvals = models.BooleanField(default=False)
    can_access_curriculum = models.BooleanField(default=False)
    can_manage_curriculum = models.BooleanField(default=False)
    can_access_accommodation = models.BooleanField(default=False)
    can_access_discipline = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.teacher.full_name or self.teacher.id}"

@receiver(post_save, sender=Teacher)
def create_teacher_permission(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    if created:
        TeacherPermission.objects.get_or_create(teacher=instance)


# =========================================================
# AUDIT LOG (MERGED FIXED VERSION)
# =========================================================
class AuditLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    school = models.ForeignKey(School, on_delete=models.CASCADE, null=True)
    # Group dimension for the same trail (NULL for standalone actions).
    organisation = models.ForeignKey(
        "Organisation", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="audit_logs", db_index=True,
    )

    action = models.CharField(max_length=255)
    action_type = models.CharField(max_length=50, null=True, blank=True)
    action_details = models.CharField(max_length=255, null=True, blank=True)
    model_name = models.CharField(max_length=100, null=True, blank=True)
    object_id = models.CharField(max_length=50, null=True, blank=True)

    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)

    ip_address = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    # ── Unified audit (Control Tower) ──
    # Sidebar module bucket, actor role, and resolved url name so the
    # per-school "who did what" drill-down and module usage report can
    # aggregate without string-matching.
    module = models.CharField(max_length=40, blank=True, default="", db_index=True)
    actor_role = models.CharField(max_length=20, blank=True, default="", db_index=True)
    url_name = models.CharField(max_length=100, blank=True, default="")

    #: success | denied | failed — lets Control Tower and directors filter
    #: attempted-but-refused actions, not just completed ones.
    outcome = models.CharField(max_length=10, default="success", db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["school", "-timestamp"],
                         name="auditlog_school_ts_idx"),
            models.Index(fields=["user", "-timestamp"],
                         name="auditlog_user_ts_idx"),
        ]

    def delete(self, *args, **kwargs):
        """Audit records are append-only (spec §8.7).

        No view or template exposes deletion; this makes it impossible for
        accidental ORM code (or a future support tool) to erase the trail.
        Retention must be handled by an explicit, privileged data policy, not
        by row deletion.
        """
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied("Audit records are append-only.")


# =========================================================
# MODULE PERMISSION (FIXED META)
# =========================================================
class ModulePermission(models.Model):
    MODULES = [
        ("summary", "Summary"),
        ("students", "Students"),
        ("trend", "Trends"),
        ("payments", "Payments"),
        ("fee_structure", "Fee Structure"),
        ("fee_statement", "Fee Statement"),
        ("invoices", "Invoices"),
        ("ledger", "Ledger"),
        ("daily", "Daily Collections"),
        ("methods", "Payment Methods"),
        ("exports", "Exports"),
        ("curriculum", "Curriculum Intelligence"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    module = models.CharField(max_length=50, choices=MODULES)

    can_view = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)

    class Meta:
        unique_together = ("user", "module")

# =========================================================
# ELECTION SYSTEM
# =========================================================
class Election(models.Model):

    ELECTION_TYPES = [
        ("student", "Student"),
        ("staff", "Staff"),
    ]

    title = models.CharField(max_length=200)
    election_type = models.CharField(max_length=20, choices=ELECTION_TYPES)

    start_date = models.DateTimeField()
    end_date = models.DateTimeField()

    # Parents may view every student election in their school, but may only
    # cast a ballot for their own child when the school enables this.
    allow_parent_voting = models.BooleanField(
        default=False,
        help_text="Allow parents to vote for their children in this election.",
    )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="elections"
    )

    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)

    def __str__(self):
        return f"{self.title} ({self.election_type})"

    @property
    def status(self):
        """Computed status: upcoming / live / ended (no DB column needed)."""
        now = timezone.now()
        if now < self.start_date:
            return "upcoming"
        if now > self.end_date:
            return "ended"
        return "live"

    @property
    def voter_count(self):
        """Registered voters for this election: students or teachers in the school."""
        if self.election_type == "staff":
            return Teacher.objects.filter(school=self.school).count()
        return Student.objects.filter(school=self.school).count()

    @property
    def votes_cast(self):
        """All ballots cast. A voter may cast one ballot per position."""
        return self.votes.count()

    @property
    def distinct_voters(self):
        """People who have voted at least once, across every position."""
        staff_voters = self.votes.exclude(voter__isnull=True).values(
            "voter_id"
        ).distinct().count()
        student_voters = self.votes.exclude(student__isnull=True).values(
            "student_id"
        ).distinct().count()
        return staff_voters + student_voters

    @property
    def turnout_percent(self):
        voters = self.voter_count
        if voters <= 0:
            return 0
        return round(min(self.distinct_voters / voters * 100, 100.0), 1)


class ElectionClassRepresentative(models.Model):
    """The teacher responsible for running one class's student ballot.

    A school admin assigns exactly one representative per class for each
    student election. That teacher can then open the class register in their
    portal and cast the class's votes on the correct learners' behalf.
    """

    election = models.ForeignKey(
        Election, on_delete=models.CASCADE,
        related_name="class_representatives",
    )
    school_class = models.ForeignKey(
        "SchoolClass", on_delete=models.CASCADE,
        related_name="election_representatives",
    )
    teacher = models.ForeignKey(
        "Teacher", on_delete=models.CASCADE,
        related_name="election_class_assignments",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("election", "school_class")
        ordering = ("school_class__name",)

    def __str__(self):
        return f"{self.school_class} — {self.teacher} ({self.election})"


class Candidate(models.Model):

    SCOPE_SCHOOL = "school"
    SCOPE_CLASS = "class"
    SCOPE_CHOICES = [
        (SCOPE_SCHOOL, "Whole school"),
        (SCOPE_CLASS, "Class only"),
    ]

    election = models.ForeignKey(
        Election,
        on_delete=models.CASCADE,
        related_name="candidates"
    )

    name = models.CharField(max_length=200)

    student = models.ForeignKey(
        Student,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    teacher = models.ForeignKey(
        Teacher,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    # ✅ ADD THIS FIELD (FIX for admin.staff error)
    staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        limit_choices_to={"role": "admin"}  # or "staff" if you add it later
    )

    position = models.CharField(max_length=100, null=True, blank=True)

    # A position is either open to every learner in the school or restricted
    # to the one class selected by the school admin. All candidates sharing a
    # position name must use the same audience.
    scope = models.CharField(
        max_length=10, choices=SCOPE_CHOICES, default=SCOPE_SCHOOL,
    )
    eligible_class = models.ForeignKey(
        "SchoolClass",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="election_candidates",
    )

    manifesto = models.TextField(null=True, blank=True)

    def __str__(self):
        return f"{self.name} - {self.election.title}"

    @property
    def position_label(self):
        label = (self.position or "").strip() or "General"
        if self.scope == self.SCOPE_CLASS and self.eligible_class_id:
            return f"{label} · {self.eligible_class}"
        return label

    @property
    def audience_label(self):
        if self.scope == self.SCOPE_CLASS and self.eligible_class_id:
            return f"Class only · {self.eligible_class}"
        return "Whole school"

    @property
    def photo_url(self):
        """Portrait stored for this candidate's linked person, or "".

        The ballot shows the picture already uploaded for the student,
        teacher or staff member, so a photo updated in the school records
        appears on the ballot without being entered a second time.
        """
        from .avatars import person_photo_url

        for person in (self.student, self.teacher, self.staff):
            url = person_photo_url(person)
            if url:
                return url
        return ""

# =========================================================
# VOTES
# =========================================================
class Vote(models.Model):

    election = models.ForeignKey(
        Election,
        on_delete=models.CASCADE,
        related_name="votes"
    )

    candidate = models.ForeignKey(
        Candidate,
        on_delete=models.CASCADE,
        related_name="votes"
    )

    # Optional because a learner may not have a portal login. Student ballots
    # are anchored on ``student``; staff/parent account ballots use ``voter``.
    voter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="election_votes",
    )

    position = models.CharField(max_length=100, blank=True, default="")
    eligible_class = models.ForeignKey(
        "SchoolClass",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="election_votes",
    )
    student = models.ForeignKey(
        "Student",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="election_votes",
    )
    cast_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="election_votes_cast",
    )

    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # Whole-school positions: one ballot per account and per learner.
            models.UniqueConstraint(
                fields=["election", "position", "voter"],
                condition=Q(voter__isnull=False, eligible_class__isnull=True),
                name="uniq_school_position_voter",
            ),
            models.UniqueConstraint(
                fields=["election", "position", "student"],
                condition=Q(student__isnull=False, eligible_class__isnull=True),
                name="uniq_school_position_student",
            ),
            # Class-only positions: one ballot per class, account and learner.
            models.UniqueConstraint(
                fields=["election", "position", "eligible_class", "voter"],
                condition=Q(voter__isnull=False, eligible_class__isnull=False),
                name="uniq_class_position_voter",
            ),
            models.UniqueConstraint(
                fields=["election", "position", "eligible_class", "student"],
                condition=Q(student__isnull=False, eligible_class__isnull=False),
                name="uniq_class_position_student",
            ),
        ]

    def __str__(self):
        who = self.student or self.voter
        return f"{who} → {self.candidate.name}"
    
class Notification(models.Model):
    actor = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )
    school = models.ForeignKey("School", on_delete=models.CASCADE)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.actor} - {self.message}"
    
from datetime import date


class SubscriptionPlan(models.Model):
    """The CEO's plan catalog. Each plan bundles a price, billing cycle,
    capacity limits and the modules the school may use. Assigning a plan to
    a school creates/updates its SchoolSubscription and enforces the limits
    across the whole system (student/teacher caps, module visibility)."""

    PLAN_TYPES = [
        ("trial", "Free Trial"),
        ("starter", "Starter"),
        ("growth", "Growth"),
        ("enterprise", "Enterprise"),
        ("custom", "Custom"),
    ]
    BILLING_CYCLES = [
        ("monthly", "Monthly"),
        ("quarterly", "Quarterly"),
        ("term", "Per Term"),
        ("yearly", "Yearly"),
    ]
    SUPPORT_LEVELS = [
        ("basic", "Basic Support"),
        ("priority", "Priority Support"),
        ("dedicated", "Dedicated Manager"),
    ]

    AUDIENCES = [
        ("school", "Full school"),
        ("tuition", "Tuition Management only"),
    ]
    TUITION_TIERS = [
        ("basic", "Basic"),
        ("standard", "Standard"),
        ("premium", "Premium"),
    ]

    name = models.CharField(max_length=120)
    plan_type = models.CharField(
        max_length=20, choices=PLAN_TYPES, default="custom", unique=True)
    audience = models.CharField(
        max_length=20, choices=AUDIENCES, default="school", db_index=True,
        help_text="Which product this plan sells: the full school platform or Tuition Management only.")
    tuition_tier = models.CharField(
        max_length=12, choices=TUITION_TIERS, default="standard", blank=True,
        help_text="Package recorded on the Tuition entitlement when a tuition plan is paid.")
    description = models.TextField(blank=True, default="")
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    billing_cycle = models.CharField(
        max_length=20, choices=BILLING_CYCLES, default="term")
    trial_days = models.IntegerField(default=14)
    max_students = models.IntegerField(default=0, help_text="0 = unlimited")
    max_teachers = models.IntegerField(default=0, help_text="0 = unlimited")
    support_level = models.CharField(
        max_length=20, choices=SUPPORT_LEVELS, default="basic")
    pdf_enabled = models.BooleanField(default=True)
    excel_enabled = models.BooleanField(default=True)

    # Enabled module keys (SchoolFeatureAccess field names). Modules not in
    # this list are switched off for schools on this plan.
    modules = models.JSONField(default=list)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    @property
    def students_display(self):
        return "Unlimited" if not self.max_students else f"{self.max_students:,}"

    @property
    def teachers_display(self):
        return "Unlimited" if not self.max_teachers else f"{self.max_teachers:,}"


class SchoolSubscription(models.Model):
    PLAN_TYPES = [
        ("trial", "Free Trial"),
        ("custom", "Custom Access"),
        ("paid", "Paid Plan"),
        ("expired", "Expired"),
    ]

    school = models.OneToOneField("School", on_delete=models.CASCADE)
    plan = models.ForeignKey(
        "SubscriptionPlan", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="schools")
    plan_type = models.CharField(max_length=20, choices=PLAN_TYPES, default="trial")
    start_date = models.DateField(default=date.today)
    end_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_valid(self):
        if not self.is_active:
            return False
        if not self.end_date:
            return False
        return self.end_date >= date.today()

    # ✅ ADD THIS (fix for your dashboard error)
    def days_left(self):
        if not self.end_date:
            return 0

        remaining = (self.end_date - date.today()).days
        return max(remaining, 0)

class UserProfile(models.Model):
    ROLE_CHOICES = [
        ("ceo", "CEO"),
        ("admin", "School Admin"),
        ("teacher", "Teacher"),
        ("student", "Student"),
    ]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    school = models.ForeignKey("School", on_delete=models.CASCADE, null=True, blank=True)
    image = models.ImageField(upload_to="profile_images/", null=True, blank=True)

    def __str__(self):
        return f"{self.user.get_full_name()} ({self.role})"
    
class ResultApproval(models.Model):

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("checked", "Checked by Class Teacher"),
        ("approved", "Approved by Admin"),
        ("rejected", "Rejected"),
    ]

    result = models.ForeignKey(
        "Result",
        on_delete=models.CASCADE,
        related_name="approvals"
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending"
    )

    submitted_by = models.ForeignKey(
        "User",
        on_delete=models.PROTECT,
        related_name="result_submissions"
    )

    checked_by = models.ForeignKey(
        "User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checked_result_approvals"
    )

    approved_by = models.ForeignKey(
        "User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_result_approvals"
    )

    remarks = models.TextField(null=True, blank=True)

    approved_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.result} - {self.status}"
    

class SchoolFeatureAccess(models.Model):
    """CEO-controlled visibility matrix: which modules each school's users can
    see and use. Every toggle defaults to True so existing schools keep full
    access until the CEO explicitly switches a module off."""

    school = models.OneToOneField(School, on_delete=models.CASCADE)

    students = models.BooleanField(default=True)
    teachers = models.BooleanField(default=True)
    attendance = models.BooleanField(default=True)
    exams = models.BooleanField(default=True)
    finance = models.BooleanField(default=False)

    # -- Extended module matrix (what the school sees / does) --
    results = models.BooleanField(default=True)
    classes = models.BooleanField(default=True)
    timetable = models.BooleanField(default=True)
    library = models.BooleanField(default=True)
    events = models.BooleanField(default=True)
    alumni = models.BooleanField(default=True)
    export_results = models.BooleanField(default=True)
    teacher_attendance = models.BooleanField(default=True)
    accounts = models.BooleanField(default=True)
    documents = models.BooleanField(default=True)
    tuition = models.BooleanField(default=True)
    assets = models.BooleanField(default=True)
    hr = models.BooleanField(default=True)
    fees = models.BooleanField(default=True)
    accounting = models.BooleanField(default=True)
    transport = models.BooleanField(default=True)
    health = models.BooleanField(default=True)
    communication = models.BooleanField(default=True)
    erp = models.BooleanField(default=True)
    sports = models.BooleanField(default=True)
    analytics = models.BooleanField(default=True)

    # -- Analytics dashboard personalisation ("Modify Analytics" tab) --
    # Section keys the school has removed, column indexes hidden per section
    # (``{"class_league": [2, 3]}``) and the statistical add-on modules the
    # school has switched on. Empty means "show the full default board".
    analytics_hidden_sections = models.JSONField(default=list, blank=True)
    analytics_hidden_columns = models.JSONField(default=dict, blank=True)
    analytics_extra_modules = models.JSONField(default=list, blank=True)

    staff = models.BooleanField(default=True)
    elections = models.BooleanField(default=True)
    approvals = models.BooleanField(default=True)
    curriculum = models.BooleanField(default=True)
    accommodation = models.BooleanField(default=True)
    discipline = models.BooleanField(default=True)

    class Meta:
        verbose_name = "School Feature Access"
        verbose_name_plural = "School Feature Access"

    def __str__(self):
        return f"Features for {self.school.name}"

    def has_full_module_access(self):
        """True when Control Tower has left every module switched on."""
        return all(
            getattr(self, field.name)
            for field in self._meta.fields
            if isinstance(field, models.BooleanField)
        )

    def enabled_modules(self):
        """Names of the modules currently switched on for this school."""
        names = {
            "students": "Students", "teachers": "Teachers",
            "attendance": "Attendance", "exams": "Exams",
            "finance": "Finance", "results": "Results",
            "classes": "Classes", "timetable": "Timetable",
            "library": "Library", "events": "Events",
            "alumni": "Alumni", "export_results": "Export Results",
            "teacher_attendance": "Teacher Attendance",
            "accounts": "Accounts", "documents": "Documents",
            "tuition": "Tuition", "assets": "Assets", "hr": "HR & Payroll",
            "fees": "Fees", "accounting": "Accounting",
            "transport": "Transport", "health": "Health",
            "communication": "Communication", "erp": "ERP",
            "sports": "Sports", "analytics": "Analytics",
            "staff": "Staff", "elections": "Elections",
            "approvals": "Approvals",
        }
        return [names[f] for f, on in
                ((f, getattr(self, f)) for f in names) if on]


class AnalyticsView(models.Model):
    """A saved Analytics board configuration ("Modify Analytics" tab).

    ``owner`` is the staff member who saved the view; ``is_shared`` makes it
    visible to everyone at the school with results access. The school-wide
    default board keeps living on ``SchoolFeatureAccess`` so existing data and
    the permission model stay untouched. ``config`` mirrors those fields:
    ``{"hidden_sections": [...], "hidden_columns": {...},
    "extra_modules": [...]}``.
    """

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="analytics_views")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True,
        blank=True, related_name="analytics_views")
    name = models.CharField(max_length=80)
    config = models.JSONField(default=dict, blank=True)
    is_shared = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "name"]
        indexes = [
            models.Index(fields=["school", "owner"]),
            models.Index(fields=["school", "is_shared"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.school.name})"


class StudentIdFormat(models.Model):
    """How one school builds its student (admission) numbers.

    Different schools number their learners differently, so the pattern lives
    here — one row per school — instead of being hard-coded. ``config`` holds
    the ordered blocks (text, school code, year, level code, running number,
    random characters, check digit) plus the numbering rules:

    ``{"preset": "prefix_year_number",
       "blocks": [{"type": "text", "value": "SA"},
                  {"type": "text", "value": "/"},
                  {"type": "year", "format": "YYYY"},
                  {"type": "text", "value": "/"},
                  {"type": "number", "digits": 4}],
       "start_number": 1, "restart": "year", "letter_case": "upper",
       "check_digit": False, "allow_manual": True}``

    ``next_number`` is the running counter and ``counter_year`` records which
    year it belongs to, so "restart every year" can be honoured. Both are
    bumped under a row lock, which keeps two simultaneous admissions from ever
    taking the same number. Editing the format only affects *new* admissions:
    students already in the register keep the IDs they were given.
    """

    RESTART_CHOICES = [
        ("year", "Every year"),
        ("never", "Never"),
    ]
    CASE_CHOICES = [
        ("upper", "UPPERCASE"),
        ("lower", "lowercase"),
        ("as_typed", "As typed"),
    ]

    school = models.OneToOneField(
        School, on_delete=models.CASCADE, related_name="student_id_format")
    config = models.JSONField(default=dict, blank=True)
    next_number = models.PositiveIntegerField(default=1)
    counter_year = models.PositiveIntegerField(null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Student ID format"
        verbose_name_plural = "Student ID formats"

    def __str__(self):
        return f"Student ID format — {self.school.name}"


class FeeItem(models.Model):
    fee_structure = models.ForeignKey(
        "FeeStructure",
        related_name="items",   # OK now
        on_delete=models.CASCADE
    )

    item_name = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    compulsory = models.BooleanField(default=True)
    category = models.CharField(
        max_length=20,
        choices=[("other_fee", "Other Fee"), ("other_charge", "Other Charge")],
        default="other_fee",
    )
    remarks = models.CharField(max_length=200, blank=True, default="")

    def __str__(self):
        return self.item_name
    
    
# =========================================================
# STAFF
# =========================================================
class Staff(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    role = models.CharField(max_length=100)

    def __str__(self):
        return self.user.get_full_name()


# =========================================================
# TEACHER ATTENDANCE
# =========================================================
class TeacherAttendance(models.Model):
    teacher = models.ForeignKey(User, on_delete=models.CASCADE)
    date = models.DateField(auto_now_add=True)
    login_time = models.DateTimeField(null=True, blank=True)
    logout_time = models.DateTimeField(null=True, blank=True)

    status = models.CharField(
        max_length=10,
        choices=[("Present","Present"),("Absent","Absent"),("OffDuty","OffDuty")]
    )

    reason = models.TextField(blank=True)

    def __str__(self):
        return f"{self.teacher.username} - {self.date}"


# =========================================================
# LEARNING MATERIALS
# =========================================================
class LearningMaterial(models.Model):
    MATERIAL_TYPES = [
        ("scheme", "Scheme of Work"),
        ("lesson", "Lesson Plan"),
        ("memo", "Memo"),
    ]

    title = models.CharField(max_length=255)
    material_type = models.CharField(max_length=20, choices=MATERIAL_TYPES)
    file = models.FileField(upload_to="learning_materials/")

    school = models.ForeignKey(School, on_delete=models.CASCADE)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


# =========================================================
# ROLE SYSTEM (MISSING BEFORE)
# =========================================================
class Role(models.Model):
    name = models.CharField(max_length=50)

    def __str__(self):
        return self.name


class RolePermission(models.Model):
    role = models.ForeignKey(Role, on_delete=models.CASCADE)
    module = models.CharField(max_length=50)

    can_view = models.BooleanField(default=True)
    can_edit = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.role.name} - {self.module}"


from decimal import Decimal
from django.db import models
from django.utils import timezone


# =========================================================
# LEDGER (FINANCE CORE - FINAL CLEAN VERSION)
# =========================================================
class Ledger(models.Model):

    TRANSACTION_TYPES = [
        ("INVOICE", "Invoice"),
        ("PAYMENT", "Payment"),
    ]

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE
    )

    student = models.ForeignKey(
        "Student",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ledger_entries"
    )

    invoice = models.ForeignKey(
        "Invoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ledger_entries"
    )

    transaction_type = models.CharField(
        max_length=20,
        choices=TRANSACTION_TYPES
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    description = models.TextField()

    payment_method = models.CharField(
        max_length=20,
        null=True,
        blank=True
    )

    reference_number = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        unique=True
    )

    date = models.DateTimeField(auto_now_add=True)

    created_at = models.DateTimeField(default=timezone.now)

    # =====================================================
    # SAFE SAVE
    # =====================================================
    def save(self, *args, **kwargs):

        self.amount = self.amount or Decimal("0.00")

        if not self.description:
            self.description = f"{self.transaction_type} entry"

        super().save(*args, **kwargs)

    # =====================================================
    # STRING
    # =====================================================
    def __str__(self):

        student_name = self.student.name if self.student else "Unknown Student"

        return f"{self.transaction_type} | {student_name} | {self.amount}"


# =========================================================
# REVENUE TRACKING (SAAS)
# =========================================================
class Revenue(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    source = models.CharField(max_length=100, default="subscription")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.school.name} - {self.amount}"


# =========================================================
# SYSTEM EVENTS (AUDIT EXTENSION)
# =========================================================
class SystemEvent(models.Model):
    EVENT_TYPES = (
        ("login", "Login"),
        ("logout", "Logout"),
        ("update", "Update"),
        ("delete", "Delete"),
        ("suspend", "Suspend"),
    )

    school = models.ForeignKey(School, on_delete=models.CASCADE, null=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)

    event_type = models.CharField(max_length=20, choices=EVENT_TYPES)
    message = models.TextField()

    model_name = models.CharField(max_length=100, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.event_type}"


# =========================================================
# ACTIVE SESSION TRACKING
# =========================================================
class ActiveSession(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    session_key = models.CharField(max_length=255)
    last_activity = models.DateTimeField(auto_now=True)
    is_online = models.BooleanField(default=True)
    # Last resolved sidebar area and page, so Control Tower can show what a
    # signed-in person is actually using rather than only a login timestamp.
    module = models.CharField(max_length=40, blank=True, default="")
    path = models.CharField(max_length=255, blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)


# =========================================================
# SAFE ACCESS CONTROL FUNCTION (IMPORTANT FIX)
# =========================================================
def check_school_access(user):
    if user.is_superuser:
        return True

    if not hasattr(user, "school") or user.school is None:
        return False

    sub = SchoolSubscription.objects.filter(school=user.school).first()

    if not sub:
        return False

    return sub.is_valid()

class Message(models.Model):
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sent_messages"
    )

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_messages"
    )

    subject = models.CharField(max_length=255, null=True, blank=True)
    body = models.TextField()

    # =========================
    # ADD THESE (IMPORTANT FIX)
    # =========================
    is_read = models.BooleanField(default=False)
    is_draft = models.BooleanField(default=False)
    is_important = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.sender} → {self.recipient}"

        
# =========================================================
# SCHOOL CONTROL (FIX: ImportError SchoolControl)
# =========================================================
class SchoolControl(models.Model):
    school = models.OneToOneField(School, on_delete=models.CASCADE)

    can_add_students = models.BooleanField(default=True)
    can_add_teachers = models.BooleanField(default=True)
    can_add_results = models.BooleanField(default=True)
    can_view_finance = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    is_suspended = models.BooleanField(
        default=False,
        help_text="CEO suspension: when True the whole school loses sidebar "
                  "access until lifted.",
    )

    def __str__(self):
        return f"{self.school.name} Control"


# =========================================================
# SCHOOL EVENT (FIX: ImportError SchoolEvent)
# =========================================================
class SchoolEvent(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    event_date = models.DateTimeField()

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    event_date = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.title
    


class Stream(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=50)

    def __str__(self):
        return self.name


from django.core.exceptions import ValidationError


class TimeSlot(models.Model):
    school = models.ForeignKey("School", on_delete=models.CASCADE)

    # e.g Monday, Tuesday...
    day = models.CharField(
        max_length=20,
        choices=[
            ("Monday", "Monday"),
            ("Tuesday", "Tuesday"),
            ("Wednesday", "Wednesday"),
            ("Thursday", "Thursday"),
            ("Friday", "Friday"),
        ]
    )

    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ["day", "start_time"]
        unique_together = ("school", "day", "start_time", "end_time")

    def clean(self):
        # prevent invalid time logic
        if self.end_time <= self.start_time:
            raise ValidationError("End time must be after start time.")

    def __str__(self):
        return f"{self.day} {self.start_time.strftime('%H:%M')} - {self.end_time.strftime('%H:%M')}"


class TimetableBreak(models.Model):
    """A school-wide break that repeats on every weekday timetable row.

    Breaks are deliberately not ``TimeSlot`` rows: a slot belongs to one day
    and can be booked for a lesson. These rows only describe the recurring
    daily rhythm (tea, large, games and the optional remedial break).
    """

    BREAK_TYPES = [
        ("tea", "Tea Break"),
        ("large", "Large Break"),
        ("games", "Games Break"),
        ("remedial", "Remedial"),
    ]

    school = models.ForeignKey("School", on_delete=models.CASCADE)
    kind = models.CharField(max_length=20, choices=BREAK_TYPES)
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["start_time", "kind"]
        unique_together = ("school", "kind")

    def clean(self):
        if self.end_time <= self.start_time:
            raise ValidationError("Break end time must be after its start time.")

    def __str__(self):
        return f"{self.get_kind_display()} {self.start_time:%H:%M}-{self.end_time:%H:%M}"


from django.db import models
from django.core.exceptions import ValidationError


class Timetable(models.Model):
    school = models.ForeignKey("School", on_delete=models.CASCADE)

    class_obj = models.ForeignKey("SchoolClass", on_delete=models.CASCADE)
    stream = models.ForeignKey("Stream", on_delete=models.CASCADE)

    subject = models.ForeignKey("Subject", on_delete=models.CASCADE)
    teacher = models.ForeignKey("Teacher", on_delete=models.CASCADE)

    timeslot = models.ForeignKey("TimeSlot", on_delete=models.CASCADE)

    room = models.CharField(max_length=50, blank=True, null=True)

    class Meta:
        unique_together = ("class_obj", "stream", "timeslot")

    def clean(self):

        # 🔥 SAFE GUARDS (NO RELATION ACCESS)
        if not getattr(self, "school_id", None):
            return

        if not getattr(self, "teacher_id", None):
            return

        if not getattr(self, "timeslot_id", None):
            return

        # ----------------------------
        # TEACHER CONFLICT CHECK
        # ----------------------------
        teacher_conflict = Timetable.objects.filter(
            teacher_id=self.teacher_id,
            timeslot_id=self.timeslot_id,
            school_id=self.school_id
        )

        if self.pk:
            teacher_conflict = teacher_conflict.exclude(pk=self.pk)

        if teacher_conflict.exists():
            raise ValidationError(
                "❌ Teacher already has a class at this time."
            )

        # ----------------------------
        # CLASS CONFLICT CHECK
        # ----------------------------
        class_conflict = Timetable.objects.filter(
            class_obj_id=self.class_obj_id,
            stream_id=self.stream_id,
            timeslot_id=self.timeslot_id,
            school_id=self.school_id
        )

        if self.pk:
            class_conflict = class_conflict.exclude(pk=self.pk)

        if class_conflict.exists():
            raise ValidationError(
                "❌ This class already has a lesson at this time."
            )

    def save(self, *args, **kwargs):
        # ensure validation runs safely
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.class_obj} - {self.subject} - {self.timeslot}"


class Supplier(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="suppliers")
    name = models.CharField(max_length=200)
    contact_person = models.CharField(max_length=200, blank=True, null=True)
    phone = models.CharField(max_length=30, blank=True, null=True)
    email = models.EmailField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    item_categories = models.CharField(max_length=300, blank=True, null=True,
                                       help_text="Comma-separated list of categories supplied")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ["name"]


# Units a school store can hold stock in. Kept as a short, fixed list so
# quantities stay comparable ("12 kg", "4 crates") and the kitchen can read
# them at a glance.
STORE_UNIT_CHOICES = [
    ("kg", "kg"),
    ("g", "g"),
    ("litre", "litre"),
    ("ml", "ml"),
    ("piece", "piece"),
    ("bag", "bag"),
    ("crate", "crate"),
    ("packet", "packet"),
    ("bunch", "bunch"),
]


def format_quantity(value, unit="piece"):
    """Render a stock quantity with its unit, dropping trailing zeros.

    ``format_quantity(Decimal("12.00"), "kg")`` -> ``"12 kg"``.
    """
    try:
        qty = Decimal(value if value is not None else 0)
    except (TypeError, ValueError, ArithmeticError):
        qty = Decimal("0")
    if qty == qty.to_integral_value():
        text = f"{qty:.0f}"
    else:
        text = f"{qty.normalize():f}"
    return f"{text} {unit}".strip()


class StoreItem(models.Model):
    CATEGORY_CHOICES = [
        ("kitchen", "Kitchen / Food"),
        ("bookstore", "Bookstore / Stationery"),
        ("uniforms", "Uniforms"),
        ("lab", "Lab Equipment"),
        ("office", "Office Supplies"),
        ("sports", "Sports Equipment"),
        ("cleaning", "Cleaning Supplies"),
        ("electronics", "Electronics"),
        ("furniture", "Furniture"),
        ("other", "Other"),
    ]

    school = models.ForeignKey(School, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    sku = models.CharField(max_length=100, blank=True, null=True,
                           help_text="Stock-keeping unit / barcode")
    category = models.CharField(max_length=100, choices=CATEGORY_CHOICES, default="other")
    supplier = models.ForeignKey(Supplier, on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="items")
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    reorder_level = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                        help_text="Alert when stock falls below this level")
    unit_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    # What one "quantity" means for this item: kg of maize flour, litres of
    # cooking oil, pieces of chalk. Existing rows keep "piece" — the field is
    # additive and never rewrites a stored quantity.
    unit = models.CharField(
        max_length=10,
        choices=STORE_UNIT_CHOICES,
        default="piece",
        help_text="Unit that quantities are counted in (kg, litre, piece…)",
    )
    expiry_date = models.DateField(null=True, blank=True,
                                   help_text="For perishable/food items")
    description = models.TextField(blank=True, null=True)
    is_consumable = models.BooleanField(default=True)

    condition = models.CharField(
        max_length=20,
        choices=[
            ("GOOD", "Good"),
            ("DAMAGED", "Damaged"),
            ("LOST", "Lost"),
        ],
        default="GOOD"
    )

    def total_value(self):
        return self.quantity * self.unit_value

    def qty_label(self, value):
        """A quantity formatted with this item's unit, e.g. "12 kg"."""
        return format_quantity(value, self.unit)

    @property
    def is_low_stock(self):
        return self.reorder_level > 0 and self.quantity <= self.reorder_level

    def __str__(self):
        return self.name


class StorePurchase(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    item = models.ForeignKey(StoreItem, on_delete=models.CASCADE)

    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2)

    supplier = models.CharField(max_length=255, blank=True, null=True)
    date = models.DateTimeField(auto_now_add=True)

    def total_cost(self):
        return self.quantity * self.unit_cost


class StoreConsumption(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    item = models.ForeignKey(StoreItem, on_delete=models.CASCADE)

    quantity = models.DecimalField(max_digits=12, decimal_places=2)

    used_for = models.CharField(max_length=20, choices=[
        ("FOOD", "Food"),
        ("CLASSROOM", "Classroom"),
        ("STAFF", "Staff"),
        ("HOSTEL", "Hostel"),
        ("EVENT", "Event"),
        ("OTHER", "Other"),
    ])

    notes = models.TextField(blank=True, null=True)
    date = models.DateTimeField(auto_now_add=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="store_consumption_entries",
    )

    def quantity_label(self):
        return format_quantity(self.quantity, self.item.unit if self.item_id else "piece")


class StoreAdjustment(models.Model):
    """A deliberate, explained correction to an item's stock.

    Positive quantities add stock, negative quantities remove it. This is the
    only way to fix a record that is already wrong (negative availability or
    consumption logged against a fixed asset): existing rows are never
    rewritten automatically, and every adjustment is audited.
    """

    school = models.ForeignKey(School, on_delete=models.CASCADE)
    item = models.ForeignKey(StoreItem, on_delete=models.CASCADE,
                             related_name="adjustments")
    quantity = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Positive adds stock, negative removes it.",
    )
    reason = models.CharField(max_length=255)
    notes = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="store_adjustments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.item} {self.quantity:+} ({self.reason})"

    def quantity_label(self):
        qty = self.quantity or Decimal("0")
        unit = self.item.unit if self.item_id else "piece"
        return f"{qty:+} {unit}"


class UserLoginHistory(models.Model):

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE
    )

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE
    )

    username = models.CharField(max_length=150)

    email = models.EmailField()

    updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="login_updates"
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    def __str__(self):
        return self.username


# =====================================================
# STUDENT DISCIPLINE
# =====================================================
class DisciplineRecord(models.Model):

    STATUS_CHOICES = [
        ("Open", "Open"),
        ("Closed", "Closed"),
    ]

    SEVERITY_CHOICES = [
        ("Minor", "Minor"),
        ("Moderate", "Moderate"),
        ("Major", "Major"),
    ]

    school = models.ForeignKey(School, on_delete=models.CASCADE)

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="discipline_records"
    )

    incident_date = models.DateField()

    offence = models.CharField(max_length=255)

    description = models.TextField(blank=True, null=True)

    severity = models.CharField(
        max_length=20,
        choices=SEVERITY_CHOICES,
        default="Minor"
    )

    action_taken = models.TextField(blank=True, null=True)

    reported_by = models.CharField(max_length=255, blank=True, null=True)

    parent_contacted = models.BooleanField(default=False)

    follow_up_required = models.BooleanField(default=False)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="Open"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["school", "status"]),
            models.Index(fields=["school", "severity"]),
            models.Index(fields=["incident_date"]),
        ]

    def __str__(self):
        return f"{self.student.name} - {self.offence}"

# models.py

class SystemSetting(models.Model):

    system_name = models.CharField(max_length=255, default="EduData Hub")
    currency = models.CharField(max_length=10, default="KES")

    academic_year = models.CharField(max_length=20, blank=True, null=True)
    term = models.CharField(max_length=20, blank=True, null=True)

    timezone = models.CharField(max_length=50, default="Africa/Nairobi")

    # USER CONTROL
    registration_enabled = models.BooleanField(default=True)
    default_role = models.CharField(max_length=50, default="Student")
    login_attempt_limit = models.IntegerField(default=5)

    # SCHOOL CONTROL
    max_students_per_school = models.IntegerField(default=1000)
    attendance_threshold = models.IntegerField(default=75)

    # FINANCE CONTROL
    subscription_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    trial_days = models.IntegerField(default=14)

    # REPORTING
    pdf_enabled = models.BooleanField(default=True)
    excel_enabled = models.BooleanField(default=True)

    # TOP TICKER (the moving headline bar at the very top of every page)
    ticker_text = models.TextField(
        blank=True, default="",
        help_text="Scrolling headline shown across the system. Blank uses the "
                  "default contact strip.")
    ticker_enabled = models.BooleanField(
        default=True, help_text="Show the moving top bar at all.")
    ticker_speed = models.PositiveIntegerField(
        default=18, help_text="Seconds for one full sweep across the screen.")
    ticker_direction = models.CharField(
        max_length=10, default="left", choices=[("left", "Right to left"),
                                                ("right", "Left to right")])
    ticker_on_dashboards = models.BooleanField(
        default=True, help_text="Show the ticker on school dashboards and "
                                "portals (Control Tower always sees it).")

    # SCHEDULED SYSTEM UPDATE NOTICE
    update_notice_enabled = models.BooleanField(default=False)
    update_title = models.CharField(max_length=200, blank=True, default="")
    update_message = models.TextField(blank=True, default="")
    update_scheduled_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Date & time of the upcoming update.")
    update_show_until = models.DateTimeField(
        null=True, blank=True,
        help_text="Hide the notice automatically after this moment; blank = "
                  "keep showing until switched off.")

    def __str__(self):
        return self.system_name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # The banner context is cached for 20 s on every page. Drop it on save
        # so a ticker / update-notice edit from Control Tower appears on the
        # next page load instead of up to 20 s later.
        try:
            from django.core.cache import cache as _cache
            _cache.delete("system_banner_context")
        except Exception:  # pragma: no cover - cache is best effort
            pass

    @classmethod
    def banner_context(cls):
        """Cheap dict for templates: ticker config + live update notice."""
        cfg = cls.objects.only(
            "ticker_enabled", "ticker_text", "ticker_speed",
            "ticker_direction", "ticker_on_dashboards",
            "update_notice_enabled", "update_title", "update_message",
            "update_scheduled_at", "update_show_until").first()
        if cfg is None:
            return {"ticker": None, "update_notice": None,
                    "update_notice_status": "off"}
        from django.utils import timezone
        notice = None
        status = "off"
        if cfg.update_notice_enabled:
            now = timezone.now()
            expired = (cfg.update_show_until is not None
                       and cfg.update_show_until <= now)
            if not expired:
                status = "live"
                notice = {
                    "title": cfg.update_title or "Scheduled System Update",
                    "message": cfg.update_message,
                    "scheduled_at": cfg.update_scheduled_at,
                    "show_until": cfg.update_show_until,
                }
            else:
                status = "expired"
        return {
            "ticker": {
                "enabled": cfg.ticker_enabled,
                "text": cfg.ticker_text,
                "speed": max(4, cfg.ticker_speed or 18),
                "direction": cfg.ticker_direction or "left",
                "on_dashboards": cfg.ticker_on_dashboards,
            },
            "update_notice": notice,
            "update_notice_status": status,
        }


class HelpReachoutSettings(models.Model):
    """Platform-wide support contact details (Control Tower singleton).

    The Control Tower maintains these once; every school sees them on the
    school-side "Help & Documentation" page so parents and staff always reach
    the right desk. Exactly one row exists for the whole system.
    """

    company_name = models.CharField(max_length=255, blank=True,
                                    default="EduData Hub")
    company_email = models.EmailField(blank=True)
    support_email = models.EmailField(blank=True)
    emergency_email = models.EmailField(blank=True)
    phone_number = models.CharField(max_length=40, blank=True)
    whatsapp_number = models.CharField(max_length=40, blank=True,
                                       help_text="Digits only, e.g. +254700000000")
    support_hours = models.CharField(max_length=120, blank=True)
    physical_address = models.TextField(blank=True)
    facebook_url = models.URLField(blank=True)
    twitter_url = models.URLField(blank=True)
    instagram_url = models.URLField(blank=True)
    linkedin_url = models.URLField(blank=True)
    youtube_url = models.URLField(blank=True)
    website_url = models.URLField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Help & Reachout Settings"
        verbose_name_plural = "Help & Reachout Settings"

    def __str__(self):
        return self.company_name or "Help & Reachout Settings"

    @classmethod
    def load(cls):
        """Return the singleton row, creating it on first access."""
        obj = cls.objects.first()
        return obj or cls.objects.create()

    @property
    def whatsapp_link(self):
        digits = "".join(ch for ch in (self.whatsapp_number or "") if ch.isdigit())
        return f"https://wa.me/{digits}" if digits else ""

    @property
    def has_any_contact(self):
        """True when at least one school-facing channel is configured."""
        return any([
            self.company_email, self.support_email, self.emergency_email,
            self.phone_number, self.whatsapp_number, self.support_hours,
            self.physical_address, self.facebook_url, self.twitter_url,
            self.instagram_url, self.linkedin_url, self.youtube_url,
            self.website_url,
        ])


class SchoolBillingConfig(models.Model):

    school = models.OneToOneField(
        "School",
        on_delete=models.CASCADE,
        related_name="billing"
    )

    currency = models.CharField(max_length=10, default="KES")

    subscription_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    trial_days = models.IntegerField(default=14)

    max_students = models.IntegerField(default=0)  # 0 = unlimited

    attendance_threshold = models.IntegerField(default=75)

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.school.name} Billing"
    

class TuitionProgram(models.Model):

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE
    )

    name = models.CharField(
        max_length=100
    )

    description = models.TextField(
        blank=True
    )

    fee = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    start_date = models.DateField()

    end_date = models.DateField()

    active = models.BooleanField(
        default=True
    )

    def __str__(self):
        return self.name
    
class TuitionEnrollment(models.Model):

    program = models.ForeignKey(
        TuitionProgram,
        on_delete=models.CASCADE
    )

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE
    )

    date_joined = models.DateField(
        auto_now_add=True
    )

    amount_paid = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    balance = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    def __str__(self):
        return f"{self.student} - {self.program}"
from django.db import models
from django.conf import settings


class TuitionTeacher(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    phone = models.CharField(max_length=20, blank=True)

    def __str__(self):
        return self.user.get_full_name()


class TuitionAssignment(models.Model):

    teacher = models.ForeignKey(TuitionTeacher, on_delete=models.CASCADE)

    school = models.CharField(max_length=100)
    programme = models.CharField(max_length=100)
    session = models.CharField(max_length=100)
    department = models.CharField(max_length=100)
    option = models.CharField(max_length=100)
    semester = models.CharField(max_length=100)

    subject = models.CharField(max_length=100)

    term = models.CharField(max_length=50)
    date = models.DateField()
    time = models.TimeField()

    PLATFORM_CHOICES = [
        ("zoom", "Zoom"),
        ("teams", "Microsoft Teams"),
        ("meet", "Google Meet"),
        ("other", "Other"),
    ]

    platform = models.CharField(max_length=20, choices=PLATFORM_CHOICES)
    meeting_link = models.URLField(blank=True, null=True)

    def __str__(self):
        return f"{self.teacher} - {self.subject}"


class TuitionStudentAssignment(models.Model):

    assignment = models.ForeignKey(
        "TuitionAssignment",
        on_delete=models.CASCADE,
        related_name="student_assignments"
    )

    student = models.ForeignKey(
        "Student",
        on_delete=models.CASCADE
    )

    enrolled_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.student} → {self.assignment.subject}"

# ═══════════════════════════════════════════════════════════════
# MODULE 1 — ASSET MANAGEMENT
# ═══════════════════════════════════════════════════════════════

class Asset(models.Model):
    CATEGORY_CHOICES = [
        ("laptop",        "Laptop"),
        ("desktop",       "Desktop Computer"),
        ("projector",     "Projector"),
        ("vehicle",       "Vehicle"),
        ("furniture",     "Furniture"),
        ("lab_equipment", "Lab Equipment"),
        ("kitchen",       "Kitchen Equipment"),
        ("sports",        "Sports Equipment"),
        ("printer",       "Printer / Scanner"),
        ("phone",         "Phone / Tablet"),
        ("other",         "Other"),
    ]
    STATUS_CHOICES = [
        ("available",         "Available"),
        ("assigned",          "Assigned"),
        ("under_maintenance", "Under Maintenance"),
        ("retired",           "Retired"),
    ]

    school        = models.ForeignKey("School", on_delete=models.CASCADE, related_name="assets")
    asset_id      = models.CharField(max_length=50, help_text="Unique asset tag / ID")
    name          = models.CharField(max_length=200)
    category      = models.CharField(max_length=50, choices=CATEGORY_CHOICES)
    serial_number = models.CharField(max_length=100, blank=True, null=True)
    purchase_date = models.DateField(null=True, blank=True)
    purchase_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    current_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    location      = models.CharField(max_length=200, blank=True, null=True)
    status        = models.CharField(max_length=30, choices=STATUS_CHOICES, default="available")
    description   = models.TextField(blank=True, null=True)
    created_at    = models.DateTimeField(default=timezone.now)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("school", "asset_id")
        ordering = ["category", "name"]

    def __str__(self):
        return f"{self.asset_id} – {self.name}"

    def depreciation_per_year(self, useful_life=5):
        """Straight-line depreciation"""
        if useful_life > 0 and self.purchase_cost > 0:
            return float(self.purchase_cost - self.current_value) / useful_life
        return 0


class AssetAssignment(models.Model):
    asset                = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="assignments")
    assigned_to_user     = models.ForeignKey("User", on_delete=models.SET_NULL,
                                             null=True, blank=True, related_name="asset_assignments")
    assigned_to_name     = models.CharField(max_length=200)
    classroom            = models.ForeignKey("SchoolClass", on_delete=models.SET_NULL,
                                             null=True, blank=True)
    date_assigned        = models.DateField()
    expected_return_date = models.DateField(null=True, blank=True)
    returned_date        = models.DateField(null=True, blank=True)
    notes                = models.TextField(blank=True, null=True)
    created_at           = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.asset.name} → {self.assigned_to_name}"

    @property
    def is_overdue(self):
        if self.expected_return_date and not self.returned_date:
            import datetime
            return self.expected_return_date < datetime.date.today()
        return False

    @property
    def is_active(self):
        return self.returned_date is None


class MaintenanceSchedule(models.Model):
    STATUS_CHOICES = [
        ("scheduled",   "Scheduled"),
        ("in_progress", "In Progress"),
        ("completed",   "Completed"),
        ("overdue",     "Overdue"),
    ]

    asset            = models.ForeignKey(Asset, on_delete=models.CASCADE,
                                         related_name="maintenance_schedules")
    maintenance_type = models.CharField(max_length=200)
    scheduled_date   = models.DateField()
    completed_date   = models.DateField(null=True, blank=True)
    cost             = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    technician       = models.CharField(max_length=200, blank=True, null=True)
    notes            = models.TextField(blank=True, null=True)
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES, default="scheduled")
    created_at       = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-scheduled_date"]

    def __str__(self):
        return f"{self.asset.name} – {self.maintenance_type} ({self.scheduled_date})"


# ═══════════════════════════════════════════════════════════════
# MODULE 1 — HR & PAYROLL
# ═══════════════════════════════════════════════════════════════

class Contract(models.Model):
    CONTRACT_TYPE_CHOICES = [
        ("permanent",  "Permanent"),
        ("temporary",  "Temporary"),
        ("contract",   "Fixed-Term Contract"),
        ("probation",  "Probation"),
        ("volunteer",  "Volunteer"),
    ]

    user          = models.ForeignKey("User", on_delete=models.CASCADE,
                                      related_name="contracts")
    school        = models.ForeignKey("School", on_delete=models.CASCADE,
                                      related_name="contracts")
    contract_type = models.CharField(max_length=20, choices=CONTRACT_TYPE_CHOICES,
                                     default="permanent")
    start_date    = models.DateField()
    end_date      = models.DateField(null=True, blank=True)
    basic_salary  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    probation_end = models.DateField(null=True, blank=True)
    department    = models.CharField(max_length=100, blank=True, null=True)
    job_title     = models.CharField(max_length=100, blank=True, null=True)
    kra_pin       = models.CharField(max_length=20, blank=True, null=True,
                                     verbose_name="KRA PIN")
    nhif_number   = models.CharField(max_length=20, blank=True, null=True,
                                     verbose_name="NHIF Number")
    nssf_number   = models.CharField(max_length=20, blank=True, null=True,
                                     verbose_name="NSSF Number")
    bank_name     = models.CharField(max_length=100, blank=True, null=True)
    bank_account  = models.CharField(max_length=50, blank=True, null=True)
    notes         = models.TextField(blank=True, null=True)
    is_active     = models.BooleanField(default=True)
    created_at    = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.get_full_name()} – {self.contract_type} ({self.start_date})"


class LeaveRequest(models.Model):
    LEAVE_TYPE_CHOICES = [
        ("annual",        "Annual Leave"),
        ("sick",          "Sick Leave"),
        ("study",         "Study Leave"),
        ("compassionate", "Compassionate Leave"),
        ("maternity",     "Maternity Leave"),
        ("paternity",     "Paternity Leave"),
        ("unpaid",        "Unpaid Leave"),
    ]
    STATUS_CHOICES = [
        ("pending",   "Pending"),
        ("approved",  "Approved"),
        ("rejected",  "Rejected"),
        ("cancelled", "Cancelled"),
    ]

    user             = models.ForeignKey("User", on_delete=models.CASCADE,
                                         related_name="leave_requests")
    school           = models.ForeignKey("School", on_delete=models.CASCADE,
                                         related_name="leave_requests")
    leave_type       = models.CharField(max_length=20, choices=LEAVE_TYPE_CHOICES)
    start_date       = models.DateField()
    end_date         = models.DateField()
    days_count       = models.PositiveIntegerField(default=1)
    reason           = models.TextField()
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    approved_by      = models.ForeignKey("User", on_delete=models.SET_NULL,
                                         null=True, blank=True,
                                         related_name="approved_leave_requests")
    rejection_reason = models.TextField(blank=True, null=True)
    created_at       = models.DateTimeField(default=timezone.now)
    updated_at       = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return (f"{self.user.get_full_name()} – {self.leave_type} "
                f"({self.start_date} to {self.end_date})")


class StatutoryRule(models.Model):
    """An effective-dated payroll rule set for one school.

    Payroll is derived from these tables, never typed by hand: the salary
    structure turns a contract's basic salary into allowances, and the
    statutory tables turn gross pay into PAYE, NSSF, SHIF and the housing
    levy. Adding a new rule set with a later ``effective_from`` changes every
    payslip calculated on or after that date while leaving older payslips
    exactly as they were. A rule with no school is the platform default.
    """

    # Kenya PAYE monthly bands. ``up_to`` = upper bound of the slice; the last
    # slice has no upper bound. Rates are percentages.
    DEFAULT_PAYE_BANDS = [
        {"up_to": "24000", "rate": "10"},
        {"up_to": "32333", "rate": "25"},
        {"up_to": "500000", "rate": "30"},
        {"up_to": "800000", "rate": "32.5"},
        {"up_to": None, "rate": "35"},
    ]
    DEFAULT_PERSONAL_RELIEF = Decimal("2400.00")
    DEFAULT_NSSF_RATE = Decimal("6.00")          # percent of pensionable pay
    DEFAULT_NSSF_CEILING = Decimal("18000.00")    # upper earnings limit
    DEFAULT_SHIF_RATE = Decimal("2.75")           # percent of gross pay
    DEFAULT_HOUSING_LEVY_RATE = Decimal("1.50")   # percent of gross pay

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="statutory_rules",
        help_text="Empty = platform default rule set.",
    )
    name = models.CharField(max_length=80, blank=True, default="")
    effective_from = models.DateField()
    paye_bands = models.JSONField(default=list, blank=True)
    personal_relief = models.DecimalField(max_digits=10, decimal_places=2,
                                          default=DEFAULT_PERSONAL_RELIEF)
    nssf_rate = models.DecimalField(max_digits=5, decimal_places=2,
                                    default=DEFAULT_NSSF_RATE)
    nssf_ceiling = models.DecimalField(max_digits=12, decimal_places=2,
                                       default=DEFAULT_NSSF_CEILING)
    shif_rate = models.DecimalField(max_digits=5, decimal_places=2,
                                    default=DEFAULT_SHIF_RATE)
    housing_levy_rate = models.DecimalField(max_digits=5, decimal_places=2,
                                            default=DEFAULT_HOUSING_LEVY_RATE)
    # Salary structure applied automatically to every contract.
    house_allowance_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text="Percent of basic salary paid as house allowance.")
    transport_allowance = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Fixed monthly transport allowance.")
    medical_allowance = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Fixed monthly medical allowance.")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-effective_from", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "effective_from"],
                name="uniq_statutory_rule_per_school_date",
            )
        ]

    def __str__(self):
        return f"{(self.name or 'Statutory rules')} from {self.effective_from}"

    @property
    def effective_paye_bands(self):
        return self.paye_bands or self.DEFAULT_PAYE_BANDS

    @classmethod
    def for_period(cls, school, on_date=None):
        """The rule set in force on ``on_date`` (school rule, else default)."""
        on_date = on_date or timezone.localdate()
        if school is not None:
            rule = (
                cls.objects
                .filter(school=school, is_active=True, effective_from__lte=on_date)
                .order_by("-effective_from", "-id")
                .first()
            )
            if rule is not None:
                return rule
        return (
            cls.objects
            .filter(school__isnull=True, is_active=True, effective_from__lte=on_date)
            .order_by("-effective_from", "-id")
            .first()
        )


class PayrollRecord(models.Model):
    """One employee's payslip for one month of one school.

    PayrollRun snapshots the basic salary; HR fills in allowances and
    deductions. Gross, total deductions and net are always derived by
    ``calculate_and_save()`` rather than being typed directly, so every
    payslip stays internally consistent. The unique constraint prevents two
    payslips for the same employee/month/school.
    """
    user              = models.ForeignKey("User", on_delete=models.CASCADE,
                                          related_name="payroll_records")
    school            = models.ForeignKey("School", on_delete=models.CASCADE,
                                          related_name="payroll_records")
    month             = models.PositiveIntegerField(help_text="1–12")
    year              = models.PositiveIntegerField()
    basic_salary      = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    house_allowance   = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    transport_allow   = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    medical_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    other_allowances  = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gross_salary      = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    nhif              = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    nssf              = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    paye              = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    sacco_loan        = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    other_deductions  = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_deductions  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net_salary        = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_paid           = models.BooleanField(default=False)
    paid_at           = models.DateTimeField(null=True, blank=True)
    payroll_run       = models.ForeignKey(
        "PayrollRun", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="records",
    )
    notes             = models.TextField(blank=True, null=True)
    # Every line shown on the payslip, in display order. Kept alongside the
    # money columns so a slip can show SHIF and the housing levy separately
    # while the dashboard keeps summing the same few fields.
    earnings_breakdown   = models.JSONField(default=list, blank=True)
    deductions_breakdown = models.JSONField(default=list, blank=True)
    statutory_rule    = models.ForeignKey(
        "StatutoryRule", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="payslips",
    )
    payment_mode      = models.CharField(max_length=40, default="Bank Transfer")
    payment_reference = models.CharField(max_length=60, blank=True, default="")
    verification_code = models.CharField(max_length=32, blank=True, default="",
                                        db_index=True)
    finalised_at      = models.DateTimeField(null=True, blank=True)
    payslip_pdf       = models.FileField(upload_to="payslips/", null=True,
                                         blank=True)
    created_by        = models.ForeignKey("User", on_delete=models.SET_NULL,
                                          null=True, blank=True,
                                          related_name="created_payrolls")
    created_at        = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = ("user", "school", "month", "year")
        ordering = ["-year", "-month"]

    def __str__(self):
        import calendar
        return (f"{self.user.get_full_name()} – "
                f"{calendar.month_name[self.month]} {self.year}")

    def calculate_and_save(self):
        """Recompute the three derived money fields, then persist once.

        Basic salary and every allowance/deduction are stored inputs. Keeping
        the arithmetic here (not in templates or views) means the dashboard,
        reports and payslip always agree.
        """
        self.gross_salary = (
            self.basic_salary + self.house_allowance + self.transport_allow
            + self.medical_allowance + self.other_allowances
        )
        self.total_deductions = (
            self.nhif + self.nssf + self.paye
            + self.sacco_loan + self.other_deductions
        )
        self.net_salary = self.gross_salary - self.total_deductions
        self.save()


# ═══════════════════════════════════════════════════════════════
# MODULE 1b — ADVANCED PAYROLL & HR (sidebar interface models)
# ═══════════════════════════════════════════════════════════════

class PayrollRun(models.Model):
    """A monthly payroll batch for the school (e.g. "2026 May").

    Generating a run snapshots every active contract into PayrollRecords
    grouped by this run. Closing a run locks its records from edits.
    """

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="payroll_runs"
    )
    name = models.CharField(max_length=60)
    start_date = models.DateField()
    end_date = models.DateField()
    is_closed = models.BooleanField(default=False)
    finalised_at = models.DateTimeField(null=True, blank=True)
    finalised_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="payroll_runs_finalised",
    )
    created_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="payroll_runs_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_date"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name"], name="uniq_payroll_run_name_per_school"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.school.name})"


class SalaryAdvance(models.Model):
    """An advance against future salary, repayable in installments."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
        ("repaid", "Repaid"),
    ]

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="salary_advances"
    )
    user = models.ForeignKey(
        "User", on_delete=models.CASCADE, related_name="salary_advances"
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.TextField(blank=True)
    installments = models.PositiveIntegerField(default=1)
    repaid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="pending")
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="advances_decided",
    )

    class Meta:
        ordering = ["-requested_at"]

    def __str__(self):
        return f"{self.user} advance {self.amount}"

    @property
    def outstanding(self):
        return max(self.amount - (self.repaid_amount or 0), Decimal("0.00"))


class StaffDepartment(models.Model):
    """Named staff department (replaces free-text department strings)."""

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="staff_departments"
    )
    name = models.CharField(max_length=100)
    head = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="departments_led",
    )
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name"], name="uniq_department_per_school"
            )
        ]

    def __str__(self):
        return self.name


class BiometricScan(models.Model):
    """One check-in / check-out scan from the biometric device."""

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="biometric_scans"
    )
    user = models.ForeignKey(
        "User", on_delete=models.CASCADE, related_name="biometric_scans"
    )
    scanned_at = models.DateTimeField()
    direction = models.CharField(
        max_length=8,
        choices=[("in", "Check-in"), ("out", "Check-out")],
        default="in",
    )
    device_id = models.CharField(max_length=60, blank=True)
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-scanned_at"]
        verbose_name_plural = "biometric scans"

    def __str__(self):
        return f"{self.user} {self.direction} @ {self.scanned_at:%Y-%m-%d %H:%M}"


# ═══════════════════════════════════════════════════════════════
# MODULE 1c — SUGGESTIONS & FEEDBACK (shared teacher/parent → HR workflow)
# ═══════════════════════════════════════════════════════════════
# One authoritative record per submission. The Teacher Portal and the
# Parent Portal both write to this table (no copies inside HR), and the HR
# inbox reads the same rows. Internal notes live in a separate table so they
# can never leak into a portal response.

class FeedbackSettings(models.Model):
    """Per-school configuration for the Suggestions & Feedback workflow:
    the categories each portal may offer, deadlines and what a parent is
    allowed to see back."""

    DEFAULT_TEACHER_CATEGORIES = [
        "Staff welfare", "Working conditions", "Staff facilities",
        "Teaching resources", "Workload and scheduling",
        "Attendance and time management", "HR policies and procedures",
        "Professional development", "Staff communication",
        "Workplace concerns", "General suggestions", "Other",
    ]
    DEFAULT_PARENT_CATEGORIES = [
        "School administration", "School–parent communication",
        "Teaching and learning support", "Timetable and scheduling",
        "School facilities", "Student welfare", "Transport",
        "General school improvement", "Staff interaction or service concerns",
        "Other",
    ]

    school = models.OneToOneField(
        "School", on_delete=models.CASCADE, related_name="feedback_settings"
    )
    teacher_categories = models.JSONField(default=list, blank=True)
    parent_categories = models.JSONField(default=list, blank=True)
    response_days = models.PositiveIntegerField(
        default=7, help_text="Working target for a first HR response."
    )
    escalation_days = models.PositiveIntegerField(
        default=14, help_text="Days before an open submission is overdue."
    )
    parent_see_response = models.BooleanField(
        default=True,
        help_text="Off: parents only ever see status, never the reply text.",
    )
    parent_see_progress = models.BooleanField(
        default=True,
        help_text="Off: parents only see submitted / resolved.",
    )
    updated_at = models.DateTimeField(auto_now=True)
    # Configurable routing: {category: officer user id}. Empty = HR triages
    # manually in the inbox.
    routing_rules = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Feedback settings ({self.school})"

    @property
    def teacher_category_list(self):
        return self.teacher_categories or self.DEFAULT_TEACHER_CATEGORIES

    @property
    def parent_category_list(self):
        return self.parent_categories or self.DEFAULT_PARENT_CATEGORIES

    def officer_for(self, category):
        """Configured routing rule: {category: user_id} → the officer who
        should pick submissions of that category up automatically."""
        rules = self.routing_rules or {}
        pk = rules.get(category or "")
        return int(pk) if pk else None


class SuggestionFeedback(models.Model):
    """One submission from the Teacher Portal, Parent Portal or Staff Portal.

    Reference numbers are unique per school and are the handle used across
    every surface (portal list, HR inbox, notifications, audit).
    """

    SUBMITTER_TYPES = [
        ("teacher", "Teacher"),
        ("staff", "Staff"),
        ("parent", "Parent"),
        ("student", "Student"),
        ("admin", "School Admin"),
    ]
    SOURCES = [
        ("teacher_portal", "Teacher Portal"),
        ("parent_portal", "Parent Portal"),
        ("staff_portal", "Staff Portal"),
        ("manual", "Entered by HR"),
    ]
    STATUSES = [
        ("new", "New"),
        ("in_review", "In Review"),
        ("awaiting_info", "Awaiting Information"),
        ("escalated", "Escalated"),
        ("resolved", "Resolved"),
        ("closed", "Closed"),
    ]
    PRIORITIES = [
        ("low", "Low"), ("normal", "Normal"),
        ("high", "High"), ("urgent", "Urgent"),
    ]
    SENSITIVITIES = [
        ("general", "General suggestion"),
        ("complaint", "Service complaint"),
        ("confidential", "Confidential workplace concern"),
        ("sensitive", "Sensitive employee-related concern"),
    ]
    VISIBILITIES = [
        ("full", "Full response"),
        ("summary_only", "Progress updates only"),
        ("none", "No response text"),
    ]

    reference = models.CharField(max_length=24)
    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="suggestions"
    )
    submitted_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="suggestions_submitted",
    )
    submitter_type = models.CharField(max_length=12, choices=SUBMITTER_TYPES)
    source_portal = models.CharField(max_length=20, choices=SOURCES)
    kind = models.CharField(
        max_length=24,
        choices=[
            ("suggestion", "Suggestion / Feedback"),
            ("service_request", "Staff Service Request"),
            ("attendance_correction", "Attendance Correction"),
            ("missed_checkin", "Missed Check-in / Check-out"),
            ("duty_change", "Duty / Shift Change"),
        ],
        default="suggestion",
    )
    category = models.CharField(max_length=80, blank=True, default="")
    title = models.CharField(max_length=200)
    description = models.TextField()
    attachment = models.FileField(
        upload_to="hr/feedback/%Y/%m/", blank=True, null=True
    )
    # Authorised relationship only — never a copy of the child's profile.
    related_child = models.ForeignKey(
        "Student", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_submissions",
    )
    related_class = models.ForeignKey(
        "SchoolClass", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_submissions",
    )
    related_department = models.ForeignKey(
        "StaffDepartment", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_submissions",
    )
    wants_confidential = models.BooleanField(default=False)
    sensitivity = models.CharField(
        max_length=12, choices=SENSITIVITIES, default="general"
    )
    priority = models.CharField(max_length=10, choices=PRIORITIES, default="normal")
    status = models.CharField(max_length=16, choices=STATUSES, default="new")
    assigned_to = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_assigned",
    )
    assigned_department = models.ForeignKey(
        "StaffDepartment", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_assignments",
    )
    response = models.TextField(blank=True, default="")
    response_visibility = models.CharField(
        max_length=14, choices=VISIBILITIES, default="full"
    )
    responded_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_responses",
    )
    responded_at = models.DateTimeField(null=True, blank=True)
    resolution_summary = models.TextField(blank=True, default="")
    resolved_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    # Portal side: when the submitter last opened their own submission —
    # drives the "unread HR responses" indicator (never written by HR).
    submitter_seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "reference"],
                name="uniq_feedback_ref_per_school",
            )
        ]
        indexes = [
            models.Index(fields=["school", "status"], name="fb_school_status_idx"),
            models.Index(fields=["school", "created_at"], name="fb_school_created_idx"),
            models.Index(fields=["school", "source_portal"], name="fb_school_source_idx"),
            models.Index(fields=["assigned_to", "status"], name="fb_assigned_status_idx"),
        ]

    def __str__(self):
        return f"{self.reference} — {self.title}"

    @property
    def is_open(self):
        return self.status not in ("resolved", "closed")

    @property
    def is_overdue(self):
        from django.utils import timezone as _tz
        return bool(self.due_at and self.is_open and self.due_at < _tz.now())

    @property
    def is_confidential(self):
        return self.sensitivity in ("confidential", "sensitive")

    @property
    def source_label(self):
        return self.get_source_portal_display()


class FeedbackNote(models.Model):
    """INTERNAL HR note. Never serialised to a portal — kept in its own table
    precisely so a portal template cannot accidentally render it."""

    submission = models.ForeignKey(
        SuggestionFeedback, on_delete=models.CASCADE, related_name="internal_notes"
    )
    author = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_notes",
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Note on {self.submission.reference}"


class FeedbackEvent(models.Model):
    """Append-only history of every significant action on a submission."""

    submission = models.ForeignKey(
        SuggestionFeedback, on_delete=models.CASCADE, related_name="events"
    )
    actor = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedback_events",
    )
    action = models.CharField(max_length=40)
    from_value = models.CharField(max_length=200, blank=True, default="")
    to_value = models.CharField(max_length=200, blank=True, default="")
    reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.submission.reference}: {self.action}"


class LeaveEntitlement(models.Model):
    """Annual leave entitlement per leave type — the denominator of the
    balance shown to staff. Approved leave is counted live from
    LeaveRequest, so there is no second copy of "days taken" to drift."""

    school = models.ForeignKey(
        "School", on_delete=models.CASCADE, related_name="leave_entitlements"
    )
    leave_type = models.CharField(max_length=20)
    year = models.PositiveIntegerField()
    days = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-year"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "leave_type", "year"],
                name="uniq_leave_entitlement_per_school_year",
            )
        ]

    def __str__(self):
        return f"{self.school} {self.leave_type} {self.year}: {self.days}d"


# ═══════════════════════════════════════════════════════════════
# MODULE 2 — ACCOUNTING & CASHBOOK
# ═══════════════════════════════════════════════════════════════

class BankAccount(models.Model):
    school        = models.ForeignKey("School", on_delete=models.CASCADE,
                                      related_name="bank_accounts")
    name          = models.CharField(max_length=200,
                                     help_text="e.g. Main Account, Petty Cash")
    bank_name     = models.CharField(max_length=200)
    account_number = models.CharField(max_length=50, blank=True, null=True)
    branch        = models.CharField(max_length=200, blank=True, null=True)
    balance       = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_petty_cash = models.BooleanField(default=False)
    is_active     = models.BooleanField(default=True)
    created_at    = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} – {self.bank_name}"


class Expense(models.Model):
    CATEGORY_CHOICES = [
        ("salaries",          "Salaries & Wages"),
        ("utilities",         "Utilities (Electricity / Water)"),
        ("maintenance",       "Maintenance & Repairs"),
        ("transport",         "Transport"),
        ("teaching_materials","Teaching Materials"),
        ("food",              "Food & Catering"),
        ("insurance",         "Insurance"),
        ("rent",              "Rent"),
        ("stationery",        "Stationery & Office Supplies"),
        ("medical",           "Medical"),
        ("security",          "Security"),
        ("cleaning",          "Cleaning & Sanitation"),
        ("ict",               "ICT & Technology"),
        ("bank_charges",      "Bank Charges"),
        ("scholarships",      "Scholarships & Waivers"),
        ("events",            "Events & Activities"),
        ("other",             "Other"),
    ]
    PAYMENT_CHOICES = [
        ("cash",          "Cash"),
        ("mpesa",         "M-Pesa"),
        ("bank_transfer", "Bank Transfer"),
        ("cheque",        "Cheque"),
    ]

    school         = models.ForeignKey("School", on_delete=models.CASCADE,
                                       related_name="expenses")
    category       = models.CharField(max_length=50, choices=CATEGORY_CHOICES)
    amount         = models.DecimalField(max_digits=14, decimal_places=2)
    description    = models.TextField()
    vendor         = models.CharField(max_length=200, blank=True, null=True)
    reference      = models.CharField(max_length=100, blank=True, null=True)
    receipt_number = models.CharField(max_length=50, blank=True, null=True)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_CHOICES, default="cash")
    bank_account   = models.ForeignKey(BankAccount, on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="expenses")
    date           = models.DateField()
    approved_by    = models.ForeignKey("User", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="approved_expenses")
    created_by     = models.ForeignKey("User", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="created_expenses")
    created_at     = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.get_category_display()} – KES {self.amount} ({self.date})"


class CashbookEntry(models.Model):
    ENTRY_TYPE_CHOICES = [
        ("income",  "Income"),
        ("expense", "Expense"),
    ]
    INCOME_CATEGORY_CHOICES = [
        ("fees",        "School Fees"),
        ("donations",   "Donations"),
        ("fundraising", "Fundraising"),
        ("grants",      "Government Grants"),
        ("rent_income", "Rent Income"),
        ("sale",        "Sale of Assets"),
        ("other",       "Other Income"),
    ]

    school         = models.ForeignKey("School", on_delete=models.CASCADE,
                                       related_name="cashbook_entries")
    entry_type     = models.CharField(max_length=10, choices=ENTRY_TYPE_CHOICES)
    category       = models.CharField(max_length=50)
    amount         = models.DecimalField(max_digits=14, decimal_places=2)
    description    = models.TextField()
    bank_account   = models.ForeignKey(BankAccount, on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="cashbook_entries")
    payment_method = models.CharField(max_length=20, blank=True, null=True)
    receipt_number = models.CharField(max_length=50, blank=True, null=True)
    reference      = models.CharField(max_length=100, blank=True, null=True)
    date           = models.DateField()
    created_by     = models.ForeignKey("User", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="cashbook_created")
    created_at     = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        sign = "+" if self.entry_type == "income" else "-"
        return f"{sign}KES {self.amount} | {self.category} | {self.date}"


class Budget(models.Model):
    STATUS_CHOICES = [
        ("draft",    "Draft"),
        ("approved", "Approved"),
        ("locked",   "Locked"),
    ]

    school                = models.ForeignKey("School", on_delete=models.CASCADE,
                                              related_name="budgets")
    title                 = models.CharField(max_length=200)
    fiscal_year           = models.PositiveIntegerField()
    status                = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    total_income_budget   = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_expense_budget  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    approved_by           = models.ForeignKey("User", on_delete=models.SET_NULL,
                                              null=True, blank=True, related_name="approved_budgets")
    created_by            = models.ForeignKey("User", on_delete=models.SET_NULL,
                                              null=True, blank=True, related_name="created_budgets")
    notes                 = models.TextField(blank=True, null=True)
    created_at            = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-fiscal_year", "-created_at"]

    def __str__(self):
        return f"{self.title} – {self.fiscal_year}"

    def net_budget(self):
        return float(self.total_income_budget) - float(self.total_expense_budget)


class BudgetLineItem(models.Model):
    ITEM_TYPE_CHOICES = [
        ("income",  "Income"),
        ("expense", "Expense"),
    ]

    budget          = models.ForeignKey(Budget, on_delete=models.CASCADE,
                                        related_name="line_items")
    item_type       = models.CharField(max_length=10, choices=ITEM_TYPE_CHOICES)
    item_name       = models.CharField(max_length=200)
    category        = models.CharField(max_length=100, blank=True, null=True)
    budgeted_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    notes           = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.item_name} – KES {self.budgeted_amount}"


# ═══════════════════════════════════════════════════════════════
# TUITION ROOM — Complete Standalone System
# ═══════════════════════════════════════════════════════════════

TR_SESSION_TYPE_CHOICES = [
    ('early_morning', 'Early Morning (5am–9am)'),
    ('mid_morning',   'Mid Morning (9am–11am)'),
    ('afternoon',     'Afternoon (12pm–3pm)'),
    ('evening',       'Evening (3pm–6pm)'),
    ('night',         'Night (7pm–9pm)'),
]

TR_SESSION_TIME_DATA = {
    'early_morning': ('05:00', '09:00', 4),
    'mid_morning':   ('09:00', '11:00', 2),
    'afternoon':     ('12:00', '15:00', 3),
    'evening':       ('15:00', '18:00', 3),
    'night':         ('19:00', '21:00', 2),
}


class TuitionRoomSubject(models.Model):
    school     = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_subjects')
    name       = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('school', 'name')
        ordering = ['name']

    def __str__(self):
        return self.name


class TuitionRoomTeacher(models.Model):
    school         = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_room_teachers')
    name           = models.CharField(max_length=150)
    phone          = models.CharField(max_length=20, blank=True)
    email          = models.EmailField(blank=True)
    # Stable identity link to a login account. Optional (legacy rows have no
    # link); when present it drives the TuitionTeacherAccess section flags and
    # the La Suite Meet moderator match instead of comparing display names.
    user           = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='tuition_room_teacher')
    subjects       = models.ManyToManyField('TuitionRoomSubject', blank=True, related_name='tuition_teachers')
    days_available = models.PositiveIntegerField(default=0, help_text='Days / months available for sessions')
    created_at     = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    def subjects_list(self):
        return ', '.join(self.subjects.values_list('name', flat=True))


class TuitionRoomSession(models.Model):
    school       = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_sessions')
    session_type = models.CharField(max_length=20, choices=TR_SESSION_TYPE_CHOICES)
    subject      = models.ForeignKey('TuitionRoomSubject', on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='sessions')
    teacher      = models.ForeignKey('TuitionRoomTeacher', on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='sessions')
    date         = models.DateField()
    is_recurring = models.BooleanField(default=False)
    created_at   = models.DateTimeField(auto_now_add=True)

    @property
    def time_range(self):
        d = TR_SESSION_TIME_DATA.get(self.session_type, ('', '', 0))
        return f"{d[0]}–{d[1]}"

    @property
    def hours(self):
        return TR_SESSION_TIME_DATA.get(self.session_type, ('', '', 0))[2]

    @property
    def is_active(self):
        return self.date >= timezone.now().date()

    @property
    def status_display(self):
        return 'Daily' if self.is_recurring else 'Once'

    def __str__(self):
        subj = str(self.subject) if self.subject else 'No Subject'
        return f"{self.get_session_type_display()} — {subj} ({self.date})"


class TuitionRoomStudent(models.Model):
    GENDER_CHOICES = [('Male', 'Male'), ('Female', 'Female'), ('Other', 'Other')]

    school          = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_room_students')
    name            = models.CharField(max_length=150)
    sessions        = models.ManyToManyField('TuitionRoomSession', blank=True, related_name='enrolled_students')
    gender          = models.CharField(max_length=10, choices=GENDER_CHOICES, blank=True)
    grade_level     = models.CharField(max_length=50, blank=True)
    teacher         = models.ForeignKey('TuitionRoomTeacher', on_delete=models.SET_NULL,
                                        null=True, blank=True)
    date_registered = models.DateField()
    created_at      = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class TuitionRoomAssessment(models.Model):
    school            = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_assessments')
    name              = models.CharField(max_length=200)
    subject           = models.ForeignKey('TuitionRoomSubject', on_delete=models.SET_NULL,
                                          null=True, blank=True)
    examiner_name     = models.CharField(max_length=150)
    invigilator       = models.ForeignKey('TuitionRoomTeacher', on_delete=models.SET_NULL,
                                          null=True, blank=True)
    date              = models.DateField()
    start_time        = models.TimeField(null=True, blank=True)
    end_time          = models.TimeField(null=True, blank=True)
    assigned_students = models.ManyToManyField('TuitionRoomStudent', blank=True,
                                                related_name='assessments')

    # ── Online sitting rules ────────────────────────────────────────────
    #: Minutes a student gets from their own start. ``None`` (or 0) means the
    #: paper is untimed — the tutor can allow unlimited time deliberately.
    duration_minutes  = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Minutes allowed from the moment the student starts. Blank = no time limit.')
    #: Grace minutes appended automatically once the main duration runs out.
    extra_minutes     = models.PositiveIntegerField(
        default=0, help_text='Extra minutes added after the main time elapses.')
    #: Percentage of the paper's marks needed to pass (default 50%).
    pass_mark         = models.PositiveSmallIntegerField(
        default=50, help_text='Percentage required to pass, e.g. 50 for 50%.')
    created_at        = models.DateTimeField(auto_now_add=True)

    @property
    def status(self):
        return 'Done' if self.date < timezone.now().date() else 'Due'

    @property
    def is_timed(self):
        return bool(self.duration_minutes and self.duration_minutes > 0)

    @property
    def total_allowed_minutes(self):
        """Main duration plus extra time — 0 when the paper is untimed."""
        if not self.is_timed:
            return 0
        return self.duration_minutes + (self.extra_minutes or 0)

    def __str__(self):
        return self.name


class TuitionLiveClass(models.Model):
    """A live (synchronous) tuition class.

    Every class gets a unique La Suite Meet room so tutors can hold real-time
    video classes with students — audio, video, screen sharing and chat —
    straight from the tuition room.
    """

    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("live", "Live"),
        ("ended", "Ended"),
        ("cancelled", "Cancelled"),
    ]

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="tuition_live_classes")
    subject = models.ForeignKey(
        "TuitionRoomSubject", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="live_classes")
    teacher = models.ForeignKey(
        "TuitionRoomTeacher", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="live_classes")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    date = models.DateField()
    start_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    room_name = models.SlugField(max_length=120, unique=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="scheduled")
    students = models.ManyToManyField(
        "TuitionRoomStudent", blank=True, related_name="live_classes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-start_time"]

    def __str__(self):
        return self.title

    @property
    def end_time(self):
        from datetime import datetime, timedelta
        start = datetime.combine(self.date, self.start_time)
        return (start + timedelta(minutes=self.duration_minutes)).time()

    @property
    def is_live(self):
        from datetime import datetime
        now = datetime.now()
        start = datetime.combine(self.date, self.start_time)
        end = datetime.combine(self.date, self.end_time)
        return self.status == "live" or (
            self.status == "scheduled" and start <= now <= end)

    @property
    def status_display(self):
        if self.is_live:
            return "Live"
        if self.status == "cancelled":
            return "Cancelled"
        if self.status == "ended":
            return "Ended"
        return "Scheduled"


class TuitionRoomQuestion(models.Model):
    TYPE_CHOICES = [('mcq', 'Multiple Choice'), ('short', 'Short Answer')]

    assessment     = models.ForeignKey(TuitionRoomAssessment, on_delete=models.CASCADE,
                                       related_name='questions')
    question_text  = models.TextField()
    question_type  = models.CharField(max_length=10, choices=TYPE_CHOICES, default='mcq')
    marks          = models.PositiveIntegerField(default=1)
    choice_a       = models.CharField(max_length=400, blank=True)
    choice_b       = models.CharField(max_length=400, blank=True)
    choice_c       = models.CharField(max_length=400, blank=True)
    choice_d       = models.CharField(max_length=400, blank=True)
    correct_answer = models.CharField(max_length=400, blank=True,
                                      help_text='A/B/C/D for MCQ; full text for short answer')

    def __str__(self):
        return f"Q{self.pk}: {self.question_text[:60]}"


class TuitionStudentResult(models.Model):
    assessment   = models.ForeignKey(TuitionRoomAssessment, on_delete=models.CASCADE,
                                     related_name='results')
    student      = models.ForeignKey(TuitionRoomStudent, on_delete=models.CASCADE)
    score        = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    is_absent    = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('assessment', 'student')

    def percent(self):
        """Score as a percentage of the paper's marks, or None if unmarked."""
        total = self.assessment.questions.aggregate(t=Sum('marks'))['t'] or 0
        if not total:
            return None
        return round(float(self.score) / float(total) * 100, 1)

    def passed(self):
        """True/False against the assessment's pass mark; None when unknown."""
        if self.is_absent:
            return False
        pct = self.percent()
        if pct is None:
            return None
        return pct >= (self.assessment.pass_mark or 50)

    def __str__(self):
        return f"{self.student} — {self.assessment}: {self.score}"


class TuitionAssessmentAttempt(models.Model):
    """One student's online sitting of an assessment.

    Created when the student starts the paper, so the timer runs from a
    server-side timestamp (never from the browser) and questions unlock one
    at a time. A submitted or expired attempt is final: the portal will not
    reopen it, and no response can be written after this row leaves
    ``in_progress``.
    """

    STATUS_CHOICES = [
        ('in_progress', 'In progress'),
        ('submitted', 'Submitted'),
        ('expired', 'Time expired'),
    ]

    assessment   = models.ForeignKey(TuitionRoomAssessment, on_delete=models.CASCADE,
                                     related_name='attempts')
    student      = models.ForeignKey(TuitionRoomStudent, on_delete=models.CASCADE,
                                     related_name='assessment_attempts')
    status       = models.CharField(max_length=12, choices=STATUS_CHOICES,
                                    default='in_progress')
    started_at   = models.DateTimeField(auto_now_add=True)
    #: Hard stop (duration + extra time). ``None`` when the paper is untimed.
    expires_at   = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    score        = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    total_marks  = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ('assessment', 'student')
        ordering = ['-started_at']

    def __str__(self):
        return f"{self.student} — {self.assessment} ({self.status})"


class TuitionAssessmentResponse(models.Model):
    """One answer inside an attempt — a chosen letter or written text."""

    attempt     = models.ForeignKey(TuitionAssessmentAttempt, on_delete=models.CASCADE,
                                    related_name='responses')
    question    = models.ForeignKey(TuitionRoomQuestion, on_delete=models.CASCADE,
                                    related_name='responses')
    choice      = models.CharField(max_length=1, blank=True)
    answer_text = models.TextField(blank=True)
    is_correct  = models.BooleanField(default=False)
    awarded     = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    answered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('attempt', 'question')
        ordering = ['question__id']

    def __str__(self):
        return f"{self.attempt} — {self.question_id}"


class TuitionAttendanceRecord(models.Model):
    STATUS_CHOICES = [('Present', 'Present'), ('Absent', 'Absent')]

    student    = models.ForeignKey(TuitionRoomStudent, on_delete=models.CASCADE,
                                   related_name='tuition_attendance')
    session    = models.ForeignKey(TuitionRoomSession, on_delete=models.CASCADE,
                                   related_name='attendance_records')
    date       = models.DateField()
    status     = models.CharField(max_length=10, choices=STATUS_CHOICES, default='Present')
    marked_by  = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('student', 'session', 'date')

    def __str__(self):
        return f"{self.student} — {self.date}: {self.status}"


class TuitionRoomFeeStructure(models.Model):
    session    = models.ForeignKey(TuitionRoomSession, on_delete=models.CASCADE,
                                   related_name='fee_structures')
    item_name  = models.CharField(max_length=200)
    amount     = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.item_name} — KES {self.amount}"


class TuitionRoomPayment(models.Model):
    school     = models.ForeignKey(School, on_delete=models.CASCADE,
                                   related_name='tuition_room_payments')
    student    = models.ForeignKey(TuitionRoomStudent, on_delete=models.CASCADE,
                                   related_name='tuition_payments')
    session    = models.ForeignKey(TuitionRoomSession, on_delete=models.CASCADE,
                                   related_name='tr_payments')
    item       = models.CharField(max_length=200, blank=True)
    amount     = models.DecimalField(max_digits=10, decimal_places=2)
    date_paid  = models.DateField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.student} — KES {self.amount}"


class TuitionTutorPayment(models.Model):
    """What the tuition centre owes a tutor for one delivered session.

    Kept completely separate from :class:`TuitionRoomPayment` (money coming
    *in* from students) and from the school Fees/Invoice ledger — this is
    money going *out* to a tutor, so it needs its own table and its own
    Finance Room tab.

    Lifecycle (driven by the tuition admin, never by the tutor):

    1. Admin sets the amount for a session → ``is_taught`` stays ``False``
       and the tutor sees nothing yet.
    2. Admin marks the session taught → ``is_taught`` flips on, ``taught_at``
       is stamped and the amount appears on that tutor's dashboard.
    3. Admin pays out → ``is_paid`` flips on, ``paid_at`` is stamped.

    One row per (session, tutor): the amount is a property of that session,
    not an accumulating list of adjustments.
    """
    school = models.ForeignKey(School, on_delete=models.CASCADE,
                               related_name='tuition_tutor_payments')
    teacher = models.ForeignKey('TuitionRoomTeacher', on_delete=models.CASCADE,
                                related_name='tutor_payments')
    session = models.ForeignKey(TuitionRoomSession, on_delete=models.CASCADE,
                                related_name='tutor_payments')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    note = models.CharField(max_length=200, blank=True)

    is_taught = models.BooleanField(default=False)
    taught_at = models.DateTimeField(null=True, blank=True)
    is_paid = models.BooleanField(default=False)
    paid_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['session', 'teacher'],
                name='tr_tutor_pay_one_per_session'),
        ]

    @property
    def status(self):
        if self.is_paid:
            return 'paid'
        if self.is_taught:
            return 'taught'
        return 'pending'

    @property
    def status_display(self):
        return {'paid': 'Paid', 'taught': 'Taught — due',
                'pending': 'Not taught yet'}[self.status]

    def __str__(self):
        return f"{self.teacher} — KES {self.amount} ({self.status})"


class TuitionTeacherAccess(models.Model):
    """Per-teacher section access for the Tuition Room."""
    teacher        = models.OneToOneField(TuitionRoomTeacher, on_delete=models.CASCADE,
                                          related_name='access')
    can_subjects   = models.BooleanField(default=False)
    can_teachers   = models.BooleanField(default=False)
    can_sessions   = models.BooleanField(default=False)
    can_students   = models.BooleanField(default=False)
    can_assessment = models.BooleanField(default=False)
    can_timetable  = models.BooleanField(default=False)
    can_attendance = models.BooleanField(default=False)
    can_finance    = models.BooleanField(default=False)
    can_admin      = models.BooleanField(default=False)
    can_analytics  = models.BooleanField(default=False)

    def __str__(self):
        return f"Access: {self.teacher}"


# =========================================================
# TUITION ROOM - PHASE 1 (portals, notification log)
# =========================================================
class TuitionStudentUserLink(models.Model):
    """Links Tuition Room students to portal accounts.

    Two link kinds on one row:
    - ``parent``       - a role=parent User who may see this student's data.
    - ``student_user`` - the role=student User that IS this tuition student
      (provisioned by the tuition admin for standalone centers).

    Reuses the existing User table - no parallel auth system.
    """
    tuition_student = models.ForeignKey(
        "TuitionRoomStudent", on_delete=models.CASCADE, related_name="user_links")
    parent = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
        related_name="tuition_children_links")
    student_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
        related_name="tuition_self_link")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_tuition_links")
    # The generated portal password, kept so the tuition admin can read it
    # beside the username and relay it at any time. Blank for links made
    # before this field existed (only the hash is known for those).
    provisioned_password = models.CharField(max_length=128, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tuition_student", "parent"],
                condition=Q(parent__isnull=False),
                name="uniq_tuition_student_parent",
            ),
        ]

    def __str__(self):
        target = self.parent or self.student_user
        return f"{self.tuition_student} <-> {target}"


class TuitionNotification(models.Model):
    """Unified notification log for the Tuition Room.

    Every reminder, invoice, payment and progress event lands here with its
    recipient, channel and delivery status, so parents/students see a
    Notifications tab and admins get an auditable log with CSV export.
    """
    RECIPIENT_TYPES = [
        ("parent", "Parent"),
        ("student", "Student"),
        ("teacher", "Teacher"),
        ("admin", "Admin"),
    ]
    CHANNELS = [
        ("in_app", "In-App"),
        ("email", "Email"),
        ("sms", "SMS"),
    ]
    TYPES = [
        ("reminder", "Session Reminder"),
        ("invoice", "Invoice"),
        ("payment", "Payment"),
        ("progress", "Progress Report"),
        ("import", "Import"),
        ("system", "System"),
    ]
    STATUS = [
        ("queued", "Queued"),
        ("sent", "Sent"),
        ("failed", "Failed"),
    ]

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="tuition_notifications")
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
        related_name="tuition_notifications")
    recipient_type = models.CharField(max_length=12, choices=RECIPIENT_TYPES, default="admin")
    channel = models.CharField(max_length=10, choices=CHANNELS, default="in_app")
    ntype = models.CharField(max_length=12, choices=TYPES, default="system")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="sent")
    sent_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=255, blank=True)
    # dedup key so the 24h/1h reminders never double-send
    dedup_key = models.CharField(max_length=120, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["school", "-created_at"]),
            models.Index(fields=["recipient", "-created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["dedup_key"],
                condition=~Q(dedup_key=""),
                name="uniq_tuition_notification_dedup",
            ),
        ]

    def mark_sent(self):
        self.status = "sent"
        self.sent_at = timezone.now()
        self.save(update_fields=["status", "sent_at"])

    def mark_read(self):
        self.read_at = timezone.now()
        self.save(update_fields=["read_at"])

    def __str__(self):
        return f"[{self.channel}/{self.ntype}] {self.title} -> {self.recipient or self.recipient_type}"


class TuitionReminderOptOut(models.Model):
    """Parents may opt out of the 24h reminder (1h reminder is mandatory)."""
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="tuition_reminder_optouts")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tuition_reminder_optouts")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["school", "user"], name="uniq_tuition_optout")
        ]

    def __str__(self):
        return f"opt-out: {self.user}"


class TuitionEntitlement(models.Model):
    """Product-level entitlement for Tuition Management (one row per school).

    This is deliberately SEPARATE from ``SchoolSubscription`` (the platform
    subscription): a school does not get Tuition Management merely because it
    has a general EduData Hub subscription, and a tuition-only customer does
    not need one. Only the Control Tower creates or changes these rows, every
    change is written to the audit log, and no migration backfills them.

    Legacy rule when NO row exists (grandfathering — see tuition_auth):
    full-school tenants keep access while the ``SchoolFeatureAccess.tuition``
    module flag is on and their platform subscription is not explicitly
    expired; tuition-only tenants keep access (they bought only this product).
    """
    STATUS_CHOICES = [
        ("active", "Active"),
        ("trial", "Trial"),
        ("suspended", "Suspended"),
        ("expired", "Expired"),
        ("disabled", "Not enabled"),
    ]
    PLAN_CHOICES = [
        ("basic", "Basic"),
        ("standard", "Standard"),
        ("premium", "Premium"),
    ]

    school = models.OneToOneField(
        School, on_delete=models.CASCADE, related_name="tuition_entitlement")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="disabled")
    plan = models.CharField(max_length=12, choices=PLAN_CHOICES, default="standard")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="tuition_entitlements_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Tuition entitlement"
        verbose_name_plural = "Tuition entitlements"

    def is_unexpired(self):
        if not self.end_date:
            return True
        return self.end_date >= timezone.localdate()

    def effective_status(self):
        """Status after applying the end date (no grace period policy)."""
        if self.status in ("active", "trial") and not self.is_unexpired():
            return "expired"
        return self.status

    def allows_access(self):
        return self.effective_status() in ("active", "trial")

    def __str__(self):
        return f"{self.school}: {self.effective_status()} ({self.plan})"


# =========================================================
# STAFF MANAGEMENT (School staff registry with documents)
# =========================================================
class StaffRecord(models.Model):
    """A school staff member with their role and supporting documents.

    Scoped to School so each school in the multi-tenant system keeps its
    own staff records and cannot see another school's data.
    """

    ROLE_CHOICES = [
        ("Teacher", "Teacher"),
        ("Accountant", "Accountant"),
        ("Support Staff", "Support Staff"),
        ("Store Manager", "Store Manager"),
        ("School Chef", "School Chef"),
        ("Herdsman", "Herdsman"),
        ("Mentor", "Mentor"),
        ("Secretary", "Secretary"),
    ]

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE,
        related_name="staff_records"
    )

    # When a Teacher exists, they automatically appear as staff (role
    # "Teacher"). Null for manually-added staff records.
    teacher = models.OneToOneField(
        "Teacher",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_record"
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_record",
    )

    name = models.CharField(max_length=255)

    role = models.CharField(
        max_length=50,
        choices=ROLE_CHOICES
    )

    # A person can hold more than one responsibility (e.g. Teacher + Mentor).
    # The primary `role` still drives the main dashboard/permission preset;
    # these are additive roles shown across the directory, profile and edits.
    additional_roles = models.JSONField(default=list, blank=True)

    # Named department shared with HR & Payroll. Kept on the staff record so
    # teachers (who have a linked StaffRecord) and non-teaching staff use the
    # same source of truth.
    department = models.ForeignKey(
        "StaffDepartment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_members",
    )

    email = models.EmailField(null=True, blank=True)

    phone = models.CharField(
        max_length=30,
        null=True,
        blank=True
    )

    national_id = models.CharField(
        max_length=30,
        null=True,
        blank=True,
        verbose_name="National ID Number"
    )

    # Payroll reference number used by HR & Payroll (contracts, payslips,
    # advances). Unique per school; teachers get one auto-assigned from
    # their staff record sync when left blank.
    payroll_number = models.CharField(
        max_length=30,
        null=True,
        blank=True,
        verbose_name="Payroll Number"
    )

    # Uploaded documents (PDF/image). Both optional at creation time.
    police_clearance = models.FileField(
        upload_to="staff_documents/police_clearance/",
        null=True,
        blank=True,
        verbose_name="Police Clearance Certificate"
    )

    national_id_file = models.FileField(
        upload_to="staff_documents/national_id/",
        null=True,
        blank=True,
        verbose_name="National ID Document"
    )

    # Profile picture shown in the Teachers & Staff directory tables
    # (uploaded via the Add Staff modal or the teacher's record).
    photo = models.ImageField(
        upload_to="staff_photos/",
        null=True,
        blank=True,
        verbose_name="Profile Picture"
    )

    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    @property
    def additional_role_labels(self):
        labels = dict(self.ROLE_CHOICES)
        return [labels.get(value, value) for value in (self.additional_roles or [])]

    @property
    def all_role_labels(self):
        labels = [self.get_role_display()]
        labels.extend(r for r in self.additional_role_labels if r not in labels)
        return labels

    def __str__(self):
        return f"{self.name} ({self.get_role_display()})"


# =========================================================
# TEACHERS ARE STAFF AUTOMATICALLY
# =========================================================
def _teacher_staff_defaults(teacher):
    """Default StaffRecord fields derived from a Teacher record."""
    name = (teacher.full_name or "").strip() or None
    if not name and teacher.user_id:
        name = (teacher.user.get_full_name() or "").strip() or teacher.user.username
    return {
        "name": name or f"Teacher {teacher.pk}",
        "role": "Teacher",
        "email": teacher.email,
        "user": teacher.user,
        "photo": teacher.photo,
    }


def _apply_teacher_staff_defaults(rec, teacher):
    """Keep an existing teacher-linked staff record's name/email in sync
    (the admin's role choice is respected after creation)."""
    defaults = _teacher_staff_defaults(teacher)
    update_fields = []
    for field in ("name", "email", "user"):
        if defaults[field] is not None and getattr(rec, field) != defaults[field]:
            setattr(rec, field, defaults[field])
            update_fields.append(field)
    # Photos flow one way: a teacher's Add-Teacher photo fills an empty
    # staff photo but never overwrites one chosen on the staff record.
    # The file is copied (not referenced) so deleting one record never
    # removes the other's picture.
    if teacher.photo and not rec.photo:
        import os

        from django.core.files.base import File

        with teacher.photo.open("rb") as src:
            rec.photo.save(
                os.path.basename(teacher.photo.name), File(src), save=False
            )
        update_fields.append("photo")
    if update_fields:
        rec.save(update_fields=update_fields)


def sync_teachers_to_staff(school):
    """Backfill: ensure every Teacher of the school has a StaffRecord
    (role 'Teacher') so teachers show up in the staff table.

    Bulk implementation — this runs on HR page loads, so it must stay at
    two queries regardless of staff count (the old per-teacher
    ``get_or_create`` cost ~2 queries + a possible photo file copy for
    EVERY teacher on every request, which is what made the HR pages slow).
    """
    if school is None:
        return 0
    teachers = list(Teacher.objects.filter(school=school).select_related("user"))
    existing = {
        sr.teacher_id: sr
        for sr in StaffRecord.objects.filter(
            school=school, teacher__isnull=False
        ).select_related("user")
    }
    missing = [t for t in teachers if t.pk not in existing]
    if missing:
        StaffRecord.objects.bulk_create([
            StaffRecord(school=school, teacher=t, **_teacher_staff_defaults(t))
            for t in missing
        ])
    for teacher in teachers:
        rec = existing.get(teacher.pk)
        if rec is not None:
            _apply_teacher_staff_defaults(rec, teacher)
    return len(missing)


@receiver(post_save, sender=Teacher)
def sync_teacher_to_staff_record(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    """New/updated teachers appear in the staff registry automatically."""
    if not instance.school_id:
        return
    rec, was_created = StaffRecord.objects.get_or_create(
        school_id=instance.school_id,
        teacher=instance,
        defaults=_teacher_staff_defaults(instance),
    )
    if not was_created:
        _apply_teacher_staff_defaults(rec, instance)


# =========================================================
# STAFF PERMISSIONS (staff + teachers, enforced by admin)
# =========================================================
# =========================================================
# STAFF -> LOGIN USER RESOLUTION (CONTRACTS / LEAVE / PAYROLL)
# =========================================================
def resolve_staff_user(staff):
    """Return the login User behind a StaffRecord.

    Prefers the teacher's linked account, then an existing account matching
    the staff email, and finally provisions a minimal account (unusable
    password) so HR features that key off User (contracts, leave, payroll)
    work for every staff member, including teachers.
    """
    import re as _re
    from django.contrib.auth import get_user_model as _gum
    User = _gum()

    # 1) Teacher-linked record -> the teacher's login account
    if staff.teacher_id:
        teacher = staff.teacher
        if teacher is not None and teacher.user_id:
            return teacher.user

    # 2) Existing account matching the staff email
    if staff.email:
        match = User.objects.filter(email__iexact=staff.email).first()
        if match is not None:
            return match

    # 3) Provision a minimal account (username from email or name).
    #    Idempotent: if a previous call already provisioned an account for
    #    this staff member (no email, derived username), reuse it instead of
    #    creating yet another account on every call.
    base = (staff.email or staff.name or "").strip()
    username = _re.sub(r"[^A-Za-z0-9_.]+", "_", base.split("@")[0]).strip("_")[:30]
    if not username:
        username = f"staff{staff.pk}"
    prior = User.objects.filter(username__iexact=username).first()
    if prior is not None and not prior.email:
        return prior
    candidate, n = username, 1
    while User.objects.filter(username=candidate).exists():
        n += 1
        candidate = f"{username[:28]}_{n}"
    parts = (staff.name or "").strip().split(" ", 1)
    first = parts[0] if parts else ""
    last = parts[1] if len(parts) > 1 else ""
    user = User.objects.create_user(
        username=candidate,
        password=None,
        email=staff.email or "",
        first_name=first or "",
        last_name=last or "",
        is_staff=True,
    )
    # Keep the provisioned account inside the staff member's school so
    # tenant guards recognise the relationship (e.g. a school admin
    # starting a chat with their own staff record) instead of blocking a
    # legitimate same-school recipient.
    if staff.school_id:
        user.school_id = staff.school_id
        user.save(update_fields=["school"])
    return user


class StaffPermission(models.Model):
    """Permissions for a StaffRecord. Teachers are staff automatically, and
    TeacherPermission continues to drive the teacher dashboard sidebar."""

    staff = models.OneToOneField(
        "StaffRecord",
        on_delete=models.CASCADE,
        related_name="staffpermission"
    )

    can_upload_marks = models.BooleanField(default=False)
    can_view_results = models.BooleanField(default=False)
    can_manage_students = models.BooleanField(default=False)
    can_manage_exams = models.BooleanField(default=False)
    can_manage_fees = models.BooleanField(default=False)
    can_view_analytics = models.BooleanField(default=False)
    can_mark_attendance = models.BooleanField(default=False)
    can_view_fee_records = models.BooleanField(default=False)
    can_view_exam_results = models.BooleanField(default=False)
    can_view_teacher_records = models.BooleanField(default=False)
    can_view_attendance_records = models.BooleanField(default=False)
    can_manage_elections = models.BooleanField(default=False)
    can_upload_summary = models.BooleanField(default=False)
    can_add_fee_payment = models.BooleanField(default=False)
    can_log_attendance = models.BooleanField(default=False)
    can_apply_off_duty = models.BooleanField(default=False)

    can_manage_staff = models.BooleanField(default=False)
    can_manage_teachers = models.BooleanField(default=False)
    can_access_library = models.BooleanField(default=False)
    can_view_timetable = models.BooleanField(default=False)
    can_manage_classes = models.BooleanField(default=False)
    can_manage_subjects = models.BooleanField(default=False)
    can_manage_streams = models.BooleanField(default=False)
    can_view_events = models.BooleanField(default=False)
    can_access_alumni = models.BooleanField(default=False)
    can_export_results = models.BooleanField(default=False)
    can_view_teacher_attendance = models.BooleanField(default=False)
    can_manage_accounts = models.BooleanField(default=False)
    can_upload_documents = models.BooleanField(default=False)
    can_manage_tuition = models.BooleanField(default=False)
    can_manage_assets = models.BooleanField(default=False)
    can_manage_hr = models.BooleanField(default=False)
    can_manage_accounting = models.BooleanField(default=False)
    can_manage_accountant = models.BooleanField(default=False)
    can_access_transport = models.BooleanField(default=False)
    can_access_health = models.BooleanField(default=False)
    can_access_communication = models.BooleanField(default=False)
    can_access_erp = models.BooleanField(default=False)
    can_access_sports = models.BooleanField(default=False)
    can_manage_approvals = models.BooleanField(default=False)
    can_access_curriculum = models.BooleanField(default=False)
    can_manage_curriculum = models.BooleanField(default=False)
    can_access_accommodation = models.BooleanField(default=False)
    can_access_discipline = models.BooleanField(default=False)

    def __str__(self):
        return f"Permissions for {self.staff.name}"


@receiver(post_save, sender=StaffRecord)
def create_staff_permission(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    StaffPermission.objects.get_or_create(staff=instance)


def apply_role_permissions(instance):
    """Seed the StaffPermission row from the staff member's directory role.

    An Accountant needs the finance dashboard to actually open, so the
    money permissions are granted when the record is created or when the
    role is changed to Accountant. Other roles keep the admin-managed
    permission matrix untouched.
    """
    if instance.role != "Accountant":
        return
    perm, _ = StaffPermission.objects.get_or_create(staff=instance)
    changed = False
    for field in (
        "can_manage_accountant",   # opens the Accountant dashboard itself
        "can_manage_fees",         # fees tab
        "can_add_fee_payment",     # record payments
        "can_view_fee_records",    # payment history
        "can_manage_accounting",   # accounting tab
    ):
        if not getattr(perm, field, False):
            setattr(perm, field, True)
            changed = True
    if changed:
        perm.save()


# =========================================================================
# TEACHER PORTAL EXTENSIONS (additive — no existing model touched)
# =========================================================================

class MaterialDownloadLog(models.Model):
    """Engagement tracker: a teacher viewed/downloaded a scheme/lesson/memo."""

    # Per-school audit support (backfilled from teacher.school in 0072).
    school = models.ForeignKey(
        School, on_delete=models.CASCADE, null=True, blank=True,
        related_name="material_download_logs",
    )
    teacher = models.ForeignKey(
        "User", on_delete=models.CASCADE, related_name="material_downloads"
    )
    material_kind = models.CharField(max_length=20)  # scheme | lesson | memo
    material_id = models.PositiveIntegerField()
    title = models.CharField(max_length=255, blank=True)
    downloaded_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-downloaded_at"]

    def __str__(self):
        return f"{self.teacher.username} → {self.material_kind}#{self.material_id}"


class MemoReadReceipt(models.Model):
    """Auto-marked when a teacher views a memo (Learning Material → Memos tab)."""

    memo = models.ForeignKey(
        LearningMaterial, on_delete=models.CASCADE, related_name="read_receipts"
    )
    teacher = models.ForeignKey(
        "User", on_delete=models.CASCADE, related_name="memo_receipts"
    )
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("memo", "teacher")]

    def __str__(self):
        return f"{self.teacher.username} read memo#{self.memo_id}"


class MarkEntry(models.Model):
    """One student's score in the structured marks-entry workflow.

    Lifecycle: draft → submitted (locked) → approved / returned.
    Approved marks are visible to every teacher assigned to the subject/class.
    """

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("submitted", "Submitted for Approval"),
        ("approved", "Approved"),
        ("returned", "Returned for Correction"),
    ]

    teacher = models.ForeignKey(
        "User", on_delete=models.CASCADE, related_name="mark_entries"
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="mark_entries"
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="mark_entries"
    )
    school_class = models.ForeignKey(
        SchoolClass, on_delete=models.CASCADE, related_name="mark_entries"
    )
    exam = models.ForeignKey(
        Exam, on_delete=models.CASCADE, related_name="mark_entries"
    )
    score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    grade = models.CharField(max_length=10, blank=True)
    remark = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="draft", db_index=True)
    batch = models.ForeignKey(
        "MarkEntryBatch", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="entries",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="mark_entries_approved",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__name"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["school_class", "exam", "subject"]),
        ]
        unique_together = [("student", "subject", "exam")]

    def __str__(self):
        return f"{self.student} · {self.subject} · {self.exam} · {self.score}"


class MarkEntryBatch(models.Model):
    """Groups one (class + exam + subject) submission for approval."""

    STATUS_CHOICES = MarkEntry.STATUS_CHOICES

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="mark_batches")
    teacher = models.ForeignKey(
        "User", on_delete=models.CASCADE, related_name="mark_batches"
    )
    school_class = models.ForeignKey(
        SchoolClass, on_delete=models.CASCADE, related_name="mark_batches"
    )
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="mark_batches")
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name="mark_batches")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="draft", db_index=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="mark_batches_approved",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status"])]
        unique_together = [("school_class", "exam", "subject")]

    def __str__(self):
        return f"{self.school_class} · {self.exam} · {self.subject} ({self.status})"


class ResultPublication(models.Model):
    """Immutable-once-published gate between approved marks and the portals."""

    STATUS_CHOICES = [
        ("published", "Published"),
        ("unpublished", "Unpublished"),
    ]

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="result_publications")
    school_class = models.ForeignKey(
        SchoolClass, on_delete=models.CASCADE, related_name="result_publications"
    )
    term = models.CharField(max_length=30, blank=True)
    year = models.PositiveIntegerField(default=2026)
    exam = models.ForeignKey(
        Exam, on_delete=models.SET_NULL, null=True, blank=True, related_name="result_publications"
    )
    published_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, related_name="result_publications_made"
    )
    published_at = models.DateTimeField(auto_now_add=True, db_index=True)
    unpublished_by = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="result_publications_revoked",
    )
    unpublished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="published")

    class Meta:
        ordering = ["-published_at"]
        indexes = [models.Index(fields=["school", "status"])]

    def __str__(self):
        return f"{self.school_class} · {self.term} {self.year} ({self.status})"

    @classmethod
    def is_published(cls, school, school_class, exam=None):
        """True when the latest publication for this class is live."""
        qs = cls.objects.filter(school=school, school_class=school_class)
        if exam is not None:
            qs = qs.filter(exam=exam)
        latest = qs.first()
        return bool(latest and latest.status == "published")


class ResultNotification(models.Model):
    """One outbound result-publish notification (batched + retryable)."""

    CHANNEL_CHOICES = [("sms", "SMS"), ("email", "Email"), ("in_app", "In-App")]
    STATUS_CHOICES = [
        ("pending", "Pending"), ("sent", "Sent"),
        ("failed", "Failed"), ("skipped", "Skipped — no contact info"),
    ]

    publication = models.ForeignKey(
        ResultPublication, on_delete=models.CASCADE, related_name="notifications"
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="result_notifications"
    )
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    recipient_label = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="pending", db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-sent_at", "id"]
        indexes = [models.Index(fields=["status"])]

    def __str__(self):
        return f"{self.student} · {self.channel} · {self.status}"


class ModuleAccessLog(models.Model):
    """Analytics for the lock/upgrade funnel (Part 8)."""

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="module_access_logs")
    user = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True, related_name="module_access_logs"
    )
    module_clicked = models.CharField(max_length=60)
    was_locked = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.module_clicked} locked={self.was_locked}"


class BackupLog(models.Model):
    """Audit trail for automated database backups (local filesystem)."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    filename = models.CharField(max_length=255)
    size_bytes = models.PositiveBigIntegerField(default=0)
    status = models.CharField(
        max_length=10, choices=[("success", "Success"), ("failed", "Failed")]
    )
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.filename} · {self.status}"


class PasswordResetLog(models.Model):
    """Every portal password-reset request, for audit and rate auditing."""

    requested_at = models.DateTimeField(auto_now_add=True, db_index=True)
    identifier = models.CharField(
        max_length=255, blank=True,
        help_text="Email or username as typed (never the password).",
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user = models.ForeignKey(
        "User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="password_reset_logs",
    )
    matched = models.BooleanField(
        default=False, help_text="Whether the identifier matched an account."
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-requested_at"]

    def __str__(self):
        return f"{self.identifier} matched={self.matched}"


# =========================================================
# TUITION CERTIFICATES (tenant-branded, verifiable, revocable)
#
# The institution logo is School.logo (one upload per tenant, shared with
# the rest of the product); the rows below add only the certificate-facing
# pieces so a standalone centre can brand its own certificates without
# touching another tenant's records.
# =========================================================
class TuitionCertificateBranding(models.Model):
    """Certificate branding for exactly one tuition tenant."""

    school = models.OneToOneField(
        School, on_delete=models.CASCADE, related_name="certificate_branding")
    tagline = models.CharField(max_length=160, blank=True)
    location = models.CharField(max_length=160, blank=True)
    certificate_prefix = models.CharField(
        max_length=12, blank=True,
        help_text="Serial prefix, e.g. BFC. Blank = derived from the institution name.")
    signatory1_name = models.CharField(max_length=120, blank=True)
    signatory1_designation = models.CharField(
        max_length=120, blank=True, default="Head of Tuition")
    signatory2_name = models.CharField(max_length=120, blank=True)
    signatory2_designation = models.CharField(max_length=120, blank=True)
    signature1 = models.ImageField(
        upload_to="tuition_cert_signatures/", null=True, blank=True)
    signature2 = models.ImageField(
        upload_to="tuition_cert_signatures/", null=True, blank=True)
    seal = models.ImageField(upload_to="tuition_cert_seals/", null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="certificate_branding_updates")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Tuition certificate branding"

    def __str__(self):
        return f"Certificate branding — {self.school.name}"


class TuitionCertificateType(models.Model):
    """A tenant-managed certificate type (Achievement, Completion, …)."""

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="certificate_types")
    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = ("school", "name")

    def __str__(self):
        return self.name


class TuitionCertificateSequence(models.Model):
    """Per-tenant, per-year serial counter.

    Rows are locked with ``select_for_update`` during allocation so two
    simultaneous issuances can never draw the same number.
    """

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="certificate_sequences")
    year = models.PositiveIntegerField()
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("school", "year")

    def __str__(self):
        return f"{self.school.name} {self.year}: {self.last_value}"


class TuitionCertificate(models.Model):
    """One issued certificate.

    Issued rows are never deleted as an ordinary action: revocation flips
    ``status`` and keeps the serial, the issuance record and the audit
    trail so a number is never silently reused.
    """

    STATUS_CHOICES = [
        ("issued", "Issued"),
        ("revoked", "Revoked"),
    ]

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="tuition_certificates")
    student = models.ForeignKey(
        TuitionRoomStudent, on_delete=models.CASCADE, related_name="certificates")
    student_name = models.CharField(max_length=150)          # snapshot
    certificate_type = models.ForeignKey(
        TuitionCertificateType, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="certificates")
    certificate_type_name = models.CharField(max_length=80)  # snapshot
    subject = models.ForeignKey(
        TuitionRoomSubject, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="certificates")
    subject_name = models.CharField(max_length=120)          # snapshot / programme
    achievement_statement = models.TextField(blank=True)
    award_date = models.DateField()
    serial = models.CharField(max_length=40, unique=True)
    verification_ref = models.CharField(max_length=64, unique=True, db_index=True)
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default="issued", db_index=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="issued_tuition_certificates")
    issued_at = models.DateTimeField(auto_now_add=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="revoked_tuition_certificates")
    revoked_at = models.DateTimeField(null=True, blank=True)
    revocation_reason = models.TextField(blank=True)
    # Institution name/logo/tagline/signatories captured at issuance, so a
    # later branding change never rewrites an already-issued certificate.
    branding_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-issued_at"]
        indexes = [
            models.Index(fields=["school", "status"]),
            models.Index(fields=["school", "award_date"]),
        ]

    def __str__(self):
        return f"{self.serial} — {self.student_name}"

    @property
    def is_revoked(self):
        return self.status == "revoked"


# ══════════════════════════════════════════════════════════════════════════
# OFFERS, PROMOTIONS & SCHOOL ELIGIBILITY ENGINE
#
# Commercial layer on top of the existing plan catalog, subscriptions and
# invoices. It never changes a plan price, a payment callback or the
# subscription activation flow: campaigns only describe a promotion, and an
# eligibility snapshot records which existing schools qualified and why.
# ══════════════════════════════════════════════════════════════════════════


class OfferCampaign(models.Model):
    """A promotional campaign with rules, audience and publication lifecycle."""

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("conditions", "Conditions configured"),
        ("evaluated", "Eligibility evaluated"),
        ("reviewed", "Audience reviewed"),
        ("submitted", "Submitted for approval"),
        ("approved", "Approved"),
        ("scheduled", "Scheduled"),
        ("active", "Active"),
        ("expired", "Expired"),
        ("archived", "Archived"),
    ]
    DISCOUNT_TYPES = [
        ("percentage", "Percentage discount"),
        ("fixed", "Fixed monetary discount"),
        ("fixed_price", "Promotional fixed price"),
        ("free_extension", "Free subscription extension"),
        ("trial_extension", "Trial extension"),
        ("renewal", "Renewal discount"),
        ("upgrade", "Upgrade discount"),
        ("bundle", "Bundle promotion"),
    ]
    CATEGORIES = [
        ("acquisition", "New customer acquisition"),
        ("renewal", "Renewal drive"),
        ("upgrade", "Product upgrade"),
        ("winback", "Win-back"),
        ("bundle", "Bundle"),
        ("seasonal", "Seasonal"),
        ("loyalty", "Loyalty"),
    ]
    AUDIENCE_MODES = [
        ("automatic", "Automatic — every school that meets the rules"),
        ("selected", "Selected — only the reviewed eligible schools"),
        ("dynamic", "Dynamic — re-checked whenever the campaign runs"),
    ]
    PRODUCT_SCOPES = [
        ("any", "Any product"),
        ("school", "EduData Hub School Administration"),
        ("tuition", "Tuition Management"),
        ("edusport", "EduSport"),
    ]
    LOGIC_CHOICES = [("all", "All groups must match (AND)"),
                     ("any", "Any group may match (OR)")]

    name = models.CharField(max_length=160)
    reference = models.CharField(max_length=60, blank=True, default="")
    code = models.CharField(max_length=40, unique=True)
    description = models.TextField(blank=True, default="")
    terms = models.TextField(blank=True, default="")
    category = models.CharField(max_length=20, choices=CATEGORIES, default="acquisition")
    banner = models.ImageField(upload_to="offer_banners/", null=True, blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES,
                              default="draft", db_index=True)
    audience_mode = models.CharField(max_length=20, choices=AUDIENCE_MODES,
                                     default="automatic")
    product_scope = models.CharField(max_length=20, choices=PRODUCT_SCOPES,
                                     default="any")

    discount_type = models.CharField(max_length=20, choices=DISCOUNT_TYPES,
                                     default="percentage")
    discount_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    max_discount_amount = models.DecimalField(max_digits=12, decimal_places=2,
                                              default=0,
                                              help_text="0 = no cap")
    min_purchase = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    max_redemptions = models.IntegerField(default=0, help_text="0 = unlimited")
    per_school_limit = models.IntegerField(default=1)
    first_period_only = models.BooleanField(default=True)
    allow_stacking = models.BooleanField(default=False)

    plans = models.ManyToManyField("SubscriptionPlan", blank=True,
                                   related_name="offer_campaigns")
    billing_cycle = models.CharField(max_length=20, blank=True, default="")
    starts_at = models.DateField(null=True, blank=True)
    ends_at = models.DateField(null=True, blank=True)

    rule_logic = models.CharField(max_length=3, choices=LOGIC_CHOICES, default="all")
    rule_version = models.IntegerField(default=1)

    notification_subject = models.CharField(max_length=200, blank=True, default="")
    notification_message = models.TextField(blank=True, default="")
    notifications_sent_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True,
                                   related_name="offer_campaigns_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "-created_at"],
                         name="offercamp_status_created_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"

    # ---- lifecycle helpers -------------------------------------------------
    @property
    def is_expired(self):
        from django.utils import timezone as _tz
        return bool(self.ends_at and self.ends_at < _tz.localdate())

    @property
    def is_live(self):
        from django.utils import timezone as _tz
        today = _tz.localdate()
        if self.status not in ("active", "scheduled"):
            return False
        if self.starts_at and self.starts_at > today:
            return False
        if self.ends_at and self.ends_at < today:
            return False
        return True

    @property
    def status_label(self):
        if self.is_expired and self.status in ("active", "scheduled", "approved"):
            return "Expired"
        return self.get_status_display()

    def effective_status(self):
        if self.is_expired and self.status in ("active", "scheduled", "approved"):
            return "expired"
        return self.status

    @property
    def status_class(self):
        return {
            "active": "ok", "approved": "ok", "scheduled": "info",
            "expired": "muted", "archived": "muted", "submitted": "warn",
            "reviewed": "info", "evaluated": "info", "conditions": "warn",
        }.get(self.effective_status(), "neutral")

    def plan_list(self):
        return list(self.plans.all())

    def plan_price(self):
        """Lowest plan price this campaign applies to (0 when no plan is picked)."""
        prices = [p.price for p in self.plans.all()]
        return min(prices) if prices else 0

    def price_quote(self, plan_price):
        """Return (original, discount, final) for a plan price. Server-side only."""
        from decimal import Decimal, ROUND_HALF_UP
        original = Decimal(plan_price or 0)
        value = Decimal(self.discount_value or 0)
        if original <= 0:
            return original, Decimal("0"), original
        if self.discount_type == "percentage" or self.discount_type in (
                "renewal", "upgrade", "bundle"):
            discount = original * value / Decimal("100")
        elif self.discount_type == "fixed":
            discount = value
        elif self.discount_type == "fixed_price":
            discount = original - value
        elif self.discount_type in ("free_extension", "trial_extension"):
            discount = original
        else:
            discount = Decimal("0")
        cap = Decimal(self.max_discount_amount or 0)
        if cap > 0 and discount > cap:
            discount = cap
        if discount < 0:
            discount = Decimal("0")
        if discount > original:
            discount = original
        discount = discount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        final = (original - discount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return original, discount, final

    def discount_label(self):
        from decimal import Decimal
        value = Decimal(self.discount_value or 0)
        if self.discount_type == "percentage":
            return f"{value.normalize()}% off"
        if self.discount_type == "fixed":
            return f"KES {value:,.0f} off"
        if self.discount_type == "fixed_price":
            return f"KES {value:,.0f} promo price"
        if self.discount_type == "free_extension":
            return "Free subscription extension"
        if self.discount_type == "trial_extension":
            return "Trial extension"
        if self.discount_type == "renewal":
            return f"{value.normalize()}% renewal discount"
        if self.discount_type == "upgrade":
            return f"{value.normalize()}% upgrade discount"
        if self.discount_type == "bundle":
            return f"{value.normalize()}% bundle discount"
        return self.get_discount_type_display()


class OfferRule(models.Model):
    """One condition in a campaign's rule tree, grouped for AND/OR logic."""

    FIELDS = [
        ("school_name", "School name"),
        ("school_code", "School code"),
        ("tenant_mode", "Organisation type"),
        ("school_status", "School status"),
        ("school_age_days", "Days since registration"),
        ("plan_name", "Current subscription plan"),
        ("subscription_status", "Subscription status"),
        ("subscription_ends_within", "Subscription expires within (days)"),
        ("subscription_starts_within", "Subscription started within (days)"),
        ("billing_cycle", "Billing cycle"),
        ("has_subscription", "Has a subscription record"),
        ("outstanding_invoices", "Outstanding invoice count"),
        ("has_successful_payment", "Has a verified subscription payment"),
        ("product_adoption", "Product adoption"),
        ("uses_module", "Module enabled for the school"),
        ("is_new_customer", "New customer (no paid subscription yet)"),
        ("previously_expired", "Previously expired subscription"),
        ("prior_redemptions", "Previous offer redemptions"),
        ("student_count", "Student count"),
    ]
    OPERATORS = [
        ("eq", "equals"),
        ("ne", "does not equal"),
        ("contains", "contains"),
        ("in", "is any of"),
        ("gte", "is at least"),
        ("lte", "is at most"),
        ("is_true", "is true"),
        ("is_false", "is false"),
    ]

    campaign = models.ForeignKey(OfferCampaign, on_delete=models.CASCADE,
                                 related_name="rules")
    group_no = models.IntegerField(default=1)
    field = models.CharField(max_length=40, choices=FIELDS)
    operator = models.CharField(max_length=12, choices=OPERATORS, default="eq")
    value = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["group_no", "id"]

    def __str__(self):
        return f"{self.get_field_display()} {self.get_operator_display()} {self.value}"


class OfferEvaluation(models.Model):
    """Immutable-per-version snapshot of one school's eligibility decision."""

    STATUS_CHOICES = [
        ("eligible", "Eligible"),
        ("not_eligible", "Not eligible"),
        ("review", "Review required"),
        ("already_redeemed", "Already redeemed"),
        ("offer_expired", "Offer expired"),
        ("pending", "Pending"),
    ]

    campaign = models.ForeignKey(OfferCampaign, on_delete=models.CASCADE,
                                 related_name="evaluations")
    rule_version = models.IntegerField(default=1)
    school = models.ForeignKey("School", on_delete=models.CASCADE,
                               related_name="offer_evaluations")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES,
                              default="pending", db_index=True)
    reason = models.CharField(max_length=255, blank=True, default="")
    detail = models.JSONField(default=list, blank=True)
    plan_name = models.CharField(max_length=120, blank=True, default="")
    subscription_status = models.CharField(max_length=20, blank=True, default="")
    subscription_expiry = models.DateField(null=True, blank=True)
    plan_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    promo_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    selected = models.BooleanField(default=False, db_index=True)
    exception_reason = models.TextField(blank=True, default="")
    exception_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True,
                                     related_name="offer_exceptions_granted")
    notified_at = models.DateTimeField(null=True, blank=True)
    email_sent_at = models.DateTimeField(null=True, blank=True)
    viewed_at = models.DateTimeField(null=True, blank=True)
    checkout_at = models.DateTimeField(null=True, blank=True)
    evaluated_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        ordering = ["school__name"]
        constraints = [
            models.UniqueConstraint(fields=["campaign", "rule_version", "school"],
                                    name="unique_offer_eval_per_version"),
        ]
        indexes = [
            models.Index(fields=["campaign", "status"],
                         name="offereval_campaign_status_idx"),
        ]

    def __str__(self):
        return f"{self.school} — {self.status}"

    @property
    def status_class(self):
        return {
            "eligible": "ok", "not_eligible": "bad", "review": "warn",
            "already_redeemed": "muted", "offer_expired": "muted",
        }.get(self.status, "neutral")

    def detail_rows(self):
        """Condition results with a template-friendly pass/fail/unknown flag."""
        rows = []
        for d in (self.detail or []):
            passed = d.get("passed")
            rows.append({**d, "state": "pass" if passed is True else
                         "fail" if passed is False else "unknown"})
        return rows


class OfferRedemption(models.Model):
    """A single successful redemption, recorded exactly once per campaign+school."""

    campaign = models.ForeignKey(OfferCampaign, on_delete=models.PROTECT,
                                 related_name="redemptions")
    school = models.ForeignKey("School", on_delete=models.PROTECT,
                               related_name="offer_redemptions")
    evaluation = models.ForeignKey(OfferEvaluation, on_delete=models.SET_NULL,
                                   null=True, blank=True,
                                   related_name="redemptions")
    plan = models.ForeignKey("SubscriptionPlan", on_delete=models.SET_NULL,
                             null=True, blank=True)
    original_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    reference = models.CharField(max_length=60, blank=True, default="")
    redeemed_at = models.DateTimeField(auto_now_add=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True,
                                    related_name="offer_redemptions_recorded")

    class Meta:
        ordering = ["-redeemed_at"]
        constraints = [
            models.UniqueConstraint(fields=["campaign", "school"],
                                    name="unique_redemption_per_school"),
        ]

    def __str__(self):
        return f"{self.campaign.code} · {self.school} · {self.final_amount}"


class OfferClaim(models.Model):
    """A school's request to redeem a Control Tower campaign.

    The claim is the school-side half of the promotions workflow: submitting
    one never changes a subscription or a price. Only an authorised Control
    Tower approval creates an ``OfferBenefit`` (or schedules one).
    """

    STATUS_CHOICES = [
        ("submitted", "Submitted"),
        ("under_review", "Under review"),
        ("info_required", "Additional information required"),
        ("approved", "Approved"),
        ("scheduled", "Scheduled"),
        ("active", "Active"),
        ("rejected", "Rejected"),
        ("withdrawn", "Withdrawn"),
        ("expired", "Expired"),
        ("cancelled", "Cancelled"),
    ]
    ACTIVATION_CHOICES = [
        ("immediate", "Start immediately after approval"),
        ("scheduled", "Start on a chosen date"),
        ("next_renewal", "Apply at next renewal"),
    ]
    OPEN_STATUSES = ("submitted", "under_review", "info_required",
                     "approved", "scheduled", "active")

    reference = models.CharField(max_length=24, unique=True)
    campaign = models.ForeignKey("OfferCampaign", on_delete=models.PROTECT,
                                 related_name="claims")
    school = models.ForeignKey("School", on_delete=models.CASCADE,
                               related_name="offer_claims")
    evaluation = models.ForeignKey("OfferEvaluation", on_delete=models.SET_NULL,
                                   null=True, blank=True,
                                   related_name="claims")
    rule_version = models.IntegerField(default=1)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES,
                              default="submitted", db_index=True)

    activation_method = models.CharField(max_length=20, choices=ACTIVATION_CHOICES,
                                         default="immediate")
    requested_date = models.DateField(null=True, blank=True)
    approved_start_date = models.DateField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)

    plan = models.ForeignKey("SubscriptionPlan", on_delete=models.SET_NULL,
                             null=True, blank=True)
    plan_name = models.CharField(max_length=120, blank=True, default="")
    original_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    school_note = models.TextField(blank=True, default="")
    control_note = models.TextField(blank=True, default="")
    decision_by = models.ForeignKey(settings.AUTH_USER_MODEL,
                                    on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="offer_claim_decisions")
    decided_at = models.DateTimeField(null=True, blank=True)
    info_requested_at = models.DateTimeField(null=True, blank=True)
    reservation_expires_at = models.DateField(null=True, blank=True)

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,
                                   on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="offer_claims_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["campaign", "school"],
                condition=~models.Q(status__in=("rejected", "withdrawn",
                                                "cancelled", "expired")),
                name="unique_open_claim_per_school",
            ),
        ]
        indexes = [
            models.Index(fields=["school", "-created_at"],
                         name="offerclaim_school_created_idx"),
            models.Index(fields=["status", "-created_at"],
                         name="offerclaim_status_created_idx"),
        ]

    def __str__(self):
        return f"{self.reference} — {self.school} / {self.campaign}"

    @property
    def status_class(self):
        return {
            "active": "ok", "approved": "ok", "scheduled": "info",
            "submitted": "warn", "under_review": "warn",
            "info_required": "warn", "rejected": "bad", "expired": "muted",
            "withdrawn": "muted", "cancelled": "muted",
        }.get(self.status, "neutral")

    @property
    def can_withdraw(self):
        return self.status in ("submitted", "under_review", "info_required")

    @property
    def is_pending(self):
        return self.status in ("submitted", "under_review", "info_required")


class OfferBenefit(models.Model):
    """An approved promotional benefit owned by a school."""

    STATE_CHOICES = [
        ("scheduled", "Scheduled"),
        ("active", "Active"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
        ("failed", "Activation failed"),
    ]

    claim = models.OneToOneField("OfferClaim", on_delete=models.CASCADE,
                                 related_name="benefit")
    campaign = models.ForeignKey("OfferCampaign", on_delete=models.PROTECT,
                                 related_name="benefits")
    school = models.ForeignKey("School", on_delete=models.CASCADE,
                               related_name="offer_benefits")
    plan = models.ForeignKey("SubscriptionPlan", on_delete=models.SET_NULL,
                             null=True, blank=True, related_name="offer_benefits")
    state = models.CharField(max_length=12, choices=STATE_CHOICES,
                             default="scheduled", db_index=True)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)
    original_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    promo_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    activated_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-starts_on"]
        constraints = [
            models.UniqueConstraint(fields=["campaign", "school"],
                                    name="one_benefit_per_school_campaign"),
        ]

    def __str__(self):
        return f"{self.school} · {self.campaign.code} · {self.state}"

    @property
    def is_current(self):
        from django.utils import timezone as _tz
        today = _tz.localdate()
        return (self.state == "active" and self.starts_on <= today
                and (self.ends_on is None or self.ends_on >= today))


# =========================================================
# ORGANISATIONS (SCHOOL GROUPS)
# =========================================================
# Additive management layer above the school tenant. Nothing here replaces
# School, SchoolAdmin, TeacherPermission or any per-school model: an
# organisation only decides *which schools a person may act on* and with
# which capability. A standalone school keeps organisation = NULL.
# =========================================================
class Organisation(models.Model):
    """A school group / education organisation.

    Only the Control Tower creates these and attaches schools (spec §3.6).
    ``group_features_enabled=False`` is a per-organisation kill switch: the
    resolver ignores memberships for a disabled organisation, so group routes
    stop working immediately while every school keeps operating normally.
    """

    ORG_TYPES = [
        ("school_group", "School group"),
        ("education_company", "Education company"),
        ("faith_network", "Faith / diocese network"),
        ("ngo", "NGO / foundation"),
        ("other", "Other"),
    ]
    STATUSES = [
        ("active", "Active"),
        ("suspended", "Suspended"),
        ("expired", "Expired"),
        ("closed", "Closed"),
    ]

    name = models.CharField(max_length=255)
    reference = models.CharField(
        max_length=40, unique=True,
        help_text="Short unique reference, e.g. JJEG-001.",
    )
    org_type = models.CharField(
        max_length=24, choices=ORG_TYPES, default="school_group")
    status = models.CharField(
        max_length=12, choices=STATUSES, default="active", db_index=True)

    contact_email = models.EmailField(blank=True, default="")
    contact_phone = models.CharField(max_length=40, blank=True, default="")
    address = models.TextField(blank=True, default="")
    registration_number = models.CharField(max_length=80, blank=True, default="")

    # Plan fields stay deliberately light in Release 1; a full group
    # subscription model arrives with Release 2/3 once approvals land.
    plan_name = models.CharField(max_length=120, blank=True, default="")
    plan_expires_on = models.DateField(null=True, blank=True)

    #: Per-organisation feature flag / kill switch.
    group_features_enabled = models.BooleanField(default=True)

    settings_json = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="organisations_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["status", "name"], name="org_status_name_idx")]

    def __str__(self):
        return f"{self.name} ({self.reference})"

    @property
    def is_active(self):
        return self.status == "active"

    @property
    def features_enabled(self):
        return bool(self.is_active and self.group_features_enabled)


class OrganisationMembership(models.Model):
    """A user's role inside one organisation (one User, several schools).

    School-level membership and permission models are reused untouched: this
    row only grants a *management* capability over the organisation's schools.
    """

    ROLES = [
        ("director", "Group Director"),
        ("finance", "Group Finance Officer"),
        ("hr", "Group HR Manager"),
        ("registrar", "Group Registrar"),
        ("school_admin", "Full delegated admin"),
        ("custom", "Custom bundle"),
        ("member", "Group Member"),
    ]
    STATUSES = [
        ("invited", "Invited"),
        ("active", "Active"),
        ("suspended", "Suspended"),
        ("revoked", "Revoked"),
    ]
    SCOPE_MODES = [
        ("all", "All schools in the organisation"),
        ("selected", "Selected schools only"),
    ]

    organisation = models.ForeignKey(
        Organisation, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="organisation_memberships",
    )
    role = models.CharField(max_length=16, choices=ROLES, default="member")
    status = models.CharField(
        max_length=10, choices=STATUSES, default="active", db_index=True)
    school_scope = models.CharField(
        max_length=10, choices=SCOPE_MODES, default="all")

    #: Only for ``role="custom``: the capability bundle the Director defined.
    #: Never trusted on input — validated as a subset of the granter's own
    #: capabilities by :func:`results.tenant.capabilities_for`.
    custom_capabilities = models.JSONField(default=list, blank=True)

    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="organisation_invites_sent",
    )
    joined_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["organisation__name", "user__username"]
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "user"],
                name="unique_organisation_membership",
            ),
        ]
        indexes = [models.Index(fields=["user", "status"], name="org_member_user_idx")]

    def __str__(self):
        return f"{self.user} · {self.organisation} · {self.get_role_display()}"

    @property
    def is_active(self):
        return self.status == "active"

    def school_ids(self):
        """Schools this membership may act on (scope applied, DB-side)."""
        org_schools = self.organisation.schools.all()
        if self.school_scope == "all":
            return set(org_schools.values_list("id", flat=True))
        return set(
            self.school_scopes.filter(school__organisation_id=self.organisation_id)
            .values_list("school_id", flat=True)
        )


class OrganisationMembershipSchool(models.Model):
    """Explicit school scope for a membership limited to selected schools."""

    membership = models.ForeignKey(
        OrganisationMembership, on_delete=models.CASCADE,
        related_name="school_scopes",
    )
    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="organisation_memberships")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["membership", "school"],
                name="unique_membership_school_scope",
            ),
        ]

    def __str__(self):
        return f"{self.membership_id} → {self.school_id}"


class SchoolKpiSnapshot(models.Model):
    """One school's KPI values for one day, with provenance.

    Release 1 only stores the shape; group screens compute live values and
    label them ``as_of``. Release 3 fills these rows so benchmarks and board
    packs never scan live tables.
    """

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="kpi_snapshots")
    date = models.DateField(db_index=True)
    metrics = models.JSONField(default=dict, blank=True)
    computed_at = models.DateTimeField(auto_now=True)
    source_version = models.CharField(max_length=32, default="v1")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["school", "date"], name="unique_school_kpi_day"
            ),
        ]
        ordering = ["-date"]

    def __str__(self):
        return f"KPIs {self.school_id} @ {self.date}"


class OrganisationPolicy(models.Model):
    """Per-organisation governance settings (spec §8.5, §8.6).

    ``two_person_actions`` stores the actions that need a second approver.
    An empty list means "use the platform defaults"
    (:data:`results.approvals.DEFAULT_TWO_PERSON_ACTIONS`), so a new
    organisation is protected from day one without any setup.
    """

    organisation = models.OneToOneField(
        Organisation, on_delete=models.CASCADE, related_name="policy")
    two_person_actions = models.JSONField(default=list, blank=True)
    #: Waivers at or above this amount need a second approver (0 = every waiver).
    fee_waiver_threshold = models.DecimalField(
        max_digits=12, decimal_places=2, default=0)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="organisation_policies_updated",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Policy · {self.organisation_id}"

    def enabled_two_person_actions(self):
        from .approvals import DEFAULT_TWO_PERSON_ACTIONS

        if not self.two_person_actions:
            return set(DEFAULT_TWO_PERSON_ACTIONS)
        return set(self.two_person_actions)


class ApprovalRequest(models.Model):
    """A second-approval request for a sensitive action (spec §8.5).

    The approver must differ from the requester; both identities, the decision
    and the time are stored. ``object_model``/``object_id`` point at the row
    the action will change, so the inbox can explain exactly what is pending.
    """

    ACTIONS = [
        ("payroll_close", "Close / finalise a payroll run"),
        ("payroll_mark_paid", "Mark a payslip paid"),
        ("staff_bank_change", "Change a staff bank account"),
        ("financial_delete", "Delete a financial record"),
        ("role_grant", "Grant or remove an admin role"),
        ("fee_waiver", "Fee waiver above the threshold"),
    ]
    STATUSES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
        ("executed", "Executed"),
        ("cancelled", "Cancelled"),
    ]

    organisation = models.ForeignKey(
        Organisation, on_delete=models.CASCADE, related_name="approvals")
    school = models.ForeignKey(
        School, on_delete=models.CASCADE, null=True, blank=True,
        related_name="approvals")

    action = models.CharField(max_length=32, choices=ACTIONS)
    object_model = models.CharField(max_length=60, blank=True, default="")
    object_id = models.CharField(max_length=50, blank=True, default="")
    summary = models.CharField(max_length=255, blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name="approvals_requested")
    requested_at = models.DateTimeField(auto_now_add=True)

    status = models.CharField(
        max_length=10, choices=STATUSES, default="pending", db_index=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="approvals_decided")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=255, blank=True, default="")
    executed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-requested_at", "-id"]
        indexes = [
            models.Index(fields=["organisation", "status"],
                         name="approval_org_status_idx"),
            models.Index(fields=["object_model", "object_id"],
                         name="approval_object_idx"),
        ]

    def __str__(self):
        return f"{self.get_action_display()} · {self.status}"


class AccessReview(models.Model):
    """A quarterly review of who still needs group access (spec §8.6)."""

    STATUSES = [("open", "Open"), ("completed", "Completed")]

    organisation = models.ForeignKey(
        Organisation, on_delete=models.CASCADE, related_name="access_reviews")
    period_start = models.DateField()
    period_end = models.DateField()
    label = models.CharField(max_length=40, blank=True, default="")
    status = models.CharField(max_length=10, choices=STATUSES, default="open")
    notes = models.TextField(blank=True, default="")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="access_reviews_created")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-period_start"]
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "period_start"],
                name="unique_access_review_period",
            ),
        ]

    def __str__(self):
        return f"Access review {self.label or self.period_start} · {self.organisation_id}"

    def is_complete(self):
        return not self.items.filter(decision="").exists()


class AccessReviewItem(models.Model):
    """One member's keep/revoke decision inside an access review."""

    DECISIONS = [("", "Not reviewed"), ("keep", "Keep"), ("revoke", "Revoke")]

    review = models.ForeignKey(
        AccessReview, on_delete=models.CASCADE, related_name="items")
    membership = models.ForeignKey(
        OrganisationMembership, on_delete=models.CASCADE,
        related_name="access_review_items")
    decision = models.CharField(max_length=6, choices=DECISIONS, default="",
                                blank=True)
    note = models.CharField(max_length=255, blank=True, default="")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="access_review_decisions")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["membership__user__username"]
        constraints = [
            models.UniqueConstraint(
                fields=["review", "membership"],
                name="unique_access_review_item",
            ),
        ]

    def __str__(self):
        return f"{self.membership_id} · {self.decision or 'pending'}"


# =====================================================================
# Release 3 (Gate 4): group templates, push log and school overrides
# =====================================================================
class GroupTemplate(models.Model):
    """A group-owned template pushed down to the group's own schools.

    One row per (organisation, kind, name). ``payload`` is the versioned,
    human-readable definition the push adapters read; the adapters write into
    the school's *existing* models (FeeStructure, GradingSystem,
    AcademicCalendar), never a parallel copy. ``source_school`` records which
    school a template was captured from, for provenance only.
    """

    KINDS = [
        ("fee_structure", "Fee structure"),
        ("grading_scale", "Grading scale"),
        ("academic_calendar", "Academic calendar"),
        ("report_card", "Report card template"),
    ]
    STATUSES = [("draft", "Draft"), ("published", "Published")]

    organisation = models.ForeignKey(
        Organisation, on_delete=models.CASCADE, related_name="group_templates")
    kind = models.CharField(max_length=24, choices=KINDS, db_index=True)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=10, choices=STATUSES, default="published")

    source_school = models.ForeignKey(
        School, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="group_templates_sourced")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="group_templates_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "kind", "name"],
                name="unique_group_template_name",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.name}"


class GroupTemplatePush(models.Model):
    """The log of what was pushed where (spec §9).

    A preview writes a ``preview`` row too, so the audit trail shows what a
    Director looked at as well as what they applied. ``details`` holds the
    per-row diff result so a failed or skipped school is explainable later.
    """

    MODES = [("preview", "Preview"), ("apply", "Apply")]
    RESULTS = [
        ("previewed", "Previewed"),
        ("applied", "Applied"),
        ("skipped", "Skipped (school override)"),
        ("failed", "Failed"),
    ]

    template = models.ForeignKey(
        GroupTemplate, on_delete=models.CASCADE, related_name="pushes")
    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="group_template_pushes")
    mode = models.CharField(max_length=8, choices=MODES, default="apply")
    result = models.CharField(max_length=10, choices=RESULTS, default="applied")
    summary = models.CharField(max_length=255, blank=True, default="")
    details = models.JSONField(default=dict, blank=True)
    pushed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="group_template_pushes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["template", "school"],
                         name="group_push_template_school_idx"),
        ]

    def __str__(self):
        return f"{self.template_id} → {self.school_id} ({self.result})"


class SchoolTemplateOverride(models.Model):
    """A school's own version of a group template (spec §9).

    Existence of this row means the school has customised that kind, so a
    later push refuses to overwrite it unless the Director explicitly confirms
    the overwrite. For ``report_card`` the payload *is* the school's settings;
    for the other kinds the school's data lives in its own models and this row
    is the "locally customised" marker plus a snapshot of the pushed payload.
    """

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="template_overrides")
    kind = models.CharField(max_length=24, choices=GroupTemplate.KINDS)
    payload = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=255, blank=True, default="")
    source_template = models.ForeignKey(
        GroupTemplate, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="overrides")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="template_overrides_updated")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["school__name", "kind"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "kind"], name="unique_school_template_override"),
        ]

    def __str__(self):
        return f"{self.school_id} · {self.kind} (school override)"
