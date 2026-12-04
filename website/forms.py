"""Server-side forms for the public website (demo booking, consultations,
testimonials)."""

from datetime import date

from django import forms

from .models import (
    ConsultationRequest,
    ContactMessage,
    DemoRequest,
    Testimonial,
)


class _HoneypotMixin(forms.Form):
    """Shared anti-spam fields. ``content_ref`` must stay empty — bots fill it."""

    content_ref = forms.CharField(
        required=False, label="", widget=forms.HiddenInput
    )

    def clean_content_ref(self):
        value = self.cleaned_data.get("content_ref", "").strip()
        if value:
            raise forms.ValidationError(
                "Submission rejected (automated form fill detected)."
            )
        return value


class DemoRequestForm(_HoneypotMixin, forms.ModelForm):
    interests = forms.MultipleChoiceField(
        choices=DemoRequest.AREA_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Areas of product interest",
    )
    preferred_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        label="Preferred date (or leave blank and we will contact you)",
        input_formats=["%Y-%m-%d"],
    )

    class Meta:
        model = DemoRequest
        fields = [
            "name", "email", "phone", "organization", "role",
            "student_range", "interests", "demo_format", "preferred_date",
            "message",
        ]
        labels = {
            "name": "Full name",
            "email": "Work email",
            "phone": "Phone number",
            "organization": "School or organization name",
            "role": "Your professional role",
            "student_range": "Approximate student population",
            "demo_format": "Preferred demo format",
            "message": "Message (optional)",
        }
        widgets = {
            "message": forms.Textarea(attrs={"rows": 4}),
        }

    privacy_ack = forms.BooleanField(
        required=False,
        label="I have read the privacy policy and consent to being contacted "
              "about this request.",
    )
    marketing_optin = forms.BooleanField(
        required=False,
        label="Optional: send me occasional product updates.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].widget.attrs.update({"maxlength": 200})
        self.fields["email"].widget.attrs.update({"maxlength": 254})

    def clean_name(self):
        value = self.cleaned_data["name"].strip()
        if len(value) < 2:
            raise forms.ValidationError("Please enter your full name.")
        if any(ch in value for ch in "<>&"):
            raise forms.ValidationError("Names must not contain HTML characters.")
        return value

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean_preferred_date(self):
        value = self.cleaned_data["preferred_date"]
        if value and value < date.today():
            raise forms.ValidationError("The demo date cannot be in the past.")
        return value

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("privacy_ack"):
            self.add_error(
                None,
                "Please acknowledge the privacy policy before submitting.",
            )
        cleaned["interests"] = ",".join(
            code for code in cleaned.get("interests", []) if code
        )
        return cleaned


class ConsultationForm(_HoneypotMixin, forms.ModelForm):
    """Book-a-Consultation form — separate pipeline from demos."""

    preferred_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        label="Preferred date (or leave blank and we will contact you)",
        input_formats=["%Y-%m-%d"],
    )

    class Meta:
        model = ConsultationRequest
        fields = [
            "name", "email", "phone", "organization", "role",
            "student_range", "topic", "consult_format", "preferred_date",
            "message",
        ]
        labels = {
            "name": "Full name",
            "email": "Work email",
            "phone": "Phone number",
            "organization": "School or organization name",
            "role": "Your professional role",
            "student_range": "Approximate student population",
            "topic": "What would you like to discuss?",
            "consult_format": "Preferred session format",
            "message": "What should we cover? (optional)",
        }
        widgets = {
            "message": forms.Textarea(attrs={"rows": 4}),
        }

    privacy_ack = forms.BooleanField(
        required=False,
        label="I have read the privacy policy and consent to being contacted "
              "about this request.",
    )
    marketing_optin = forms.BooleanField(
        required=False,
        label="Optional: send me occasional product updates.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].widget.attrs.update({"maxlength": 200})
        self.fields["email"].widget.attrs.update({"maxlength": 254})
        # Every topic matters — force an explicit choice.
        self.fields["topic"].empty_label = "Select a topic…"

    def clean_name(self):
        value = self.cleaned_data["name"].strip()
        if len(value) < 2:
            raise forms.ValidationError("Please enter your full name.")
        if any(ch in value for ch in "<>&"):
            raise forms.ValidationError("Names must not contain HTML characters.")
        return value

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean_preferred_date(self):
        value = self.cleaned_data["preferred_date"]
        if value and value < date.today():
            raise forms.ValidationError("The consultation date cannot be in the past.")
        return value

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("privacy_ack"):
            self.add_error(
                None,
                "Please acknowledge the privacy policy before submitting.",
            )
        return cleaned


class TestimonialForm(forms.ModelForm):
    consent = forms.BooleanField(
        label="I agree that this testimonial may be published with my name "
              "and role, after review.",
    )

    class Meta:
        model = Testimonial
        fields = ["author", "role", "content"]
        labels = {
            "author": "Your name",
            "role": "Your role / school (optional)",
            "content": "Your testimonial",
        }
        widgets = {"content": forms.Textarea(attrs={"rows": 4})}

    def clean_author(self):
        value = self.cleaned_data["author"].strip()
        if len(value) < 2:
            raise forms.ValidationError("Please enter your name.")
        if any(ch in value for ch in "<>&"):
            raise forms.ValidationError(
                "Names must not contain HTML characters."
            )
        return value

    def clean_content(self):
        value = self.cleaned_data["content"].strip()
        if len(value) < 40:
            raise forms.ValidationError(
                "Please write at least a couple of sentences (40+ characters)."
            )
        allowed = {"http://", "https://"}
        if any(scheme in value.lower() for scheme in allowed):
            raise forms.ValidationError(
                "Testimonials cannot contain links."
            )
        return value


class ContactForm(_HoneypotMixin, forms.ModelForm):
    """The public /contact/ enquiry form.

    Same honeypot and server-side validation as the demo and consultation
    forms; the message must be a real sentence so one-word spam never lands in
    the inbox.
    """

    privacy_ack = forms.BooleanField(
        required=True,
        label="I have read the privacy policy and consent to being contacted",
    )

    class Meta:
        model = ContactMessage
        fields = [
            "name", "email", "phone", "organization", "topic", "message",
            "privacy_ack",
        ]
        labels = {
            "name": "Full name",
            "email": "Email address",
            "phone": "Phone number",
            "organization": "School or organization",
            "topic": "What is this about?",
            "message": "How can we help?",
        }
        widgets = {"message": forms.Textarea(attrs={"rows": 5})}

    def clean_name(self):
        value = self.cleaned_data["name"].strip()
        if len(value) < 2:
            raise forms.ValidationError("Please enter your name.")
        return value

    def clean_message(self):
        value = self.cleaned_data["message"].strip()
        if len(value) < 10:
            raise forms.ValidationError(
                "Please add a little more detail (at least 10 characters)."
            )
        return value
