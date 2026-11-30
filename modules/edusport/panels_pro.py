"""Pro panels: registry, officials, training & welfare, finance, transport,
live scoring, public portal and analytics.

Builders register into the same ``panels.BUILDERS`` mapping the workspace uses,
so routing, entitlement checks and the shell need no special cases.
"""
from django.db.models import Count, Q, Sum
from django.urls import reverse
from django.utils import timezone

from modules.sports import pro
from modules.sports.models import (
    Athlete,
    SportTeam,
    TournamentMatch,
    LiveMatch,
    MatchAppointment,
    MpesaMessage,
    Official,
    SportsTransaction,
    Tournament,
    TransportTrip,
    TrainingSession,
    WelfareRecord,
)
from modules.sports.registry import catalogue

from .panels import (
    _kpi,
    _row,
    base,
    panel_url,
    register,
    scoped,
)

SPORTS = catalogue()
SPORT_OPTIONS = [(row["code"], row["name"]) for row in SPORTS]
STATUS_TONE = {"active": "green", "trial": "warn", "inactive": "", "transferred": "warn"}


def _money(amount, organisation):
    return f"{organisation.currency} {amount:,.0f}"


@register("registry", "Athlete registry", "🪪", "Sport")
def registry_panel(request, organisation, entitlements):
    query = (request.GET.get("q") or "").strip()
    sport = (request.GET.get("sport") or "").strip()
    status = (request.GET.get("status") or "").strip()
    rows = Athlete.objects.filter(organisation=organisation)
    if query:
        rows = rows.filter(
            Q(first_name__icontains=query) | Q(last_name__icontains=query)
            | Q(membership_number__icontains=query) | Q(email__icontains=query)
        )
    if sport:
        rows = rows.filter(sport=sport)
    if status:
        rows = rows.filter(status=status)
    stats = pro.athlete_stats(organisation)
    athletes = list(rows.select_related("student")[:120])
    return base(
        request, organisation, entitlements,
        key="registry", label="Athlete registry", icon="🪪", kicker="Sport",
        title="Athlete registry",
        subtitle="Independent athlete profiles for clubs, academies and federations.",
        kpis=(
            _kpi("Athletes", stats["total"]),
            _kpi("Active", stats["active"], "green"),
            _kpi("Minors", stats["minors"]),
            _kpi("No consent", stats["without_consent"],
                 "warn" if stats["without_consent"] else ""),
        ),
        template="edusport/panels/registry.html",
        extra={
            "athletes": athletes, "stats": stats, "sports": SPORT_OPTIONS,
            "filters": {"q": query, "sport": sport, "status": status},
            "status_choices": Athlete.STATUSES, "status_tone": STATUS_TONE,
            "today": timezone.localdate(),
        },
    )


@register("officials", "Officials", "🧑‍⚖️", "Competitions")
def officials_panel(request, organisation, entitlements):
    stats = pro.official_stats(organisation)
    officials = Official.objects.filter(organisation=organisation).order_by("name")
    appointments = (
        MatchAppointment.objects.filter(official__organisation=organisation)
        .select_related("official", "tournament_match__tournament")
        .order_by("-created_at")[:40]
    )
    ties = (
        TournamentMatch.objects.filter(tournament__organisation=organisation)
        .filter(status__in=("scheduled", "submitted", "approved"))
        .select_related("tournament")[:80]
    )
    return base(
        request, organisation, entitlements,
        key="officials", label="Officials", icon="🧑‍⚖️",
        kicker="Competitions",
        title="Officials & appointments",
        subtitle="Referees, umpires and scorers, appointed to real fixtures.",
        kpis=(
            _kpi("Officials", stats["total"]),
            _kpi("Active", stats["active"], "green"),
            _kpi("Unconfirmed", stats["awaiting"], "warn" if stats["awaiting"] else ""),
            _kpi("Match fees", _money(stats["fees"], organisation)),
        ),
        template="edusport/panels/officials.html",
        extra={
            "officials": officials, "appointments": appointments, "ties": ties,
            "sports": SPORT_OPTIONS, "roles": MatchAppointment.ROLES,
            "statuses": MatchAppointment.STATUSES,
            "grades": Official.GRADES, "stats": stats,
        },
    )


@register("training", "Training & welfare", "🩺", "Performance")
def training_panel(request, organisation, entitlements):
    sessions = (
        TrainingSession.objects.filter(organisation=organisation)
        .select_related("team").order_by("-date", "-id")[:30]
    )
    welfare = (
        WelfareRecord.objects.filter(organisation=organisation)
        .select_related("athlete").order_by("-occurred_on", "-id")[:30]
    )
    training = pro.training_summary(organisation)
    health = pro.welfare_summary(organisation)
    return base(
        request, organisation, entitlements,
        key="training", label="Training & welfare", icon="🩺",
        kicker="Performance",
        title="Training, load and welfare",
        subtitle="Sessions, attendance, injuries, return-to-play and guardian consent.",
        kpis=(
            _kpi("Sessions", training["sessions"]),
            _kpi("Avg planned load", training["avg_load"]),
            _kpi("Open cases", health["open"], "warn" if health["open"] else ""),
            _kpi("Attendance", f"{training['attendance']}%" if training["attendance"] is not None else "—"),
        ),
        template="edusport/panels/training.html",
        extra={
            "sessions": sessions, "welfare": welfare, "training": training,
            "health": health, "teams": scoped(SportTeam, organisation).order_by("name"),
            "athletes": Athlete.objects.filter(organisation=organisation).order_by("first_name", "last_name"),
            "kinds": WelfareRecord.KINDS, "statuses": WelfareRecord.STATUSES,
            "today": timezone.localdate(),
        },
    )


@register("sports_finance", "Finance", "💳", "Performance")
def finance_panel(request, organisation, entitlements):
    summary = pro.finance_summary(organisation)
    messages = MpesaMessage.objects.filter(organisation=organisation).select_related(
        "transaction")[:30]
    return base(
        request, organisation, entitlements,
        key="sports_finance", label="Finance", icon="💳",
        kicker="Performance",
        title="Sports finance & M-Pesa",
        subtitle="Income, expenses and M-Pesa reconciliation for the sports programme.",
        kpis=(
            _kpi("Income", _money(summary["income"], organisation), "green"),
            _kpi("Expense", _money(summary["expense"], organisation)),
            _kpi("Balance", _money(summary["balance"], organisation),
                 "warn" if summary["balance"] < 0 else "green"),
            _kpi("Needs matching", summary["unreconciled"],
                 "warn" if summary["unreconciled"] else ""),
        ),
        template="edusport/panels/sports_finance.html",
        extra={
            "summary": summary, "messages": messages,
            "directions": SportsTransaction.DIRECTIONS,
            "categories": SportsTransaction.CATEGORIES,
            "methods": SportsTransaction.METHODS,
            "teams": scoped(SportTeam, organisation).order_by("name"),
            "tournaments": scoped(Tournament, organisation).order_by("-created_at")[:40],
            "today": timezone.localdate(),
        },
    )


@register("transport", "Transport", "🚐", "Operations")
def transport_panel(request, organisation, entitlements):
    summary = pro.transport_summary(organisation)
    trips = TransportTrip.objects.filter(organisation=organisation).select_related(
        "team", "tournament").order_by("departure_at")[:40]
    return base(
        request, organisation, entitlements,
        key="transport", label="Transport", icon="🚐", kicker="Operations",
        title="Team transport",
        subtitle="Trips, drivers, seats and cost — planned against real fixtures.",
        kpis=(
            _kpi("Trips", summary["total"]),
            _kpi("Upcoming", summary["upcoming"], "green"),
            _kpi("Unconfirmed", summary["unconfirmed"],
                 "warn" if summary["unconfirmed"] else ""),
            _kpi("Planned cost", _money(summary["cost"], organisation)),
        ),
        template="edusport/panels/transport.html",
        extra={
            "summary": summary, "trips": trips,
            "teams": scoped(SportTeam, organisation).order_by("name"),
            "tournaments": scoped(Tournament, organisation).order_by("-created_at")[:40],
            "statuses": TransportTrip.STATUSES,
        },
    )


@register("live", "Live scoring", "🔴", "Competitions")
def live_panel(request, organisation, entitlements):
    matches = LiveMatch.objects.filter(organisation=organisation).order_by("-created_at")[:30]
    active = None
    live_id = (request.GET.get("live") or "").strip()
    if live_id.isdigit():
        active = LiveMatch.objects.filter(
            organisation=organisation, pk=int(live_id)).first()
    ties = (
        TournamentMatch.objects.filter(tournament__organisation=organisation)
        .filter(status__in=("scheduled", "submitted"))
        .select_related("tournament")[:80]
    )
    return base(
        request, organisation, entitlements,
        key="live", label="Live scoring", icon="🔴", kicker="Competitions",
        title="Live scoring",
        subtitle="Sport-aware scoreboards that work offline and submit results for approval.",
        kpis=(
            _kpi("Matches", matches.count() if hasattr(matches, "count") else len(matches)),
            _kpi("Live now", sum(1 for row in matches if row.status == "live"), "green"),
            _kpi("Finished", sum(1 for row in matches if row.status == "finished")),
        ),
        template="edusport/panels/live.html",
        extra={
            "matches": matches, "active": active, "sports": SPORT_OPTIONS,
            "ties": ties, "score": pro.scoreboard(active) if active else None,
            "side_choices": (("home", "Home"), ("away", "Away")),
            "events": active.events.select_related("created_by").order_by("-created_at")[:20] if active else [],
        },
    )


@register("insights", "Analytics & insights", "📈", "Performance")
def insights_panel(request, organisation, entitlements):
    analytics = pro.organisation_analytics(organisation)
    insights = pro.advisory_insights(organisation)
    return base(
        request, organisation, entitlements,
        key="insights", label="Analytics & insights", icon="📈",
        kicker="Performance",
        title="Analytics & advisory insights",
        subtitle="Participation, competition throughput, money and welfare in one view.",
        kpis=(
            _kpi("Active athletes", analytics["active_athletes"]),
            _kpi("Sports", analytics["sports"]),
            _kpi("Matches played", analytics["matches_played"]),
            _kpi("Open welfare", analytics["open_welfare"],
                 "warn" if analytics["open_welfare"] else ""),
        ),
        template="edusport/panels/insights.html",
        extra={"analytics": analytics, "insights": insights,
               "currency": organisation.currency},
    )


@register("portal", "Public portal", "🌐", "Community")
def portal_panel(request, organisation, entitlements):
    competitions = Tournament.objects.filter(
        organisation=organisation, published=True).order_by("-created_at")
    url = reverse("edusport:public_home", args=[organisation.slug])
    return base(
        request, organisation, entitlements,
        key="portal", label="Public portal", icon="🌐", kicker="Community",
        title="Public competition portal",
        subtitle="A login-free page for parents, schools and media — only published competitions appear.",
        kpis=(
            _kpi("Published", competitions.count(), "green"),
            _kpi("Draft", Tournament.objects.filter(
                organisation=organisation, published=False).count()),
        ),
        template="edusport/panels/portal.html",
        extra={
            "competitions": competitions,
            "public_url": url,
            "public_links": [
                {"name": row.name,
                 "url": reverse("edusport:public_competition",
                                args=[organisation.slug, row.pk])}
                for row in competitions
            ],
        },
    )


__all__ = [
    "registry_panel", "officials_panel", "training_panel", "finance_panel",
    "transport_panel", "live_panel", "insights_panel", "portal_panel",
]
