"""Central entitlement service for EduSport.

Every plan restriction is resolved here — views never hard-code plan names or
feature lists. A tenant without a plan (or without a subscription) gets the
safe baseline feature set, never full access.
"""
from .models import SportsOrganisationSubscription

#: Every switchable capability in the platform.
FEATURES = (
    "workspace",
    "org_profile",
    "members",
    "branding",
    "settings",
    "clubs",
    "teams",
    "athletes",
    "competitions",
    "matches",
    "officials",
    "disciplinary",
    "transfers",
    "certificates",
    "finance",
    "sponsorship",
    "public_portal",
    "reports",
    "exports",
    "api",
)

#: What a brand-new tenant can do before any plan is assigned.
BASELINE_FEATURES = (
    "workspace",
    "org_profile",
    "members",
    "branding",
    "settings",
    "clubs",
    "teams",
    "matches",
    "certificates",
    "reports",
)

#: Seeded plan feature sets (used by the seed migration and kept editable in
#: the database from then on).
PLAN_FEATURES = {
    "starter": (
        "workspace", "org_profile", "members", "branding", "settings",
        "clubs", "teams", "matches", "reports",
    ),
    "professional": (
        "workspace", "org_profile", "members", "branding", "settings",
        "clubs", "teams", "athletes", "competitions", "matches",
        "officials", "certificates", "reports", "exports",
    ),
    "league": (
        "workspace", "org_profile", "members", "branding", "settings",
        "clubs", "teams", "athletes", "competitions", "matches", "officials",
        "disciplinary", "transfers", "certificates", "reports", "exports",
        "public_portal",
    ),
    "federation": (
        "workspace", "org_profile", "members", "branding", "settings",
        "clubs", "teams", "athletes", "competitions", "matches", "officials",
        "disciplinary", "transfers", "certificates", "finance", "sponsorship",
        "reports", "exports", "public_portal", "api",
    ),
    "enterprise": FEATURES,
}

#: Usage counter -> limit field on the plan.
LIMIT_FIELDS = {
    "athletes": "athlete_limit",
    "clubs": "club_limit",
    "competitions": "competition_limit",
    "storage_mb": "storage_mb",
}


class Entitlements:
    """Resolved capabilities and limits for one organisation."""

    def __init__(self, organisation, subscription=None):
        self.organisation = organisation
        self.subscription = subscription or self._subscription()
        self.plan = getattr(self.subscription, "plan", None)

    def _subscription(self):
        try:
            return self.organisation.subscription
        except SportsOrganisationSubscription.DoesNotExist:
            return None

    # -- features ---------------------------------------------------------
    @property
    def plan_features(self):
        """What the plan alone allows, before tenant overrides.

        A school-linked tenant whose Control Tower module matrix is fully on
        has full school rights, so its EduSport workspace is not held back by
        the organisation's default trial plan. Explicit EduSport feature
        switches (``organisation.feature_overrides``) still apply below.
        """
        cached = getattr(self, "_plan_features_cache", None)
        if cached is not None:
            return set(cached)
        if self._school_has_full_rights():
            features = set(FEATURES)
        elif self.plan and self.plan.features:
            features = set(self.plan.features)
        else:
            features = set(BASELINE_FEATURES)
        self._plan_features_cache = frozenset(features)
        return features

    def _school_has_full_rights(self):
        """Control Tower has granted this school every module."""
        cached = getattr(self, "_school_full_rights", None)
        if cached is not None:
            return cached
        full = False
        if self.organisation.is_school_linked:
            from results.models import SchoolFeatureAccess

            school = self.organisation.school
            access = SchoolFeatureAccess.objects.filter(school=school).first()
            full = bool(access and access.has_full_module_access())
        self._school_full_rights = full
        return full

    @property
    def overrides(self):
        """Control Tower switches for this tenant (feature -> bool)."""
        raw = getattr(self.organisation, "feature_overrides", None) or {}
        return {key: bool(value) for key, value in raw.items() if key in FEATURES}

    @property
    def features(self):
        """Plan features with the platform's per-tenant overrides applied."""
        features = set(self.plan_features)
        for feature, allowed in self.overrides.items():
            if allowed:
                features.add(feature)
            else:
                features.discard(feature)
        return features

    def can(self, feature):
        if feature not in FEATURES:
            return False
        if not self.is_live:
            return feature in ("workspace", "org_profile", "members", "branding", "settings")
        return feature in self.features

    @property
    def is_live(self):
        """False when the tenant has no valid subscription (grace included)."""
        return bool(self.subscription and self.subscription.is_valid)

    # -- limits -----------------------------------------------------------
    def limit(self, name):
        """Numeric limit for ``name``; ``None`` means unlimited."""
        field = LIMIT_FIELDS.get(name)
        if not field or not self.plan:
            return None
        value = getattr(self.plan, field, 0) or 0
        return value or None

    def usage(self):
        """Real engine counts for this tenant (no invented numbers).

        Memoised per instance: a page that renders the dashboard and then asks
        ``at_limit()`` does not re-run the same aggregate counts.
        """
        cached = getattr(self, "_usage", None)
        if cached is not None:
            return cached

        from modules.sports.models import (
            Certificate, Club, Match, SportTeam, TeamMember, Tournament,
        )

        organisation = self.organisation
        usage = {
            "teams": SportTeam.objects.filter(organisation=organisation).count(),
            "clubs": Club.objects.filter(organisation=organisation).count(),
            # One query, distinct learners — never count then re-count.
            "athletes": TeamMember.objects.filter(
                team__organisation=organisation, status="active",
            ).values("student_id").distinct().count(),
            "matches": Match.objects.filter(organisation=organisation).count(),
            "competitions": Tournament.objects.filter(organisation=organisation).count(),
            "certificates": Certificate.objects.filter(organisation=organisation).count(),
            "members": organisation.memberships.filter(status="active").count(),
        }
        self._usage = usage
        return usage

    def at_limit(self, name):
        allowed = self.limit(name)
        if allowed is None:
            return False
        used = self.usage().get(name, 0)
        return used >= allowed

    # -- presentation -----------------------------------------------------
    def summary(self):
        usage = self.usage()
        rows = []
        for key in ("athletes", "clubs", "competitions"):
            allowed = self.limit(key)
            rows.append({
                "key": key,
                "label": key.replace("_", " ").title(),
                "used": usage.get(key, 0),
                "limit": allowed,
                "percent": min(100, round(100 * usage.get(key, 0) / allowed)) if allowed else 0,
            })
        return {
            "plan": self.plan,
            "subscription": self.subscription,
            "is_live": self.is_live,
            "usage": usage,
            "rows": rows,
        }


def entitlements_for(organisation):
    return Entitlements(organisation)


def organisation_has_feature(organisation, feature):
    return entitlements_for(organisation).can(feature)
