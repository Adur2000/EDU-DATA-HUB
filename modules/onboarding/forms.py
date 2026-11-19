from django import forms

from .models import (
    ClientOnboarding,
    DocumentTemplate,
    OnboardingEmailTemplate,
    OnboardingSettings,
    Subprocessor,
)


class ClientOnboardingForm(forms.ModelForm):
    # JSONField would demand JSON syntax in the browser; accept a plain
    # comma-separated list and normalise it to a list in clean_*.
    selected_modules = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={
            "rows": 2,
            "placeholder": "Comma-separated module keys, e.g. students, exams, library",
        }),
    )

    class Meta:
        model = ClientOnboarding
        fields = [
            "school", "legal_name", "trading_name", "registration_number", "country",
            "customer_type", "physical_address", "postal_address", "contact_email",
            "contact_phone", "website", "campuses", "representative_name",
            "representative_title", "representative_email", "plan", "selected_modules",
            "student_count", "teacher_count", "admin_count", "billing_frequency",
            "currency", "subscription_amount", "implementation_fee", "tax_rate",
            "payment_method", "start_date", "end_date", "governing_law",
            "dispute_resolution_location", "data_hosting_location", "assigned_to",
            "notes", "internal_notes",
        ]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3}),
            "internal_notes": forms.Textarea(attrs={"rows": 3}),
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from results.models import School, SubscriptionPlan

        self.fields["school"].queryset = School.objects.order_by("name")
        self.fields["school"].required = False
        self.fields["plan"].queryset = SubscriptionPlan.objects.order_by("name")
        self.fields["plan"].required = False
        self.fields["assigned_to"].required = False
        self.fields["selected_modules"].required = False
        self.fields["selected_modules"].help_text = (
            "Stored as a list. These are the modules quoted in the agreement and order form."
        )

    def clean_selected_modules(self):
        value = self.cleaned_data.get("selected_modules") or ""
        if isinstance(value, str):
            return [m.strip() for m in value.split(",") if m.strip()]
        return list(value)


class DocumentTemplateForm(forms.ModelForm):
    class Meta:
        model = DocumentTemplate
        fields = [
            "doc_type", "title", "jurisdiction", "customer_type", "body",
            "effective_date", "review_date", "legal_reviewer", "notes",
        ]
        widgets = {
            "body": forms.Textarea(attrs={"rows": 26, "class": "ob-editor", "spellcheck": "true"}),
            "effective_date": forms.DateInput(attrs={"type": "date"}),
            "review_date": forms.DateInput(attrs={"type": "date"}),
        }


class SubprocessorForm(forms.ModelForm):
    class Meta:
        model = Subprocessor
        fields = [
            "name", "service_provided", "country", "storage_location",
            "data_categories", "processing_purpose", "transfer_details",
            "safeguards", "status", "last_reviewed",
        ]
        widgets = {"last_reviewed": forms.DateInput(attrs={"type": "date"})}


class OnboardingSettingsForm(forms.ModelForm):
    class Meta:
        model = OnboardingSettings
        exclude = ["id", "singleton_key", "updated_at"]
        widgets = {
            "retention_summary": forms.Textarea(attrs={"rows": 2}),
        }


class OnboardingEmailTemplateForm(forms.ModelForm):
    class Meta:
        model = OnboardingEmailTemplate
        fields = ["label", "subject", "body", "is_active"]
        widgets = {"body": forms.Textarea(attrs={"rows": 12})}
