from django.db import models
from django.contrib.auth.models import AbstractUser, Group, Permission
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.timezone import now
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import date
from django.contrib.auth.models import User

# -----------------------
# SCHOOL
# -----------------------
class School(models.Model):
    name = models.CharField(max_length=255)
    logo = models.ImageField(upload_to="school_logos/", null=True, blank=True)
    address = models.TextField(null=True, blank=True)
    phone = models.CharField(max_length=20, null=True, blank=True)
    email = models.EmailField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)

    # ✅ Add admin relation
    admin = models.ForeignKey("User", on_delete=models.SET_NULL, null=True, blank=True, related_name="schools")

    def __str__(self):
        return self.name








# -----------------------
# CUSTOM USER
# -----------------------
# results/models.py

class User(AbstractUser):
    ROLES = [
        ("ceo", "CEO"),
        ("admin", "School Admin"),
        ("teacher", "Teacher"),
        ("student", "Student"),
    ]

    role = models.CharField(
        max_length=20,
        choices=ROLES,
        default="teacher"
    )
    school = models.ForeignKey("School", on_delete=models.SET_NULL, null=True, blank=True)
    last_activity = models.DateTimeField(null=True, blank=True)

    # ✅ New field for profile picture
    image = models.ImageField(upload_to="profile_pics/", null=True, blank=True)

    # Override reverse accessors to avoid clash with auth.User
    groups = models.ManyToManyField(
        Group,
        related_name="results_user_set",
        blank=True
    )
    user_permissions = models.ManyToManyField(
        Permission,
        related_name="results_user_permissions_set",
        blank=True
    )

    def __str__(self):
        return f"{self.username} ({self.role})"



# -----------------------
# SCHOOL CLASS
# -----------------------
class SchoolClass(models.Model):
    name = models.CharField(max_length=100)
    school = models.ForeignKey("School", on_delete=models.CASCADE, null=True, blank=True)
    teacher = models.ForeignKey("Teacher", on_delete=models.SET_NULL, null=True, blank=True)
    prefect = models.ForeignKey(
        "results.Student",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="prefect_in_classes"
    )

    def __str__(self):
        return f"{self.name} - {self.school.name if self.school else ''}"


# -----------------------
# SCHOOL ADMIN
# -----------------------
class SchoolAdmin(models.Model):
    user = models.OneToOneField("User", on_delete=models.CASCADE)
    school = models.ForeignKey("School", on_delete=models.CASCADE)

    def __str__(self):
        return f"{self.user.username} - {self.school.name}"

class Subject(models.Model):
    name = models.CharField(max_length=100)
    school = models.ForeignKey("School", on_delete=models.CASCADE)

    def __str__(self):
        return self.name


class Teacher(models.Model):
    school = models.ForeignKey("School", on_delete=models.CASCADE)
    full_name = models.CharField(max_length=200, null=True, blank=True)
    email = models.EmailField(unique=True, null=True, blank=True)
    password = models.CharField(max_length=128, null=True, blank=True)
    subjects = models.ManyToManyField("Subject", blank=True)  # ✅ ManyToMany intact

    created_at = models.DateTimeField(auto_now_add=True)
    date_left = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.full_name or 'Unnamed'} - {self.school.name}"


# -----------------------
# TEACHER PERMISSIONS
# -----------------------
class TeacherPermission(models.Model):
    teacher = models.OneToOneField("Teacher", on_delete=models.CASCADE)

    # Core permissions
    can_upload_marks = models.BooleanField(default=False)
    can_view_results = models.BooleanField(default=False)
    can_manage_students = models.BooleanField(default=False)
    can_manage_exams = models.BooleanField(default=False)
    can_view_analytics = models.BooleanField(default=False)
    can_mark_attendance = models.BooleanField(default=False)

    # Extended permissions (matching admin dashboard features)
    can_export_results = models.BooleanField(default=False)
    can_manage_fees = models.BooleanField(default=False)
    can_message_staff = models.BooleanField(default=False)
    can_view_performance = models.BooleanField(default=False)
    can_manage_classes = models.BooleanField(default=False)

    # Extra modules from admin dashboard
    can_view_fee_records = models.BooleanField(default=False)
    can_view_exam_results = models.BooleanField(default=False)
    can_view_teacher_records = models.BooleanField(default=False)
    can_view_attendance_records = models.BooleanField(default=False)
    can_manage_elections = models.BooleanField(default=False)
    can_upload_summary = models.BooleanField(default=False)
    can_add_fee_payment = models.BooleanField(default=False)
    can_log_attendance = models.BooleanField(default=False)
    can_apply_off_duty = models.BooleanField(default=False)

    def __str__(self):
        return f"Permissions - {self.teacher.user.username}"


@receiver(post_save, sender=Teacher)
def create_teacher_permission(sender, instance, created, **kwargs):
    if created:
        TeacherPermission.objects.get_or_create(teacher=instance)


# -----------------------
# STUDENT (only one definition!)


class Student(models.Model):

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE
    )

    student_id = models.CharField(
        max_length=20,
        unique=True
    )

    name = models.CharField(
        max_length=100
    )

    date_of_birth = models.DateField()

    student_class = models.ForeignKey(
        "SchoolClass",
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    # =========================
    # FINANCIAL FIELDS
    # =========================
    fee_due = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    fee_paid = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    # =========================
    # STUDENT STATUS
    # =========================
    prefect_of_class = models.BooleanField(default=False)

    # =========================
    # AUDIT FIELDS
    # =========================
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        null=True,
        blank=True
    )

    # =========================
    # NEW FIELDS (PARENT INFO)
    # =========================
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

    # =========================
    # AUTO DATE JOINED (IMPORTANT)
    # =========================
    date_joined = models.DateTimeField(
        auto_now_add=True,
        null=True,
        blank=True
    )

    def __str__(self):
        return f"{self.name} ({self.student_id})"

# -----------------------
# EXAM
# -----------------------
class Exam(models.Model):
    name = models.CharField(max_length=100)
    year = models.PositiveIntegerField()  # better than IntegerField
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="exams"   # IMPORTANT FIX
    )

    class Meta:
        ordering = ["-year", "name"]
        unique_together = ("name", "year", "school")

    def __str__(self):
        return f"{self.name} ({self.year})"
# -----------------------
# RESULT
# -----------------------
class Result(models.Model):
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE)
    subject = models.ForeignKey("Subject", on_delete=models.CASCADE)
    marks = models.FloatField()
    exam_date = models.DateField()
    exam = models.ForeignKey("Exam", on_delete=models.CASCADE, null=True, blank=True)
    uploaded_by = models.ForeignKey("User", on_delete=models.SET_NULL, null=True, blank=True)
    school = models.ForeignKey("School", on_delete=models.CASCADE)

    def __str__(self):
        return f"{self.student.name} - {self.subject.name}: {self.marks}"


# -----------------------
# FEE
# -----------------------
class Fee(models.Model):

    PAYMENT_METHODS = [
        ("Cash", "Cash"),
        ("M-Pesa", "M-Pesa"),
        ("Bank", "Bank"),
        ("Cheque", "Cheque"),
    ]

    student = models.ForeignKey(Student, on_delete=models.CASCADE)

    amount = models.DecimalField(max_digits=10, decimal_places=2)

    date_paid = models.DateField()

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHODS,
        default="Cash"
    )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

        # Update student's fee_paid
        self.student.fee_paid = (self.student.fee_paid or 0) + self.amount
        self.student.save()


# -----------------------
# ATTENDANCE
# -----------------------


class Attendance(models.Model):
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE)
    date = models.DateField(auto_now_add=True)
    status = models.CharField(max_length=10, choices=[("Present", "Present"), ("Absent", "Absent")])

    # NEW FIELD
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_updates"
    )

    def __str__(self):
        return f"{self.date} - {self.student.name} - {self.status}"


class AuditLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    action = models.CharField(max_length=255)
    details = models.TextField(blank=True, null=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} - {self.action} at {self.timestamp}"



class Election(models.Model):
    title = models.CharField(max_length=200)
    election_type = models.CharField(max_length=20, choices=[("student","Student"),("staff","Staff")])
    start_date = models.DateTimeField()
    end_date = models.DateTimeField()
    school = models.ForeignKey("School", on_delete=models.CASCADE, related_name="elections", default=1)


    def __str__(self):
        return f"{self.title} ({self.get_election_type_display()})"





class Candidate(models.Model):
    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name="candidates")
    name = models.CharField(max_length=200)
    student = models.ForeignKey("Student", on_delete=models.SET_NULL, null=True, blank=True)
    staff = models.ForeignKey("Teacher", on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return f"{self.name} - {self.election.title}"


class Vote(models.Model):
    election = models.ForeignKey(Election, on_delete=models.CASCADE, related_name="votes")
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="votes")
    voter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("election", "voter")  # one vote per election per user

    def __str__(self):
        return f"{self.voter} voted for {self.candidate}"



class Message(models.Model):
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sent_messages")
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name="received_messages")

    subject = models.CharField(max_length=200)
    body = models.TextField()

    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    # ✅ NEW FIELDS
    is_draft = models.BooleanField(default=False)
    is_important = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.subject} - {self.sender.username}"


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


class Staff(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="staff")
    role = models.CharField(max_length=100)

    def __str__(self):
        return self.user.get_full_name()

# Teacher attendance model to track daily login/logout and attendance status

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
        return f"{self.teacher.username} - {self.date} - {self.status}"

class LearningMaterial(models.Model):
    MATERIAL_TYPES = [
        ("scheme", "Scheme of Work"),
        ("lesson", "Lesson Plan"),
        ("memo", "Memo"),
    ]

    title = models.CharField(max_length=255)
    material_type = models.CharField(max_length=20, choices=MATERIAL_TYPES)

    # Word docs + PDFs
    file = models.FileField(upload_to="learning_materials/")

    school = models.ForeignKey("School", on_delete=models.CASCADE)
    uploaded_by = models.ForeignKey("User", on_delete=models.SET_NULL, null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title} ({self.material_type})"




# =========================
# SCHOOL SUBSCRIPTION MODEL (SAAS V2)
# =========================


class SchoolSubscription(models.Model):
    PLAN_TYPES = [
        ("trial", "Free Trial"),
        ("custom", "Custom Access"),
        ("paid", "Paid Plan"),
        ("expired", "Expired"),
    ]

    school = models.OneToOneField("School", on_delete=models.CASCADE)
    plan_type = models.CharField(max_length=20, choices=PLAN_TYPES, default="trial")
    start_date = models.DateField(default=date.today)
    end_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.school.name} - {self.plan_type}"


    # =========================
    # CORE BUSINESS LOGIC
    # =========================
    def is_valid(self):
        """
        Valid subscription rules:
        - must be active
        - must have end_date
        - must not be expired
        """

        if not self.is_active:
            return False

        if self.end_date is None:
            return False

        return self.end_date >= date.today()

    def days_left(self):
        if not self.end_date:
            return 0
        return (self.end_date - date.today()).days

    def status(self):
        if not self.is_active:
            return "inactive"
        if not self.end_date:
            return "invalid"
        if self.end_date < date.today():
            return "expired"
        return "active"

    def __str__(self):
        return f"{self.school.name} - {self.plan_type}"


# =========================
# SAFE ACCESS CONTROL (SAAS CORE)
# =========================
def check_school_access(user):

    # CEO ALWAYS FULL ACCESS
    if user.is_superuser:
        return True

    if not hasattr(user, "school") or user.school is None:
        return False

    # SAFE FETCH (no crash if missing)
    sub = SchoolSubscription.objects.filter(school=user.school).first()

    if not sub:
        return False

    return sub.is_valid()

    from django.db import models



# =========================
# AUDIT LOG (LOGIN + ACTION TRACKING)
# =========================
class AuditLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    school = models.ForeignKey(School, on_delete=models.CASCADE, null=True)

    action = models.CharField(max_length=255)
    model_name = models.CharField(max_length=100)
    object_id = models.CharField(max_length=50, null=True, blank=True)

    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)

    ip_address = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)


# =========================
# ACTIVE SESSION TRACKING
# =========================
class ActiveSession(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    session_key = models.CharField(max_length=255)
    last_activity = models.DateTimeField(auto_now=True)
    is_online = models.BooleanField(default=True)

# =========================
# REVENUE TRACKING (SAAS CORE)
# =========================
class Revenue(models.Model):

    school = models.ForeignKey("School", on_delete=models.CASCADE)

    amount = models.DecimalField(max_digits=12, decimal_places=2)

    source = models.CharField(max_length=100, default="subscription")

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.school.name} - {self.amount}"



class UserProfile(models.Model):
    ROLE_CHOICES = [
        ("ceo", "CEO"),
        ("admin", "School Admin"),
        ("teacher", "Teacher"),
        ("student", "Student"),
    ]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    # Role of the user (CEO, Admin, Teacher, Student)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)

    # School is optional for CEO, required for Admin/Teacher/Student
    school = models.ForeignKey("School", on_delete=models.CASCADE, null=True, blank=True)

    # Optional profile image
    image = models.ImageField(upload_to="profile_images/", null=True, blank=True)

    def __str__(self):
        return f"{self.user.get_full_name()} ({self.role})"

class SystemEvent(models.Model):
    EVENT_TYPES = (
        ("login", "Login"),
        ("logout", "Logout"),
        ("update", "Update"),
        ("delete", "Delete"),
        ("suspend", "Suspend"),
    )

    school = models.ForeignKey(School, on_delete=models.CASCADE, null=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)

    event_type = models.CharField(max_length=20, choices=EVENT_TYPES)
    message = models.TextField()

    # Optional fields so migrations won’t force defaults
    model_name = models.CharField(max_length=100, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.model_name or 'Event'} - {self.event_type}"

    
class SchoolControl(models.Model):
    school = models.OneToOneField(School, on_delete=models.CASCADE)
    is_active = models.BooleanField(default=True)
    is_suspended = models.BooleanField(default=False)
    suspended_reason = models.TextField(blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

class SchoolFeatureAccess(models.Model):
    school = models.OneToOneField(School, on_delete=models.CASCADE)
    students = models.BooleanField(default=True)
    teachers = models.BooleanField(default=True)
    attendance = models.BooleanField(default=True)
    exams = models.BooleanField(default=True)
    finance = models.BooleanField(default=False)

    def __str__(self):
        return f"Features for {self.school.name}"

class SchoolEvent(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, null=True)
    date = models.DateField()
    event_type = models.CharField(max_length=50)  # exam, sports, festival
    created_by = models.ForeignKey(User, on_delete=models.CASCADE)

    def __str__(self):
        return self.title   
    
# =========================
# FEE STRUCTURE
# =========================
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

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def total_amount(self):
        return sum(
            item.amount for item in self.items.all()
        )

    def __str__(self):
        return f"{self.student_class.name} - {self.term} {self.academic_year}"


from django.db import models

class Invoice(models.Model):

    student = models.ForeignKey("Student", on_delete=models.CASCADE)
    school = models.ForeignKey("School", on_delete=models.CASCADE, null=True, blank=True)

    invoice_number = models.CharField(max_length=100, unique=True)

    tuition = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    transport = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    other_fees = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    # ✅ NEW REAL FIELD YOU WANTED
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    paid_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    due_date = models.DateField(null=True, blank=True)

    status = models.CharField(
        max_length=20,
        choices=[
            ("Pending", "Pending"),
            ("Partially Paid", "Partially Paid"),
            ("Paid", "Paid"),
        ],
        default="Pending"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    # ================= AUTO CALC =================
    def save(self, *args, **kwargs):

        # total breakdown
        self.amount = (
            (self.tuition or 0) +
            (self.transport or 0) +
            (self.other_fees or 0)
        )

        # status logic
        if self.paid_amount is None:
            self.paid_amount = 0

        if self.paid_amount <= 0:
            self.status = "Pending"
        elif self.paid_amount < self.amount:
            self.status = "Partially Paid"
        else:
            self.status = "Paid"

        super().save(*args, **kwargs)

    @property
    def balance(self):
        return (self.amount or 0) - (self.paid_amount or 0)

    def __str__(self):
        return f"{self.invoice_number} - {self.student.name}"
    
class Ledger(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    TRANSACTION_TYPES = [
        ("INVOICE", "Invoice"),
        ("PAYMENT", "Payment"),
    ]

    transaction_type = models.CharField(max_length=20, choices=TRANSACTION_TYPES)

    student = models.ForeignKey(
    Student,
    on_delete=models.CASCADE,
    null=True,
    blank=True)

    amount = models.DecimalField(max_digits=10, decimal_places=2)

    description = models.TextField()

    payment_method = models.CharField(
        max_length=20,
        null=True,
        blank=True
    )

    date = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.student.name} - {self.transaction_type} - {self.amount}"

    # =========================
# FEE ITEMS
# =========================
class FeeItem(models.Model):

    fee_structure = models.ForeignKey(
        FeeStructure,
        related_name="items",
        on_delete=models.CASCADE
    )

    item_name = models.CharField(max_length=100)

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    compulsory = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.item_name} - {self.amount}"
    
@property
def total_fee_due(self):

    structure = FeeStructure.objects.filter(
        school=self.school,
        student_class=self.student_class,
        is_active=True
    ).first()

    if structure:
        return structure.total_amount()

    return 0


@property
def balance(self):
    return self.total_fee_due - self.fee_paid




class Role(models.Model):
    name = models.CharField(max_length=50)

    def __str__(self):
        return self.name


class RolePermission(models.Model):

    role = models.ForeignKey(Role, on_delete=models.CASCADE)

    module = models.CharField(max_length=50)
    # summary, students, ledger, income, payments, etc

    can_view = models.BooleanField(default=True)
    can_edit = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.role.name} - {self.module}"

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
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    module = models.CharField(max_length=50, choices=MODULES)

    can_view = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)

    class Meta:
        unique_together = ("user", "module")