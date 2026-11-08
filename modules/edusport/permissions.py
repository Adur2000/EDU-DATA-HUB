"""Per-person access on top of plan entitlements.

The organisation's plan (plus Control Tower overrides) is the ceiling. A
membership can only *narrow* that ceiling: a denied feature is hidden from the
sidebar, refused by direct URL, and refused by the panel guards. Platform staff
always keep support access.
"""
from .entitlements import FEATURES, entitlements_for

#: Membership roles that may create and change sporting records.
WRITE_ROLES = ("org_admin", "competition_admin", "club_admin", "team_manager", "coach")


def may_write(membership, is_staff=False):
    return bool(is_staff or (membership and membership.role in WRITE_ROLES))


def entitlements_cached(organisation):
    """One entitlements object per organisation per request."""
    cached = getattr(organisation, "_es_entitlements", None)
    if cached is None:
        cached = entitlements_for(organisation)
        organisation._es_entitlements = cached
    return cached


def denied_features(membership):
    """Features switched off for this person (only keys in FEATURES)."""
    if membership is None:
        return set()
    raw = getattr(membership, "feature_overrides", None) or {}
    return {key for key, value in raw.items() if value is False and key in FEATURES}


def organisation_features(organisation):
    entitlements = entitlements_cached(organisation)
    return {feature for feature in FEATURES if entitlements.can(feature)}


def member_can(organisation, membership, feature, is_staff=False):
    if is_staff:
        return True
    if not entitlements_cached(organisation).can(feature):
        return False
    return feature not in denied_features(membership)


def member_features(organisation, membership, is_staff=False):
    allowed = organisation_features(organisation)
    if is_staff:
        return allowed
    return allowed - denied_features(membership)
