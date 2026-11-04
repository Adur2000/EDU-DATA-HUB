"""Online sitting rules for tuition assessments.

One place owns the four things a paper needs at runtime:

* **Timing** — a sitting is timed from the server's ``started_at`` and gets
  ``duration_minutes + extra_minutes``; an untimed paper never expires. The
  deadline is always recalculated here, never trusted from the browser.
* **Sequencing** — only the first unanswered question is open. Answering it
  unlocks the next; a student cannot read or answer ahead of that point and
  cannot go back to change a locked answer.
* **Marking** — multiple-choice compares the chosen letter, written answers
  compare the normalised text against the expected answer. The tutor can
  still override any score from the Assessment Room.
* **Outcome** — a submission past the full deadline is refused and the
  attempt is closed as expired, so nothing is accepted after time is up.

Nothing in this module reads request data: callers pass the attempt, the
assessment and the student they already authorised.
"""

import re
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import (
    TuitionAssessmentAttempt,
    TuitionAssessmentResponse,
    TuitionStudentResult,
)

_WS = re.compile(r"\s+")


def normalise(value):
    """Comparison form for written answers.

    Trimmed, single-spaced, caseless, and with the formula notation's ``_`` /
    ``^`` markers dropped — so a student typing ``h2o`` matches an expected
    ``H_2O``, while any other difference still counts against them.
    """
    text = _WS.sub(" ", (value or "").strip()).casefold()
    return text.replace("_", "").replace("^", "")


def deadline_for(assessment, started_at):
    """Hard stop for a sitting, or ``None`` for an untimed paper."""
    if not assessment.is_timed:
        return None
    return started_at + timedelta(minutes=assessment.total_allowed_minutes)


def remaining_seconds(attempt, now=None):
    """Seconds left on the clock, or ``None`` when the paper is untimed."""
    if attempt.expires_at is None:
        return None
    now = now or timezone.now()
    return max(0, int((attempt.expires_at - now).total_seconds()))


def is_expired(attempt, now=None):
    """True once the full duration *and* the extra time have elapsed."""
    if attempt.expires_at is None:
        return False
    return (now or timezone.now()) >= attempt.expires_at


def sync_attempt(attempt):
    """Close a sitting that has run out of time. Returns the attempt.

    Called before every read and write so a student who leaves the tab open
    cannot come back later and submit a paper the clock has already closed.
    """
    if attempt.status == "in_progress" and is_expired(attempt):
        attempt.status = "expired"
        attempt.submitted_at = timezone.now()
        attempt.save(update_fields=["status", "submitted_at"])
    return attempt


def answered_questions(attempt):
    return set(attempt.responses.values_list("question_id", flat=True))


def current_question(questions, attempt):
    """The one question the student may work on, or ``None`` when done."""
    answered = answered_questions(attempt)
    for question in questions:
        if question.pk not in answered:
            return question
    return None


def progress(questions, attempt):
    total = len(questions)
    done = len(answered_questions(attempt) & {q.pk for q in questions})
    return {
        "done": done,
        "total": total,
        "current_number": min(done + 1, total) if total else 0,
        "percent": round(done / total * 100) if total else 0,
    }


def mark(question, choice="", answer_text=""):
    """Award marks for one answer. Returns ``(is_correct, awarded)``."""
    expected = (question.correct_answer or "").strip()
    if question.question_type == "mcq":
        correct = bool(expected) and (choice or "").strip().upper() == expected.upper()
    else:
        correct = bool(normalise(expected)) and normalise(answer_text) == normalise(expected)
    return correct, (Decimal(question.marks) if correct else Decimal("0"))


@transaction.atomic
def record_response(attempt, question, choice="", answer_text=""):
    """Save (or overwrite) the answer to the open question.

    The caller has already proved the question is the unlocked one and that
    the clock has not run out.
    """
    correct, awarded = mark(question, choice, answer_text)
    response, _ = TuitionAssessmentResponse.objects.update_or_create(
        attempt=attempt, question=question,
        defaults={
            "choice": (choice or "").strip().upper()[:1],
            "answer_text": (answer_text or "").strip(),
            "is_correct": correct,
            "awarded": awarded,
        },
    )
    return response


@transaction.atomic
def submit(attempt, questions):
    """Close the sitting, mark it, and publish the student's result."""
    total = sum(q.marks for q in questions)
    awarded = sum((r.awarded for r in attempt.responses.all()), Decimal("0"))

    attempt.status = "submitted"
    attempt.submitted_at = timezone.now()
    attempt.score = awarded
    attempt.total_marks = total
    attempt.save(update_fields=["status", "submitted_at", "score", "total_marks"])

    TuitionStudentResult.objects.update_or_create(
        assessment=attempt.assessment, student=attempt.student,
        defaults={"score": awarded, "is_absent": False},
    )
    return attempt


def reschedule_attempts(assessment):
    """Re-base every unfinished sitting on the assessment's current rules.

    The tutor or admin may change the time allowed at any point — before the
    paper opens, while students are sitting it, or after the clock ran out.
    Unfinished sittings are measured again from the moment each student
    actually started, so an extension takes effect immediately; a sitting
    whose new window has not yet passed is reopened (it only ever closed
    because the old, shorter window expired). Submitted papers are never
    touched, and their published results stand.

    Returns the number of sittings that changed.
    """
    now = timezone.now()
    changed = 0
    for attempt in TuitionAssessmentAttempt.objects.filter(
            assessment=assessment, status__in=["in_progress", "expired"]):
        deadline = deadline_for(assessment, attempt.started_at)
        reopen = attempt.status == "expired" and (
            deadline is None or deadline > now)
        if attempt.expires_at == deadline and not reopen:
            continue
        attempt.expires_at = deadline
        if reopen:
            attempt.status = "in_progress"
            attempt.submitted_at = None
        attempt.save(update_fields=["expires_at", "status", "submitted_at"])
        changed += 1
    return changed


def start_attempt(assessment, student):
    """Open (or resume) this student's sitting, fixing the deadline once."""
    attempt = TuitionAssessmentAttempt.objects.filter(
        assessment=assessment, student=student).first()
    if attempt is not None:
        return sync_attempt(attempt)
    attempt = TuitionAssessmentAttempt.objects.create(
        assessment=assessment, student=student,
        expires_at=deadline_for(assessment, timezone.now()),
    )
    return attempt
