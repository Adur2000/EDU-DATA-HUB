"""Shared business logic for the sports & co-curricular module."""
import math

from results.models import Notification


def notify(request_user, school, message, recipient=None):
    try:
        Notification.objects.create(
            actor=request_user if request_user and request_user.is_authenticated else None,
            school=school,
            message=message,
        )
    except Exception:
        pass


def standings(teams):
    """Return a list of dicts sorted by points then goal difference, for league tables."""
    rows = []
    for team in teams:
        rows.append({
            "team": team,
            "played": team.played,
            "wins": team.wins,
            "draws": team.draws,
            "losses": team.losses,
            "points": team.points,
            "gf": team.goals_for,
            "ga": team.goals_against,
            "gd": team.goals_for - team.goals_against,
        })
    rows.sort(key=lambda r: (r["points"], r["gd"], r["gf"]), reverse=True)
    for i, row in enumerate(rows, 1):
        row["position"] = i
    return rows


def build_knockout_bracket(tournament):
    """Create knockout matches for a tournament. Returns a list of round dicts.

    Round 1 pits the first half of the teams against the second half
    (e.g. 1v8, 2v7, 3v6, 4v5 for 8 teams). Subsequent rounds are created
    empty so results can be filled in as the tournament progresses.
    """
    teams = list(tournament.teams.all())
    n = len(teams)
    if n < 2:
        return []
    # Pad to a power of two with byes (None = bye).
    size = 2 ** math.ceil(math.log2(n))
    slots = teams + [None] * (size - n)
    rounds = []

    # Round 1 fixtures
    r1 = []
    for i in range(size // 2):
        left, right = slots[i], slots[size - 1 - i]
        r1.append((left, right))
    rounds.append(("Round 1", r1))
    rounds.append(("Round 2", [None] * (size // 4)))
    r = size // 4
    label = 3
    while r >= 1:
        rounds.append((f"Round {label}", [None] * r))
        r //= 2
        label += 1
    return rounds


def generate_bracket_matches(tournament, request_user=None):
    """Persist Round 1 TournamentMatch rows for a knockout tournament."""
    from django.db import transaction
    from .models import Match, SportTeam, TournamentMatch

    teams = list(tournament.teams.all())
    if tournament.format != "knockout" or len(teams) < 2:
        return 0
    if tournament.tournament_matches.exists():
        return 0

    size = 2 ** math.ceil(math.log2(len(teams)))
    slots = teams + [None] * (size - len(teams))
    created = 0
    with transaction.atomic():
        for i in range(size // 2):
            left, right = slots[i], slots[size - 1 - i]
            if left is None or right is None:
                continue  # bye — team advances automatically
            match = Match.objects.create(
                school=tournament.school,
                team=left,
                opponent=right.name,
                tournament=tournament,
                date=tournament.start_date or __import__("django.utils.timezone", fromlist=["localdate"]).localdate(),
                match_type="tournament",
                notes=f"{tournament.name} — Round 1",
            )
            TournamentMatch.objects.create(
                tournament=tournament, match=match, round=1, position=i + 1,
                bracket_label=f"R1-{i + 1}",
            )
            created += 1
    if request_user:
        notify(request_user, tournament.school,
               f"🏆 {tournament.name} bracket generated with {created} first-round match(es).")
    return created
