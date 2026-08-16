"""
Module 4: Integrated Health & Medical Records System
All models are scoped to results.School following project conventions.
"""
from django.db import models
from django.utils import timezone


# ─── DIGITAL HEALTH PASSPORTS ────────────────────────────────────────────────

class HealthPassport(models.Model):
    """One-to-one health passport per student."""
    BLOOD_TYPE_CHOICES = [
        ("A+", "A+"), ("A-", "A-"),
        ("B+", "B+"), ("B-", "B-"),
        ("AB+", "AB+"), ("AB-", "AB-"),
        ("O+", "O+"), ("O-", "O-"),
        ("unknown", "Unknown"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="health_passports"
    )
    student = models.OneToOneField(
        "results.Student", on_delete=models.CASCADE, related_name="health_passport"
    )
    blood_type = models.CharField(max_length=10, choices=BLOOD_TYPE_CHOICES, default="unknown")
    emergency_contact_name = models.CharField(max_length=150, blank=True)
    emergency_contact_phone = models.CharField(max_length=30, blank=True)
    emergency_contact_relationship = models.CharField(max_length=80, blank=True)
    general_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="health_passports_created"
    )

    class Meta:
        ordering = ["student__name"]

    def __str__(self):
        return f"Health Passport – {self.student.name}"

    @property
    def has_severe_allergy(self):
        return self.allergies.filter(severity="severe").exists()

    @property
    def alert_conditions(self):
        """Return list of alert strings for display on student profile."""
        alerts = []
        for a in self.allergies.filter(severity__in=["moderate", "severe"]):
            alerts.append(f"⚠ {a.get_severity_display()} allergy: {a.description}")
        for c in self.chronic_conditions.all():
            alerts.append(f"🏥 Chronic: {c.get_condition_type_display()}")
        return alerts


class Allergy(models.Model):
    ALLERGY_TYPE_CHOICES = [
        ("food", "Food"),
        ("drug", "Drug / Medication"),
        ("environmental", "Environmental"),
        ("insect", "Insect"),
        ("other", "Other"),
    ]
    SEVERITY_CHOICES = [
        ("mild", "Mild"),
        ("moderate", "Moderate"),
        ("severe", "Severe / Anaphylactic"),
    ]

    passport = models.ForeignKey(
        HealthPassport, on_delete=models.CASCADE, related_name="allergies"
    )
    allergy_type = models.CharField(max_length=20, choices=ALLERGY_TYPE_CHOICES)
    description = models.CharField(max_length=200, help_text="e.g. Peanuts, Penicillin")
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES)
    reactions = models.TextField(blank=True, help_text="Describe typical reactions")
    emergency_protocol = models.TextField(blank=True, help_text="What to do in an emergency")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-severity"]
        verbose_name_plural = "Allergies"

    def __str__(self):
        return f"{self.description} ({self.get_severity_display()})"


class ChronicCondition(models.Model):
    CONDITION_CHOICES = [
        ("asthma", "Asthma"),
        ("diabetes", "Diabetes"),
        ("epilepsy", "Epilepsy / Seizures"),
        ("heart_condition", "Heart Condition"),
        ("sickle_cell", "Sickle Cell Disease"),
        ("hypertension", "Hypertension"),
        ("other", "Other"),
    ]

    passport = models.ForeignKey(
        HealthPassport, on_delete=models.CASCADE, related_name="chronic_conditions"
    )
    condition_type = models.CharField(max_length=30, choices=CONDITION_CHOICES)
    condition_name = models.CharField(
        max_length=200, blank=True,
        help_text="Specific name if 'Other' selected"
    )
    management_plan = models.TextField(blank=True)
    current_medication = models.TextField(blank=True)
    doctor_name = models.CharField(max_length=150, blank=True)
    doctor_contact = models.CharField(max_length=80, blank=True)
    diagnosed_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["condition_type"]

    def __str__(self):
        return f"{self.get_condition_type_display()} – {self.passport.student.name}"


class Immunization(models.Model):
    passport = models.ForeignKey(
        HealthPassport, on_delete=models.CASCADE, related_name="immunizations"
    )
    vaccine_name = models.CharField(max_length=200)
    date_administered = models.DateField()
    next_due_date = models.DateField(null=True, blank=True)
    batch_number = models.CharField(max_length=100, blank=True)
    administered_by = models.CharField(max_length=150, blank=True)
    venue = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date_administered"]

    def __str__(self):
        return f"{self.vaccine_name} – {self.passport.student.name}"

    @property
    def is_overdue(self):
        if self.next_due_date:
            return self.next_due_date < timezone.now().date()
        return False


class GrowthMetric(models.Model):
    passport = models.ForeignKey(
        HealthPassport, on_delete=models.CASCADE, related_name="growth_metrics"
    )
    date_recorded = models.DateField()
    height_cm = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    weight_kg = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    bmi = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    percentile_notes = models.CharField(max_length=200, blank=True)
    recorded_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="growth_metrics_recorded"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date_recorded"]

    def save(self, *args, **kwargs):
        if self.height_cm and self.weight_kg and self.height_cm > 0:
            height_m = float(self.height_cm) / 100
            self.bmi = round(float(self.weight_kg) / (height_m ** 2), 2)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Growth – {self.passport.student.name} on {self.date_recorded}"


# ─── SICK BAY / CLINIC MANAGEMENT ────────────────────────────────────────────

class ClinicVisit(models.Model):
    URGENCY_CHOICES = [
        ("non_urgent", "Non-Urgent"),
        ("urgent", "Urgent"),
        ("emergency", "Emergency"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="clinic_visits"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="clinic_visits"
    )
    visit_datetime = models.DateTimeField(default=timezone.now)
    symptoms = models.TextField()
    temperature_celsius = models.DecimalField(
        max_digits=4, decimal_places=1, null=True, blank=True,
        help_text="Body temperature in °C"
    )
    pulse_bpm = models.PositiveIntegerField(null=True, blank=True, help_text="Pulse in bpm")
    blood_pressure = models.CharField(max_length=20, blank=True, help_text="e.g. 120/80")
    urgency = models.CharField(max_length=20, choices=URGENCY_CHOICES, default="non_urgent")
    diagnosis = models.TextField(blank=True)
    treatment_given = models.TextField(blank=True)
    doctor_notes = models.TextField(blank=True)
    attending_staff = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="clinic_visits_attended"
    )
    follow_up_date = models.DateField(null=True, blank=True)
    follow_up_done = models.BooleanField(default=False)
    parent_notified = models.BooleanField(default=False)
    notification_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-visit_datetime"]

    def __str__(self):
        return f"Visit – {self.student.name} on {self.visit_datetime:%Y-%m-%d %H:%M}"

    @property
    def urgency_color(self):
        return {"non_urgent": "success", "urgent": "warning", "emergency": "danger"}.get(
            self.urgency, "secondary"
        )


class Prescription(models.Model):
    visit = models.ForeignKey(
        ClinicVisit, on_delete=models.CASCADE, related_name="prescriptions"
    )
    medication_name = models.CharField(max_length=200)
    dosage = models.CharField(max_length=100, help_text="e.g. 500mg")
    frequency = models.CharField(max_length=100, help_text="e.g. Twice daily after meals")
    duration_days = models.PositiveIntegerField(null=True, blank=True)
    notes = models.TextField(blank=True)

    def __str__(self):
        return f"{self.medication_name} for {self.visit.student.name}"


class MedicationInventory(models.Model):
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="medication_inventory"
    )
    name = models.CharField(max_length=200)
    quantity = models.PositiveIntegerField(default=0)
    unit = models.CharField(max_length=50, default="tablets", help_text="e.g. tablets, ml, sachets")
    expiry_date = models.DateField(null=True, blank=True)
    manufacturer = models.CharField(max_length=200, blank=True)
    reorder_level = models.PositiveIntegerField(default=10)
    location = models.CharField(max_length=100, blank=True, help_text="Storage location in sick bay")
    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "Medication Inventory"

    def __str__(self):
        return f"{self.name} ({self.quantity} {self.unit})"

    @property
    def is_low_stock(self):
        return self.quantity <= self.reorder_level

    @property
    def is_expired(self):
        if self.expiry_date:
            return self.expiry_date < timezone.now().date()
        return False

    @property
    def expiry_soon(self):
        """Expiring within 30 days."""
        if self.expiry_date:
            from datetime import timedelta
            return (
                not self.is_expired
                and self.expiry_date <= (timezone.now().date() + timedelta(days=30))
            )
        return False


class ConsentForm(models.Model):
    FORM_TYPE_CHOICES = [
        ("general_treatment", "General Medical Treatment"),
        ("surgery", "Surgical Procedure"),
        ("vaccination", "Vaccination"),
        ("field_trip", "Field Trip Health Clearance"),
        ("sports", "Sports Participation"),
        ("other", "Other"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="consent_forms"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="consent_forms"
    )
    form_type = models.CharField(max_length=30, choices=FORM_TYPE_CHOICES)
    date_signed = models.DateField()
    signed_by = models.CharField(max_length=150, help_text="Parent/guardian name")
    relationship = models.CharField(max_length=80, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="consent_forms_created"
    )

    class Meta:
        ordering = ["-date_signed"]

    def __str__(self):
        return f"{self.get_form_type_display()} – {self.student.name}"


# ─── MENTAL HEALTH & WELLNESS ─────────────────────────────────────────────────

class WellnessCheckIn(models.Model):
    """Simple PHQ-2 based mental health check-in."""
    MOOD_CHOICES = [
        ("great", "Great 😊"),
        ("okay", "Okay 🙂"),
        ("sad", "Sad 😔"),
        ("anxious", "Anxious 😰"),
        ("angry", "Angry 😠"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="wellness_checkins"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="wellness_checkins"
    )
    date = models.DateField(default=timezone.now)
    mood = models.CharField(max_length=20, choices=MOOD_CHOICES)
    phq2_q1 = models.PositiveSmallIntegerField(
        default=0,
        help_text="Little interest/pleasure in doing things (0=Not at all, 3=Nearly every day)"
    )
    phq2_q2 = models.PositiveSmallIntegerField(
        default=0,
        help_text="Feeling down, depressed, or hopeless (0=Not at all, 3=Nearly every day)"
    )
    energy_level = models.PositiveSmallIntegerField(
        default=5,
        help_text="Energy level 1–10"
    )
    notes = models.TextField(blank=True)
    flagged_for_followup = models.BooleanField(default=False)
    reviewed_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="wellness_checkins_reviewed"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def save(self, *args, **kwargs):
        # Auto-flag high PHQ-2 scores
        if (self.phq2_q1 + self.phq2_q2) >= 3:
            self.flagged_for_followup = True
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Wellness – {self.student.name} on {self.date}"

    @property
    def phq2_score(self):
        return self.phq2_q1 + self.phq2_q2

    @property
    def risk_level(self):
        score = self.phq2_score
        if score >= 3:
            return "high"
        if score >= 1:
            return "medium"
        return "low"


class CounselorAppointment(models.Model):
    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
        ("no_show", "No Show"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="counselor_appointments"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="counselor_appointments"
    )
    counselor = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="counselor_appointments"
    )
    appointment_datetime = models.DateTimeField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="scheduled")
    session_notes = models.TextField(blank=True, help_text="Visible to counselor only")
    action_plan = models.TextField(blank=True)
    follow_up_required = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-appointment_datetime"]

    def __str__(self):
        return f"Appointment – {self.student.name} on {self.appointment_datetime:%Y-%m-%d}"


class AnonymousReport(models.Model):
    STATUS_CHOICES = [
        ("new", "New"),
        ("under_review", "Under Review"),
        ("resolved", "Resolved"),
    ]
    CATEGORY_CHOICES = [
        ("bullying", "Bullying"),
        ("abuse", "Abuse / Neglect"),
        ("mental_health", "Mental Health Concern"),
        ("substance", "Substance Use"),
        ("safety", "Safety Concern"),
        ("other", "Other"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="anonymous_reports"
    )
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES, default="other")
    content = models.TextField()
    date_submitted = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="new")
    admin_notes = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="anonymous_reports_reviewed"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date_submitted"]

    def __str__(self):
        return f"Anonymous Report – {self.school} – {self.date_submitted:%Y-%m-%d}"
