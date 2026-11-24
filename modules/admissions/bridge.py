"""Two-way bridge between the Admissions Centre and the student register.

The Centre and the register are two views of the same learner. Until now an
application only became a student when staff pressed *Enrol*, so a school that
already had learners in the register saw an empty Centre. This module keeps the
two in step:

* every learner in the register has an enrolled application in the Centre
  (``reconcile_school`` backfills older learners; ``ensure_application_for_student``
  covers one learner at a time);
* changes saved in the register (name, class, parent, lifecycle state) are
  mirrored onto that application;
* changes made in the Centre (class placement, enrolment, withdrawal,
  transfer, graduation) are mirrored back onto the register.

Nothing here creates a second student record, rewrites historical academic
data or moves an application through the admissions pipeline on its own. A
pipeline application (enquiry … payment verified) is never turned into an
enrolled one by a register edit; only applications that already reached
enrolment follow the register's lifecycle.
"""

from django.db import transaction
from django.utils import timezone

from .models import (
    AdmissionApplication,
    AdmissionApplicationEvent,
    SOURCE_STUDENT_REGISTER,
    STATUS_COMPLETED,
    STATUS_ENROLLED,
    STATUS_TRANSFERRED,
    STATUS_WITHDRAWN,
)

#: Register lifecycle state -> application status.
STATE_TO_STATUS = {
    "active": STATUS_ENROLLED,
    "graduated": STATUS_COMPLETED,
    "transferred": STATUS_TRANSFERRED,
    "withdrawn": STATUS_WITHDRAWN,
}

#: Application status -> register lifecycle state.
STATUS_TO_STATE = {
    STATUS_ENROLLED: "active",
    STATUS_COMPLETED: "graduated",
    STATUS_TRANSFERRED: "transferred",
    STATUS_WITHDRAWN: "withdrawn",
}

#: Only applications that already reached the register follow it afterwards.
ENROLLED_FAMILY = {STATUS_ENROLLED, STATUS_COMPLETED, STATUS_TRANSFERRED,
                   STATUS_WITHDRAWN}

CONTINUING_CATEGORY = "Continuing learner"


def current_academic_year(school):
    """The school's current year, falling back to the newest one on file."""
    from results.models import AcademicYear

    return (AcademicYear.objects.filter(school=school)
            .order_by("-is_current", "-name").first())


def reference_for_student(student, school):
    """A stable, unique Centre reference for a register learner.

    ``student_id`` is unique per school, so ``REG-<student_id>`` can never
    collide inside that school even when a whole register is backfilled at
    once. The 40-character limit is respected by trimming very long ids.
    """
    suffix = (student.student_id or "").strip()
    candidate = (f"REG-{suffix}" if suffix else f"REG-{student.pk}")[:40]
    if AdmissionApplication.objects.filter(
            school=school, reference=candidate).exists():
        candidate = f"{candidate[:30]}-{student.pk}"
    return candidate


def _application_defaults(student, school, year):
    """The application row for a learner that already exists in the register."""
    klass = student.student_class
    return {
        "school": school,
        "reference": reference_for_student(student, school),
        "status": STATE_TO_STATUS.get(student.enrolment_state, STATUS_ENROLLED),
        "source": SOURCE_STUDENT_REGISTER,
        "category": CONTINUING_CATEGORY,
        "academic_year": year,
        "full_name": (student.name or "").strip()[:255],
        "gender": (student.gender or "")[:10],
        "date_of_birth": student.date_of_birth,
        "student_type": (student.student_type or "")[:20],
        "target_class": klass,
        "target_stream": getattr(klass, "stream", None) if klass else None,
        "parent_name": (student.parent_name or "")[:200],
        "parent_phone": (student.parent_phone or "")[:40],
        "student": student,
        "enrolled_at": student.date_joined or student.created_at or timezone.now(),
        "onboarded_at": student.date_joined or student.created_at or timezone.now(),
        "submitted_answers": {"source": "student_register",
                              "student_id": student.student_id},
        "notes": "Imported from the student register (continuing learner).",
    }


def _linked_application(student):
    return (AdmissionApplication.objects
            .filter(school=student.school, student=student)
            .order_by("-created_at", "-id").first())


def ensure_application_for_student(student, actor=None):
    """Return the learner's Centre record, creating it when missing.

    An unlinked application with the same name and (when known) date of birth
    is adopted instead of creating a duplicate, so an earlier admission that
    was not linked by hand is picked up.
    """
    existing = _linked_application(student)
    if existing is not None:
        return existing

    from django.db.models import Q

    candidates = AdmissionApplication.objects.filter(
        school=student.school, student__isnull=True,
        full_name__iexact=(student.name or "").strip())
    if student.date_of_birth:
        candidates = candidates.filter(
            Q(date_of_birth=student.date_of_birth) | Q(date_of_birth__isnull=True))
    candidate = candidates.order_by("created_at", "id").first()

    if candidate is not None and candidate.status in ENROLLED_FAMILY:
        candidate.student = student
        candidate.save(update_fields=["student", "updated_at"])
        _record(candidate, "linked_to_register", actor,
                f"Linked to student register record {student.student_id}.")
        return candidate

    year = current_academic_year(student.school)
    defaults = _application_defaults(student, student.school, year)
    application = AdmissionApplication.objects.create(
        created_by=actor if getattr(actor, "pk", None) else None,
        **defaults,
    )
    _record(application, "imported_from_register", actor,
            f"Added from the student register as a continuing learner "
            f"({student.student_id}).")
    return application


def _record(application, event_type, actor, note):
    try:
        AdmissionApplicationEvent.objects.create(
            application=application, event_type=event_type,
            from_status="", to_status=application.status,
            note=note, actor=actor if getattr(actor, "pk", None) else None,
            meta={"source": "student_register"},
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Register -> Centre
# ---------------------------------------------------------------------------
def sync_application_from_student(student, actor=None, note=""):
    """Mirror a register save onto the learner's application.

    Creates the application when the learner has none. Only enrolled-family
    applications have their status changed: an application still in the
    admissions pipeline keeps its stage.
    """
    application = _linked_application(student)
    if application is None:
        return ensure_application_for_student(student, actor=actor)

    changed = []
    values = {
        "full_name": (student.name or "").strip()[:255],
        "gender": (student.gender or "")[:10],
        "date_of_birth": student.date_of_birth,
        "student_type": (student.student_type or "")[:20],
    }
    for field, value in values.items():
        if value and getattr(application, field) != value:
            setattr(application, field, value)
            changed.append(field)

    klass = student.student_class
    if klass is not None and application.target_class_id != klass.pk:
        application.target_class = klass
        changed.append("target_class")
    if klass is not None:
        stream = getattr(klass, "stream", None)
        if stream is not None and application.target_stream_id != stream.pk:
            application.target_stream = stream
            changed.append("target_stream")

    for field, value in (("parent_name", (student.parent_name or "")[:200]),
                         ("parent_phone", (student.parent_phone or "")[:40])):
        if value and getattr(application, field) != value:
            setattr(application, field, value)
            changed.append(field)

    if changed:
        application.save(update_fields=[*changed, "updated_at"])
        _record(application, "register_updated", actor,
                note or "Updated from the student register.")

    desired = STATE_TO_STATUS.get(student.enrolment_state)
    if (desired and application.status in ENROLLED_FAMILY
            and application.status != desired):
        _force_status(application, desired, actor,
                      note or "Lifecycle changed in the student register.")
    return application


# ---------------------------------------------------------------------------
# Centre -> register
# ---------------------------------------------------------------------------
def sync_student_from_application(application, actor=None):
    """Mirror a Centre record onto the learner's register row.

    Used after a class placement change and whenever an application's status
    moves, so the register shows the same class and lifecycle state.
    Does nothing for applications that have no student yet.
    """
    student = application.student
    if student is None:
        return None

    changed = []
    values = {
        "name": (application.full_name or "").strip()[:255],
        "gender": (application.gender or "")[:10],
        "date_of_birth": application.date_of_birth,
    }
    for field, value in values.items():
        if value and getattr(student, field) != value:
            setattr(student, field, value)
            changed.append(field)

    if application.target_class_id and student.student_class_id != application.target_class_id:
        student.student_class = application.target_class
        changed.append("student_class")
    for field, value in (("parent_name", (application.parent_name or "")[:100]),
                         ("parent_phone", (application.parent_phone or "")[:20])):
        if value and getattr(student, field) != value:
            setattr(student, field, value)
            changed.append(field)

    if changed:
        if getattr(actor, "pk", None):
            student.modified_by = actor
            changed.append("modified_by")
        student.save(update_fields=changed)

    desired = STATUS_TO_STATE.get(application.status)
    if desired and student.enrolment_state != desired:
        from . import services

        services.set_student_state(
            student, desired, actor=actor,
            note=f"Admissions status: {application.status_label}.",
            application=application,
        )
    return student


def _force_status(application, new_status, actor, note):
    """Write a status that the normal transition map does not allow.

    Only used when the register is the source of truth (for example a
    transferred learner being re-admitted), and always recorded as an event.
    """
    from . import services

    previous = application.status
    if new_status in services.STATUS_TRANSITIONS.get(previous, []):
        services.set_status(application, new_status, actor=actor, note=note)
        return
    application.status = new_status
    application.save(update_fields=["status", "updated_at"])
    _record_status_change(application, previous, new_status, actor, note)


def _record_status_change(application, previous, new_status, actor, note):
    try:
        from .models import STATUS_LABELS

        AdmissionApplicationEvent.objects.create(
            application=application, event_type="status",
            from_status=previous, to_status=new_status,
            note=note or f"Status synced from the student register "
                         f"({STATUS_LABELS.get(new_status, new_status)}).",
            actor=actor if getattr(actor, "pk", None) else None,
            meta={"source": "student_register"},
        )
    except Exception:
        pass


def application_status_changed(application, actor=None, note=""):
    """Called after an application's status changes in the Centre."""
    if application.student_id is None:
        return
    sync_student_from_application(application, actor=actor)


# ---------------------------------------------------------------------------
# Backfill
# ---------------------------------------------------------------------------
def missing_learners(school, limit=None):
    """Register learners that still have no Centre record."""
    from results.models import Student

    qs = (Student.objects.filter(school=school)
          .exclude(admission_applications__isnull=False)
          .select_related("student_class", "student_class__stream")
          .order_by("pk"))
    return list(qs[:limit] if limit else qs)


def reconcile_school(school, actor=None, limit=None):
    """Give every existing learner a Centre record. Safe to call repeatedly.

    Returns ``{"created": n}``. Nothing is created when the register and the
    Centre already agree, which is the common case after the first load.
    """
    from results.models import AuditLog

    learners = missing_learners(school, limit=limit)
    if not learners:
        return {"created": 0}

    year = current_academic_year(school)
    rows = [AdmissionApplication(**_application_defaults(student, school, year))
            for student in learners]
    with transaction.atomic():
        AdmissionApplication.objects.bulk_create(rows, batch_size=200)
        try:
            AuditLog.objects.create(
                user=actor if getattr(actor, "pk", None) else None,
                school=school,
                action="Synced student register with admissions",
                action_type="create",
                action_details=(f"{len(rows)} continuing learner(s) added to "
                                f"the Admissions Centre from the student "
                                f"register."),
                model_name="AdmissionApplication",
                object_id="",
            )
        except Exception:
            pass
    return {"created": len(rows)}
