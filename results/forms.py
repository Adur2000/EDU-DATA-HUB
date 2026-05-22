from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.hashers import make_password
from .models import (
    Result, SchoolFeatureAccess, Subject, Student, Exam,
    Teacher, TeacherPermission, SchoolClass,
    Election, Candidate,
    UserProfile, School,
    Fee, Message, LearningMaterial
)
from .models import User
from django.contrib.auth import get_user_model


# =====================================================
# CUSTOM USER CREATION FORM (SAAS SAFE - FIXED)
# =====================================================


class CustomUserCreationForm(UserCreationForm):
    role = forms.ChoiceField(choices=UserProfile.ROLE_CHOICES)
    school = forms.ModelChoiceField(
        queryset=School.objects.all(),
        required=False
    )

    class Meta:
        model = User
        fields = ("username", "email", "password1", "password2")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data.get("email")

        role = self.cleaned_data.get("role")

        # 🔑 Automatically mark School Admins as staff
        if role == "School Admin":
            user.is_staff = True

        if commit:
            user.save()

            profile = UserProfile.objects.create(
                user=user,
                role=role,
                school=self.cleaned_data.get("school"),
            )

            # 🔑 Add School Admins to the group
            if role == "School Admin":
                school_admin_group, _ = Group.objects.get_or_create(name="School Admin")
                user.groups.add(school_admin_group)

        return user



# =====================================================
# RESULT FORM
# =====================================================
class ResultForm(forms.ModelForm):
    class Meta:
        model = Result
        fields = ["student", "subject", "marks", "exam_date", "exam"]

    def __init__(self, *args, **kwargs):
        teacher = kwargs.pop("teacher", None)
        super().__init__(*args, **kwargs)

        if teacher:
            self.fields["subject"].queryset = Subject.objects.filter(school=teacher.school)
            self.fields["student"].queryset = Student.objects.filter(school=teacher.school)

        self.fields["exam"].queryset = Exam.objects.all()
        self.fields["exam"].empty_label = "Select Exam"


# =====================================================
# EXAM FORM
# =====================================================
class ExamForm(forms.ModelForm):
    class Meta:
        model = Exam
        fields = ["name", "year"]
        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Enter exam name"
            }),
            "year": forms.NumberInput(attrs={
                "class": "form-control",
                "placeholder": "Enter exam year"
            }),
        }


# =====================================================
# TEACHER FORM
# =====================================================
class TeacherForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput)

    class Meta:
        model = Teacher
        fields = ["full_name", "email", "password", "school", "subjects"]
        widgets = {
            "school": forms.Select(attrs={"class": "form-control"}),
            "subjects": forms.SelectMultiple(attrs={"class": "form-control"}),
        }

    def save(self, commit=True):
        teacher = super().save(commit=False)
        teacher.password = make_password(self.cleaned_data["password"])

        if commit:
            teacher.save()
            self.save_m2m()

        return teacher


# =====================================================
# TEACHER PERMISSION FORM
# =====================================================
class TeacherPermissionForm(forms.ModelForm):
    class Meta:
        model = TeacherPermission
        fields = [
            "can_upload_marks",
            "can_view_results",
            "can_manage_students",
            "can_manage_exams"
        ]
        widgets = {
            "can_upload_marks": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "can_view_results": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "can_manage_students": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "can_manage_exams": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


# =====================================================
# STUDENT FORM
# =====================================================


class StudentForm(forms.ModelForm):

    class Meta:
        model = Student
        fields = [
            "student_id",
            "name",
            "student_class",
            "date_of_birth",
            "fee_due",
            "fee_paid",
            "prefect_of_class",
            "parent_name",
            "parent_phone",
        ]

        widgets = {
            "student_id": forms.TextInput(attrs={"class": "form-control"}),
            "name": forms.TextInput(attrs={"class": "form-control"}),

            "student_class": forms.Select(attrs={"class": "form-control"}),

            "date_of_birth": forms.DateInput(
                attrs={"class": "form-control", "type": "date"}
            ),

            "fee_due": forms.NumberInput(attrs={"class": "form-control"}),
            "fee_paid": forms.NumberInput(attrs={"class": "form-control"}),

            "parent_name": forms.TextInput(attrs={"class": "form-control"}),
            "parent_phone": forms.TextInput(attrs={"class": "form-control"}),

            "prefect_of_class": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
        }

        labels = {
            "parent_name": "Parent / Guardian Name",
            "parent_phone": "Parent / Guardian Phone Number",
        }

# =====================================================
# ELECTION FORM
# =====================================================
class ElectionForm(forms.ModelForm):
    class Meta:
        model = Election
        fields = ["title", "election_type", "start_date", "end_date"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "election_type": forms.Select(attrs={"class": "form-control"}),
            "start_date": forms.DateTimeInput(attrs={"class": "form-control", "type": "datetime-local"}),
            "end_date": forms.DateTimeInput(attrs={"class": "form-control", "type": "datetime-local"}),
        }


# =====================================================
# CANDIDATE FORM
# =====================================================
class CandidateForm(forms.ModelForm):
    class Meta:
        model = Candidate
        fields = ["name", "election"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "election": forms.Select(attrs={"class": "form-control"}),
        }


# =====================================================
# FEE FORM
# =====================================================
class FeeForm(forms.ModelForm):

    class Meta:
        model = Fee
        fields = [
            "student",
            "amount",
            "date_paid",
            "payment_method"
        ]

        widgets = {
            "date_paid": forms.DateInput(attrs={"type": "date", "class": "form-control"}),
            "payment_method": forms.Select(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)  # ✅ safely remove user

        super().__init__(*args, **kwargs)

        # Role-based filtering
        if user and hasattr(user, "userprofile"):

            role = user.userprofile.role

            if role == "School Admin":
                self.fields["student"].queryset = Student.objects.filter(
                    school=user.userprofile.school
                )

            elif role == "CEO":
                self.fields["student"].queryset = Student.objects.all()

# =====================================================
# MESSAGE FORM
# =====================================================
class MessageForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ["recipient", "subject", "body"]
        widgets = {
            "subject": forms.TextInput(attrs={"class": "form-control"}),
            "body": forms.Textarea(attrs={"class": "form-control"}),
        }


# =====================================================
# LEARNING MATERIAL FORM
# =====================================================
class LearningMaterialForm(forms.ModelForm):
    class Meta:
        model = LearningMaterial
        fields = ["title", "material_type", "file"]
        from django import forms
from .models import School

class SchoolForm(forms.ModelForm):
    class Meta:
        model = School
        fields = ["name", "logo", "address", "phone", "email"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Enter school name"}),
            "address": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "Enter address"}),
            "phone": forms.TextInput(attrs={"class": "form-control", "placeholder": "Enter phone number"}),
            "email": forms.EmailInput(attrs={"class": "form-control", "placeholder": "Enter email address"}),
        }



class UserForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput)

    class Meta:
        model = User   # <-- FIXED: use User here
        fields = ["username", "email", "password", "role", "school"]

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])  # hash password
        if commit:
            user.save()
        return user


class SchoolFeatureAccessForm(forms.ModelForm):
    class Meta:
        model = SchoolFeatureAccess
        fields = ["students", "teachers", "attendance", "exams", "finance"]
        


User = get_user_model()

class EditProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "image"]  # include your image field
