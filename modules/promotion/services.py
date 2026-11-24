"""Promotion rules, previews and the apply workflow.

The rules live here so the dashboard, the batch screen and any future API
enforce the same thing:

* a learner is never created — only an existing ``results.Student`` moves;
* nothing is applied until a batch is explicitly approved **and** applied;
* previous placements are closed, never deleted, and historical results,
  attendance and fees are never rewritten;
* schools configure the window, the class order and whether approval is
  required on their own :class:`~modules.promotion.models.PromotionPeriod`.
"""

import re
from collections import OrderedDict
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from .models import (
    BATCH_APPLIED,
    BATCH_APPROVED,
    BATCH_CANCELLED,
    BATCH_DRAFT,
    BATCH_PENDING,
    OUTCOME_CHOICES,
    OUTCOME_EXCEPTIONAL,
    OUTCOME_GRADUATE,
    OUTCOME_PENDING_REVIEW,
    OUTCOME_PROMOTE,
    OUTCOME_RETAIN,
    PromotionBatch,
    PromotionEvent,
    PromotionRecord,
    StudentClassPlacement,
)

OUTCOMES = {key for key, _label in OUTCOME_CHOICES}
FINAL_OUTCOMES = {OUTCOME_GRADUATE, OUTCOME_PENDING_REVIEW}


class PromotionError(Exception):
    """A rule stopped the requested promotion action."""


# ---------------------------------------------------------------------------
# Class progression
# ---------------------------------------------------------------------------
_NAMED_LEVEL = re.compile(r"(?:grade|form|class|std|standard)\s*(\d{1,2})", re.I)
_PP_LEVEL = re.compile(r"\bpp\s*([12])\b", re.I)
_FAMILY_RANK = {"pp": 0, "pre": 0, "grade": 1, "form": 2, "class": 3, "std": 4,
                "standard": 4}


def level_key(name):
    """Sort key inferred from a class name, used when a school has not set an
    explicit progression order. ``Grade 7`` sorts before ``Grade 8``,
    ``PP2`` before ``Grade 1`` and ``Form 1`` follows ``Form 2``'s family."""
    text = (name or "").strip().lower()
    pp = _PP_LEVEL.search(text)
    if pp:
        return (0, "pp", int(pp.group(1)), text)
    named = _NAMED_LEVEL.search(text)
    if named:
        family = re.match(r"[a-z]+", named.group(0)).group(0).lower()
        return (1, family, int(named.group(1)), text)
    digits = re.search(r"(\d{1,2})", text)
    if digits:
        return (2, "number", int(digits.group(1)), text)
    return (3, text, 0, text)


def ordered_levels(school):
    """Groups of classes, one group per level, in progression order.

    A school can set ``SchoolClass.promotion_order`` to control the order
    exactly (the periods screen edits it). Without it, the order is inferred
    from the class names.
    """
    from results.models import SchoolClass

    classes = list(
        SchoolClass.objects.filter(school=school)
        .select_related("stream")
        .order_by("name")
    )
    groups = OrderedDict()
    if classes and all(c.promotion_order is not None for c in classes):
        for klass in sorted(
            classes,
            key=lambda c: (c.promotion_order, c.name, c.pk),
        ):
            groups.setdefault(klass.promotion_order, []).append(klass)
        return list(groups.values())
    for klass in sorted(classes, key=lambda c: (level_key(c.name), c.name, c.pk)):
        groups.setdefault(level_key(klass.name), []).append(klass)
    return list(groups.values())


def next_class(school, klass):
    """Return ``{target, requires_placement, final}`` for one class.

    ``target`` is a ``SchoolClass`` when the next level has exactly one class
    or a class in the same stream. When the next level has several streams and
    none match, the decision is returned as requiring an explicit placement,
    which is how stream redistribution stays a human choice.
    """
    if klass is None:
        return {"target": None, "requires_placement": True, "final": False}
    levels = ordered_levels(school)
    current = next(
        (i for i, group in enumerate(levels)
         if any(c.pk == klass.pk for c in group)),
        None,
    )
    if current is None or current + 1 >= len(levels):
        return {"target": None, "requires_placement": False, "final": True}
    following = levels[current + 1]
    if len(following) == 1:
        return {"target": following[0], "requires_placement": False, "final": False}
    if klass.stream_id:
        same_stream = next(
            (c for c in following if c.stream_id == klass.stream_id), None)
        if same_stream is not None:
            return {"target": same_stream, "requires_placement": False,
                    "final": False}
    return {"target": None, "requires_placement": True, "final": False}


def progression_rows(school):
    """Classes in order with their next step, for the config screen."""
    rows = []
    levels = ordered_levels(school)
    for group in levels:
        for klass in group:
            step = next_class(school, klass)
            rows.append({
                "klass": klass,
                "next": step["target"],
                "final": step["final"],
                "requires_placement": step["requires_placement"],
            })
    return rows


# ---------------------------------------------------------------------------
# Learner facts used by the preview
# ---------------------------------------------------------------------------
def outstanding_balance(student):
    from results.models import Invoice

    total = (Invoice.objects.filter(student=student, balance__gt=0)
             .aggregate(total=Sum("balance"))["total"])
    return Decimal(total or 0)


def retention_count(student):
    return PromotionRecord.objects.filter(
        student=student, outcome=OUTCOME_RETAIN, status="applied",
    ).count()


def current_placement(student):
    return (StudentClassPlacement.objects
            .filter(student=student, is_current=True)
            .select_related("school_class", "stream", "academic_year")
            .first())


def placement_history(student):
    return (StudentClassPlacement.objects.filter(student=student)
            .select_related("school_class", "stream", "academic_year")
            .order_by("-started_on", "-id"))


def ensure_current_placement(student, academic_year=None, actor=None,
                             source="enrolment", note=""):
    """Create the baseline placement for a learner who has none yet.

    Existing placements are never modified here; the caller closes the
    current one before opening the next.
    """
    existing = current_placement(student)
    if existing is not None:
        return existing
    if student.student_class_id is None:
        return None
    return StudentClassPlacement.objects.create(
        school=student.school,
        student=student,
        school_class=student.student_class,
        stream=getattr(student.student_class, "stream", None),
        academic_year=academic_year,
        source=source,
        started_on=timezone.localdate(),
        is_current=True,
        note=note[:255],
        created_by=actor if getattr(actor, "pk", None) else None,
    )


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------
def build_preview(period, source_class=None):
    """Every active learner with a suggested next step, without writing."""
    from results.models import Invoice, Student

    school = period.school
    students = (Student.objects.filter(school=school, enrolment_state="active")
                .select_related("student_class", "student_class__stream")
                .order_by("student_class__name", "name"))
    if source_class is not None:
        students = students.filter(student_class=source_class)

    student_ids = list(students.values_list("id", flat=True))
    balances = dict(
        Invoice.objects.filter(student_id__in=student_ids, balance__gt=0)
        .values("student_id").annotate(total=Sum("balance"))
        .values_list("student_id", "total")
    )
    retentions = {}
    for row in (PromotionRecord.objects.filter(
            student_id__in=student_ids, outcome=OUTCOME_RETAIN, status="applied",
    ).values("student_id")):
        retentions[row["student_id"]] = retentions.get(row["student_id"], 0) + 1

    placed = set()
    if period.to_academic_year_id:
        placed = set(StudentClassPlacement.objects.filter(
            school=school,
            academic_year=period.to_academic_year,
            is_current=True,
        ).values_list("student_id", flat=True))
    recorded = set()
    if period.pk:
        recorded = set(PromotionRecord.objects.filter(
            batch__period=period,
            batch__status__in=[BATCH_APPROVED, BATCH_APPLIED],
        ).values_list("student_id", flat=True))

    rows = []
    for student in students:
        from_class = student.student_class
        step = next_class(school, from_class) if from_class else {
            "target": None, "requires_placement": True, "final": False}
        balance = Decimal(balances.get(student.pk) or 0)
        repeats = retentions.get(student.pk, 0)
        eligible = True
        reasons = []
        if from_class is None:
            eligible = False
            reasons.append("No class on the register — place the learner first.")
        if student.pk in placed or student.pk in recorded:
            # Already transitioned for this period — offering them again would
            # risk a second promotion, so they leave the preview entirely.
            continue
        if period.block_on_arrears and balance > 0:
            reasons.append(f"Outstanding balance {balance:,.2f}.")
        if repeats >= period.max_retention_years:
            reasons.append(
                f"Retained {repeats} time(s) — review before retaining again.")

        if step["final"]:
            suggested_outcome = OUTCOME_PENDING_REVIEW
        elif step["requires_placement"]:
            suggested_outcome = OUTCOME_PROMOTE
        else:
            suggested_outcome = OUTCOME_PROMOTE
        rows.append({
            "student": student,
            "from_class": from_class,
            "from_stream": getattr(from_class, "stream", None),
            "suggested_class": step["target"],
            "suggested_outcome": suggested_outcome,
            "final": step["final"],
            "requires_placement": step["requires_placement"],
            "retention_count": repeats,
            "balance": balance,
            "eligible": eligible,
            "reasons": reasons,
            "already_placed": student.pk in placed,
        })
    return rows


def preview_summary(rows):
    return {
        "total": len(rows),
        "eligible": sum(1 for row in rows if row["eligible"]),
        "blocked": sum(1 for row in rows if not row["eligible"]),
        "needs_placement": sum(
            1 for row in rows if row["eligible"] and row["requires_placement"]),
        "final_class": sum(1 for row in rows if row["eligible"] and row["final"]),
        "arrears": sum(
            1 for row in rows if row["eligible"] and row["balance"] > 0),
        "retained": sum(
            1 for row in rows if row["eligible"] and row["retention_count"]),
    }


# ---------------------------------------------------------------------------
# Batch workflow
# ---------------------------------------------------------------------------
def _audit(actor, student, action, before, after, note=""):
    from results.models import AuditLog

    try:
        AuditLog.objects.create(
            user=actor if getattr(actor, "pk", None) else None,
            school=student.school,
            action=action,
            action_type="update",
            action_details=(f"{student.name} ({student.student_id}): {note}")[:255],
            model_name="Student",
            object_id=str(student.pk),
            before=before,
            after=after,
            module="promotion",
            actor_role=(getattr(actor, "role", "") or "")[:20],
            url_name="module_promotion:batch_detail",
        )
    except Exception:
        # An audit failure must never undo a completed transition.
        pass


def _event(batch, kind, actor=None, note="", record=None):
    return PromotionEvent.objects.create(
        batch=batch, record=record, kind=kind, note=note,
        actor=actor if getattr(actor, "pk", None) else None,
    )


def _reference(school):
    year = timezone.localdate().year
    base = f"PR-{year}-"
    last = (PromotionBatch.objects.filter(
        school=school, reference__startswith=base,
    ).order_by("-id").first())
    sequence = 1
    if last is not None:
        tail = last.reference[len(base):]
        if tail.isdigit():
            sequence = int(tail) + 1
    for _attempt in range(50):
        candidate = f"{base}{sequence:04d}"
        if not PromotionBatch.objects.filter(
                school=school, reference=candidate).exists():
            return candidate
        sequence += 1
    raise PromotionError("Could not allocate a batch reference.")


def _clean_outcome(row):
    outcome = row.get("outcome") or OUTCOME_PROMOTE
    if outcome not in OUTCOMES:
        raise PromotionError("Unknown promotion outcome.")
    return outcome


def _validate_row(period, student, outcome, to_class, note):
    if student.school_id != period.school_id:
        raise PromotionError("A learner from another school cannot be promoted here.")
    if outcome in (OUTCOME_PROMOTE, OUTCOME_EXCEPTIONAL):
        if to_class is None:
            raise PromotionError(
                f"Choose the class {student.name} is moving to.")
        if to_class.school_id not in (None, period.school_id):
            raise PromotionError("The target class belongs to another school.")
    if outcome == OUTCOME_EXCEPTIONAL and not (note or "").strip():
        raise PromotionError(
            f"Exceptional placement for {student.name} needs a reason.")
    if outcome == OUTCOME_RETAIN and not period.allow_retention:
        raise PromotionError("This promotion period does not allow retention.")
    if to_class is not None and to_class.school_id not in (None, period.school_id):
        raise PromotionError("The target class belongs to another school.")


def create_batch(period, actor, rows, *, source_class=None, notes=""):
    """Create a draft/pending batch from explicit human decisions.

    ``rows`` is a list of ``{student, outcome, to_class, to_stream, note}``.
    """
    from results.models import Student

    if not period.is_open:
        raise PromotionError(
            f"The promotion window is {period.window_label.lower()}; open it "
            "before starting a batch.")
    if not rows:
        raise PromotionError("Select at least one learner.")

    seen = set()
    prepared = []
    for row in rows:
        student = row["student"]
        if not isinstance(student, Student):
            student = Student.objects.get(pk=student)
        if student.pk in seen:
            raise PromotionError("The same learner appears twice in this batch.")
        seen.add(student.pk)
        if period.to_academic_year_id and StudentClassPlacement.objects.filter(
                student=student, academic_year=period.to_academic_year,
                is_current=True).exists():
            raise PromotionError(
                f"{student.name} is already placed in "
                f"{period.to_academic_year}; nothing was changed.")
        if PromotionRecord.objects.filter(
                student=student, batch__period=period,
                batch__status__in=[BATCH_APPROVED, BATCH_APPLIED]).exists():
            raise PromotionError(
                f"{student.name} is already on an approved batch for this period.")
        outcome = _clean_outcome(row)
        to_class = row.get("to_class")
        note = (row.get("note") or "").strip()
        _validate_row(period, student, outcome, to_class, note)
        if outcome == OUTCOME_RETAIN:
            to_class = student.student_class
        if outcome in FINAL_OUTCOMES:
            to_class = None
        prepared.append((student, outcome, to_class, row.get("to_stream"), note))

    with transaction.atomic():
        batch = None
        for _attempt in range(5):
            try:
                with transaction.atomic():
                    batch = PromotionBatch.objects.create(
                        school=period.school,
                        period=period,
                        reference=_reference(period.school),
                        source_class=source_class,
                        status=(BATCH_PENDING if period.requires_approval
                                else BATCH_DRAFT),
                        notes=notes,
                        created_by=actor if getattr(actor, "pk", None) else None,
                        submitted_by=(actor if period.requires_approval and
                                      getattr(actor, "pk", None) else None),
                        submitted_at=(timezone.now()
                                      if period.requires_approval else None),
                    )
                break
            except IntegrityError:
                continue
        if batch is None:
            raise PromotionError("Could not create the batch; please retry.")

        for student, outcome, to_class, to_stream, note in prepared:
            from_class = student.student_class
            PromotionRecord.objects.create(
                batch=batch,
                student=student,
                from_class=from_class,
                from_stream=getattr(from_class, "stream", None),
                from_academic_year=period.from_academic_year,
                to_class=to_class,
                to_stream=to_stream or getattr(to_class, "stream", None),
                to_academic_year=period.to_academic_year,
                outcome=outcome,
                status=("pending_approval" if period.requires_approval else "draft"),
                repeat_count=retention_count(student),
                balance_snapshot=outstanding_balance(student),
                requires_placement=(to_class is None and outcome == OUTCOME_PROMOTE),
                note=note,
            )
        _event(batch, "batch_created", actor,
               note=f"{len(prepared)} learner(s) added.")
        if period.requires_approval:
            _event(batch, "submitted", actor,
                   note="Waiting for an administrator's approval.")
    return batch


def save_decisions(batch, actor, decisions):
    """Update draft decisions (outcome / target class / note) in place."""
    if not batch.can_edit:
        raise PromotionError("This batch has already been decided and is locked.")
    period = batch.period
    with transaction.atomic():
        for record in batch.records.select_related("student", "from_class"):
            payload = decisions.get(record.pk)
            if not payload:
                continue
            outcome = _clean_outcome(payload)
            to_class = payload.get("to_class")
            note = (payload.get("note") or "").strip()
            if outcome == OUTCOME_RETAIN:
                to_class = record.from_class or record.student.student_class
            if outcome in FINAL_OUTCOMES:
                to_class = None
            _validate_row(period, record.student, outcome, to_class, note)
            record.outcome = outcome
            record.to_class = to_class
            record.to_stream = (payload.get("to_stream")
                                or getattr(to_class, "stream", None))
            record.note = note
            record.requires_placement = (
                to_class is None and outcome == OUTCOME_PROMOTE)
            record.save(update_fields=[
                "outcome", "to_class", "to_stream", "note",
                "requires_placement",
            ])
        _event(batch, "decisions_saved", actor)
    return batch


def submit_batch(batch, actor):
    if batch.status != BATCH_DRAFT:
        raise PromotionError("Only a draft batch can be submitted.")
    batch.status = BATCH_PENDING
    batch.submitted_by = actor if getattr(actor, "pk", None) else None
    batch.submitted_at = timezone.now()
    batch.save(update_fields=["status", "submitted_by", "submitted_at", "updated_at"])
    batch.records.update(status="pending_approval")
    _event(batch, "submitted", actor, note="Waiting for approval.")
    return batch


def approve_batch(batch, actor, note=""):
    if batch.status not in {BATCH_DRAFT, BATCH_PENDING}:
        raise PromotionError("This batch is not waiting for approval.")
    _require_complete(batch)
    batch.status = BATCH_APPROVED
    batch.approved_by = actor if getattr(actor, "pk", None) else None
    batch.approved_at = timezone.now()
    batch.approval_note = note
    batch.save(update_fields=[
        "status", "approved_by", "approved_at", "approval_note", "updated_at",
    ])
    batch.records.update(status="approved", decided_by=actor,
                         decided_at=timezone.now())
    _event(batch, "approved", actor, note=note)
    return batch


def cancel_batch(batch, actor, note=""):
    if batch.status in {BATCH_APPLIED, BATCH_CANCELLED}:
        raise PromotionError("An applied or cancelled batch cannot be cancelled.")
    batch.status = BATCH_CANCELLED
    batch.save(update_fields=["status", "updated_at"])
    batch.records.update(status="cancelled", decision_note=note)
    _event(batch, "cancelled", actor, note=note)
    return batch


def _require_complete(batch):
    problems = []
    for record in batch.records.select_related("student", "to_class"):
        if record.outcome in (OUTCOME_PROMOTE, OUTCOME_EXCEPTIONAL) and not record.to_class:
            problems.append(record.student.name)
        if (record.outcome == OUTCOME_EXCEPTIONAL
                and not (record.note or "").strip()):
            problems.append(record.student.name)
    if problems:
        raise PromotionError(
            "These learners still need a target class or a placement reason: "
            + ", ".join(dict.fromkeys(problems)))


def apply_batch(batch, actor):
    """Commit every approved decision. Never creates a student record."""
    if batch.status != BATCH_APPROVED:
        raise PromotionError(
            "Approve the batch before applying it. Nothing is applied "
            "automatically.")
    not_ready = batch.records.exclude(status="approved").count()
    if not_ready:
        raise PromotionError("Every decision must be approved before applying.")
    with transaction.atomic():
        for record in (batch.records.select_related(
                "student", "from_class", "to_class", "to_stream",
                "to_academic_year").order_by("id")):
            apply_record(record, actor)
        batch.status = BATCH_APPLIED
        batch.applied_by = actor if getattr(actor, "pk", None) else None
        batch.applied_at = timezone.now()
        batch.save(update_fields=["status", "applied_by", "applied_at", "updated_at"])
        _event(batch, "batch_applied", actor,
               note=f"{batch.records.count()} learner(s) transitioned.")
        try:
            from results.models import Notification

            Notification.objects.create(
                actor=actor if getattr(actor, "pk", None) else None,
                school=batch.school,
                message=(f"{batch.reference}: {batch.records.count()} learner(s) "
                         f"moved for {batch.period.to_academic_year or 'the next year'}. "
                         "Parent and student portals show the new class."),
            )
        except Exception:
            pass
    return batch


def apply_record(record, actor):
    """Move one learner and close their previous placement.

    Idempotent: an already applied record is skipped, so a retried request can
    never promote the same learner twice.
    """
    from modules.admissions.models import AdmissionApplication
    from results.models import Student

    if record.status == "applied":
        return False
    if record.status != "approved":
        raise PromotionError(
            f"{record.student.name} has not been approved for this transition.")
    if record.outcome == OUTCOME_PENDING_REVIEW:
        raise PromotionError(
            f"{record.student.name} is marked pending review and cannot be "
            "applied until a decision is made.")

    with transaction.atomic():
        student = Student.objects.select_for_update().get(pk=record.student_id)
        if student.school_id != record.batch.school_id:
            raise PromotionError("The learner is no longer in this school.")

        period = record.batch.period
        today = timezone.localdate()
        from_class = record.from_class or student.student_class
        from_stream = record.from_stream or getattr(from_class, "stream", None)
        before = {
            "class": str(from_class) if from_class else None,
            "class_id": from_class.pk if from_class else None,
            "academic_year": (period.from_academic_year.name
                              if period.from_academic_year else None),
            "enrolment_state": student.enrolment_state,
        }

        # Baseline history for learners enrolled before this feature existed.
        ensure_current_placement(
            student, period.from_academic_year, actor,
            source="enrolment", note="Baseline placement before promotion.")

        # Close the open placement without touching anything else.
        StudentClassPlacement.objects.filter(
            student=student, is_current=True,
        ).update(is_current=False, ended_on=today)

        if record.outcome == OUTCOME_GRADUATE:
            student.enrolment_state = "graduated"
            student.enrolment_state_changed_at = timezone.now()
            student.enrolment_state_note = (
                f"Graduated through promotion batch {record.batch.reference}.")
            student.modified_by = actor if getattr(actor, "pk", None) else None
            student.save(update_fields=[
                "enrolment_state", "enrolment_state_changed_at",
                "enrolment_state_note", "modified_by",
            ])
            after = {"class": None, "class_id": None,
                     "academic_year": (period.to_academic_year.name
                                       if period.to_academic_year else None),
                     "enrolment_state": "graduated"}
            action = "Graduated through promotion"
            source = "promotion"
        else:
            if record.outcome == OUTCOME_RETAIN:
                target = record.from_class or student.student_class
                source = "retention"
                record.repeat_count = max(
                    record.repeat_count, retention_count(student)) + 1
                action = "Retained in the same class"
            elif record.outcome == OUTCOME_EXCEPTIONAL:
                target = record.to_class
                source = "exceptional"
                action = "Exceptional class placement"
            else:
                target = record.to_class
                source = "promotion"
                action = "Promoted to the next class"
            if target is None:
                raise PromotionError(
                    f"{student.name} has no target class; nothing was changed.")

            placement = StudentClassPlacement.objects.create(
                school=student.school,
                student=student,
                school_class=target,
                stream=record.to_stream or getattr(target, "stream", None),
                academic_year=period.to_academic_year,
                source=source,
                promotion_record=record,
                started_on=today,
                is_current=True,
                note=(record.note or "")[:255],
                created_by=actor if getattr(actor, "pk", None) else None,
            )
            student.student_class = target
            student.enrolment_state = "active"
            student.enrolment_state_changed_at = timezone.now()
            student.enrolment_state_note = (
                f"{action} · {record.batch.reference}")
            student.modified_by = actor if getattr(actor, "pk", None) else None
            student.save(update_fields=[
                "student_class", "enrolment_state",
                "enrolment_state_changed_at", "enrolment_state_note",
                "modified_by",
            ])
            after = {
                "class": str(target),
                "class_id": target.pk,
                "placement_id": placement.pk,
                "academic_year": (period.to_academic_year.name
                                  if period.to_academic_year else None),
                "enrolment_state": "active",
            }

        # Re-enrolment: the same transition makes a linked enrolled application
        # a re-enrolment for the new year, so the Admissions Centre agrees.
        try:
            for application in AdmissionApplication.objects.filter(
                    student=student, status="enrolled",
                    reenrolled_at__isnull=True):
                application.reenrolled_at = timezone.now()
                application.academic_year = (period.to_academic_year
                                             or application.academic_year)
                application.save(update_fields=["reenrolled_at", "academic_year"])
                from modules.admissions import services as admission_services
                admission_services.record_event(
                    application, "reenrolled", actor=actor,
                    note=f"Re-enrolled by promotion batch {record.batch.reference}.",
                    meta={"promotion_batch": record.batch_id,
                          "class_id": after.get("class_id")},
                )
        except Exception:
            # Admissions history is a convenience link; it cannot block a move.
            pass

        record.status = "applied"
        record.applied_by = actor if getattr(actor, "pk", None) else None
        record.applied_at = timezone.now()
        record.to_stream = (record.to_stream
                            or getattr(record.to_class, "stream", None))
        record.save(update_fields=[
            "status", "applied_by", "applied_at", "to_stream", "repeat_count",
        ])
        _audit(actor, student, action, before, after,
               note=f"Batch {record.batch.reference}; {record.get_outcome_display()}.")
        _event(record.batch, "record_applied", actor,
               note=f"{student.name}: {action}.", record=record)
    return True


def set_class_order(school, orders):
    """Save ``{class_id: order}`` from the periods screen."""
    from results.models import SchoolClass

    updated = 0
    for class_id, raw in orders.items():
        raw = (raw or "").strip()
        value = int(raw) if raw.isdigit() else None
        updated += SchoolClass.objects.filter(
            pk=class_id, school=school,
        ).update(promotion_order=value)
    return updated


def dashboard_stats(period):
    from results.models import Student, SchoolClass

    batches = PromotionBatch.objects.filter(period=period)
    placements = StudentClassPlacement.objects.filter(
        school=period.school, is_current=True)
    if period.to_academic_year_id:
        placements = placements.filter(academic_year=period.to_academic_year)
    return {
        "learners": Student.objects.filter(
            school=period.school, enrolment_state="active").count(),
        "classes": SchoolClass.objects.filter(school=period.school).count(),
        "batches": batches.count(),
        "waiting": batches.filter(status=BATCH_PENDING).count(),
        "ready": batches.filter(status=BATCH_APPROVED).count(),
        "applied": batches.filter(status=BATCH_APPLIED).count(),
        "placements": placements.count(),
        "retained": PromotionRecord.objects.filter(
            batch__period=period, outcome=OUTCOME_RETAIN,
            status="applied").count(),
        "pending_review": PromotionRecord.objects.filter(
            batch__period=period, outcome=OUTCOME_PENDING_REVIEW,
        ).exclude(status__in=["applied", "cancelled"]).count(),
    }
