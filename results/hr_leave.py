"""Leave ↔ attendance ↔ payroll integration.

The Attendance module stays the source of truth: this module never creates a
second register and never invents absence. What it does on *approval* is:

* convert an existing teacher-attendance mark of "Absent" on an approved leave
  date into "OffDuty" (Present/Late marks are never touched),
* list the timetable lessons that fall inside the leave window so HR can
  arrange cover (there is no cover model in this codebase — this reports, it
  does not invent one),
* compute what an approved *unpaid* leave would cost payroll, exposed as an
  advisory figure so nothing is silently deducted from a stored payslip.

Balances are derived live from approved LeaveRequest rows against the school's
entitlement, so there is no second "days taken" counter that can drift.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Count, Q
from django.utils import timezone

from .models import (
    Contract, LeaveEntitlement, LeaveRequest, StaffRecord, Teacher,
    TeacherAttendance, Timetable,
)

#: Baseline entitlements (days/year) used until the school configures its own
#: LeaveEntitlement rows. Unpaid leave is never entitled to anything.
DEFAULT_ENTITLEMENTS = {
    "annual": 30,
    "sick": 15,
    "study": 10,
    "compassionate": 10,
    "maternity": 90,
    "paternity": 14,
    "unpaid": 0,
}

#: Days used to prorate a monthly salary for an unpaid absence.
MONTH_DIVISOR = Decimal("30")

_LEAVE_LABELS = dict(LeaveRequest.LEAVE_TYPE_CHOICES)


# ───────────────────────────────────────────────────────────────────────────
# Balances
# ───────────────────────────────────────────────────────────────────────────
def configured_entitlements(school, year):
    """{leave_type: days} for this school/year — configured rows win."""
    if school is None:
        return {}
    return {
        row.leave_type: row.days
        for row in LeaveEntitlement.objects.filter(school=school, year=year)
    }


def taken_days(user, year, leave_type=None):
    """Approved leave days already used in ``year`` (overlapping the year)."""
    if user is None:
        return 0
    qs = LeaveRequest.objects.filter(
        user=user, status="approved",
        start_date__lte=date(year, 12, 31),
        end_date__gte=date(year, 1, 1),
    )
    if leave_type:
        qs = qs.filter(leave_type=leave_type)
    total = 0
    for lr in qs:
        start = max(lr.start_date, date(year, 1, 1))
        end = min(lr.end_date, date(year, 12, 31))
        total += max((end - start).days + 1, 0)
    return total


def balances(user, year=None):
    """Leave balance rows for the portal: entitled / taken / remaining.

    Only types the school offers (entitlement rows when configured, otherwise
    the documented defaults) are returned — nothing is fabricated.
    """
    if user is None:
        return []
    year = year or timezone.localdate().year
    school = getattr(user, "school", None)
    configured = configured_entitlements(school, year)
    source = configured or dict(DEFAULT_ENTITLEMENTS)
    rows = []
    for leave_type, entitled in sorted(source.items()):
        taken = taken_days(user, year, leave_type)
        rows.append({
            "leave_type": leave_type,
            "label": _LEAVE_LABELS.get(leave_type, leave_type.title()),
            "entitled": int(entitled),
            "taken": taken,
            "remaining": max(int(entitled) - taken, 0),
            "configured": bool(configured),
            "year": year,
        })
    return rows


def leave_types(school, year):
    """(key, label, days) for every leave type this school offers this year.

    A configured row wins; otherwise the documented default is shown. The
    policy editor uses the same list, so HR edits exactly what staff see.
    """
    configured = configured_entitlements(school, year)
    source = configured or dict(DEFAULT_ENTITLEMENTS)
    return [
        (key, label, int(source.get(key, 0)))
        for key, label in LeaveRequest.LEAVE_TYPE_CHOICES
    ]


def offduty_days(user, year):
    """OffDuty attendance marks recorded for this user in ``year``."""
    if user is None:
        return 0
    return TeacherAttendance.objects.filter(
        teacher=user, status="OffDuty", date__year=year,
    ).count()


def staff_leave_rows(school, year=None):
    """One row per staff member: status, remaining per leave type, OffDuty.

    Every number is derived: approved LeaveRequest rows for the year give
    days taken, the school's entitlement gives the days allowed, and the
    attendance register gives OffDuty days. Nothing is stored twice.
    """
    if school is None:
        return {"rows": [], "types": [], "totals": {}}
    year = year or timezone.localdate().year
    today = timezone.localdate()
    types = leave_types(school, year)

    leaves = LeaveRequest.objects.filter(
        school=school, status="approved",
        start_date__lte=date(year, 12, 31),
        end_date__gte=date(year, 1, 1),
    ).only("user_id", "leave_type", "start_date", "end_date")

    used = {}
    on_leave = {}
    for lr in leaves:
        start = max(lr.start_date, date(year, 1, 1))
        end = min(lr.end_date, date(year, 12, 31))
        bucket = used.setdefault(lr.user_id, {})
        bucket[lr.leave_type] = bucket.get(lr.leave_type, 0) + max((end - start).days + 1, 0)
        if lr.start_date <= today <= lr.end_date:
            on_leave[lr.user_id] = lr

    pending_users = set(
        LeaveRequest.objects.filter(school=school, status="pending")
        .values_list("user_id", flat=True)
    )
    offduty = dict(
        TeacherAttendance.objects.filter(
            teacher__school=school, status="OffDuty", date__year=year,
        ).values_list("teacher_id").annotate(n=Count("id"))
    )

    rows = []
    totals = {"taken": 0, "offduty": 0}
    for member in StaffRecord.objects.filter(school=school).select_related("user").order_by("name"):
        # A staff record without a login cannot hold a leave request; it stays
        # in the table, marked, so nobody disappears from the register.
        cells = []
        for key, label, entitled in types:
            taken = used.get(member.user_id, {}).get(key, 0)
            cells.append({
                "key": key,
                "label": label,
                "entitled": entitled,
                "taken": taken,
                "remaining": max(entitled - taken, 0),
            })
            totals["taken"] += taken
        duty = offduty.get(member.user_id, 0)
        totals["offduty"] += duty
        active = on_leave.get(member.user_id)
        rows.append({
            "member": member,
            "name": member.name,
            "role": member.get_role_display() if hasattr(member, "get_role_display") else member.role,
            "cells": cells,
            "offduty": duty,
            "active": active,
            "on_leave": active is not None,
            "pending": member.user_id in pending_users,
            "no_account": member.user_id is None,
        })
    return {"rows": rows, "types": types, "totals": totals, "year": year}


def offduty_register(school, year=None, limit=12):
    """The most recent OffDuty marks, for the HR summary card."""
    if school is None:
        return TeacherAttendance.objects.none()
    year = year or timezone.localdate().year
    return (
        TeacherAttendance.objects.filter(
            teacher__school=school, status="OffDuty", date__year=year,
        )
        .select_related("teacher")
        .order_by("-date", "-id")[:limit]
    )


def portal_summary(user, year=None):
    """The staff portal summary: leave, sick days and OffDuty in one place."""
    if user is None:
        return {}
    year = year or timezone.localdate().year
    today = timezone.localdate()
    rows = {row["leave_type"]: row for row in balances(user, year)}
    approved = LeaveRequest.objects.filter(
        user=user, status="approved",
        start_date__lte=date(year, 12, 31),
        end_date__gte=date(year, 1, 1),
    )
    taken_total = 0
    for lr in approved:
        start = max(lr.start_date, date(year, 1, 1))
        end = min(lr.end_date, date(year, 12, 31))
        taken_total += max((end - start).days + 1, 0)
    upcoming = (
        LeaveRequest.objects.filter(
            user=user, status="approved", start_date__gt=today,
        ).order_by("start_date").first()
    )
    return {
        "year": year,
        "annual": rows.get("annual"),
        "sick": rows.get("sick"),
        "taken_total": taken_total,
        "offduty": offduty_days(user, year),
        "pending": LeaveRequest.objects.filter(user=user, status="pending").count(),
        "upcoming": upcoming,
        "on_leave": is_on_approved_leave(user, today),
    }


def request_types_for(user):
    """Leave types this institution actually offers (configured first)."""
    school = getattr(user, "school", None)
    year = timezone.localdate().year
    configured = configured_entitlements(school, year)
    allowed = set(configured) if configured else set(_LEAVE_LABELS)
    return [
        (key, label) for key, label in LeaveRequest.LEAVE_TYPE_CHOICES
        if key in allowed
    ]


# ───────────────────────────────────────────────────────────────────────────
# Attendance hand-off (approval only — never on submission)
# ───────────────────────────────────────────────────────────────────────────
def is_on_approved_leave(user, day):
    """Shared lookup so any attendance surface can honour approved leave."""
    if user is None or day is None:
        return None
    return (
        LeaveRequest.objects.filter(
            user=user, status="approved",
            start_date__lte=day, end_date__gte=day,
        )
        .order_by("-start_date")
        .first()
    )


def apply_leave_to_attendance(leave):
    """Convert absent marks on approved leave dates to OffDuty.

    Only rows that already exist are touched, and only "Absent" → "OffDuty";
    a teacher who actually turned up keeps their Present mark. Returns the
    number of rows updated.
    """
    if leave is None or leave.status != "approved":
        return 0
    rows = TeacherAttendance.objects.filter(
        teacher=leave.user,
        date__gte=leave.start_date,
        date__lte=leave.end_date,
        status="Absent",
    )
    updated = 0
    for row in rows:
        row.status = "OffDuty"
        row.reason = (
            f"Approved {leave.get_leave_type_display().lower()} "
            f"(ref #{leave.pk})"
        )
        row.save(update_fields=["status", "reason"])
        updated += 1
    return updated


def affected_lessons(user, start, end):
    """Timetable lessons the teacher would miss — reported for cover planning.

    There is no class-cover model in this codebase, so this is an advisory
    list (HR arranges the cover); nothing is rewritten automatically.
    """
    if user is None or start is None or end is None:
        return []
    teacher = None
    try:
        teacher = Teacher.objects.get(user=user)
    except Teacher.DoesNotExist:
        return []
    lessons = []
    cursor = start
    while cursor <= end:
        weekday = cursor.strftime("%A")
        if weekday in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"):
            lessons.extend(
                Timetable.objects.filter(
                    teacher=teacher, timeslot__day=weekday
                ).select_related(
                    "class_obj", "stream", "subject", "timeslot"
                ).order_by("timeslot__start_time")
            )
        cursor += timedelta(days=1)
    return lessons


# ───────────────────────────────────────────────────────────────────────────
# Payroll hand-off (advisory — stored payslips are never rewritten)
# ───────────────────────────────────────────────────────────────────────────
def unpaid_days_in(user, start, end):
    """Approved *unpaid* leave days overlapping the window."""
    if user is None or start is None or end is None:
        return 0
    total = 0
    for lr in LeaveRequest.objects.filter(
        user=user, status="approved", leave_type="unpaid",
        start_date__lte=end, end_date__gte=start,
    ):
        s = max(lr.start_date, start)
        e = min(lr.end_date, end)
        total += max((e - s).days + 1, 0)
    return total


def unpaid_leave_deduction(user, start, end):
    """What approved unpaid leave in ``[start, end]`` would cost this salary.

    Prorated monthly salary / 30 days. Returns Decimal("0") when there is
    nothing to deduct or no contract on file.
    """
    days = unpaid_days_in(user, start, end)
    if days <= 0:
        return Decimal("0")
    contract = (
        Contract.objects.filter(user=user, is_active=True)
        .order_by("-start_date")
        .first()
    )
    if contract is None or not contract.basic_salary:
        return Decimal("0")
    per_day = Decimal(contract.basic_salary) / MONTH_DIVISOR
    return (per_day * days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def payroll_leave_summary(school, start_date, end_date):
    """Advisory rows for the payroll run page: who is on unpaid leave and
    what it would cost. Never written to a PayrollRecord on its own."""
    if school is None or start_date is None or end_date is None:
        return []
    rows = []
    qs = LeaveRequest.objects.filter(
        school=school, status="approved", leave_type="unpaid",
        start_date__lte=end_date, end_date__gte=start_date,
    ).select_related("user")
    for lr in qs:
        days = unpaid_days_in(lr.user, start_date, end_date)
        if days <= 0:
            continue
        rows.append({
            "user": lr.user,
            "name": lr.user.get_full_name() or lr.user.username,
            "days": days,
            "amount": unpaid_leave_deduction(lr.user, start_date, end_date),
            "leave": lr,
        })
    rows.sort(key=lambda r: r["name"])
    return rows


# ───────────────────────────────────────────────────────────────────────────
# Approval hook (called by approve_leave)
# ───────────────────────────────────────────────────────────────────────────
def on_leave_approved(leave, actor, request=None):
    """Side effects of an approval: attendance hand-off + cover list + notify.

    Returns a summary dict; raises nothing. Payroll is NOT changed here —
    only the advisory figure is produced (see payroll_leave_summary).
    """
    updated = apply_leave_to_attendance(leave)
    lessons = affected_lessons(
        leave.user, leave.start_date, leave.end_date
    )
    from .hr_feedback import notify

    notify(
        leave.school, actor,
        f"📅 {leave.get_leave_type_display()} approved for "
        f"{leave.user.get_full_name() or leave.user.username} "
        f"({leave.start_date:%d %b} – {leave.end_date:%d %b}).",
        dedup=False,
    )
    return {
        "attendance_rows_updated": updated,
        "lessons_affected": len(lessons),
        "unpaid_deduction": unpaid_leave_deduction(
            leave.user, leave.start_date, leave.end_date
        ),
    }