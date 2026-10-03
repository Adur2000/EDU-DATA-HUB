from django import forms
from django.db.models import Q

from results.models import AcademicYear, School, SchoolClass, Subject, Term

from .models import (
    AcademicCalendar, Curriculum, CurriculumDocument, CurriculumLevel,
    CurriculumVersion, Grade, LearningArea, LessonPlan, Resource, SchemeOfWork,
)


class CurriculumDocumentForm(forms.ModelForm):
    curriculum_name = forms.CharField(max_length=120, initial="CBC")
    curriculum_code = forms.SlugField(max_length=40, initial="cbc")
    version_label = forms.CharField(max_length=80, initial="Official")
    version_year = forms.IntegerField(min_value=1900, max_value=2200)
    level_name = forms.CharField(max_length=100, initial="Basic Education")
    grade_name = forms.CharField(max_length=100)
    grade_code = forms.SlugField(max_length=40)
    learning_area_name = forms.CharField(max_length=120)
    learning_area_code = forms.SlugField(max_length=50)

    class Meta:
        model = CurriculumDocument
        fields = ["title", "publisher", "source_year", "file"]
        widgets = {"file": forms.ClearableFileInput(attrs={"accept": ".pdf"})}

    def save(self, user=None, commit=True):
        curriculum, _ = Curriculum.objects.get_or_create(
            code=self.cleaned_data["curriculum_code"],
            defaults={"name": self.cleaned_data["curriculum_name"]},
        )
        version, _ = CurriculumVersion.objects.get_or_create(
            curriculum=curriculum,
            label=self.cleaned_data["version_label"],
            year=self.cleaned_data["version_year"],
        )
        level, _ = CurriculumLevel.objects.get_or_create(
            curriculum=curriculum, name=self.cleaned_data["level_name"]
        )
        grade, _ = Grade.objects.get_or_create(
            level=level,
            code=self.cleaned_data["grade_code"],
            defaults={"name": self.cleaned_data["grade_name"]},
        )
        area, _ = LearningArea.objects.get_or_create(
            curriculum=curriculum,
            code=self.cleaned_data["learning_area_code"],
            defaults={"name": self.cleaned_data["learning_area_name"]},
        )
        document = super().save(commit=False)
        document.curriculum_version = version
        document.grade = grade
        document.learning_area = area
        document.uploaded_by = user
        if commit:
            document.save()
        return document


class ResourceForm(forms.ModelForm):
    """Control Tower upload for textbooks, guides and other resources."""

    curriculum_name = forms.CharField(max_length=120, initial="CBC")
    curriculum_code = forms.SlugField(max_length=40, initial="cbc")
    version_label = forms.CharField(max_length=80, initial="Official")
    version_year = forms.IntegerField(min_value=1900, max_value=2200)
    grade_name = forms.CharField(max_length=100)
    grade_code = forms.SlugField(max_length=40)
    learning_area_name = forms.CharField(max_length=120)
    learning_area_code = forms.SlugField(max_length=50)

    class Meta:
        model = Resource
        fields = [
            "title", "resource_type", "author", "publisher", "publication_year",
            "description", "file",
        ]
        widgets = {"file": forms.ClearableFileInput(attrs={"accept": ".pdf"})}

    def save(self, commit=True):
        curriculum, _ = Curriculum.objects.get_or_create(
            code=self.cleaned_data["curriculum_code"],
            defaults={"name": self.cleaned_data["curriculum_name"]},
        )
        version, _ = CurriculumVersion.objects.get_or_create(
            curriculum=curriculum,
            label=self.cleaned_data["version_label"],
            year=self.cleaned_data["version_year"],
        )
        level, _ = CurriculumLevel.objects.get_or_create(
            curriculum=curriculum, name="Basic Education"
        )
        grade, _ = Grade.objects.get_or_create(
            level=level,
            code=self.cleaned_data["grade_code"],
            defaults={"name": self.cleaned_data["grade_name"]},
        )
        area, _ = LearningArea.objects.get_or_create(
            curriculum=curriculum,
            code=self.cleaned_data["learning_area_code"],
            defaults={"name": self.cleaned_data["learning_area_name"]},
        )
        resource = super().save(commit=False)
        resource.curriculum_version = version
        resource.grade = grade
        resource.learning_area = area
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
