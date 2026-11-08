"""Matchday squad planning — formations, rules, statistics and publishing.

This module is a thin planning layer over the existing engine models:
``MatchSquad`` / ``MatchSquadPlayer`` hold the plan, and publishing writes into
the long-standing ``MatchLineup`` records so statistics and match sheets keep
working exactly as before.
"""
from dataclasses import dataclass

from django.db.models import Count, Q, Sum

from .models import Match, MatchEvent, MatchLineup, MatchSquad, TeamMember


#: Pitch coordinates are percentages: x across, y down (0 = opponent goal).
#: Each entry is (slot code, position, x, y).
FORMATION_LAYOUTS = {
    "4-3-3": (
        ("GK", "goalkeeper", 50, 91),
        ("LB", "defender", 14, 72), ("LCB", "defender", 38, 77),
        ("RCB", "defender", 62, 77), ("RB", "defender", 86, 72),
        ("LCM", "midfielder", 28, 50), ("CM", "midfielder", 50, 55),
        ("RCM", "midfielder", 72, 50),
        ("LW", "forward", 18, 22), ("ST", "forward", 50, 15),
        ("RW", "forward", 82, 22),
    ),
    "4-4-2": (
        ("GK", "goalkeeper", 50, 91),
        ("LB", "defender", 14, 72), ("LCB", "defender", 38, 77),
        ("RCB", "defender", 62, 77), ("RB", "defender", 86, 72),
        ("LM", "midfielder", 14, 50), ("LCM", "midfielder", 38, 54),
        ("RCM", "midfielder", 62, 54), ("RM", "midfielder", 86, 50),
        ("LS", "forward", 38, 20), ("RS", "forward", 62, 20),
    ),
    "4-2-3-1": (
        ("GK", "goalkeeper", 50, 91),
        ("LB", "defender", 14, 72), ("LCB", "defender", 38, 77),
        ("RCB", "defender", 62, 77), ("RB", "defender", 86, 72),
        ("LDM", "midfielder", 36, 60), ("RDM", "midfielder", 64, 60),
        ("LAM", "midfielder", 20, 36), ("CAM", "midfielder", 50, 38),
        ("RAM", "midfielder", 80, 36),
        ("ST", "forward", 50, 15),
    ),
    "3-5-2": (
        ("GK", "goalkeeper", 50, 91),
        ("LCB", "defender", 26, 77), ("CB", "defender", 50, 79),
        ("RCB", "defender", 74, 77),
        ("LWB", "midfielder", 10, 52), ("LCM", "midfielder", 34, 55),
        ("CM", "midfielder", 50, 46), ("RCM", "midfielder", 66, 55),
        ("RWB", "midfielder", 90, 52),
        ("LS", "forward", 38, 18), ("RS", "forward", 62, 18),
    ),
    "3-4-3": (
        ("GK", "goalkeeper", 50, 91),
        ("LCB", "defender", 26, 77), ("CB", "defender", 50, 79),
        ("RCB", "defender", 74, 77),
        ("LM", "midfielder", 12, 52), ("LCM", "midfielder", 38, 56),
        ("RCM", "midfielder", 62, 56), ("RM", "midfielder", 88, 52),
        ("LW", "forward", 20, 20), ("ST", "forward", 50, 14),
        ("RW", "forward", 80, 20),
    ),
    "custom": (
        ("GK", "goalkeeper", 50, 91),
        ("P1", "defender", 20, 74), ("P2", "defender", 45, 78),
        ("P3", "defender", 70, 74), ("P4", "defender", 88, 62),
        ("P5", "midfielder", 15, 48), ("P6", "midfielder", 40, 52),
        ("P7", "midfielder", 65, 48), ("P8", "midfielder", 86, 34),
        ("P9", "forward", 35, 18), ("P10", "forward", 62, 16),
    ),
}

POSITION_LABELS = {
    "goalkeeper": "Goalkeeper",
    "defender": "Defender",
    "midfielder": "Midfielder",
    "forward": "Forward",
    "captain": "Captain",
    "general": "Squad member",
}

POSITION_ORDER = {"goalkeeper": 0, "defender": 1, "midfielder": 2,
                  "forward": 3, "captain": 4, "general": 5}

#: The one place standard football defaults live. A competition overrides them
#: through the Tournament fields; nothing is hard-coded in a view or template.
DEFAULT_SQUAD_SIZE = 18
DEFAULT_SUBSTITUTES = 7
DEFAULT_SUBSTITUTIONS = 5


@dataclass(frozen=True)
class SquadRules:
    squad_size: int = DEFAULT_SQUAD_SIZE
    substitutes: int = DEFAULT_SUBSTITUTES
    substitutions: int = DEFAULT_SUBSTITUTIONS
    approval_required: bool = False
    source: str = "Standard football rules"

    @property
    def bench_size(self):
        return max(min(self.substitutes, self.squad_size - 11), 0)


def rules_for(match):
    """Competition rules first, standard football defaults otherwise."""
    tournament = match.tournament if match.tournament_id else None
    if tournament is None:
        return SquadRules()
    size = tournament.squad_size or DEFAULT_SQUAD_SIZE
    subs = tournament.substitutes_limit or DEFAULT_SUBSTITUTES
    return SquadRules(
        squad_size=size,
        substitutes=subs,
        substitutions=tournament.substitutions_allowed or DEFAULT_SUBSTITUTIONS,
        approval_required=bool(tournament.approval_required),
        source=f"{tournament.name} competition rules",
    )


def layout_for(formation):
    return FORMATION_LAYOUTS.get(formation or "4-3-3", FORMATION_LAYOUTS["4-3-3"])


def season_stats(team, member_ids=None):
    """Per-player aggregates for a team in two queries (never one per player)."""
    players = team.members.all() if member_ids is None else team.members.filter(pk__in=member_ids)

    lineups = (
        MatchLineup.objects.filter(member__in=players)
        .values("member_id")
        .annotate(
            appearances=Count("id"),
            starts=Count("id", filter=Q(is_starter=True)),
            minutes=Sum("minutes_played"),
        )
    )
    events = (
        MatchEvent.objects.filter(member__in=players)
        .values("member_id", "event_type")
        .annotate(total=Count("id"))
    )

    stats = {}
    for row in lineups:
        stats[row["member_id"]] = {
            "appearances": row["appearances"] or 0,
            "starts": row["starts"] or 0,
            "minutes": row["minutes"] or 0,
            "goals": 0, "assists": 0, "yellow_cards": 0, "red_cards": 0,
        }
    for row in events:
        bucket = stats.setdefault(row["member_id"], {
            "appearances": 0, "starts": 0, "minutes": 0,
            "goals": 0, "assists": 0, "yellow_cards": 0, "red_cards": 0,
        })
        key = {"yellow_card": "yellow_cards", "red_card": "red_cards"}.get(
            row["event_type"], row["event_type"],
        )
        if key in bucket:
            bucket[key] = row["total"]
    return stats


def warnings_for(squad, rules=None):
    """Everything a manager should be told before confirming a squad."""
    rules = rules or rules_for(squad.match)
    roster = list(squad.players.select_related("member"))
    starting = [p for p in roster if p.role == "xi"]
    bench = [p for p in roster if p.role == "sub"]
    items = []

    if len(starting) < 11:
        items.append({"level": "danger",
                      "text": f"Starting XI is incomplete — {len(starting)} of 11 selected."})
    if len(starting) > 11:
        items.append({"level": "danger",
                      "text": f"Starting XI has {len(starting)} players — only 11 may start."})
    if len(roster) > rules.squad_size:
        items.append({"level": "danger",
                      "text": f"Squad rule exceeded: {len(roster)} named, the limit is "
                              f"{rules.squad_size} ({rules.source})."})
    if len(bench) > rules.bench_size:
        items.append({"level": "warn",
                      "text": f"{len(bench)} substitutes named; this competition allows "
                              f"{rules.bench_size} on the bench."})
    if not squad.captain_id:
        items.append({"level": "warn", "text": "No captain selected yet."})
    for player in roster:
        if player.availability in ("injured", "suspended", "unavailable"):
            items.append({"level": "warn",
                          "text": f"{player.member.student.name} is "
                                  f"{player.get_availability_display().lower()} — pick a replacement "
                                  "before publishing."})
        elif player.availability == "pending":
            items.append({"level": "info",
                          "text": f"{player.member.student.name} is pending confirmation."})
    if squad.status == "confirmed" and items:
        items.insert(0, {"level": "warn",
                         "text": "Confirmed squad still has open issues — review before matchday."})
    return items


def blocking_issues(squad, rules=None):
    """Problems that must block publishing (server-side, never client-side)."""
    rules = rules or rules_for(squad.match)
    roster = list(squad.players.select_related("member"))
    starting = [p for p in roster if p.role == "xi"]
    issues = []
    if len(starting) != 11:
        issues.append("Select exactly 11 starters before publishing.")
    if len(roster) > rules.squad_size:
        issues.append(f"Name at most {rules.squad_size} players.")
    for player in roster:
        if player.availability in ("injured", "suspended", "unavailable"):
            issues.append(f"{player.member.student.name} is "
                          f"{player.get_availability_display().lower()}.")
    if squad.captain_id and squad.captain_id not in {p.member_id for p in roster}:
        issues.append("The captain must be in the named squad.")
    return issues


def publish_lineup(squad, user=None):
    """Copy the planned squad into the official match line-up.

    Existing lineup rows are updated in place, so statistics and match sheets
    keep referring to the same records. Rows for players no longer selected are
    kept (they may already carry minutes from a played match).
    """
    from django.utils import timezone

    match = squad.match
    for player in squad.players.select_related("member"):
        MatchLineup.objects.update_or_create(
            match=match, member=player.member,
            defaults={
                "is_starter": player.role == "xi",
                "shirt_number": player.member.jersey_number,
            },
        )
    squad.status = "locked"
    squad.published_at = timezone.now()
    squad.published_by = user if getattr(user, "pk", None) else None
    squad.save(update_fields=["status", "published_at", "published_by", "updated_at"])
    return squad


def squad_for_match(match, user=None):
    squad, _ = MatchSquad.objects.get_or_create(
        match=match, defaults={"created_by": user if getattr(user, "pk", None) else None},
    )
    return squad


def eligibility_reasons(member):
    """Non-sensitive reasons a player may not be selectable."""
    reasons = []
    if member.status != "active":
        reasons.append("Inactive in the squad roster")
    if not member.team.is_active:
        reasons.append("Team is marked inactive")
    return reasons


def player_history(member, limit=8):
    """Recent matches for one player, from the official line-up records."""
    rows = (
        MatchLineup.objects.filter(member=member)
        .select_related("match")
        .order_by("-match__date")[:limit]
    )
    events = (
        MatchEvent.objects.filter(member=member, match__in=[row.match for row in rows])
        .values("match_id", "event_type")
        .annotate(total=Count("id"))
    )
    by_match = {}
    for row in events:
        by_match.setdefault(row["match_id"], {})[row["event_type"]] = row["total"]

    history = []
    for row in rows:
        tally = by_match.get(row.match_id, {})
        history.append({
            "match": row.match,
            "started": row.is_starter,
            "minutes": row.minutes_played,
            "goals": tally.get("goal", 0) + tally.get("own_goal", 0),
            "assists": tally.get("assist", 0),
            "yellow": tally.get("yellow_card", 0),
            "red": tally.get("red_card", 0),
        })
    return history


def team_record(team):
    """Matches played / wins / draws / losses / goals in one query."""
    from django.db.models import F

    rows = Match.objects.filter(team=team, status="completed").aggregate(
        played=Count("id"),
        goals_for=Sum("home_score"),
        goals_against=Sum("away_score"),
        wins=Count("id", filter=Q(home_score__gt=F("away_score"))),
        draws=Count("id", filter=Q(home_score=F("away_score"))),
        losses=Count("id", filter=Q(home_score__lt=F("away_score"))),
    )
    return {
        "played": rows["played"] or 0,
        "wins": rows["wins"] or 0,
        "draws": rows["draws"] or 0,
        "losses": rows["losses"] or 0,
        "goals_for": rows["goals_for"] or 0,
        "goals_against": rows["goals_against"] or 0,
    }
