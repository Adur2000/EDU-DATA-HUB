from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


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
    # Planning context — mirrors SchemeOfWork so the Curriculum PDF upload
    # collects exactly the same dropdowns as the Scheme step (nullable so
    # older rows stay valid; the upload form requires them for new documents).
    school = models.ForeignKey(
        "results.School", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="curriculum_documents",
    )
    academic_year = models.ForeignKey(
        "results.AcademicYear", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="curriculum_documents",
    )
    term = models.ForeignKey(
        "results.Term", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="curriculum_documents",
    )
    subject = models.ForeignKey(
        "results.Subject", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="curriculum_documents",
    )
    calendar = models.ForeignKey(
        "AcademicCalendar", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="curriculum_documents",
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
    BREAK_KIND_CHOICES = [
        ("half_term", "Half-Term Break"),
        ("holiday", "Holiday"),
        ("examination", "National Exams"),
        ("closing", "Term Closing"),
    ]
    # Which kind of non-teaching week this is, so scheme-of-work grids can
    # render a full-width break row ("HALF TERM BREAK" / "HOLIDAY" /
    # "TERM CLOSING") at exactly the right calendar position.
    break_kind = models.CharField(
        max_length=20, choices=BREAK_KIND_CHOICES, blank=True, default="",
        help_text="Set for non-teaching weeks so schemes show a break row.",
    )

    class Meta:
        ordering = ["number"]
        unique_together = ("calendar", "number")

    def __str__(self):
        return self.label or f"Week {self.number}"

    @property
    def is_break(self):
        """Half-term / holiday / examination / closing / other non-teaching week."""
        if self.break_kind or self.half_term or self.is_examination:
            return True
        return not self.is_instructional

    @property
    def break_title(self):
        """Centre text for the full-width break row in scheme grids."""
        titles = {
            "half_term": "HALF TERM BREAK",
            "holiday": "HOLIDAY",
            "examination": "NATIONAL EXAMS",
            "closing": "TERM CLOSING",
        }
        if self.break_kind:
            return titles.get(self.break_kind, "BREAK")
        if self.half_term:
            return "HALF TERM BREAK"
        if self.is_examination:
            return "NATIONAL EXAMS"
        return "NON-TEACHING WEEK"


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
        ("draft", "Draft"),
        ("submitted", "Submitted"), ("approved", "Approved"),
        ("rejected", "Rejected"), ("published", "Published template"),
    ]
    # school is NULL for platform-wide schemes: built once for every school
    # and pushed to schools after publishing. School users' own generations
    # still stamp their school server-side.
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="schemes",
    )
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
    # Lesson-level planning. Existing schemes keep one lesson per week (the
    # historical behaviour); new schemes can choose a different default and
    # override individual weeks without changing the calendar.
    lessons_per_week = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Default number of lessons in each instructional week.",
    )
    # {"4": 1, "7": 0} — per-week overrides keyed by AcademicWeek.number.
    lesson_overrides = models.JSONField(default=dict, blank=True)
    # A school-owned copy points back at the published template it came from.
    source_scheme = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="adopted_copies",
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="published_curriculum_schemes",
    )
    published_at = models.DateTimeField(null=True, blank=True)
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

    def lesson_count_for_week(self, week_number):
        """Effective lesson count for one calendar week (0–10)."""
        raw = (self.lesson_overrides or {}).get(str(week_number))
        if raw is None:
            raw = (self.lesson_overrides or {}).get(week_number)
        try:
            value = int(raw) if raw is not None else self.lessons_per_week
        except (TypeError, ValueError):
            value = self.lessons_per_week
        return max(0, min(10, value))

    @property
    def is_published_template(self):
        return self.school_id is None and self.status == "published"


class SchemeEntry(models.Model):
    scheme = models.ForeignKey(SchemeOfWork, on_delete=models.CASCADE, related_name="entries")
    week = models.ForeignKey(AcademicWeek, on_delete=models.SET_NULL, null=True, blank=True)
    # Global legacy ordering (still unique per scheme) and the printed LSN
    # inside the week (1, 2, 3 …). The printed number is never an identity.
    sequence = models.PositiveIntegerField()
    lesson_sequence = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Lesson number displayed inside its academic week.",
    )
    strand = models.CharField(max_length=300, blank=True)
    sub_strand = models.CharField(max_length=300, blank=True)
    learning_outcomes = models.TextField(blank=True)
    # KICD scheme-of-work columns (additive: blank keeps old rows valid).
    key_inquiry = models.TextField(
        blank=True,
        help_text="Key inquiry questions, e.g. 'Which are the major parts of...?'",
    )
    activities = models.TextField(blank=True)
    resources = models.TextField(blank=True)
    # Reference column of the official template: textbook + page range.
    reference = models.TextField(blank=True)
    assessment = models.TextField(blank=True)
    remarks = models.TextField(blank=True)
    reflection = models.TextField(
        blank=True,
        help_text="Teacher's post-lesson reflection; filled in after the lesson.",
    )
    competencies = models.TextField(blank=True)
    values = models.TextField(blank=True)
    pcis = models.TextField(blank=True)
    source_sections = models.ManyToManyField(CurriculumSection, blank=True)
    # True after a teacher edits or adds this row. Safe regeneration protects
    # these rows instead of silently replacing teacher work.
    manually_edited = models.BooleanField(default=False)

    class Meta:
        ordering = ["sequence"]
        unique_together = ("scheme", "sequence")
        constraints = [
            models.UniqueConstraint(
                fields=["scheme", "week", "lesson_sequence"],
                name="unique_scheme_week_lesson_sequence",
            )
        ]

    def __str__(self):
        return f"{self.scheme}: {self.week or self.sequence}"

    @property
    def outcomes_has_stem(self):
        """True when the stored outcomes already open with the CBC stem.

        Printed schemes always show "By the end of the lesson the learner
        should be able to:" once — never twice.
        """
        return (self.learning_outcomes or "").strip().lower().startswith(
            "by the end"
        )


class SchemeAdoption(models.Model):
    """A school's editable copy of a Control Tower-published scheme template."""

    STATUS_CHOICES = [("active", "Active"), ("archived", "Archived")]

    source_scheme = models.ForeignKey(
        SchemeOfWork, on_delete=models.CASCADE, related_name="school_adoptions"
    )
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        related_name="scheme_adoptions",
    )
    school_scheme = models.OneToOneField(
        SchemeOfWork, on_delete=models.CASCADE,
        related_name="adoption_record",
    )
    adopted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="scheme_adoptions",
    )
    adopted_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="active"
    )
    source_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-adopted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_scheme", "school"],
                name="unique_scheme_adoption_per_school",
            )
        ]

    def __str__(self):
        return f"{self.school}: {self.source_scheme}"


class LessonPlan(models.Model):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("submitted", "Submitted"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]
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
    key_inquiry = models.TextField(blank=True)
    introduction = models.TextField(blank=True)
    teacher_activities = models.TextField(blank=True)
    learner_activities = models.TextField(blank=True)
    differentiated_learning = models.TextField(blank=True)
    resources = models.TextField(blank=True)
    assessment = models.TextField(blank=True)
    competencies = models.TextField(blank=True)
    values = models.TextField(blank=True)
    pcis = models.TextField(blank=True)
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


class CalendarDraft(models.Model):
    """Manually entered 'TERMS DATE' calendar document (Control Tower /
    school admin) — the table alternative to uploading a calendar PDF."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, null=True, blank=True,
        related_name="curriculum_calendar_drafts",
    )
    year = models.PositiveIntegerField()
    title = models.CharField(max_length=120, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="calendar_drafts",
    )
    built_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        return self.title or f"TERMS DATE {self.year}"


class CalendarDraftRow(models.Model):
    """One line of the TERMS DATE table: a term, half-term, holiday or
    examination window with its opening/closing dates."""

    KIND_CHOICES = [
        ("term", "Term"),
        ("half_term", "Half term"),
        ("holiday", "Holiday"),
        ("exam", "Exams"),
    ]
    draft = models.ForeignKey(
        CalendarDraft, on_delete=models.CASCADE, related_name="rows"
    )
    order = models.PositiveIntegerField(default=0)
    label = models.CharField(max_length=120)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="term")
    opening = models.DateField(null=True, blank=True)
    closing = models.DateField(null=True, blank=True)
    calendar = models.ForeignKey(
        AcademicCalendar, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="draft_rows",
    )

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.label

    @property
    def duration(self):
        """'13 Weeks' / '5 Days' as printed in the official table."""
        if not self.opening or not self.closing or self.closing < self.opening:
            return "—"
        span = (self.closing - self.opening).days + 1
        if span < 10:
            return f"{span} Day{'s' if span != 1 else ''}"
        weeks = round(span / 7)
        return f"{weeks} Week{'s' if weeks != 1 else ''}"


LESSON_DELIVERY_STATUS_CODES = [
    "planned", "ready", "taught", "reflected", "assessed",
    "partially_taught", "not_taught", "rescheduled", "cancelled",
]


class LessonDelivery(models.Model):
    """Every planned lesson has a real delivery lifecycle instead of a flat
    mark_taught = yes/no.

    PLANNED -> READY -> TAUGHT -> REFLECTED -> ASSESSED

    Exception states keep the same record while something changed:
    PARTIALLY_TAUGHT, NOT_TAUGHT, RESCHEDULED, CANCELLED.
    """

    PLANNED = "planned"
    READY = "ready"
    TAUGHT = "taught"
    REFLECTED = "reflected"
    ASSESSED = "assessed"

    PARTIALLY_TAUGHT = "partially_taught"
    NOT_TAUGHT = "not_taught"
    RESCHEDULED = "rescheduled"
    CANCELLED = "cancelled"

    COMPLETION_STATUSES = [
        (PLANNED, "Planned"),
        (READY, "Ready"),
        (TAUGHT, "Taught"),
        (REFLECTED, "Reflected"),
        (ASSESSED, "Assessed"),
        (PARTIALLY_TAUGHT, "Partially Taught"),
        (NOT_TAUGHT, "Not Taught"),
        (RESCHEDULED, "Rescheduled"),
        (CANCELLED, "Cancelled"),
    ]

    lesson = models.OneToOneField(
        "LessonPlan", on_delete=models.CASCADE, related_name="delivery",
        verbose_name="Lesson",
    )
    status = models.CharField(
        max_length=20,
        choices=COMPLETION_STATUSES,
        default=PLANNED,
    )
    planned_date = models.DateField(null=True, blank=True)
    actual_date = models.DateField(null=True, blank=True)
    actual_duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    coverage_percent = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    reason = models.TextField(blank=True)
    reflection = models.TextField(blank=True)
    outcome_achieved = models.BooleanField(null=True, blank=True)
    follow_up_required = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lesson_deliveries",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        if self.pk is None:
            if self.status not in {
                LessonDelivery.PLANNED,
                LessonDelivery.READY,
                LessonDelivery.TAUGHT,
                LessonDelivery.REFLECTED,
                LessonDelivery.ASSESSED,
            }:
                raise ValidationError(
                    "A new delivery must start at Planned, Ready, Taught, Reflected, or Assessed."
                )
        else:
            previous_status = type(self)._base_manager.get(pk=self.pk).status
            validate_delivery_status_transition(previous_status, self.status)
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Lesson Delivery"
        verbose_name_plural = "Lesson Deliveries"
        ordering = ["lesson"]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=LESSON_DELIVERY_STATUS_CODES),
                name="lesson_delivery_valid_status",
            ),
        ]

    def __str__(self):
        return f"{self.lesson} - {self.get_status_display()}"

    @property
    def is_exception(self):
        return self.status in {
            self.PARTIALLY_TAUGHT,
            self.NOT_TAUGHT,
            self.RESCHEDULED,
            self.CANCELLED,
        }

    @property
    def is_final(self):
        return self.status in {
            self.TAUGHT,
            self.REFLECTED,
            self.ASSESSED,
            self.CANCELLED,
        }
