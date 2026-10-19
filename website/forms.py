"""Forms for the public website & marketing app.

The demo-booking form is the only public write path; it is hardened with
server-side validation (field lengths, patterns, honeypot) that mirrors the
client-side checks. Nothing here grants any visitor access to the application.
"""
from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator

from .models import (
    DEMO_FORMAT_CHOICES,
    DEMO_INTEREST_CHOICES,
    DEMO_POPULATION_CHOICES,
    DemoRequest,
    FAQ,
    MediaAsset,
    SiteSection,
    Testimonial,
)


class _PlainTextMixin:
    """Reject input that looks like an attempt to smuggle markup/scripts."""

    _MARKER = ("<script", "<iframe", "javascript:", "onerror=", "onload=",
               "<svg", "<style", "expression(", "<!--")

    def strip_markup(cls, value: str) -> str:
        low = (value or "").lower()
        for marker in cls._MARKER:
            if marker in low:
                raise ValidationError("Please remove HTML or script content from this field.")
        return (value or "").strip()


class DemoRequestForm(_PlainTextMixin, forms.ModelForm):
    """Public demo request. All protections are enforced server-side."""

    # Honeypot: real users never see or fill this field. Bots that auto-fill
    # every input get silently dropped (view also checks elapsed time).
    website_url = forms.CharField(required=False, widget=forms.HiddenInput)

    interests = forms.MultipleChoiceField(
        choices=DEMO_INTEREST_CHOICES,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "dw-checks"}),
        required=True,
        error_messages={"required": "Choose at least one area of interest."},
    )

    # Required privacy acknowledgement (not stored — proves consent was given
    # at submission time; the policy itself is linked from the form).
    privacy_ack = forms.BooleanField(
        required=True,
        error_messages={"required":
                        "Please acknowledge the privacy notice to continue."},
    )

    class Meta:
        model = DemoRequest
        fields = [
            "full_name", "work_email", "phone", "school_name",
            "professional_role", "student_population", "demo_format",
            "preferred_at", "contact_to_arrange", "message", "marketing_consent",
        ]
        widgets = {
            "full_name": forms.TextInput(attrs={
                "placeholder": "Jane Wanjiru", "maxlength": 120,
                "autocomplete": "name"}),
            "work_email": forms.EmailInput(attrs={
                "placeholder": "jane@yourschool.ac.ke",
                "autocomplete": "email"}),
            "phone": forms.TextInput(attrs={
                "placeholder": "+254 7XX XXX XXX", "autocomplete": "tel"}),
            "school_name": forms.TextInput(attrs={
                "placeholder": "Sunrise Academy", "autocomplete": "organization"}),
            "professional_role": forms.TextInput(attrs={
                "placeholder": "Principal / Head of Academics"}),
            "student_population": forms.Select(attrs={"class": "dw-select"}),
            "demo_format": forms.RadioSelect,
            "preferred_at": forms.DateTimeInput(attrs={
                "type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "message": forms.Textarea(attrs={
                "rows": 4, "maxlength": 2000,
                "placeholder": "Tell us what you'd like to see (optional)."}),
            "marketing_consent": forms.CheckboxInput,
            "contact_to_arrange": forms.CheckboxInput,
        }
        error_messages = {
            "full_name": {
                "required": "Please enter your full name.",
                "max_length": "Name is too long (max 120 characters).",
            },
            "work_email": {
                "required": "Please enter your work email.",
                "invalid": "Enter a valid email address.",
            },
            "phone": {
                "required": "Please enter a phone number.",
            },
            "school_name": {
                "required": "Please enter your school or organisation name.",
            },
            "professional_role": {
                "required": "Please tell us your role.",
            },
            "student_population": {
                "required": "Choose an approximate student population.",
            },
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("full_name", "work_email", "phone", "school_name",
                     "professional_role"):
            self.fields[name].max_length = (
                DemoRequest._meta.get_field(name).max_length or 200)
        self.fields["message"].required = False
        self.fields["preferred_at"].required = False
        self.fields["marketing_consent"].required = False
        self.fields["marketing_consent"].label = (
            "I agree to receive product updates and news by email (optional)."
        )
        self.fields["contact_to_arrange"].label = (
            "Please contact me to arrange a suitable time."
        )
        # Help text for accessible validation UX
        self.fields["work_email"].help_text = "We use this to confirm your request."
        self.fields["phone"].help_text = "Include the country code."

    # -- field-level validation --------------------------------------------
    def _clean_single(self, field_name: str) -> str:
        value = self.strip_markup(self.data.get(field_name, ""))
        max_len = DemoRequest._meta.get_field(field_name).max_length or 300
        if len(value) > max_len:
            raise ValidationError(f"Maximum {max_len} characters.")
        return value

    def clean_full_name(self):
        value = self._clean_single("full_name")
        if len(value.split()) < 2 and len(value) < 3:
            raise ValidationError("Enter your full name (first and last).")
        return value

    def clean_work_email(self):
        return self._clean_single("work_email").lower()

    def clean_phone(self):
        value = self._clean_single("phone")
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) < 7 or len(digits) > 15:
            raise ValidationError("Enter a valid phone number (7–15 digits).")
        return value

    def clean_school_name(self):
        return self._clean_single("school_name")

    def clean_professional_role(self):
        return self._clean_single("professional_role")

    def clean_message(self):
        msg = (self.data.get("message") or "").strip()
        if not msg:
            return ""
        msg = self.strip_markup(msg)
        if len(msg) > 2000:
            raise ValidationError("Message is too long (max 2000 characters).")
        return msg

    def clean_interests(self):
        interests = super().clean().get("interests") or []
        if not interests:
            raise ValidationError("Choose at least one area of interest.")
        return interests

    def clean_website_url(self):
        # Honeypot must stay empty.
        if (self.data.get("website_url") or "").strip():
            raise ValidationError("Submission rejected.")
        return ""

    def clean(self):
        cleaned = super().clean()
        if not cleaned:
            return cleaned
        if not cleaned.get("contact_to_arrange") and not cleaned.get("preferred_at"):
            self.add_error(
                "preferred_at",
                "Pick a preferred date/time, or tick 'contact me to arrange'.",
            )
        return cleaned

    # -- view helpers -------------------------------------------------------
    def save(self, commit=True) -> DemoRequest:
        obj = super().save(commit=False)
        obj.interests = ",".join(self.cleaned_data["interests"])
        if commit:
            obj.save()
        return obj


class TestimonialForm(_PlainTextMixin, forms.ModelForm):
    """Public testimonial submission → always lands as 'pending' for review."""

    class Meta:
        model = Testimonial
        fields = ["quote", "author_name", "author_role", "school_name",
                  "email", "consent_given"]
        widgets = {
            "quote": forms.Textarea(attrs={
                "rows": 4, "maxlength": 1200,
                "placeholder": "Share your experience with EduData Hub…"}),
            "author_name": forms.TextInput(attrs={"placeholder": "Your name"}),
            "author_role": forms.TextInput(attrs={
                "placeholder": "e.g. Principal"}),
            "school_name": forms.TextInput(attrs={
                "placeholder": "Your school / organisation"}),
            "email": forms.EmailInput(attrs={
                "placeholder": "you@school.ac.ke"}),
            "consent_given": forms.CheckboxInput,
        }
        error_messages = {
            "quote": {
                "required": "Please write your testimonial.",
                "max_length": "Too long (max 1200 characters).",
            },
            "author_name": {"required": "Please enter your name."},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["author_role"].required = False
        self.fields["school_name"].required = False
        self.fields["email"].required = False
        # Django's BooleanField formfield() defaults to required=False
        # (checkboxes omit unchecked values), so consent would otherwise fail
        # only at model level. Making it required shows the error right next
        # to the checkbox where the template already renders field errors.
        self.fields["consent_given"].required = True
        self.fields["consent_given"].label = (
            "I consent to this testimonial being published with my name and role."
        )
        self.fields["consent_given"].error_messages = {
            "required": "Consent is required before publication.",
        }
        self.fields["quote"].validators.append(MaxLengthValidator(1200))

    def clean_quote(self):
        return self.strip_markup(self.data.get("quote", ""))

    def clean_author_name(self):
        return self.strip_markup(self.data.get("author_name", ""))

    def clean_author_role(self):
        return self.strip_markup(self.data.get("author_role", ""))

    def clean_school_name(self):
        return self.strip_markup(self.data.get("school_name", ""))


# ---------------------------------------------------------------------------
# Control Tower management forms
# ---------------------------------------------------------------------------

class DemoWorkflowForm(forms.ModelForm):
    """Staff-side status / assignment / scheduling updates."""

    class Meta:
        model = DemoRequest
        fields = ["status", "assigned_to", "scheduled_at"]
        widgets = {
            "status": forms.Select(attrs={"class": "ct-select"}),
            "assigned_to": forms.Select(attrs={"class": "ct-select"}),
            "scheduled_at": forms.DateTimeInput(attrs={
                "type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.contrib.auth import get_user_model
        User = get_user_model()
        # Only platform staff (superusers + ceo/super_admin roles) can own leads.
        self.fields["assigned_to"].queryset = User.objects.filter(
            is_active=True,
        ).filter(models_Q_superuser_or_platform())
        self.fields["assigned_to"].required = False
        self.fields["assigned_to"].empty_label = "— Unassigned —"
        self.fields["scheduled_at"].required = False
        self.fields["scheduled_at"].input_formats = ["%Y-%m-%dT%H:%M"]

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        scheduled = cleaned.get("scheduled_at")
        if status == "scheduled" and not scheduled:
            self.add_error("scheduled_at",
                           "Set a confirmed date/time when marking as Scheduled.")
        return cleaned


def models_Q_superuser_or_platform():
    from django.db.models import Q
    return Q(is_superuser=True) | Q(role__in=("ceo", "super_admin"))


class DemoNoteForm(forms.Form):
    """Add contact history / internal notes to a demo request."""

    kind = forms.ChoiceField(
        choices=[("note", "Internal note"), ("call", "Call"),
                 ("email", "Email"), ("meeting", "Meeting")],
        widget=forms.Select(attrs={"class": "ct-select"}),
    )
    body = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3, "maxlength": 2000}),
    )


class ConvertDemoForm(forms.Form):
    """Mark a request as converted onto an EXISTING school (no duplicates)."""

    school = forms.ModelChoiceField(
        queryset=None,
        help_text="Link the school record created through the normal "
                  "onboarding flow — never create a duplicate here.",
        widget=forms.Select(attrs={"class": "ct-select"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from results.models import School
        self.fields["school"].queryset = School.objects.all().order_by("name")
        self.fields["school"].empty_label = "— Select the onboarded school —"


# ---------------------------------------------------------------------------
# CMS forms (Control Tower only)
# ---------------------------------------------------------------------------

class SiteSectionForm(_PlainTextMixin, forms.ModelForm):
    class Meta:
        model = SiteSection
        fields = ["key", "title", "body", "image", "seo_title",
                  "seo_description", "status", "sort_order"]
        widgets = {
            "key": forms.TextInput(attrs={
                "placeholder": "home-hero", "class": "ct-input"}),
            "title": forms.TextInput(attrs={
                "maxlength": 180, "class": "ct-input"}),
            "body": forms.Textarea(attrs={
                "rows": 6, "maxlength": 6000, "class": "ct-input",
                "style": "width:100%;min-height:140px;"}),
            "seo_title": forms.TextInput(attrs={
                "maxlength": 70, "class": "ct-input"}),
            "seo_description": forms.TextInput(attrs={
                "maxlength": 160, "class": "ct-input"}),
            "status": forms.Select(attrs={"class": "ct-select"}),
            "sort_order": forms.NumberInput(attrs={
                "min": 0, "class": "ct-input", "style": "max-width:110px;"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["image"].queryset = MediaAsset.objects.filter(is_public=True)
        self.fields["image"].required = False
        self.fields["image"].empty_label = "— No image —"
        self.fields["title"].required = False
        self.fields["body"].required = False

    def clean_body(self):
        return self.strip_markup(self.data.get("body", ""))

    def clean_seo_title(self):
        value = (self.data.get("seo_title") or "").strip()
        if len(value) > 70:
            raise ValidationError("SEO title max 70 characters.")
        return value

    def clean_seo_description(self):
        value = (self.data.get("seo_description") or "").strip()
        if len(value) > 160:
            raise ValidationError("Meta description max 160 characters.")
        return value


class FAQForm(_PlainTextMixin, forms.ModelForm):
    class Meta:
        model = FAQ
        fields = ["question", "answer", "sort_order", "is_published"]
        widgets = {
            "question": forms.TextInput(attrs={
                "maxlength": 200, "class": "ct-input",
                "style": "width:100%;"}),
            "answer": forms.Textarea(attrs={
                "rows": 4, "maxlength": 3000, "class": "ct-input",
                "style": "width:100%;min-height:110px;"}),
            "sort_order": forms.NumberInput(attrs={
                "min": 0, "class": "ct-input", "style": "max-width:110px;"}),
            "is_published": forms.CheckboxInput,
        }

    def clean_question(self):
        return self.strip_markup(self.data.get("question", ""))

    def clean_answer(self):
        return self.strip_markup(self.data.get("answer", ""))


class MediaAssetForm(forms.ModelForm):
    """Secure upload: extension + size + Pillow content checks."""

    class Meta:
        model = MediaAsset
        fields = ["title", "kind", "file", "alt_text", "caption", "is_public"]
        widgets = {
            "title": forms.TextInput(attrs={
                "maxlength": 150, "class": "ct-input", "style": "width:100%;"}),
            "kind": forms.Select(attrs={"class": "ct-select"}),
            "alt_text": forms.TextInput(attrs={
                "maxlength": 200, "class": "ct-input", "style": "width:100%;"}),
            "caption": forms.TextInput(attrs={
                "maxlength": 250, "class": "ct-input", "style": "width:100%;"}),
            "is_public": forms.CheckboxInput,
        }

    def clean(self):
        cleaned = super().clean()
        upload = self.files.get("file")
        if upload is not None:
            name = (upload.name or "").lower()
            ext = name.rsplit(".", 1)[-1] if "." in name else ""
            if ext not in MediaAsset.ALLOWED_EXTENSIONS:
                raise ValidationError(
                    {"file": f"Unsupported file type '.{ext or 'unknown'}'. "
                             "Allowed: JPG, PNG, WEBP, GIF."}
                )
            if upload.size > MediaAsset.MAX_UPLOAD_BYTES:
                raise ValidationError(
                    {"file": "Image exceeds the 4 MB limit. Compress it first."}
                )
            # Verify real image content (a .png named file could be anything).
            try:
                from PIL import Image
                with Image.open(upload) as img:
                    img.verify()
                upload.seek(0)
                with Image.open(upload) as img:
                    width, height = img.size
            except Exception as exc:  # noqa: BLE001 — surface as form error
                raise ValidationError(
                    {"file": f"That file is not a valid image ({exc})."}
                ) from exc
            cleaned["_verified_size"] = (width, height)
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        size = self.cleaned_data.get("_verified_size")
        if size:
            obj.width, obj.height = size
        if commit:
            obj.save()
        return obj


class TestimonialReviewForm(forms.ModelForm):
    """Staff moderation of a submitted testimonial."""

    class Meta:
        model = Testimonial
        fields = ["status", "review_note"]
        widgets = {
            "status": forms.Select(attrs={"class": "ct-select"}),
            "review_note": forms.TextInput(attrs={
                "maxlength": 300, "placeholder": "Optional note…",
                "class": "ct-input", "style": "width:100%;"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["review_note"].required = False
        # Rejection requires a reason so authors get useful feedback.
        self.fields["status"].choices = [
            ("pending", "Pending review"),
            ("approved", "Approve & publish"),
            ("rejected", "Reject"),
        ]
