"""Competition engine: draws, fixtures, standings and result approval.

Built on the existing ``Tournament`` / ``TournamentEntry`` / ``TournamentMatch``
tables so there is exactly one competition store in the product. The engine is
deliberately format-agnostic on the outside (``generate_draw``) and explicit on
the inside, because a round robin and a knockout fail in different ways.

Rules that matter:

* A draw is only generated once; regenerating never deletes played fixtures.
* Fixtures are created between :class:`TournamentEntry` rows, so visiting
  schools and standalone clubs work exactly like local teams.
* Official standings only use **approved** results. A submitted-but-unapproved
  score can be shown as a live preview and never moves a table.
* Knockout ties must be decisive: a level score is rejected rather than
  silently advancing the wrong side.
"""
import math
from datetime import datetime, time, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import TournamentEntry, TournamentMatch
from .registry import GROUP_FORMATS, ROUND_ROBIN_FORMATS, rules_for
from .services import tournament_entries


class CompetitionError(Exception):
    """A draw or result the engine refuses to persist."""


# =========================================================
# DRAW HELPERS
# =========================================================
def _kickoff(tournament, offset_days, slot=0):
    """A scheduled kickoff derived from the competition start date."""
    start = tournament.start_date or timezone.localdate()
    day = start + timedelta(days=offset_days)
    hour = 9 + (slot % 6) * 2
    naive = datetime.combine(day, time(hour, 0))
    return timezone.make_aware(naive, timezone.get_current_timezone())


def _fixture(tournament, *, home, away, stage, round_no, position,
             group_name="", offset_days=0, slot=0):
    return TournamentMatch.objects.create(
        tournament=tournament, stage=stage, round=round_no, position=position,
        group_name=group_name,
        home_entry=home, away_entry=away,
        home_label=home.name if home else "",
        away_label=away.name if away else "",
        kickoff=_kickoff(tournament, offset_days, slot),
        venue=tournament.venue,
        bracket_label=f"R{round_no}-{position}",
    )


def round_robin_pairs(entries, double=False):
    """Circle-method schedule: every side meets every other side once.

    Returns ``[(round_number, home_entry, away_entry)]`` with home/away
    alternating so no side is always at home.
    """
    sides = list(entries)
    if len(sides) < 2:
        return []
    if len(sides) % 2:
        sides.append(None)  # bye
    count = len(sides)
    rounds = count - 1
    half = count // 2
    schedule = []
    rotation = sides[:]
    for round_index in range(rounds):
        for pair_index in range(half):
            home = rotation[pair_index]
            away = rotation[count - 1 - pair_index]
            if home is None or away is None:
                continue
            if pair_index == 0 and round_index % 2:
                home, away = away, home
            schedule.append((round_index + 1, home, away))
        # Circle method: keep the first side fixed and rotate the rest, so each
        # round produces a genuinely new set of pairings.
        rotation = [rotation[0]] + [rotation[-1]] + rotation[1:-1]
    if double:
        first_leg = list(schedule)
        for round_no, home, away in first_leg:
            schedule.append((round_no + rounds, away, home))
    return schedule


def _snake_groups(entries, group_count):
    """Seed entries into groups snake-style so strength is spread evenly."""
    group_count = max(1, min(group_count, max(1, len(entries))))
    groups = [[] for _ in range(group_count)]
    for index, entry in enumerate(entries):
        cycle = index // group_count
        position = index % group_count
        if cycle % 2:
            position = group_count - 1 - position
        groups[position].append(entry)
    return groups


def _group_name(index):
    return f"Group {chr(65 + index)}" if index < 26 else f"Group {index + 1}"


# =========================================================
# DRAW GENERATION
# =========================================================
def generate_draw(tournament, user=None):
    """Create every fixture the competition's format needs.

    Leagues get a full round robin; group formats get their group fixtures;
    knockouts get a complete bracket skeleton (later rounds stay empty until
    the winners are known). Existing fixtures stop the operation.
    """
    if TournamentMatch.objects.filter(tournament=tournament).exists():
        raise CompetitionError(
            "This competition already has a draw. Clear the fixtures first if you "
            "really need a new one."
        )
    entries = list(tournament_entries(tournament))
    if len(entries) < 2:
        raise CompetitionError("Register at least two participants before drawing.")

    with transaction.atomic():
        created = 0
        if tournament.format in ROUND_ROBIN_FORMATS:
            created = _draw_league(tournament, entries)
        elif tournament.format in GROUP_FORMATS:
            created = _draw_groups(tournament, entries)
        else:
            created = _draw_knockout(tournament, entries)
    if tournament.status == "draft":
        tournament.status = "active"
        tournament.save(update_fields=["status"])
    return created


def _draw_league(tournament, entries):
    double = tournament.format == "league_double"
    schedule = round_robin_pairs(entries, double=double)
    rounds = max((row[0] for row in schedule), default=1)
    matches_per_round = max(1, len(schedule) // rounds) if schedule else 1
    for index, (round_no, home, away) in enumerate(schedule):
        _fixture(
            tournament, home=home, away=away, stage="league", round_no=round_no,
            position=(index % matches_per_round) + 1,
            offset_days=(round_no - 1) * 7, slot=index,
        )
    return len(schedule)


def _draw_groups(tournament, entries):
    groups = _snake_groups(entries, tournament.group_count)
    created = 0
    for group_index, group_entries in enumerate(groups):
        group_name = _group_name(group_index)
        schedule = round_robin_pairs(group_entries)
        for position, (round_no, home, away) in enumerate(schedule, 1):
            _fixture(
                tournament, home=home, away=away, stage="group",
                round_no=round_no, position=position, group_name=group_name,
                offset_days=(round_no - 1) * 7 + group_index, slot=created,
            )
            created += 1
    return created


def _draw_knockout(tournament, entries, start_round=1):
    """Full bracket skeleton, with byes advanced before anyone kicks a ball."""
    size = 2 ** math.ceil(math.log2(len(entries)))
    slots = list(entries) + [None] * (size - len(entries))
    pair_count = size // 2
    created = 0
    round_one = []
    for index in range(pair_count):
        home, away = slots[index], slots[size - 1 - index]
        tie = None
        if home is not None and away is not None:
            tie = _fixture(
                tournament, home=home, away=away, stage="knockout",
                round_no=start_round, position=index + 1,
                offset_days=(start_round - 1) * 7, slot=index,
            )
            created += 1
        elif home is not None or away is not None:
            tie = TournamentMatch.objects.create(
                tournament=tournament, stage="knockout", round=start_round,
                position=index + 1,
                home_entry=home, away_entry=away,
                home_label=home.name if home else "",
                away_label=away.name if away else "",
                winner_label=(home or away).name,
                status="approved",
                notes="Bye — advances automatically",
                bracket_label=f"R{start_round}-{index + 1}",
            )
        round_one.append(tie)

    # Skeleton for the following rounds; winners are written in on approval.
    current = round_one
    round_no = start_round
    while len(current) > 1:
        round_no += 1
        next_round = []
        for index in range(len(current) // 2):
            tie = TournamentMatch.objects.create(
                tournament=tournament, stage="knockout", round=round_no,
                position=index + 1,
                kickoff=_kickoff(tournament, (round_no - 1) * 7, index),
                venue=tournament.venue,
                bracket_label=f"R{round_no}-{index + 1}",
            )
            next_round.append(tie)
        for tie in current:
            if tie is not None and tie.winner_label:
                _place_winner(tie, tie.winner_label)
        current = next_round
    return created


# =========================================================
# PROGRESSION
# =========================================================
def _place_winner(tie, label):
    """Write a winner into the next-round slot (idempotent)."""
    if tie is None or not label:
        return
    parent = (
        TournamentMatch.objects.filter(
            tournament_id=tie.tournament_id, stage="knockout",
            round=tie.round + 1, position=(tie.position + 1) // 2,
        ).first()
    )
    if parent is None:
        return
    entry = None
    if tie.home_label == label:
        entry = tie.home_entry
    elif tie.away_label == label:
        entry = tie.away_entry
    home_slot = tie.position % 2 == 1
    if home_slot:
        parent.home_entry = entry
        parent.home_label = label
    else:
        parent.away_entry = entry
        parent.away_label = label
    parent.save(update_fields=["home_entry", "home_label"] if home_slot
                else ["away_entry", "away_label"])


def _tournament_finished(tournament):
    remaining = (
        TournamentMatch.objects.filter(tournament=tournament, stage="knockout")
        .exclude(status="approved").exclude(home_label="").exclude(away_label="")
    )
    return not remaining.exists() and TournamentMatch.objects.filter(
        tournament=tournament, stage="knockout").exists()


# =========================================================
# RESULTS
# =========================================================
def record_result(tie, home_score, away_score, user=None, note=""):
    """Submit a score for verification.

    Entering a score is not approving it: the tie moves to ``submitted`` and
    only :func:`approve_result` may publish it into the standings.
    """
    if tie.status == "approved":
        raise CompetitionError("This result is already approved. Ask an administrator "
                               "to correct it with a written reason.")
    try:
        home_score = int(home_score)
        away_score = int(away_score)
    except (TypeError, ValueError):
        raise CompetitionError("Enter both scores as whole numbers.")
    if home_score < 0 or away_score < 0:
        raise CompetitionError("Scores cannot be negative.")
    if not tie.home_label or not tie.away_label:
        raise CompetitionError("Both sides must be known before recording a result.")
    if tie.stage == "knockout" and home_score == away_score:
        raise CompetitionError(
            "A knockout tie must have a winner — record the score after extra time "
            "or penalties."
        )
    tie.home_score = home_score
    tie.away_score = away_score
    if home_score > away_score:
        tie.winner_label = tie.home_label
    elif away_score > home_score:
        tie.winner_label = tie.away_label
    else:
        tie.winner_label = ""
    tie.status = "submitted"
    tie.submitted_by = user if getattr(user, "is_authenticated", False) else None
    tie.submitted_at = timezone.now()
    tie.notes = (note or "")[:200]
    tie.save()
    return tie


def approve_result(tie, user=None):
    """Publish a submitted score; the only path that moves official standings."""
    if tie.status == "approved":
        return tie
    if tie.status != "submitted":
        raise CompetitionError("Only a submitted result can be approved.")
    tie.status = "approved"
    tie.approved_by = user if getattr(user, "is_authenticated", False) else None
    tie.approved_at = timezone.now()
    tie.save(update_fields=["status", "approved_by", "approved_at"])
    if tie.stage == "knockout" and tie.winner_label:
        _place_winner(tie, tie.winner_label)
        if _tournament_finished(tie.tournament):
            tournament = tie.tournament
            if tournament.status != "completed":
                tournament.status = "completed"
                tournament.save(update_fields=["status"])
    return tie


def dispute_result(tie, user=None, reason=""):
    if tie.status == "approved":
        raise CompetitionError("Approved results are corrected, not disputed.")
    tie.status = "disputed"
    tie.notes = (reason or tie.notes)[:200]
    tie.save(update_fields=["status", "notes"])
    return tie


# =========================================================
# STANDINGS
# =========================================================
def _blank_row(entry):
    return {
        "entry": entry, "name": entry.name,
        "school": entry.school_label,
        "played": 0, "won": 0, "drawn": 0, "lost": 0,
        "gf": 0, "ga": 0, "gd": 0, "points": 0, "form": [],
    }


def standings(tournament, group=None, official=True):
    """Table rows from fixtures, using the competition's own points rules.

    ``official=False`` builds the live preview from every recorded score,
    including results still awaiting approval.
    """
    entries = list(tournament_entries(tournament))
    if group is not None:
        members = set(
            TournamentMatch.objects.filter(tournament=tournament, stage="group",
                                           group_name=group)
            .values_list("home_entry_id", "away_entry_id")
        )
        allowed = {pk for pair in members for pk in pair if pk}
        entries = [entry for entry in entries if entry.pk in allowed]
    rows = {entry.pk: _blank_row(entry) for entry in entries}
    ties = TournamentMatch.objects.filter(tournament=tournament).exclude(
        stage="knockout")
    if group:
        ties = ties.filter(group_name=group)
    if official:
        ties = ties.filter(status="approved")
    else:
        ties = ties.exclude(home_score__isnull=True).exclude(away_score__isnull=True)

    for tie in ties.order_by("round", "position", "pk"):
        home = rows.get(tie.home_entry_id)
        away = rows.get(tie.away_entry_id)
        if home is None or away is None:
            continue
        home["played"] += 1
        away["played"] += 1
        home["gf"] += tie.home_score
        home["ga"] += tie.away_score
        away["gf"] += tie.away_score
        away["ga"] += tie.home_score
        if tie.home_score > tie.away_score:
            home["won"] += 1
            away["lost"] += 1
            home["points"] += tournament.points_win
            away["points"] += tournament.points_loss
            home["form"].append("W")
            away["form"].append("L")
        elif tie.home_score < tie.away_score:
            away["won"] += 1
            home["lost"] += 1
            away["points"] += tournament.points_win
            home["points"] += tournament.points_loss
            home["form"].append("L")
            away["form"].append("W")
        else:
            home["drawn"] += 1
            away["drawn"] += 1
            home["points"] += tournament.points_draw
            away["points"] += tournament.points_draw
            home["form"].append("D")
            away["form"].append("D")

    result = list(rows.values())
    for row in result:
        row["gd"] = row["gf"] - row["ga"]
        row["form"] = row["form"][-5:]
    result.sort(key=lambda r: (r["points"], r["gd"], r["gf"], r["name"].lower()),
                reverse=True)
    for position, row in enumerate(result, 1):
        row["position"] = position
        row["qualifies"] = position <= tournament.qualify_per_group and bool(group)
    return result


def group_tables(tournament):
    names = list(
        TournamentMatch.objects.filter(tournament=tournament, stage="group")
        .exclude(group_name="").values_list("group_name", flat=True).distinct().order_by("group_name")
    )
    return [{"name": name, "rows": standings(tournament, group=name),
             "live_rows": standings(tournament, group=name, official=False)}
            for name in names]


def qualifiers(tournament):
    """Top ``qualify_per_group`` sides per group, in table order."""
    result = []
    for table in group_tables(tournament):
        result.extend(row["entry"] for row in table["rows"][:tournament.qualify_per_group])
    return result


def advance_group_stage(tournament, user=None):
    """Turn approved group standings into the knockout bracket."""
    if tournament.format != "groups_knockout":
        raise CompetitionError("This competition has no knockout stage to start.")
    if TournamentMatch.objects.filter(tournament=tournament, stage="knockout").exists():
        raise CompetitionError("The knockout stage has already been drawn.")
    group_ties = TournamentMatch.objects.filter(tournament=tournament, stage="group")
    if not group_ties.exists():
        raise CompetitionError("Draw and play the group stage first.")
    pending = group_ties.exclude(status="approved").count()
    if pending:
        raise CompetitionError(
            f"{pending} group result(s) still await approval. Approve them before "
            "advancing the qualifiers."
        )
    knockout_entries = qualifiers(tournament)
    if len(knockout_entries) < 2:
        raise CompetitionError("Not enough qualifiers to start a knockout stage.")
    with transaction.atomic():
        _draw_knockout(tournament, knockout_entries,
                       start_round=max((tie.round for tie in group_ties), default=0) + 1)
    return len(knockout_entries)


# =========================================================
# PRESENTATION HELPERS
# =========================================================
_ROUND_LABELS = {1: "Final", 2: "Semi-finals", 4: "Quarter-finals"}


def bracket_rounds(tournament):
    """Knockout ties grouped into display rounds, final last."""
    ties = (
        TournamentMatch.objects.filter(tournament=tournament, stage="knockout")
        .select_related("home_entry", "away_entry").order_by("round", "position")
    )
    grouped = {}
    for tie in ties:
        grouped.setdefault(tie.round, []).append(tie)
    if not grouped:
        return []
    last_round = max(grouped)
    rounds = []
    for round_no in sorted(grouped):
        matches = grouped[round_no]
        remaining = len(matches)
        label = _ROUND_LABELS.get(remaining, f"Round {round_no}")
        if round_no == last_round:
            label = "Final"
        rounds.append({"round": round_no, "label": label, "matches": matches})
    return rounds


def fixtures(tournament):
    return (
        TournamentMatch.objects.filter(tournament=tournament)
        .exclude(stage="knockout")
        .select_related("home_entry", "away_entry")
        .order_by("round", "position", "pk")
    )


def summary(tournament):
    ties = TournamentMatch.objects.filter(tournament=tournament)
    approved = ties.filter(status="approved").count()
    submitted = ties.filter(status="submitted").count()
    rules = rules_for(tournament.sport)
    return {
        "fixtures": ties.exclude(stage="knockout").count(),
        "knockout_ties": ties.filter(stage="knockout").count(),
        "played": approved,
        "pending": submitted,
        "entries": tournament.entries.count() or tournament.teams.count(),
        "scoring": rules["scoring"],
        "starters": rules["starters"],
        "squad": rules["squad"],
        "champion": tournament.champion_label,
    }
