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
    """(title, headers, rows) for one campus, honouring an optional range.

    Reports flagged ``needs_exam`` (academic performance) have nothing to
    report without one, so each campus uses the exam supplied by the caller
    when it belongs to that campus, otherwise its latest exam. The school
    admin's export already falls back to the latest exam; the group workbook
    must do the same per campus, or every sheet comes out empty.
    """
    collector = _COLLECTORS[report_key]
    if report_key == "academic":
        chosen = (exam if exam is not None and exam.school_id == campus.pk
                  else _latest_exam(campus))
        # _collect_academic also returns a scope dict; only three are needed.
        return collector(campus, chosen)[:3]
    if report_key in DATED_REPORTS and (start or end):
        return collector(campus, start=start, end=end)[:3]
    return collector(campus)[:3]


def _summary_rows(group):
    """Per-campus headline figures plus the group total, for the summary."""
    rows, totals = group_office.campus_metrics(group)
    out = []
    for row in rows:
        out.append([
            row["school"].name,
            row["students"],
            row["teachers"],
            (round(row["attendance_pct"], 1)
             if row["attendance_pct"] is not None else "—"),
            (row["score_value"] if row["score_value"] is not None else "—"),
            float(row["billed"]),
            float(row["collected"]),
            float(row["outstanding"]),
        ])
    out.append([
        "Group total",
        totals["students"],
        totals["teachers"],
        (round(totals["attendance_pct"], 1)
         if totals["attendance_pct"] is not None else "—"),
        (totals["score"] if totals["score"] is not None else "—"),
        float(totals["billed"]),
        float(totals["collected"]),
        float(totals["outstanding"]),
    ])
    return out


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


def _write_sheet(ws, title, subtitle, headers, rows):
    """Masthead, header row and data on one worksheet."""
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
    """Summary sheet plus one detailed sheet per campus."""
    label = report_label(report_key)
    wb = Workbook()
    ws = wb.active
    ws.title = "Group summary"
    subtitle = f"{label} · {len(campuses)} campuses · generated {datetime.date.today()}"
    _write_sheet(ws, f"{group.name} — group summary", subtitle,
                 SUMMARY_HEADERS, _summary_rows(group))

    used = {"Group summary"}
    for campus in campuses:
        title, headers, rows = _collect(
            campus, report_key, start=start, end=end, exam=exam)
        sheet = wb.create_sheet(_sheet_title(campus.name, used))
        detail_subtitle = (
            f"{title} · {campus.code} · generated {datetime.date.today()}")
        _write_sheet(sheet, campus.name, detail_subtitle, headers, rows)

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

    if campus is not None:
        title, headers, rows = _collect(
            campus, report_key, start=start, end=end, exam=exam)
        subtitle = ""
        if start or end:
            subtitle = (f"{start} to {end}" if start and end
                        else f"from {start}" if start else f"until {end}")
        filename = f"group_{report_key}_report"
        if fmt == "excel":
            return _excel_response(title, headers, rows, filename,
                                   school=campus, subtitle=subtitle)
        return _pdf_response(request, title, headers, rows, filename,
                             school=campus, subtitle=subtitle)

    if fmt == "excel":
        return _group_workbook(
            request, group, report_key, campuses, start, end, exam=exam)

    label = report_label(report_key)
    title = f"{group.name} — group {label.lower()}"
    return _pdf_response(request, title, SUMMARY_HEADERS, _summary_rows(group),
                         f"group_{report_key}_report")
