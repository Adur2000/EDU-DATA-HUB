"""Quick report export — powers the Reports dropdown on the school admin
dashboard.

Each report in the system is registered here with a data collector that
returns (title, headers, rows) scoped to the caller's school. The same data
feeds both the Excel (.xlsx via openpyxl) and PDF (via xhtml2pdf) exporters,
so every report in the dropdown can be downloaded in either format.
"""

import datetime

from django.http import Http404, HttpResponse
from django.template.loader import render_to_string
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from xhtml2pdf import pisa

from .models import Attendance, Result, Student, TeacherAttendance
from .utils.school import get_school

# ---------------------------------------------------------------------------
# Report registry — add a new report here and it appears in the dropdown.
# ---------------------------------------------------------------------------
REPORTS = [
    {"key": "academic", "label": "Academic Performance", "icon": "📘"},
    {"key": "fee", "label": "Fee Report", "icon": "💰"},
    {"key": "attendance", "label": "Attendance Report", "icon": "📅"},
    {"key": "teacher_attendance", "label": "Teacher Attendance", "icon": "🧑‍🏫"},
    {"key": "library_borrowings", "label": "Library Borrowings", "icon": "📚"},
    {"key": "library_overdue", "label": "Library Overdue", "icon": "⏰"},
    {"key": "sports_participation", "label": "Sports Participation", "icon": "🏆"},
    {"key": "students", "label": "Student Directory", "icon": "🎓"},
]

REPORT_KEYS = {r["key"] for r in REPORTS}


# ---------------------------------------------------------------------------
# Data collectors — each returns (title, headers, rows)
# ---------------------------------------------------------------------------
def _collect_academic(school):
    qs = Result.objects.select_related("student", "exam", "subject")
    if school is not None:
        qs = qs.filter(school=school)
    qs = qs.order_by("student__name", "exam__name", "subject__name")[:2000]
    headers = ["Student ID", "Student Name", "Exam", "Subject", "Marks", "Grade"]
    rows = [
        [r.student.student_id, r.student.name, r.exam.name if r.exam else "-",
         r.subject.name if r.subject else "-", r.marks,
         _grade(r.marks)]
        for r in qs
    ]
    return "Academic Performance Report", headers, rows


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
def _excel_response(title, headers, rows, filename):
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]

    header_fill = PatternFill("solid", fgColor="163A5F")
    header_font = Font(color="FFFFFF", bold=True)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(rows, 2):
        for col, value in enumerate(row, 1):
            ws.cell(row=row_idx, column=col, value=value)

    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"
    for col_idx in range(1, len(headers) + 1):
        ws.column_dimensions[chr(64 + col_idx)].width = 24

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    wb.save(response)
    return response


def _pdf_response(request, title, headers, rows, filename):
    html = render_to_string("results/report_pdf.html", {
        "title": title,
        "headers": headers,
        "rows": rows,
        "today": datetime.date.today(),
    }, request=request)
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}.pdf"'
    pisa.CreatePDF(html, dest=response)
    return response


# ---------------------------------------------------------------------------
# Dispatcher view — /reports/export/<key>/<excel|pdf>/
# ---------------------------------------------------------------------------
def report_export(request, report_key, fmt):
    if report_key not in _COLLECTORS:
        raise Http404("Unknown report")
    if fmt not in ("excel", "pdf"):
        raise Http404("Unknown format")

    school = get_school(request.user)
    title, headers, rows = _COLLECTORS[report_key](school)

    if fmt == "excel":
        return _excel_response(title, headers, rows, f"{report_key}_report")
    return _pdf_response(request, title, headers, rows, f"{report_key}_report")
