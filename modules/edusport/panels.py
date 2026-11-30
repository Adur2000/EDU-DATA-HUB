"""In-workspace panels.

Every EduSport sidebar destination is a panel rendered inside the workspace
shell — no navigation into the old Sports & Clubs pages. Each builder returns a
plain dict; ``edusport/panels/generic.html`` renders it, so a new panel is data,
not markup.

Scoping goes through :func:`scoped`, which filters by the tenant organisation and
(where the tenant is school-linked) the school. Nothing here trusts an id from
the query string without re-checking it against that scope.
"""
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.urls import reverse
from django.utils import timezone

from modules.sports.matchday import (
    POSITION_LABELS,
    rules_for,
    season_stats,
    squad_for_match,
    team_record,
)
from modules.sports.models import (
    Certificate,
    Club,
    ClubMember,
    CoCurricularEvent,
    EquipmentItem,
    Facility,
    Match,
    MatchSquad,
    ScoutReport,
    SportTeam,
    TeamMember,
    Tournament,
)

BUILDERS = {}


def add_action(request, label):
    """Header \"create\" button, only for roles that may actually write."""
    from .permissions import may_write

    if may_write(getattr(request, "edusport_membership", None),
                 getattr(getattr(request, "user", None), "is_superuser", False)):
        return ({"label": label, "url": "#es-add", "tone": "primary"},)
    return ()


def panel_url(key, **params):
    url = f"{reverse('edusport:workspace')}?panel={key}"
    for name, value in params.items():
        if value not in (None, ""):
            url += f"&{name}={value}"
    return url


def school_of(organisation):
    """The linked school (or None), cached on the instance for this request."""
    cached = getattr(organisation, "_es_school", None)
    if cached is not None:
        return cached
    school = organisation.school
    if school is not None:
        organisation._es_school = school
    return school


def scoped(model, organisation):
    """Engine rows this tenant may see, as one queryset."""
    condition = Q(organisation=organisation)
    school = school_of(organisation)
    if school is not None:
        condition |= Q(school_id=school.pk)
    return model.objects.filter(condition)


def register(key, label, icon, kicker=""):
    def decorator(builder):
        BUILDERS[key] = {"key": key, "label": label, "icon": icon,
                         "kicker": kicker, "build": builder}
        return builder
    return decorator


def _kpi(label, value, tone=""):
    return {"label": label, "value": value, "tone": tone}


def _row(title, meta="", value="", badge="", tone="", url="", avatar=""):
    return {"title": title, "meta": meta, "value": value, "badge": badge,
            "tone": tone, "url": url, "avatar": avatar}


def _initials(name):
    parts = [part for part in (name or "").split() if part]
    return "".join(part[0] for part in parts[:2]).upper() or "?"


def base(request, organisation, entitlements, *, key, label, icon, kicker,
         title, subtitle="", kpis=(), sections=(), actions=(), template=None,
         badges=(), extra=None, **more):
    panel = {
        "key": key, "label": label, "icon": icon, "kicker": kicker,
        "title": title, "subtitle": subtitle, "kpis": list(kpis),
        "sections": list(sections), "actions": list(actions),
        "badges": list(badges),
        "template": template or "edusport/panels/generic.html",
    }
    if extra:
        panel.update(extra)
    panel.update(more)
    return panel


# =========================================================
# HOME / SPORT
# =========================================================
@register("teams", "Teams", "👥", "Sport")
def teams_panel(request, organisation, entitlements):
    teams = (
        scoped(SportTeam, organisation)
        .annotate(
            athlete_count=Count("members", filter=Q(members__status="active"), distinct=True),
            fixture_count=Count("matches", distinct=True),
        )
        .order_by("sport", "name")
    )
    rows = [
        _row(
            team.name,
            f"{team.get_sport_display()} · {team.get_age_group_display()} · "
            f"{team.athlete_count} athletes · {team.fixture_count} fixtures",
            value=team.season,
            badge="Active" if team.is_active else "Inactive",
            tone="green" if team.is_active else "",
            url=panel_url("team", team=team.pk),
            avatar=_initials(team.name),
        )
        for team in teams
    ]
    upcoming = scoped(Match, organisation).filter(
        date__gte=timezone.localdate(), status__in=("scheduled", "live"),
    ).count()
    return base(
        request, organisation, entitlements,
        key="teams", label="Teams", icon="👥", kicker="Sport",
        title="Squads & teams",
        subtitle="Every team in this organisation, with its roster and fixtures.",
        kpis=(
            _kpi("Teams", len(rows)),
            _kpi("Registered athletes",
                 TeamMember.objects.filter(team__in=scoped(SportTeam, organisation),
                                           status="active").count()),
            _kpi("Upcoming fixtures", upcoming, "blue"),
        ),
        sections=({"title": "All teams",
                   "hint": "Open a team for its squad, fixtures and Matchday Centre.",
                   "rows": rows,
                   "empty": "No teams yet. Add your first squad below."},),
        actions=add_action(request, "+ Add team"),
        template="edusport/panels/teams.html",
    )


@register("athletes", "Athletes", "🎓", "Sport")
def athletes_panel(request, organisation, entitlements):
    team_id = request.GET.get("team") or ""
    search = (request.GET.get("q") or "").strip()
    position = (request.GET.get("position") or "").strip()

    members = (
        TeamMember.objects
        .filter(team__in=scoped(SportTeam, organisation))
        .select_related("student", "team")
        .order_by("team__name", "jersey_number")
    )
    if team_id.isdigit():
        members = members.filter(team_id=int(team_id))
    if search:
        members = members.filter(
            Q(student__name__icontains=search) | Q(student__student_id__icontains=search))
    if position:
        members = members.filter(position=position)

    roster_count = TeamMember.objects.filter(team__in=scoped(SportTeam, organisation)).count()
    roster_active = TeamMember.objects.filter(
        team__in=scoped(SportTeam, organisation), status="active").count()
    rows = [
        _row(
            member.student.name,
            f"{member.team.name} · {POSITION_LABELS.get(member.position, member.position)}"
            + (f" · #{member.jersey_number}" if member.jersey_number else ""),
            value=f"{member.student.student_id}",
            badge="Inactive" if member.status != "active" else "",
            tone="warn" if member.status != "active" else "",
            url=panel_url("player", member=member.pk),
            avatar=_initials(member.student.name),
        )
        for member in members[:200]
    ]
    teams = scoped(SportTeam, organisation).order_by("sport", "name")
    return base(
        request, organisation, entitlements,
        key="athletes", label="Athletes", icon="🎓", kicker="Sport",
        title="Athletes",
        subtitle="Register a learner or club member, then pick them in a matchday squad.",
        kpis=(
            _kpi("Registered", roster_count),
            _kpi("Active", roster_active, "green"),
            _kpi("Teams", teams.count()),
        ),
        sections=({"title": "Roster",
                   "hint": f"{len(rows)} showing",
                   "rows": rows,
                   "empty": "No athletes match this filter yet."},),
        actions=add_action(request, "+ Register athlete"),
        template="edusport/panels/athletes.html",
        badges=(),
    ) | {"teams": list(teams), "filters": {"q": search, "position": position,
                                          "team": team_id}}


@register("clubs", "Clubs & societies", "🏛️", "Sport")
def clubs_panel(request, organisation, entitlements):
    clubs = (
        scoped(Club, organisation)
        .annotate(active_members=Count("members", filter=Q(members__status="active"),
                                       distinct=True))
        .order_by("name")
    )
    rows = [
        _row(club.name,
             f"{club.get_club_type_display()}"
             + (f" · {club.category}" if club.category else "")
             + f" · {club.active_members} members",
             value=club.meeting_day or "",
             badge="Active" if club.is_active else "Inactive",
             tone="green" if club.is_active else "",
             avatar=_initials(club.name))
        for club in clubs
    ]
    return base(
        request, organisation, entitlements,
        key="clubs", label="Clubs & societies", icon="🏛️", kicker="Sport",
        title="Clubs & societies",
        subtitle="Registers, patrons and meeting days for every club.",
        kpis=(_kpi("Clubs", len(rows)),
              _kpi("Members", ClubMember.objects.filter(
                  club__in=scoped(Club, organisation), status="active").count())),
        sections=({"title": "All clubs", "rows": rows,
                   "empty": "No clubs yet."},),
        actions=add_action(request, "+ Create club"),
        template="edusport/panels/clubs.html",
    )


# =========================================================
# TEAM PROFILE
# =========================================================
@register("team", "Team profile", "🛡️", "Sport")
def team_panel(request, organisation, entitlements):
    team = None
    team_id = request.GET.get("team") or ""
    if team_id.isdigit():
        team = scoped(SportTeam, organisation).filter(pk=int(team_id)).first()
    if team is None:
        return teams_panel(request, organisation, entitlements)

    tab = request.GET.get("tab") or "overview"
    if tab not in ("overview", "squad", "fixtures", "results", "statistics", "matchday"):
        tab = "overview"

    roster = team.members.select_related("student").order_by("jersey_number", "student__name")
    stats = season_stats(team)
    record = team_record(team)
    fixtures = (
        Match.objects.filter(team=team, date__gte=timezone.localdate())
        .order_by("date", "time")[:10]
    )
    results = (
        Match.objects.filter(team=team, status="completed")
        .order_by("-date", "-time")[:10]
    )
    planned = {
        squad.match_id: squad
        for squad in MatchSquad.objects.filter(match__team=team).select_related("match")
    }

    for fixture in fixtures:
        fixture.squad_plan = planned.get(fixture.pk)
        fixture.plan_url = reverse("edusport:matchday", args=[fixture.pk])

    context = base(
        request, organisation, entitlements,
        key="team", label="Team", icon="🛡️", kicker="Team profile",
        title=team.name,
        subtitle=f"{team.get_sport_display()} · {team.get_age_group_display()} · "
                 f"Season {team.season}",
        kpis=(
            _kpi("Played", record["played"]),
            _kpi("Won", record["wins"], "green"),
            _kpi("Drawn", record["draws"]),
            _kpi("Lost", record["losses"]),
            _kpi("Goals for", record["goals_for"], "blue"),
            _kpi("Goals against", record["goals_against"]),
        ),
        badges=(team.get_sport_display(), team.get_age_group_display(),
                f"Season {team.season}"),
        template="edusport/panels/team.html",
    )
    context.update({
        "team": team,
        "tab": tab,
        "tab_links": [(name, label, panel_url("team", team=team.pk, tab=name))
                      for name, label in (
                          ("overview", "Overview"), ("squad", "Squad"),
                          ("fixtures", "Fixtures"), ("results", "Results"),
                          ("statistics", "Statistics"), ("matchday", "Matchday"),
                      )],
        "roster": [
            {
                "member": member,
                "stats": stats.get(member.pk, {}),
                "url": panel_url("player", member=member.pk),
            }
            for member in roster
        ],
        "fixtures": fixtures,
        "results": results,
        "planned": planned,
        "record": record,
        "season": stats,
        "captain": next((m for m in roster if m.is_captain), None),

    })
    return context


@register("player", "Player profile", "🧑‍🦱", "Sport")
def player_panel(request, organisation, entitlements):
    from modules.sports.matchday import player_history

    member = None
    member_id = request.GET.get("member") or ""
    if member_id.isdigit():
        member = (
            TeamMember.objects
            .filter(team__in=scoped(SportTeam, organisation))
            .select_related("student", "team")
            .filter(pk=int(member_id))
            .first()
        )
    if member is None:
        return athletes_panel(request, organisation, entitlements)

    stats = season_stats(member.team, member_ids=[member.pk]).get(member.pk, {})
    history = player_history(member)
    certificates = scoped(Certificate, organisation).filter(student=member.student)[:5]
    context = base(
        request, organisation, entitlements,
        key="player", label="Player", icon="🧑‍🦱", kicker="Player profile",
        title=member.student.name,
        subtitle=f"#{member.jersey_number or '–'} · "
                 f"{POSITION_LABELS.get(member.position, member.position)} · {member.team.name}",
        kpis=(
            _kpi("Appearances", stats.get("appearances", 0)),
            _kpi("Starts", stats.get("starts", 0)),
            _kpi("Minutes", stats.get("minutes", 0)),
            _kpi("Goals", stats.get("goals", 0), "green"),
            _kpi("Assists", stats.get("assists", 0), "green"),
            _kpi("Cards", f"{stats.get('yellow_cards', 0)} / {stats.get('red_cards', 0)}"),
        ),
        template="edusport/panels/player.html",
    )
    context.update({
        "member": member,
        "stats": stats,
        "history": history,
        "certificates": certificates,
        "avatar": _initials(member.student.name),
        "team_url": panel_url("team", team=member.team_id),
    })
    return context


# =========================================================
# COMPETITIONS
# =========================================================
@register("matchday", "Matchday Centre", "📋", "Competitions")
def matchday_panel(request, organisation, entitlements):
    today = timezone.localdate()
    matches = list(
        scoped(Match, organisation)
        .filter(date__gte=today, status__in=("scheduled", "live"))
        .select_related("team", "tournament")
        .order_by("date", "time")[:20]
    )
    squads = {
        squad.match_id: squad
        for squad in MatchSquad.objects.filter(match__in=matches).prefetch_related("players")
    }
    rows = []
    for match in matches:
        squad = squads.get(match.pk)
        planned = len(squad.players.all()) if squad else 0
        rows.append(_row(
            f"{match.team.name} vs {match.opponent}",
            f"{match.date.strftime('%a %d %b')}"
            + (f" · {match.time.strftime('%H:%M')}" if match.time else "")
            + (f" · {match.venue}" if match.venue else "")
            + (f" · {match.tournament.name}" if match.tournament_id else ""),
            value=f"{planned} named" if planned else "Not planned",
            badge=squad.get_status_display() if squad else "No squad",
            tone={"locked": "green", "confirmed": "green",
                  "review": "blue"}.get(squad.status if squad else "", "warn"),
            url=reverse("edusport:matchday", args=[match.pk]),
        ))
    return base(
        request, organisation, entitlements,
        key="matchday", label="Matchday Centre", icon="📋", kicker="Competitions",
        title="Matchday Centre",
        subtitle="Plan a squad, pick the starting eleven, then publish the official line-up.",
        kpis=(_kpi("Upcoming fixtures", len(rows), "blue"),
              _kpi("Squads planned", len(squads), "green"),
              _kpi("Published", sum(1 for s in squads.values() if s.status == "locked"))),
        sections=(({"title": "Upcoming fixtures",
                     "hint": "Open a fixture to plan its squad.",
                     "rows": rows,
                     "empty": "No upcoming fixtures. Add one below."}),),
        actions=add_action(request, "+ Add fixture"),
        template="edusport/panels/matchday.html",
    ) | {"teams": list(scoped(SportTeam, organisation).order_by("name"))}


@register("tournaments", "Competitions", "🏆", "Competitions")
def tournaments_panel(request, organisation, entitlements):
    from modules.sports.competition import summary
    from modules.sports.registry import FORMATS, catalogue

    tournaments = list(
        scoped(Tournament, organisation)
        .annotate(entry_count=Count("entries", distinct=True),
                  tie_count=Count("tournament_matches", distinct=True))
        .order_by("-created_at")
    )
    cards = []
    for item in tournaments:
        info = summary(item)
        cards.append({
            "tournament": item,
            "played": info["played"],
            "fixtures": info["fixtures"] + info["knockout_ties"],
            "pending": info["pending"],
            "entries": info["entries"],
            "progress": int(info["played"] / (info["fixtures"] + info["knockout_ties"]) * 100)
            if (info["fixtures"] + info["knockout_ties"]) else 0,
            "url": panel_url("competition", competition=item.pk),
        })
    total_ties = sum(card["fixtures"] for card in cards)
    played = sum(card["played"] for card in cards)
    panel = base(
        request, organisation, entitlements,
        key="tournaments", label="Competitions", icon="🏆", kicker="Competitions",
        title="Competition centre",
        subtitle="Leagues, groups and knockout brackets — drawn, scheduled and approved here.",
        kpis=(_kpi("Competitions", len(cards)),
              _kpi("Fixtures", total_ties),
              _kpi("Results approved", played, "green"),
              _kpi("Awaiting approval", sum(card["pending"] for card in cards),
                   "warn" if any(card["pending"] for card in cards) else "")),
        sections=({"title": "All competitions", "rows": [],
                   "empty": "No competitions yet — create one below."},),
        actions=add_action(request, "+ Create competition"),
        template="edusport/panels/competitions.html",
    )
    panel.update({
        "cards": cards,
        "sports": catalogue(),
        "formats": FORMATS,
        "first_school_linked": organisation.is_school_linked,
    })
    return panel


@register("competition", "Competition", "🏆", "Competitions")
def competition_panel(request, organisation, entitlements):
    """One competition: standings, groups, bracket, fixtures and approval."""
    from modules.sports.competition import (
        bracket_rounds, fixtures, group_tables, standings, summary,
    )
    from modules.sports.registry import GROUP_FORMATS, rules_for
    from modules.sports.services import tournament_entries

    raw_id = request.GET.get("competition") or ""
    tournament = (scoped(Tournament, organisation).filter(pk=int(raw_id)).first()
                  if raw_id.isdigit() else None)
    if tournament is None:
        return _missing_competition(request, organisation, entitlements)

    from modules.sports.access import is_platform_staff

    from .permissions import may_write

    entries = list(tournament_entries(tournament))
    can_write = may_write(
        getattr(request, "edusport_membership", None),
        is_platform_staff(request.user)
        or getattr(request, "_edusport_school_member", False),
    )
    tables = group_tables(tournament) if tournament.format in GROUP_FORMATS else []
    league_table = []
    if tournament.format not in GROUP_FORMATS and tournament.format != "knockout":
        league_table = standings(tournament)
    panel = base(
        request, organisation, entitlements,
        key="competition", label=tournament.name, icon="🏆", kicker="Competition",
        title=tournament.name,
        subtitle=f"{tournament.get_sport_display()} · {tournament.get_format_display()}"
                 f"{f' · {tournament.season}' if tournament.season else ''}",
        actions=(), template="edusport/panels/competition.html",
    )
    panel.update({
        "competition": tournament,
        "summary": summary(tournament),
        "entries": entries,
        "tables": tables,
        "league_table": league_table,
        "bracket": bracket_rounds(tournament),
        "fixtures": list(fixtures(tournament)),
        "rules": rules_for(tournament.sport),
        "can_manage": can_write,
        "teams": list(scoped(SportTeam, organisation).order_by("name")),
        "qualify_per_group": tournament.qualify_per_group,
        "group_formats": GROUP_FORMATS,
        "all_competitions_url": panel_url("tournaments"),
    })
    return panel


def _missing_competition(request, organisation, entitlements):
    panel = base(
        request, organisation, entitlements,
        key="tournaments", label="Competitions", icon="🏆", kicker="Competitions",
        title="Competition not found",
        subtitle="That competition does not belong to this workspace.",
        template="edusport/panels/competitions.html",
    )
    panel.update({"cards": [], "sports": [], "formats": []})
    return panel


@register("fixtures", "Fixtures & results", "📅", "Competitions")
def fixtures_panel(request, organisation, entitlements):
    matches = scoped(Match, organisation).select_related("team", "tournament")
    today = timezone.localdate()
    upcoming = list(matches.filter(date__gte=today, status__in=("scheduled", "live"))
                    .order_by("date", "time")[:25])
    recent = list(matches.filter(status="completed").order_by("-date", "-time")[:15])

    def match_row(match):
        when = match.date.strftime("%d %b")
        if match.time:
            when += f" · {match.time.strftime('%H:%M')}"
        score = ""
        if match.status == "completed":
            score = f"{match.home_score}–{match.away_score}"
        return _row(
            f"{match.team.name} vs {match.opponent}",
            f"{when}" + (f" · {match.venue}" if match.venue else "")
            + (f" · {match.tournament.name}" if match.tournament_id else ""),
            value=score or match.get_status_display(),
            badge=match.get_match_type_display(),
            tone="green" if match.status == "completed" else "blue",
            url=panel_url("team", team=match.team_id, tab="matchday"),
        )

    teams = scoped(SportTeam, organisation).order_by("name")
    return base(
        request, organisation, entitlements,
        key="fixtures", label="Fixtures", icon="📅", kicker="Competitions",
        title="Fixtures & results",
        subtitle="Every match on the calendar, and the matchday squads behind them.",
        kpis=(_kpi("Upcoming", len(upcoming), "blue"),
              _kpi("Played", len(recent)),
              _kpi("Teams", teams.count())),
        sections=(
            {"title": "Upcoming", "rows": [_row_ for _row_ in map(match_row, upcoming)],
             "empty": "No fixtures scheduled."},
            {"title": "Recent results", "rows": list(map(match_row, recent)),
             "empty": "No results recorded yet."},
        ),
        actions=add_action(request, "+ Add fixture"),
        template="edusport/panels/fixtures.html",
    ) | {"teams": list(teams),
         "pending": list(
             matches.filter(status="scheduled")
             .select_related("team").order_by("date", "time")[:30]
         )}


@register("calendar", "Calendar", "🗓️", "Competitions")
def calendar_panel(request, organisation, entitlements):
    events = (
        scoped(CoCurricularEvent, organisation)
        .order_by("-start_date", "title")[:40]
    )
    rows = [
        _row(event.title,
             f"{event.start_date.strftime('%d %b %Y')}"
             + (f" · {event.venue}" if event.venue else ""),
             value=event.get_category_display(),
             badge="Today" if event.start_date == timezone.localdate() else "",
             tone="blue" if event.start_date >= timezone.localdate() else "")
        for event in events
    ]
    return base(
        request, organisation, entitlements,
        key="calendar", label="Calendar", icon="🗓️", kicker="Competitions",
        title="Sports calendar",
        subtitle="Competitions, events and key dates for this organisation.",
        kpis=(_kpi("Events", len(rows)),
              _kpi("This month",
                   sum(1 for e in events
                       if e.start_date.month == timezone.localdate().month
                       and e.start_date.year == timezone.localdate().year), "blue")),
        sections=({"title": "Events", "rows": rows, "empty": "No events on the calendar."},),
        actions=add_action(request, "+ Add event"),
        template="edusport/panels/calendar.html",
    )


# =========================================================
# OPERATIONS
# =========================================================
@register("schedule", "Schedule", "📋", "Operations")
def schedule_panel(request, organisation, entitlements):
    today = timezone.localdate()
    matches = (scoped(Match, organisation)
               .filter(date__gte=today, status__in=("scheduled", "live"))
               .select_related("team").order_by("date", "time")[:20])
    events = (scoped(CoCurricularEvent, organisation)
              .filter(start_date__gte=today).order_by("start_date")[:15])

    def match_row(match):
        return _row(f"{match.team.name} vs {match.opponent}",
                    f"{match.date.strftime('%a %d %b')}"
                    + (f" · {match.time.strftime('%H:%M')}" if match.time else "")
                    + (f" · {match.venue}" if match.venue else ""),
                    value=match.get_status_display(),
                    url=panel_url("team", team=match.team_id, tab="matchday"))

    return base(
        request, organisation, entitlements,
        key="schedule", label="Schedule", icon="📋", kicker="Operations",
        title="This week's schedule",
        subtitle="Fixtures and events in date order, so the week is visible at a glance.",
        kpis=(_kpi("Fixtures ahead", len(matches), "blue"),
              _kpi("Events ahead", len(events))),
        sections=(
            {"title": "Fixtures", "rows": [match_row(m) for m in matches],
             "empty": "Nothing scheduled."},
            {"title": "Events", "rows": [
                _row(event.title, event.start_date.strftime("%a %d %b")
                     + (f" · {event.venue}" if event.venue else ""),
                     value=event.get_category_display())
                for event in events], "empty": "No upcoming events."},
        ),
    )


@register("facilities", "Facilities", "🏟️", "Operations")
def facilities_panel(request, organisation, entitlements):
    facilities = scoped(Facility, organisation).order_by("name")[:40]
    rows = [
        _row(item.name,
             item.get_facility_type_display()
             + (f" · {item.notes[:80]}" if item.notes else ""),
             value=f"Capacity {item.capacity or '–'}",
             badge=item.get_status_display(),
             tone="green" if item.status == "available" else "warn")
        for item in facilities
    ]
    return base(
        request, organisation, entitlements,
        key="facilities", label="Facilities", icon="🏟️", kicker="Operations",
        title="Facilities & venues",
        subtitle="Pitches, courts and halls, with what is bookable this week.",
        kpis=(_kpi("Facilities", len(rows)),),
        sections=({"title": "Venues", "rows": rows, "empty": "No facilities registered."},),
        actions=add_action(request, "+ Add facility"),
        template="edusport/panels/facilities.html",
    )


@register("equipment", "Equipment", "🎽", "Operations")
def equipment_panel(request, organisation, entitlements):
    items = scoped(EquipmentItem, organisation).order_by("category", "name")[:60]
    rows = [
        _row(item.name,
             f"{item.get_category_display()} · condition {item.get_condition_display()}",
             value=f"{item.quantity} in store",
             tone="warn" if item.condition == "poor" else "")
        for item in items
    ]
    return base(
        request, organisation, entitlements,
        key="equipment", label="Equipment", icon="🎽", kicker="Operations",
        title="Kit & equipment",
        subtitle="What is in store, issued to squads, and due back.",
        kpis=(_kpi("Items", scoped(EquipmentItem, organisation).count()),
              _kpi("In store", scoped(EquipmentItem, organisation).aggregate(
                  total=Sum("quantity"))["total"] or 0, "green")),
        sections=({"title": "Inventory", "rows": rows, "empty": "No kit registered yet."},),
        actions=add_action(request, "+ Add item"),
        template="edusport/panels/equipment.html",
    )


# =========================================================
# PERFORMANCE
# =========================================================
@register("scouting", "Talent & scouting", "🔭", "Performance")
def scouting_panel(request, organisation, entitlements):
    school = school_of(organisation)
    reports = (
        ScoutReport.objects.filter(school_id=school.pk)
        .select_related("student").order_by("-created_at")[:30]
        if school is not None else ScoutReport.objects.none()
    )
    rows = [
        _row(report.student.name,
             (report.strengths or report.skills or "Scouting report")[:110],
             value=report.created_at.strftime("%d %b"),
             badge=report.get_potential_display())
        for report in reports
    ]
    return base(
        request, organisation, entitlements,
        key="scouting", label="Scouting", icon="🔭", kicker="Performance",
        title="Talent & scouting",
        subtitle="Trial notes and the talent pipeline across squads.",
        kpis=(_kpi("Reports", len(rows)),),
        sections=({"title": "Scouting reports", "rows": rows,
                   "empty": "No scouting reports yet."},),
    )


@register("reports", "Reports", "📊", "Performance")
def reports_panel(request, organisation, entitlements):
    teams = scoped(SportTeam, organisation)
    rows = []
    for team in teams[:20]:
        record = team_record(team)
        rows.append(_row(
            team.name,
            f"{record['played']} played · {record['wins']} won · {record['draws']} drawn · "
            f"{record['losses']} lost",
            value=f"{record['goals_for']}–{record['goals_against']}",
            url=panel_url("team", team=team.pk, tab="statistics"),
        ))
    return base(
        request, organisation, entitlements,
        key="reports", label="Reports", icon="📊", kicker="Performance",
        title="Performance reports",
        subtitle="Season records calculated from recorded results — no duplicated statistics.",
        kpis=(_kpi("Teams", teams.count()),
              _kpi("Matches logged",
                   scoped(Match, organisation).filter(status="completed").count(), "blue")),
        sections=({"title": "Season summary", "rows": rows,
                   "empty": "Record a result to start building reports."},),
    )


@register("certificates", "Certification Centre", "🏅", "Performance")
def certificates_panel(request, organisation, entitlements):
    """Full certification desk: issue, edit, preview, verify, revoke, trace."""
    from results.models import Student

    from .permissions import may_write

    school = school_of(organisation)
    all_certificates = scoped(Certificate, organisation).select_related(
        "student", "issued_by", "revoked_by",
    )
    query = (request.GET.get("q") or "").strip()
    category = (request.GET.get("category") or "").strip()
    cert_type = (request.GET.get("type") or "").strip()
    status = (request.GET.get("status") or "").strip()

    certificates = all_certificates.order_by("-date", "-id")
    if query:
        certificates = certificates.filter(
            Q(student__name__icontains=query)
            | Q(title__icontains=query)
            | Q(serial__icontains=query)
            | Q(detail__icontains=query)
        )
    if category in dict(Certificate.CATEGORY_CHOICES):
        certificates = certificates.filter(category=category)
    if cert_type in dict(Certificate.CERT_TYPE_CHOICES):
        certificates = certificates.filter(certificate_type=cert_type)
    if status == "active":
        certificates = certificates.filter(revoked_at__isnull=True)
    elif status == "revoked":
        certificates = certificates.filter(revoked_at__isnull=False)
    else:
        status = ""

    page_obj = Paginator(certificates, 20).get_page(request.GET.get("page"))
    active = all_certificates.filter(revoked_at__isnull=True)
    students = (Student.objects.filter(school=school).order_by("name")
                if school is not None else Student.objects.none())

    activities = []
    if school is not None:
        for team in scoped(SportTeam, organisation).order_by("name")[:80]:
            activities.append({"label": f"Team · {team.name}",
                               "value": team.name, "category": "sports"})
        for tournament in scoped(Tournament, organisation).order_by("name")[:50]:
            activities.append({"label": f"Tournament · {tournament.name}",
                               "value": tournament.name, "category": "sports"})
        for event in scoped(CoCurricularEvent, organisation).order_by("-start_date")[:50]:
            activities.append({"label": f"Event · {event.title}",
                               "value": event.title, "category": "sports"})
        for club in scoped(Club, organisation).order_by("name")[:50]:
            activities.append({"label": f"Club · {club.name}",
                               "value": club.name, "category": "clubs"})

    from modules.sports.access import is_platform_staff

    can_write = may_write(
        getattr(request, "edusport_membership", None),
        is_platform_staff(request.user)
        or getattr(request, "_edusport_school_member", False),
    )
    recent_trail = organisation.audit_logs.filter(
        action__startswith="certificate.",
    ).select_related("actor")[:8]

    # A real sample rendered by the same design engine as issued certificates,
    # but inside the EduSport shell. The panel never sends people to the old
    # Sports & Clubs preview page.
    from types import SimpleNamespace

    from modules.sports.views import certificate_design_context

    sample_student = students.first()
    preview_template = request.GET.get("preview_template", "institutional")
    if preview_template not in dict(Certificate.TEMPLATE_CHOICES):
        preview_template = "institutional"
    preview_type = request.GET.get("preview_type", "participation")
    if preview_type not in dict(Certificate.CERT_TYPE_CHOICES):
        preview_type = "participation"
    preview_category = request.GET.get("preview_category", "sports")
    if preview_category not in dict(Certificate.CATEGORY_CHOICES):
        preview_category = "sports"
    sample_certificate = SimpleNamespace(
        serial="EDH-SPT-2026-000000",
        title=request.GET.get("preview_title") or "Inter-House Athletics 2026",
        detail="Champion · 4x100m relay",
        citation="",
        signatory="",
        template=preview_template,
        date=timezone.localdate(),
        category=preview_category,
        certificate_type=preview_type,
        heading_top="SPORTS" if preview_category != "clubs" else "CLUBS & SOCIETIES",
        heading_main=Certificate.HEADING_WORDS.get(preview_type, "ACHIEVEMENT"),
        is_participation=preview_type == "participation",
        student=SimpleNamespace(name=sample_student.name if sample_student else "Amina Wanjiku"),
        school=school,
        issued_by=request.user,
    )
    preview_context = certificate_design_context(sample_certificate, request)

    panel = base(
        request, organisation, entitlements,
        key="certificates", label="Certification Centre", icon="🏅", kicker="Performance",
        title="Certification Centre",
        subtitle="Issue, edit, preview, verify, revoke and trace every certificate from one desk.",
        kpis=(_kpi("Issued", active.count()),
              _kpi("This year", active.filter(
                  date__year=timezone.localdate().year).count(), "green"),
              _kpi("Learners", active.values("student_id").distinct().count(), "blue"),
              _kpi("Revoked", all_certificates.filter(revoked_at__isnull=False).count(),
                   "red")),
        template="edusport/panels/certificates.html",
    )
    panel.update({
        "certificate_page": page_obj,
        "certificate_total": certificates.count(),
        "students": students,
        "activities": activities,
        "cert_type_choices": Certificate.CERT_TYPE_CHOICES,
        "template_choices": Certificate.TEMPLATE_CHOICES,
        "category_choices": Certificate.CATEGORY_CHOICES,
        "query": query,
        "selected_category": category,
        "selected_type": cert_type,
        "selected_status": status,
        "can_write": can_write,
        "has_school": school is not None,
        "today": timezone.localdate(),
        "certificate_trail": recent_trail,
        "preview": preview_context,
        "sample_url": reverse("module_sports:certificate_sample"),
        "verify_url_template": reverse(
            "module_sports:verify_certificate", args=["__SERIAL__"],
        ),
    })
    return panel


# =========================================================
# COMMUNITY & ORGANISATION
# =========================================================
@register("parent", "Parent & athlete access", "👨‍👩‍👧", "Community")
def parent_panel(request, organisation, entitlements):
    teams = scoped(SportTeam, organisation).order_by("name")[:12]
    rows = [
        _row(team.name,
             f"Share fixtures, kit lists and consent with guardians",
             value=f"{team.members.count()} athletes",
             url=panel_url("team", team=team.pk))
        for team in teams
    ]
    return base(
        request, organisation, entitlements,
        key="parent", label="Parent & athlete access", icon="👨‍👩‍👧", kicker="Community",
        title="Parent & athlete access",
        subtitle="What guardians and athletes can see — fixtures, consent and progress. "
                 "Private medical detail is never exposed here.",
        kpis=(_kpi("Teams shared", len(rows)),),
        sections=({"title": "By team", "rows": rows,
                   "empty": "Add a team to share its fixtures with guardians."},),
    )


@register("members", "Members & roles", "🧑‍🤝‍🧑", "Organisation")
def members_panel(request, organisation, entitlements):
    memberships = organisation.memberships.select_related("user").filter(status="active")
    rows = [
        _row(item.user.get_full_name() or item.user.username,
             f"{item.get_role_display()}"
             + (f" · {item.user.email}" if item.user.email else ""),
             value="Active",
             badge="Admin" if item.role == "org_admin" else "",
             tone="blue" if item.role == "org_admin" else "",
             avatar=_initials(item.user.get_full_name() or item.user.username))
        for item in memberships[:60]
    ]
    return base(
        request, organisation, entitlements,
        key="members", label="Members & roles", icon="🧑‍🤝‍🧑", kicker="Organisation",
        title="Members & roles",
        subtitle="Who can plan squads, manage competitions and administer this organisation.",
        kpis=(_kpi("Members", len(rows)),
              _kpi("Administrators",
                   sum(1 for m in memberships if m.role == "org_admin"), "blue")),
        sections=({"title": "People", "rows": rows, "empty": "No members yet."},),
        template="edusport/panels/members.html",
    ) | {"memberships": memberships}


@register("org_profile", "Organisation profile", "🏟️", "Organisation")
def org_profile_panel(request, organisation, entitlements):
    branding = getattr(organisation, "branding", None)
    rows = [
        _row("Organisation", organisation.name, value=organisation.get_org_type_display()),
        _row("Contact", branding.contact_email if branding and branding.contact_email else "—",
             value=organisation.phone or ""),
        _row("School link",
             school_of(organisation).name if school_of(organisation) else "No school linked",
             value="Linked" if organisation.is_school_linked else "Standalone",
             tone="green" if organisation.is_school_linked else "warn"),
    ]
    return base(
        request, organisation, entitlements,
        key="org_profile", label="Organisation profile", icon="🏟️", kicker="Organisation",
        title=organisation.name,
        subtitle="Identity, branding and the school link this workspace runs on.",
        sections=({"title": "Profile", "rows": rows},),
        actions=({"label": "Edit branding", "url": reverse("edusport:settings") + "?section=branding",
                  "tone": "ghost"},),
    )


@register("settings", "Organisation settings", "⚙️", "Organisation")
def settings_panel(request, organisation, entitlements):
    summary = entitlements.summary()
    plan = summary["plan"]
    rows = [
        _row("Plan", plan.name if plan else "No plan",
             value=summary["subscription"].get_status_display()
             if summary["subscription"] else "Inactive",
             badge="Active" if summary["is_live"] else "Paused",
             tone="green" if summary["is_live"] else "warn"),
    ]
    return base(
        request, organisation, entitlements,
        key="settings", label="Organisation settings", icon="⚙️", kicker="Organisation",
        title="Organisation settings",
        subtitle="Branding, competition rules and workspace behaviour.",
        sections=({"title": "Current plan", "rows": rows},),
        actions=({"label": "Open full settings", "url": reverse("edusport:settings")},),
    )


@register("audit", "Audit trail", "🧾", "Organisation")
def audit_panel(request, organisation, entitlements):
    logs = organisation.audit_logs.select_related("actor")[:40]
    rows = [
        _row(log.action.replace(".", " · ").title() if log.action else "Change",
             f"{(log.actor.get_full_name() or log.actor.username) if log.actor else 'System'}"
             + (f" · {log.detail}" if getattr(log, "detail", None) else ""),
             value=log.created_at.strftime("%d %b · %H:%M"))
        for log in logs
    ]
    return base(
        request, organisation, entitlements,
        key="audit", label="Audit trail", icon="🧾", kicker="Organisation",
        title="Audit trail",
        subtitle="Squad, fixture and settings changes recorded against this organisation.",
        kpis=(_kpi("Entries", organisation.audit_logs.count()),),
        sections=({"title": "Recent activity", "rows": rows,
                   "empty": "No activity recorded yet."},),
    )


#: Panel -> entitlement key. A direct ``?panel=`` URL is gated exactly like the
#: sidebar item that links to it.
PANEL_FEATURES = {
    "registry": "athletes",
    "officials": "officials",
    "training": "athletes",
    "sports_finance": "finance",
    "transport": "matches",
    "live": "matches",
    "insights": "reports",
    "portal": "public_portal",
    "teams": "teams",
    "team": "teams",
    "clubs": "clubs",
    "athletes": "athletes",
    "matchday": "matches",
    "fixtures": "matches",
    "tournaments": "competitions",
    "competition": "competitions",
    "reports": "reports",
    "certificates": "certificates",
    "members": "members",
    "org_profile": "org_profile",
    "settings": "settings",
}

#: Panels that still need a school: they read learner/student records, which a
#: standalone club or federation does not have. Everything else is organisation
#: scoped and works for both kinds of tenant.
SCHOOL_PANELS = frozenset({
    "athletes", "player", "scouting", "parent", "certificates", "matchday",
})


def build_panel(key, request, organisation, entitlements):
    builder = BUILDERS.get(key)
    if builder is None:
        return None
    return builder["build"](request, organisation, entitlements)


def panel_meta(key):
    return BUILDERS.get(key)


#: Panels the sidebar may open, in sidebar order.
PANEL_KEYS = tuple(BUILDERS)


# Pro panels register themselves into the same BUILDERS mapping.
from . import panels_pro  # noqa: E402,F401  (import after BUILDERS exists)
