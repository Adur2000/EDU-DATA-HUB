"""Discipline module forms."""
from django import forms
from django.contrib.auth import get_user_model

from results.models import Student
from results.tenant import school_users
from .models import (
    BehaviorCategory,
    BehaviorRecord,
    EscalationRule,
    InterventionPlan,
    ProbationRecord,
)

User = get_user_model()


def _attrs(extra=""):
    return {"class": f"disc-input {extra}".strip()}


class BehaviorCategoryForm(forms.ModelForm):
    class Meta:
        model = BehaviorCategory
        fields = ["name", "type", "default_points", "description",
                  "is_serious", "is_active"]
        widgets = {
            "name": forms.TextInput(attrs=_attrs()),
            "type": forms.Select(attrs=_attrs()),
            "default_points": forms.NumberInput(attrs=_attrs()),
            "description": forms.Textarea(attrs={**_attrs(), "rows": 2}),
        }


class BehaviorRecordForm(forms.ModelForm):
    """Full behavior entry form (with evidence upload)."""

    class Meta:
        model = BehaviorRecord
        fields = [
            "student", "category", "points", "description", "location",
            "witness", "attachments",
        ]
        widgets = {
            "student": forms.Select(attrs=_attrs()),
            "category": forms.Select(attrs=_attrs("disc-category-select")),
            "points": forms.NumberInput(attrs=_attrs()),
            "description": forms.Textarea(attrs={**_attrs(), "rows": 3}),
            "location": forms.TextInput(attrs=_attrs()),
            "witness": forms.TextInput(attrs=_attrs()),
        }

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        if school is not None:
            self.fields["student"].queryset = Student.objects.filter(
                school=school
            ).order_by("name")
            self.fields["category"].queryset = BehaviorCategory.objects.filter(
                school=school, is_active=True
            )
        self.fields["points"].required = False
        self.fields["points"].help_text = "Defaults to the category value"


class QuickBehaviorForm(forms.Form):
    """Dashboard quick-entry: student, category, points override, note."""

    student = forms.ModelChoiceField(
        queryset=Student.objects.none(), widget=forms.Select(attrs=_attrs())
    )
    category = forms.ModelChoiceField(
        queryset=BehaviorCategory.objects.none(),
        widget=forms.Select(attrs=_attrs("disc-category-select")),
    )
    points = forms.IntegerField(
        required=False,
        widget=forms.NumberInput(attrs={**_attrs(), "placeholder": "Category default"}),
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={**_attrs(), "rows": 2}),
        label="Short note",
    )

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        if school is not None:
            self.fields["student"].queryset = Student.objects.filter(
                school=school
            ).order_by("name")
            self.fields["category"].queryset = BehaviorCategory.objects.filter(
                school=school, is_active=True
            )


class EscalationRuleForm(forms.ModelForm):
    class Meta:
        model = EscalationRule
        fields = ["threshold_points", "action", "notify_parent",
                  "notify_counselor", "is_active"]
        widgets = {
            "threshold_points": forms.NumberInput(attrs=_attrs()),
            "action": forms.Select(attrs=_attrs()),
        }


class InterventionPlanForm(forms.ModelForm):
    class Meta:
        model = InterventionPlan
        fields = ["student", "type", "assigned_to", "start_date", "end_date",
                  "progress_notes", "status", "outcome"]
        widgets = {
            "student": forms.Select(attrs=_attrs()),
            "type": forms.Select(attrs=_attrs()),
            "assigned_to": forms.Select(attrs=_attrs()),
            "start_date": forms.DateInput(attrs={**_attrs(), "type": "date"}),
            "end_date": forms.DateInput(attrs={**_attrs(), "type": "date"}),
            "progress_notes": forms.Textarea(attrs={**_attrs(), "rows": 3}),
            "outcome": forms.Textarea(attrs={**_attrs(), "rows": 2}),
        }

    def __init__(self, *args, school=None, allow_all=False, **kwargs):
        """Scope the student and assignee pickers to one school.

        Both the student and the assignee picker used to be the model
        default (every record on the platform), exposing other schools'
        staff, students and parents — whose usernames are their phone
        numbers. Both follow exactly the same rule as ``MessageForm``'s
        recipient picker: a resolved school wins, a Control Tower caller
        with no school may pick anything, and anybody else without a school
        is offered nobody.
        """
        super().__init__(*args, **kwargs)
        if school is not None:
            self.fields["student"].queryset = Student.objects.filter(
                school=school
            ).order_by("name")
            assignees = school_users(school)
        elif allow_all:
            self.fields["student"].queryset = Student.objects.all().order_by(
                "name")
            assignees = User.objects.filter(is_active=True)
        else:
            self.fields["student"].queryset = Student.objects.none()
            assignees = User.objects.none()
        self.fields["assigned_to"].queryset = assignees.order_by(
            "first_name", "username")


class ProbationRecordForm(forms.ModelForm):
    class Meta:
        model = ProbationRecord
        fields = ["student", "reason", "start_date", "end_date", "status",
                  "improvement_notes"]
        widgets = {
            "student": forms.Select(attrs=_attrs()),
            "reason": forms.Textarea(attrs={**_attrs(), "rows": 2}),
            "start_date": forms.DateInput(attrs={**_attrs(), "type": "date"}),
            "end_date": forms.DateInput(attrs={**_attrs(), "type": "date"}),
            "improvement_notes": forms.Textarea(attrs={**_attrs(), "rows": 2}),
        }

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        if school is not None:
            self.fields["student"].queryset = Student.objects.filter(
                school=school
            ).order_by("name")
