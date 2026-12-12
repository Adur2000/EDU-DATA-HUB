"""Accommodation module forms (ModelForms for all five models)."""
from django import forms

from results.models import Student
from .models import Bed, BedAllocation, BedType, Dormitory, Room


def _attrs(widget_extra=""):
    return {"class": f"acc-input {widget_extra}".strip()}


class DormitoryForm(forms.ModelForm):
    class Meta:
        model = Dormitory
        fields = ["name", "gender", "warden", "capacity", "is_active"]
        widgets = {
            "name": forms.TextInput(attrs=_attrs()),
            "gender": forms.Select(attrs=_attrs()),
            "warden": forms.Select(attrs=_attrs()),
            "capacity": forms.NumberInput(attrs=_attrs()),
            "is_active": forms.CheckboxInput(attrs={"class": "acc-check"}),
        }


class RoomForm(forms.ModelForm):
    class Meta:
        model = Room
        fields = ["dormitory", "room_number", "capacity", "is_under_maintenance"]
        widgets = {
            "dormitory": forms.Select(attrs=_attrs()),
            "room_number": forms.TextInput(attrs=_attrs()),
            "capacity": forms.NumberInput(attrs=_attrs()),
            "is_under_maintenance": forms.CheckboxInput(attrs={"class": "acc-check"}),
        }

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        if school is not None:
            self.fields["dormitory"].queryset = Dormitory.objects.filter(
                school=school
            )


class BedTypeForm(forms.ModelForm):
    class Meta:
        model = BedType
        fields = ["name", "description"]
        widgets = {
            "name": forms.TextInput(attrs=_attrs()),
            "description": forms.Textarea(attrs={**_attrs(), "rows": 3}),
        }


class BedForm(forms.ModelForm):
    class Meta:
        model = Bed
        fields = ["room", "bed_number", "bed_type", "is_under_maintenance"]
        widgets = {
            "room": forms.Select(attrs=_attrs()),
            "bed_number": forms.TextInput(attrs=_attrs()),
            "bed_type": forms.Select(attrs=_attrs()),
            "is_under_maintenance": forms.CheckboxInput(attrs={"class": "acc-check"}),
        }

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        if school is not None:
            self.fields["room"].queryset = Room.objects.filter(
                dormitory__school=school
            )
            self.fields["bed_type"].queryset = BedType.objects.filter(school=school)


class BedAllocationForm(forms.ModelForm):
    """Allocation form. Bed queryset is filtered to vacant beds in the
    user's school; the student queryset to the user's school."""

    class Meta:
        model = BedAllocation
        fields = ["student", "bed"]
        widgets = {
            "student": forms.Select(attrs=_attrs("acc-student-select")),
            "bed": forms.Select(attrs=_attrs("acc-bed-select")),
        }

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        if school is not None:
            self.fields["student"].queryset = Student.objects.filter(
                school=school
            ).order_by("name")
            self.fields["bed"].queryset = (
                Bed.objects.filter(
                    room__dormitory__school=school,
                    is_occupied=False,
                    is_under_maintenance=False,
                )
                .select_related("room", "room__dormitory", "bed_type")
                .order_by("room__dormitory__name", "room__room_number", "bed_number")
            )

    def clean(self):
        cleaned = super().clean()
        bed = cleaned.get("bed")
        student = cleaned.get("student")
        if bed is not None and student is not None:
            if bed.is_occupied:
                raise forms.ValidationError(
                    "That bed is already occupied. Pick a vacant bed."
                )
            if bed.is_under_maintenance:
                raise forms.ValidationError(
                    "That bed is under maintenance and cannot be allocated."
                )
            if BedAllocation.objects.filter(
                student=student, is_active=True, vacated_date__isnull=True
            ).exists():
                raise forms.ValidationError(
                    f"{student.name} already has an active bed allocation. "
                    "Vacate it before allocating another."
                )
        return cleaned
