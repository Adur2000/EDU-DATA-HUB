"""School data onboarding importer.

When a school starts using EduData Hub they bring their existing records
(students, teachers, results, attendance, fees, ...). This module defines:

- IMPORT_FORMATS: what each Excel file must look like (columns + guidance),
  shown in the Upload Data dialog so schools can prepare their files.
- make_template(): a ready-to-fill .xlsx with the exact headers.
- import_workbook(): parses an uploaded .xlsx and imports it into the
  school's data, reporting per-row errors instead of failing silently.

All importers are school-scoped (multi-tenant safe) and idempotent where
possible (update existing rows rather than duplicating).
"""

import io
from datetime import date, datetime

from django.utils import timezone as dj_timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .models import (
    School, SchoolClass, Stream, Subject, Student, Teacher,
    Exam, Result, Term, Attendance, Fee, StaffRecord,
)

# =========================================================
# FORMAT DEFINITIONS (shown in the Upload Data dialog)
# =========================================================

IMPORT_FORMATS = {
    "students": {
        "label": "Students",
        "icon": "👨‍🎓",
        "columns": [
            {"name": "Student ID", "required": True, "desc": "e.g. S001 — unique per school"},
            {"name": "Name", "required": True, "desc": "Full name of the student"},
            {"name": "Gender", "required": False, "desc": "Male or Female"},
            {"name": "Date of Birth", "required": False, "desc": "YYYY-MM-DD e.g. 2010-05-14"},
            {"name": "Class", "required": False, "desc": "Class name e.g. Grade 4 (created automatically if missing)"},
            {"name": "Stream", "required": False, "desc": "Optional — stream for the class e.g. East (must match a stream that already exists in your school)"},
            {"name": "Parent Name", "required": False, "desc": "Parent / guardian full name"},
            {"name": "Parent Phone", "required": False, "desc": "e.g. 0712345678"},
            {"name": "Student Type", "required": False, "desc": "Day Scholar, Boarding or Weekly Boarding"},
        ],
        "notes": "Re-uploading updates existing students (matched by Student ID). Stream is optional — when filled it must match a stream already in your school.",
    },
    "teachers": {
        "label": "Teachers",
        "icon": "👩‍🏫",
        "columns": [
            {"name": "Full Name", "required": True, "desc": "Teacher's full name"},
            {"name": "Email", "required": True, "desc": "Unique email — used to log in"},
            {"name": "Subjects", "required": False, "desc": "Comma-separated subject names, e.g. Math, English"},
            {"name": "Teacher Type", "required": False, "desc": "school or contract (default school)"},
        ],
        "notes": "Imported teachers are added to Staff automatically.",
    },
    "staff": {
        "label": "Staff",
        "icon": "🧑‍💼",
        "columns": [
            {"name": "Name", "required": True, "desc": "Staff member's full name"},
            {"name": "Role", "required": True, "desc": "Teacher, Accountant, Support Staff, Store Manager, Herdsman, Mentor or Secretary"},
            {"name": "Email", "required": False, "desc": "Email address"},
            {"name": "Phone", "required": False, "desc": "e.g. 0712345678"},
        ],
        "notes": "Role must be one of: Teacher, Accountant, Support Staff, Store Manager, Herdsman, Mentor, Secretary.",
    },
    "classes": {
        "label": "Classes",
        "icon": "📚",
        "columns": [
            {"name": "Name", "required": True, "desc": "Class name e.g. Grade 4"},
            {"name": "Stream", "required": False, "desc": "Stream name e.g. North (created automatically if missing)"},
        ],
        "notes": "Each class name maps to the class dropdown when adding students.",
    },
    "streams": {
        "label": "Streams",
        "icon": "🔀",
        "columns": [
            {"name": "Name", "required": True, "desc": "Stream name e.g. North, South, East"},
        ],
        "notes": "",
    },
    "subjects": {
        "label": "Subjects",
        "icon": "📖",
        "columns": [
            {"name": "Name", "required": True, "desc": "Subject name e.g. Mathematics"},
            {"name": "Code", "required": False, "desc": "Short code e.g. MATH"},
        ],
        "notes": "",
    },
    "exams": {
        "label": "Exams",
        "icon": "📝",
        "columns": [
            {"name": "Name", "required": True, "desc": "Exam name e.g. End Term 1"},
            {"name": "Year", "required": True, "desc": "e.g. 2026"},
            {"name": "Term", "required": False, "desc": "Term 1, Term 2 or Term 3"},
            {"name": "Max Score", "required": False, "desc": "Maximum marks (default 100)"},
        ],
        "notes": "Import exams before results so marks can link to them.",
    },
    "results": {
        "label": "Results / Marks",
        "icon": "📊",
        "columns": [
            {"name": "Student ID", "required": True, "desc": "Must match an imported student ID"},
            {"name": "Subject", "required": True, "desc": "Subject name — must already exist"},
            {"name": "Exam", "required": True, "desc": "Exam name — must already exist (import exams first)"},
            {"name": "Marks", "required": True, "desc": "Marks scored (0 to max score)"},
            {"name": "Exam Date", "required": False, "desc": "YYYY-MM-DD"},
        ],
        "notes": "Re-uploading updates the same student+subject+exam mark.",
    },
    "attendance": {
        "label": "Attendance",
        "icon": "📋",
        "columns": [
            {"name": "Student ID", "required": True, "desc": "Must match an imported student ID"},
            {"name": "Date", "required": True, "desc": "YYYY-MM-DD e.g. 2026-08-09"},
            {"name": "Status", "required": True, "desc": "Present, Absent or Late"},
        ],
        "notes": "Re-uploading a date for the same student updates the status.",
    },
    "fees": {
        "label": "Fees / Payments",
        "icon": "💰",
        "columns": [
            {"name": "Student ID", "required": True, "desc": "Must match an imported student ID"},
            {"name": "Amount", "required": True, "desc": "Amount paid in KES e.g. 15000"},
            {"name": "Term", "required": False, "desc": "Term 1, Term 2 or Term 3 (default Term 1)"},
            {"name": "Category", "required": False, "desc": "Fee, Transport, Lunch, Books or Exam"},
            {"name": "Payment Method", "required": False, "desc": "Cash, M-Pesa, Bank or Cheque"},
            {"name": "Date Paid", "required": False, "desc": "YYYY-MM-DD (default today)"},
        ],
        "notes": "Payments update the student's invoice/balance automatically.",
    },
    "discipline": {
        "label": "Discipline",
        "icon": "⚖️",
        "columns": [
            {"name": "Student ID", "required": True, "desc": "Must match an imported student ID"},
            {"name": "Category", "required": True, "desc": "Category name e.g. Punctuality (created automatically as Merit or Demerit)"},
            {"name": "Type", "required": False, "desc": "Merit or Demerit (default Merit)"},
            {"name": "Points", "required": False, "desc": "Positive for merits, negative for demerits (default +1 / -1)"},
            {"name": "Description", "required": True, "desc": "What happened e.g. Helped a classmate"},
            {"name": "Date", "required": False, "desc": "YYYY-MM-DD (default today)"},
        ],
        "notes": "Categories are created automatically if they don't exist yet.",
    },
    "transport": {
        "label": "Transport",
        "icon": "🚌",
        "columns": [
            {"name": "Student ID", "required": True, "desc": "Must match an imported student ID"},
            {"name": "Route", "required": True, "desc": "Route name e.g. Runda A (created automatically)"},
            {"name": "Start", "required": False, "desc": "Route start location e.g. School Gate"},
            {"name": "End", "required": False, "desc": "Route end location e.g. Runda Shopping Centre"},
            {"name": "Vehicle", "required": False, "desc": "Registration number e.g. KDA 123A (created automatically)"},
            {"name": "Stop", "required": False, "desc": "Stop name e.g. Runda Mall (created automatically)"},
            {"name": "Seat", "required": False, "desc": "Seat number e.g. B4"},
        ],
        "notes": "Routes, vehicles and stops are created automatically when missing. Re-uploading updates the student's assignment.",
    },
    "boarding": {
        "label": "Boarding",
        "icon": "🛏️",
        "columns": [
            {"name": "Student ID", "required": True, "desc": "Must match an imported student ID"},
            {"name": "Dormitory", "required": True, "desc": "Dormitory name e.g. Kilimanjaro Boys (created automatically)"},
            {"name": "Gender", "required": False, "desc": "Boys, Girls or Mixed (default Mixed)"},
            {"name": "Room", "required": False, "desc": "Room number e.g. A-101 (created automatically)"},
            {"name": "Bed", "required": False, "desc": "Bed number e.g. B1 (created automatically)"},
        ],
        "notes": "Dormitories, rooms and beds are created automatically when missing. One active allocation per bed.",
    },
}


# =========================================================
# HELPERS
# =========================================================

def parse_date(value):
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y",
                "%d %b %Y", "%d-%b-%Y", "%b %d, %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def to_float(value):
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def _sheet_rows(file_obj):
    """Load the first sheet and yield header-normalised row dicts.

    Returns (header_map, rows) where header_map maps lowercase header
    names to column indexes and rows is a list of cell tuples (no header).
    """
    wb = load_workbook(io.BytesIO(file_obj.read()), data_only=True)
    ws = wb.active
    all_rows = list(ws.iter_rows(values_only=True))
    if not all_rows:
        return {}, []
    header = all_rows[0]
    header_map = {}
    for idx, cell in enumerate(header):
        if cell is None:
            continue
        key = str(cell).strip().lower()
        if key and key not in header_map:
            header_map[key] = idx
    return header_map, all_rows[1:]


def _get(row, header_map, name):
    """Return the cell value for a header name (or None)."""
    idx = header_map.get(name.strip().lower())
    if idx is None or idx >= len(row):
        return None
    value = row[idx]
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _empty_row(row):
    return all(v is None or str(v).strip() == "" for v in row)


# =========================================================
# TEMPLATE GENERATION
# =========================================================

def make_template(data_type):
    fmt = IMPORT_FORMATS[data_type]
    wb = Workbook()
    ws = wb.active
    # Excel forbids / \ ? * [ ] : in sheet titles — labels like
    # "Fees / Payments" and "Results / Marks" raised ValueError on save.
    ws.title = "".join(
        "-" if ch in ":\\/?*[]" else ch for ch in fmt["label"])

    header_fill = PatternFill("solid", fgColor="1E3A5F")
    header_font = Font(bold=True, color="FFFFFF")

    headers = [c["name"] for c in fmt["columns"]]
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    # Example row (aligned with the columns)
    example = [c.get("example", "") for c in fmt["columns"]]
    ws.append(example)

    if fmt.get("notes"):
        ws.append([])
        ws.append([fmt["notes"]])

    for idx in range(1, len(headers) + 1):
        ws.column_dimensions[chr(64 + idx)].width = 22
    return wb


# =========================================================
# IMPORTERS (each returns imported count + list of errors)
# =========================================================

def _import_streams(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        name = _get(row, header_map, "name")
        if not name:
            errors.append((idx, "Name is required"))
            continue
        Stream.objects.get_or_create(school=school, name=name)
        imported += 1
    return imported, errors


def _import_classes(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        name = _get(row, header_map, "name")
        if not name:
            errors.append((idx, "Name is required"))
            continue
        stream_name = _get(row, header_map, "stream")
        stream = None
        if stream_name:
            stream, _ = Stream.objects.get_or_create(school=school, name=stream_name)
        SchoolClass.objects.update_or_create(
            school=school, name=name, defaults={"stream": stream})
        imported += 1
    return imported, errors


def _import_subjects(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        name = _get(row, header_map, "name")
        if not name:
            errors.append((idx, "Name is required"))
            continue
        Subject.objects.update_or_create(
            school=school, name=name,
            defaults={"code": _get(row, header_map, "code") or ""})
        imported += 1
    return imported, errors


def _import_students(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        student_id = _get(row, header_map, "student id")
        name = _get(row, header_map, "name")
        if not student_id or not name:
            errors.append((idx, "Student ID and Name are required"))
            continue
        class_name = _get(row, header_map, "class")
        stream_name = _get(row, header_map, "stream")
        student_class = None
        if class_name:
            if stream_name:
                # Stream is optional, but when given it must match a stream
                # that already exists in the school (never auto-created).
                stream = Stream.objects.filter(
                    school=school, name__iexact=stream_name).first()
                if stream is None:
                    errors.append((
                        idx,
                        f"Stream '{stream_name}' does not exist in your school "
                        "— add it first (Streams page) or leave Stream blank"))
                    continue
                student_class = (SchoolClass.objects
                                 .filter(school=school, name=class_name,
                                         stream=stream)
                                 .order_by("id").first())
                if student_class is None:
                    # Same-name classes exist per stream; tolerate case
                    # differences in the class name before creating one.
                    student_class = (SchoolClass.objects
                                     .filter(school=school,
                                             name__iexact=class_name,
                                             stream=stream)
                                     .order_by("id").first())
                if student_class is None:
                    student_class = SchoolClass.objects.create(
                        school=school, name=class_name, stream=stream)
            else:
                # No stream given: pick the school's first class with this
                # name (filter avoids MultipleObjectsReturned when the school
                # has the same class name in several streams).
                student_class = (SchoolClass.objects
                                 .filter(school=school, name=class_name)
                                 .order_by("id").first())
                if student_class is None:
                    student_class = (SchoolClass.objects
                                     .filter(school=school,
                                             name__iexact=class_name)
                                     .order_by("id").first())
                if student_class is None:
                    student_class = SchoolClass.objects.create(
                        school=school, name=class_name)
        Student.objects.update_or_create(
            school=school, student_id=student_id,
            defaults={
                "name": name,
                "gender": _get(row, header_map, "gender") or "Male",
                "date_of_birth": parse_date(_get(row, header_map, "date of birth")),
                "student_class": student_class,
                "parent_name": _get(row, header_map, "parent name") or "",
                "parent_phone": _get(row, header_map, "parent phone") or "",
                "student_type": _get(row, header_map, "student type") or "Day Scholar",
            })
        imported += 1
    return imported, errors


def _import_teachers(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        full_name = _get(row, header_map, "full name")
        email = _get(row, header_map, "email")
        if not full_name or not email:
            errors.append((idx, "Full Name and Email are required"))
            continue
        teacher_type = (_get(row, header_map, "teacher type") or "school").lower()
        if teacher_type not in ("school", "contract"):
            teacher_type = "school"
        teacher, created = Teacher.objects.get_or_create(
            email=email,
            defaults={"school": school, "full_name": full_name,
                      "teacher_type": teacher_type},
        )
        if not created:
            teacher.school = school
            teacher.full_name = full_name
            teacher.save()
        subjects_text = _get(row, header_map, "subjects")
        if subjects_text:
            for sname in [s.strip() for s in subjects_text.split(",") if s.strip()]:
                sub, _ = Subject.objects.get_or_create(school=school, name=sname)
                teacher.subjects.add(sub)
        imported += 1
    return imported, errors


def _import_staff(school, user, rows, header_map):
    valid_roles = {choice[0] for choice in StaffRecord.ROLE_CHOICES}
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        name = _get(row, header_map, "name")
        role = _get(row, header_map, "role")
        if not name or not role:
            errors.append((idx, "Name and Role are required"))
            continue
        if role not in valid_roles:
            errors.append((idx, f"Role '{role}' is not valid"))
            continue
        email = _get(row, header_map, "email")
        teacher = Teacher.objects.filter(email=email).first() if email else None
        StaffRecord.objects.update_or_create(
            school=school, name=name,
            defaults={"role": role, "email": email or "", "phone": _get(row, header_map, "phone") or "",
                      "teacher": teacher})
        imported += 1
    return imported, errors


def _import_exams(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        name = _get(row, header_map, "name")
        year = _get(row, header_map, "year")
        if not name or not year:
            errors.append((idx, "Name and Year are required"))
            continue
        try:
            year = int(str(year).strip())
        except ValueError:
            errors.append((idx, f"Year '{year}' is not a number"))
            continue
        term = None
        term_name = _get(row, header_map, "term")
        if term_name:
            # Adopt the platform-wide Term 1/2/3 instead of cloning one per
            # school (per-school clones duplicated the curriculum dropdowns).
            term = Term.objects.filter(school__isnull=True, name=term_name).first()
            if term is None:
                term, _ = Term.objects.get_or_create(school=school, name=term_name)
        Exam.objects.get_or_create(
            school=school, name=name, year=year, term=term,
            defaults={"max_score": int(to_float(_get(row, header_map, "max score")) or 100)})
        imported += 1
    return imported, errors


def _import_results(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        student_id = _get(row, header_map, "student id")
        subject_name = _get(row, header_map, "subject")
        exam_name = _get(row, header_map, "exam")
        marks = to_float(_get(row, header_map, "marks"))
        if not student_id or not subject_name or not exam_name or marks is None:
            errors.append((idx, "Student ID, Subject, Exam and Marks are required"))
            continue
        student = Student.objects.filter(school=school, student_id=student_id).first()
        if not student:
            errors.append((idx, f"Student '{student_id}' not found — import students first"))
            continue
        subject = Subject.objects.filter(school=school, name=subject_name).first()
        if not subject:
            errors.append((idx, f"Subject '{subject_name}' not found — import subjects first"))
            continue
        exam = Exam.objects.filter(school=school, name=exam_name).order_by("-year", "-id").first()
        if not exam:
            errors.append((idx, f"Exam '{exam_name}' not found — import exams first"))
            continue
        Result.objects.update_or_create(
            student=student, subject=subject, exam=exam,
            defaults={"marks": marks, "school": school,
                      "exam_date": parse_date(_get(row, header_map, "exam date")),
                      "submitted_by": user})
        imported += 1
    return imported, errors


def _import_attendance(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        student_id = _get(row, header_map, "student id")
        date_text = _get(row, header_map, "date")
        status = _get(row, header_map, "status")
        if not student_id or not date_text or not status:
            errors.append((idx, "Student ID, Date and Status are required"))
            continue
        att_date = parse_date(date_text)
        if att_date is None:
            errors.append((idx, f"Date '{date_text}' is not a valid date"))
            continue
        if status not in ("Present", "Absent", "Late"):
            errors.append((idx, f"Status '{status}' must be Present, Absent or Late"))
            continue
        student = Student.objects.filter(school=school, student_id=student_id).first()
        if not student:
            errors.append((idx, f"Student '{student_id}' not found — import students first"))
            continue
        rec = Attendance.objects.filter(student=student, date=att_date).first()
        if rec is None:
            # Attendance.date is a required explicit field (admins can
            # back-date a register), so create with the imported date.
            rec = Attendance.objects.create(
                student=student, date=att_date, status=status, updated_by=user)
        else:
            if rec.status != status:
                rec.status = status
                rec.updated_by = user
                rec.save()
        imported += 1
    return imported, errors


def _import_fees(school, user, rows, header_map):
    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        student_id = _get(row, header_map, "student id")
        amount = to_float(_get(row, header_map, "amount"))
        if not student_id or amount is None:
            errors.append((idx, "Student ID and Amount are required"))
            continue
        student = Student.objects.filter(school=school, student_id=student_id).first()
        if not student:
            errors.append((idx, f"Student '{student_id}' not found — import students first"))
            continue
        term = _get(row, header_map, "term") or "Term 1"
        if term not in ("Term 1", "Term 2", "Term 3"):
            errors.append((idx, f"Term '{term}' must be Term 1, Term 2 or Term 3"))
            continue
        paid_date = parse_date(_get(row, header_map, "date paid"))
        try:
            fee_kwargs = {
                "school": school, "student": student, "amount": amount,
                "term": term,
                "category": _get(row, header_map, "category") or "Fee",
                "payment_method": _get(row, header_map, "payment method") or "Cash",
                "received_by": user,
            }
            if paid_date is not None:
                naive = datetime.combine(paid_date, datetime.min.time())
                fee_kwargs["date_paid"] = (
                    dj_timezone.make_aware(naive)
                    if dj_timezone.is_naive(naive) else naive
                )
            Fee.objects.create(**fee_kwargs)
            imported += 1
        except Exception as exc:
            errors.append((idx, f"Could not save payment: {exc}"))
    return imported, errors


def _import_discipline(school, user, rows, header_map):
    from modules.discipline.models import BehaviorCategory, BehaviorRecord

    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        student_id = _get(row, header_map, "student id")
        category_name = _get(row, header_map, "category")
        description = _get(row, header_map, "description")
        if not student_id or not category_name or not description:
            errors.append((idx, "Student ID, Category and Description are required"))
            continue
        student = Student.objects.filter(school=school, student_id=student_id).first()
        if not student:
            errors.append((idx, f"Student '{student_id}' not found — import students first"))
            continue
        record_type = (_get(row, header_map, "type") or "Merit").title()
        if record_type not in ("Merit", "Demerit"):
            record_type = "Merit"
        default_points = 1 if record_type == "Merit" else -1
        points = to_float(_get(row, header_map, "points"))
        category, _ = BehaviorCategory.objects.get_or_create(
            school=school, name=category_name,
            defaults={"type": record_type, "default_points": default_points},
        )
        when = parse_date(_get(row, header_map, "date"))
        BehaviorRecord.objects.create(
            school=school, student=student, category=category,
            points=int(points) if points is not None else default_points,
            description=description, status="Approved",
        )
        imported += 1
    return imported, errors


def _import_transport(school, user, rows, header_map):
    from modules.transport.models import (
        RouteStop, StudentBusAssignment, TransportRoute, Vehicle,
    )

    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        student_id = _get(row, header_map, "student id")
        route_name = _get(row, header_map, "route")
        if not student_id or not route_name:
            errors.append((idx, "Student ID and Route are required"))
            continue
        student = Student.objects.filter(school=school, student_id=student_id).first()
        if not student:
            errors.append((idx, f"Student '{student_id}' not found — import students first"))
            continue
        route, _ = TransportRoute.objects.get_or_create(
            school=school, route_name=route_name,
            defaults={
                "start_location": _get(row, header_map, "start") or "School",
                "end_location": _get(row, header_map, "end") or route_name,
            },
        )
        vehicle = None
        reg = _get(row, header_map, "vehicle")
        if reg:
            vehicle, _ = Vehicle.objects.get_or_create(
                school=school, registration_number=reg,
                defaults={"make": "Imported", "model": "Bus"},
            )
        stop = None
        stop_name = _get(row, header_map, "stop")
        if stop_name:
            stop, _ = RouteStop.objects.get_or_create(
                route=route, stop_name=stop_name,
                defaults={"stop_order": route.stops.count() + 1},
            )
        StudentBusAssignment.objects.update_or_create(
            school=school, student=student,
            defaults={"route": route, "vehicle": vehicle, "stop": stop,
                      "seat_number": _get(row, header_map, "seat") or ""},
        )
        imported += 1
    return imported, errors


def _import_boarding(school, user, rows, header_map):
    from modules.accommodation.models import Bed, BedAllocation, BedType, Dormitory, Room

    bed_type, _ = BedType.objects.get_or_create(
        school=school, name="Single", defaults={"description": "Imported default"},
    )

    imported, errors = 0, []
    for idx, row in enumerate(rows, start=2):
        if _empty_row(row):
            continue
        student_id = _get(row, header_map, "student id")
        dorm_name = _get(row, header_map, "dormitory")
        if not student_id or not dorm_name:
            errors.append((idx, "Student ID and Dormitory are required"))
            continue
        student = Student.objects.filter(school=school, student_id=student_id).first()
        if not student:
            errors.append((idx, f"Student '{student_id}' not found — import students first"))
            continue
        gender = (_get(row, header_map, "gender") or "Mixed").title()
        if gender not in ("Boys", "Girls", "Mixed"):
            gender = "Mixed"
        dormitory, _ = Dormitory.objects.get_or_create(
            school=school, name=dorm_name, defaults={"gender": gender})
        room_number = _get(row, header_map, "room")
        room, _ = Room.objects.get_or_create(
            dormitory=dormitory, room_number=room_number or "R1")
        bed_number = _get(row, header_map, "bed")
        bed, created = Bed.objects.get_or_create(
            room=room, bed_number=bed_number or f"B{room.beds.count() + 1}",
            defaults={"is_occupied": True, "bed_type": bed_type})
        if not created:
            existing = BedAllocation.objects.filter(bed=bed, is_active=True).first()
            if existing and existing.student_id != student.pk:
                errors.append((idx, f"Bed {bed} is already allocated to {existing.student}"))
                continue
        BedAllocation.objects.update_or_create(
            student=student, is_active=True,
            defaults={"school": school, "bed": bed, "is_active": True})
        Bed.objects.filter(pk=bed.pk).update(is_occupied=True)
        imported += 1
    return imported, errors


_IMPORTERS = {
    "students": _import_students,
    "teachers": _import_teachers,
    "staff": _import_staff,
    "classes": _import_classes,
    "streams": _import_streams,
    "subjects": _import_subjects,
    "exams": _import_exams,
    "results": _import_results,
    "attendance": _import_attendance,
    "fees": _import_fees,
    "discipline": _import_discipline,
    "transport": _import_transport,
    "boarding": _import_boarding,
}


# =========================================================
# ENTRY POINT
# =========================================================

def import_workbook(school, user, data_type, file_obj):
    """Import an uploaded workbook for one data type.

    Returns {'key', 'label', 'imported', 'errors': [(row_no, message)]}.
    """
    fmt = IMPORT_FORMATS[data_type]
    header_map, rows = _sheet_rows(file_obj)
    if not header_map:
        return {"key": data_type, "label": fmt["label"], "imported": 0,
                "errors": [(1, "The file has no header row — download a template first.")]}

    required = [c["name"] for c in fmt["columns"] if c["required"]]
    missing = [name for name in required if name.strip().lower() not in header_map]
    if missing:
        return {"key": data_type, "label": fmt["label"], "imported": 0,
                "errors": [(1, "Missing required column(s): " + ", ".join(missing)
                            + " — download the template to see the exact headers.")]}

    imported, errors = _IMPORTERS[data_type](school, user, rows, header_map)
    return {"key": data_type, "label": fmt["label"], "imported": imported,
            "errors": errors}
