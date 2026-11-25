"""Biometric attendance: one dashboard for teacher and staff attendance.

The data already exists in three places and this module joins them so HR sees
one honest attendance picture for the school:

* ``BiometricScan`` — check-in / check-out scans imported from the reader.
* ``TeacherAttendance`` — the login / logout / off-duty record the teachers
  portal writes each day.
* ``LeaveRequest`` — approved leave, shown as an "off duty" day.

Everything is school-scoped: identities come from ``StaffRecord`` (payroll
number, ID number, role), departments from ``Contract``, and no query can
return another school's people or events. Every filter is applied to both the
daily log and the per-person summary, and the PDF export receives exactly the
same filtered context as the page.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from xhtml2pdf import pisa
from django.template.loader import render_to_string

from .views import require_perm
from .models import (
    BiometricScan,
    Contract,
    LeaveRequest,
    StaffRecord,
    TeacherAttendance,
)

SOURCE_SCAN = "Biometric"
SOURCE_PORTAL = "Teachers portal"
SOURCE_LEAVE = "Off duty"

# A day counts as present once anyone has an event; these labels keep the
# daily log readable without a second status column.
ACTION_IN = "Check-in"
ACTION_OUT = "Check-out"


def parse_filters(params):
    """Read the dashboard filters from a query dict, with safe defaults."""

    def _date(name, default):
        raw = (params.get(name) or "").strip()
        if not raw:
            return default
        try:
            return datetime.strptime(raw, "%Y-%m-%d").date()
        except ValueError:
            return default

    today = timezone.localdate()
    default_start = today.replace(day=1)
    start = _date("from", default_start)
    end = _date("to", today)
    if end < start:
        start, end = end, start
    kind = (params.get("kind") or "all").strip().lower()
    if kind not in ("all", "teacher", "staff"):
        kind = "all"
    return {
        "start": start,
        "end": end,
        "q": (params.get("q") or "").strip(),
        "payroll": (params.get("payroll") or "").strip(),
        "department": (params.get("department") or "").strip(),
        "id_number": (params.get("id_number") or "").strip(),
        "kind": kind,
    }


def _identities(school):
    """Everyone who can have attendance, keyed by user id."""
    people = {}
    staff_rows = StaffRecord.objects.filter(school=school).select_related("user")
    for staff in staff_rows:
        user = staff.user
        if user is None:
            continue
        people[user.pk] = {
            "user": user,
            "name": staff.name or user.get_full_name() or user.username,
            "payroll": staff.payroll_number or "",
            "id_number": staff.national_id or "",
            "role": staff.get_role_display(),
            "kind": "teacher" if staff.role == "Teacher" else "staff",
            "department": "",
        }
    contracts = (
        Contract.objects.filter(school=school)
        .select_related("user")
        .order_by("-is_active", "-start_date", "-id")
    )
    for contract in contracts:
        person = people.setdefault(
            contract.user_id,
            {
                "user": contract.user,
                "name": contract.user.get_full_name() or contract.user.username,
                "payroll": "",
                "id_number": "",
                "role": contract.job_title or "Staff",
                "kind": "teacher",
                "department": "",
            },
        )
        if not person["department"] and contract.department:
            person["department"] = contract.department
    return people


def _matches(person, filters):
    if filters["kind"] != "all" and person["kind"] != filters["kind"]:
        return False
    needle = filters["q"].lower()
    if needle and needle not in person["name"].lower():
        return False
    if filters["payroll"] and filters["payroll"].lower() not in person["payroll"].lower():
        return False
    if filters["id_number"] and filters["id_number"].lower() not in person["id_number"].lower():
        return False
    if filters["department"] and filters["department"].lower() != person["department"].lower():
        return False
    return True


def _event(person, when, source, action, device=""):
    return {
        "date": when.date() if hasattr(when, "date") else when,
        "time": when,
        "user_id": person["user"].pk,
        "name": person["name"],
        "payroll": person["payroll"] or "—",
        "id_number": person["id_number"] or "—",
        "department": person["department"] or "—",
        "role": person["role"],
        "kind": "Teacher" if person["kind"] == "teacher" else "Staff",
        "source": source,
        "action": action,
        "device": device or "—",
    }


def collect(school, filters):
    """Filtered people, daily log and per-person summary for a period."""
    people = _identities(school)
    visible = {pk: row for pk, row in people.items() if _matches(row, filters)}

    events = []
    if visible:
        attendance = (
            TeacherAttendance.objects
            .filter(date__range=(filters["start"], filters["end"]),
                    teacher_id__in=list(visible))
            .select_related("teacher")
        )
        for row in attendance:
            person = visible[row.teacher_id]
            if row.login_time:
                events.append(_event(person, row.login_time, SOURCE_PORTAL, "Login"))
            if row.logout_time:
                events.append(_event(person, row.logout_time, SOURCE_PORTAL, "Logout"))
            if row.status == "OffDuty":
                events.append(_event(
                    person, datetime.combine(row.date, time(8, 0)),
                    SOURCE_LEAVE, "Off duty", row.reason))

        scans = (
            BiometricScan.objects
            .filter(school=school,
                    scanned_at__date__range=(filters["start"], filters["end"]),
                    user_id__in=list(visible))
            .select_related("user")
        )
        for scan in scans:
            person = visible[scan.user_id]
            action = ACTION_IN if scan.direction == "in" else ACTION_OUT
            events.append(_event(person, scan.scanned_at, SOURCE_SCAN, action,
                                 scan.device_id))

        leave = (
            LeaveRequest.objects
            .filter(school=school, status="approved",
                    start_date__lte=filters["end"], end_date__gte=filters["start"],
                    user_id__in=list(visible))
            .select_related("user")
        )
        for request in leave:
            person = visible[request.user_id]
            first = max(request.start_date, filters["start"])
            last = min(request.end_date, filters["end"])
            day = first
            while day <= last:
                events.append(_event(
                    person, datetime.combine(day, time(8, 0)), SOURCE_LEAVE,
                    request.get_leave_type_display()))
                day += timedelta(days=1)

    # The same punch can arrive twice (device scan + portal login). Keep one
    # row per person/minute/direction, preferring the biometric record.
    normalised = {"Login": ACTION_IN, "Logout": ACTION_OUT}
    unique = {}
    for row in events:
        key = (
            row["user_id"],
            row["time"].replace(second=0, microsecond=0),
            normalised.get(row["action"], row["action"]),
        )
        current = unique.get(key)
        if current is None or (
            current["source"] == SOURCE_PORTAL and row["source"] == SOURCE_SCAN
        ):
            unique[key] = row
    events = list(unique.values())

    # Portal rows and scans can be naive or aware depending on the source, so
    # sort on the wall-clock timestamp instead of comparing the datetimes.
    events.sort(
        key=lambda row: (row["date"], row["time"].replace(tzinfo=None)),
        reverse=True,
    )

    summary = {}
    for row in events:
        person = summary.setdefault(row["user_id"], {
            "name": row["name"],
            "payroll": row["payroll"],
            "id_number": row["id_number"],
            "department": row["department"],
            "role": row["role"],
            "kind": row["kind"],
            "days": set(),
            "off_duty": set(),
            "first": None,
            "last": None,
            "events": 0,
        })
        person["events"] += 1
        if row["source"] == SOURCE_LEAVE:
            person["off_duty"].add(row["date"])
        else:
            person["days"].add(row["date"])
            person["first"] = row["time"] if person["first"] is None else min(person["first"], row["time"])
            person["last"] = row["time"] if person["last"] is None else max(person["last"], row["time"])

    rows = []
    for person in summary.values():
        hours = None
        if person["first"] and person["last"] and person["last"] > person["first"]:
            hours = round((person["last"] - person["first"]).total_seconds() / 3600, 1)
        rows.append({
            **{key: person[key] for key in
               ("name", "payroll", "id_number", "department", "role", "kind")},
            "days_present": len(person["days"]),
            "off_duty": len(person["off_duty"]),
            "events": person["events"],
            "first_seen": person["first"],
            "last_seen": person["last"],
            "hours": hours,
        })
    rows.sort(key=lambda row: (-row["days_present"], row["name"]))

    # Presence trend for the last 14 days of the selected period.
    trend = {}
    for offset in range(13, -1, -1):
        day = filters["end"] - timedelta(days=offset)
        if day < filters["start"]:
            continue
        trend[day] = 0
    for row in events:
        if row["date"] in trend and row["source"] != SOURCE_LEAVE:
            trend[row["date"]] += 1
    trend_rows = [
        {"date": day, "count": count,
         "width": min(round(count * 8, 1), 100)}
        for day, count in trend.items()
    ]

    departments = sorted({row["department"] for row in people.values() if row["department"]})
    kinds = {"teachers": sum(1 for row in visible.values() if row["kind"] == "teacher"),
             "staff": sum(1 for row in visible.values() if row["kind"] == "staff")}
    today = timezone.localdate()
    present_today = len({row["user_id"] for row in events
                         if row["date"] == today and row["source"] != SOURCE_LEAVE})
    on_leave_today = len({row["user_id"] for row in events
                          if row["date"] == today and row["source"] == SOURCE_LEAVE})
    return {
        "events": events,
        "rows": rows,
        "trend": trend_rows,
        "departments": departments,
        "kind_counts": kinds,
        "people_count": len(visible),
        "present_today": present_today,
        "on_leave_today": on_leave_today,
        "has_scans": any(row["source"] == SOURCE_SCAN for row in events),
        "has_portal": any(row["source"] == SOURCE_PORTAL for row in events),
    }


def dashboard_context(school, filters, params=None):
    data = collect(school, filters)
    params = params or {}
    query = "&".join(
        f"{key}={params.get(key, '')}"
        for key in ("from", "to", "q", "payroll", "department", "id_number", "kind")
        if params.get(key)
    )
    label = filters["start"].strftime("%d %b %Y")
    if filters["end"] != filters["start"]:
        label += " – " + filters["end"].strftime("%d %b %Y")
    return {
        "school": school,
        "filters": filters,
        "range_label": label,
        "querystring": query,
        "generated_on": timezone.now(),
        "event_limit": 400,
        **data,
    }


@login_required
@require_perm("can_manage_hr")
def biometric_dashboard(request):
    school = request.user.school
    if school is None:
        from django.http import Http404
        raise Http404("Attendance is only available inside a school.")
    filters = parse_filters(request.GET)
    context = dashboard_context(school, filters, request.GET)

    # Both tables are independently paginated at 20 rows so the page stays
    # short; filters still apply to the whole period before paging.
    people_page = Paginator(context["rows"], 20).get_page(
        request.GET.get("people_page")
    )
    events_page = Paginator(context["events"], 20).get_page(
        request.GET.get("events_page")
    )
    context.update({
        "rows": people_page.object_list,
        "people_page": people_page,
        "people_total": people_page.paginator.count,
        "events": events_page.object_list,
        "events_page": events_page,
        "event_total": events_page.paginator.count,
    })
    return render(request, "results/hr/biometric.html", context)


@login_required
@require_perm("can_manage_hr")
def biometric_csv_template(request):
    """The exact CSV shape the importer accepts, for device exports/relays."""
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        'attachment; filename="biometric-scans-template.csv"'
    )
    response.write("staff_email,direction,scanned_at,device_id\r\n")
    response.write(
        "teacher@example.com,in,2026-11-25T07:58:00+03:00,ZKGATE-01\r\n"
    )
    response.write(
        "teacher@example.com,out,2026-11-25T17:04:00+03:00,ZKGATE-01\r\n"
    )
    return response


@login_required
@require_perm("can_manage_hr")
def biometric_pdf(request):
    """The same filtered attendance, as a landscape A4 PDF."""
    school = request.user.school
    if school is None:
        from django.http import Http404
        raise Http404("Attendance is only available inside a school.")
    filters = parse_filters(request.GET)
    context = dashboard_context(school, filters, request.GET)
    html = render_to_string("results/hr/biometric_pdf.html", context, request=request)
    response = HttpResponse(content_type="application/pdf")
    stamp = timezone.localdate().strftime("%Y%m%d")
    response["Content-Disposition"] = (
        f'attachment; filename="attendance-{stamp}.pdf"'
    )
    result = pisa.CreatePDF(html, dest=response, encoding="utf-8")
    if result.err:
        response = HttpResponse(
            "The attendance PDF could not be generated.", status=500
        )
    return response
