"""Sidebar/badge state for the EduSport entry.

Kept deliberately cheap because it runs on every authenticated page:

* portal roles (teacher / student / parent) never render the school-admin
  sidebar, so they are answered without touching the database;
* a request that already resolved its tenant (any ``/edusport/`` page) reuses
  that list — no second membership query;
* school administrators only need the school's link row, not a membership join.
"""
from django.core.cache import cache
from django.urls import NoReverseMatch, reverse

from modules.sports.access import is_platform_staff
from results.group_access import is_group_head

from .access import memberships_for
from .models import SportsOrganisationSchoolLink

#: Roles whose pages use the portal shell (no EduSport sidebar item).
PORTAL_ROLES = ("teacher", "student", "parent")


def _safe_reverse(name, fallback="/"):
    try:
        return reverse(name)
    except NoReverseMatch:  # pragma: no cover - URLs always exist
        return fallback


def _payload(entry, switcher):
    return {"edusport_entry": entry, "edusport_switcher": switcher}


def edusport_entry(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return _payload(None, [])

    if hasattr(request, "_edusport_entry"):
        return _payload(
            request._edusport_entry, getattr(request, "_edusport_switcher", []),
        )

    role = getattr(user, "role", "")
    entry = None
    switcher = []

    if is_platform_staff(user):
        entry = {
            "state": "platform",
            "label": "EduSport Console",
            "badge": "Platform",
            "url": _safe_reverse("edusport:platform"),
        }
    elif role in PORTAL_ROLES:
        # The EduSport item lives in the school-admin sidebar only.
        request._edusport_entry = None
        request._edusport_switcher = []
        return _payload(None, [])
    else:
        memberships = getattr(request, "_edusport_memberships", None)
        if memberships is None and not getattr(user, "school_id", None):
            memberships = list(memberships_for(user))
            request._edusport_memberships = memberships

        if memberships:
            switcher = [membership.organisation for membership in memberships]
            organisation = switcher[0]
            state = "active" if organisation.status in ("active", "trial") else organisation.status
            entry = {
                "state": state,
                "label": organisation.name,
                "badge": {"trial": "Trial", "expired": "Renew"}.get(state, "Open"),
                "url": _safe_reverse("edusport:workspace"),
            }
        elif getattr(user, "school_id", None):
            # One school link drives a sidebar item on every page; cache it
            # briefly so the dashboard does not pay for it each request.
            link_key = f"edusport_school_link:{user.school_id}"
            link = cache.get(link_key)
            if link is None:
                link = (
                    SportsOrganisationSchoolLink.objects
                    .select_related("organisation")
                    .only("organisation__name", "organisation__status",
                          "activated_at", "revoked_at")
                    .filter(school_id=user.school_id).first()
                ) or False
                cache.set(link_key, link, 60)
            link = link or None
            if link is not None:
                if link.is_activated:
                    state, badge = "active", "Open"
                elif link.is_revoked:
                    state, badge = "suspended", "Restricted"
                elif is_group_head(user) or role in ("admin", "ceo", "super_admin") or user.is_superuser:
                    state, badge = "not_activated", "Activate"
                else:
                    state, badge = "not_activated", ""
                entry = {
                    "state": state,
                    "label": link.organisation.name,
                    "badge": badge,
                    "url": _safe_reverse("edusport:home"),
                }
            elif is_group_head(user) or role in ("admin", "ceo", "super_admin") or user.is_superuser:
                entry = {
                    "state": "unavailable",
                    "label": "EduSport",
                    "badge": "",
                    "url": _safe_reverse("edusport:home"),
                }

    request._edusport_entry = entry
    request._edusport_switcher = switcher
    return _payload(entry, switcher)
