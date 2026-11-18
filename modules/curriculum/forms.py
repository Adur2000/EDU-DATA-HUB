from django import forms
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from results.models import AcademicYear, School, SchoolClass, Subject, Term

from .models import (
    AcademicCalendar, Curriculum, CurriculumDocument, CurriculumLevel,
    CurriculumVersion, Grade, LearningArea, LessonPlan, Resource, SchemeEntry,
    SchemeOfWork,
)


def _version_for_grade(grade):
    """Latest curriculum version for the grade's curriculum.

    Falls back to creating an 'Official' current-year version so an upload can
    never fail (or leave curriculum_version NULL) on a fresh system.
    """
    curriculum = grade.level.curriculum
    version = curriculum.versions.order_by("-year").first()
    if version is None:
        version = CurriculumVersion.objects.create(
            curriculum=curriculum, label="Official", year=timezone.localdate().year
        )
    return version


def _learning_area_for_subject(curriculum, subject):
    """Learning area whose name equals the subject name.

    Scheme/lesson retrieval ranks sections by the subject name, so storing the
    learning area under the SAME name guarantees generation matches — no
    free-typed class/subject drift between uploads and plans.
    """
    area = LearningArea.objects.filter(
        curriculum=curriculum, name__iexact=subject.name
    ).first()
    if area:
        return area
    code = slugify(subject.name) or "subject"
    candidate, suffix = code, 2
    while LearningArea.objects.filter(curriculum=curriculum, code=candidate).exists():
        candidate = f"{code}-{suffix}"
        suffix += 1
    return LearningArea.objects.create(
        curriculum=curriculum, name=subject.name, code=candidate
    )


def _year_for_calendar(calendar):
    """Academic year the calendar runs in — read-only, never writes.

    Uses the calendar's own year FK when present; otherwise matches the year
    the calendar's run starts in (years are school-scoped, so a global
    calendar borrows an existing record with that name — deterministic by
    school id). Returns None when nothing matches.
    """
    if calendar is None:
        return None
    if calendar.academic_year_id:
        return calendar.academic_year
    years = AcademicYear.objects.filter(name=str(calendar.start_date.year))
    if calendar.school_id:
        own = years.filter(school_id=calendar.school_id).first()
        if own:
            return own
    return years.order_by("school_id").first()


def _years_by_name():
    """One AcademicYear per calendar-year label.

    Years are school-scoped records, but schools in this system all run the
    same calendar years — the builder must not list '2026' once per school.
    Prefers the record flagged is_current.
    """
    seen, pks = set(), []
    for pk, name in AcademicYear.objects.order_by(
        "-is_current", "school_id", "-name"
    ).values_list("pk", "name"):
        if name in seen:
            continue
        seen.add(name)
        pks.append(pk)
    return AcademicYear.objects.filter(pk__in=pks).order_by("-name")


def _subjects_by_name():
    """One Subject per name — Control Tower builds for every school, so the
    subject list must not be school-specific (one 'Mathematics', not one per
    school that has it)."""
    seen, pks = set(), []
    for pk, name in Subject.objects.order_by("name", "school_id").values_list(
        "pk", "name"
    ):
        if not name or name in seen:
            continue
        seen.add(name)
        pks.append(pk)
    return Subject.objects.filter(pk__in=pks).order_by("name")


def _form_year_initial():
    """Year to pre-select: the running Terms Dates calendar's year first,
    else the system's current year — what the schools in the system use."""
    today = timezone.localdate()
    running = AcademicCalendar.objects.filter(
        start_date__lte=today, end_date__gte=today
    ).order_by("-start_date").first()
    year = _year_for_calendar(running)
    if year:
        return year.pk
    year = (
        AcademicYear.objects.filter(is_current=True)
        .order_by("school_id")
        .first()
    )
    if year:
        return year.pk
    year = _year_for_calendar(
        AcademicCalendar.objects.order_by("-start_date").first()
    )
    if year:
        return year.pk
    year = AcademicYear.objects.filter(name=str(today.year)).order_by(
        "school_id"
    ).first()
    return year.pk if year else None


def sync_system_grades():
    """Mirror the classes used across the system into curriculum Grades.

    Every distinct SchoolClass name (from any school) becomes a curriculum
    Grade, so the Grade dropdowns on Scheme, Curriculum PDF and Resources
    always list every class that exists in the product — not only the ones
    somebody typed into a curriculum upload. Idempotent: two queries once
    everything is in sync.
    """
    names = sorted(
        n for n in SchoolClass.objects.values_list("name", flat=True).distinct() if n
    )
    if not names:
        return 0
    level = (
        CurriculumLevel.objects.filter(grades__isnull=False).first()
        or CurriculumLevel.objects.select_related("curriculum").first()
    )
    if level is None:
        curriculum, _ = Curriculum.objects.get_or_create(
            code="cbc", defaults={"name": "CBC"}
        )
        level, _ = CurriculumLevel.objects.get_or_create(
            curriculum=curriculum, name="Basic Education"
        )
    known_codes = set(Grade.objects.filter(level=level).values_list("code", flat=True))
    known_names = set(Grade.objects.values_list("name", flat=True))
    created = 0
    for name in names:
        code = slugify(name) or "class"
        if name in known_names or code in known_codes:
            continue
        _, made = Grade.objects.get_or_create(
            level=level, code=code, defaults={"name": name}
        )
        created += int(made)
        known_names.add(name)
        known_codes.add(code)
    return created


def _pdf_upload_error(upload, label="file"):
    """Shared checks for a curriculum/textbook PDF; returns an error or None.

    Extension and content-type are only claims the client makes, and a huge
    scan travels over the school's link before parsing even starts — that is
    what makes an upload look frozen. Rejecting it up front gives a clear
    message instead of a long wait followed by "no text could be extracted".
    """
    if not upload:
        return None
    limit_mb = int(getattr(settings, "CURRICULUM_MAX_UPLOAD_MB", 80))
    if upload.size and upload.size > limit_mb * 1024 * 1024:
        return (
            f"That file is {upload.size / (1024 * 1024):.0f} MB; the limit is "
            f"{limit_mb} MB. Compress the PDF or split the book into parts."
        )
    if not (upload.name or "").lower().endswith(".pdf"):
        return "Only PDF files can be uploaded."
    # Peek at the magic bytes, then rewind so the parser still reads the
    # whole file exactly as it was uploaded.
    upload.seek(0)
    header = upload.read(1024)
    upload.seek(0)
    if b"%PDF-" not in header:
        return "That file is not a real PDF — check the file and upload it again."
    return None


class CurriculumDocumentForm(forms.ModelForm):
    """Curriculum PDF upload.

    Documents are built ONCE for the whole platform and pushed to schools
    later, so there is no School field. Everything else mirrors SchemeForm
    (Academic year · Term · Grade · Subject · Calendar · Title) plus the file,
    and the ACADEMIC YEAR always follows the selected calendar — calendars run
    for a whole year, so pick the current or any previous one and the year can
    never disagree with it. Grade and Subject are system dropdowns.
    """

    class Meta:
        model = CurriculumDocument
        fields = [
            "academic_year", "term", "grade", "subject", "calendar",
            "title", "file",
        ]
        widgets = {"file": forms.ClearableFileInput(attrs={"accept": ".pdf"})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        sync_system_grades()
        # Shared Term 1/2/3 trio, and every calendar — current and previous
        # years alike — newest first (a calendar always spans a whole year).
        self.fields["term"].queryset = _shared_term_queryset()
        self.fields["calendar"].queryset = AcademicCalendar.objects.all().order_by(
            "-start_date"
        )
        # Required: grade drives retrieval; calendar drives the academic year.
        for name in ("term", "grade", "subject", "calendar"):
            self.fields[name].required = True
        self.fields["academic_year"].help_text = (
            "Taken automatically from the calendar you select."
        )
        self.fields["calendar"].help_text = (
            "Current or previous year — a calendar runs for the whole year."
        )
        self.fields["grade"].help_text = (
            "The class this document covers — the same list the Scheme and "
            "Lesson steps use."
        )
        self.fields["subject"].help_text = (
            "Stored as the document's learning area so generation always matches."
        )
        # Platform builder: one option per calendar year / subject name, with
        # plain labels — never listed once per school.
        self.fields["academic_year"].queryset = _years_by_name()
        self.fields["academic_year"].label_from_instance = lambda obj: obj.name
        self.fields["subject"].queryset = _subjects_by_name()
        # Pre-select the current year (the running calendar's year first).
        if not self.is_bound:
            self.fields["academic_year"].initial = _form_year_initial()
        self.order_fields([
            "academic_year", "term", "grade", "subject", "calendar",
            "title", "file",
        ])

    def clean_file(self):
        """Refuse anything that is not actually a PDF.

        Extension and content-type are just claims the client makes; a
        renamed .txt/.html file would otherwise reach the parser and die
        with a confusing ingestion error instead of a clear validation
        message on the field the user actually picked.
        """
        upload = self.cleaned_data.get("file")
        error = _pdf_upload_error(upload)
        if error:
            raise forms.ValidationError(error)
        return upload

    def clean(self):
        cleaned = super().clean()
        calendar = cleaned.get("calendar")
        if calendar:
            # The academic year always follows the calendar, so the two can
            # never disagree — whatever was picked (or pre-selected) is
            # replaced by the calendar's year: its own FK, or the year its
            # run starts in when the calendar carries no year record.
            year = _year_for_calendar(calendar)
            if year:
                cleaned["academic_year"] = year
            elif not cleaned.get("academic_year"):
                self.add_error(
                    "academic_year",
                    "No academic year matches this calendar — pick one manually.",
                )
        return cleaned

    def save(self, user=None, commit=True):
        grade = self.cleaned_data["grade"]
        subject = self.cleaned_data["subject"]
        version = _version_for_grade(grade)
        document = super().save(commit=False)
        document.curriculum_version = version
        document.grade = grade
        document.learning_area = _learning_area_for_subject(version.curriculum, subject)
        document.uploaded_by = user
        if commit:
            document.save()
        return document


class ResourceForm(forms.ModelForm):
    """Control Tower upload for textbooks, guides and other resources.

    Class (Grade) and Subject use the SAME system dropdowns as the Scheme
    step, and the subject is stored as the book's learning area so approved
    books always retrieve for the plans that need them.
    """

    subject = forms.ModelChoiceField(
        queryset=Subject.objects.all(),
        help_text="Stored as the book's learning area so it matches schemes.",
    )

    class Meta:
        model = Resource
        fields = [
            "title", "resource_type", "grade", "subject", "author", "publisher",
            "publication_year", "description", "file",
        ]
        widgets = {"file": forms.ClearableFileInput(attrs={"accept": ".pdf"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sync_system_grades()
        # Books serve every school: subjects listed once per name, not once
        # per school that teaches them.
        self.fields["subject"].queryset = _subjects_by_name()
        self.fields["grade"].required = True
        self.fields["grade"].help_text = (
            "The class this book is for — the same list the Scheme step uses."
        )
        self.order_fields([
            "title", "resource_type", "grade", "subject", "author", "publisher",
            "publication_year", "description", "file",
        ])

    def clean_file(self):
        """Same PDF and size checks as the curriculum-document upload."""
        upload = self.cleaned_data.get("file")
        error = _pdf_upload_error(upload)
        if error:
            raise forms.ValidationError(error)
        return upload

    def save(self, commit=True):
        grade = self.cleaned_data["grade"]
        subject = self.cleaned_data["subject"]
        version = _version_for_grade(grade)
        resource = super().save(commit=False)
        resource.curriculum_version = version
        resource.grade = grade
        resource.learning_area = _learning_area_for_subject(version.curriculum, subject)
        if commit:
            resource.save()
        return resource


def _shared_term_queryset():
    """The platform-wide Term 1/2/3 that every school adopts.

    Prevents duplicate entries in the curriculum dropdowns (per-school term
    clones used to appear alongside the shared trio).
    """
    shared = Term.objects.filter(school__isnull=True)
    if shared.exists():
        return shared
    return Term.objects.all().order_by("name", "school_id")


class AcademicCalendarForm(forms.ModelForm):
    status = forms.ChoiceField(
        choices=[
            ("draft", "Draft"), ("published", "Published"), ("archived", "Archived"),
        ],
        initial="draft",
        required=False,
        help_text="Draft calendars stay internal; publish from the Control Centre when ready.",
    )

    class Meta:
        model = AcademicCalendar
        fields = [
            "school", "title", "version", "academic_year", "term",
            "start_date", "end_date", "source_document", "status",
        ]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "source_document": forms.ClearableFileInput(attrs={"accept": ".pdf"}),
        }

    def clean_status(self):
        return self.cleaned_data.get("status") or "draft"

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Terms are platform-wide (Term 1/2/3) and adopted by every school —
        # never list per-school clones in the dropdown.
        self.fields["term"].queryset = _shared_term_queryset()
        is_control = user and (
            user.is_superuser or user.role in {"ceo", "super_admin"}
        )
        if user and not is_control:
            self.fields["school"].queryset = School.objects.filter(pk=user.school_id)
            self.fields["school"].initial = user.school_id
            self.fields["academic_year"].queryset = AcademicYear.objects.filter(school=user.school)

    def clean(self):
        cleaned = super().clean()
        school = cleaned.get("school")
        school_id = getattr(school, "id", None)
        year = cleaned.get("academic_year")
        term = cleaned.get("term")
        # Global (school=NULL) years/terms are valid for any school.
        if year and year.school_id not in {None, school_id}:
            self.add_error("academic_year", "Academic year must belong to the selected school or be a global (platform-wide) record.")
        if term and term.school_id not in {None, school_id}:
            self.add_error("term", "Term must belong to the selected school or be a global (platform-wide) record.")
        return cleaned


class SchemeForm(forms.ModelForm):
    """Scheme builder — no School field: schemes are built once for every
    school and pushed to schools after publishing (school users' own
    generations are stamped with their school server-side).
    """

    lessons_per_week = forms.IntegerField(
        min_value=1, max_value=10, initial=2, required=False,
        label="Lessons per instructional week",
        help_text="Use 1–10 lessons. Individual weeks can be adjusted on the scheme page.",
        widget=forms.NumberInput(attrs={"min": 1, "max": 10}),
    )

    class Meta:
        model = SchemeOfWork
        fields = [
            "academic_year", "term", "grade", "subject", "calendar", "title",
            "lessons_per_week",
        ]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        sync_system_grades()
        # Always the shared Term 1/2/3 trio; every calendar (current and
        # previous years alike) newest first — a calendar spans a whole year.
        self.fields["term"].queryset = _shared_term_queryset()
        self.fields["calendar"].queryset = AcademicCalendar.objects.all().order_by(
            "-start_date"
        )
        # Calendar drives the academic year (generation needs its weeks
        # anyway), so the year field is optional and always derived.
        for name in ("term", "grade", "subject", "calendar"):
            self.fields[name].required = True
        self.fields["academic_year"].required = False
        self.fields["academic_year"].help_text = (
            "Taken automatically from the calendar you select — the current "
            "year by default."
        )
        self.fields["academic_year"].label_from_instance = lambda obj: obj.name
        self.fields["calendar"].help_text = (
            "Current or previous year — a calendar runs for the whole year."
        )
        is_control = user and (
            user.is_superuser or user.role in {"ceo", "super_admin"}
        )
        if user and not is_control:
            school = user.school
            self.fields["academic_year"].queryset = AcademicYear.objects.filter(school=school)
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            self.fields["calendar"].queryset = AcademicCalendar.objects.filter(
                Q(school=school) | Q(school__isnull=True)
            ).order_by("-start_date")
        else:
            # Control Tower builds for every school: one option per year and
            # per subject name, never school-specific duplicates.
            self.fields["academic_year"].queryset = _years_by_name()
            self.fields["subject"].queryset = _subjects_by_name()
        if not self.is_bound:
            self.fields["academic_year"].initial = _form_year_initial()
            self.fields["lessons_per_week"].initial = (
                self.instance.lessons_per_week if self.instance.pk else 2
            )

    def clean_lessons_per_week(self):
        return self.cleaned_data.get("lessons_per_week") or (
            self.instance.lessons_per_week if self.instance.pk else 2
        )

    def clean(self):
        cleaned = super().clean()
        calendar = cleaned.get("calendar")
        if calendar:
            # The academic year always follows the calendar — the TERMS DATE
            # calendar year wins over whatever was picked (or pre-selected).
            year = _year_for_calendar(calendar)
            if year:
                cleaned["academic_year"] = year
            elif not cleaned.get("academic_year"):
                self.add_error(
                    "academic_year",
                    "No academic year matches this calendar — pick one manually.",
                )
        return cleaned


class SchemeEntryForm(forms.ModelForm):
    """Teacher-facing editor for one lesson row."""

    class Meta:
        model = SchemeEntry
        fields = [
            "strand", "sub_strand", "learning_outcomes", "key_inquiry",
            "activities", "resources", "assessment", "reflection",
            "competencies", "values", "pcis",
        ]
        widgets = {
            "learning_outcomes": forms.Textarea(attrs={"rows": 4}),
            "key_inquiry": forms.Textarea(attrs={"rows": 2}),
            "activities": forms.Textarea(attrs={"rows": 4}),
            "resources": forms.Textarea(attrs={"rows": 3}),
            "assessment": forms.Textarea(attrs={"rows": 2}),
            "reflection": forms.Textarea(attrs={"rows": 2}),
            "competencies": forms.Textarea(attrs={"rows": 2}),
            "values": forms.Textarea(attrs={"rows": 2}),
            "pcis": forms.Textarea(attrs={"rows": 2}),
        }


class LessonPlanForm(forms.ModelForm):
    class Meta:
        model = LessonPlan
        fields = [
            "school_class", "subject", "lesson_date", "title", "scheme_entry",
            "timetable",
        ]
        widgets = {"lesson_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(
        self, *args, school=None, user=None, can_manage=False,
        can_control=False, **kwargs
    ):
        super().__init__(*args, **kwargs)
        self.school = school
        # Joins apply to the unfiltered/control querysets too: str(obj) on
        # SchoolClass/Timetable/SchemeEntry reads related rows, so a form built
        # without a school (Control Tower) otherwise costs one query per option.
        self.fields["school_class"].queryset = (
            self.fields["school_class"].queryset.select_related("stream")
        )
        self.fields["scheme_entry"].queryset = (
            self.fields["scheme_entry"].queryset.select_related("scheme", "week")
        )
        self.fields["timetable"].queryset = self.fields["timetable"].queryset.select_related(
            "class_obj__stream", "subject", "timeslot"
        )
        if school:
            # Dropdown labels are built with str(obj), and SchoolClass/Timetable/
            # SchemeEntry __str__ touch related rows. Without these joins every
            # option cost its own query (382 per dashboard render).
            self.fields["school_class"].queryset = SchoolClass.objects.filter(
                school=school
            ).select_related("stream")
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            platform_schemes = Q(scheme__school__isnull=True)
            if not can_control:
                # Schools only plan from platform schemes Control Tower has
                # published and explicitly made reusable.
                platform_schemes = Q(
                    scheme__school__isnull=True, scheme__status="published"
                )
            self.fields["scheme_entry"].queryset = (
                self.fields["scheme_entry"].queryset.filter(
                    Q(scheme__school=school) | platform_schemes
                ).select_related("scheme", "week")
            )
            self.fields["timetable"].queryset = (
                self.fields["timetable"].queryset
                .filter(school=school)
                .select_related("class_obj__stream", "subject", "timeslot")
            )
            if user and not can_manage:
                self.fields["scheme_entry"].queryset = (
                    self.fields["scheme_entry"].queryset.filter(
                        Q(scheme__teacher=user) | Q(scheme__teacher__isnull=True)
                    )
                )
                self.fields["timetable"].queryset = (
                    self.fields["timetable"].queryset.filter(teacher__user=user)
                )

    def clean(self):
        cleaned = super().clean()
        school_id = getattr(self.school, "id", None)
        school_class = cleaned.get("school_class")
        subject = cleaned.get("subject")
        entry = cleaned.get("scheme_entry")
        timetable = cleaned.get("timetable")
        for field, value in (("school_class", school_class), ("subject", subject)):
            if value and value.school_id != school_id:
                self.add_error(field, "Selection must belong to the lesson school.")
        if entry:
            if entry.scheme.school_id not in {None, school_id}:
                self.add_error("scheme_entry", "Scheme entry must belong to the lesson school or be from a platform-wide scheme.")
            if subject and entry.scheme.subject_id != subject.id:
                self.add_error("scheme_entry", "Scheme entry subject must match the lesson subject.")
        if timetable:
            if timetable.school_id != school_id:
                self.add_error("timetable", "Timetable entry must belong to the lesson school.")
            if subject and timetable.subject_id != subject.id:
                self.add_error("timetable", "Timetable subject must match the lesson subject.")
            if school_class and timetable.class_obj_id != school_class.id:
                self.add_error("timetable", "Timetable class must match the lesson class.")
        return cleaned
