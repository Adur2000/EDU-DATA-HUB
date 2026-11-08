"""EduSport — the multi-tenant sports platform layer.

EduSport is one shared sports platform with two customer entry routes:

* **Standalone organisations** (federations, leagues, clubs, academies,
  tournament organisers, …) that live entirely on :class:`SportsOrganisation`.
* **Existing EduData Hub schools** that activate EduSport through a
  :class:`SportsOrganisationSchoolLink`, so their students, teachers and
  Sports & Clubs records are reused instead of duplicated.

The operational engine (teams, matches, competitions, certificates, …) stays
in ``modules.sports``; its rows point back here with an ``organisation`` FK.
This app deliberately never imports ``modules.sports`` at module level so the
dependency only runs one way (sports → edusport) and the migrations stay acyclic.
"""
from datetime import timedelta

from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

HEX_COLOUR = RegexValidator(
    r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$",
    "Enter a hex colour such as #0A2340.",
)


def branding_upload(instance, filename):
    """Tenant-partitioned upload path for organisation artwork."""
    return f"edusport/org-{instance.organisation_id}/{filename}"


# =========================================================
# ORGANISATION
# =========================================================
class SportsOrganisation(models.Model):
    """A customer of the EduSport platform (one workspace)."""

    ORG_TYPES = [
        ("federation", "Federation"),
        ("association", "Sports association"),
        ("league", "League"),
        ("club", "Club"),
        ("academy", "Academy"),
        ("school", "School or university"),
        ("tournament_organiser", "Tournament organiser"),
        ("event_org", "Sports event organisation"),
        ("community", "Community sports organisation"),
        ("other", "Other"),
    ]
    STATUSES = [
        ("pending", "Pending setup"),
        ("trial", "Trial"),
        ("active", "Active"),
        ("suspended", "Suspended"),
        ("expired", "Expired"),
    ]

    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=80, unique=True, blank=True)
    org_type = models.CharField(max_length=24, choices=ORG_TYPES, default="club")
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="children",
        help_text="Optional governing body (federation → association → league).",
    )
    status = models.CharField(max_length=12, choices=STATUSES, default="trial", db_index=True)

    country = models.CharField(max_length=2, default="KE", help_text="ISO 3166-1 alpha-2 code.")
    currency = models.CharField(max_length=3, default="KES")
    time_zone = models.CharField(max_length=64, default="Africa/Nairobi")
    locale = models.CharField(max_length=10, default="en")

    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    website = models.URLField(blank=True)
    address = models.CharField(max_length=255, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="edusport_organisations_created",
    )
    #: Platform overrides on top of the plan — ``{"api": true, "finance": false}``.
    #: Only differences from the plan are stored, so a plan change still applies.
    feature_overrides = models.JSONField(
        default=dict, blank=True,
        help_text="Per-tenant feature switches layered over the plan (Control Tower).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "EduSport organisation"
        indexes = [models.Index(fields=["status", "org_type"], name="edusport_org_status_idx")]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._unique_slug(slugify(self.name)[:70] or "organisation")
        super().save(*args, **kwargs)

    def _unique_slug(self, base):
        candidate, index = base, 2
        while type(self).objects.filter(slug=candidate).exclude(pk=self.pk).exists():
            candidate = f"{base}-{index}"[:80]
            index += 1
        return candidate

    @property
    def is_school_linked(self):
        return hasattr(self, "school_link") and self.school_link.school_id is not None

    @property
    def school(self):
        link = getattr(self, "school_link", None)
        return link.school if link else None

    @property
    def is_active(self):
        return self.status in ("active", "trial")


class SportsOrganisationSchoolLink(models.Model):
    """Activation bridge between an EduData Hub school and its EduSport org.

    The entry code is never stored in plain text: only a Django password hash
    plus a short, non-sensitive hint (last 4 characters) for support lookup.
    """

    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE, related_name="edusport_link",
    )
    organisation = models.OneToOneField(
        SportsOrganisation, on_delete=models.CASCADE, related_name="school_link",
    )

    activated_at = models.DateTimeField(null=True, blank=True)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="edusport_activations",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    failed_attempts = models.PositiveSmallIntegerField(default=0)
    last_failed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    #: Failed attempts allowed inside the lockout window.
    MAX_FAILED_ATTEMPTS = 5
    #: How long a school administrator must wait after the last failed attempt.
    LOCKOUT_MINUTES = 15

    class Meta:
        verbose_name = "EduSport school link"

    def __str__(self):
        return f"{self.school} → {self.organisation}"

    @property
    def is_activated(self):
        return self.activated_at is not None and self.revoked_at is None

    @property
    def is_revoked(self):
        return self.revoked_at is not None

    @property
    def is_locked(self):
        """True while the school is inside its failed-attempt lockout window."""
        if self.failed_attempts < self.MAX_FAILED_ATTEMPTS or not self.last_failed_at:
            return False
        return self.last_failed_at > timezone.now() - timedelta(minutes=self.LOCKOUT_MINUTES)

    @property
    def can_activate(self):
        """Activation is possible until it succeeds, is revoked, or locks out.

        The entry code itself is the school's sidebar key
        (``School.import_secret``), exactly the pair the Tuition Room import
        uses — see ``modules.edusport.services.entry_code_for``.
        """
        return not self.is_activated and not self.is_revoked and not self.is_locked


class SportsOrganisationMembership(models.Model):
    """A user's role inside one organisation (users may hold several)."""

    ROLES = [
        ("org_admin", "Organisation administrator"),
        ("competition_admin", "Competition administrator"),
        ("club_admin", "Club administrator"),
        ("team_manager", "Team manager"),
        ("coach", "Coach"),
        ("referee", "Referee"),
        ("official", "Match official"),
        ("analyst", "Analyst"),
        ("athlete", "Athlete"),
        ("guardian", "Parent / guardian"),
    ]
    STATUSES = [("invited", "Invited"), ("active", "Active"), ("suspended", "Suspended")]

    organisation = models.ForeignKey(
        SportsOrganisation, on_delete=models.CASCADE, related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="edusport_memberships",
    )
    role = models.CharField(max_length=24, choices=ROLES, default="coach")
    status = models.CharField(max_length=10, choices=STATUSES, default="active")
    is_primary = models.BooleanField(default=False)
    #: Per-person denials only (``{"teams": false}``). The organisation plan is
    #: still the ceiling; this field can never grant more than the tenant has.
    feature_overrides = models.JSONField(default=dict, blank=True)
    joined_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["organisation__name", "user__username"]
        constraints = [
            models.UniqueConstraint(fields=["organisation", "user"], name="unique_edusport_membership"),
        ]
        indexes = [models.Index(fields=["user", "status"], name="edusport_member_user_idx")]

    #: Roles that may change organisation-level configuration.
    ADMIN_ROLES = ("org_admin",)

    def __str__(self):
        return f"{self.user} · {self.organisation} · {self.get_role_display()}"

    @property
    def is_admin(self):
        return self.role in self.ADMIN_ROLES

    @property
    def is_manager(self):
        return self.role in ("org_admin", "competition_admin", "club_admin")


class SportsOrganisationBranding(models.Model):
    """Per-tenant identity; EduSport defaults apply until the tenant edits it."""

    organisation = models.OneToOneField(
        SportsOrganisation, on_delete=models.CASCADE, related_name="branding",
    )
    display_name = models.CharField(max_length=200, blank=True)
    logo = models.ImageField(upload_to=branding_upload, null=True, blank=True)
    crest = models.ImageField(upload_to=branding_upload, null=True, blank=True)
    primary_color = models.CharField(max_length=7, default="#0A2340", validators=[HEX_COLOUR])
    secondary_color = models.CharField(max_length=7, default="#1D5FD6", validators=[HEX_COLOUR])
    accent_color = models.CharField(max_length=7, default="#0E9F6E", validators=[HEX_COLOUR])
    signatory_name = models.CharField(max_length=120, blank=True)
    signatory_title = models.CharField(max_length=120, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "EduSport branding"

    def __str__(self):
        return f"Branding · {self.organisation}"

    @property
    def name(self):
        return self.display_name or self.organisation.name


class SportsOrganisationSettings(models.Model):
    """Tenant behaviour switches (competition rules live in the engine)."""

    organisation = models.OneToOneField(
        SportsOrganisation, on_delete=models.CASCADE, related_name="settings",
    )
    default_sport = models.CharField(max_length=20, default="football")
    enabled_sports = models.JSONField(default=list, blank=True)
    registration_requires_approval = models.BooleanField(default=True)
    public_portal_enabled = models.BooleanField(default=False)
    public_show_athletes = models.BooleanField(
        default=False,
        help_text="Athlete profiles stay private unless this is switched on with consent.",
    )
    allow_cross_organisation_competitions = models.BooleanField(default=True)
    certificate_prefix = models.CharField(
        max_length=8, default="EDS",
        help_text="Serial prefix for this tenant's certificates (e.g. EDS-2027-FOOT-000001).",
    )
    data_retention_months = models.PositiveSmallIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "EduSport settings"

    def __str__(self):
        return f"Settings · {self.organisation}"


# =========================================================
# PLANS & SUBSCRIPTION
# =========================================================
class OrganisationPlan(models.Model):
    """A commercial EduSport plan (independent of EduData Hub school plans)."""

    TIERS = [
        ("starter", "Starter"),
        ("professional", "Professional"),
        ("league", "League"),
        ("federation", "Federation"),
        ("enterprise", "Enterprise"),
    ]

    slug = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    tier = models.CharField(max_length=20, choices=TIERS, default="starter")
    description = models.CharField(max_length=255, blank=True)
    monthly_price = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                        validators=[MinValueValidator(0)])
    annual_price = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                       validators=[MinValueValidator(0)])
    currency = models.CharField(max_length=3, default="KES")
    trial_days = models.PositiveSmallIntegerField(default=14)
    athlete_limit = models.PositiveIntegerField(default=0, help_text="0 = unlimited")
    club_limit = models.PositiveIntegerField(default=0, help_text="0 = unlimited")
    competition_limit = models.PositiveIntegerField(default=0, help_text="0 = unlimited")
    storage_mb = models.PositiveIntegerField(default=0, help_text="0 = unlimited")
    features = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "monthly_price"]

    def __str__(self):
        return self.name


class SportsOrganisationSubscription(models.Model):
    """One subscription per organisation; the single source of entitlement truth."""

    STATUSES = [
        ("trialing", "Trialing"),
        ("active", "Active"),
        ("past_due", "Past due"),
        ("suspended", "Suspended"),
        ("cancelled", "Cancelled"),
        ("expired", "Expired"),
    ]
    CYCLES = [("monthly", "Monthly"), ("annual", "Annual")]

    organisation = models.OneToOneField(
        SportsOrganisation, on_delete=models.CASCADE, related_name="subscription",
    )
    plan = models.ForeignKey(OrganisationPlan, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="subscriptions")
    status = models.CharField(max_length=12, choices=STATUSES, default="trialing", db_index=True)
    billing_cycle = models.CharField(max_length=10, choices=CYCLES, default="monthly")
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    current_period_start = models.DateField(null=True, blank=True)
    current_period_end = models.DateField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    #: Days of access granted after ``current_period_end`` (renewal funnel, not a hard cut).
    GRACE_DAYS = 7

    class Meta:
        verbose_name = "EduSport subscription"

    def __str__(self):
        return f"{self.organisation} · {self.get_status_display()}"

    @property
    def is_valid(self):
        """True while the tenant may use the platform (grace window included)."""
        if self.status in ("suspended", "cancelled", "expired"):
            return False
        today = timezone.localdate()
        if self.status == "trialing" and self.trial_ends_at:
            return (self.trial_ends_at.date() + timedelta(days=self.GRACE_DAYS)) >= today
        if self.current_period_end:
            return (self.current_period_end + timedelta(days=self.GRACE_DAYS)) >= today
        return self.status in ("trialing", "active")

    @property
    def in_grace(self):
        today = timezone.localdate()
        return bool(
            self.current_period_end
            and self.current_period_end < today
            and self.is_valid
        )


# =========================================================
# INVITATIONS
# =========================================================
class SportsOrganisationInvitation(models.Model):
    """Email invitation to join an organisation (token stored hashed)."""

    STATUSES = [("pending", "Pending"), ("accepted", "Accepted"),
                ("revoked", "Revoked"), ("expired", "Expired")]

    organisation = models.ForeignKey(
        SportsOrganisation, on_delete=models.CASCADE, related_name="invitations",
    )
    email = models.EmailField()
    role = models.CharField(max_length=24, choices=SportsOrganisationMembership.ROLES, default="coach")
    token_hash = models.CharField(max_length=128)
    token_hint = models.CharField(max_length=12, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    expires_at = models.DateTimeField()
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="edusport_invitations_sent",
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="edusport_invitations_accepted",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    DEFAULT_VALID_DAYS = 14

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "email"],
                condition=models.Q(status="pending"),
                name="unique_pending_edusport_invitation",
            ),
        ]

    def __str__(self):
        return f"{self.email} → {self.organisation}"

    @property
    def is_expired(self):
        return self.status == "pending" and self.expires_at < timezone.now()

    @property
    def is_pending(self):
        return self.status == "pending" and not self.is_expired


# =========================================================
# AUDIT & INTEGRATIONS
# =========================================================
class SportsOrganisationAuditLog(models.Model):
    """Immutable trail of important tenant and platform actions."""

    organisation = models.ForeignKey(
        SportsOrganisation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="audit_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="edusport_audit_entries",
    )
    action = models.CharField(max_length=64, db_index=True)
    target_type = models.CharField(max_length=64, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organisation", "-created_at"], name="edusport_audit_org_idx")]

    def __str__(self):
        return f"{self.action} · {self.organisation or 'platform'}"

    @property
    def detail_summary(self):
        """Compact human-readable detail for tables (never raw JSON blobs)."""
        if not self.detail:
            return ""
        return " · ".join(f"{key}={value}" for key, value in self.detail.items())[:180]


class SportsOrganisationIntegration(models.Model):
    """Non-secret configuration pointer for a tenant integration.

    Credentials stay in environment variables / the platform's encrypted
    configuration tables — never in this row.
    """

    KINDS = [
        ("payments", "Payments"),
        ("live_data", "Live match data"),
        ("email", "Email"),
        ("sms", "SMS"),
        ("analytics", "Analytics"),
        ("storage", "Storage"),
    ]

    organisation = models.ForeignKey(
        SportsOrganisation, on_delete=models.CASCADE, related_name="integrations",
    )
    kind = models.CharField(max_length=16, choices=KINDS)
    provider = models.CharField(max_length=60)
    config = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "provider"]
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "kind", "provider"],
                name="unique_edusport_integration",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.provider}"
