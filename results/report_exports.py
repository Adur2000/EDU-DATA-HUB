"""Quick report export — powers the Reports dropdown on the school admin
dashboard.

Each report in the system is registered here with a data collector that
returns (title, headers, rows) scoped to the caller's school. The same data
feeds both the Excel (.xlsx via openpyxl) and PDF (via xhtml2pdf) exporters,
so every report in the dropdown can be downloaded in either format.
"""

import datetime
import io
import os
import re

# Money rendered as "1,234.00" is converted back to a real number in Excel so
# totals, sorting and charts work, while the PDF keeps the readable format.
_MONEY_TEXT = re.compile(r"^-?\d{1,3}(,\d{3})*(\.\d{2})$")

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
    {"key": "discipline", "label": "Discipline & Merits", "icon": "⚖️", "module": "discipline"},
    {"key": "transport", "label": "Transport Roster", "icon": "🚌", "module": "transport"},
    {"key": "health_visits", "label": "Clinic Visits", "icon": "🏥", "module": "health"},
    {"key": "boarding", "label": "Boarding Allocation", "icon": "🛏️", "module": "accommodation"},
    {"key": "staff_directory", "label": "Staff Directory", "icon": "🗂️", "module": "staff"},
    {"key": "payroll", "label": "Payroll Register", "icon": "🧾", "module": "hr"},
]

# Reports whose rows carry a date dimension — the dashboard dialog offers an
# optional From/To range for these, and ``report_export`` honours
# ``?start=YYYY-MM-DD&end=YYYY-MM-DD``. Static directories (students, fee
# aggregates, rosters…) stay full-export only.
DATED_REPORTS = {
    "attendance", "teacher_attendance", "library_borrowings",
    "library_overdue", "discipline", "health_visits", "boarding",
    "staff_directory",
}
for _r in REPORTS:
    _r["dated"] = _r["key"] in DATED_REPORTS

REPORT_KEYS = {r["key"] for r in REPORTS}


# ---------------------------------------------------------------------------
# Data collectors — each returns (title, headers, rows)
# ---------------------------------------------------------------------------
def _apply_date_range(qs, field, start, end, is_datetime=False):
    """Optional From/To narrowing for dated reports — inclusive of both
    ends (a DateTime field on the end side runs through that whole day)."""
    if start:
        qs = qs.filter(**{f"{field}__gte": start})
    if end:
        if is_datetime:
            qs = qs.filter(**{f"{field}__lt": end + datetime.timedelta(days=1)})
        else:
            qs = qs.filter(**{f"{field}__lte": end})
    return qs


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

    # One lookup query for the whole exam. The loop below used to run
    # exam_results.filter(student=..., subject__name__iexact=...).first()
    # for every student × subject pair, so a 500-student, 12-subject export
    # fired 6000 queries before writing a single row.
    marks_by_student_subject = {}
    if exam is not None and school is not None:
        for student_id, subject_name, marks in (
            exam_results.values_list("student_id", "subject__name", "marks")
            .order_by("pk")
        ):
            key = (student_id, (subject_name or "").strip().lower())
            # .first() semantics: the earliest row wins for a duplicate pair.
            marks_by_student_subject.setdefault(key, marks)

    headers = ["S/No", "Student Name"]
    for subj in subjects:
        headers.append(subj)
        headers.append(f"PL {subj}")
    headers.extend(["Total Marks", "Total Points", "Grand PL"])

    # The school's active grading system drives every level/points value
    # (legacy CBC fallback when the school has none configured).
    gsys = grading.get_active_system(school)

    # Points lookup for the Grand PL grade used when a student is missing a
    # subject entirely (their average grade needs points for every band).
    legend_all = grading.grading_legend(grading_system=gsys)
    points_map = {item["grade_code"]: item["points"] for item in legend_all}
    band_of = {item["grade_code"]: item["points"] for item in legend_all}
    rank_codes = [
        code for _, code in sorted(
            ((item["points"], item["grade_code"]) for item in legend_all),
            reverse=True,
        )
    ]

    def _grade_from_points(total_points, count):
        """Average the points across subjects done, then map back to the
        grade band that carries that point value."""
        if not count:
            return ""
        avg = total_points / count
        for code in rank_codes:
            if points_map.get(code, 0) <= avg:
                return code
        return rank_codes[-1] if rank_codes else ""

    ranked = []  # (total_points, row_without_sno)
    for student in students:
        row = [student.name]
        total_marks = 0
        total_points = 0
        subjects_done = 0
        for subj in subjects:
            marks = marks_by_student_subject.get(
                (student.id, (subj or "").strip().lower())
            )
            if marks is not None:
                pl = grading.calculate_grade(marks, grading_system=gsys)["grade_code"]
                total_marks += marks
                total_points += points_map.get(pl, 0)
                subjects_done += 1
            else:
                marks = ""
                pl = ""
            row.append(marks)
            row.append(pl)
        # Grand PL = the combined performance level of every subject the
        # student actually sat (average of those subject points, mapped back
        # to the band with that point value) — not divided by all subjects.
        grand_pl = _grade_from_points(total_points, subjects_done)
        row.extend([total_marks, total_points, grand_pl])
        ranked.append((total_points, row))

    # Descending order by Total Points (user requirement)
    ranked.sort(key=lambda item: item[0], reverse=True)
    rows = [[sno] + row for sno, (_, row) in enumerate(ranked, start=1)]

    title = f"{school.name} - {exam_name} RESULTS" if (school is not None and exam_name) else "Academic Performance Report"
    scope_bits = []
    if class_id:
        from .models import SchoolClass as _SC
        scope_bits.append(_SC.objects.filter(pk=class_id).values_list("name", flat=True).first() or "")
    if stream_id:
        from .models import Stream as _ST
        scope_bits.append(f"{_ST.objects.filter(pk=stream_id).values_list('name', flat=True).first() or ''} stream")
    scope_bits = [b for b in scope_bits if b]
    scope = {
        # Excel subtitle: exam plus scope. PDF keeps scope_bits separately -
        # its heading already ends with the exam name, so repeating it there
        # would print the exam twice on the blue title line.
        "exam_name": " · ".join([b for b in [exam_name] + scope_bits if b]),
        "scope_bits": scope_bits,
    }
    return title, headers, rows, scope


def _collect_fee(school):
    from decimal import Decimal as _Decimal

    from django.db.models import Sum as _Sum

    from .models import Fee as _Fee, Invoice as _Invoice

    students = Student.objects.select_related("student_class")
    if school is not None:
        students = students.filter(school=school)
    student_rows = list(students.order_by("name")[:2000])

    # Batched totals: s.total_invoiced / s.total_paid / s.balance / s.status
    # are per-student aggregates, which cost 4 queries per row (74 for this
    # school's 9 students). Two group-by queries give the identical figures.
    ids = [s.id for s in student_rows]
    invoiced = dict(
        _Invoice.objects.filter(student_id__in=ids)
        .values("student_id").annotate(t=_Sum("grand_total"))
        .values_list("student_id", "t")
    ) if ids else {}
    paid = dict(
        _Fee.objects.filter(student_id__in=ids)
        .values("student_id").annotate(t=_Sum("amount"))
        .values_list("student_id", "t")
    ) if ids else {}

    headers = ["Student ID", "Name", "Class", "Invoiced", "Paid", "Balance", "Status"]
    rows = []
    for s in student_rows:
        billed = invoiced.get(s.id) or _Decimal("0")
        settled = paid.get(s.id) or _Decimal("0")
        balance = billed - settled
        if billed == 0:
            status = "No Invoice"
        elif balance <= 0:
            status = "Cleared"
        elif settled > 0:
            status = "Partial"
        else:
            status = "Pending"
        rows.append([
            s.student_id, s.name,
            s.student_class.name if s.student_class else "-",
            billed, settled, balance, status,
        ])
    return "Fee Report", headers, rows


def _collect_attendance(school, start=None, end=None):
    qs = Attendance.objects.select_related("student")
    if school is not None:
        qs = qs.filter(student__school=school)
    qs = _apply_date_range(qs, "date", start, end)
    qs = qs.order_by("-date", "student__name")[:2000]
    headers = ["Student ID", "Student Name", "Date", "Status"]
    rows = [
        [a.student.student_id, a.student.name,
         a.date.strftime("%Y-%m-%d") if a.date else "-", a.status]
        for a in qs
    ]
    return "Attendance Report", headers, rows


def _collect_teacher_attendance(school, start=None, end=None):
    qs = TeacherAttendance.objects.select_related("teacher")
    if school is not None:
        qs = qs.filter(teacher__school=school)
    qs = _apply_date_range(qs, "date", start, end)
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


def _collect_library_borrowings(school, start=None, end=None):
    from modules.library.models import BookLoan
    qs = BookLoan.objects.select_related("copy__book", "student", "borrower_user")
    if school is not None:
        qs = qs.filter(school=school)
    qs = _apply_date_range(qs, "borrowed_at", start, end, is_datetime=True)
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


def _collect_library_overdue(school, start=None, end=None):
    from modules.library.models import BookLoan
    today = datetime.date.today()
    qs = BookLoan.objects.filter(status="borrowed", due_date__lt=today).select_related("copy__book", "student")
    if school is not None:
        qs = qs.filter(school=school)
    qs = _apply_date_range(qs, "due_date", start, end)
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


def _collect_discipline(school, start=None, end=None):
    """Merit / demerit ledger across the school's behavior records."""
    from modules.discipline.models import BehaviorRecord

    qs = BehaviorRecord.objects.select_related("student", "category")
    if school is not None:
        qs = qs.filter(school=school)
    qs = _apply_date_range(qs, "timestamp", start, end, is_datetime=True)
    qs = qs.order_by("-timestamp")[:2000]
    headers = ["Date", "Student ID", "Student Name", "Category", "Type",
               "Points", "Description", "Status"]
    rows = []
    for rec in qs:
        rows.append([
            rec.timestamp.strftime("%Y-%m-%d %H:%M") if rec.timestamp else "-",
            rec.student.student_id if rec.student else "-",
            rec.student.name if rec.student else "-",
            rec.category.name if rec.category else "-",
            rec.category.get_type_display() if rec.category else "-",
            rec.points,
            (rec.description or "-")[:120],
            rec.status,
        ])
    return "Discipline & Merits Report", headers, rows


def _collect_transport(school):
    """Active bus assignments: who rides which route/vehicle and where."""
    from modules.transport.models import StudentBusAssignment

    qs = StudentBusAssignment.objects.select_related(
        "student", "route", "vehicle", "stop"
    )
    if school is not None:
        qs = qs.filter(school=school)
    qs = qs.order_by("route__route_name", "student__name")[:2000]
    headers = ["Student ID", "Student Name", "Route", "Vehicle",
               "Seat", "Stop", "Class"]
    rows = []
    for a in qs:
        rows.append([
            a.student.student_id if a.student else "-",
            a.student.name if a.student else "-",
            a.route.route_name if a.route else "-",
            a.vehicle.registration_number if a.vehicle else "-",
            a.seat_number or "-",
            a.stop.stop_name if a.stop else "-",
            a.student.student_class.name if a.student and a.student.student_class else "-",
        ])
    return "Transport Roster Report", headers, rows


def _collect_health_visits(school, start=None, end=None):
    """Clinic visit log with vitals, diagnosis and follow-ups."""
    from modules.health.models import ClinicVisit

    qs = ClinicVisit.objects.select_related("student")
    if school is not None:
        qs = qs.filter(school=school)
    qs = _apply_date_range(qs, "visit_datetime", start, end, is_datetime=True)
    qs = qs.order_by("-visit_datetime")[:2000]
    headers = ["Date", "Student ID", "Student Name", "Urgency", "Symptoms",
               "Temp (°C)", "Diagnosis", "Treatment", "Follow-up"]
    rows = []
    for v in qs:
        rows.append([
            v.visit_datetime.strftime("%Y-%m-%d %H:%M") if v.visit_datetime else "-",
            v.student.student_id if v.student else "-",
            v.student.name if v.student else "-",
            v.get_urgency_display(),
            (v.symptoms or "-")[:100],
            str(v.temperature_celsius) if v.temperature_celsius is not None else "-",
            (v.diagnosis or "-")[:100],
            (v.treatment_given or "-")[:100],
            v.follow_up_date.isoformat() if v.follow_up_date else "-",
        ])
    return "Clinic Visits Report", headers, rows


def _collect_boarding(school, start=None, end=None):
    """Live boarding occupancy: student -> dorm/room/bed."""
    from modules.accommodation.models import BedAllocation

    qs = BedAllocation.objects.filter(is_active=True).select_related(
        "student", "bed__room__dormitory"
    )
    if school is not None:
        qs = qs.filter(school=school)
    qs = _apply_date_range(qs, "allocated_date", start, end)
    qs = qs.order_by("bed__room__dormitory__name", "bed__room__room_number",
                     "bed__bed_number")[:2000]
    headers = ["Student ID", "Student Name", "Dormitory", "Room", "Bed",
               "Class", "Allocated"]
    rows = []
    for alloc in qs:
        rows.append([
            alloc.student.student_id if alloc.student else "-",
            alloc.student.name if alloc.student else "-",
            alloc.bed.room.dormitory.name if alloc.bed and alloc.bed.room else "-",
            alloc.bed.room.room_number if alloc.bed and alloc.bed.room else "-",
            alloc.bed.bed_number if alloc.bed else "-",
            alloc.student.student_class.name if alloc.student and alloc.student.student_class else "-",
            alloc.allocated_date.strftime("%Y-%m-%d") if alloc.allocated_date else "-",
        ])
    return "Boarding Allocation Report", headers, rows


def _collect_staff_directory(school, start=None, end=None):
    """Full staff registry with role, contacts, IDs and payroll number."""
    from .models import StaffRecord

    qs = StaffRecord.objects.select_related("teacher")
    if school is not None:
        qs = qs.filter(school=school)
    qs = _apply_date_range(qs, "created_at", start, end, is_datetime=True)
    qs = qs.order_by("name")[:2000]
    headers = ["Name", "Role", "TSC No.", "Payroll No.", "Email", "Phone",
               "National ID", "Added"]
    rows = []
    for s in qs:
        rows.append([
            s.name,
            s.get_role_display(),
            s.teacher.tsc_number if s.teacher and s.teacher.tsc_number else "-",
            s.payroll_number or "-",
            s.email or "-",
            s.phone or "-",
            s.national_id or "-",
            s.created_at.strftime("%Y-%m-%d") if s.created_at else "-",
        ])
    return "Staff Directory Report", headers, rows


def _collect_payroll(school):
    """Payroll register for the most recent run month on file."""
    from .models import PayrollRecord, StaffRecord

    qs = PayrollRecord.objects.select_related("user")
    if school is not None:
        qs = qs.filter(school=school)
    latest = qs.order_by("-year", "-month").first()
    if latest is not None:
        qs = qs.filter(year=latest.year, month=latest.month)
    qs = qs.order_by("user__first_name", "user__username")[:2000]
    period = f"{latest.year}-{latest.month:02d}" if latest else ""
    headers = ["Payroll No.", "Staff", "Basic", "Allowances", "Gross",
               "Deductions", "Net Pay", "Status"]
    rows = []
    for pr in qs:
        allowances = (
            float(pr.house_allowance) + float(pr.transport_allow)
            + float(pr.medical_allowance) + float(pr.other_allowances)
        )
        sr = StaffRecord.objects.filter(user=pr.user).first()
        rows.append([
            sr.payroll_number if sr and sr.payroll_number else "-",
            pr.user.get_full_name() or pr.user.username,
            float(pr.basic_salary),
            round(allowances, 2),
            float(pr.gross_salary),
            float(pr.total_deductions),
            float(pr.net_salary),
            "Paid" if pr.is_paid else "Pending",
        ])
    title = f"Payroll Register {period}" if period else "Payroll Register"
    return title, headers, rows


_COLLECTORS = {
    "academic": _collect_academic,
    "fee": _collect_fee,
    "attendance": _collect_attendance,
    "teacher_attendance": _collect_teacher_attendance,
    "library_borrowings": _collect_library_borrowings,
    "library_overdue": _collect_library_overdue,
    "sports_participation": _collect_sports_participation,
    "students": _collect_students,
    "discipline": _collect_discipline,
    "transport": _collect_transport,
    "health_visits": _collect_health_visits,
    "boarding": _collect_boarding,
    "staff_directory": _collect_staff_directory,
    "payroll": _collect_payroll,
}


# ---------------------------------------------------------------------------
# Excel / PDF exporters
# ---------------------------------------------------------------------------
def _excel_response(title, headers, rows, filename, school=None, subtitle="",
                    org_name="", chart_type="", note=""):
    """Branded workbook: client/EduData Hub masthead, report title, data and
    the report's chart. Never KPI cards or dashboard chrome."""
    wb = Workbook()
    ws = wb.active
    # Sheet titles may be built from school/exam names — Excel forbids
    # / \ ? * [ ] : so sanitise before save (ValueError otherwise).
    ws.title = "".join(
        "-" if ch in ":\\/?*[]" else ch
        for ch in (title or "Report"))[:31]

    start_row = 1
    last_col = chr(64 + min(max(len(headers), 1), 26))
    if school is not None or org_name:
        try:
            n_cols = max(len(headers), 4)
            mid_col = max(2, (n_cols // 2) - 1)
            # Row 1: school logo (top centre)
            if XLImage is not None and getattr(school, "logo", None):
                # Bytes, not a path: with a media bucket there is no local file.
                with school.logo.open("rb") as handle:
                    img = XLImage(io.BytesIO(handle.read()))
                img.width = 52
                img.height = 52
                ws.add_image(img, f"{chr(64 + mid_col)}1")
            ws.row_dimensions[1].height = 56
            # Row 2: school name
            ws.merge_cells(f"A2:{last_col}2")
            ws["A2"] = (school.name if school is not None else org_name) or ""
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
                owner = school.name if school is not None else org_name
                ws.oddFooter.center.text = f'&"Arial,Italic"&8{owner} — EduData Hub'
            except Exception:
                pass
        except Exception:
            start_row = 1

    # A plain-language reason for an export that legitimately has no rows
    # (e.g. no exam on file), so an empty table is never mistaken for a
    # failed download.
    if note:
        ws.merge_cells(f"A{start_row}:{last_col}{start_row}")
        ws[f"A{start_row}"] = note
        ws[f"A{start_row}"].font = Font(size=10, bold=True, color="9A3412")
        ws[f"A{start_row}"].alignment = Alignment(horizontal="center")
        start_row += 1

    header_fill = PatternFill("solid", fgColor="163A5F")
    header_font = Font(color="FFFFFF", bold=True)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=start_row, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(rows, start_row + 1):
        for col, value in enumerate(row, 1):
            if isinstance(value, str) and _MONEY_TEXT.match(value.strip()):
                cell = ws.cell(row=row_idx, column=col,
                               value=float(value.replace(",", "")))
                cell.number_format = "#,##0.00"
                continue
            ws.cell(row=row_idx, column=col, value=value)

    if rows:
        ws.auto_filter.ref = f"A{start_row}:{last_col}{start_row + len(rows)}"
    ws.freeze_panes = f"A{start_row + 1}"

    # Charts travel with the workbook: only when the report has at least two
    # numeric rows, so no sheet gets a meaningless empty graphic.
    if rows and len(headers) >= 2:
        try:
            import io
            from .analytics import _chart_png
            png = _chart_png({
                "title": subtitle or title,
                "headers": headers,
                "rows": [list(r) for r in rows[:40]],
                "type": chart_type,
            })
            if png:
                chart = XLImage(io.BytesIO(png))
                chart.width, chart.height = 760, 276
                ws.add_image(chart, f"A{start_row + len(rows) + 3}")
        except Exception:  # pragma: no cover - chart is best effort
            pass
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


def _column_widths(headers, rows, total_pt=774.0):
    """Point-based column widths for the PDF data table.

    xhtml2pdf honours point widths on <th> but ignores percentages and
    <colgroup>, so widths are computed in points and scaled to the
    printable page width. Each column first receives the minimum its
    longest header word and longest unbroken cell need; remaining width is
    shared proportionally to content length."""
    if not headers:
        return []

    HEADER_PT = 5.0   # ~avg uppercase glyph at the 7.5px header font
    BODY_PT = 3.8     # ~avg glyph at the 8px body font
    PAD = 8.0         # cell padding

    mins, weights = [], []
    for i, h in enumerate(headers):
        hstr = str(h)
        max_cell = max_word = 0
        for row in rows[:60]:
            if i < len(row):
                cell = str(row[i] if row[i] is not None else "")
                max_cell = max(max_cell, len(cell))
                max_word = max(max_word, max((len(w) for w in cell.split()), default=0))
        hword = max((len(w) for w in hstr.split()), default=0)
        # Short headers fit on one line; long ones may wrap between words.
        hmin = len(hstr) if len(hstr) <= 14 else hword
        min_pt = max(hmin * HEADER_PT + PAD, max_word * BODY_PT + PAD, 22.0)
        mins.append(min_pt)
        weights.append(max(len(hstr) * 0.4, min(max_cell, 24) * 0.6, 4.0))

    spare = max(total_pt - sum(mins), 0.0)
    weight_total = sum(weights) or 1.0
    widths = [m + spare * w / weight_total for m, w in zip(mins, weights)]
    if sum(widths) > total_pt:  # minimums alone overflow: squeeze evenly
        scale = total_pt / sum(widths)
        widths = [w * scale for w in widths]
    # Integer points only: xhtml2pdf ignores float values in the width
    # attribute (int("23.5") fails), which silently reverts to auto layout.
    int_widths = [int(w) for w in widths]
    int_widths[-1] += int(total_pt) - sum(int_widths)  # absorb rounding remainder
    return int_widths


def _pdf_response(request, title, headers, rows, filename, school=None, subtitle="",
                  chart=None, chart_type=""):
    """Client-branded PDF report: logo, client name, report title, generated
    date, the report's chart and the data table — no KPI cards or page chrome.

    ``chart`` optionally overrides the chart source with its own
    ``{"title", "headers", "rows"}`` spec (used when the table has no numeric
    column of its own, e.g. a status register).
    """
    school_name = school.name if school is not None else "EduData Hub"
    logo_url = ""
    if school is not None and getattr(school, "logo", None):
        logo_url = school.logo.url

    # One clean heading line: the title often already embeds the school name
    # (e.g. "Rachar Comprehensive School - Targeter RESULTS"), so strip that
    # prefix and join any remaining scope info to avoid duplication.
    heading = title or ""
    if school_name:
        heading = heading.replace(f"{school_name} - ", "").replace(
            f"{school_name} – ", "").replace(f"{school_name}: ", "")
    if subtitle and subtitle not in heading:
        heading = f"{heading} · {subtitle}" if heading else subtitle

    widths = _column_widths(headers, rows)
    cols = [{"label": str(h), "width": w} for h, w in zip(headers, widths)]

    # A chart of the report's own numeric columns (or the supplied chart
    # spec), embedded above the table.
    chart_png = ""
    try:
        import base64
        from .analytics import _chart_png
        spec = chart or {
            "headers": headers,
            "rows": [list(r) for r in rows[:40]],
        }
        png = _chart_png({
            "title": heading or title,
            "headers": spec.get("headers") or headers,
            "rows": spec.get("rows") or [],
            "type": spec.get("type") or chart_type,
        })
        if png:
            chart_png = ("data:image/png;base64,"
                         + base64.b64encode(png).decode("ascii"))
    except Exception:  # pragma: no cover - chart is best effort
        chart_png = ""

    html = render_to_string("results/report_pdf.html", {
        "title": title,
        "chart_png": chart_png,
        "report_heading": heading or "Report",
        "headers": headers,
        "cols": cols,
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
        class_id = request.GET.get("class_id") or None
        stream_id = request.GET.get("stream_id") or None
        title, headers, rows, extra = _collect_academic(
            school, exam, class_id=class_id, stream_id=stream_id)
        exam_label = extra.get("exam_name", "")
        # The PDF heading already ends with the exam name ("... RESULTS"), so
        # give it only the class/stream scope; Excel shows the full label.
        subtitle = exam_label if fmt == "excel" else " · ".join(extra.get("scope_bits", []))
    else:
        # Optional date range (?start=&end=, ISO dates) for dated reports —
        # invalid values are ignored so a plain full-report export still works.
        def _iso(v):
            try:
                return datetime.date.fromisoformat(v) if v else None
            except (TypeError, ValueError):
                return None

        start = _iso(request.GET.get("start", ""))
        end = _iso(request.GET.get("end", ""))
        if start and end and end < start:
            start, end = end, start  # tolerate reversed picks
        if report_key in DATED_REPORTS and (start or end):
            title, headers, rows = _COLLECTORS[report_key](
                school, start=start, end=end)
            subtitle = (
                f"{start} to {end}" if start and end
                else f"from {start}" if start else f"until {end}"
            )
        else:
            title, headers, rows = _COLLECTORS[report_key](school)

    if fmt == "excel":
        return _excel_response(title, headers, rows, f"{report_key}_report", school=school, subtitle=subtitle)
    return _pdf_response(request, title, headers, rows, f"{report_key}_report", school=school, subtitle=subtitle)
