from django import forms

from results.models import AcademicYear, School, SchoolClass, Subject, Term

from .models import (
    AcademicCalendar, Curriculum, CurriculumDocument, CurriculumLevel,
    CurriculumVersion, Grade, LearningArea, LessonPlan, SchemeOfWork,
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


class AcademicCalendarForm(forms.ModelForm):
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

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user and not user.is_superuser:
            self.fields["school"].queryset = School.objects.filter(pk=user.school_id)
            self.fields["school"].initial = user.school_id
            self.fields["academic_year"].queryset = AcademicYear.objects.filter(school=user.school)
            self.fields["term"].queryset = Term.objects.filter(school=user.school)


class SchemeForm(forms.ModelForm):
    class Meta:
        model = SchemeOfWork
        fields = ["school", "academic_year", "term", "grade", "subject", "calendar", "title"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user and not user.is_superuser:
            school = user.school
            self.fields["school"].queryset = School.objects.filter(pk=user.school_id)
            self.fields["school"].initial = user.school_id
            self.fields["academic_year"].queryset = AcademicYear.objects.filter(school=school)
            self.fields["term"].queryset = Term.objects.filter(school=school)
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            self.fields["calendar"].queryset = AcademicCalendar.objects.filter(
                school__in=[school, None]
            )


class LessonPlanForm(forms.ModelForm):
    class Meta:
        model = LessonPlan
        fields = [
            "school_class", "subject", "lesson_date", "title", "scheme_entry",
            "timetable",
        ]
        widgets = {"lesson_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        if school:
            self.fields["school_class"].queryset = SchoolClass.objects.filter(school=school)
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            self.fields["scheme_entry"].queryset = (
                self.fields["scheme_entry"].queryset.filter(scheme__school=school)
            )
            self.fields["timetable"].queryset = (
                self.fields["timetable"].queryset.filter(school=school)
            )
