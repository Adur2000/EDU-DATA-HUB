"""School-group billing and entitlement engine.

A ``SchoolGroup`` is the commercial boundary for a multi-campus customer
(a chain, a franchise network, a campus cluster). This module is the single
place that turns a group payment into access:

* one plan per group, with ``SubscriptionPlan.max_schools`` as the seat
  allowance (the plan determinant for groups),
* payment activation cascades the plan to every member school, writing the
  same ``SchoolSubscription`` + ``SchoolFeatureAccess`` rows a single-school
  assignment writes — so no module gate needed to change,
* adding a school to a live group immediately provisions it,
* a group can never exceed its plan's school allowance.

Every function raises ``GroupPlanError`` (a ``ValueError``) for a rule the
operator must fix; callers surface it as a message.
"""

from .models import (
    School,
    SchoolFeatureAccess,
    SchoolGroup,
    Student,
    SubscriptionPlan,
    Teacher,
)
from .plans import apply_plan_to_school, validate_plan_for_school


class GroupPlanError(ValueError):
    """A group operation the operator has to correct (seat cap, wrong plan…)."""


def validate_plan_for_group(plan, group=None, extra_schools=0):
    """Guardrail: only multi-school plans, and never beyond the seat cap."""
    if plan is None:
        raise GroupPlanError("Choose a plan for this group.")
    audience = getattr(plan, "audience", "school") or "school"
    if audience != "group":
        raise GroupPlanError(
            "This is a single-school plan. Choose a School Group plan from "
            "the catalogue for a multi-campus customer.")

    if group is not None:
        used = group.schools.count() + extra_schools
        limit = plan.max_schools or 0
        if limit and used > limit:
            raise GroupPlanError(
                f"'{plan.name}' covers {limit} school"
                f"{'' if limit == 1 else 's'} but this group has {used}. "
                "Remove schools, or choose a plan with more schools.")
    return plan


def apply_plan_to_group(plan, group, start_date=None, end_date=None,
                        updated_by=None, amount_paid=None, payment_reference=""):
    """Activate (or renew) a group's plan and unlock its schools.

    This is the payment path: it stamps the group's paid period, then applies
    the plan to every member school in the same transaction, so module access
    for the whole group flips together — never school by school.
    """
    from datetime import date, timedelta

    from django.db import transaction

    from .plans import CYCLE_DAYS

    validate_plan_for_group(plan, group)

    start = start_date or date.today()
    end = end_date or start + timedelta(
        days=CYCLE_DAYS.get(plan.billing_cycle, 120))

    with transaction.atomic():
        group.plan = plan
        group.status = "trial" if plan.plan_type == "trial" else "active"
        group.start_date = start
        group.end_date = end
        if amount_paid is not None:
            group.last_payment_amount = amount_paid
        if payment_reference:
            group.last_payment_reference = payment_reference[:120]
        group.last_payment_date = date.today()
        group.save()

        for school in group.schools.all():
            apply_plan_to_school(
                plan, school, start_date=start, end_date=end,
                updated_by=updated_by)

    return group


def attach_school(group, school):
    """Move a school into a group and provision it at once.

    Seat allowance is checked against the group's plan, so a group can never
    silently grow past what it paid for.
    """
    if school.group_id == group.pk:
        return school

    if group.plan is not None and group.is_valid():
        validate_plan_for_group(group.plan, group, extra_schools=1)

    school.group = group
    school.save(update_fields=["group"])

    if group.plan is not None and group.is_valid():
        # A joining school inherits the group's live plan (dates included).
        apply_plan_to_school(
            group.plan, school, start_date=group.start_date,
            end_date=group.end_date)
    return school


def detach_school(group, school):
    """Take a school out of a group. Its own subscription is left untouched."""
    if school.group_id != group.pk:
        return school
    school.group = None
    school.save(update_fields=["group"])
    return school


def sync_school_with_group(school):
    """Re-apply the group plan to a school (used after a group renewal)."""
    group = school.group
    if group is None or group.plan is None or not group.is_valid():
        return school
    validate_plan_for_school(group.plan, school)
    apply_plan_to_school(
        group.plan, school, start_date=group.start_date,
        end_date=group.end_date)
    return school


def group_school_rows(group):
    """Per-school usage rows for the Control Tower group page and console."""
    from datetime import date

    rows = []
    for school in group.schools.select_related("group").order_by("name"):
        access = SchoolFeatureAccess.objects.filter(school=school).first()
        modules_on = 0
        if access is not None:
            modules_on = sum(
                1 for field in access._meta.fields
                if field.get_internal_type() == "BooleanField"
                and field.name != "id" and getattr(access, field.name))
        rows.append({
            "school": school,
            "students": Student.objects.filter(school=school).count(),
            "teachers": Teacher.objects.filter(school=school).count(),
            "modules_on": modules_on,
            "plan": group.plan.name if group.plan else "—",
            "expiry": group.end_date,
            "expired": bool(group.end_date and group.end_date < date.today()),
        })
    return rows


#: Module flags a group plan can unlock, in sidebar-ish order. Kept explicit
#: so the console can explain *what* the payment unlocked.
GROUP_MODULES = [
    ("students", "Students"), ("teachers", "Teachers"),
    ("attendance", "Attendance"), ("exams", "Exams"),
    ("results", "Results"), ("classes", "Classes"),
    ("timetable", "Timetable"), ("fees", "Fees"),
    ("finance", "Finance"), ("accounting", "Accounting"),
    ("analytics", "Analytics"), ("communication", "Communication"),
    ("library", "Library"), ("transport", "Transport"),
    ("health", "Health"), ("hr", "HR & Payroll"),
    ("erp", "ERP"), ("sports", "Sports"), ("documents", "Documents"),
    ("events", "Events"), ("alumni", "Alumni"), ("assets", "Assets"),
    ("tuition", "Tuition"), ("staff", "Staff"),
    ("elections", "Elections"), ("approvals", "Approvals"),
    ("curriculum", "Curriculum"), ("accommodation", "Accommodation"),
    ("discipline", "Discipline"), ("teacher_attendance", "Teacher Attendance"),
    ("export_results", "Export Results"), ("accounts", "Accounts"),
]


def module_unlock_rows(group):
    """Which modules the group plan unlocks, and how many schools have them on.

    ``covered`` is derived from the plan preset (what the customer bought) and
    ``schools_on`` from the live matrix (what is actually applied) — a gap
    between the two is exactly what an operator needs to see.
    """
    plan_modules = set(group.plan.modules if group.plan else [])
    school_ids = list(group.schools.values_list("id", flat=True))
    access_rows = {
        row.school_id: row
        for row in SchoolFeatureAccess.objects.filter(school_id__in=school_ids)
    }
    rows = []
    for key, label in GROUP_MODULES:
        on = sum(
            1 for school_id in school_ids
            if getattr(access_rows.get(school_id), key, False))
        rows.append({
            "key": key,
            "label": label,
            "in_plan": key in plan_modules,
            "schools_on": on,
            "schools_total": len(school_ids),
        })
    return rows


def group_kpis(group):
    """Headline numbers for the group console (one query per metric)."""
    total_students = Student.objects.filter(school__group=group).count()
    total_teachers = Teacher.objects.filter(school__group=group).count()
    limit = group.seat_limit()
    return {
        "schools": group.schools_used(),
        "seat_limit": limit,
        "seat_limit_display": "Unlimited" if not limit else str(limit),
        "seats_left": group.seats_left_display(),
        "capacity_reached": group.capacity_reached(),
        "students": total_students,
        "teachers": total_teachers,
        "days_left": group.days_left(),
        "status": group.effective_status(),
    }


def group_plan_choices():
    """The active catalogue rows a group may be placed on."""
    return (SubscriptionPlan.objects
            .filter(is_active=True, audience="group")
            .order_by("sort_order", "id"))


def schools_available_for_group(group):
    """Schools that may still be added (standalone, or in another group)."""
    return School.objects.exclude(group=group).order_by("name")
