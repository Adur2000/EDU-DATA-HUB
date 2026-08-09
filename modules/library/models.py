from django.conf import settings
from django.db import models
from django.utils import timezone
from decimal import Decimal


# =========================================================
# CATALOG
# =========================================================
class LibraryCategory(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_categories")
    name = models.CharField(max_length=80)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="unique_library_category_per_school"),
        ]

    def __str__(self):
        return self.name


class LibraryAuthor(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_authors")
    name = models.CharField(max_length=180)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="unique_library_author_per_school"),
        ]

    def __str__(self):
        return self.name


class LibraryPublisher(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_publishers")
    name = models.CharField(max_length=180)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="unique_library_publisher_per_school"),
        ]

    def __str__(self):
        return self.name


class Book(models.Model):
    CATEGORY_CHOICES = [
        ("fiction", "Fiction"),
        ("non_fiction", "Non-fiction"),
        ("reference", "Reference"),
        ("textbook", "Textbook"),
    ]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_books")
    title = models.CharField(max_length=255)
    isbn = models.CharField(max_length=20, blank=True)
    author = models.ForeignKey(LibraryAuthor, on_delete=models.SET_NULL, null=True, blank=True, related_name="books")
    publisher = models.ForeignKey(LibraryPublisher, on_delete=models.SET_NULL, null=True, blank=True, related_name="books")
    publication_year = models.PositiveSmallIntegerField(null=True, blank=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="non_fiction")
    subject = models.CharField(max_length=120, blank=True)
    language = models.CharField(max_length=60, default="English")
    description = models.TextField(blank=True)
    cover_url = models.URLField(blank=True)
    preview_url = models.URLField(blank=True)
    google_books_id = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "title"]
        indexes = [
            models.Index(fields=["school", "title"]),
            models.Index(fields=["school", "isbn"]),
            models.Index(fields=["school", "category"]),
        ]

    def __str__(self):
        return self.title

    @property
    def total_copies(self):
        return self.copies.count()

    @property
    def available_copies(self):
        return self.copies.filter(status="available").count()

    @property
    def waiting_reservations(self):
        return self.reservations.filter(status="waiting").count()


class BookCopy(models.Model):
    STATUS_CHOICES = [
        ("available", "Available"),
        ("borrowed", "Borrowed"),
        ("reserved", "Reserved"),
        ("lost", "Lost"),
        ("under_maintenance", "Under maintenance"),
    ]

    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="copies")
    barcode = models.CharField(max_length=80, unique=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="available")
    section = models.CharField(max_length=80, blank=True, help_text="Library section or room")
    shelf = models.CharField(max_length=80, blank=True)
    acquired_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["book__title", "barcode"]

    def __str__(self):
        return f"{self.book.title} · {self.barcode}"


class BookLoan(models.Model):
    STATUS_CHOICES = [("borrowed", "Borrowed"), ("returned", "Returned"), ("lost", "Lost")]
    LOAN_TYPE_CHOICES = [("student", "Student"), ("staff", "Staff")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_loans")
    copy = models.ForeignKey(BookCopy, on_delete=models.PROTECT, related_name="loans")
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="library_loans", null=True, blank=True
    )
    # Staff borrowing (teachers/admins) is linked to a User instead of a Student row.
    borrower_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="library_staff_loans",
    )
    loan_type = models.CharField(max_length=12, choices=LOAN_TYPE_CHOICES, default="student")
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    borrowed_at = models.DateTimeField(default=timezone.now)
    due_date = models.DateField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="borrowed")
    renewal_count = models.PositiveSmallIntegerField(default=0)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-borrowed_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["copy"],
                condition=models.Q(status="borrowed"),
                name="one_active_loan_per_library_copy",
            ),
        ]

    def __str__(self):
        who = self.student.name if self.student else (self.borrower_user.get_full_name() or self.borrower_user.username if self.borrower_user else "Unknown")
        return f"{self.copy.book.title} → {who}"

    def borrower_display(self):
        if self.student:
            return self.student.name
        if self.borrower_user:
            return self.borrower_user.get_full_name() or self.borrower_user.username
        return "—"

    @property
    def is_overdue(self):
        return self.status == "borrowed" and self.due_date and self.due_date < timezone.localdate()

    @property
    def days_overdue(self):
        if not self.is_overdue:
            return 0
        return (timezone.localdate() - self.due_date).days


class BookReview(models.Model):
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="reviews")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="library_reviews")
    rating = models.PositiveSmallIntegerField()
    review = models.TextField()
    approved = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["book", "student"], name="one_library_review_per_student_book"),
            models.CheckConstraint(condition=models.Q(rating__gte=1) & models.Q(rating__lte=5), name="library_rating_1_to_5"),
        ]

    def __str__(self):
        return f"{self.book.title} · {self.rating}/5"


# =========================================================
# MODULE 8 — LIBRARY SETTINGS
# =========================================================
class LibrarySettings(models.Model):
    school = models.OneToOneField("results.School", on_delete=models.CASCADE, related_name="library_settings")
    fine_rate_per_day = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("10.00"),
                                            help_text="Daily late-return fine (default Ksh 10/day)")
    currency = models.CharField(max_length=10, default="KES")
    student_loan_days = models.PositiveSmallIntegerField(default=14)
    staff_loan_days = models.PositiveSmallIntegerField(default=30)
    max_renewals = models.PositiveSmallIntegerField(default=2)
    max_active_loans = models.PositiveSmallIntegerField(default=5)
    lost_book_replacement = models.BooleanField(default=True, help_text="Charge replacement cost for lost books")
    reminder_email = models.EmailField(
        blank=True,
        help_text="Address that receives email reminders for student loans (e.g. the school librarian). "
                  "Staff loans are emailed to the borrower directly.",
    )

    class Meta:
        verbose_name_plural = "Library settings"

    def __str__(self):
        return f"Library settings · {self.school.name}"

    @classmethod
    def for_school(cls, school):
        if school is None:
            return cls(fine_rate_per_day=Decimal("10.00"), currency="KES", student_loan_days=14,
                       staff_loan_days=30, max_renewals=2, max_active_loans=5)
        obj, _ = cls.objects.get_or_create(school=school)
        return obj

    def email_recipient_for(self, loan):
        """Who receives an email about this loan? Staff -> borrower, students -> school reminder email."""
        if loan.loan_type == "staff" and loan.borrower_user and loan.borrower_user.email:
            return loan.borrower_user.email
        return self.reminder_email or None

    def due_days_for(self, loan_type):
        return self.staff_loan_days if loan_type == "staff" else self.student_loan_days


# =========================================================
# MODULE 8 — RESERVATIONS & FINES
# =========================================================
class BookReservation(models.Model):
    STATUS_CHOICES = [
        ("waiting", "Waiting"),
        ("ready", "Ready for pickup"),
        ("fulfilled", "Fulfilled"),
        ("cancelled", "Cancelled"),
    ]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_reservations")
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="reservations")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="library_reservations")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="waiting")
    created_at = models.DateTimeField(auto_now_add=True)
    fulfilled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["status", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["book", "student"],
                condition=models.Q(status="waiting") | models.Q(status="ready"),
                name="one_active_library_reservation_per_book_student",
            ),
        ]

    def __str__(self):
        return f"{self.book.title} · {self.student.name} · {self.get_status_display()}"


class BookFine(models.Model):
    STATUS_CHOICES = [("unpaid", "Unpaid"), ("paid", "Paid"), ("waived", "Waived")]
    REASON_CHOICES = [("late", "Late return"), ("lost", "Lost book"), ("damage", "Damaged book")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_fines")
    loan = models.ForeignKey(BookLoan, on_delete=models.SET_NULL, null=True, blank=True, related_name="fines")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="library_fines",
                                null=True, blank=True)
    borrower_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="library_fines")
    reason = models.CharField(max_length=12, choices=REASON_CHOICES, default="late")
    days_overdue = models.PositiveIntegerField(default=0)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="unpaid")
    payment_method = models.CharField(max_length=30, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.borrower_display()} · {self.get_reason_display()} · {self.amount}"

    def borrower_display(self):
        if self.student:
            return self.student.name
        if self.borrower_user:
            return self.borrower_user.get_full_name() or self.borrower_user.username
        return "—"


# =========================================================
# MODULE 8 — DIGITAL LIBRARY
# =========================================================
class EBook(models.Model):
    TYPE_CHOICES = [
        ("ebook", "E-book (PDF)"),
        ("video", "Educational video"),
        ("audio", "Audio book"),
    ]
    ACCESS_CHOICES = [("enrolled", "Enrolled students & staff only"), ("public", "Any signed-in user")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_ebooks")
    title = models.CharField(max_length=255)
    resource_type = models.CharField(max_length=12, choices=TYPE_CHOICES, default="ebook")
    subject = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    file = models.FileField(upload_to="library/ebooks/%Y/%m/")
    cover = models.ImageField(upload_to="library/covers/", null=True, blank=True)
    access = models.CharField(max_length=12, choices=ACCESS_CHOICES, default="enrolled")
    uploader = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    download_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def file_size(self):
        try:
            return self.file.size
        except (OSError, ValueError):
            return 0


class ReadingHistory(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_reading_history")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="library_reading_history",
                                null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="library_reading_history")
    ebook = models.ForeignKey(EBook, on_delete=models.CASCADE, related_name="reading_history")
    action = models.CharField(max_length=20, default="view")  # view | download
    opened_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-opened_at"]

    def __str__(self):
        return f"{self.ebook.title} · {self.opened_at:%Y-%m-%d %H:%M}"


# =========================================================
# MODULE 8 — RESOURCES (PERIODICALS / AV / EQUIPMENT)
# =========================================================
class LibraryResource(models.Model):
    RESOURCE_TYPE_CHOICES = [
        ("periodical", "Periodical (magazine/newspaper)"),
        ("audio_visual", "Audio-visual (DVD/CD/audio)"),
        ("equipment", "Equipment (projector/laptop)"),
    ]
    STATUS_CHOICES = [("available", "Available"), ("borrowed", "Borrowed"), ("maintenance", "Under maintenance")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_resources")
    resource_type = models.CharField(max_length=16, choices=RESOURCE_TYPE_CHOICES)
    title = models.CharField(max_length=255)
    details = models.CharField(max_length=255, blank=True, help_text="Publisher, serial no, model, etc.")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="available")
    borrowed_to = models.CharField(max_length=120, blank=True)
    borrowed_on = models.DateField(null=True, blank=True)
    expected_return = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["resource_type", "title"]

    def __str__(self):
        return f"{self.get_resource_type_display()} · {self.title}"


class ClassroomReserve(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="classroom_reserves")
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="classroom_reserves")
    student_class = models.ForeignKey("results.SchoolClass", on_delete=models.CASCADE, related_name="library_reserves")
    reserved_from = models.DateField()
    reserved_to = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.book.title} → {self.student_class.name}"


# =========================================================
# MODULE 8 — ACADEMIC INTEGRATION
# =========================================================
class TeacherRecommendation(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_recommendations")
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="teacher_recommendations")
    teacher = models.ForeignKey("results.Teacher", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="library_recommendations")
    student_class = models.ForeignKey("results.SchoolClass", on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="library_recommendations")
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.book.title} recommended by {self.teacher or '—'}"


class ReadingAssignment(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_assignments")
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="reading_assignments")
    teacher = models.ForeignKey("results.Teacher", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="library_assignments")
    student_class = models.ForeignKey("results.SchoolClass", on_delete=models.CASCADE, related_name="library_assignments")
    instructions = models.TextField(blank=True)
    due_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.book.title} assignment for {self.student_class.name}"
