"""EduSport navigation — grouped, role-aware and plan-aware.

Every item opens a **panel inside the workspace** (``?panel=<key>``); the
sidebar never navigates into the old Sports & Clubs pages. The navigation is
presentation only: ``org_access`` and the entitlement service still decide what
a request may read or write, and a locked item is a modal, never a link.
"""
from dataclasses import dataclass, field

from django.urls import reverse


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    icon: str
    #: Panel key understood by ``panels.BUILDERS``.
    panel: str
    #: Entitlement key from ``entitlements.FEATURES`` (None = not plan-gated).
    feature: str | None = None
    #: Only rendered for organisation administrators / platform staff.
    admin_only: bool = False
    #: The engine needs a school-linked workspace to have any data to show.
    requires_school: bool = False
    #: Optional team-level tab carried into the panel.
    tab: str = ""
    aliases: tuple = field(default=())


GROUPS = (
    ("home", "Home", (
        NavItem("command", "Command Centre", "⚡", "command"),
    )),
    ("sport", "Sport", (
        NavItem("teams", "Teams", "👥", "teams", "teams"),
        NavItem("clubs", "Clubs & societies", "🏛️", "clubs", "clubs"),
        NavItem("athletes", "Athletes", "🎓", "athletes", "athletes", requires_school=True),
        NavItem("registry", "Athlete registry", "🪪", "registry", "athletes"),
    )),
    ("competitions", "Competitions", (
        NavItem("matchday", "Matchday Centre", "📋", "matchday", "matches",
                requires_school=True),
        NavItem("tournaments", "Competitions", "🏆", "tournaments",
                "competitions"),
        NavItem("fixtures", "Fixtures & results", "📅", "fixtures", "matches"),
        NavItem("calendar", "Calendar", "🗓️", "calendar"),
        NavItem("live", "Live scoring", "🔴", "live", "matches"),
        NavItem("officials", "Officials", "🧑‍⚖️", "officials", "officials"),
    )),
    ("operations", "Operations", (
        NavItem("schedule", "Schedule", "🧭", "schedule"),
        NavItem("facilities", "Facilities", "🏟️", "facilities"),
        NavItem("equipment", "Equipment", "🎽", "equipment"),
        NavItem("transport", "Transport", "🚐", "transport", "matches"),
    )),
    ("performance", "Performance", (
        NavItem("scouting", "Talent & scouting", "🔭", "scouting", requires_school=True),
        NavItem("training", "Training & welfare", "🩺", "training", "athletes"),
        NavItem("sports_finance", "Finance", "💳", "sports_finance", "finance"),
        NavItem("insights", "Analytics & insights", "📈", "insights", "reports"),
        NavItem("reports", "Reports", "📊", "reports", "reports"),
        NavItem("certificates", "Certification Centre", "🏅", "certificates",
                "certificates", requires_school=True),
    )),
    ("community", "Community", (
        NavItem("parent", "Parent & athlete access", "👨‍👩‍👧", "parent",
                requires_school=True),
        NavItem("portal", "Public portal", "🌐", "portal", "public_portal"),
    )),
    ("organisation", "Organisation", (
        NavItem("members", "Members & roles", "🧑‍🤝‍🧑", "members", "members",
                admin_only=True),
        NavItem("org_profile", "Organisation profile", "🛡️", "org_profile",
                "org_profile", admin_only=True),
        NavItem("settings", "Organisation settings", "⚙️", "settings", "settings",
                admin_only=True),
        NavItem("audit", "Audit trail", "🧾", "audit", admin_only=True),
    )),
)

#: What each locked capability actually does — shown in the upgrade modal.
FEATURE_COPY = {
    "teams": "Squads, rosters, captains and team records.",
    "clubs": "Clubs and societies, their membership, meetings and budgets.",
    "athletes": "Individual athlete profiles, participation and history.",
    "competitions": "Tournaments, league tables and knockout brackets.",
    "matches": "Fixtures, results and the matchday squad planner.",
    "certificates": "Design, issue, verify and bulk-export certificates.",
    "reports": "Participation, performance and spreadsheet exports.",
    "finance": "Budgets, subscriptions and financial reporting.",
    "sponsorship": "Sponsors, packages and partner reporting.",
    "public_portal": "A public-facing competition and results portal.",
    "exports": "Spreadsheet and data exports of your organisation's records.",
    "api": "Programmatic access to your organisation's data.",
    "officials": "Referees and match officials, appointments and reports.",
    "disciplinary": "Disciplinary cases, hearings and sanctions.",
    "transfers": "Player registration and transfer records.",
}

_NO_ENGINE_REASON = (
    "Sports & Clubs stores every roster, fixture and certificate against a "
    "school. This organisation has no school link yet, so the workspace has no "
    "records to open. The platform team can link a school from Control Tower → "
    "this organisation → Linked school."
)


def plans_by_feature(request=None):
    """The smallest (cheapest) active plan that includes each feature."""
    from .models import OrganisationPlan

    cached = getattr(request, "_edusport_plan_index", None) if request else None
    if cached is not None:
        return cached

    best = {}
    for plan in OrganisationPlan.objects.filter(is_active=True).order_by(
        "sort_order", "monthly_price",
    ):
        features = plan.features or ()
        for feature in features:
            current = best.get(feature)
            if current is None or len(features) < current[0]:
                best[feature] = (len(features), plan.name)
    index = {feature: value[1] for feature, value in best.items()}
    if request is not None:
        request._edusport_plan_index = index
    return index


def workspace_url(panel_key, **params):
    url = f"{reverse('edusport:workspace')}?panel={panel_key}"
    for name, value in params.items():
        if value not in (None, ""):
            url += f"&{name}={value}"
    return url


def build_navigation(request, organisation, entitlements, *, can_manage=False,
                     is_staff=False, membership=None):
    """Return the grouped navigation for this request."""
    requested = (request.GET.get("panel") or "command") if request else "command"
    view_name = (getattr(getattr(request, "resolver_match", None), "view_name", "") or "")
    if view_name == "edusport:matchday":
        requested = "matchday"
    plan_index = plans_by_feature(request)

    from .permissions import member_features

    allowed = None if is_staff else member_features(organisation, membership)

    groups = []
    for group_key, group_label, items in GROUPS:
        rendered = []
        for item in items:
            if item.admin_only and not (can_manage or is_staff):
                continue

            locked, lock = False, None
            if not is_staff:
                if item.feature and item.feature not in allowed:
                    locked = True
                    on_plan = entitlements.can(item.feature)
                    lock = {
                        "label": item.label,
                        "description": FEATURE_COPY.get(
                            item.feature, "A capability of the EduSport platform.",
                        ),
                        "reason": "plan" if not on_plan else "access",
                        "plan": plan_index.get(item.feature, "") if not on_plan else "",
                        "detail": "" if on_plan else None,
                    }
                    if on_plan:
                        lock["detail"] = (
                            "This service is included in your organisation's plan but "
                            "was switched off for your account. Ask an organisation "
                            "administrator or the EduSport platform team to restore it."
                        )
                elif item.requires_school and not organisation.is_school_linked:
                    locked = True
                    lock = {
                        "label": item.label,
                        "description": FEATURE_COPY.get(
                            item.feature, "A capability of the Sports & Clubs engine.",
                        ),
                        "reason": "workspace",
                        "plan": "",
                        "detail": _NO_ENGINE_REASON,
                    }

            rendered.append({
                "key": item.key,
                "label": item.label,
                "icon": item.icon,
                "url": workspace_url(item.panel, tab=item.tab),
                "active": requested in (item.panel, item.key, *item.aliases),
                "locked": locked,
                "lock": lock,
            })
        if rendered:
            groups.append({"key": group_key, "label": group_label, "items": rendered})
    return groups
