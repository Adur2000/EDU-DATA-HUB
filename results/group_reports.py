"""Board pack, benchmarks and the Control Tower health page (Gate 4, §9).

Numbers come from the stored nightly snapshots (:mod:`results.snapshots`) so a
board pack or a benchmark scorecard never scans live fee, payroll, attendance
or result tables across every school. Every figure carries the snapshot date
it came from ("as of"), and group totals are the sum (or mean, for rates) of
the schools listed right below them.

PDF uses xhtml2pdf and Excel uses openpyxl — the same two libraries the
existing analytics exports already depend on.
"""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Max
from django.template.loader import render_to_string
from django.utils import timezone

from . import snapshots
from .models import (
    ApprovalRequest,
    AuditLog,
    OrganisationMembership,
    School,
    SchoolAdmin,
    SchoolKpiSnapshot,
    User,
)

MONEY = snapshots.MONEY_KEYS


def _decimal(value):
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _rate(numerator, denominator):
    if not denominator:
        return None
    return round(float(numerator) / float(denominator) * 100, 1)


def school_figures(schools, on_date=None):
    """Snapshot rows enriched with the derived ratios a board pack shows."""
    rows = snapshots.snapshot_rows(schools, on_date)
    for row in rows:
        billed = _decimal(row.get("fees_billed"))
        collected = _decimal(row.get("fees_collected"))
        students = row.get("students") or 0
        row["collection_rate"] = _rate(collected, billed)
        row["payroll_per_student"] = (
            round(float(_decimal(row.get("payroll_net"))) / students, 2)
            if students else None)
        row["catering_per_student"] = (
            round(float(_decimal(row.get("catering_budget"))) / students, 2)
            if students else None)
        row["collection_rate"] = (
            round(row["collection_rate"], 1)
            if row["collection_rate"] is not None else None)
    return rows


def build_board_pack(organisation, schools, *, on_date=None, user=None):
    """The data behind both the PDF and the Excel board pack."""
    on_date = on_date or timezone.localdate()
    rows = school_figures(schools, on_date)
    totals = snapshots.totals_for(rows)
    students = totals.get("students") or 0
    totals["collection_rate"] = _rate(
        totals.get("fees_collected") or 0, totals.get("fees_billed") or 0)
    totals["payroll_per_student"] = (
        round(float(totals.get("payroll_net") or 0) / students, 2)
        if students else None)
    totals["catering_per_student"] = (
        round(float(totals.get("catering_budget") or 0) / students, 2)
        if students else None)

    oldest = min((row["as_of"] for row in rows if row["as_of"]), default=None)
    return {
        "organisation": organisation,
        "rows": rows,
        "totals": totals,
        "as_of": oldest,
        "generated_at": timezone.localtime(),
        "generated_by": (
            (user.get_full_name() or user.username) if user else "System"),
        "student_count": students,
        "school_count": len(rows),
        "metric_definitions": snapshots.METRIC_DEFINITIONS,
        "missing": [row["school"].name for row in rows if not row["has_snapshot"]],
    }


# ------------------------------------------------------------------- PDF
def board_pack_pdf(pack):
    """Render the board pack to PDF bytes (xhtml2pdf, already a dependency)."""
    from xhtml2pdf import pisa

    from io import BytesIO

    html = render_to_string(
        "results/organisation/board_pack_pdf.html", pack)
    buffer = BytesIO()
    result = pisa.CreatePDF(html, dest=buffer, encoding="utf-8")
    if result.err:
        raise RuntimeError("PDF generation failed")
    return buffer.getvalue()


# ----------------------------------------------------------------- Excel
def board_pack_workbook(pack):
    """Render the board pack to an .xlsx workbook (openpyxl)."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    bold = Font(bold=True)

    summary["A1"] = f"{pack['organisation'].name} — Board pack"
    summary["A1"].font = Font(bold=True, size=14)
    summary["A2"] = f"As of {pack['as_of'] or 'no snapshot'}"
    summary["A3"] = f"Generated {pack['generated_at']:%d %b %Y %H:%M} by {pack['generated_by']}"
    summary["A5"] = "Metric"
    summary["B5"] = "Group total"
    summary["A5"].font = bold
    summary["B5"].font = bold
    for index, definition in enumerate(pack["metric_definitions"], start=6):
        key = definition["key"]
        value = pack["totals"].get(key)
        summary.cell(row=index, column=1, value=definition["label"])
        summary.cell(row=index, column=2,
                     value="—" if value is None else float(value)
                     if not isinstance(value, int) else value)

    schools = workbook.create_sheet("Schools")
    headers = ["School", "As of"] + [d["label"] for d in pack["metric_definitions"]]
    schools.append(headers)
    for cell in schools[1]:
        cell.font = bold
    for row in pack["rows"]:
        values = [row["school"].name,
                  row["as_of"].isoformat() if row["as_of"] else "—"]
        for definition in pack["metric_definitions"]:
            value = row["metrics"].get(definition["key"])
            values.append("—" if value is None else value)
        schools.append(values)

    ratios = workbook.create_sheet("Ratios")
    ratios.append(["School", "Fee collection %", "Payroll per learner",
                   "Kitchen budget per learner"])
    for cell in ratios[1]:
        cell.font = bold
    for row in pack["rows"]:
        ratios.append([
            row["school"].name,
            row["collection_rate"],
            row["payroll_per_student"],
            row["catering_per_student"],
        ])

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ------------------------------------------------------------- benchmarks
BENCHMARK_METRICS = (
    ("collection_rate", "Fee collection %", "higher"),
    ("attendance_rate", "Attendance %", "higher"),
    ("mean_score", "Mean score", "higher"),
    ("payroll_per_student", "Cost per learner (payroll)", "lower"),
    ("catering_per_student", "Catering per learner", "lower"),
)


def _median(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return round(values[middle], 1)
    return round((values[middle - 1] + values[middle]) / 2, 1)


def benchmark_scorecard(schools, on_date=None):
    """Compare the group's own schools only (spec §9).

    Returns rows with each metric, its rank inside the group and the group
    median. A school with no value for a metric is ranked last for that metric
    and never treated as zero.
    """
    rows = school_figures(schools, on_date)
    medians = {
        key: _median([row.get(key) for row in rows])
        for key, _label, _direction in BENCHMARK_METRICS
    }
    for key, _label, direction in BENCHMARK_METRICS:
        valued = [row for row in rows if row.get(key) is not None]
        reverse = direction == "higher"
        valued.sort(key=lambda row: row[key], reverse=reverse)
        for position, row in enumerate(valued, start=1):
            row.setdefault("ranks", {})[key] = position
        for row in rows:
            row.setdefault("ranks", {}).setdefault(key, None)
    for row in rows:
        row["cells"] = [
            {
                "label": label,
                "value": row.get(key),
                "rank": (row.get("ranks") or {}).get(key),
            }
            for key, label, _direction in BENCHMARK_METRICS
        ]
    return {
        "rows": rows,
        "medians": medians,
        "median_cells": [medians[key] for key, _l, _d in BENCHMARK_METRICS],
        "metrics": BENCHMARK_METRICS,
        "as_of": min((row["as_of"] for row in rows if row["as_of"]),
                     default=None),
    }


# ----------------------------------------------------------- group health
def group_health(organisation):
    """Per-school freshness, logins, approvals and failed background jobs."""
    schools = list(organisation.schools.order_by("name"))
    ids = [school.pk for school in schools]
    now = timezone.now()
    day_ago = now - timedelta(hours=24)

    latest_snapshots = dict(
        SchoolKpiSnapshot.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(last=Max("date")))
    last_activity = dict(
        AuditLog.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(last=Max("timestamp")))
    last_login = dict(
        User.objects.filter(schooladmin__school_id__in=ids)
        .values_list("schooladmin__school_id").annotate(last=Max("last_login")))
    pending = dict(
        ApprovalRequest.objects.filter(organisation=organisation, status="pending")
        .values_list("school_id").annotate(n=Count("id")))
    errors = dict(
        AuditLog.objects.filter(school_id__in=ids, outcome="error",
                                timestamp__gte=day_ago)
        .values_list("school_id").annotate(n=Count("id")))

    failed_email = {}
    failed_sms = {}
    try:
        from modules.email.models import EmailLog

        failed_email = dict(
            EmailLog.objects.filter(school_id__in=ids, status="failed",
                                    created_at__gte=day_ago)
            .values_list("school_id").annotate(n=Count("id")))
    except Exception:
        failed_email = {}
    try:
        from modules.sms.models import SmsLog

        failed_sms = dict(
            SmsLog.objects.filter(school_id__in=ids, status="failed",
                                  created_at__gte=day_ago)
            .values_list("school_id").annotate(n=Count("id")))
    except Exception:
        failed_sms = {}

    rows = []
    for school in schools:
        snapshot_date = latest_snapshots.get(school.pk)
        stale = snapshot_date is None or snapshot_date < (now.date() - timedelta(days=2))
        rows.append({
            "school": school,
            "snapshot_date": snapshot_date,
            "last_activity": last_activity.get(school.pk),
            "last_login": last_login.get(school.pk),
            "pending_approvals": pending.get(school.pk, 0),
            "failed_jobs": errors.get(school.pk, 0) + failed_email.get(school.pk, 0)
            + failed_sms.get(school.pk, 0),
            "stale": stale,
        })
    return {
        "organisation": organisation,
        "rows": rows,
        "members": organisation.memberships.filter(status="active").count(),
        "as_of": now,
        "stale_count": sum(1 for row in rows if row["stale"]),
    }
