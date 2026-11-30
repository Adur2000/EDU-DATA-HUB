"""EduSport Pro services: athletes, officials, training, welfare, finance,
transport, live scoring and analytics.

Everything here is organisation-scoped. Views and panels pass the tenant in;
this module never reads a tenant id from a request by itself. The live scoring
engine is event-sourced: :class:`ScoreEvent` rows are append-only and the
scoreboard is recomputed from them, which makes retries and offline replay
idempotent.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import (
    Athlete,
    AthleteTransfer,
    LiveMatch,
    MatchAppointment,
    MpesaMessage,
    Official,
    ScoreEvent,
    SportsTransaction,
    Tournament,
    TransportTrip,
    TrainingAttendance,
    TrainingSession,
    WelfareRecord,
)
from .registry import rules_for

ZERO = Decimal("0.00")

#: Games/points needed to take a set, by sport. ``None`` means the sport does
#: not use the set model in this engine.
SET_TARGETS = {
    "volleyball": 25,
    "badminton": 21,
    "table_tennis": 11,
    "tennis": 6,
    "squash": 11,
    "racquetball": 15,
}

#: Sports that count down (a lower score wins), e.g. timed finals.
LOWER_IS_BETTER = {"timed"}


def _decimal(value, default="0") -> Decimal:
    try:
        return Decimal(str(value).replace(",", "").strip() or default)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def next_membership_number(organisation, sport):
    prefix = (sport or "GEN")[:3].upper()
    count = Athlete.objects.filter(
        organisation=organisation, sport=sport,
    ).count() + 1
    for _ in range(100):
        candidate = f"{prefix}-{count:04d}"
        if not Athlete.objects.filter(
            organisation=organisation, membership_number=candidate,
        ).exists():
            return candidate
        count += 1
    return f"{prefix}-{timezone.now():%H%M%S}"


# ---------------------------------------------------------------------------
# Athletes
# ---------------------------------------------------------------------------
def register_athlete(organisation, *, first_name, last_name, sport="football",
                     **fields):
    first_name = (first_name or "").strip()[:80]
    last_name = (last_name or "").strip()[:80]
    if not first_name or not last_name:
        raise ValueError("Both names are required.")
    allowed = {
        "date_of_birth", "gender", "position", "membership_number", "email",
        "phone", "national_id", "guardian_name", "guardian_phone", "status",
        "joined_on", "notes", "school", "student",
    }
    values = {key: value for key, value in fields.items() if key in allowed}
    number = (values.get("membership_number") or "").strip()
    athlete = Athlete(
        organisation=organisation, sport=sport or "football",
        first_name=first_name, last_name=last_name,
        **{key: value for key, value in values.items() if key != "membership_number"},
    )
    athlete.membership_number = number or next_membership_number(
        organisation, athlete.sport)
    if athlete.joined_on is None:
        athlete.joined_on = timezone.localdate()
    athlete.save()
    AthleteTransfer.objects.create(
        athlete=athlete, direction="in",
        counterpart=athlete.notes[:160] or "Registered",
        effective_on=athlete.joined_on,
    )
    return athlete


def transfer_athlete(athlete, *, direction="out", counterpart="", notes=""):
    athlete.status = "transferred" if direction == "out" else "active"
    athlete.save(update_fields=["status"])
    return AthleteTransfer.objects.create(
        athlete=athlete, direction=direction,
        counterpart=counterpart.strip()[:160],
        effective_on=timezone.localdate(), notes=notes[:200],
    )


def athlete_stats(organisation):
    rows = Athlete.objects.filter(organisation=organisation)
    active = rows.filter(status="active").count()
    minors = sum(1 for athlete in rows if athlete.is_minor)
    without_consent = (
        rows.filter(status="active")
        .exclude(welfare_records__kind="consent", welfare_records__guardian_consent=True)
        .count()
    )
    return {
        "total": rows.count(), "active": active, "minors": minors,
        "without_consent": without_consent,
        "by_sport": list(
            rows.values("sport").annotate(count=Count("id")).order_by("-count")[:8]
        ),
    }


# ---------------------------------------------------------------------------
# Officials
# ---------------------------------------------------------------------------
def official_stats(organisation):
    rows = Official.objects.filter(organisation=organisation)
    appointments = MatchAppointment.objects.filter(
        official__organisation=organisation,
    )
    return {
        "total": rows.count(),
        "active": rows.filter(is_active=True).count(),
        "appointments": appointments.count(),
        "awaiting": appointments.filter(status="appointed").count(),
        "fees": appointments.aggregate(total=Sum("fee"))["total"] or ZERO,
    }


# ---------------------------------------------------------------------------
# Training and welfare
# ---------------------------------------------------------------------------
def training_summary(organisation):
    sessions = TrainingSession.objects.filter(organisation=organisation)
    today = timezone.localdate()
    recent = list(sessions.filter(date__gte=today - timedelta(days=28)))
    loads = [row.planned_load for row in recent]
    attendance = [
        row.attendance_rate for row in recent if row.attendance_rate is not None
    ]
    return {
        "sessions": sessions.count(),
        "this_month": sessions.filter(date__year=today.year, date__month=today.month).count(),
        "upcoming": sessions.filter(date__gte=today).order_by("date")[:8],
        "avg_load": round(sum(loads) / len(loads)) if loads else 0,
        "max_load": max(loads) if loads else 0,
        "attendance": round(sum(attendance) / len(attendance)) if attendance else None,
        "high_week": sum(1 for load in loads if load >= 600),
    }


def welfare_summary(organisation):
    rows = WelfareRecord.objects.filter(organisation=organisation)
    open_rows = rows.exclude(status="closed")
    return {
        "total": rows.count(),
        "open": open_rows.count(),
        "injuries": rows.filter(kind="injury").exclude(status="closed").count(),
        "consent_missing": rows.filter(kind="consent", guardian_consent=False).count(),
        "returning": open_rows.filter(return_on__isnull=False).count(),
        "recent": open_rows.select_related("athlete").order_by("-occurred_on")[:10],
    }


# ---------------------------------------------------------------------------
# Finance + M-Pesa
# ---------------------------------------------------------------------------
MPESA_LINE = re.compile(
    r"(?P<code>[A-Z0-9]{10})\s+Confirmed.*?Ksh\s*(?P<amount>[\d,]+(?:\.\d{1,2})?)"
    r".*?(?:from|to)?\s*(?P<phone>0?\d{9,12})",
    re.IGNORECASE,
)


def finance_summary(organisation):
    rows = SportsTransaction.objects.filter(organisation=organisation)
    income = rows.filter(direction="income").aggregate(total=Sum("amount"))["total"] or ZERO
    expense = rows.filter(direction="expense").aggregate(total=Sum("amount"))["total"] or ZERO
    return {
        "income": income, "expense": expense, "balance": income - expense,
        "unreconciled": rows.filter(method="mpesa", reconciled=False).count(),
        "by_category": list(
            rows.values("direction", "category")
            .annotate(total=Sum("amount"), count=Count("id"))
            .order_by("-total")[:10]
        ),
        "recent": rows.select_related("team", "tournament")[:12],
        "mpesa_unmatched": MpesaMessage.objects.filter(
            organisation=organisation, transaction__isnull=True,
        ).count(),
    }


def record_transaction(organisation, *, direction, category, amount, method="mpesa",
                       reference="", occurred_on=None, description="", team=None,
                       tournament=None):
    amount = _decimal(amount)
    if amount <= 0:
        raise ValueError("Amount must be greater than zero.")
    if direction not in dict(SportsTransaction.DIRECTIONS):
        raise ValueError("Choose income or expense.")
    if category not in dict(SportsTransaction.CATEGORIES):
        category = "other"
    return SportsTransaction.objects.create(
        organisation=organisation, direction=direction, category=category,
        amount=amount, method=method if method in dict(SportsTransaction.METHODS) else "mpesa",
        reference=(reference or "").strip()[:80],
        occurred_on=occurred_on or timezone.localdate(),
        description=(description or "").strip()[:200],
        team=team, tournament=tournament,
    )


def import_mpesa_lines(organisation, text):
    """Parse pasted M-Pesa confirmation lines into unmatched messages."""
    created = 0
    skipped = 0
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        match = MPESA_LINE.search(line)
        if not match:
            skipped += 1
            continue
        code = match.group("code").upper()
        if MpesaMessage.objects.filter(organisation=organisation, code=code).exists():
            skipped += 1
            continue
        MpesaMessage.objects.create(
            organisation=organisation, code=code,
            phone=match.group("phone")[-12:],
            amount=_decimal(match.group("amount")),
            raw_text=line[:500],
        )
        created += 1
    return {"created": created, "skipped": skipped}


def auto_reconcile(organisation):
    """Match messages to M-Pesa transactions by amount (and reference code)."""
    matched = 0
    for message in MpesaMessage.objects.filter(
        organisation=organisation, transaction__isnull=True,
    ):
        candidates = SportsTransaction.objects.filter(
            organisation=organisation, method="mpesa", reconciled=False,
            amount=message.amount,
        ).order_by("occurred_on")
        target = candidates.filter(reference__iexact=message.code).first()
        if target is None:
            target = candidates.first()
        if target is None:
            continue
        target.reconciled = True
        target.reference = target.reference or message.code
        target.save(update_fields=["reconciled", "reference"])
        message.transaction = target
        message.save(update_fields=["transaction"])
        matched += 1
    return matched


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------
def transport_summary(organisation):
    rows = TransportTrip.objects.filter(organisation=organisation)
    today = timezone.now()
    upcoming = rows.filter(departure_at__gte=today).exclude(status="cancelled")
    return {
        "total": rows.count(),
        "upcoming": upcoming.count(),
        "next": upcoming.select_related("team")[:6],
        "cost": rows.exclude(status="cancelled").aggregate(total=Sum("cost"))["total"] or ZERO,
        "unconfirmed": upcoming.filter(status="planned").count(),
        "seats": upcoming.aggregate(total=Sum("seats"))["total"] or 0,
    }


# ---------------------------------------------------------------------------
# Live scoring
# ---------------------------------------------------------------------------
def _set_target(sport, period):
    target = SET_TARGETS.get(sport)
    if target is None:
        return None
    if sport == "volleyball" and period >= 5:
        return 15
    return target


def _sets_to_win(sport):
    periods = rules_for(sport).get("periods") or 3
    return max(1, math.ceil(periods / 2))


def _initial_state(sport):
    return {
        "points": {"home": 0, "away": 0},   # current set / period points
        "score": {"home": 0, "away": 0},    # running goals, points, runs, frames
        "times": {},
        "sets": [],
        "sets_won": {"home": 0, "away": 0},
        "period": 1,
        "finished": False,
    }


def create_live(organisation, *, sport, home_name, away_name, user=None,
                tournament_match=None, match=None):
    rules = rules_for(sport)
    live = LiveMatch.objects.create(
        organisation=organisation, sport=sport,
        scoring=rules.get("scoring", "goals"),
        home_name=(home_name or "").strip()[:120] or "Home",
        away_name=(away_name or "").strip()[:120] or "Away",
        tournament_match=tournament_match, match=match,
        status="scheduled", state=_initial_state(sport), created_by=user,
    )
    return live


def _apply_one(state, live, event):
    scoring = live.scoring
    side = event.side if event.side in ("home", "away") else ""
    value = max(int(event.value or 1), 0)

    if event.kind == "start":
        state["finished"] = False
        return
    if event.kind == "finish":
        state["finished"] = True
        return
    if event.kind == "period":
        state["period"] = max(1, int(event.period or state.get("period", 1)))
        if scoring == "sets":
            state.setdefault("sets", []).append(
                {"home": state["points"]["home"], "away": state["points"]["away"]})
            state["points"] = {"home": 0, "away": 0}
        return
    if event.kind == "time":
        if side:
            state.setdefault("times", {})[side] = value
        return
    if event.kind != "point" or not side:
        return

    if scoring == "sets":
        points = state.setdefault("points", {"home": 0, "away": 0})
        points[side] += value
        other = "away" if side == "home" else "home"
        target = _set_target(live.sport, state.get("period", 1)) or 21
        if points[side] >= target and points[side] - points[other] >= 2:
            state["sets_won"][side] += 1
            state.setdefault("sets", []).append(
                {"home": points["home"], "away": points["away"]})
            state["points"] = {"home": 0, "away": 0}
            state["period"] = state.get("period", 1) + 1
            if state["sets_won"][side] >= _sets_to_win(live.sport):
                state["finished"] = True
            if live.sport == "volleyball" and state["period"] == 5:
                state["fifth"] = True
        return

    # goals, points, runs, tries, frames all add to the running score.
    key = "score"
    scores = state.setdefault(key, {"home": 0, "away": 0})
    scores[side] += value


def recompute(live):
    """Rebuild the scoreboard from its append-only event log."""
    state = _initial_state(live.sport)
    for event in live.events.all().order_by("created_at", "id"):
        _apply_one(state, live, event)
    live.state = state
    if live.scoring == "sets":
        live.home_sets = state["sets_won"]["home"]
        live.away_sets = state["sets_won"]["away"]
        live.home_score = state["points"]["home"]
        live.away_score = state["points"]["away"]
        live.period = state.get("period", 1)
    elif live.scoring == "timed":
        times = state.get("times", {})
        live.home_score = times.get("home", 0)
        live.away_score = times.get("away", 0)
    else:
        scores = state.get("score", {"home": 0, "away": 0})
        live.home_score = scores["home"]
        live.away_score = scores["away"]
    if state.get("finished"):
        live.status = "finished"
    live.save(update_fields=[
        "state", "home_score", "away_score", "home_sets", "away_sets",
        "period", "status", "updated_at",
    ])
    return live


@transaction.atomic
def record_score_event(live, *, kind="point", side="", value=1, period=1,
                       note="", user=None, client_event_id=""):
    """Append one event; a repeated ``client_event_id`` is a no-op."""
    client_event_id = (client_event_id or "").strip()[:64]
    if not client_event_id:
        client_event_id = f"auto-{timezone.now().timestamp()}-{ScoreEvent.objects.filter(live=live).count() + 1}"
    event, created = ScoreEvent.objects.get_or_create(
        live=live, client_event_id=client_event_id,
        defaults={
            "kind": kind if kind in dict(ScoreEvent.KINDS) else "point",
            "side": side if side in ("home", "away") else "",
            "value": max(int(value or 1), 0),
            "period": max(int(period or 1), 1), "note": (note or "")[:160],
            "created_by": user,
        },
    )
    if created:
        live.status = "finished" if kind == "finish" else "live"
        live.save(update_fields=["status"])
        recompute(live)
    return event, created


@transaction.atomic
def undo_last_event(live):
    event = live.events.order_by("-created_at", "-id").first()
    if event is None:
        return None
    event.delete()
    recompute(live)
    return event


def finish_live(live, user=None):
    """Finish the match and submit the score to the competition for approval."""
    state = live.state or _initial_state(live.sport)
    state["finished"] = True
    live.state = state
    live.status = "finished"
    live.save(update_fields=["state", "status", "updated_at"])
    tie = live.tournament_match
    if tie is not None and live.scoring != "timed":
        if live.scoring == "sets":
            home = live.home_sets
            away = live.away_sets
        else:
            home = live.home_score
            away = live.away_score
        if home != away:
            tie.home_score = home
            tie.away_score = away
            tie.winner_label = live.home_name if home > away else live.away_name
            if tie.status not in ("approved",):
                tie.status = "submitted"
                tie.submitted_by = user
                tie.submitted_at = timezone.now()
                tie.save(update_fields=[
                    "home_score", "away_score", "winner_label", "status",
                    "submitted_by", "submitted_at",
                ])
    return live


def scoreboard(live):
    """The document the scoreboard template and the sync endpoint return."""
    state = live.state or _initial_state(live.sport)
    return {
        "id": live.pk,
        "status": live.status,
        "sport": live.sport,
        "scoring": live.scoring,
        "home": live.home_name,
        "away": live.away_name,
        "home_score": live.home_score,
        "away_score": live.away_score,
        "home_sets": live.home_sets,
        "away_sets": live.away_sets,
        "period": live.period,
        "points": state.get("points", {}),
        "sets": state.get("sets", []),
        "finished": bool(state.get("finished")),
        "updated_at": live.updated_at.isoformat() if live.updated_at else "",
    }


# ---------------------------------------------------------------------------
# Analytics + advisory insights
# ---------------------------------------------------------------------------
def organisation_analytics(organisation):
    from .competition import summary as competition_summary

    tournaments = Tournament.objects.filter(organisation=organisation)
    live_matches = LiveMatch.objects.filter(organisation=organisation)
    competitions = []
    for row in tournaments.order_by("-created_at")[:8]:
        info = competition_summary(row)
        info["name"] = row.name
        competitions.append(info)
    played = sum(row.get("played", 0) for row in competitions)
    pending = sum(row.get("pending", 0) for row in competitions)
    finance = finance_summary(organisation)
    athletes = Athlete.objects.filter(organisation=organisation)
    training = training_summary(organisation)
    welfare = welfare_summary(organisation)
    return {
        "athletes": athletes.count(),
        "active_athletes": athletes.filter(status="active").count(),
        "sports": athletes.values("sport").distinct().count(),
        "competitions": tournaments.count(),
        "published": tournaments.filter(published=True).count(),
        "matches_played": played,
        "results_pending": pending,
        "live_now": live_matches.filter(status="live").count(),
        "income": finance["income"],
        "expense": finance["expense"],
        "balance": finance["balance"],
        "unreconciled": finance["unreconciled"],
        "sessions_30d": training["sessions"],
        "open_welfare": welfare["open"],
        "consent_missing": athletes.filter(status="active").exclude(
            welfare_records__kind="consent", welfare_records__guardian_consent=True,
        ).count(),
        "competitions_rows": competitions,
        "by_sport": list(
            athletes.values("sport").annotate(count=Count("id")).order_by("-count")[:8]
        ),
    }


def advisory_insights(organisation):
    """Rule-based advice from the tenant's own records. Never a decision."""
    insights = []
    finance = finance_summary(organisation)
    welfare = welfare_summary(organisation)
    training = training_summary(organisation)
    athletes = Athlete.objects.filter(organisation=organisation, status="active")

    if finance["unreconciled"]:
        insights.append({
            "tone": "warn",
            "title": f"{finance['unreconciled']} M-Pesa payment(s) not reconciled",
            "detail": "Match confirmation messages to transactions so the balance reflects cash actually received.",
            "panel": "sports_finance",
        })
    if finance["balance"] < 0:
        insights.append({
            "tone": "danger",
            "title": "Sports account is overspent",
            "detail": f"Expenses exceed income by {organisation.currency} {abs(finance['balance']):,.0f}. Review the largest categories before the next trip.",
            "panel": "sports_finance",
        })
    missing = athletes.exclude(
        welfare_records__kind="consent", welfare_records__guardian_consent=True,
    ).count()
    if missing:
        insights.append({
            "tone": "warn",
            "title": f"{missing} active athlete(s) without guardian consent",
            "detail": "Record consent before the next fixture; minors should not compete without it on file.",
            "panel": "training",
        })
    if welfare["open"]:
        insights.append({
            "tone": "warn",
            "title": f"{welfare['open']} open welfare case(s)",
            "detail": "Check return-to-play dates and clear injured athletes before selection.",
            "panel": "training",
        })
    if training["high_week"]:
        insights.append({
            "tone": "info",
            "title": f"{training['high_week']} session(s) above 600 planned load",
            "detail": "High-load weeks should be followed by a lighter session to reduce injury risk.",
            "panel": "training",
        })
    if training["attendance"] is not None and training["attendance"] < 75:
        insights.append({
            "tone": "warn",
            "title": f"Training attendance is {training['attendance']}%",
            "detail": "Below 75% for the last 28 days — follow up with the athletes who missed sessions.",
            "panel": "training",
        })
    from .competition import summary as competition_summary

    pending = sum(
        competition_summary(row).get("pending", 0)
        for row in Tournament.objects.filter(organisation=organisation)
    )
    if pending:
        insights.append({
            "tone": "warn",
            "title": f"{pending} result(s) awaiting approval",
            "detail": "Submitted scores do not reach the official table until a competition admin approves them.",
            "panel": "tournaments",
        })
    unconfirmed = MatchAppointment.objects.filter(
        official__organisation=organisation, status="appointed",
    ).count()
    if unconfirmed:
        insights.append({
            "tone": "info",
            "title": f"{unconfirmed} official appointment(s) unconfirmed",
            "detail": "Confirm referees and scorers before matchday so a fixture is never left uncovered.",
            "panel": "officials",
        })
    if not insights:
        insights.append({
            "tone": "ok",
            "title": "Nothing needs attention",
            "detail": "Consent, welfare, finance and competition approvals are all up to date.",
            "panel": "insights",
        })
    return insights
