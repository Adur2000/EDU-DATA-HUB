from django.conf import settings
from django.db import models


class Curriculum(models.Model):
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=40, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class CurriculumVersion(models.Model):
    curriculum = models.ForeignKey(Curriculum, on_delete=models.CASCADE, related_name="versions")
    label = models.CharField(max_length=80)
    year = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20,
        choices=[("draft", "Draft"), ("published", "Published"), ("archived", "Archived")],
        default="draft",
    )
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-year", "label"]
        constraints = [
            models.UniqueConstraint(
                fields=["curriculum", "label", "year"],
                name="unique_curriculum_version",
            )
        ]

    def __str__(self):
        return f"{self.curriculum} {self.label} ({self.year})"


class CurriculumLevel(models.Model):
    curriculum = models.ForeignKey(Curriculum, on_delete=models.CASCADE, related_name="levels")
    name = models.CharField(max_length=100)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]
        unique_together = ("curriculum", "name")

    def __str__(self):
        return self.name


class Grade(models.Model):
    level = models.ForeignKey(CurriculumLevel, on_delete=models.CASCADE, related_name="grades")
    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=40)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]
        unique_together = ("level", "code")

    def __str__(self):
        return self.name


class LearningArea(models.Model):
    curriculum = models.ForeignKey(Curriculum, on_delete=models.CASCADE, related_name="learning_areas")
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=50)

    class Meta:
        ordering = ["name"]
        unique_together = ("curriculum", "code")

    def __str__(self):
        return self.name


class CurriculumDocument(models.Model):
    STATUS_CHOICES = [
        ("uploaded", "Uploaded"),
        ("processing", "Processing"),
        ("ready", "Ready"),
        ("failed", "Failed"),
        ("archived", "Archived"),
    ]
    curriculum_version = models.ForeignKey(
        CurriculumVersion, on_delete=models.CASCADE, related_name="documents"
    )
    grade = models.ForeignKey(Grade, on_delete=models.SET_NULL, null=True, blank=True)
    learning_area = models.ForeignKey(
        LearningArea, on_delete=models.SET_NULL, null=True, blank=True
    )
    title = models.CharField(max_length=240)
    publisher = models.CharField(max_length=160, blank=True)
    source_year = models.PositiveIntegerField(null=True, blank=True)
    file = models.FileField(upload_to="curriculum/documents/%Y/")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="uploaded")
    page_count = models.PositiveIntegerField(default=0)
    extracted_text = models.TextField(blank=True)
    processing_error = models.TextField(blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class CurriculumSection(models.Model):
    SECTION_TYPES = [
        ("strand", "Strand"),
        ("sub_strand", "Sub Strand"),
        ("outcome", "Learning Outcome"),
        ("competency", "Core Competency"),
        ("value", "Value"),
        ("pci", "Pertinent Contemporary Issue"),
        ("activity", "Learning Experience"),
        ("resource", "Resource"),
        ("assessment", "Assessment"),
        ("notes", "Notes"),
        ("content", "General Content"),
    ]
    document = models.ForeignKey(
        CurriculumDocument, on_delete=models.CASCADE, related_name="sections"
    )
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="children"
    )
    section_type = models.CharField(max_length=30, choices=SECTION_TYPES, default="content")
    title = models.CharField(max_length=300)
    content = models.TextField()
    page_number = models.PositiveIntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)
    # Human-in-the-loop gate: AI extraction is never authoritative until a
    # Control Tower administrator approves it. ``approved`` sections are the
    # only ones published to the knowledge base used for planning retrieval.
    REVIEW_STATUS_CHOICES = [
        ("pending", "Pending Review"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]
    review_status = models.CharField(
        max_length=20, choices=REVIEW_STATUS_CHOICES, default="pending"
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="reviewed_curriculum_sections",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    # Dense vector (list of floats) produced by the AI embedding model; empty
    # when the section has not been indexed or AI is not configured.
    embedding = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["document", "order"]
        indexes = [
            models.Index(fields=["section_type"]),
            models.Index(fields=["document", "order"]),
            models.Index(fields=["review_status"]),
        ]

    def __str__(self):
        return self.title


class AcademicCalendar(models.Model):
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="curriculum_calendars",
    )
    title = models.CharField(max_length=180)
    version = models.CharField(max_length=50, default="1")
    academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL, null=True, blank=True
    )
    term = models.ForeignKey("results.Term", on_delete=models.SET_NULL, null=True, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    source_document = models.FileField(
        upload_to="curriculum/calendars/%Y/", null=True, blank=True
    )
    status = models.CharField(
        max_length=20,
        choices=[("draft", "Draft"), ("published", "Published"), ("archived", "Archived")],
        default="draft",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_date"]

    def __str__(self):
        return self.title


class AcademicWeek(models.Model):
    calendar = models.ForeignKey(AcademicCalendar, on_delete=models.CASCADE, related_name="weeks")
    number = models.PositiveSmallIntegerField()
    start_date = models.DateField()
    end_date = models.DateField()
    working_days = models.PositiveSmallIntegerField(default=5)
    label = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    # Calendar-quality flags so planning never schedules lessons on
    # non-instructional days (half-term breaks, exams, closures).
    half_term = models.BooleanField(default=False)
    is_examination = models.BooleanField(default=False)
    is_instructional = models.BooleanField(default=True)

    class Meta:
        ordering = ["number"]
        unique_together = ("calendar", "number")

    def __str__(self):
        return self.label or f"Week {self.number}"


class Resource(models.Model):
    """Approved textbooks, teacher guides and other learning materials.

    Control Tower uploads these; chunked content feeds the same grounded
    retrieval used for schemes and lesson plans. Approval status is explicit
    so an unverified book can never masquerade as official curriculum.
    """

    RESOURCE_TYPES = [
        ("textbook", "Approved Textbook"),
        ("teacher_guide", "Teacher Guide"),
        ("revision", "Revision Book"),
        ("reference", "Reference Material"),
        ("practical", "Practical Manual"),
        ("activity", "Activity Book"),
        ("other", "Other Resource"),
    ]
    STATUS_CHOICES = [
        ("uploaded", "Uploaded"),
        ("processing", "Processing"),
        ("ready", "Ready"),
        ("failed", "Failed"),
        ("archived", "Archived"),
    ]

    curriculum_version = models.ForeignKey(
        CurriculumVersion, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="resources",
    )
    grade = models.ForeignKey(
        Grade, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="resources",
    )
    learning_area = models.ForeignKey(
        LearningArea, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="resources",
    )
    title = models.CharField(max_length=240)
    resource_type = models.CharField(max_length=30, choices=RESOURCE_TYPES, default="textbook")
    author = models.CharField(max_length=200, blank=True)
    publisher = models.CharField(max_length=160, blank=True)
    publication_year = models.PositiveIntegerField(null=True, blank=True)
    description = models.TextField(blank=True)
    file = models.FileField(upload_to="curriculum/resources/%Y/")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="uploaded")
    page_count = models.PositiveIntegerField(default=0)
    extracted_text = models.TextField(blank=True)
    processing_error = models.TextField(blank=True)
    is_approved = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="uploaded_resources",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class ResourceChunk(models.Model):
    """Searchable slice of a resource, with optional AI embedding."""

    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name="chunks")
    chunk_type = models.CharField(
        max_length=30,
        choices=[
            ("chapter", "Chapter"), ("topic", "Topic"), ("example", "Example"),
            ("activity", "Activity"), ("exercise", "Exercise"),
            ("definition", "Definition"), ("question", "Assessment Question"),
            ("content", "General Content"),
        ],
        default="content",
    )
    title = models.CharField(max_length=300, blank=True)
    content = models.TextField()
    page_number = models.PositiveIntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    embedding = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["resource", "order"]
        indexes = [models.Index(fields=["resource", "order"])]

    def __str__(self):
        return self.title or f"{self.resource} chunk {self.order}"


class CurriculumAdoption(models.Model):
    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE,
        related_name="curriculum_adoption",
    )
    curriculum_version = models.ForeignKey(
        CurriculumVersion, on_delete=models.PROTECT,
        related_name="school_adoptions",
    )
    adopted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True,
    )
    adopted_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.school}: {self.curriculum_version}"


class CalendarAdoption(models.Model):
    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE,
        related_name="curriculum_calendar_adoption",
    )
    calendar = models.ForeignKey(
        AcademicCalendar, on_delete=models.PROTECT,
        related_name="school_adoptions",
    )
    adopted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True,
    )
    adopted_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.school}: {self.calendar}"


class SchemeOfWork(models.Model):
    STATUS_CHOICES = [
        ("draft", "Draft"), ("submitted", "Submitted"), ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="schemes")
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    academic_year = models.ForeignKey("results.AcademicYear", on_delete=models.CASCADE)
    term = models.ForeignKey("results.Term", on_delete=models.CASCADE)
    grade = models.ForeignKey(Grade, on_delete=models.PROTECT)
    subject = models.ForeignKey("results.Subject", on_delete=models.PROTECT)
    calendar = models.ForeignKey(
        AcademicCalendar, on_delete=models.SET_NULL, null=True, blank=True
    )
    title = models.CharField(max_length=220)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    generation_method = models.CharField(
        max_length=20,
        choices=[("keyword", "Keyword retrieval"), ("ai", "AI (grounded)")],
        default="keyword",
    )
    generation_notes = models.TextField(blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="approved_curriculum_schemes",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class SchemeEntry(models.Model):
    scheme = models.ForeignKey(SchemeOfWork, on_delete=models.CASCADE, related_name="entries")
    week = models.ForeignKey(AcademicWeek, on_delete=models.SET_NULL, null=True, blank=True)
    sequence = models.PositiveIntegerField()
    strand = models.CharField(max_length=300, blank=True)
    sub_strand = models.CharField(max_length=300, blank=True)
    learning_outcomes = models.TextField(blank=True)
    competencies = models.TextField(blank=True)
    values = models.TextField(blank=True)
    pcis = models.TextField(blank=True)
    activities = models.TextField(blank=True)
    resources = models.TextField(blank=True)
    assessment = models.TextField(blank=True)
    remarks = models.TextField(blank=True)
    source_sections = models.ManyToManyField(CurriculumSection, blank=True)

    class Meta:
        ordering = ["sequence"]
        unique_together = ("scheme", "sequence")

    def __str__(self):
        return f"{self.scheme}: {self.week or self.sequence}"


class LessonPlan(models.Model):
    STATUS_CHOICES = SchemeOfWork.STATUS_CHOICES
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="curriculum_lesson_plans"
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    scheme_entry = models.ForeignKey(
        SchemeEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="lesson_plans",
    )
    timetable = models.ForeignKey(
        "results.Timetable", on_delete=models.SET_NULL, null=True, blank=True
    )
    school_class = models.ForeignKey("results.SchoolClass", on_delete=models.PROTECT)
    subject = models.ForeignKey("results.Subject", on_delete=models.PROTECT)
    lesson_date = models.DateField()
    title = models.CharField(max_length=220)
    objectives = models.TextField(blank=True)
    introduction = models.TextField(blank=True)
    teacher_activities = models.TextField(blank=True)
    learner_activities = models.TextField(blank=True)
    differentiated_learning = models.TextField(blank=True)
    resources = models.TextField(blank=True)
    assessment = models.TextField(blank=True)
    homework = models.TextField(blank=True)
    reflection = models.TextField(blank=True)
    remedial_activities = models.TextField(blank=True)
    extension_activities = models.TextField(blank=True)
    safety_considerations = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    generation_method = models.CharField(
        max_length=20,
        choices=[("keyword", "Keyword retrieval"), ("ai", "AI (grounded)")],
        default="keyword",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="approved_curriculum_lessons",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-lesson_date", "-created_at"]

    def __str__(self):
        return self.title


class AIUsageEvent(models.Model):
    FEATURE_CHOICES = [
        ("curriculum_index", "Curriculum Indexing"),
        ("calendar_index", "Calendar Indexing"),
        ("scheme_generation", "Scheme Generation"),
        ("lesson_generation", "Lesson Generation"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="curriculum_ai_usage",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="curriculum_ai_usage",
    )
    feature = models.CharField(max_length=40, choices=FEATURE_CHOICES)
    provider = models.CharField(max_length=80)
    model = models.CharField(max_length=120)
    request_tokens = models.PositiveIntegerField(default=0)
    response_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    success = models.BooleanField(default=True)
    error_message = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["school", "created_at"]),
            models.Index(fields=["feature", "created_at"]),
        ]

    def __str__(self):
        return f"{self.get_feature_display()} · {self.provider}/{self.model}"


class TeachingRecord(models.Model):
    """Post-lesson record: what actually happened in class.

    Feeds automatic curriculum coverage (planned vs taught vs assessed) for
    the school dashboard and planning alerts.
    """

    COMPLETION_STATUSES = [
        ("planned", "Planned"),
        ("taught", "Taught"),
        ("partially_taught", "Partially Taught"),
        ("rescheduled", "Rescheduled"),
        ("not_taught", "Not Taught"),
    ]

    lesson = models.OneToOneField(
        LessonPlan, on_delete=models.CASCADE, related_name="teaching_record"
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="curriculum_teaching_records",
    )
    taught_date = models.DateField()
    completion_status = models.CharField(
        max_length=20, choices=COMPLETION_STATUSES, default="taught"
    )
    actual_duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    learners_reached = models.PositiveIntegerField(null=True, blank=True)
    assessment_conducted = models.BooleanField(default=False)
    outcome_achieved = models.BooleanField(default=True)
    reflection = models.TextField(blank=True)
    challenges = models.TextField(blank=True)
    follow_up_required = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-taught_date"]

    def __str__(self):
        return f"{self.lesson.title} — {self.get_completion_status_display()}"
