"""Quick report export — powers the Reports dropdown on the school admin
dashboard.

Each report in the system is registered here with a data collector that
returns (title, headers, rows) scoped to the caller's school. The same data
feeds both the Excel (.xlsx via openpyxl) and PDF (via xhtml2pdf) exporters,
so every report in the dropdown can be downloaded in either format.
"""

import datetime
import os

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.template.loader import render_to_string
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from xhtml2pdf import pisa

try:  # Pillow is required to embed images; without it logos are skipped
    from openpyxl.drawing.image import Image as XLImage
except Exception:  # pragma: no cover
    XLImage = None

from .models import Attendance, Exam, Result, Student, TeacherAttendance
from . import grading
from .utils.performance import POINTS_MAP, performance_level  # legacy fallback
from .utils.school import get_school

# ---------------------------------------------------------------------------
# Report registry — add a new report here and it appears in the dropdown.
# ---------------------------------------------------------------------------
REPORTS = [
    # ``module`` maps each report to a sidebar permission key so the CEO's
    # School Governance module matrix also controls which reports a school's
    # users can generate (reports_menu is filtered by sidebar_perms).
    {"key": "academic", "label": "Academic Performance", "icon": "📘", "needs_exam": True, "module": "results"},
    {"key": "fee", "label": "Fee Report", "icon": "💰", "module": "fees"},
    {"key": "attendance", "label": "Attendance Report", "icon": "📅", "module": "attendance"},
    {"key": "teacher_attendance", "label": "Teacher Attendance", "icon": "🧑‍🏫", "module": "teacher_attendance"},
    {"key": "library_borrowings", "label": "Library Borrowings", "icon": "📚", "module": "library"},
    {"key": "library_overdue", "label": "Library Overdue", "icon": "⏰", "module": "library"},
    {"key": "sports_participation", "label": "Sports Participation", "icon": "🏆", "module": "sports"},
    {"key": "students", "label": "Student Directory", "icon": "🎓", "module": "students"},
]

REPORT_KEYS = {r["key"] for r in REPORTS}


# ---------------------------------------------------------------------------
# Data collectors — each returns (title, headers, rows)
# ---------------------------------------------------------------------------
def _collect_academic(school, exam=None, class_id=None, stream_id=None):
    """CBC-style per-exam report matching the sidebar 'Export Results (As Excel)'
    button: S/No, Student Name, then every subject with its performance level,
    then Total Marks, Total Points and Grand PL — students ranked in descending
    order of Total Points.

    Optional class_id / stream_id narrow the exported roster (Export Results
    tab filters); None keeps the whole-school behaviour."""
    from .models import Student as _Student, Subject as _Subject

    exam_name = exam.name if exam is not None else ""
    subjects = list(
        _Subject.objects.filter(school=school).values_list("name", flat=True)
        if school is not None else []
    )

    students = _Student.objects.filter(school=school) if school is not None else _Student.objects.none()
    if class_id:
        students = students.filter(student_class_id=class_id)
    if stream_id:
        students = students.filter(student_class__stream_id=stream_id)
    exam_results = Result.objects.filter(exam=exam, school=school) if (exam is not None and school is not None) else Result.objects.none()

    headers = ["S/No", "Student Name"]
    for subj in subjects:
        headers.append(subj)
        headers.append(f"PL {subj}")
    headers.extend(["Total Marks", "Total Points", "Grand PL"])

    # The school's active grading system drives every level/points value
    # (legacy CBC fallback when the school has none configured).
    gsys = grading.get_active_system(school)
    points_map = {item["grade_code"]: item["points"] for item in grading.grading_legend(grading_system=gsys)}

    ranked = []  # (total_points, row_without_sno)
    for student in students:
        row = [student.name]
        total_marks = 0
        total_points = 0
        for subj in subjects:
            res = exam_results.filter(student=student, subject__name__iexact=subj).first()
            if res is not None:
                marks = res.marks
                pl = grading.calculate_grade(marks, grading_system=gsys)["grade_code"]
            else:
                marks = 0
                pl = ""
            row.append(marks)
            row.append(pl)
            total_marks += marks
            total_points += points_map.get(pl, 0)
        grand_pl = (
            grading.calculate_grade(total_points // len(subjects), grading_system=gsys)["grade_code"]
            if subjects else ""
        )
        row.extend([total_marks, total_points, grand_pl])
        ranked.append((total_points, row))

    # Descending order by Total Points (user requirement)
    ranked.sort(key=lambda item: item[0], reverse=True)
    rows = [[sno] + row for sno, (_, row) in enumerate(ranked, start=1)]

    title = f"{school.name} - {exam_name} RESULTS" if (school is not None and exam_name) else "Academic Performance Report"
    scope = {"exam_name": exam_name}
    if class_id or stream_id:
        scope_bits = []
        if class_id:
            from .models import SchoolClass as _SC
            scope_bits.append(_SC.objects.filter(pk=class_id).values_list("name", flat=True).first() or "")
        if stream_id:
            from .models import Stream as _ST
            scope_bits.append(f"{_ST.objects.filter(pk=stream_id).values_list('name', flat=True).first() or ''} stream")
        scope["exam_name"] = " · ".join(b for b in [exam_name] + scope_bits if b)
    return title, headers, rows, scope


def _collect_fee(school):
    students = Student.objects.select_related("student_class")
    if school is not None:
        students = students.filter(school=school)
    students = students.order_by("name")[:2000]
    headers = ["Student ID", "Name", "Class", "Invoiced", "Paid", "Balance", "Status"]
    rows = [
        [s.student_id, s.name, s.student_class.name if s.student_class else "-",
         s.total_invoiced, s.total_paid, s.balance, s.status]
        for s in students
    ]
    return "Fee Report", headers, rows


def _collect_attendance(school):
    qs = Attendance.objects.select_related("student")
    if school is not None:
        qs = qs.filter(student__school=school)
    qs = qs.order_by("-date", "student__name")[:2000]
    headers = ["Student ID", "Student Name", "Date", "Status"]
    rows = [
        [a.student.student_id, a.student.name,
         a.date.strftime("%Y-%m-%d") if a.date else "-", a.status]
        for a in qs
    ]
    return "Attendance Report", headers, rows


def _collect_teacher_attendance(school):
    qs = TeacherAttendance.objects.select_related("teacher")
    if school is not None:
        qs = qs.filter(teacher__school=school)
    qs = qs.order_by("-date")[:2000]
    headers = ["Teacher", "Date", "Status", "Login Time", "Logout Time"]
    rows = [
        [t.teacher.username if t.teacher else "-",
         t.date.strftime("%Y-%m-%d") if t.date else "-", t.status,
         t.login_time.strftime("%Y-%m-%d %H:%M") if t.login_time else "-",
         t.logout_time.strftime("%Y-%m-%d %H:%M") if t.logout_time else "-"]
        for t in qs
    ]
    return "Teacher Attendance Report", headers, rows


def _collect_library_borrowings(school):
    from modules.library.models import BookLoan
    qs = BookLoan.objects.select_related("copy__book", "student", "borrower_user")
    if school is not None:
        qs = qs.filter(school=school)
    qs = qs.order_by("-borrowed_at")[:2000]
    headers = ["Book", "Barcode", "Borrower", "Type", "Borrowed", "Due", "Returned", "Status", "Renewals"]
    rows = [
        [loan.copy.book.title if loan.copy and loan.copy.book else "-",
         loan.copy.barcode if loan.copy else "-",
         loan.borrower_display() if hasattr(loan, "borrower_display") else "-",
         loan.get_loan_type_display() if hasattr(loan, "get_loan_type_display") else loan.loan_type,
         loan.borrowed_at.strftime("%Y-%m-%d %H:%M") if loan.borrowed_at else "-",
         loan.due_date.isoformat() if loan.due_date else "-",
         loan.returned_at.strftime("%Y-%m-%d %H:%M") if loan.returned_at else "-",
         loan.get_status_display() if hasattr(loan, "get_status_display") else loan.status,
         loan.renewal_count]
        for loan in qs
    ]
    return "Library Borrowings Report", headers, rows


def _collect_library_overdue(school):
    from modules.library.models import BookLoan
    today = datetime.date.today()
    qs = BookLoan.objects.filter(status="borrowed", due_date__lt=today).select_related("copy__book", "student")
    if school is not None:
        qs = qs.filter(school=school)
    qs = qs.order_by("due_date")[:2000]
    headers = ["Book", "Barcode", "Borrower", "Due Date", "Days Overdue"]
    rows = [
        [loan.copy.book.title if loan.copy and loan.copy.book else "-",
         loan.copy.barcode if loan.copy else "-",
         loan.borrower_display() if hasattr(loan, "borrower_display") else "-",
         loan.due_date.isoformat() if loan.due_date else "-",
         (today - loan.due_date).days if loan.due_date else "-"]
        for loan in qs
    ]
    return "Library Overdue Report", headers, rows


def _collect_sports_participation(school):
    from modules.sports.models import ClubMember, TeamMember
    team_qs = TeamMember.objects.filter(status="active").select_related("team", "student")
    club_qs = ClubMember.objects.filter(status="active").select_related("club", "student")
    if school is not None:
        team_qs = team_qs.filter(student__school=school)
        club_qs = club_qs.filter(student__school=school)
    headers = ["Student ID", "Student Name", "Team / Club", "Role / Position", "Kind"]
    rows = []
    for m in team_qs.order_by("student__name")[:1000]:
        rows.append([m.student.student_id, m.student.name, m.team.name if m.team else "-",
                     m.get_position_display() if hasattr(m, "get_position_display") else m.position,
                     "Team"])
    for m in club_qs.order_by("student__name")[:1000]:
        rows.append([m.student.student_id, m.student.name, m.club.name if m.club else "-",
                     m.get_role_display() if hasattr(m, "get_role_display") else m.role,
                     "Club"])
    return "Sports Participation Report", headers, rows


def _collect_students(school):
    students = Student.objects.select_related("student_class")
    if school is not None:
        students = students.filter(school=school)
    students = students.order_by("name")[:2000]
    headers = ["Student ID", "Name", "Gender", "Class", "Parent", "Parent Phone"]
    rows = [
        [s.student_id, s.name, s.gender or "-",
         s.student_class.name if s.student_class else "-",
         s.parent_name or "-", s.parent_phone or "-"]
        for s in students
    ]
    return "Student Directory Report", headers, rows


def _grade(marks):
    try:
        marks = float(marks)
    except (TypeError, ValueError):
        return "-"
    if marks >= 80:
        return "A"
    if marks >= 70:
        return "B"
    if marks >= 60:
        return "C"
    if marks >= 50:
        return "D"
    return "E"


_COLLECTORS = {
    "academic": _collect_academic,
    "fee": _collect_fee,
    "attendance": _collect_attendance,
    "teacher_attendance": _collect_teacher_attendance,
    "library_borrowings": _collect_library_borrowings,
    "library_overdue": _collect_library_overdue,
    "sports_participation": _collect_sports_participation,
    "students": _collect_students,
}


# ---------------------------------------------------------------------------
# Excel / PDF exporters
# ---------------------------------------------------------------------------
def _excel_response(title, headers, rows, filename, school=None, subtitle=""):
    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Report")[:31]

    start_row = 1
    last_col = chr(64 + min(max(len(headers), 1), 26))
    if school is not None:
        try:
            n_cols = max(len(headers), 4)
            mid_col = max(2, (n_cols // 2) - 1)
            # Row 1: school logo (top centre)
            if XLImage is not None and getattr(school, "logo", None):
                img = XLImage(school.logo.path)
                img.width = 52
                img.height = 52
                ws.add_image(img, f"{chr(64 + mid_col)}1")
            ws.row_dimensions[1].height = 56
            # Row 2: school name
            ws.merge_cells(f"A2:{last_col}2")
            ws["A2"] = school.name or ""
            ws["A2"].font = Font(size=16, bold=True)
            ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
            ws.row_dimensions[2].height = 24
            # Row 3: report title / exam name
            ws.merge_cells(f"A3:{last_col}3")
            ws["A3"] = subtitle or title
            ws["A3"].font = Font(size=12, bold=True)
            ws["A3"].alignment = Alignment(horizontal="center")
            start_row = 4
            # School name as a print footer watermark
            try:
                ws.oddFooter.center.text = f'&"Arial,Italic"&8{school.name} — EduData Hub'
            except Exception:
                pass
        except Exception:
            start_row = 1

    header_fill = PatternFill("solid", fgColor="163A5F")
    header_font = Font(color="FFFFFF", bold=True)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=start_row, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(rows, start_row + 1):
        for col, value in enumerate(row, 1):
            ws.cell(row=row_idx, column=col, value=value)

    if rows:
        ws.auto_filter.ref = f"A{start_row}:{last_col}{start_row + len(rows)}"
    ws.freeze_panes = f"A{start_row + 1}"
    for col_idx in range(1, len(headers) + 1):
        ws.column_dimensions[chr(64 + col_idx)].width = 24

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    wb.save(response)
    return response


def _link_callback(uri, rel):
    """Resolve /media/... URLs to real file paths so xhtml2pdf can embed the
    school logo in generated PDFs."""
    if uri.startswith(settings.MEDIA_URL):
        return os.path.join(settings.MEDIA_ROOT, uri[len(settings.MEDIA_URL):])
    return uri


def _pdf_response(request, title, headers, rows, filename, school=None, subtitle=""):
    school_name = school.name if school is not None else ""
    logo_url = ""
    if school is not None and getattr(school, "logo", None):
        logo_url = school.logo.url
    html = render_to_string("results/report_pdf.html", {
        "title": title,
        "subtitle": subtitle,
        "headers": headers,
        "rows": rows,
        "today": datetime.date.today(),
        "school_name": school_name,
        "school_logo_url": logo_url,
        "watermark": school_name,
    }, request=request)
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}.pdf"'
    pisa.CreatePDF(html, dest=response, link_callback=_link_callback)
    return response


# ---------------------------------------------------------------------------
# Dispatcher view — /reports/export/<key>/<excel|pdf>/
# ---------------------------------------------------------------------------
@login_required
def report_export(request, report_key, fmt):
    if report_key not in _COLLECTORS:
        raise Http404("Unknown report")
    if fmt not in ("excel", "pdf"):
        raise Http404("Unknown format")

    school = get_school(request.user)

    exam = None
    subtitle = ""
    if report_key == "academic":
        exam_id = request.GET.get("exam_id") or request.POST.get("exam_id")
        if exam_id:
            try:
                qs = Exam.objects.filter(pk=exam_id)
            except (ValueError, TypeError):
                qs = Exam.objects.none()
            if school is not None:
                qs = qs.filter(school=school)
            exam = qs.first()
            if exam is None:
                raise Http404("Exam not found")
        elif school is not None:
            # Fall back to the school's most recent exam so a plain export
            # still produces a report.
            exam = Exam.objects.filter(school=school).order_by("-id").first()
        title, headers, rows, extra = _collect_academic(school, exam)
        subtitle = extra.get("exam_name", "")
    else:
        title, headers, rows = _COLLECTORS[report_key](school)

    if fmt == "excel":
        return _excel_response(title, headers, rows, f"{report_key}_report", school=school, subtitle=subtitle)
    return _pdf_response(request, title, headers, rows, f"{report_key}_report", school=school, subtitle=subtitle)
