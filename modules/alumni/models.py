"""Module 9: Alumni Management & Fundraising.

FK conventions (docs/ARCHITECTURE.md):
- Every per-school table has school = FK("results.School", CASCADE)
- User refs use settings.AUTH_USER_MODEL with SET_NULL, null=True
- Student refs point at results.Student (nullable — alumni may not be in the
  current student register)
- Privacy: each Alumni row carries visibility flags the alumni controls
  (GDPR-style opt-in per field group).
"""
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


# =========================================================
# ALUMNI DATABASE
# =========================================================
class Alumni(models.Model):
    """A verified former student of the school."""

    VERIFICATION_CHOICES = [
        ("unverified", "Unverified"),
        ("student_id", "Verified via old student ID"),
        ("teacher", "Verified by a teacher"),
        ("admin", "Verified by school admin"),
    ]
    GENDER_CHOICES = [("Male", "Male"), ("Female", "Female"), ("Other", "Other")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="alumni_profiles")
    student = models.ForeignKey("results.Student", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="alumni_profile")

    name = models.CharField(max_length=255)
    former_student_id = models.CharField(max_length=30, blank=True,
                                         help_text="Old student ID used for identity verification")
    graduation_year = models.IntegerField()
    former_class = models.CharField(max_length=100, blank=True)
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, default="Male")
    photo = models.ImageField(upload_to="alumni/photos/", null=True, blank=True)

    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    current_location = models.CharField(max_length=200, blank=True)
    linkedin = models.URLField(blank=True)
    bio = models.TextField(blank=True)
    milestones = models.TextField(blank=True,
                                  help_text="Life milestones: marriage, children, notable achievements (one per line)")

    # ---- Privacy controls (alumni decide what is visible) ----
    show_email = models.BooleanField(default=False)
    show_phone = models.BooleanField(default=False)
    show_location = models.BooleanField(default=True)
    show_career = models.BooleanField(default=True)
    show_education = models.BooleanField(default=True)
    newsletter_opt_in = models.BooleanField(default=True,
                                            help_text="Consent to receive alumni newsletters (GDPR)")

    # ---- Verification ----
    verification_status = models.CharField(max_length=20, choices=VERIFICATION_CHOICES,
                                           default="unverified")
    verified_by = models.ForeignKey("results.Teacher", on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="verified_alumni")
    verified_at = models.DateTimeField(null=True, blank=True)
    verification_notes = models.TextField(blank=True)

    is_featured = models.BooleanField(default=False, help_text="Shown in Hall of Fame / spotlights")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-graduation_year", "name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "email"], name="unique_alumni_email_per_school"),
        ]

    def __str__(self):
        return f"{self.name} ({self.graduation_year})"

    @property
    def visible_contacts(self):
        out = []
        if self.show_email and self.email:
            out.append(("Email", self.email))
        if self.show_phone and self.phone:
            out.append(("Phone", self.phone))
        return out

    @property
    def education(self):
        return self.educations.order_by("-year_graduated")

    @property
    def careers(self):
        return self.careers.order_by("-start_year")

    @property
    def donations_total(self):
        from django.db.models import Sum
        return self.donations.filter(status="paid").aggregate(t=Sum("amount"))["t"] or 0


class AlumniEducation(models.Model):
    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="educations")
    institution = models.CharField(max_length=255)
    course = models.CharField(max_length=200)
    year_graduated = models.IntegerField(null=True, blank=True)
    is_current = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-year_graduated"]

    def __str__(self):
        return f"{self.alumni.name} · {self.institution}"


class AlumniCareer(models.Model):
    INDUSTRY_CHOICES = [
        ("medicine", "Medicine"), ("engineering", "Engineering"), ("law", "Law"),
        ("business", "Business & Finance"), ("technology", "Technology"),
        ("education", "Education"), ("arts", "Arts & Media"), ("government", "Government"),
        ("nonprofit", "Non-Profit"), ("other", "Other"),
    ]

    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="careers")
    employer = models.CharField(max_length=255)
    job_title = models.CharField(max_length=200)
    industry = models.CharField(max_length=20, choices=INDUSTRY_CHOICES, default="other")
    start_year = models.IntegerField(null=True, blank=True)
    end_year = models.IntegerField(null=True, blank=True)
    is_current = models.BooleanField(default=True)
    achievements = models.TextField(blank=True,
                                    help_text="Professional achievements / notable work (one per line)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_year"]

    def __str__(self):
        return f"{self.alumni.name} · {self.job_title} @ {self.employer}"


class AlumniContact(models.Model):
    CONTACT_TYPE_CHOICES = [("email", "Email"), ("phone", "Phone"), ("address", "Address"),
                            ("social", "Social profile"), ("other", "Other")]

    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="contacts")
    contact_type = models.CharField(max_length=10, choices=CONTACT_TYPE_CHOICES)
    value = models.CharField(max_length=300)
    is_primary = models.BooleanField(default=False)
    is_visible = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_primary", "contact_type"]

    def __str__(self):
        return f"{self.alumni.name} · {self.get_contact_type_display()}: {self.value}"


# =========================================================
# ENGAGEMENT & COMMUNICATION
# =========================================================
class Newsletter(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_newsletters")
    title = models.CharField(max_length=255)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    sent_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def recipient_count(self):
        return self.recipients.count()

    @property
    def open_count(self):
        return self.recipients.filter(opened=True).count()


class NewsletterRecipient(models.Model):
    newsletter = models.ForeignKey(Newsletter, on_delete=models.CASCADE, related_name="recipients")
    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="newsletters")
    sent = models.BooleanField(default=False)
    opened = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["newsletter", "alumni"], name="unique_newsletter_recipient")]

    def __str__(self):
        return f"{self.alumni.name} ← {self.newsletter.title}"


class Reunion(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_reunions")
    title = models.CharField(max_length=255)
    date = models.DateField()
    venue = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    capacity = models.PositiveIntegerField(default=100)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return self.title

    @property
    def rsvp_count(self):
        return self.rsvps.filter(attending=True).count()


class ReunionRSVP(models.Model):
    reunion = models.ForeignKey(Reunion, on_delete=models.CASCADE, related_name="rsvps")
    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="reunion_rsvps")
    attending = models.BooleanField(default=True)
    guests = models.PositiveSmallIntegerField(default=0)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["reunion", "alumni"], name="unique_reunion_rsvp")]

    def __str__(self):
        return f"{self.alumni.name} · {self.reunion.title}"


class Survey(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_surveys")
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    questions = models.JSONField(default=list, help_text="List of question strings")
    is_published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def response_count(self):
        return self.responses.count()


class SurveyResponse(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name="responses")
    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, null=True, blank=True,
                               related_name="survey_responses")
    answers = models.JSONField(default=dict, help_text="Map of question -> answer")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.survey.title} · {self.alumni.name if self.alumni else 'anonymous'}"


class AlumniStory(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_stories")
    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="stories")
    title = models.CharField(max_length=255)
    content = models.TextField()
    image = models.ImageField(upload_to="alumni/stories/", null=True, blank=True)
    is_published = models.BooleanField(default=True)
    is_featured = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class JobOpportunity(models.Model):
    JOB_TYPE_CHOICES = [("full_time", "Full-time"), ("part_time", "Part-time"),
                        ("internship", "Internship"), ("contract", "Contract")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_jobs")
    posted_by = models.ForeignKey(Alumni, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name="posted_jobs")
    title = models.CharField(max_length=255)
    company = models.CharField(max_length=255)
    job_type = models.CharField(max_length=12, choices=JOB_TYPE_CHOICES, default="full_time")
    location = models.CharField(max_length=200, blank=True)
    description = models.TextField()
    apply_link = models.URLField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} @ {self.company}"


# =========================================================
# FUNDRAISING & DONATIONS
# =========================================================
class DonationCampaign(models.Model):
    PURPOSE_CHOICES = [
        ("development", "School Development"), ("scholarships", "Scholarships"),
        ("infrastructure", "Infrastructure"), ("emergency", "Emergencies"),
        ("crowdfunding", "Crowdfunding Project"), ("general", "General Fund"),
    ]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_campaigns")
    title = models.CharField(max_length=255)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES, default="general")
    description = models.TextField(blank=True)
    target_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    deadline = models.DateField(null=True, blank=True)
    image = models.ImageField(upload_to="alumni/campaigns/", null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def raised(self):
        from django.db.models import Sum
        return self.donations.filter(status="paid").aggregate(t=Sum("amount"))["t"] or 0

    @property
    def pledged(self):
        from django.db.models import Sum
        return self.donations.filter(status="pledged").aggregate(t=Sum("amount"))["t"] or 0

    @property
    def progress_pct(self):
        if not self.target_amount:
            return 0
        return min(100, round(100 * float(self.raised) / float(self.target_amount)))

    @property
    def donor_count(self):
        return self.donations.filter(status="paid").values("alumni").distinct().count()


class Donation(models.Model):
    DONATION_TYPE_CHOICES = [("one_time", "One-time"), ("monthly", "Monthly"), ("annual", "Annual pledge")]
    STATUS_CHOICES = [("pending", "Pending payment"), ("pledged", "Pledged"),
                      ("paid", "Paid"), ("cancelled", "Cancelled")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_donations")
    campaign = models.ForeignKey(DonationCampaign, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="donations")
    alumni = models.ForeignKey(Alumni, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="donations")
    donor_name = models.CharField(max_length=255, blank=True, help_text="Used when alumni is not registered")
    donor_email = models.EmailField(blank=True)

    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])
    donation_type = models.CharField(max_length=10, choices=DONATION_TYPE_CHOICES, default="one_time")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="pending")

    payment_method = models.CharField(max_length=20, default="M-Pesa")
    phone = models.CharField(max_length=20, blank=True,
                             help_text="M-Pesa phone number (254XXXXXXXXX) used for the STK push")
    checkout_request_id = models.CharField(max_length=100, blank=True,
                                           help_text="Daraja CheckoutRequestID returned by the STK push")
    merchant_request_id = models.CharField(max_length=100, blank=True,
                                           help_text="Daraja MerchantRequestID returned by the STK push")
    transaction_code = models.CharField(max_length=100, blank=True,
                                        help_text="M-Pesa transaction / STK push reference")
    receipt_number = models.CharField(max_length=50, blank=True)
    is_anonymous = models.BooleanField(default=False)
    thank_you_sent = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    date = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.donor_name or self.alumni} · KES {self.amount} ({self.get_status_display()})"


class Pledge(models.Model):
    FREQUENCY_CHOICES = [("monthly", "Monthly"), ("annual", "Annual"), ("quarterly", "Quarterly")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_pledges")
    alumni = models.ForeignKey(Alumni, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="pledges")
    donor_name = models.CharField(max_length=255, blank=True)
    donor_email = models.EmailField(blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    frequency = models.CharField(max_length=10, choices=FREQUENCY_CHOICES, default="monthly")
    purpose = models.CharField(max_length=20, default="general")
    status = models.CharField(max_length=12, choices=[("active", "Active"), ("completed", "Completed"),
                                                      ("paused", "Paused"), ("cancelled", "Cancelled")],
                              default="active")
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.donor_name or self.alumni} · KES {self.amount}/{self.get_frequency_display()}"


class DonorRecognition(models.Model):
    LEVEL_CHOICES = [("bronze", "Bronze"), ("silver", "Silver"), ("gold", "Gold"),
                     ("platinum", "Platinum"), ("legacy", "Legacy Circle")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="donor_recognitions")
    name = models.CharField(max_length=255)
    level = models.CharField(max_length=12, choices=LEVEL_CHOICES, default="bronze")
    total_donated = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    recognition_year = models.IntegerField(default=timezone.now().year)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-total_donated"]

    def __str__(self):
        return f"{self.name} · {self.get_level_display()}"


# =========================================================
# MENTORSHIP PROGRAM
# =========================================================
class MentorshipProgram(models.Model):
    CAREER_CHOICES = [("medicine", "Medicine"), ("engineering", "Engineering"), ("law", "Law"),
                      ("business", "Business"), ("technology", "Technology"),
                      ("education", "Education"), ("arts", "Arts")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="mentorship_programs")
    name = models.CharField(max_length=255)
    career_category = models.CharField(max_length=20, choices=CAREER_CHOICES)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class MentorMenteeMatch(models.Model):
    STATUS_CHOICES = [("pending", "Pending"), ("active", "Active"), ("completed", "Completed"),
                      ("declined", "Declined")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="mentor_matches")
    program = models.ForeignKey(MentorshipProgram, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="matches")
    mentor = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="mentoring_matches")
    mentee = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="mentorship_matches")
    career_interest = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="pending")
    matched_at = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-matched_at"]
        constraints = [models.UniqueConstraint(fields=["program", "mentor", "mentee"],
                                               name="unique_mentor_match")]

    def __str__(self):
        return f"{self.mentor.name} → {self.mentee.name}"


class MentorshipSession(models.Model):
    match = models.ForeignKey(MentorMenteeMatch, on_delete=models.CASCADE, related_name="sessions")
    date = models.DateField()
    duration_minutes = models.PositiveIntegerField(default=30)
    topics_covered = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"Session · {self.match} · {self.date}"


class MentorshipFeedback(models.Model):
    match = models.ForeignKey(MentorMenteeMatch, on_delete=models.CASCADE, related_name="feedback")
    rating = models.PositiveSmallIntegerField(default=5,
                                              choices=[(i, str(i)) for i in range(1, 6)])
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Rating {self.rating} · {self.match}"


class CareerEvent(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_career_events")
    title = models.CharField(max_length=255)
    date = models.DateField()
    venue = models.CharField(max_length=255, blank=True)
    speaker = models.ForeignKey(Alumni, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="career_talks")
    event_type = models.CharField(max_length=20, choices=[("talk", "Career Talk"), ("workshop", "Workshop"),
                                                          ("panel", "Panel"), ("fair", "Career Fair")],
                                  default="talk")
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return self.title


class InternshipReferral(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="internship_referrals")
    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="internship_referrals")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="internship_referrals")
    company = models.CharField(max_length=255)
    role = models.CharField(max_length=200)
    status = models.CharField(max_length=12, choices=[("referred", "Referred"), ("applied", "Applied"),
                                                      ("interview", "Interview"), ("offered", "Offered"),
                                                      ("hired", "Hired"), ("closed", "Closed")],
                              default="referred")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.name} → {self.role} @ {self.company}"


# =========================================================
# LEGACY & SCHOOL HISTORY
# =========================================================
class HallOfFame(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="hall_of_fame")
    alumni = models.ForeignKey(Alumni, on_delete=models.CASCADE, related_name="hall_of_fame_entries")
    year = models.IntegerField()
    title = models.CharField(max_length=200, blank=True, help_text="e.g. Distinguished Alumni 2025")
    citation = models.TextField(blank=True)
    photo = models.ImageField(upload_to="alumni/hall_of_fame/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-year"]

    def __str__(self):
        return f"{self.alumni.name} · {self.year}"


class YearbookEntry(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_yearbook")
    year = models.IntegerField()
    class_name = models.CharField(max_length=100, blank=True)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="alumni/yearbook/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-year", "title"]

    def __str__(self):
        return f"{self.year} · {self.title}"


class SchoolHistoryEvent(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_history")
    year = models.IntegerField()
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="alumni/history/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-year"]

    def __str__(self):
        return f"{self.year} · {self.title}"


class AlumniPhoto(models.Model):
    GALLERY_CHOICES = [("class", "Class photos"), ("reunion", "Reunion photos"),
                       ("sports", "Sports & events"), ("general", "General")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="alumni_gallery")
    year = models.IntegerField(null=True, blank=True)
    category = models.CharField(max_length=12, choices=GALLERY_CHOICES, default="general")
    caption = models.CharField(max_length=200, blank=True)
    image = models.ImageField(upload_to="alumni/gallery/")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_category_display()} · {self.caption or self.year or 'photo'}"
