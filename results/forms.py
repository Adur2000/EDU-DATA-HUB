from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.hashers import make_password
from .models import (
    Result, SchoolFeatureAccess, Subject, Student, Exam,
    Teacher, TeacherPermission, SchoolClass, Stream, TimeSlot,
    Election, Candidate, UserProfile, School, SchoolGroup,
    Fee, Message, LearningMaterial, Term,
    SubscriptionPlan, TuitionEntitlement, StaffRecord, StaffPermission,
    StaffDepartment,
)
from .task_presets import TASK_CHOICES

from django.contrib.auth import get_user_model

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

User = get_user_model()

# =====================================================
# CUSTOM USER CREATION FORM (SAAS SAFE - FIXED)
# =====================================================

class CustomUserCreationForm(UserCreationForm):
    role = forms.ChoiceField(choices=list(UserProfile.ROLE_CHOICES) + [
        ("staff", "Support Staff")])
    school = forms.ModelChoiceField(
        queryset=School.objects.all(),
        required=False
    )
    # Multi-campus accounts belong to a group of schools, not one school.
    school_group = forms.ModelChoiceField(
        queryset=SchoolGroup.objects.order_by("name"),
        required=False,
        label="School group",
        help_text="Required for a Group Admin — they land in the group console.",
    )
    full_name = forms.CharField(
        max_length=255, required=False,
        label="Full name",
        help_text="Used for the teacher or staff record.",
    )
    phone = forms.CharField(
        max_length=30, required=False, label="Phone number")
    # Multiplexe: a person can hold several extra modules (a librarian who
    # also runs transport). Each preset stays additive, so ticking more never
    # removes an existing grant.
    task = forms.MultipleChoiceField(
        choices=[(value, label) for value, label in TASK_CHOICES if value],
        required=False,
        label="Additional module access",
        widget=forms.CheckboxSelectMultiple,
        help_text=(
            "Each option grants its module on their dashboard. Choose one or "
            "more; leave all unticked to configure permissions manually."
        ),
    )
    staff_role = forms.ChoiceField(
        choices=StaffRecord.ROLE_CHOICES, required=False,
        initial="Support Staff", label="Staff role",
    )

    def clean(self):
        cleaned = super().clean()
        role = (cleaned.get("role") or "").lower()
        if role in ("teacher", "staff") and not cleaned.get("school"):
            raise forms.ValidationError(
                "Select a school for a teacher or support-staff account.")
        if role == "group_admin":
            if not cleaned.get("school_group"):
                raise forms.ValidationError(
                    "Select the school group this Group Admin manages.")
            cleaned["school"] = None
        return cleaned

    class Meta:
        model = User
        fields = ("username", "email", "password1", "password2")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data.get("email")

        role = self.cleaned_data.get("role")

        # Keep the canonical User.role in sync — the whole permission system
        # authorises on User.role, while UserProfile.role is legacy display.
        user.role = role.lower() if role else "student"
        # Same for the school link: the permission system reads user.school.
        user.school = self.cleaned_data.get("school")
        # A group admin/staff login is scoped to the group, never one school.
        user.school_group = self.cleaned_data.get("school_group")

        if role == "School Admin":
            user.is_staff = True

        if commit:
            user.save()

            profile, _ = UserProfile.objects.update_or_create(
                user=user,
                defaults={
                    "role": role,
                    "school": self.cleaned_data.get("school"),
                },
            )

            if role == "School Admin":
                school_admin_group, _ = Group.objects.get_or_create(name="School Admin")
                user.groups.add(school_admin_group)

            # Control Tower can create a linked teacher or support-staff
            # record directly. The task preset then opens the matching
            # modules on that person's portal without a second setup step.
            school = self.cleaned_data.get("school")
            task = self.cleaned_data.get("task")
            display_name = (
                self.cleaned_data.get("full_name", "").strip()
                or user.get_full_name().strip()
                or user.username
            )
            if school and role.lower() == "teacher":
                teacher = Teacher.objects.filter(
                    school=school, email__iexact=user.email or "__none__").first()
                if teacher is None:
                    teacher = Teacher(school=school, email=user.email or None)
                teacher.full_name = display_name
                teacher.user = user
                teacher.save()
                from .task_presets import apply_task_to_teacher
                apply_task_to_teacher(teacher, task)
            elif school and role.lower() == "staff":
                record = StaffRecord.objects.filter(
                    school=school, user=user).first()
                if record is None:
                    record = StaffRecord.objects.create(
                        school=school, user=user, name=display_name,
                        role=self.cleaned_data.get("staff_role") or "Support Staff",
                        email=user.email or None,
                        phone=self.cleaned_data.get("phone") or None,
                    )
                else:
                    record.name = display_name
                    record.email = user.email or None
                    record.phone = self.cleaned_data.get("phone") or None
                    record.save(update_fields=["name", "email", "phone"])
                from .task_presets import apply_task_to_staff
                apply_task_to_staff(record, task)

        return user

class TuitionClientCreationForm(UserCreationForm):
    """Provision a **tuition-only customer** from Control Tower → Add User.

    One submission creates the whole tenant:

    * a standalone ``School`` (``tenant_mode = "tuition_only"``) — the centre
      never sees the school-management platform,
    * an assignment to the **central plan catalogue** (``SubscriptionPlan`` —
      the same rows the CEO edits in System Settings, so pricing stays in one
      place; a tuition-only tier is simply another row in that catalogue),
    * the ``TuitionEntitlement`` that opens Tuition Management for it,
    * the admin login that lands in the Tuition Room after sign-in.
    """

    centre_name = forms.CharField(
        label="Tuition centre name", max_length=255,
        widget=forms.TextInput(attrs={
            "placeholder": "e.g. Bright Future Tuition Centre"}))
    centre_code = forms.CharField(
        label="Centre code", required=False, max_length=20,
        widget=forms.TextInput(attrs={"placeholder": "Auto-generated if blank"}))
    plan_id = forms.ChoiceField(
        label="Payment plan (central catalogue)", choices=[])
    tuition_plan = forms.ChoiceField(
        label="Tuition package", choices=TuitionEntitlement.PLAN_CHOICES,
        initial="standard")
    entitlement_status = forms.ChoiceField(
        label="Tuition access",
        choices=(("active", "Active — paying customer"),
                 ("trial", "Trial")),
        initial="active")
    end_date = forms.DateField(
        label="Renews / expires on", required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}))

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "password1", "password2")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Plans are seeded, never redefined: the picker is driven by the same
        # catalogue every other product is billed from.
        from .plans import seed_default_plans
        seed_default_plans()
        self.fields["plan_id"].choices = [
            (str(p.pk), f"{p.name} — KES {p.price:,.0f} / "
                        f"{p.get_billing_cycle_display().lower()}")
            for p in SubscriptionPlan.objects.filter(
                is_active=True, audience="tuition"
            ).order_by("sort_order", "pk")
        ]
        self.fields["plan_id"].initial = (
            self.fields["plan_id"].choices[0][0]
            if self.fields["plan_id"].choices else "")
        self.fields["end_date"].help_text = (
            "Leave blank for no expiry — the Control Tower can always renew "
            "or suspend it later.")


def _exam_label(exam):
    """Dropdown label: 'End Term 1 (2026)' so the same exam name in a
    different year stays distinguishable instead of duplicating."""
    if exam.year:
        return f"{exam.name} ({exam.year})"
    return exam.name


class ResultForm(forms.ModelForm):

    term = forms.ModelChoiceField(
        queryset=Term.objects.all().order_by("name"),
        required=True,
        empty_label="Select Term"
    )

    class Meta:
        model = Result
        fields = [
            "student",
            "subject",
            "marks",
            "exam_date",
            "term",
            "exam",
        ]

    def __init__(self, *args, **kwargs):

        teacher = kwargs.pop("teacher", None)
        school = kwargs.pop("school", None)

        if school is None and teacher is not None:
            school = teacher.school

        super().__init__(*args, **kwargs)

        # ==========================================
        # SCHOOL-SCOPED, DEDUPLICATED DROPDOWNS
        # (a subject / term / exam name never repeats; the same exam name
        #  in a different year stays visible with the year attached)
        # ==========================================
        student_qs = Student.objects.all()
        subject_qs = Subject.objects.all()
        exam_qs = Exam.objects.all()
        term_qs = Term.objects.all()

        if school is not None:
            student_qs = Student.objects.filter(school=school)
            subject_qs = Subject.objects.filter(school=school)
            exam_qs = Exam.objects.filter(school=school)
            term_qs = Term.objects.filter(school=school)

        # ── Students ──
        self.fields["student"].queryset = student_qs.order_by("name")

        # ── Subjects: one entry per subject name ──
        seen_subjects = {}
        for subj in subject_qs.order_by("name"):
            if subj.name not in seen_subjects:
                seen_subjects[subj.name] = subj
        self.fields["subject"].queryset = Subject.objects.filter(
            id__in=[s.id for s in seen_subjects.values()]
        ).order_by("name")

        # ── Terms: one entry per term name ──
        seen_terms = {}
        for t in term_qs.order_by("name"):
            if t.name not in seen_terms:
                seen_terms[t.name] = t
        self.fields["term"].queryset = Term.objects.filter(
            id__in=[t.id for t in seen_terms.values()]
        ).order_by("name")

        # ── Exams: one entry per (name, year, term), label shows the year ──
        self.fields["exam"].label_from_instance = _exam_label

        seen_exams = {}
        for exam in exam_qs.order_by("name", "-year"):
            key = (exam.name, exam.year, exam.term_id)
            if key not in seen_exams:
                seen_exams[key] = exam
        self.fields["exam"].queryset = Exam.objects.filter(
            id__in=[e.id for e in seen_exams.values()]
        ).order_by("name", "-year")

        # ==========================================
        # FILTER EXAMS WHEN TERM IS SELECTED
        # ==========================================
        if "term" in self.data:

            try:
                term_id = int(self.data.get("term"))
                term_exams = exam_qs.filter(term_id=term_id)
            except (ValueError, TypeError):
                term_exams = exam_qs

            seen_term_exams = {}
            for exam in term_exams.order_by("name", "-year"):
                key = (exam.name, exam.year, exam.term_id)
                if key not in seen_term_exams:
                    seen_term_exams[key] = exam
            self.fields["exam"].queryset = Exam.objects.filter(
                id__in=[e.id for e in seen_term_exams.values()]
            ).order_by("name", "-year")

        # ==========================================
        # EDIT MODE
        # ==========================================
        elif self.instance.pk and self.instance.exam:

            selected_term = self.instance.exam.term

            self.fields["term"].initial = selected_term

        self.fields["exam"].empty_label = "Select Exam"

        # ==========================================
        # STYLING
        # ==========================================
        for field in self.fields.values():
            field.widget.attrs.update({
                "class": "form-control"
            })

# =====================================================
# EXAM FORM
# =====================================================
class ExamForm(forms.ModelForm):

    class Meta:
        model = Exam
        fields = [
            "name",
            "term",
            "year",
            "max_score",
            "is_active",
        ]

        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Enter exam name"
            }),

            "term": forms.Select(attrs={
                "class": "form-control"
            }),

            "year": forms.NumberInput(attrs={
                "class": "form-control",
                "placeholder": "Enter exam year"
            }),

            "max_score": forms.NumberInput(attrs={
                "class": "form-control",
                "placeholder": "e.g. 100",
                "min": "1",
            }),

            "is_active": forms.CheckboxInput(attrs={
                "class": "form-check-input",
            }),
        }

# =====================================================
# TEACHER FORM
# =====================================================
class TeacherForm(forms.ModelForm):
    department = forms.ModelChoiceField(
        queryset=StaffDepartment.objects.none(), required=False,
        label="Department",
        help_text="Shared with HR & Payroll; appears on the staff directory and teacher profile.",
    )
    additional_roles = forms.MultipleChoiceField(
        choices=StaffRecord.ROLE_CHOICES, required=False,
        label="Additional roles",
        widget=forms.CheckboxSelectMultiple,
        help_text="Optional — select every extra responsibility this teacher also holds.",
    )
    password = forms.CharField(
        widget=forms.PasswordInput, required=False,
        help_text="Login password for the teacher's portal account (optional).",
    )
    username = forms.CharField(
        max_length=150, required=False,
        help_text=(
            "Login username for the teacher. Leave blank to auto-generate "
            "from the email address."
        ),
    )

    class Meta:
        model = Teacher
        fields = ["full_name", "photo", "email", "tsc_number", "password", "username", "school", "subjects"]
        widgets = {
            "school": forms.Select(attrs={"class": "form-control"}),
            "subjects": forms.SelectMultiple(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        include_task = kwargs.pop("include_task", False)
        school = kwargs.pop("school", None)
        super().__init__(*args, **kwargs)
        self.include_task = include_task
        if school is not None:
            self.fields["department"].queryset = StaffDepartment.objects.filter(
                school=school, is_active=True
            ).order_by("name")
        if self.instance and self.instance.pk:
            staff_record = getattr(self.instance, "staff_record", None)
            if staff_record:
                self.fields["department"].initial = staff_record.department_id
                self.fields["additional_roles"].initial = staff_record.additional_roles or []
        if include_task:
            self.fields["task"] = forms.MultipleChoiceField(
                choices=[(value, label) for value, label in TASK_CHOICES if value],
                required=False,
                label="Additional module access",
                widget=forms.SelectMultiple(attrs={"size": 8}),
                help_text=(
                    "Choose every responsibility this teacher holds — hold Ctrl "
                    "(Cmd on Mac) to select more than one. Each preset opens its "
                    "module on their dashboard and nothing already granted is "
                    "ever removed."
                ),
            )
            # Edit form: pre-tick the presets the teacher already holds so the
            # admin sees their current access instead of an empty list.
            if self.instance and self.instance.pk:
                from .task_presets import matched_task_keys
                self.fields["task"].initial = matched_task_keys(
                    getattr(self.instance, "teacherpermission", None)
                )
        self.fields["tsc_number"].help_text = (
            "Optional — printed in the header of your exported schemes of work."
        )
        # School admins never pick a school — the view enforces their own.
        self.fields["school"].required = False
        self.fields["school"].empty_label = "(auto — your school)"
        self.fields["photo"].help_text = (
            "Optional — PNG or JPG passport photo shown in the teachers "
            "directory."
        )

    def save(self, commit=True):
        teacher = super().save(commit=False)
        # NOTE: Teacher has no password column — the login password belongs to
        # the linked User account, created atomically in the add_teacher view.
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



class StudentForm(forms.ModelForm):
    # Register status is shared with the Admissions Centre. Optional here so
    # the Add Student form (which does not render it) still saves as active.
    enrolment_state = forms.ChoiceField(
        choices=Student.ENROLMENT_STATE_CHOICES,
        required=False,
        label="Register status",
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    class Meta:
        model = Student

        fields = [
            "name",
            "gender",   # ✅ ADDED
            "student_type",  # ✅ Day Scholar / Boarding / Weekly Boarding
            "date_of_birth",
            "student_class",
            "photo",  # ✅ student portrait (optional)
            "parent_name",
            "parent_phone",
            "prefect_of_class",
            "enrolment_state",
        ]

        widgets = {

            "name": forms.TextInput(attrs={
                "class": "form-control"
            }),

            "gender": forms.Select(attrs={   # ✅ ADDED
                "class": "form-control"
            }),

            "student_type": forms.Select(attrs={   # ✅ ADDED
                "class": "form-control"
            }),

            "date_of_birth": forms.DateInput(attrs={
                "class": "form-control",
                "type": "date"
            }),

            "student_class": forms.Select(attrs={
                "class": "form-control"
            }),

            "parent_name": forms.TextInput(attrs={
                "class": "form-control"
            }),

            "parent_phone": forms.TextInput(attrs={
                "class": "form-control"
            }),

            "prefect_of_class": forms.CheckboxInput(attrs={
                "class": "form-check-input"
            }),
        }

    def clean_enrolment_state(self):
        return (self.cleaned_data.get("enrolment_state")
                or getattr(self.instance, "enrolment_state", "") or "active")

# =====================================================
# ELECTION FORM
# =====================================================
class ElectionForm(forms.ModelForm):
    class Meta:
        model = Election
        fields = ["title", "election_type", "school", "start_date", "end_date",
                  "allow_parent_voting"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Head Prefect Elections 2026"}),
            "election_type": forms.Select(attrs={"class": "form-control"}),
            "school": forms.Select(attrs={"class": "form-control"}),
            "start_date": forms.DateTimeInput(attrs={"class": "form-control", "type": "datetime-local"}),
            "end_date": forms.DateTimeInput(attrs={"class": "form-control", "type": "datetime-local"}),
            "allow_parent_voting": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


# =====================================================
# CANDIDATE FORM
# =====================================================
#: Common student-leadership positions offered as quick picks in the
#: candidate form (a custom title can still be typed).
POSITION_CHOICES = [
    ("", "Select a position (optional)"),
    ("Head Prefect", "Head Prefect"),
    ("Deputy Head Prefect", "Deputy Head Prefect"),
    ("Class Representative", "Class Representative"),
    ("Sports Captain", "Sports Captain"),
    ("Treasurer", "Treasurer"),
    ("Secretary", "Secretary"),
    ("Health Prefect", "Health Prefect"),
    ("Dining Hall Prefect", "Dining Hall Prefect"),
    ("Library Prefect", "Library Prefect"),
    ("Environment Prefect", "Environment Prefect"),
    ("Chairperson", "Chairperson"),
    ("Vice Chairperson", "Vice Chairperson"),
    ("Organizing Secretary", "Organizing Secretary"),
    ("Committee Member", "Committee Member"),
]


class CandidateForm(forms.ModelForm):
    position = forms.ChoiceField(
        choices=POSITION_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    scope = forms.ChoiceField(
        choices=Candidate.SCOPE_CHOICES,
        required=False,
        initial=Candidate.SCOPE_SCHOOL,
        label="Voted by",
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    eligible_class = forms.ModelChoiceField(
        queryset=SchoolClass.objects.none(),
        required=False,
        label="Class allowed to vote",
        empty_label="— Select class —",
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    class Meta:
        model = Candidate
        fields = ["name", "position", "manifesto"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Candidate full name"}),
            "manifesto": forms.Textarea(attrs={"class": "form-control", "rows": 4, "placeholder": "What does this candidate stand for?"}),
        }

    def __init__(self, *args, school=None, election=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.election = election
        if school is not None:
            self.fields["eligible_class"].queryset = SchoolClass.objects.filter(
                school=school,
            ).order_by("name")
        if election is not None and election.election_type == "staff":
            self.fields.pop("scope", None)
            self.fields.pop("eligible_class", None)

    def clean(self):
        cleaned = super().clean()
        scope = cleaned.get("scope") or Candidate.SCOPE_SCHOOL
        eligible_class = cleaned.get("eligible_class")
        position = (cleaned.get("position") or "").strip()

        if self.election is not None and self.election.election_type == "staff":
            cleaned["scope"] = Candidate.SCOPE_SCHOOL
            cleaned["eligible_class"] = None
            return cleaned

        if scope == Candidate.SCOPE_CLASS:
            if not position:
                self.add_error(
                    "position",
                    "Choose the position this class will vote for.",
                )
            if eligible_class is None:
                self.add_error(
                    "eligible_class",
                    "Choose the class that is allowed to vote for this position.",
                )
            elif self.school is not None and eligible_class.school_id != self.school.id:
                self.add_error("eligible_class", "Choose a class from this school.")
        else:
            cleaned["eligible_class"] = None
            eligible_class = None

        if position and self.election is not None:
            existing = Candidate.objects.filter(
                election=self.election, position=position,
            )
            if scope == Candidate.SCOPE_CLASS:
                # The same position name may be used by several classes (for
                # example, each class electing its own representative), but a
                # whole-school position with that name would be ambiguous.
                existing = existing.filter(scope=Candidate.SCOPE_SCHOOL)
            else:
                existing = existing.exclude(scope=Candidate.SCOPE_SCHOOL)
            if self.instance.pk:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                self.add_error(
                    "scope",
                    f"{position} is already set up for a different voting audience. "
                    "Use the same audience for every candidate in this position.",
                )
        cleaned["scope"] = scope
        return cleaned

from django import forms
from .models import Fee, Student


class FeeForm(forms.ModelForm):

    class Meta:
        model = Fee

        fields = [
            "student",
            "amount",
            "category",
            "payment_method",
            "date_paid",
            "term",   # ✅ ADDED TERM
        ]

        widgets = {

            "student": forms.Select(attrs={
                "class": "form-control"
            }),

            "amount": forms.NumberInput(attrs={
                "class": "form-control"
            }),

            "date_paid": forms.DateInput(attrs={
                "type": "date",
                "class": "form-control"
            }),

            "payment_method": forms.Select(attrs={
                "class": "form-control"
            }),

            "category": forms.Select(attrs={
                "class": "form-control"
            }),

            # =========================
            # NEW: TERM WIDGET
            # =========================
            "term": forms.Select(attrs={
                "class": "form-control"
            }),
        }

    def __init__(self, *args, **kwargs):

        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        # =========================
        # CATEGORY FIXED CHOICES
        # =========================
        self.fields["category"].choices = [
            ("Fee", "Fee"),
            ("Transport", "Transport"),
            ("Lunch", "Lunch"),
            ("Books", "Books"),
            ("Exam", "Exam"),
            ("Other", "Other"),
        ]

        # =========================
        # TERM CHOICES (NEW)
        # =========================
        self.fields["term"].choices = [
            ("Term 1", "Term 1"),
            ("Term 2", "Term 2"),
            ("Term 3", "Term 3"),
        ]

        # =========================
        # ROLE-BASED STUDENT FILTER
        # =========================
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
    gender = forms.ChoiceField(
        required=False,
        choices=[("", "Not set")] + list(User.GENDERS),
        label="FunZone rival",
        help_text="Rita for female, Morio for male or not set.",
    )

    class Meta:
        model = User   # <-- FIXED: use User here
        fields = ["username", "email", "password", "role", "school", "gender"]

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])  # hash password
        if commit:
            user.save()
        return user


class SchoolFeatureAccessForm(forms.ModelForm):
    class Meta:
        model = SchoolFeatureAccess
        fields = [
            "students", "teachers", "attendance", "exams", "finance",
            "results", "classes", "timetable", "library", "events",
            "alumni", "export_results", "teacher_attendance", "accounts",
            "documents", "tuition", "assets", "hr", "fees", "accounting",
            "transport", "health", "communication", "erp", "sports",
            "analytics", "staff", "elections", "approvals", "curriculum",
            "accommodation", "discipline",
        ]
        


User = get_user_model()

class EditProfileForm(forms.ModelForm):
    class Meta:
        model = User
        # ``gender`` is optional: FunZone only uses it to name the practice
        # rival, and a blank answer is allowed.
        fields = ["first_name", "last_name", "email", "gender", "image"]


class SchoolClassForm(forms.ModelForm):

    class Meta:
        model = SchoolClass
        fields = ["name", "stream", "teacher"]

    def __init__(self, *args, **kwargs):
        school = kwargs.pop("school", None)
        super().__init__(*args, **kwargs)

        if school:
            self.fields["teacher"].queryset = Teacher.objects.filter(school=school)
            self.fields["stream"].queryset = Stream.objects.filter(school=school)
        else:
            self.fields["teacher"].queryset = Teacher.objects.none()
            self.fields["stream"].queryset = Stream.objects.none()

        self.fields["stream"].required = True
        self.fields["teacher"].required = True
        
from .models import Stream

class StreamForm(forms.ModelForm):
    class Meta:
        model = Stream
        fields = ["name"]

# forms.py

from django import forms
from .models import Timetable

class TimetableForm(forms.ModelForm):

    class Meta:
        model = Timetable
        # `school` is deliberately absent: it is taken from the signed-in
        # admin's own tenant, never from a dropdown (which used to list every
        # school in the system).
        fields = ["class_obj", "stream", "subject", "teacher", "timeslot", "room"]

    def __init__(self, *args, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.fields["stream"].required = False
        self.fields["stream"].help_text = "Leave blank to use the class's stream."
        if school is not None:
            self.fields["class_obj"].queryset = SchoolClass.objects.filter(
                school=school).select_related("stream")
            self.fields["stream"].queryset = Stream.objects.filter(school=school)
            self.fields["subject"].queryset = Subject.objects.filter(school=school)
            self.fields["teacher"].queryset = Teacher.objects.filter(school=school)
            # Only day-bound slots are valid lesson destinations; legacy
            # time-only rows cannot appear on a weekly grid.
            self.fields["timeslot"].queryset = TimeSlot.objects.filter(
                school=school).exclude(day="").order_by("day", "start_time")

    def clean(self):

        cleaned_data = super().clean()

        teacher = cleaned_data.get("teacher")
        timeslot = cleaned_data.get("timeslot")
        class_obj = cleaned_data.get("class_obj")
        stream = cleaned_data.get("stream")

        # The class already knows its stream; an admin should not have to pick
        # it twice (and it prevents a lesson landing in the wrong stream).
        if class_obj is not None and stream is None and class_obj.stream_id:
            stream = class_obj.stream
            cleaned_data["stream"] = stream

        # Tenant isolation: every selected object must belong to this school.
        if self.school is not None:
            for field in ("teacher", "timeslot", "class_obj", "subject"):
                obj = cleaned_data.get(field)
                if obj is not None and getattr(obj, "school_id", None) != self.school.pk:
                    self.add_error(field, "That record belongs to another school.")
            if stream is not None and getattr(stream, "school_id", None) != self.school.pk:
                self.add_error("stream", "That stream belongs to another school.")

        if teacher and timeslot:

            conflict = Timetable.objects.filter(
                teacher=teacher,
                timeslot=timeslot,
                school=self.school,
            )

            if self.instance.pk:
                conflict = conflict.exclude(pk=self.instance.pk)

            if conflict.exists():
                raise forms.ValidationError(
                    "This teacher is already booked at this time."
                )

        if class_obj and timeslot:

            conflict = Timetable.objects.filter(
                class_obj=class_obj,
                stream=stream,
                timeslot=timeslot,
                school=self.school,
            )

            if self.instance.pk:
                conflict = conflict.exclude(pk=self.instance.pk)

            if conflict.exists():
                raise forms.ValidationError(
                    "This class already has a lesson at this time."
                )

        return cleaned_data
    


from .models import TimeSlot

class TimeSlotForm(forms.ModelForm):
    class Meta:
        model = TimeSlot
        fields = ["day", "start_time", "end_time"]
        widgets = {
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
        }
    

from django import forms
from .models import TuitionAssignment

class TuitionAssignmentForm(forms.ModelForm):
    class Meta:
        model = TuitionAssignment
        fields = "__all__"