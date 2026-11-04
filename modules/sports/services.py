"""Shared business logic for the sports & co-curricular module."""
import math
from datetime import time

from django.db.models import Count, F, Q, Sum

from results.models import Notification, Student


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
    """League table rows, computed in ONE aggregate query per call.

    Points, goals and results are derived from completed matches only — no
    invented statistics. Sorted by points, then goal difference, then goals
    for, matching the previous (per-team property) output exactly.
    """
    from .models import Match

    team_list = list(teams)
    rows = {
        team.pk: {
            "team": team, "played": 0, "wins": 0, "draws": 0, "losses": 0,
            "points": 0, "gf": 0, "ga": 0, "gd": 0,
        }
        for team in team_list
    }
    if rows:
        aggregate = (
            Match.objects.filter(team_id__in=list(rows), status="completed")
            .values("team_id")
            .annotate(
                played=Count("id"),
                wins=Count("id", filter=Q(home_score__gt=F("away_score"))),
                draws=Count("id", filter=Q(home_score=F("away_score"))),
                losses=Count("id", filter=Q(home_score__lt=F("away_score"))),
                gf=Sum("home_score"),
                ga=Sum("away_score"),
            )
        )
        for row in aggregate:
            target = rows[row["team_id"]]
            target.update(
                played=row["played"], wins=row["wins"], draws=row["draws"],
                losses=row["losses"], gf=row["gf"] or 0, ga=row["ga"] or 0,
            )
            target["points"] = target["wins"] * 3 + target["draws"]

    result = sorted(
        rows.values(),
        key=lambda r: (r["points"], r["gf"] - r["ga"], r["gf"]),
        reverse=True,
    )
    for position, row in enumerate(result, 1):
        row["gd"] = row["gf"] - row["ga"]
        row["position"] = position
    return result


def tournament_entries(tournament):
    """Every participant, including visiting schools, internal teams first.

    Older tournaments only have the ``teams`` M2M, so those are mirrored into
    entries on first use — no data migration needed and no behaviour change.
    """
    from .models import TournamentEntry

    entries = list(tournament.entries.select_related("team", "team__school").order_by("seed", "name"))
    if entries:
        return entries
    for team in tournament.teams.select_related("school").all():
        TournamentEntry.objects.get_or_create(
            tournament=tournament, team=team,
            defaults={"name": team.name, "school_name": team.school.name},
        )
    return list(tournament.entries.select_related("team", "team__school").order_by("seed", "name"))


def build_knockout_bracket(tournament):
    """Projected knockout draw over every participant (home + visiting sides).

    Round 1 pits the first half against the second half (1v8, 2v7, …) and is
    padded with byes to the next power of two. The returned tuples carry the
    entry (or team) objects so templates can print either.
    """
    entries = tournament_entries(tournament)
    n = len(entries)
    if n < 2:
        return []
    size = 2 ** math.ceil(math.log2(n))
    slots = entries + [None] * (size - n)
    rounds = [("Round 1", [(slots[i], slots[size - 1 - i]) for i in range(size // 2)])]
    remaining = size // 4
    label = 2
    while remaining >= 1:
        rounds.append((f"Round {label}", [None] * remaining))
        remaining //= 2
        label += 1
    return rounds


def generate_bracket_matches(tournament, request_user=None):
    """Persist Round 1 ties for a knockout tournament.

    Each tie records both sides by name, so a visiting school's fixture shows
    correctly in the draw. A ``Match`` row is created whenever at least one
    side is one of our teams (the existing result/statistics flow); ties
    between two visiting sides are scored directly on the tie. Byes advance
    automatically and an existing draw is never regenerated.
    """
    from django.db import transaction
    from django.utils import timezone as _tz

    from .models import Match, TournamentMatch

    entries = tournament_entries(tournament)
    if tournament.format != "knockout" or len(entries) < 2:
        return 0
    if tournament.tournament_matches.exists():
        return 0

    size = 2 ** math.ceil(math.log2(len(entries)))
    slots = entries + [None] * (size - len(entries))
    created = 0
    with transaction.atomic():
        for i in range(size // 2):
            left, right = slots[i], slots[size - 1 - i]
            if left is None or right is None:
                continue  # bye — team advances automatically
            match = None
            if left.team_id:
                match = Match.objects.create(
                    school=tournament.school,
                    team=left.team,
                    opponent=right.name,
                    tournament=tournament,
                    date=tournament.start_date or _tz.localdate(),
                    match_type="tournament",
                    notes=f"{tournament.name} — Round 1",
                )
            elif right.team_id:
                match = Match.objects.create(
                    school=tournament.school,
                    team=right.team,
                    opponent=left.name,
                    tournament=tournament,
                    date=tournament.start_date or _tz.localdate(),
                    match_type="tournament",
                    notes=f"{tournament.name} — Round 1",
                )
            TournamentMatch.objects.create(
                tournament=tournament, match=match, round=1, position=i + 1,
                bracket_label=f"R1-{i + 1}",
                home_label=left.name, away_label=right.name,
            )
            created += 1
    if request_user:
        notify(request_user, tournament.school,
               f"🏆 {tournament.name} bracket generated with {created} first-round match(es).")
    return created


def recent_form(matches, limit=5):
    """Last N results as ``W``/``D``/``L`` tokens, oldest first.

    Only completed matches with a score contribute — the form table never
    invents results.
    """
    rows = []
    for match in matches:
        result = match.result
        if not result:
            continue
        rows.append({"match": match, "token": {"Win": "W", "Draw": "D", "Loss": "L"}[result]})
    return rows[-limit:]


def participation_stats(school):
    """Participation rollup using database aggregation (no Python loops)."""
    students = Student.objects.filter(school=school) if school else Student.objects.all()
    total = students.count()
    involved = (
        students.filter(
            Q(sports_memberships__status="active") | Q(club_memberships__status="active")
        ).distinct().count()
        if total
        else 0
    )
    return {
        "students_total": total,
        "involved": involved,
        "rate": round(100 * involved / total) if total else 0,
    }


def issue_certificates(*, school, students, certificate_type, title, date,
                       category="sports", detail="", citation="", signatory="",
                       template="institutional", issued_by=None, dedupe=True):
    """Create certificates for one or many students, skipping duplicates.

    A student who already holds the same certificate (same school, activity,
    type and category) is skipped instead of issuing a second copy, so a
    double-clicked bulk run cannot create duplicates. Serials come from
    ``Certificate.save`` and are unique.
    """
    from .models import Certificate

    students = list(students)
    taken = set()
    if dedupe and students:
        taken = set(
            Certificate.objects.filter(
                school=school,
                title=title,
                certificate_type=certificate_type,
                category=category,
                student__in=students,
            ).values_list("student_id", flat=True)
        )
    created, skipped = [], []
    for student in students:
        if student.pk in taken:
            skipped.append(student)
            continue
        created.append(
            Certificate.objects.create(
                school=school,
                student=student,
                certificate_type=certificate_type,
                category=category,
                title=title,
                detail=detail,
                citation=citation,
                signatory=signatory,
                template=template,
                date=date,
                issued_by=issued_by,
            )
        )
    return created, skipped


def booking_conflicts(facility, on_date, start_time=None, end_time=None):
    """Bookings that overlap this slot on the same facility and date.

    A missing start/end is treated as the whole day, so an all-day hire can
    never be double-booked by a timed session (and vice-versa). Declined
    bookings do not block the slot.
    """
    from .models import FacilityBooking

    existing = FacilityBooking.objects.filter(
        facility=facility, date=on_date,
    ).exclude(status="declined")
    if not existing:
        return []
    start = start_time or time(0, 0)
    end = end_time or time(23, 59)
    clashes = []
    for booking in existing:
        b_start = booking.start_time or time(0, 0)
        b_end = booking.end_time or time(23, 59)
        if b_start < end and b_end > start:
            clashes.append(booking)
    return clashes


def overdue_checkouts(school):
    """Equipment still out past its due date (lightweight, no cron needed)."""
    from django.utils import timezone

    from .models import EquipmentCheckout

    qs = EquipmentCheckout.objects.filter(status="out", due_return__lt=timezone.localdate())
    if school is not None:
        qs = qs.filter(school=school)
    return qs.select_related("item", "student")


def platform_adoption():
    """Platform-wide Sports & Clubs adoption for the Control Tower.

    One annotated query over schools — aggregate counts only, never learner
    records — so the CEO can see which schools actually use the module.
    """
    from results.models import School, SchoolFeatureAccess

    schools = School.objects.annotate(
        teams=Count("sports_teams", distinct=True),
        clubs=Count("sports_clubs", distinct=True),
        tournaments=Count("sports_tournaments", distinct=True),
        certificates=Count("sports_certificates", distinct=True),
        matches=Count("sports_matches", distinct=True),
    ).order_by("-teams", "name")
    rows = list(schools)
    totals = {
        "schools": len(rows),
        "with_sports_enabled": SchoolFeatureAccess.objects.filter(sports=True).count(),
        "active_schools": sum(1 for s in rows if (s.teams or s.clubs or s.matches)),
        "teams": sum(s.teams for s in rows),
        "clubs": sum(s.clubs for s in rows),
        "tournaments": sum(s.tournaments for s in rows),
        "certificates": sum(s.certificates for s in rows),
        "matches": sum(s.matches for s in rows),
    }
    return rows, totals


def certificate_stats(school):
    """Counts used by the Certification Centre and reports."""
    from django.utils import timezone

    from .models import Certificate

    qs = Certificate.objects.filter(school=school) if school else Certificate.objects.all()
    return {
        "total": qs.count(),
        "sports": qs.filter(category="sports").count(),
        "clubs": qs.filter(category="clubs").count(),
        "this_year": qs.filter(date__year=timezone.localdate().year).count(),
        "by_type": list(qs.values("certificate_type").annotate(n=Count("id")).order_by("-n")),
    }
