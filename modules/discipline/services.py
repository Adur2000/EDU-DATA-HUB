"""Discipline services: point totals, ratings, escalation automation,
notifications (reusing the Celcom SMS + email channels), and analytics."""
import logging

from django.db import transaction
from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone

from results.models import Student
from .models import (
    BehaviorAuditLog,
    BehaviorCategory,
    BehaviorRecord,
    EscalationRule,
    EscalationRun,
    InterventionPlan,
    ProbationRecord,
)

logger = logging.getLogger(__name__)


def default_categories(school):
    """Seed sensible starter categories for a school (idempotent)."""
    seeds = [
        ("Academic Excellence", "Merit", 5, False),
        ("Good Conduct", "Merit", 3, False),
        ("Leadership & Service", "Merit", 4, False),
        ("Lateness", "Demerit", -2, False),
        ("Uniform Violation", "Demerit", -2, False),
        ("Disruptive Behavior", "Demerit", -3, False),
        ("Bullying", "Demerit", -8, True),
    ]
    created = []
    for name, type_, points, serious in seeds:
        obj, was_created = BehaviorCategory.objects.get_or_create(
            school=school, name=name,
            defaults={"type": type_, "default_points": points, "is_serious": serious},
        )
        if was_created:
            created.append(obj)
    return created


def student_points(student, status="Approved"):
    """Net approved points for a student."""
    qs = BehaviorRecord.objects.filter(student=student)
    if status:
        qs = qs.filter(status=status)
    agg = qs.aggregate(total=Sum("points"))
    return agg["total"] or 0


def behavior_rating(net_points):
    """Map net points to a qualitative rating."""
    if net_points >= 20:
        return "Excellent"
    if net_points >= 10:
        return "Good"
    if net_points >= 0:
        return "Satisfactory"
    return "Needs Improvement"


def _record_status_for(school, user):
    """Teachers file Pending; admins auto-approve their own entries."""
    if user.is_superuser or getattr(user, "role", None) in ("ceo", "admin"):
        return "Approved"
    return "Pending"


def create_record(*, school, student, category, recorded_by, description,
                  points=None, location="", witness="", attachments=None,
                  status=None):
    """Create a BehaviorRecord with workflow defaults + audit trail.

    Returns (record, created_points_total)."""
    if points is None:
        points = category.default_points
    if status is None:
        status = _record_status_for(school, recorded_by)
    record = BehaviorRecord.objects.create(
        school=school, student=student, category=category,
        recorded_by=recorded_by, points=points, description=description,
        location=location or "", witness=witness or "",
        status=status, attachments=attachments,
    )
    record.log_audit(recorded_by, "Created", f"{category.name} ({points:+d} pts)")
    total = student_points(student)
    return record, total


# ---------------------------------------------------------------------------
# Notifications (never break the recording workflow)
# ---------------------------------------------------------------------------
DEMERIT_SMS_TEMPLATE = (
    "{school_name}: Behavior notice for {student_name} ({adm_no}). "
    "{category} ({points:+d} pts) on {date}. Total points: {total}. "
    "Reply or contact the school for details."
)


def notify_demerit(record):
    """SMS + email the parent about a demerit. Errors are swallowed."""
    try:
        student = record.student
        school = record.school
        parent_phone = getattr(student, "parent_phone", "") or ""
        context = {
            "school_name": school.name,
            "student_name": student.name,
            "adm_no": student.student_id,
            "category": record.category.name,
            "points": record.points,
            "date": timezone.localtime(record.timestamp).strftime("%d %b %Y"),
            "total": student_points(student),
        }
        # SMS via the existing Celcom integration
        from modules.sms import services as sms_services
        settings_row = sms_services._settings_active()
        phone = sms_services.normalize_phone(parent_phone)
        if settings_row and phone:
            sms_services.enqueue_sms(
                school=school, sender=None, phone=phone,
                recipient_name=getattr(student, "parent_name", "") or "Parent",
                message=DEMERIT_SMS_TEMPLATE.format(**context),
                source="discipline_demerit", students=[student],
            )
        # Email (father/mother if present)
        from modules.email import services as email_services
        body = (
            f"Dear Parent,\n\nA behavior record was logged for "
            f"{student.name} ({student.student_id}) at {school.name}.\n\n"
            f"Category: {record.category.name}\nPoints: {record.points:+d}\n"
            f"Date: {context['date']}\nDetails: {record.description}\n\n"
            f"Cumulative points: {context['total']}\n\n"
            f"— Discipline Office"
        )
        for addr in (getattr(student, "father_email", ""), getattr(student, "mother_email", "")):
            email_services.enqueue_email(
                school=school, sender=None, to_email=addr,
                to_name=getattr(student, "parent_name", "") or "Parent",
                subject=f"Behavior notice: {student.name} — {record.category.name}",
                body=body, source="discipline_demerit",
                related_object_id=record.pk, idempotency_key=f"discipline-demerit-{record.pk}-{addr or 'x'}",
            )
    except Exception:
        logger.exception("notify_demerit failed for record %s", record.pk)


def notify_appeal(record):
    """Tell school admins a record is under appeal. Errors swallowed."""
    try:
        from modules.sms import services as sms_services
        admins = sms_services.recipients_for_admins(record.school)
        message = (
            f"{record.school.name}: APPEAL — {record.student.name} has appealed "
            f"demerit '{record.category.name}' ({record.points:+d} pts). "
            f"Review it in Discipline → Merit & Demerit Log."
        )
        for phone, name in admins:
            sms_services.enqueue_sms(
                school=record.school, sender=None, phone=phone,
                recipient_name=name, message=message,
                source="discipline_appeal", students=[record.student],
            )
    except Exception:
        logger.exception("notify_appeal failed for record %s", record.pk)


# ---------------------------------------------------------------------------
# Progressive discipline automation
# ---------------------------------------------------------------------------
DEFAULT_THRESHOLDS = [(-3, "Teacher-Parent Meeting"), (-5, "Counseling Referral"),
                      (-8, "Principal Warning Letter"), (-10, "Suspension Workflow")]


def ensure_default_rules(school):
    for threshold, action in DEFAULT_THRESHOLDS:
        EscalationRule.objects.get_or_create(
            school=school, threshold_points=threshold,
            defaults={"action": action},
        )


def _already_escalated(school, student, threshold, action):
    """Idempotency guard: never fire the same escalation (school, student,
    threshold, action) twice. If points dip below the threshold again after
    remediation, an admin can delete the stale EscalationRun to re-arm it."""
    return EscalationRun.objects.filter(
        school=school, student=student, threshold_points=threshold,
        action=action,
    ).exists()


def run_escalations(student, school, user=None):
    """Check cumulative points against the school's escalation rules and
    fire any new ones. Returns list of fired action names."""
    total = student_points(student)
    if total >= 0:
        return []
    fired = []
    now = timezone.now()
    rules = EscalationRule.objects.filter(school=school, is_active=True)
    for rule in rules:
        if total > rule.threshold_points:
            continue
        if _already_escalated(school, student, rule.threshold_points, rule.action):
            continue
        with transaction.atomic():
            run = EscalationRun.objects.create(
                school=school, student=student, rule=rule,
                threshold_points=rule.threshold_points, action=rule.action,
                total_points=total,
            )
            try:
                _apply_escalation(rule, student, school, run, user)
                run.completed = True
                run.save(update_fields=["completed"])
            except Exception:
                logger.exception("Escalation %s failed", rule.action)
        fired.append(rule.action)
    return fired


def _apply_escalation(rule, student, school, run, user):
    action = rule.action
    today = timezone.localdate()
    if action == "Counseling Referral":
        InterventionPlan.objects.get_or_create(
            school=school, student=student, type="Counseling",
            status="Active",
            defaults={
                "start_date": today,
                "progress_notes": f"Auto-created at {run.threshold_points:+d} points "
                                  f"(total {run.total_points:+d}).",
            },
        )
    elif action == "Suspension Workflow":
        ProbationRecord.objects.get_or_create(
            school=school, student=student, status="Active",
            defaults={
                "reason": f"Automatic probation: cumulative points reached "
                          f"{run.total_points:+d} (threshold {run.threshold_points:+d}).",
                "start_date": today,
                "end_date": today + timezone.timedelta(days=14),
            },
        )
    # Teacher-Parent Meeting / Principal Warning Letter are surfaced on the
    # dashboard escalation panel; the parent notification covers contact.
    if rule.notify_parent:
        _notify_escalation_parent(rule, student, school, run)


def _notify_escalation_parent(rule, student, school, run):
    try:
        from modules.sms import services as sms_services
        settings_row = sms_services._settings_active()
        phone = sms_services.normalize_phone(getattr(student, "parent_phone", ""))
        if not settings_row or not phone:
            return
        message = (
            f"{school.name}: URGENT — {student.name}'s behavior points have "
            f"reached {run.total_points:+d}. School action: {rule.action}. "
            f"Please contact the school office."
        )
        sms_services.enqueue_sms(
            school=school, sender=None, phone=phone,
            recipient_name=getattr(student, "parent_name", "") or "Parent",
            message=message, source="discipline_escalation", students=[student],
        )
    except Exception:
        logger.exception("escalation parent notify failed")


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------

def weekly_merit_demerit(school, weeks=4):
    """Merits vs demerits per week for the last `weeks` weeks (bar chart)."""
    today = timezone.localdate()
    start = today - timezone.timedelta(days=weeks * 7)
    qs = (
        BehaviorRecord.objects.filter(
            school=school, status="Approved", timestamp__date__gte=start
        )
        .extra(select={"week": "date(timestamp, 'weekday 0', '-6 days')"})
        .values("week")
        .annotate(
            merits=Count("id", filter=Q(points__gte=0)),
            demerits=Count("id", filter=Q(points__lt=0)),
        )
        .order_by("week")
    )
    return list(qs)


def category_breakdown(school):
    """Approved points per category (radar chart)."""
    qs = (
        BehaviorRecord.objects.filter(school=school, status="Approved")
        .values("category__name", "category__type")
        .annotate(total=Sum("points"), count=Count("id"))
        .order_by("-count")
    )
    return list(qs)

