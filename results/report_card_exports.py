"""PDF and Excel exports for report cards, by class or term.

Uses the same helpers as the group analytics export (``analytics._sheet_title``,
``analytics._cell_text`` and the ``results/analytics_pdf.html`` board pack) and
the shared report card builder, so exported figures match the report cards.
"""
from __future__ import annotations

import io

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.text import slugify
from xhtml2pdf import pisa

REPORT_CARD_EXPORT_MAX_STUDENTS = 500


def _exam_label(exam):
    if exam is None:
        return ""
    parts = [exam.name]
    if exam.term:
        parts.append(exam.term.name)
    if exam.year:
        parts.append(str(exam.year))
    return " · ".join(parts)


def _pct(value):
    return "—" if value is None else f"{value}%"


def build_report_card_export_pack(school, exam, students, class_label="",
                                  term_label="", scope_label=""):
    """Build the sections/groups used by both the Excel and PDF exports."""
    from .report_cards import ReportCardCache, build_report_card_context

    cache = ReportCardCache()
    grouped = {}
    failures = []
    for student in students:
        ctx = build_report_card_context(student, exam, school, cache=cache)
        if not ctx.get("rows"):
            failures.append(student.name)
            continue
        class_name = (student.student_class.name
                      if student.student_class else "Unassigned class")
        grouped.setdefault(class_name, []).append((student, ctx))

    exam_label = _exam_label(exam)
    sections = []
    groups = []
    for class_name in sorted(grouped):
        items = grouped[class_name]
        class_key = slugify(class_name) or "class"
        subtitle = f"{exam_label} · {len(items)} student(s)"

        summary_rows = []
        sorted_items = sorted(
            items,
            key=lambda item: (
                item[1].get("position_class") is None,
                item[1].get("position_class") or 0,
                item[0].name.lower(),
            ),
        )
        for index, (student, ctx) in enumerate(sorted_items, 1):
            position = (f"{ctx['position_class']} / {ctx['class_size']}"
                        if ctx.get("position_class") else "—")
            summary_rows.append([
                index,
                student.name,
                student.student_id or "",
                ctx.get("total_marks", 0),
                ctx.get("total_out_of", 0),
                ctx.get("avg_pct", 0),
                ctx.get("overall_pl", ""),
                position,
                _pct(ctx.get("attendance")),
                ctx.get("pass_rate", 0),
            ])

        marks_rows = []
        for student, ctx in items:
            for row in ctx.get("rows") or []:
                marks_rows.append([
                    student.name,
                    student.student_id or "",
                    row.get("subject", ""),
                    row.get("marks", ""),
                    row.get("out_of", ""),
                    row.get("pct", ""),
                    row.get("grade", ""),
                    row.get("remark", ""),
                ])

        remark_rows = [
            [student.name, student.student_id or "",
             ctx.get("teacher_comment", ""), ctx.get("principal_remark", "")]
            for student, ctx in items
        ]

        class_sections = [
            {
                "key": f"{class_key}_summary_{len(sections)}",
                "class_name": class_name,
                "title": f"{class_name} — Report Card Summary",
                "subtitle": subtitle,
                "headers": [
                    "#", "Student", "Adm. No", "Total Marks", "Out Of",
                    "Average %", "Grade", "Class Position", "Attendance %",
                    "Pass Rate %",
                ],
                "rows": summary_rows,
                "empty": "No report cards in this class yet.",
                "ncols": 10,
            },
            {
                "key": f"{class_key}_marks_{len(sections) + 1}",
                "class_name": class_name,
                "title": f"{class_name} — Subject Marks",
                "subtitle": subtitle,
                "headers": [
                    "Student", "Adm. No", "Subject", "Marks", "Out Of",
                    "Percent %", "Grade", "Remark",
                ],
                "rows": marks_rows,
                "empty": "No subject marks in this class yet.",
                "ncols": 8,
            },
            {
                "key": f"{class_key}_remarks_{len(sections) + 2}",
                "class_name": class_name,
                "title": f"{class_name} — Report Card Remarks",
                "subtitle": subtitle,
                "headers": [
                    "Student", "Adm. No", "Class Teacher's Comment",
                    "Principal's Remark",
                ],
                "rows": remark_rows,
                "empty": "No remarks in this class yet.",
                "ncols": 4,
            },
        ]
        sections.extend(class_sections)
        groups.append({"tab_label": class_name, "sections": class_sections})

    if not scope_label:
        parts = [class_label or "All classes"]
        if term_label:
            parts.append(term_label)
        if exam_label:
            parts.append(exam_label)
        scope_label = " · ".join(p for p in parts if p)

    return {
        "school": school,
        "exam": exam,
        "exam_label": exam_label,
        "scope_label": scope_label,
        "sections": sections,
        "groups": groups,
        "failures": failures,
        "class_count": len(groups),
        "students_count": sum(len(items) for items in grouped.values()),
    }


def export_filename(school, exam, class_label="", ext="xlsx"):
    """Grade_9_Term_1_2026_Report_Cards.pdf (class only when selected)."""
    def part(value):
        return slugify(str(value)).replace("-", "_").title()

    parts = []
    if class_label:
        parts.append(part(class_label))
    if exam is not None:
        if exam.term:
            parts.append(part(exam.term.name))
        if exam.year:
            parts.append(str(exam.year))
    parts.append("Report_Cards")
    return "_".join(p for p in parts if p) + "." + ext


def report_card_xlsx_response(pack, filename):
    """Excel workbook: summary sheet plus one sheet per report card section."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from . import analytics as ana

    school = pack["school"]
    wb = Workbook()
    used = set()
    ws = wb.active
    ws.title = ana._sheet_title("Summary", used)
    ws["A1"] = school.name if school else "Report Cards"
    ws["A1"].font = Font(bold=True, size=15, color="12305A")
    ws["A2"] = f"Report cards · {pack['scope_label']}"
    ws["A2"].font = Font(size=10, color="64748B")
    ws["A3"] = timezone.localtime().strftime("Exported %d %b %Y, %H:%M")
    ws["A3"].font = Font(size=9, color="94A3B8")
    row = 5
    ws.cell(row=row, column=1, value="Students exported").font = Font(bold=True)
    ws.cell(row=row, column=2, value=pack["students_count"])
    row += 1
    ws.cell(row=row, column=1, value="Examination").font = Font(bold=True)
    ws.cell(row=row, column=2, value=pack["exam_label"])
    row += 1
    if pack.get("failures"):
        ws.cell(row=row, column=1,
                value="Skipped (no marks recorded)").font = Font(bold=True)
        ws.cell(row=row, column=2, value=", ".join(pack["failures"]))
        row += 1
    row += 1
    ws.cell(row=row, column=1, value="Sheets in this export").font = Font(bold=True)
    row += 1
    for section in pack["sections"]:
        ws.cell(row=row, column=1, value=section["title"])
        ws.cell(row=row, column=2, value=section.get("subtitle", ""))
        row += 1
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 42

    head_fill = PatternFill("solid", fgColor="087F5B")
    head_font = Font(bold=True, color="FFFFFF", size=10)
    for section in pack["sections"]:
        ws = wb.create_sheet(ana._sheet_title(section["title"], used))
        ws["A1"] = section["title"]
        ws["A1"].font = Font(bold=True, size=13, color="12305A")
        ws["A2"] = section.get("subtitle", "")
        ws["A2"].font = Font(size=9, color="64748B")
        row = 4
        headers = section.get("headers") or []
        if headers:
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.fill, cell.font = head_fill, head_font
                cell.alignment = Alignment(horizontal="center", wrap_text=True)
            ws.freeze_panes = ws.cell(row=row + 1, column=1)
            row += 1
            for data_row in section.get("rows") or []:
                for col, value in enumerate(data_row, 1):
                    ws.cell(row=row, column=col, value=ana._cell_text(value))
                row += 1
        else:
            ws.cell(row=row, column=1, value=section.get("empty") or "")
        for col in range(1, min(max(len(headers), 3), 12) + 1):
            ws.column_dimensions[get_column_letter(col)].width = 18
        ws.column_dimensions["A"].width = 26
        ws.sheet_view.showGridLines = False

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    wb.save(response)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def report_card_pdf_response(pack, filename):
    """Branded PDF board pack of the report card summary and marks tables."""
    from . import analytics as ana

    school = pack["school"]
    groups = []
    for group in pack["groups"]:
        rendered_sections = []
        for section in group["sections"]:
            rendered_sections.append({
                "title": section["title"],
                "subtitle": section.get("subtitle", ""),
                "headers": section.get("headers") or [],
                "rows": [[{"v": ana._cell_text(c)} for c in row]
                         for row in (section.get("rows") or [])],
                "ncols": max(len(section.get("headers") or []), 1),
                "empty": section.get("empty") or "No data in this scope yet.",
                "chart_png": "",
                "insights": [],
            })
        groups.append({"tab_label": group["tab_label"],
                       "sections": rendered_sections})

    insights = [
        f"Students: {pack['students_count']} · Classes: {pack['class_count']}",
        f"Examination: {pack['exam_label'] or '—'}",
    ]
    if pack.get("failures"):
        insights.append(
            f"{len(pack['failures'])} student(s) skipped: no marks recorded ("
            + ", ".join(pack["failures"]) + ").")

    html_content = render_to_string("results/analytics_pdf.html", {
        "title": "Report Cards Export",
        "school_logo_url": "",
        "school_name": school.name if school else "Report Cards",
        "report_heading": "Report Cards Export",
        "subtitle": pack["scope_label"],
        "today": timezone.localdate(),
        "watermark": (school.name[:14].upper() if school and school.name else "SCHOOL"),
        "kpi_band": [],
        "kpi_w": 100,
        "insights": insights,
        "groups": groups,
        "feature_on": True,
        "section_key": "",
        "grading_legend": "",
        "trend": [],
    })
    response = HttpResponse(content_type="application/pdf")
    status = pisa.CreatePDF(html_content, dest=response)
    if status.err:
        return HttpResponse("Could not generate the PDF.", status=500)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
