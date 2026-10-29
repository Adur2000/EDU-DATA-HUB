"""Suggestions & Feedback — one shared workflow.

The Teacher Portal, the Parent Portal and the HR & Payroll inbox all talk to
this module, so there is exactly one authoritative ``SuggestionFeedback``
record per submission and one reference number across every surface.

Design rules enforced here (not in templates):

* Internal notes live in ``FeedbackNote`` and are never returned to a portal.
* A portal only ever sees its own rows (school + submitter scoping).
* Every significant action writes a ``FeedbackEvent`` **and** an audit row.
* Notifications carry the reference, category and status only — never the
  description, never an internal note — and are deduplicated by message so a
  retried request cannot double-post.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .audit import EVENT_TYPE_CREATE, EVENT_TYPE_UPDATE, log_event
from .models import (
    FeedbackEvent,
    FeedbackSettings,
    Notification,
    SuggestionFeedback,
    StaffRecord,
)

User = get_user_model()

#: Statuses that count as "still open" for dashboards and overdue checks.
OPEN_STATUSES = ("new", "in_review", "awaiting_info", "escalated")

#: Event actions a portal submitter is allowed to see in their history.
#: Reassignment / internal classification events stay HR-only.
PORTAL_VISIBLE_EVENTS = (
    "created",
    "status_changed",
    "clarification_requested",
    "responded",
    "resolved",
    "closed",
    "reopened",
)

STATUS_LABELS = dict(SuggestionFeedback.STATUSES)
PRIORITY_LABELS = dict(SuggestionFeedback.PRIORITIES)
SOURCE_LABELS = dict(SuggestionFeedback.SOURCES)
KIND_LABELS = dict(SuggestionFeedback._meta.get_field("kind").choices)


# ───────────────────────────────────────────────────────────────────────────
# Settings
# ───────────────────────────────────────────────────────────────────────────
def settings_for(school):
    """Per-school feedback configuration (created on first use)."""
    if school is None:
        return None
    obj, _created = FeedbackSettings.objects.get_or_create(school=school)
    return obj


def _due_datetime(school):
    cfg = settings_for(school)
    days = cfg.response_days if cfg else 7
    return timezone.now() + timedelta(days=max(int(days or 7), 1))


# ───────────────────────────────────────────────────────────────────────────
# Authorisation helpers
# ───────────────────────────────────────────────────────────────────────────
def eligible_officers(school):
    """Users who may be assigned a submission in this school.

    Uses the existing permission architecture: school admins, plus teachers
    and staff explicitly granted ``can_manage_hr``. Never crosses schools and
    never offers Control-Tower superusers (separation of duties).
    """
    if school is None:
        return User.objects.none()
    return (
        User.objects.filter(is_active=True)
        # Membership is anchored on the user's own school. A ``SchoolAdmin``
        # profile row alone is NOT proof of membership: the post_save signal
        # back-fills it with ``School.objects.first()`` for users created
        # before they were placed in a school, so a stale profile could
        # otherwise grant an officer role in another school. The profile only
        # counts when the user's own school is unset (legacy admin accounts).
        .filter(
            Q(school=school)
            | Q(school__isnull=True, schooladmin__school=school)
        )
        .filter(
            Q(role__in=("admin", "ceo", "super_admin"))
            | Q(schooladmin__school=school)
            | Q(teacher__school=school, teacher__teacherpermission__can_manage_hr=True)
            | Q(
                staff_record__school=school,
                staff_record__staffpermission__can_manage_hr=True,
            )
        )
        .distinct()
        .order_by("first_name", "username")
    )


def is_officer(user, school=None):
    """True when ``user`` may act on submissions (server-side check)."""
    from .views import has_perm_flag

    if user is None or not user.is_authenticated:
        return False
    if not has_perm_flag(user, "can_manage_hr"):
        return False
    if school is not None and getattr(user, "is_superuser", False):
        return False
    if school is None:
        return True
    return eligible_officers(school).filter(pk=user.pk).exists()


def _valid_assignee(school, officer):
    """An assignee must be a member of the same school and HR-authorised."""
    if officer is None or school is None:
        return False
    if officer.pk is None:
        return False
    return eligible_officers(school).filter(pk=officer.pk).exists()


def can_see_full(user, submission):
    """Server-side gate for HR-only content (internal notes, hidden replies)."""
    if user is None or not user.is_authenticated:
        return False
    if submission.school_id and getattr(user, "school_id", None) != submission.school_id:
        # Superusers / control tower still need a school match rule: HR
        # confidentiality is per school, so no automatic cross-school read.
        if not getattr(user, "is_superuser", False):
            return False
    if submission.submitted_by_id == user.pk:
        return False  # a submitter never sees internals, even if also HR
    return is_officer(user, submission.school)


# ───────────────────────────────────────────────────────────────────────────
# Events + notifications
# ───────────────────────────────────────────────────────────────────────────
def record_event(submission, actor, action, *, from_value="", to_value="",
                 reason="", request=None, action_type=EVENT_TYPE_UPDATE):
    """Append to the submission's history and to the system audit trail."""
    event = FeedbackEvent.objects.create(
        submission=submission,
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        action=action,
        from_value=str(from_value or "")[:200],
        to_value=str(to_value or "")[:200],
        reason=str(reason or ""),
    )
    log_event(
        actor,
        submission.school,
        f"{submission.reference}: {action}"
        + (f" → {to_value}" if to_value else ""),
        action_type=action_type,
        module="hr",
        model_name="SuggestionFeedback",
        object_id=submission.pk,
        details=(reason or "")[:200],
        request=request,
    )
    return event


def notify(school, actor, message, *, dedup=True):
    """Post one in-app notification (deduplicated so retries never double-post)."""
    if school is None or not message:
        return None
    if dedup and Notification.objects.filter(school=school, message=message).exists():
        return None
    return Notification.objects.create(
        school=school,
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        message=message[:500],
    )


# ───────────────────────────────────────────────────────────────────────────
# Creation
# ───────────────────────────────────────────────────────────────────────────
def _next_reference(school, year):
    prefix = f"SUG-{year}-"
    base = SuggestionFeedback.objects.filter(
        school=school, reference__startswith=prefix
    ).count()
    for offset in range(base + 1, base + 40):
        ref = f"{prefix}{offset:04d}"
        if not SuggestionFeedback.objects.filter(
            school=school, reference=ref
        ).exists():
            return ref
    return f"{prefix}{uuid.uuid4().hex[:6].upper()}"


def create_submission(*, school, submitter_type, source_portal, title,
                      description, submitted_by=None, category="",
                      attachment=None, related_child=None, related_class=None,
                      related_department=None, wants_confidential=False,
                      sensitivity="general", kind="suggestion", request=None):
    """Create the single authoritative record for a portal submission.

    Returns the ``SuggestionFeedback``. Raises ``ValueError`` on invalid input
    so the calling view can show a form error instead of storing junk.
    """
    title = (title or "").strip()
    description = (description or "").strip()
    if not title or not description:
        raise ValueError("A title and a description are required.")
    if len(title) > 200:
        raise ValueError("Keep the title under 200 characters.")
    if school is None:
        raise ValueError("Your account is not linked to a school.")
    if kind not in KIND_LABELS:
        kind = "suggestion"

    cfg = settings_for(school)
    if source_portal == "parent_portal":
        allowed = cfg.parent_category_list
    elif source_portal in ("teacher_portal", "staff_portal"):
        allowed = cfg.teacher_category_list
    else:
        allowed = None
    if allowed is not None and category and category not in allowed:
        raise ValueError("That category is not offered by this school.")
    if not allowed or not category:
        category = category or (allowed[0] if allowed else "Other")

    # A confidential/sensitive classification is HR's call, never the
    # submitter's — asking only flags the submission for early review.
    if wants_confidential and sensitivity == "general":
        sensitivity = "confidential"

    year = timezone.now().year
    payload = dict(
        school=school,
        submitted_by=submitted_by
        if getattr(submitted_by, "is_authenticated", False) else None,
        submitter_type=submitter_type,
        source_portal=source_portal,
        kind=kind,
        category=category,
        title=title,
        description=description,
        attachment=attachment,
        related_child=related_child,
        related_class=related_class,
        related_department=related_department,
        wants_confidential=bool(wants_confidential),
        sensitivity=sensitivity,
        due_at=_due_datetime(school),
    )

    submission = None
    for _attempt in range(3):
        payload["reference"] = _next_reference(school, year)
        try:
            with transaction.atomic():
                submission = SuggestionFeedback.objects.create(**payload)
            break
        except IntegrityError:
            submission = None
    if submission is None:
        raise ValueError("Could not allocate a reference number, please retry.")

    record_event(
        submission, submitted_by, "created",
        to_value=submission.get_status_display(),
        request=request, action_type=EVENT_TYPE_CREATE,
    )
    # Configured routing rule for this category → pick it up automatically.
    try:
        cfg = settings_for(school)
        officer_pk = cfg.officer_for(submission.category) if cfg else None
        if officer_pk:
            officer = User.objects.filter(pk=officer_pk).first()
            if officer and _valid_assignee(school, officer):
                assign(submission, officer, officer, request=request)
    except Exception:
        pass  # routing must never block a submission
    # Reference + category + source only: the description may be sensitive.
    notify(
        school, submitted_by,
        f"📨 {submission.reference} received ({submission.category}) via "
        f"{submission.get_source_portal_display()}.",
    )
    return submission


# ───────────────────────────────────────────────────────────────────────────
# Workflow actions (all school-scoped by the caller)
# ───────────────────────────────────────────────────────────────────────────
def assign(submission, officer, actor, *, reason="", request=None):
    """Assign or reassign. Requires a reason when moving an existing officer."""
    if not _valid_assignee(submission.school, officer):
        raise ValueError("That user is not an authorised HR officer for this school.")
    previous = submission.assigned_to
    if previous_id := (previous.pk if previous else None):
        if previous_id == officer.pk:
            return submission
        if not str(reason or "").strip():
            raise ValueError("A reassignment reason is required.")
    submission.assigned_to = officer
    if submission.status == "new":
        submission.status = "in_review"
    submission.save(update_fields=["assigned_to", "status", "updated_at"])

    record_event(
        submission, actor, "reassigned" if previous else "assigned",
        from_value=(previous.get_full_name() or previous.username) if previous else "",
        to_value=officer.get_full_name() or officer.username,
        reason=reason or "", request=request,
    )
    notify(
        submission.school, actor,
        f"📨 {submission.reference} assigned to "
        f"{officer.get_full_name() or officer.username}.",
    )
    return submission


def set_status(submission, status, actor, *, reason="", request=None):
    if status not in STATUS_LABELS:
        raise ValueError("Unknown status.")
    previous = submission.status
    if previous == status:
        return submission
    submission.status = status
    if status in ("resolved", "closed"):
        submission.resolved_at = timezone.now()
    elif status in ("new", "in_review", "awaiting_info", "escalated"):
        submission.resolved_at = None
    submission.save(
        update_fields=["status", "resolved_at", "updated_at"]
    )
    record_event(
        submission, actor, "status_changed",
        from_value=STATUS_LABELS[previous], to_value=STATUS_LABELS[status],
        reason=reason or "", request=request,
    )
    notify(
        submission.school, actor,
        f"{submission.reference} status changed to {STATUS_LABELS[status]}.",
    )
    return submission


def set_priority(submission, priority, actor, *, request=None):
    if priority not in PRIORITY_LABELS:
        raise ValueError("Unknown priority.")
    previous = submission.priority
    if previous == priority:
        return submission
    submission.priority = priority
    submission.save(update_fields=["priority", "updated_at"])
    record_event(
        submission, actor, "priority_changed",
        from_value=PRIORITY_LABELS[previous], to_value=PRIORITY_LABELS[priority],
        request=request,
    )
    return submission


def set_category(submission, category, actor, *, request=None):
    category = (category or "").strip()
    if not category or category == submission.category:
        return submission
    previous = submission.category
    submission.category = category[:80]
    submission.save(update_fields=["category", "updated_at"])
    record_event(
        submission, actor, "recategorised",
        from_value=previous, to_value=submission.category, request=request,
    )
    return submission


def request_clarification(submission, actor, question, *, request=None):
    question = (question or "").strip()
    if not question:
        raise ValueError("Explain what information you need.")
    submission.status = "awaiting_info"
    submission.save(update_fields=["status", "updated_at"])
    record_event(
        submission, actor, "clarification_requested",
        to_value=STATUS_LABELS["awaiting_info"], reason=question, request=request,
    )
    notify(
        submission.school, actor,
        f"✉️ {submission.reference} is awaiting more information.",
    )
    return submission


def add_internal_note(submission, actor, body, *, request=None):
    body = (body or "").strip()
    if not body:
        raise ValueError("The note is empty.")
    from .models import FeedbackNote

    note = FeedbackNote.objects.create(
        submission=submission,
        author=actor if getattr(actor, "is_authenticated", False) else None,
        body=body,
    )
    record_event(
        submission, actor, "note_added",
        request=request, action_type=EVENT_TYPE_CREATE,
    )
    return note


def respond(submission, actor, text, *, visibility="full", request=None):
    text = (text or "").strip()
    if not text:
        raise ValueError("Write a response before sending.")
    if visibility not in dict(SuggestionFeedback.VISIBILITIES):
        visibility = "full"
    submission.response = text
    submission.response_visibility = visibility
    submission.responded_by = (
        actor if getattr(actor, "is_authenticated", False) else None
    )
    submission.responded_at = timezone.now()
    if submission.status in ("new", "awaiting_info"):
        submission.status = "in_review"
    submission.save(
        update_fields=[
            "response", "response_visibility", "responded_by", "responded_at",
            "status", "updated_at",
        ]
    )
    record_event(submission, actor, "responded", request=request)
    notify(
        submission.school, actor,
        f"✉️ {submission.reference} has an HR response.",
    )
    return submission


def resolve(submission, actor, summary, *, request=None):
    summary = (summary or "").strip()
    if not summary:
        raise ValueError("A resolution summary is required.")
    submission.resolution_summary = summary
    submission.status = "resolved"
    submission.resolved_at = timezone.now()
    submission.save(
        update_fields=["resolution_summary", "status", "resolved_at", "updated_at"]
    )
    record_event(
        submission, actor, "resolved",
        from_value="", to_value=STATUS_LABELS["resolved"],
        reason=summary, request=request,
    )
    notify(
        submission.school, actor,
        f"✅ {submission.reference} resolved.",
    )
    return submission


def reopen(submission, actor, reason, *, request=None):
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("A reason is required to reopen a submission.")
    previous = submission.status
    submission.status = "in_review"
    submission.resolved_at = None
    submission.save(update_fields=["status", "resolved_at", "updated_at"])
    record_event(
        submission, actor, "reopened",
        from_value=STATUS_LABELS.get(previous, previous),
        to_value=STATUS_LABELS["in_review"], reason=reason, request=request,
    )
    notify(submission.school, actor, f"{submission.reference} reopened.")
    return submission


# ───────────────────────────────────────────────────────────────────────────
# Portal-facing projections
# ───────────────────────────────────────────────────────────────────────────
def portal_visible_events(submission):
    """History a submitter may read — filtered action allowlist, no internals."""
    return [
        e for e in submission.events.select_related("actor")
        if e.action in PORTAL_VISIBLE_EVENTS
    ]


def portal_response_text(submission, *, school_settings=None):
    """The reply text a submitter is allowed to read (may be empty)."""
    cfg = school_settings or settings_for(submission.school)
    visibility = submission.response_visibility
    if visibility == "none":
        return ""
    if visibility == "summary_only":
        return ""
    if not cfg or not cfg.parent_see_response:
        # Institution switched responses off for parents: the submitter still
        # gets status, never the text.
        if submission.submitter_type == "parent":
            return ""
    return submission.response or ""


def portal_rows(user, *, source_portal=None):
    """The submitter's own submissions, decorated for a portal template:
    visible response text, portal-safe history, seen flag. No HR internals.
    """
    if user is None or not user.is_authenticated:
        return []
    cfg = settings_for(getattr(user, "school", None))
    qs = SuggestionFeedback.objects.filter(
        submitted_by=user
    ).select_related("related_child", "assigned_to", "responded_by")
    if source_portal:
        qs = qs.filter(source_portal=source_portal)
    rows = []
    for sub in qs.order_by("-created_at")[:50]:
        rows.append({
            "obj": sub,
            "response_text": portal_response_text(sub, school_settings=cfg),
            "events": portal_visible_events(sub),
            "unread": bool(
                sub.responded_at
                and (sub.submitter_seen_at is None
                     or sub.responded_at > sub.submitter_seen_at)
            ),
        })
    return rows


def unread_responses(user):
    """HR replies the submitter has not opened yet (real records only)."""
    if user is None or not user.is_authenticated:
        return 0
    qs = SuggestionFeedback.objects.filter(
        submitted_by=user, responded_at__isnull=False
    )
    unread = 0
    for sub in qs:
        if sub.submitter_seen_at is None or sub.responded_at > sub.submitter_seen_at:
            unread += 1
    return unread


def mark_seen(user):
    """Called when the submitter opens their feedback page (portal-side only)."""
    if user is None or not user.is_authenticated:
        return 0
    now = timezone.now()
    changed = 0
    for sub in SuggestionFeedback.objects.filter(
        submitted_by=user, responded_at__isnull=False
    ):
        if sub.submitter_seen_at is None or sub.responded_at > sub.submitter_seen_at:
            sub.submitter_seen_at = now
            sub.save(update_fields=["submitter_seen_at"])
            changed += 1
    return changed


def status_summary(school, *, submitted_by=None, source_portal=None):
    """Real counts for a portal dashboard card (no fabricated statistics)."""
    qs = SuggestionFeedback.objects.filter(school=school)
    if submitted_by is not None:
        qs = qs.filter(submitted_by=submitted_by)
    if source_portal:
        qs = qs.filter(source_portal=source_portal)
    return {
        "total": qs.count(),
        "open": qs.filter(status__in=OPEN_STATUSES).count(),
        "awaiting": qs.filter(status="awaiting_info").count(),
        "resolved": qs.filter(status__in=("resolved", "closed")).count(),
        "with_response": qs.exclude(response="").filter(
            responded_at__isnull=False
        ).count(),
        "unread": unread_responses(submitted_by) if submitted_by is not None else 0,
        "recent": list(qs.order_by("-created_at")[:5]),
    }


def hr_inbox_stats(school, queryset=None):
    """Inbox headline figures — every number straight from the table.

    One aggregate query (the dashboard previously issued one COUNT per
    figure — eight queries on every HR page load).
    """
    from django.db.models import Count, Q

    qs = queryset if queryset is not None else SuggestionFeedback.objects.filter(
        school=school
    )
    now = timezone.now()
    open_q = ~Q(status__in=("resolved", "closed"))
    agg = qs.aggregate(
        total=Count("id"),
        new=Count("id", filter=Q(status="new")),
        unassigned=Count(
            "id", filter=Q(assigned_to__isnull=True) & open_q),
        in_review=Count("id", filter=Q(status="in_review")),
        awaiting_info=Count("id", filter=Q(status="awaiting_info")),
        escalated=Count("id", filter=Q(status="escalated")),
        resolved=Count("id", filter=Q(status__in=("resolved", "closed"))),
        overdue=Count("id", filter=Q(due_at__lt=now) & open_q),
    )
    return agg


def staff_of_school(school):
    """Staff roster for the 'related department' choices (school-scoped)."""
    if school is None:
        return StaffRecord.objects.none()
    return StaffRecord.objects.filter(school=school).order_by("name")