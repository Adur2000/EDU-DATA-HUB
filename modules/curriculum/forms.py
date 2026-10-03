from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from results.models import AcademicYear, School, SchoolClass, Subject, Term

from .models import (
    AcademicCalendar, Curriculum, CurriculumDocument, CurriculumLevel,
    CurriculumVersion, Grade, LearningArea, LessonPlan, Resource, SchemeOfWork,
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


class CurriculumDocumentForm(forms.ModelForm):
    """Curriculum PDF upload.

    Collects EXACTLY the Scheme of Work fields (School · Academic year · Term ·
    Grade · Subject · Calendar · Title) plus the file, so the document always
    lines up with the schemes and lesson plans it feeds. Grade and Subject are
    system dropdowns — never free-typed class names that fail to match.
    """

    class Meta:
        model = CurriculumDocument
        fields = [
            "school", "academic_year", "term", "grade", "subject", "calendar",
            "title", "file",
        ]
        widgets = {"file": forms.ClearableFileInput(attrs={"accept": ".pdf"})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Same scoping as SchemeForm: the shared Term 1/2/3 trio for everyone;
        # school users are pinned to their own school, years, subjects and
        # calendars (Control Tower sees them all).
        self.fields["term"].queryset = _shared_term_queryset()
        is_control = user and (
            user.is_superuser or user.role in {"ceo", "super_admin"}
        )
        if user and not is_control:
            school = user.school
            self.fields["school"].queryset = School.objects.filter(pk=user.school_id)
            self.fields["school"].initial = user.school_id
            self.fields["academic_year"].queryset = AcademicYear.objects.filter(school=school)
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            self.fields["calendar"].queryset = AcademicCalendar.objects.filter(
                Q(school=school) | Q(school__isnull=True)
            )
        # Nullable on legacy rows — required for every new upload (the grade
        # drives retrieval; the rest keeps documents aligned with schemes).
        for name in ("school", "academic_year", "term", "grade", "subject"):
            self.fields[name].required = True
        self.fields["grade"].help_text = (
            "The class this document covers — the same list the Scheme and "
            "Lesson steps use."
        )
        self.fields["subject"].help_text = (
            "Stored as the document's learning area so generation always matches."
        )
        self.order_fields([
            "school", "academic_year", "term", "grade", "subject", "calendar",
            "title", "file",
        ])

    def clean(self):
        cleaned = super().clean()
        school = cleaned.get("school")
        school_id = getattr(school, "id", None)
        for field in ("academic_year", "term", "subject"):
            value = cleaned.get(field)
            if value and value.school_id not in {None, school_id}:
                self.add_error(
                    field,
                    f"{field.replace('_', ' ').title()} must belong to the selected "
                    "school or be a global (platform-wide) record.",
                )
        calendar = cleaned.get("calendar")
        if calendar and calendar.school_id not in {None, school_id}:
            self.add_error(
                "calendar", "Calendar must be global or belong to the selected school."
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
        self.fields["grade"].required = True
        self.fields["grade"].help_text = (
            "The class this book is for — the same list the Scheme step uses."
        )
        self.order_fields([
            "title", "resource_type", "grade", "subject", "author", "publisher",
            "publication_year", "description", "file",
        ])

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
    class Meta:
        model = SchemeOfWork
        fields = ["school", "academic_year", "term", "grade", "subject", "calendar", "title"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Always the shared Term 1/2/3 trio (control and school users alike).
        self.fields["term"].queryset = _shared_term_queryset()
        is_control = user and (
            user.is_superuser or user.role in {"ceo", "super_admin"}
        )
        if user and not is_control:
            school = user.school
            self.fields["school"].queryset = School.objects.filter(pk=user.school_id)
            self.fields["school"].initial = user.school_id
            self.fields["academic_year"].queryset = AcademicYear.objects.filter(school=school)
            self.fields["term"].queryset = _shared_term_queryset()
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            self.fields["calendar"].queryset = AcademicCalendar.objects.filter(
                Q(school=school) | Q(school__isnull=True)
            )

    def clean(self):
        cleaned = super().clean()
        school = cleaned.get("school")
        school_id = getattr(school, "id", None)
        # Academic years and terms are frequently platform-global
        # (school=NULL) — most schools never create their own. Reject only
        # rows that belong to a DIFFERENT school, and accept global ones.
        for field in ("academic_year", "term", "subject"):
            value = cleaned.get(field)
            if value and value.school_id not in {None, school_id}:
                self.add_error(
                    field,
                    f"{field.replace('_', ' ').title()} must belong to the selected school or be a global (platform-wide) record.",
                )
        calendar = cleaned.get("calendar")
        if calendar and calendar.school_id not in {None, school_id}:
            self.add_error("calendar", "Calendar must be global or belong to the selected school.")
        return cleaned


class LessonPlanForm(forms.ModelForm):
    class Meta:
        model = LessonPlan
        fields = [
            "school_class", "subject", "lesson_date", "title", "scheme_entry",
            "timetable",
        ]
        widgets = {"lesson_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, school=None, user=None, can_manage=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        if school:
            self.fields["school_class"].queryset = SchoolClass.objects.filter(school=school)
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            self.fields["scheme_entry"].queryset = (
                self.fields["scheme_entry"].queryset.filter(scheme__school=school)
            )
            self.fields["timetable"].queryset = (
                self.fields["timetable"].queryset.filter(school=school)
            )
            if user and not can_manage:
                self.fields["scheme_entry"].queryset = (
                    self.fields["scheme_entry"].queryset.filter(scheme__teacher=user)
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
            if entry.scheme.school_id != school_id:
                self.add_error("scheme_entry", "Scheme entry must belong to the lesson school.")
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
