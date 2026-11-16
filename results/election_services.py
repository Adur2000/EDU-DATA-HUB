"""Shared election rules used by the admin console and the role portals.

Keeping the position handling in one place means the admin ballot, teacher
portal, student portal and parent portal cannot drift apart: all four use the
same grouping, the same one-vote-per-position rule and the same standings.

A position is either open to the whole school or restricted to one class.
Class-only positions are grouped separately even when two classes use the same
position name (for example, each class electing its own class representative).
"""
from __future__ import annotations

from collections import OrderedDict

from django.db.models import Count

from .models import Candidate, Vote


GENERAL_POSITION = "General"
ALREADY_VOTED = "already_voted"


def position_key(raw) -> str:
    """Normalise a candidate position; blank positions share one ballot."""
    return (raw or "").strip() or GENERAL_POSITION


def _position_filter(position, eligible_class):
    return {
        "position": position_key(position),
        "eligible_class": eligible_class,
    }


def _positions_for(election):
    candidates = list(
        election.candidates.select_related(
            "student", "teacher", "staff", "eligible_class",
        )
        .annotate(vote_count=Count("votes"))
        .order_by("position", "name")
    )
    groups = OrderedDict()
    for candidate in candidates:
        key = (position_key(candidate.position), candidate.eligible_class_id)
        groups.setdefault(key, []).append(candidate)
    return groups


def _voter_filter(voter=None, student=None):
    if student is not None:
        return {"student": student}
    if voter is not None:
        return {"voter": voter}
    return None


def _selected_map(election, voter=None, student=None):
    lookup = _voter_filter(voter=voter, student=student)
    if lookup is None:
        return {}
    rows = Vote.objects.filter(election=election, **lookup)
    return {
        (row.position, row.eligible_class_id): row.candidate_id
        for row in rows
    }


def ballot_positions(election, *, voter=None, student=None):
    """Positions, candidates, live standings and this voter's selections.

    ``eligible`` says whether this particular learner may vote for the
    position. Whole-school positions are open to every learner; class-only
    positions are limited to learners in the selected class.
    """
    selected = _selected_map(election, voter=voter, student=student)
    rows = []
    for (position, class_id), candidates in _positions_for(election).items():
        total = sum(c.vote_count for c in candidates)
        best = max((c.vote_count for c in candidates), default=0)
        for candidate in candidates:
            candidate.is_winner = bool(best and candidate.vote_count == best)
            candidate.share = round(candidate.vote_count / total * 100, 1) if total else 0
            candidate.selected = selected.get((position, class_id)) == candidate.id
        first = candidates[0]
        eligible_class = first.eligible_class
        class_only = first.scope == Candidate.SCOPE_CLASS
        eligible = bool(
            not class_only
            or (
                student is not None
                and class_id is not None
                and student.student_class_id == class_id
            )
        )
        label = position
        if class_only and eligible_class is not None:
            label = f"{position} · {eligible_class}"
        selected_id = selected.get((position, class_id))
        rows.append({
            "name": label,
            "position": position,
            "scope": first.scope,
            "eligible_class": eligible_class,
            "class_only": class_only,
            "eligible": eligible,
            "candidates": candidates,
            "total_votes": total,
            "winners": [c for c in candidates if c.is_winner],
            "selected_candidate_id": selected_id,
            "selected_candidate": next(
                (c for c in candidates if c.id == selected_id), None,
            ),
        })
    return rows


def standings(election):
    """Position-grouped results for the tallying screens."""
    return ballot_positions(election)


def cast_vote(election, position, candidate_id, *, voter=None, student=None,
              cast_by=None, allow_update=True):
    """Record one ballot for one position.

    ``student`` is the authoritative voter for learner ballots, even when a
    teacher or parent is operating the portal. ``voter`` is used for staff and
    other account-level ballots. Portal ballots pass ``allow_update=False`` so
    a second attempt is rejected with ``ALREADY_VOTED`` instead of silently
    changing the first vote. Returns ``(vote, error)``.
    """
    position = position_key(position)
    candidate = Candidate.objects.filter(
        pk=candidate_id, election=election,
    ).select_related("eligible_class").first()
    if candidate is None:
        return None, "That candidate is not part of this election."
    if student is not None and student.school_id != election.school_id:
        return None, "That learner is not part of this election's school."
    if position_key(candidate.position) != position:
        return None, "That candidate is standing for a different position."
    if candidate.scope == Candidate.SCOPE_CLASS:
        if candidate.eligible_class_id is None:
            return None, "This position has not been assigned to a class."
        if student is None or student.student_class_id != candidate.eligible_class_id:
            return None, (
                f"{position} is open only to learners in "
                f"{candidate.eligible_class}."
            )
    if voter is not None and candidate.scope == Candidate.SCOPE_CLASS:
        return None, "Class positions are voted by the class's learners."

    lookup = {
        "election": election,
        **_position_filter(position, candidate.eligible_class),
    }
    if student is not None:
        lookup["student"] = student
    elif voter is not None:
        lookup["voter"] = voter
    else:
        return None, "No voter was identified for this ballot."

    existing = Vote.objects.filter(**lookup).first()
    if existing is not None and not allow_update:
        return existing, ALREADY_VOTED

    defaults = {
        "candidate": candidate,
        "cast_by": cast_by or voter,
        "student": student,
        "voter": voter if student is None else None,
    }
    if existing is not None:
        for field, value in defaults.items():
            setattr(existing, field, value)
        existing.save(update_fields=list(defaults))
        return existing, None

    # ``lookup`` already carries the voter/student key, so only add the
    # remaining ballot values when creating the first vote.
    vote = Vote.objects.create(
        **lookup,
        candidate=defaults["candidate"],
        cast_by=defaults["cast_by"],
    )
    return vote, None


def cast_from_request(request, election, *, voter=None, student=None,
                      cast_by=None, allow_update=True):
    """Read a posted position ballot, with legacy ``candidate_id`` support."""
    candidate_id = request.POST.get("candidate_id")
    position = request.POST.get("position")
    if not position and candidate_id:
        candidate = Candidate.objects.filter(
            pk=candidate_id, election=election,
        ).first()
        position = position_key(candidate.position) if candidate else ""
    return cast_vote(
        election, position, candidate_id,
        voter=voter, student=student, cast_by=cast_by,
        allow_update=allow_update,
    )
