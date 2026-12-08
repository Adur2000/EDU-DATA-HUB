"""Head-office report exports — one report for the whole group.

The school admin's Reports menu exports a report for one school
(:mod:`results.report_exports` resolves the school from the logged-in user).
A group head office reports on every campus at once, so this module reuses the
same collectors but scopes them to the group's own campuses:

* **All campuses** — an Excel workbook with a group summary sheet followed by
  one sheet per campus, and a PDF of the group summary. Nothing is fetched for
  a school outside the group.
* **One campus** — that campus's ordinary detailed report, exactly as its own
  admin would download.

Every collector already accepts a school (or runs grouped queries for the
group summary), so an export costs one query set per campus, on demand —
never a per-campus loop when the group dashboard is merely rendered.
"""
import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import group_office
from .group_access import campus_queryset
from .models import Exam
from .report_exports import (
    DATED_REPORTS, REPORTS, _COLLECTORS, _excel_response, _pdf_response,
)

SUMMARY_HEADERS = [
    "Campus", "Students", "Teachers", "Attendance %", "Avg score",
    "Billed (KES)", "Collected (KES)", "Outstanding (KES)",
]

HEADER_FILL = PatternFill("solid", fgColor="163A5F")
HEADER_FONT = Font(color="FFFFFF", bold=True)


def report_label(report_key):
    for report in REPORTS:
        if report["key"] == report_key:
            return report["label"]
    return report_key.replace("_", " ").title()


def _iso(value):
    try:
        return datetime.date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _date_range(request):
    start = _iso(request.GET.get("start", ""))
    end = _iso(request.GET.get("end", ""))
    if start and end and end < start:
        start, end = end, start
    return start, end


def _latest_exam(campus):
    """The campus's most recent exam, the same fallback the school admin's
    export uses when no exam id is supplied."""
    return Exam.objects.filter(school=campus).order_by("-id").first()


def _collect(campus, report_key, start=None, end=None, exam=None):
    """(title, headers, rows, note) for one campus, honouring a range.

    Reports flagged ``needs_exam`` (academic performance) have nothing to
    report without one, so each campus uses the exam supplied by the caller
    when it belongs to that campus, otherwise its latest exam. The school
    admin's export already falls back to the latest exam; the group workbook
    must do the same per campus, or every sheet comes out empty. A campus
    with no exam at all gets an explicit note instead of a blank roster, so
    the sheet cannot be mistaken for a failed export.
    """
    collector = _COLLECTORS[report_key]
    if report_key == "academic":
        chosen = (exam if exam is not None and exam.school_id == campus.pk
                  else _latest_exam(campus))
        # _collect_academic also returns a scope dict; only three are needed.
        title, headers, rows, _scope = collector(campus, chosen)
        if chosen is None:
            # Without an exam the roster would be blank marks, which reads as
            # a failed export. Say why instead and leave the table empty.
            return (title, headers, [],
                    "No exam on file for this campus — nothing to report yet. "
                    "Add an exam and marks, then export again.")
        return title, headers, rows, ""
    if report_key in DATED_REPORTS and (start or end):
        return collector(campus, start=start, end=end)[:3] + ("",)
    return collector(campus)[:3] + ("",)


def _summary_rows(group, counts=None):
    """Per-campus headline figures plus the group total, for the summary.

    ``counts`` (campus pk -> rows collected) is supplied for a dated report
    exported with a From/To range, so the summary reflects the same period as
    the campus sheets instead of standing outside it.
    """
    rows, totals = group_office.campus_metrics(group)
    out = []
    for row in rows:
        values = [
            row["school"].name,
            row["students"],
            row["teachers"],
            (round(row["attendance_pct"], 1)
             if row["attendance_pct"] is not None else "—"),
            (row["score_value"] if row["score_value"] is not None else "—"),
            float(row["billed"]),
            float(row["collected"]),
            float(row["outstanding"]),
        ]
        if counts is not None:
            values.append(counts.get(row["school"].pk, 0))
        out.append(values)
    total = [
        "Group total",
        totals["students"],
        totals["teachers"],
        (round(totals["attendance_pct"], 1)
         if totals["attendance_pct"] is not None else "—"),
        (totals["score"] if totals["score"] is not None else "—"),
        float(totals["billed"]),
        float(totals["collected"]),
        float(totals["outstanding"]),
    ]
    if counts is not None:
        total.append(sum(counts.values()))
    out.append(total)
    return out


def _range_label(start, end):
    if start and end:
        return f"{start} to {end}"
    if start:
        return f"from {start}"
    if end:
        return f"until {end}"
    return ""


def _sheet_title(name, used):
    clean = "".join("-" if ch in ":\\/?*[]" else ch for ch in (name or "Campus"))
    clean = clean.strip() or "Campus"
    title = clean[:31]
    suffix = 2
    while title in used:
        tail = f" ({suffix})"
        title = f"{clean[:31 - len(tail)]}{tail}"
        suffix += 1
    used.add(title)
    return title


def _write_sheet(ws, title, subtitle, headers, rows, note=""):
    """Masthead, optional note, header row and data on one worksheet."""
    n_cols = max(len(headers), 1)
    last_col = get_column_letter(n_cols)

    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = title
    ws["A1"].font = Font(size=14, bold=True)
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22

    ws.merge_cells(f"A2:{last_col}2")
    ws["A2"] = subtitle
    ws["A2"].font = Font(size=10, italic=True)
    ws["A2"].alignment = Alignment(horizontal="center")

    header_row = 3
    if note:
        ws.merge_cells(f"A3:{last_col}3")
        ws["A3"] = note
        ws["A3"].font = Font(size=10, bold=True, color="9A3412")
        ws["A3"].alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[3].height = 20
        header_row = 4
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(rows, header_row + 1):
        for col, value in enumerate(row, 1):
            ws.cell(row=row_idx, column=col, value=value)

    if rows:
        ws.auto_filter.ref = f"A{header_row}:{last_col}{header_row + len(rows)}"
    ws.freeze_panes = f"A{header_row + 1}"
    for col in range(1, n_cols + 1):
        ws.column_dimensions[get_column_letter(col)].width = 22


def _group_workbook(request, group, report_key, campuses, start, end, exam=None):
    """Summary sheet plus one detailed sheet per campus.

    A dated report with a range is collected once per campus up front: the
    same rows feed that campus's sheet and its "Records in range" count on
    the summary, so the two can never disagree and no report is built twice.
    """
    label = report_label(report_key)
    dated = report_key in DATED_REPORTS and bool(start or end)
    workbook_headers = list(SUMMARY_HEADERS)

    collected = None
    if dated:
        collected = [
            (campus, *_collect(campus, report_key, start=start, end=end,
                               exam=exam))
            for campus in campuses
        ]
        counts = {campus.pk: len(rows)
                  for campus, _title, _headers, rows, _note in collected}
        summary_rows = _summary_rows(group, counts=counts)
        workbook_headers.append("Records in range")
    else:
        summary_rows = _summary_rows(group)

    range_note = _range_label(start, end)
    subtitle = f"{label} · {len(campuses)} campuses"
    if range_note:
        subtitle += f" · {range_note}"
    subtitle += f" · generated {datetime.date.today()}"

    wb = Workbook()
    ws = wb.active
    ws.title = "Group summary"
    _write_sheet(ws, f"{group.name} — group summary", subtitle,
                 workbook_headers, summary_rows)

    if collected is None:
        collected = [
            (campus, *_collect(campus, report_key, start=start, end=end,
                               exam=exam))
            for campus in campuses
        ]

    used = {"Group summary"}
    for campus, title, headers, rows, note in collected:
        sheet = wb.create_sheet(_sheet_title(campus.name, used))
        detail_subtitle = f"{title} · {campus.code}"
        if range_note:
            detail_subtitle += f" · {range_note}"
        detail_subtitle += f" · generated {datetime.date.today()}"
        _write_sheet(sheet, campus.name, detail_subtitle, headers, rows,
                     note=note)

    from django.http import HttpResponse

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument"
                     ".spreadsheetml.sheet")
    response["Content-Disposition"] = (
        f'attachment; filename="group_{report_key}_report.xlsx"')
    wb.save(response)
    return response


def export(request, group, report_key, fmt):
    """Build the export for ``report_key`` in ``fmt`` (excel or pdf).

    The campus comes from the scope bar: no ``?campus=`` means every campus in
    the group. Only campuses linked to this group are ever queried.
    """
    from django.http import Http404

    if report_key not in _COLLECTORS or fmt not in ("excel", "pdf"):
        raise Http404("Unknown report")

    # An optional ?exam=<id> pins a specific exam for the campus that owns it;
    # without one every campus reports its own latest exam. An exam outside
    # this group is ignored rather than read.
    exam = None
    raw_exam = (request.GET.get("exam") or "").strip()
    if raw_exam.isdigit():
        exam = (Exam.objects
                .filter(pk=int(raw_exam), school__group=group)
                .select_related("school").first())

    campus, _options, _label = group_office.scope_context(request, group)
    campuses = [campus] if campus is not None else list(campus_queryset(group))
    start, end = _date_range(request)

    if not campuses:
        raise Http404("This group has no campuses")

    range_note = _range_label(start, end)

    if campus is not None:
        title, headers, rows, note = _collect(
            campus, report_key, start=start, end=end, exam=exam)
        filename = f"group_{report_key}_report"
        if fmt == "excel":
            return _excel_response(title, headers, rows, filename,
                                   school=campus, subtitle=range_note,
                                   note=note)
        return _pdf_response(request, title, headers, rows, filename,
                             school=campus,
                             subtitle=" · ".join(filter(None, [range_note, note])))

    if fmt == "excel":
        return _group_workbook(
            request, group, report_key, campuses, start, end, exam=exam)

    # Group summary PDF: a dated report with a range also summarises that
    # period per campus ("Records in range"), not just the all-time figures.
    label = report_label(report_key)
    title = f"{group.name} — group {label.lower()}"
    headers = list(SUMMARY_HEADERS)
    if report_key in DATED_REPORTS and range_note:
        counts = {
            school.pk: len(_collect(school, report_key, start=start,
                                    end=end, exam=exam)[2])
            for school in campuses
        }
        rows = _summary_rows(group, counts=counts)
        headers.append("Records in range")
        title += f" · {range_note}"
    else:
        rows = _summary_rows(group)
    return _pdf_response(request, title, headers, rows,
                         f"group_{report_key}_report")
