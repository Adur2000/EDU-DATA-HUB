from django.conf import settings
from django.db import models
from django.utils import timezone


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
    STATUS_CHOICES = [("borrowed", "Borrowed"), ("returned", "Returned")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="library_loans")
    copy = models.ForeignKey(BookCopy, on_delete=models.PROTECT, related_name="loans")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="library_loans")
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    borrowed_at = models.DateTimeField(default=timezone.now)
    due_date = models.DateField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="borrowed")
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
        return f"{self.copy.book.title} → {self.student.name}"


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