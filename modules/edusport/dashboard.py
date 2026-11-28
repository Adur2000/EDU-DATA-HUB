"""Command Centre data for the EduSport workspace.

The dashboard must not cost more queries as the tenant grows: everything here is
an aggregate, a sliced list with ``select_related``, or a number the entitlement
service already measured. Standalone organisations (no school link) skip the
engine queries entirely instead of asking questions the engine cannot answer.
"""
from django.db.models import Count, Q
from django.utils import timezone

from modules.sports.models import (
    CoCurricularEvent, EquipmentCheckout, Facility, FacilityBooking, Match, Tournament,
)

#: KPI sets per organisation type — real counters, never placeholders.
_KPI_LABELS = {
    "federation": (("Member clubs", "clubs"), ("Registered athletes", "athletes"),
                   ("Competitions", "competitions"), ("Venues", "venues")),
    "association": (("Member clubs", "clubs"), ("Registered athletes", "athletes"),
                    ("Competitions", "competitions"), ("Venues", "venues")),
    "league": (("Competitions", "competitions"), ("Teams", "teams"),
               ("Fixtures", "matches"), ("Venues", "venues")),
    "school": (("Teams", "teams"), ("Players", "athletes"),
               ("Games", "matches"), ("Venues", "venues")),
    "club": (("Squads", "teams"), ("Players", "athletes"),
             ("Games", "matches"), ("Venues", "venues")),
    "academy": (("Squads", "teams"), ("Players", "athletes"),
                ("Games", "matches"), ("Venues", "venues")),
    "tournament_organiser": (("Competitions", "competitions"), ("Teams", "teams"),
                             ("Games", "matches"), ("Venues", "venues")),
}
_DEFAULT_KPIS = (("Teams", "teams"), ("Players", "athletes"),
                 ("Games", "matches"), ("Venues", "venues"))


def _kpis(organisation, usage, stats, venues=0):
    spec = _KPI_LABELS.get(organisation.org_type, _DEFAULT_KPIS)
    rows = []
    for index, (label, key) in enumerate(spec):
        rows.append({
            "label": label,
            "value": venues if key == "venues" else usage.get(key, 0),
            "hint": f"{stats['upcoming']} scheduled" if key == "matches" else "",
            "accent": index == 1,
            "column": index,
        })
    return rows


def _alerts(organisation, stats, pending_bookings, overdue_kit, entitlements):
    alerts = []
    if stats["unconfirmed"]:
        alerts.append({
            "tone": "warn",
            "title": f"{stats['unconfirmed']} fixture(s) still unconfirmed",
            "detail": "Scheduled in the past but not marked completed or cancelled.",
            "url_name": "edusport:workspace",
            "url_query": "?panel=fixtures",
        })
    if pending_bookings:
        alerts.append({
            "tone": "warn",
            "title": f"{pending_bookings} facility booking(s) awaiting approval",
            "detail": "Approve or decline them so staff can plan sessions.",
            "url_name": "edusport:workspace",
            "url_query": "?panel=facilities",
        })
    if overdue_kit:
        alerts.append({
            "tone": "danger",
            "title": f"{overdue_kit} equipment loan(s) overdue",
            "detail": "Kit was due back and is still checked out.",
            "url_name": "edusport:workspace",
            "url_query": "?panel=equipment",
        })
    if stats["live"]:
        alerts.append({
            "tone": "blue",
            "title": f"{stats['live']} match(es) in play",
            "detail": "Update scores when the whistle goes.",
            "url_name": "edusport:workspace",
            "url_query": "?panel=fixtures",
        })
    subscription = getattr(organisation, "subscription", None)
    if subscription and subscription.status == "trialing" and subscription.trial_ends_at:
        days = (subscription.trial_ends_at.date() - timezone.localdate()).days
        if 0 <= days <= 7:
            alerts.append({
                "tone": "warn",
                "title": f"Trial ends in {days} day(s)",
                "detail": "Keep competitions and certificates running without a gap.",
                "url_name": "edusport:settings",
            })
    if not entitlements.is_live:
        alerts.append({
            "tone": "danger",
            "title": "Subscription not active",
            "detail": "Workspace settings stay open; competition features are paused.",
            "url_name": "edusport:settings",
        })
    return alerts


#: Membership roles that get a focused, personal workspace rather than the
#: organisation-wide command view.
PERSONAL_ROLES = (
    "coach", "team_manager", "referee", "official", "analyst", "athlete", "guardian",
)


def role_lens(organisation, user, membership):
    """A role's own slice of the workspace — never the admin screens.

    Coaches and team managers see the squads assigned to them and their next
    fixtures; athletes see their own teams and fixtures; officiating and
    guardian roles get the portal links that already exist for them.
    """
    role = getattr(membership, "role", "") if membership is not None else ""
    if role not in PERSONAL_ROLES:
        return None

    today = timezone.localdate()
    if role in ("coach", "team_manager"):
        from modules.sports.models import SportTeam

        teams = list(
            SportTeam.objects.filter(organisation=organisation, coach__user=user)
            .only("id", "name", "sport", "age_group")[:6]
        )
        fixtures = []
        if teams:
            fixtures = list(
                Match.objects.filter(
                    organisation=organisation, team_id__in=[team.pk for team in teams],
                    status="scheduled", date__gte=today,
                ).select_related("team").order_by("date", "time")[:5]
            )
        return {
            "role": role,
            "heading": "Your teams",
            "teams": teams,
            "fixtures": fixtures,
            "empty": "No squad is assigned to you yet — ask an organisation administrator.",
        }

    if role == "athlete":
        from modules.sports.models import TeamMember

        squads = list(
            TeamMember.objects.filter(
                student__user=user, team__organisation=organisation, status="active",
            ).select_related("team")[:6]
        )
        team_ids = [row.team_id for row in squads]
        fixtures = []
        if team_ids:
            fixtures = list(
                Match.objects.filter(
                    organisation=organisation, team_id__in=team_ids,
                    status="scheduled", date__gte=today,
                ).select_related("team").order_by("date", "time")[:5]
            )
        return {
            "role": role,
            "heading": "My teams",
            "teams": [row.team for row in squads],
            "fixtures": fixtures,
            "empty": "You are not in a squad yet — ask your coach to add you.",
        }

    return {
        "role": role,
        "heading": "Your workspace",
        "teams": [],
        "fixtures": [],
        "empty": "Your match appointments and reports appear on the schedule.",
    }


def command_centre(organisation, entitlements, user=None, membership=None):
    """Everything the Command Centre renders, in a fixed number of queries."""
    usage = entitlements.usage()
    today = timezone.localdate()
    school_linked = bool(getattr(organisation, "is_school_linked", False))

    stats = {"upcoming": 0, "unconfirmed": 0, "live": 0, "played": usage.get("matches", 0)}
    data = {
        "school_linked": school_linked,
        "today": [],
        "upcoming": [],
        "results": [],
        "events": [],
        "tournaments": [],
        "alerts": [],
        "stats": stats,
        "standings": [],
        "standing_competition": None,
        "season": str(today.year),
        "role_lens": None,
        "is_new": usage.get("teams", 0) == 0
        and usage.get("matches", 0) == 0
        and usage.get("competitions", 0) == 0,
    }

    pending_bookings = overdue_kit = 0
    if True:
        # Standalone clubs and federations own engine rows directly through the
        # ``organisation`` FK, so the dashboard reads them for every tenant —
        # the school link only adds learner records, not fixtures or competitions.
        matches = Match.objects.filter(organisation=organisation)
        stats.update(matches.aggregate(
            upcoming=Count("pk", filter=Q(date__gte=today, status="scheduled")),
            unconfirmed=Count("pk", filter=Q(date__lt=today, status="scheduled")),
            live=Count("pk", filter=Q(status="live")),
        ))
        # Today and the next fixtures come from one query; results from another.
        horizon = list(
            matches.filter(date__gte=today, status__in=("scheduled", "live"))
            .select_related("team").order_by("date", "time")[:12],
        )
        data["today"] = [match for match in horizon if match.date == today][:6]
        data["upcoming"] = [match for match in horizon if match.date > today][:5]
        data["results"] = list(
            matches.filter(status="completed").select_related("team")
            .order_by("-date", "-time")[:5],
        )
        data["events"] = list(
            CoCurricularEvent.objects.filter(organisation=organisation, start_date=today)
            .order_by("start_date", "title")[:5],
        )
        data["tournaments"] = list(
            Tournament.objects.filter(organisation=organisation)
            .exclude(status="completed")
            .annotate(
                total=Count("tournament_matches", distinct=True),
                played=Count("tournament_matches",
                             filter=Q(tournament_matches__status="approved"),
                             distinct=True),
            )
            .order_by("start_date", "name")[:4],
        )
        pending_bookings = FacilityBooking.objects.filter(
            facility__organisation=organisation, status="pending",
        ).count()
        overdue_kit = EquipmentCheckout.objects.filter(
            item__organisation=organisation, status="out", due_return__lt=today,
        ).count()
        # A compact standings preview: the newest competition that has a table
        # to show. Only approved results count (see competition.standings).
        from modules.sports.competition import standings

        table_competition = (
            Tournament.objects.filter(organisation=organisation)
            .exclude(format="knockout").order_by("-created_at").first()
        )
        if table_competition is not None:
            data["standing_competition"] = table_competition
            data["standings"] = standings(table_competition)[:6]

    data["venues"] = Facility.objects.filter(organisation=organisation).count()
    data["has_engine_data"] = bool(
        usage.get("teams") or usage.get("matches") or usage.get("competitions")
    )
    data["alerts"] = _alerts(organisation, stats, pending_bookings, overdue_kit, entitlements)
    data["kpis"] = _kpis(organisation, usage, stats, venues=data["venues"])
    if user is not None:
        data["role_lens"] = role_lens(organisation, user, membership)
    return data
