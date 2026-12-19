
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from .desk_access import desk_required
from django.http import FileResponse, HttpResponse, HttpResponseForbidden
from django.http import Http404, JsonResponse, HttpResponseNotModified
from .importers import IMPORT_FORMATS, import_workbook, make_template
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import NoReverseMatch, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib.auth import login, logout, authenticate
from .models import User, SchoolGroup
from .report_cards import build_report_card_context
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm
from django.contrib import messages
from django.core.mail import send_mail
from django.template.loader import render_to_string
from xhtml2pdf import pisa
from io import BytesIO
import openpyxl
import base64
from . import grading
from .models import (
    Student,
    Attendance,
    SchoolClass,
    Teacher,
    Exam,
    Result,
    Subject,
    School,
    Term,
    Fee,
    AuditLog,
    Election,
    ElectionClassRepresentative,
    Candidate,
    Vote,
    SchoolSubscription,
    SchoolFeatureAccess,
    FeeStructure,
    FeeItem,
    Invoice,
    SchoolBillingConfig,
    SubscriptionPlan,
    BiometricScan,
    PayrollRecord,
    PayrollRun,
    GradingSystem,
    SalaryAdvance,
    StaffDepartment,
    StaffRecord,
    StatutoryRule,
    resolve_staff_user)
from .models import ResultUpload
from . import hr_payroll
from collections import Counter
import io
from .forms import ElectionForm
import datetime
from .forms import StudentForm, TeacherForm, ExamForm, ResultForm,UserForm, SchoolFeatureAccessForm
import datetime, json,calendar
from .utils import get_school
from django.db.models import Avg, Sum, Count, F
from django.core.cache import cache
from django.core.paginator import Paginator
import json
from django.template.loader import get_template
from .forms import CandidateForm
from django.utils import timezone
from django.db.models import Sum, F, ExpressionWrapper, FloatField
from .forms import FeeForm
from .forms import MessageForm
from .models import Message
from .models import TeacherAttendance
from reportlab.pdfgen import canvas
from datetime import date, datetime, timedelta
from django.utils import timezone
from .models import Message, Notification
from .models import LearningMaterial
from .forms import LearningMaterialForm
from datetime import date
from .decorators import subscription_required, control_tower_required
from results.utils.reports import generate_school_report
from .models import Revenue
from django.db.models import Sum
from .models import ActiveSession
from django.contrib.auth import get_user_model
from .models import SchoolControl
from .forms import SchoolForm
from .models import SystemEvent
from collections import defaultdict
from django.db.models.functions import TruncMonth
from django.db.models import Q
from .forms import CustomUserCreationForm
from .forms import EditProfileForm
from django.http import HttpResponse
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
import datetime as dt
from .models import SchoolEvent
from .utils.utils import get_event_color
from django.http import JsonResponse


def _wants_json(request):
    """True when the caller expects a JSON reply (in-page modal forms)."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest" or \
        request.content_type == "application/json"
from reportlab.lib.pagesizes import A4,landscape
from .models import ResultApproval
from .forms import SchoolClassForm
from django.views.decorators.csrf import csrf_exempt
from .models import TimeSlot, Timetable, TimetableBreak, SchoolClass, Stream, Subject, Teacher
from .utils.permissions import has_access
from .models import StoreItem, StorePurchase, StoreConsumption, StoreAdjustment, format_quantity
from .store_services import (
    StockError, record_adjustment, record_consumption, stock_issues, stock_totals,
)
from .models import Asset, AssetAssignment, MaintenanceSchedule, Supplier
from .models import Contract, LeaveRequest, PayrollRecord
from .models import DisciplineRecord
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages


from .models import SchoolSubscription



import functools
from .models import StaffRecord, StaffPermission, TeacherPermission
from .task_presets import TASK_CHOICES, module_access_summary, task_options


_PERM_FIELDS = [
    ("upload", "can_upload_marks"),
    ("results", "can_view_results"),
    ("students", "can_manage_students"),
    ("exams", "can_manage_exams"),
    ("analytics", "can_view_analytics"),
    ("attendance", "can_mark_attendance"),
    ("communication", "can_access_communication"),
    ("sports", "can_access_sports"),
    ("discipline", "can_access_discipline"),
    ("fee_records", "can_view_fee_records"),
    ("exam_results", "can_view_exam_results"),
    ("teacher_records", "can_view_teacher_records"),
    ("attendance_records", "can_view_attendance_records"),
    ("elections", "can_manage_elections"),
    ("upload_summary", "can_upload_summary"),
    ("add_fee_payment", "can_add_fee_payment"),
    ("log_attendance", "can_log_attendance"),
    ("off_duty", "can_apply_off_duty"),
    ("staff", "can_manage_staff"),
    ("teachers", "can_manage_teachers"),
    ("fees", "can_manage_fees"),
    ("library", "can_access_library"),
    ("timetable", "can_view_timetable"),
    ("classes", "can_manage_classes"),
    ("subjects", "can_manage_subjects"),
    ("streams", "can_manage_streams"),
    ("events", "can_view_events"),
    ("alumni", "can_access_alumni"),
    ("export_results", "can_export_results"),
    ("teacher_attendance", "can_view_teacher_attendance"),
    ("accounts", "can_manage_accounts"),
    ("documents", "can_upload_documents"),
    ("tuition", "can_manage_tuition"),
    ("assets", "can_manage_assets"),
    ("hr", "can_manage_hr"),
    ("accounting", "can_manage_accounting"),
    ("accountant", "can_manage_accountant"),
    ("transport", "can_access_transport"),
    ("health", "can_access_health"),
    ("erp", "can_access_erp"),
    ("approvals", "can_manage_approvals"),
    ("accommodation", "can_access_accommodation"),
]

# Friendly header labels for permission keys (sidebar-matching wording).
# Keys not listed here fall back to the auto-generated title.
_PERM_LABELS = {
    "communication": "Messages",
    # Asset Management was merged into ERP & Operations: both grants keep
    # their own checkbox because they still gate different sections.
    "assets": "ERP & Operations: Assets",
    "erp": "ERP & Operations: Procurement, Inventory and People",
    # Sports & Clubs now lives inside EduSport, so the grant matches the
    # single sidebar entry staff actually see.
    "sports": "EduSport",
    "discipline": "Discipline",
}


def _perm_label(key):
    """Human header label for a permission key (sidebar-matching)."""
    return _PERM_LABELS.get(
        key, key.replace("can_", "").replace("_", " ").title())
# NOTE: curriculum flags are intentionally NOT in _PERM_FIELDS - they are
# admin-only grants handled explicitly in bulk_update_teacher_permissions.


# =========================================================
# Dashboard card helpers (top-N slices for fixed-height cards)
# =========================================================
CARD_MAX_HEIGHT = 400  # px — shared cap for all dashboard table cards


def _workload_rows(teachers):
    """(rows, unassigned_count) sorted busiest-first for the workload card.
    Each row carries display lists (not querysets) so templates stay cheap."""
    rows = []
    for t in teachers:
        classes = list(t.classes.all())
        subjects = list(t.subjects.all())
        rows.append({
            "teacher": t,
            "classes": classes,
            "subjects": subjects,
            "n_classes": len(classes),
            "n_subjects": len(subjects),
            "load": len(classes) + len(subjects),
        })
    rows.sort(key=lambda r: (-r["load"], (r["teacher"].full_name or "").lower()))
    unassigned = sum(1 for r in rows if r["load"] == 0)
    return rows, unassigned


def _fee_balance_rows(students, school):
    """Real fee position per student — the same billing engine the accountant
    dashboard uses: sum of Invoice.grand_total (tuition + transport + other +
    brought forward) minus payments (Invoice.paid_amount plus Fee records not
    attached to an invoice). Two aggregate queries total.

    The two queries read the whole school once, so the page row badges and the
    school-wide outstanding total share the same result.

    Returns {student_id: {"billed", "paid", "balance", "status"}} where status
    is "paid" | "partial" | "unpaid" | None (no invoice yet).
    """
    from decimal import Decimal as _D
    out = {}
    agg = (Invoice.objects.filter(student__school=school)
           .values("student_id")
           .annotate(billed=Sum("grand_total"), paid=Sum("paid_amount")))
    billed = {row["student_id"]: (row["billed"] or _D("0")) for row in agg}
    paid = {row["student_id"]: (row["paid"] or _D("0")) for row in agg}
    direct = dict(
        Fee.objects.filter(student__school=school, invoice_id__isnull=True)
        .values("student_id").annotate(t=Sum("amount"))
        .values_list("student_id", "t")
    )
    all_ids = {s.id for s in students} | set(billed) | set(direct)
    for sid in all_ids:
        b = billed.get(sid, _D("0"))
        p = paid.get(sid, _D("0")) + (direct.get(sid, _D("0")) or _D("0"))
        bal = b - p
        # A transfer credit can exceed the bills at this campus. A learner
        # never owes a negative amount: clamp at zero so a covered term shows
        # as cleared, the same as the fee report.
        if bal < _D("0"):
            bal = _D("0")
        if b == 0 and p == 0:
            status = None
        elif bal <= 0:
            status = "paid"
        elif p > 0:
            status = "partial"
        else:
            status = "unpaid"
        out[sid] = {
            "billed": b, "paid": p, "balance": bal,
            "balance_display": f"KES {abs(int(round(bal))):,}" if b else "—",
            "in_credit": False, "status": status,
        }
    return out


def _fee_status_rows(students):
    """Fee status per student from invoices: Paid / Partial / Unpaid / None.
    Replaces the broken fee_set.last.paid template check."""
    ids = [s.id for s in students]
    inv = {}
    from .models import Invoice
    for i in Invoice.objects.filter(student_id__in=ids).order_by("created_at"):
        inv[i.student_id] = i.status  # latest invoice wins
    out = {}
    for sid in ids:
        st = inv.get(sid)
        out[sid] = {"Paid": "paid", "Partially Paid": "partial",
                    "Pending": "unpaid"}.get(st)
    return out


def _rank_map(school, exam=None):
    """student_id -> rank by average approved score, top 10 only."""
    from .models import Result
    qs = Result.objects.filter(student__school=school)
    if exam:
        qs = qs.filter(exam=exam)
    avgs = (qs.values("student_id").annotate(a=Avg("marks"))
            .order_by("-a")[:10])
    return {row["student_id"]: idx for idx, row in enumerate(avgs, start=1)}


def _latest_exam_rank_map(school, students):
    """student_id -> {"rank", "of", "exam"} for the latest exam each learner
    actually sat, ranked exactly like report-card generation:

    * preferred comparison = the latest exam the learner's class sat, so
      classmates are ranked against each other where possible
    * a learner without marks in that exam (marks uploaded for an earlier
      one only) is ranked in the latest exam they *do* have marks for —
      otherwise a learner who clearly sat an exam showed a blank rank
    * cohort = every student in the same class sitting that same exam
    * score  = sum(marks) / (n * exam.max_score) * 100 per student
    * competition ranking — ties share the same position

        Four reads for the whole page — marks, latest class exams, exam labels
    and grouped cohort totals — never one query per learner or per class.
    """
    from .models import Result
    from django.db.models import Sum, Count
    if not students:
        return {}

    ids = {s.id for s in students}
    class_of = {s.id: s.student_class_id for s in students}
    class_ids = {c for c in class_of.values() if c}
    if not class_ids:
        return {}

    # One read gives each page learner's exams and each class's latest exam.
    sat = {}
    class_latest_key = {}
    for cls_id, sid, exam_id, year in (
            Result.objects.filter(
                student__student_class_id__in=class_ids,
                student__school=school)
            .values_list("student__student_class_id", "student_id",
                         "exam_id", "exam__year")):
        key = (year or 0, exam_id or 0)
        if sid in ids:
            sat.setdefault(sid, []).append(key)
        if cls_id not in class_latest_key or key > class_latest_key[cls_id][0]:
            class_latest_key[cls_id] = (key, exam_id)
    class_latest = {cls_id: pair[1]
                    for cls_id, pair in class_latest_key.items()}

    chosen = {}
    for sid, exams in sat.items():
        cls_id = class_of.get(sid)
        preferred = class_latest.get(cls_id)
        exam_ids = [exam_id for _, exam_id in exams]
        chosen[sid] = preferred if preferred in exam_ids else max(exams)[1]

    chosen_pairs = {
        (class_of.get(sid), exam_id)
        for sid, exam_id in chosen.items()
        if class_of.get(sid) and exam_id
    }
    if not chosen_pairs:
        return {}
    chosen_exam_ids = {exam_id for _, exam_id in chosen_pairs}
    chosen_class_ids = {cls_id for cls_id, _ in chosen_pairs}
    exam_rows = {
        row[0]: (row[1], row[2] or 100)
        for row in Exam.objects.filter(pk__in=chosen_exam_ids)
        .values_list("id", "name", "max_score")
    }
    cohort_rows = {}
    for row in (
            Result.objects.filter(
                exam_id__in=chosen_exam_ids,
                student__student_class_id__in=chosen_class_ids,
                student__school=school)
            .values("exam_id", "student__student_class_id", "student_id")
            .annotate(total=Sum("marks"), n=Count("id"))):
        key = (row["student__student_class_id"], row["exam_id"])
        if key in chosen_pairs:
            cohort_rows.setdefault(key, []).append(
                (row["student_id"], row["total"], row["n"]))

    # Rank each (class, exam) pair once, then read each learner's place.
    cohorts = {}
    for key in chosen_pairs:
        exam_row = exam_rows.get(key[1])
        if not exam_row:
            cohorts[key] = None
            continue
        exam_name, max_score = exam_row
        scored = []
        for peer_id, total, n in cohort_rows.get(key, []):
            n = n or 0
            pct = (round((total or 0) / (n * max_score) * 100, 4)
                   if n else 0)
            scored.append((peer_id, pct))
        scored.sort(key=lambda t: t[1], reverse=True)
        ranks, prev, rank = {}, None, 0
        for i, (peer_id, pct) in enumerate(scored, start=1):
            if pct != prev:
                rank, prev = i, pct
            ranks[peer_id] = rank
        cohorts[key] = (ranks, exam_name, len(scored))

    out = {}
    for sid, exam_id in chosen.items():
        cls_id = class_of.get(sid)
        if not cls_id or not exam_id:
            continue
        entry = cohorts.get((cls_id, exam_id))
        if not entry:
            continue
        ranks, exam_name, cohort_size = entry
        if sid in ranks:
            out[sid] = {"rank": ranks[sid], "of": cohort_size,
                        "exam": exam_name}
    return out


def _weekday_list(today=None, n=5):
    """The n most recent weekdays (Mon-Fri), oldest first."""
    today = today or date.today()
    days, d = [], today
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    return list(reversed(days))


def _weekly_top_rows(school, days, limit=8):
    """Top-N students by weekly attendance without loading the whole school.

    The dashboard card only renders eight rows; the previous helper built
    objects for up to 400 students and sorted them in Python. Two indexed
    queries now return the same top rows: one grouped read finds each
    student's present/seen counts, then one read pulls the cells for the
    shortlisted students only.
    """
    from django.db.models import Q as _Q

    from .models import Attendance, Student

    stats = (Attendance.objects.filter(student__school=school, date__in=days)
             .values("student_id")
             .annotate(present=Count("id", filter=_Q(status__in=("Present", "Late"))),
                       seen=Count("id")))
    ranked = sorted(
        stats,
        key=lambda r: (-(r["present"] / r["seen"]) if r["seen"] else 1,
                       r["student_id"]),
    )[:limit]
    ids = [r["student_id"] for r in ranked]
    if not ids:
        return []
    students = {
        s.id: s for s in Student.objects.filter(id__in=ids)
        .select_related("student_class")
    }
    lookup = {
        (sid, d): status for sid, d, status in
        Attendance.objects.filter(student_id__in=ids, date__in=days)
        .values_list("student_id", "date", "status")
    }
    rows = []
    for stat in ranked:
        student = students.get(stat["student_id"])
        if student is None:
            continue
        cells = [lookup.get((student.id, d)) for d in days]
        rows.append({
            "student": student, "cells": cells,
            "rate": stat["present"] / stat["seen"] if stat["seen"] else -1,
            "rate_pct": (int(round(stat["present"] / stat["seen"] * 100))
                         if stat["seen"] else None),
            "present": stat["present"], "seen": stat["seen"],
        })
    return rows


def _weekly_rows(school, students, days):
    """Rows for the weekly attendance grid, highest present-rate first.
    Cell values: 'Present' / 'Absent' / 'Late' / None."""
    from .models import Attendance
    ids = [s.id for s in students]
    recs = (Attendance.objects.filter(student__school=school,
                                      student_id__in=ids, date__in=days)
            .values_list("student_id", "date", "status"))
    lookup = {}
    for sid, d, status in recs:
        lookup[(sid, d)] = status
    rows = []
    for s in students:
        cells = [lookup.get((s.id, d)) for d in days]
        present = sum(1 for c in cells if c in ("Present", "Late"))
        seen = sum(1 for c in cells if c is not None)
        rate = (present / seen) if seen else -1  # -1 sorts no-record last
        rows.append({"student": s, "cells": cells, "rate": rate,
                     "rate_pct": int(round(rate * 100)) if rate >= 0 else None,
                     "present": present, "seen": seen})
    rows.sort(key=lambda r: (-r["rate"], (r["student"].name or "").lower()))
    return rows


def _perm_sort_key(entry):
    """Teachers with most granted permissions first, then staff, both
    name-ascending as tiebreak."""
    granted = sum(1 for _p, field in _PERM_FIELDS
                  if getattr(entry["perm"], field, False))
    return (0 if entry["kind"] == "t" else 1, -granted,
            (entry["name"] or "").lower())


# =========================================================
# School-admin card/detail pages
# =========================================================
def is_school_admin(user):
    """True for a login that runs a school's admin desk.

    A group head office runs the very same desk across every campus of its
group: GroupCampusMiddleware pins ``user.school`` to the campus in scope, so
    a head office login must pass the action guards a school admin passes.
    ``role=\"group_admin\"`` alone is not enough — the login must be linked to
    a real group (see group_access.is_group_head).
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if getattr(user, "role", None) in ("ceo", "super_admin", "admin"):
        return True
    from .group_access import is_group_head
    return is_group_head(user)


def _admin_or_redirect(request):
    if not is_school_admin(request.user):
        return redirect("school_admin_dashboard")
    return None


@login_required
def admin_teacher_workload_page(request):
    """Full, paginated teacher workload table (every teacher)."""
    golive = _admin_or_redirect(request)
    if golive:
        return golive
    school = get_school(request.user)
    teachers = (Teacher.objects.filter(school=school)
                .prefetch_related("classes", "subjects"))
    rows, _unassigned = _workload_rows(teachers)

    q = request.GET.get("q", "").strip()
    status_f = request.GET.get("status", "")  # assigned | unassigned
    if q:
        rows = [r for r in rows if q.lower() in (r["teacher"].full_name or "").lower()]
    if status_f == "assigned":
        rows = [r for r in rows if r["load"] > 0]
    elif status_f == "unassigned":
        rows = [r for r in rows if r["load"] == 0]

    page_obj = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "results/school_admin/teacher_workload.html", {
        "page_obj": page_obj,
        "rows": page_obj.object_list,
        "q": q,
        "status_filter": status_f,
        "total_teachers": len(rows),
    })


@login_required
def admin_weekly_attendance_page(request):
    """Full weekly attendance grid with class/stream/date filters + paging."""
    golive = _admin_or_redirect(request)
    if golive:
        return golive
    school = get_school(request.user)
    from .models import SchoolClass, Stream

    ref = request.GET.get("date") or ""
    try:
        ref_date = date.fromisoformat(ref)
    except (TypeError, ValueError):
        ref_date = date.today()
    days = _weekday_list(ref_date, 5)

    students = Student.objects.filter(school=school).select_related(
        "student_class", "student_class__stream")
    class_f = request.GET.get("class") or ""
    stream_f = request.GET.get("stream") or ""
    q = request.GET.get("q", "").strip()
    if class_f:
        students = students.filter(student_class_id=class_f)
    if stream_f:
        students = students.filter(student_class__stream_id=stream_f)
    if q:
        from django.db.models import Q as _Q
        students = students.filter(_Q(name__icontains=q)
                                   | _Q(student_id__icontains=q))

    # Paginate students first (20/page), build the grid for that page only.
    page_obj = Paginator(students.order_by("name"), 20).get_page(request.GET.get("page"))
    rows = _weekly_rows(school, page_obj.object_list, days)

    return render(request, "results/school_admin/weekly_attendance.html", {
        "page_obj": page_obj,
        "rows": rows,
        "days": days,
        "ref_date": ref_date,
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "streams": Stream.objects.filter(school=school).order_by("name")
        if hasattr(Stream, "school") else Stream.objects.all().order_by("name"),
        "class_f": class_f,
        "stream_f": stream_f,
        "q": q,
        "total_students": students.count(),
    })


@login_required
def admin_staff_permissions_page(request):
    """Full staff-permissions management page (the save surface)."""
    golive = _admin_or_redirect(request)
    if golive:
        return golive
    school = get_school(request.user)

    teachers = Teacher.objects.filter(school=school).select_related("teacherpermission")
    perm_entries = []
    for t in teachers:
        if hasattr(t, "teacherpermission"):
            _name = t.full_name
            if not _name and t.user_id:
                _name = t.user.get_full_name() or t.user.username
            perm_entries.append({
                "id": t.id, "kind": "t", "name": _name or f"Teacher {t.id}",
                "perm": t.teacherpermission,
            })
    for rec in StaffRecord.objects.filter(school=school).exclude(
            teacher__isnull=False).order_by("name"):
        perm, _ = StaffPermission.objects.get_or_create(staff=rec)
        perm_entries.append({"id": rec.id, "kind": "s", "name": rec.name,
                             "perm": perm})
    perm_entries.sort(key=_perm_sort_key)

    q = request.GET.get("q", "").strip()
    kind_f = request.GET.get("kind", "")  # t | s
    if q:
        perm_entries = [e for e in perm_entries if q.lower() in e["name"].lower()]
    if kind_f in ("t", "s"):
        perm_entries = [e for e in perm_entries if e["kind"] == kind_f]

    page_obj = Paginator(perm_entries, 20).get_page(request.GET.get("page"))
    return render(request, "results/school_admin/staff_permissions.html", {
        "page_obj": page_obj,
        "entries": page_obj.object_list,
        "perm_fields": [(k, f, _perm_label(k)) for k, f in _PERM_FIELDS],
        "q": q,
        "kind_filter": kind_f,
        "total_entries": len(perm_entries),
    })


@login_required
def admin_activity_log(request):
    """School-scoped activity log: filters, search, paging, CSV export."""
    golive = _admin_or_redirect(request)
    if golive:
        return golive
    school = get_school(request.user)

    qs = (AuditLog.objects.filter(school=school)
          .select_related("user").order_by("-timestamp"))
    user_f = request.GET.get("user") or ""
    type_f = request.GET.get("type") or ""
    dfrom = request.GET.get("from") or ""
    dto = request.GET.get("to") or ""
    q = request.GET.get("q", "").strip()
    if user_f:
        qs = qs.filter(user_id=user_f)
    if type_f:
        qs = qs.filter(action_type=type_f)
    module_f = request.GET.get("module") or ""
    if module_f:
        qs = qs.filter(module=module_f)
    role_f = request.GET.get("role") or ""
    if role_f:
        qs = qs.filter(actor_role=role_f)
    if dfrom:
        qs = qs.filter(timestamp__date__gte=dfrom)
    if dto:
        qs = qs.filter(timestamp__date__lte=dto)
    if q:
        from django.db.models import Q as _Q
        qs = qs.filter(_Q(action__icontains=q)
                       | _Q(action_details__icontains=q)
                       | _Q(user__username__icontains=q))

    if request.GET.get("export") == "csv":
        import csv as _csv
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="activity-log.csv"'
        w = _csv.writer(resp)
        w.writerow(["Timestamp", "User", "Role", "Action", "Type", "Module", "Details", "IP"])
        for log in qs[:5000]:
            w.writerow([log.timestamp, log.user.username if log.user else "—",
                        log.actor_role or (log.user.role if log.user else "—"),
                        log.action, log.action_type or "—", log.module or "—",
                        log.action_details or "—", log.ip_address or "—"])
        return resp

    actors = User.objects.filter(auditlog__school=school).distinct().order_by("username")
    types = (AuditLog.objects.filter(school=school)
             .exclude(action_type__isnull=True).values_list("action_type", flat=True)
             .distinct().order_by("action_type"))

    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))
    from .audit import MODULE_LABELS
    used_modules = (AuditLog.objects.filter(school=school).exclude(module="")
                    .values_list("module", flat=True).distinct()
                    .order_by("module"))
    module_choices = [(m, MODULE_LABELS.get(m, m.title())) for m in used_modules]
    used_roles = (AuditLog.objects.filter(school=school).exclude(actor_role="")
                  .values_list("actor_role", flat=True).distinct().order_by("actor_role"))
    return render(request, "results/school_admin/activity_log.html", {
        "page_obj": page_obj,
        "logs": page_obj.object_list,
        "actors": actors,
        "types": types,
        "user_f": user_f,
        "type_f": type_f,
        "module_f": module_f,
        "module_choices": module_choices,
        "role_f": role_f,
        "role_choices": list(used_roles),
        "dfrom": dfrom,
        "dto": dto,
        "q": q,
        "total_logs": qs.count(),
    })


_PERM_RECORD_UNSET = object()


def _perm_record_for(user):
    """The TeacherPermission/StaffPermission row backing this login user.

    Memoised on the user instance: the resolved record does not change while
    a request is being served, and a page can ask a dozen times (nav,
    sidebar, guards, template tags). Each miss cost up to three queries, so
    caching it saved most of the per-page query budget for students, parents
    and unlinked staff — the accounts with no teacher row to find.

    Resolution order: the explicit user FK link first (Teacher.user /
    StaffRecord.user), then the email fallback. Looking up by email alone
    silently denied teachers whose account link existed but email did not
    match — the admin granted access, the dashboard could not see it.
    """
    if not user.is_authenticated:
        return None
    cached = getattr(user, "_perm_record_cache", _PERM_RECORD_UNSET)
    if cached is not _PERM_RECORD_UNSET:
        return cached
    record = _resolve_perm_record(user)
    user._perm_record_cache = record
    return record


def _resolve_perm_record(user):
    """Uncached lookup behind :func:`_perm_record_for`."""
    try:
        t = user.teacher
    except Exception:
        t = None
    if t is not None and getattr(t, "teacherpermission", None) is not None:
        return t.teacherpermission
    if user.email:
        # Prefer a roster row in the user's own school: demo data often
        # duplicates the same person across schools, and a cross-school
        # email match silently shadowed the real permission row.
        t2 = None
        if user.school_id:
            t2 = (Teacher.objects.filter(email__iexact=user.email,
                                         school_id=user.school_id)
                  .select_related("teacherpermission").first())
        if t2 is None:
            t2 = (Teacher.objects.filter(email__iexact=user.email)
                  .select_related("teacherpermission").first())
        if t2 is not None and getattr(t2, "teacherpermission", None) is not None:
            return t2.teacherpermission
    try:
        rec = user.staff_record
    except Exception:
        rec = None
    if rec is not None and getattr(rec, "staffpermission", None) is not None:
        return rec.staffpermission
    if user.email:
        rec2 = None
        if user.school_id:
            rec2 = (StaffRecord.objects.filter(email__iexact=user.email,
                                               school_id=user.school_id)
                    .select_related("staffpermission").first())
        if rec2 is None:
            rec2 = (StaffRecord.objects.filter(email__iexact=user.email)
                    .select_related("staffpermission").first())
        if rec2 is not None and getattr(rec2, "staffpermission", None) is not None:
            return rec2.staffpermission
    return None


def _perm_value(user, field):
    """Permission boolean for a non-admin user; None when the user has no
    teacher/staff record (students/parents). Admins always pass."""
    if not user.is_authenticated:
        return None
    if user.is_superuser or user.role in ("ceo", "super_admin", "admin"):
        return True
    # A group head office login carries school-admin rights on every campus it
    # oversees (the request is pinned to a campus of its own group by
    # GroupCampusMiddleware) — but only while it is really linked to a group.
    from .group_access import is_group_head
    if is_group_head(user):
        return True
    # The Store Manager is the centre of ERP & Operations — stock, assets,
    # procurement and the kitchen, including requisition approval — so those
    # module flags are always theirs, whatever the per-staff checkboxes say.
    # Every row is still filtered by their own school.
    if field in _ERP_FULL_ACCESS_FIELDS:
        try:
            from .portal import is_store_manager
            if is_store_manager(user):
                return True
        except Exception:
            pass
    perm = _perm_record_for(user)
    if perm is None:
        return None
    return getattr(perm, field, False)


def has_perm_flag(user, field):
    """Public check used across modules: True only when the permission is
    explicitly granted (or the user is an admin)."""
    return _perm_value(user, field) is True


#: ERP & Operations permissions the Store Manager holds by virtue of the role.
_ERP_FULL_ACCESS_FIELDS = {"can_access_erp", "can_manage_assets"}

#: Permission field -> LOCKABLE_MODULES key used for the Access-Denied
#: experience a teacher lands on when they deep-link a denied page.
_PERM_FIELD_TO_LOCK = {
    "can_upload_marks": "marks",
    "can_view_results": "results",
    "can_view_exam_results": "results",
    "can_upload_summary": "results",
    "can_export_results": "results",
    "can_manage_exams": "exams",
    "can_mark_attendance": "attendance",
    "can_log_attendance": "attendance",
    "can_view_attendance_records": "attendance",
    "can_view_teacher_attendance": "attendance",
    "can_apply_off_duty": "attendance",
    "can_view_timetable": "timetable",
    "can_view_analytics": "analytics",
    "can_access_communication": "communication",
    "can_access_discipline": "discipline",
    "can_access_library": "library",
    "can_access_sports": "sports",
    "can_access_curriculum": "curriculum",
    "can_manage_curriculum": "curriculum",
    "can_access_transport": "transport",
    "can_access_health": "health",
    "can_access_erp": "erp",
    "can_access_accommodation": "accommodation",
    "can_manage_elections": "elections",
    "can_manage_approvals": "approvals",
}


def require_perm(field):
    """Enforce a TeacherPermission/StaffPermission for non-admin users.

    Teachers deep-linking a denied page land on the same Access-Denied
    experience the sidebar popup uses (never a raw 404/500).
    """
    lock_key = _PERM_FIELD_TO_LOCK.get(field)

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if _perm_value(request.user, field) is not True:
                if getattr(request.user, "role", None) == "teacher" and lock_key:
                    try:
                        url = reverse("module_locked", kwargs={"key": lock_key})
                    except NoReverseMatch:
                        url = None
                    if url:
                        return redirect(f"{url}?reason=perm")
                messages.error(
                    request,
                    "You do not have permission to access this page. "
                    "Ask your school admin to enable it for you.",
                )
                if getattr(request.user, "role", None) == "teacher":
                    return redirect("teacher_dashboard")
                return redirect("login")
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def _set_perm_fields(perm, obj_id, post, kind):
    """Apply posted checkboxes onto a permission model.

    Accepts both naming conventions used by the dashboard templates:
    "<key>_<kind>_<id>" (current) and "<key>_<kind><id>" (legacy)."""
    for key, field in _PERM_FIELDS:
        setattr(
            perm, field,
            f"{key}_{kind}_{obj_id}" in post or f"{key}_{kind}{obj_id}" in post,
        )


# CEO-controlled module matrix: SchoolFeatureAccess field -> sidebar keys it gates.
_FEATURE_PERM_KEYS = {
    "students": ["students"],
    "teachers": ["teachers", "teacher_records"],
    "attendance": ["attendance", "attendance_records", "log_attendance", "off_duty"],
    "results": ["results", "upload", "exam_results", "export_results", "upload_summary"],
    "exams": ["exams"],
    "classes": ["classes", "subjects", "streams"],
    "timetable": ["timetable"],
    "fees": ["fees", "fee_records", "add_fee_payment"],
    "accounting": ["accounting", "accountant"],
    "library": ["library"],
    "events": ["events"],
    "alumni": ["alumni"],
    "teacher_attendance": ["teacher_attendance"],
    "accounts": ["accounts"],
    "documents": ["documents"],
    "tuition": ["tuition"],
    "assets": ["assets"],
    "hr": ["hr"],
    "transport": ["transport"],
    "health": ["health"],
    "communication": ["communication"],
    "erp": ["erp"],
    "sports": ["sports"],
    "accommodation": ["accommodation"],
    "discipline": ["discipline"],
    "analytics": ["analytics"],
    "staff": ["staff"],
    "elections": ["elections"],
    "approvals": ["approvals"],
    "curriculum": ["curriculum"],
}
_KEY_TO_FEATURE = {
    key: feature
    for feature, keys in _FEATURE_PERM_KEYS.items()
    for key in keys
}


def _school_feature_access(user):
    """CEO-controlled per-school module visibility (None when unscoped).

    Read-only (no get_or_create): a missing row means every module is
    enabled, which is exactly what ``getattr(access, feature, True)``
    consumers already assume. Avoids a write attempt per page load.
    """
    school = getattr(user, "school", None)
    if school is None:
        return None
    from .feature_access import access_row
    return access_row(school)


def _sidebar_perms(user):
    """Map every sidebar permission key -> bool for the current user.

    Admins get everything by default, then the CEO's per-school module
    matrix trims what the school may see. Non-admin users see only what
    their school admin granted them.

    Cached on the user instance for the rest of THIS request only: the
    permission context processor and the page's own view both ask for it, and
    without the cache every page paid for the same school/feature/suspension
    reads twice. Permission edits still apply on the very next request.
    """
    if not user.is_authenticated:
        return {}
    cached = getattr(user, "_sidebar_perms_cache", None)
    if cached is not None:
        # Copy so a caller mutating its copy cannot affect the rest of the
        # request; the cached mapping itself is never handed out.
        return dict(cached)
    if user.is_superuser or getattr(user, "role", None) in (
            "ceo", "admin", "CEO", "group_admin"):
        # A group head runs its campuses exactly like a school admin; the
        # group middleware already scoped this request to one of its schools.
        perms = {key: True for key, _ in _PERM_FIELDS}
        perms["curriculum"] = True
        access = _school_feature_access(user)
        if access is not None:
            for key in list(perms):
                feature = _KEY_TO_FEATURE.get(key)
                if feature and not getattr(access, feature, True):
                    perms[key] = False
        school = getattr(user, "school", None)
        if school is not None:
            from .feature_access import control_row as _control_row
            control = _control_row(school)
            if control is not None and control.is_suspended:
                perms = {key: False for key in perms}
        user._sidebar_perms_cache = perms
        return dict(perms)
    perm = _perm_record_for(user)
    if perm is None:
        return {}
    perms = {key: bool(getattr(perm, field, False)) for key, field in _PERM_FIELDS}
    # Curriculum is an admin-only grant (kept out of _PERM_FIELDS so users can
    # never self-grant it via a crafted POST), but teachers must still SEE the
    # grant: the dashboard Lesson Plans button reads sidebar_perms.curriculum.
    perms["curriculum"] = bool(getattr(perm, "can_access_curriculum", False))

    # The school must ALSO hold the module from the Control Tower. This is
    # what keeps a per-teacher grant from bypassing a school-wide module
    # switch, and it is the same matrix admins see on their own sidebar.
    access = _school_feature_access(user)
    if access is not None:
        for key in list(perms):
            feature = _KEY_TO_FEATURE.get(key)
            if feature and not getattr(access, feature, True):
                perms[key] = False
    user._sidebar_perms_cache = perms
    return dict(perms)


# =========================================================
# CEO SCHOOL CONTROL CENTER — govern every school's access
# =========================================================
@login_required
def ceo_school_control(request, school_id=None):
    """Control Tower governance hub: the CEO picks a school and controls what
    its users see (module matrix) and what they can do (plan, suspension,
    force logout)."""
    if not (request.user.is_superuser or getattr(request.user, "role", None) == "ceo"):
        messages.error(request, "CEO access required.")
        return redirect("login")

    from django.contrib.sessions.models import Session as _Session
    from django.utils import timezone as _tz

    # ---- POST actions --------------------------------------------------
    if request.method == "POST":
        action = request.POST.get("action")
        target_id = request.POST.get("school_id") or school_id
        school = get_object_or_404(School, id=target_id) if target_id else None

        if school is None:
            return redirect("ceo_school_control")

        if action == "features":
            access, _ = SchoolFeatureAccess.objects.get_or_create(school=school)
            form = SchoolFeatureAccessForm(request.POST, instance=access)
            if form.is_valid():
                form.save()
                messages.success(request, f"Module access updated for {school.name}.")
            else:
                messages.error(request, "Could not save module access.")
            return redirect("ceo_school_control", school_id=school.id)

        if action == "subscription":
            sub, _ = SchoolSubscription.objects.get_or_create(school=school)
            sub.plan_type = request.POST.get("plan_type", "trial")
            sub.is_active = request.POST.get("is_active") == "on"
            try:
                sub.end_date = (request.POST.get("end_date") or None)
            except Exception:
                sub.end_date = None
            sub.save()
            school.subscription_plan = sub.plan_type
            school.subscription_expiry = sub.end_date
            school.save()
            messages.success(request, f"Subscription updated for {school.name}.")
            return redirect("ceo_school_control", school_id=school.id)

        if action == "suspend":
            control, _ = SchoolControl.objects.get_or_create(school=school)
            control.is_suspended = True
            control.is_active = False
            control.suspended_reason = request.POST.get("reason", "Suspended by CEO").strip()
            control.save()
            AuditLog.objects.create(user=request.user, school=school,
                                    action="SUSPEND_SCHOOL", action_type="update",
                                    model_name="School", object_id=str(school.id),
                                    action_details=f"{school.name} suspended by CEO")
            messages.warning(request, f"{school.name} suspended — its users are now locked out.")
            return redirect("ceo_school_control", school_id=school.id)

        if action == "activate":
            control, _ = SchoolControl.objects.get_or_create(school=school)
            control.is_suspended = False
            control.is_active = True
            control.suspended_reason = ""
            control.save()
            AuditLog.objects.create(user=request.user, school=school,
                                    action="ACTIVATE_SCHOOL", action_type="update",
                                    model_name="School", object_id=str(school.id),
                                    action_details=f"{school.name} reactivated by CEO")
            messages.success(request, f"{school.name} is active again.")
            return redirect("ceo_school_control", school_id=school.id)

        if action == "logout_all":
            # Scoped: only log out sessions belonging to this school's users.
            killed = 0
            for sess in _Session.objects.all():
                try:
                    data = sess.get_decoded()
                except Exception:
                    continue
                uid = data.get("_auth_user_id")
                if not uid:
                    continue
                try:
                    u = User.objects.get(pk=uid)
                except User.DoesNotExist:
                    continue
                if getattr(u, "school_id", None) == school.id:
                    sess.delete()
                    killed += 1
            SystemEvent.objects.create(school=school, user=request.user,
                                       event_type="logout_all",
                                       message=f"All {school.name} users logged out by CEO")
            messages.success(request, f"Logged out {killed} active session(s) for {school.name}.")
            return redirect("ceo_school_control", school_id=school.id)

        return redirect("ceo_school_control", school_id=school.id)

    # ---- GET -----------------------------------------------------------
    schools_qs = School.objects.all().order_by("name")
    school = None
    if school_id:
        school = get_object_or_404(School, id=school_id)
        access, _ = SchoolFeatureAccess.objects.get_or_create(school=school)
        form = SchoolFeatureAccessForm(instance=access)
        control, _ = SchoolControl.objects.get_or_create(school=school)
        sub = getattr(school, "schoolsubscription", None)
    else:
        form = None
        control = None
        sub = None

    # Per-school summary rows for the picker table. Three batched reads
    # instead of three queries per school: the old get_or_create loop meant 62
    # queries for 18 schools and grew linearly with the customer list.
    school_ids = list(schools_qs.values_list("id", flat=True))
    access_by_school = {
        a.school_id: a for a in SchoolFeatureAccess.objects.filter(
            school_id__in=school_ids)
    }
    control_by_school = {
        c.school_id: c for c in SchoolControl.objects.filter(
            school_id__in=school_ids)
    }
    subs_by_school = {
        s.school_id: s for s in SchoolSubscription.objects.filter(
            school_id__in=school_ids)
    }
    rows = []
    for s in schools_qs:
        a = access_by_school.get(s.id)
        c = control_by_school.get(s.id)
        sub2 = subs_by_school.get(s.id)
        rows.append({
            "school": s,
            "enabled": len(a.enabled_modules()) if a else 0,
            "total": 29,
            "plan": sub2.plan_type if sub2 else "trial",
            "active": sub2.is_active if sub2 else False,
            "suspended": c.is_suspended if c else False,
        })

    return render(request, "results/ceo_school_control.html", {
        "rows": rows,
        "school": school,
        "form": form,
        "control": control,
        "subscription": sub,
        "today": _tz.localdate(),
    })



def get_school(user):

    if not user or not user.is_authenticated:
        return None

    # superadmin sees everything
    if user.is_superuser:
        return None

    # ----------------------------
    # 1. SCHOOL ADMIN
    # ----------------------------
    try:
        if getattr(user, "schooladmin", None):
            return user.schooladmin.school
    except Exception:
        pass

    # ----------------------------
    # 2. TEACHER
    # ----------------------------
    try:
        if getattr(user, "teacher", None):
            return user.teacher.school
    except Exception:
        pass

    # ----------------------------
    # 3. STUDENT
    # ----------------------------
    try:
        if getattr(user, "student", None):
            return user.student.school
    except Exception:
        pass

    # ----------------------------
    # 4. DIRECT USER SCHOOL (Cynthia case fix)
    # ----------------------------
    school = getattr(user, "school", None)
    if school:
        return school

    return None
# ---------------- SUBJECT HEADERS ----------------
SUBJECT_HEADERS = ["ENG", "KIS", "MAT", "INTSCI", "PRETECH", "CRE", "SST"]

# ---------------- PERFORMANCE LEVEL ----------------
POINTS_MAP = {
    "BE2": 1, "BE1": 2,
    "AE2": 3, "AE1": 4,
    "ME2": 5, "ME1": 6,
    "EE2": 7, "EE1": 8,
}

def performance_level(score):
    # Delegates to the configurable grading engine (legacy CBC fallback keeps
    # identical boundaries for schools without a custom system).
    return grading.calculate_grade(score)["grade_code"]

# ---------------- AUTH ----------------


def _login_response(request, context, status=200):
    """Render the sign-in page so no cache (CDN, proxy, phone) can keep it.

    A cached sign-in page shipped an old token with a cookie it did not set —
    exactly how sign-ins started failing with a correct password.
    """
    response = render(request, "results/login.html", context, status=status)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, private, max-age=0"
    response["Pragma"] = "no-cache"
    response["Vary"] = "Cookie"
    return response


# Signing in is deliberately exempt from the CSRF token.
#
# The token was rejected on ordinary, correct sign-ins — a login page cached by
# a CDN, a phone restoring an old form, a cookie dropped behind a proxy, an
# edge that rewrites the host — so the password was never checked and the user
# was told their page had expired. A CSRF token cannot be made reliable across
# all of those, and the cost of failing is that nobody can sign in at all.
#
# What still protects the form: the password itself, the brute-force throttle
# below, SameSite session cookies, and the fact that signing someone into an
# account they did not choose grants no access to data (login CSRF). Every
# other form in the app keeps its CSRF token.
@csrf_exempt
def login_view(request):

    if request.method == "POST":

        # Surrounding whitespace from phone keyboards / copy-paste is never
        # part of a username. The password is left exactly as typed.
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password")

        # Brute-force guard. Checked before hashing a password so a flood of
        # failed attempts cannot burn CPU, and worded generically so it never
        # reveals whether the account exists.
        from . import login_throttle

        if login_throttle.is_locked(request, username):
            return _login_response(request, {
                "form": AuthenticationForm(),
                "login_error": (
                    "Too many failed sign-in attempts. Please wait 15 minutes "
                    "and try again."
                ),
            }, status=429)

        # People sign in with what they remember: their email address, or their
        # name in any letter case. Resolve that to the stored username before
        # the password is checked, so a correct password is never refused
        # because of capitalisation or because an email was typed instead.
        if username:
            match = User.objects.filter(username=username).first()
            if match is None:
                match = User.objects.filter(username__iexact=username).first()
            if match is None and "@" in username:
                match = User.objects.filter(email__iexact=username).first()
            if match is not None:
                username = match.username

        user = authenticate(request, username=username, password=password)

        if user is not None:
            login_throttle.clear(request, username)
            login(request, user)
            # Clear any stale queued messages (e.g. from failed attempts
            # before this successful login) so dashboards start clean.
            list(messages.get_messages(request))
            from .audit import log_event, EVENT_TYPE_LOGIN
            log_event(user, getattr(user, "school", None), "Signed in",
                      action_type=EVENT_TYPE_LOGIN, module="core",
                      model_name="Session", request=request)

            # =========================
            # SAAS TRIAL AUTO-CREATION
            # =========================
            if hasattr(user, "school") and user.school:

                if not SchoolSubscription.objects.filter(school=user.school).exists():
                    SchoolSubscription.create_trial(user.school)            # =========================
            # DESTINATION — one resolver for every caller
            # =========================
            # This ladder used to be duplicated inside this module (twice)
            # while portal_views._home_for_role held a second, tuition-blind
            # one — so the shell's home link, portal_login and the news
            # redirect disagreed with login and bounced tuition logins to the
            # school dashboards. Both now share _home_for_role, which asks
            # tuition_auth.tuition_home_for first: Control Tower staff,
            # tuition tutors, tuition-only students/parents, then the
            # unchanged school role ladder (teacher / staff-accountant /
            # student / parent / admin) with `dashboard` as the fallback.
            from .portal_views import _home_for_role
            return redirect(_home_for_role(user))

        else:

            login_throttle.record_failure(request, username)

            # No session flash here: login.html renders its own inline
            # error for failed attempts. Queueing one leaks into the next
            # page that renders the messages loop (stale-error pile-up).
            pass

    # Failed POSTs re-render with the inline error. The form is deliberately
    # left unbound: validating an AuthenticationForm here would run
    # authenticate() a second time, and every backend re-hashes the password
    # (three full PBKDF2 hashes per wrong password on legacy accounts) just to
    # reproduce a message we already know. That second pass made a mistyped
    # sign-in take several extra seconds.
    if request.method == "POST":
        # "No password at all" is a different dead end from a wrong password;
        # say which one so the account owner knows to ask for a reset.
        login_error = "Invalid username or password. Please try again."
        ident = (request.POST.get("username") or "").strip()
        if ident:
            candidates = list(User.objects.filter(username__iexact=ident)[:5])
            if not candidates and "@" in ident:
                candidates = list(User.objects.filter(email__iexact=ident)[:5])
            # Only when *every* matching account is password-less: if any of
            # them can be signed into, the generic message is the honest one.
            # NB: Django reports has_usable_password() == True for an EMPTY
            # hash ('' is not None and has no '!' prefix), so test it too.
            if candidates and not any(
                c.password and c.has_usable_password() for c in candidates
            ):
                login_error = (
                    "This account has no password set yet, so it cannot be "
                    "signed into. Ask your school administrator to reset it."
                )
        return _login_response(
            request, {"form": AuthenticationForm(), "login_error": login_error})
    return _login_response(request, {"form": AuthenticationForm()})

@csrf_exempt
def logout_view(request):
    """Sign out. Never fails on a stale token — leaving must always work.

    CSRF on logout only protects against being signed out against your will,
    which is a nuisance, not a data risk. Being unable to sign out (the
    "session was refreshed" page) is the worse failure.
    """
    logout(request)
    return redirect("login")
def register_view(request):
    """Create-your-school signup: brand-new users register their school,
    become its School Admin with a 30-day trial, and land on their
    dashboard ready to add students, staff and classes."""
    if request.user.is_authenticated:
        return redirect("dashboard")

    errors = {}
    values = {"school_name": "", "full_name": "", "username": "", "email": ""}

    if request.method == "POST":
        import re as _re
        from datetime import date as _date
        from datetime import timedelta as _td

        from django.db import transaction as _transaction

        from .models import School as _School, SchoolSubscription as _Sub

        values["school_name"] = (request.POST.get("school_name") or "").strip()
        values["full_name"] = (request.POST.get("full_name") or "").strip()
        values["username"] = (request.POST.get("username") or "").strip()
        values["email"] = (request.POST.get("email") or "").strip().lower()
        password1 = request.POST.get("password1") or ""
        password2 = request.POST.get("password2") or ""

        if not values["school_name"]:
            errors["school_name"] = "School name is required."
        if not values["full_name"]:
            errors["full_name"] = "Your full name is required."
        if not values["username"]:
            errors["username"] = "Username is required."
        elif " " in values["username"] or ":" in values["username"] or "@" in values["username"]:
            # ':' is reserved for SchoolCode:ID logins; keep usernames simple.
            errors["username"] = "Use letters, numbers, dots, dashes or underscores only."
        elif User.objects.filter(username__iexact=values["username"]).exists():
            errors["username"] = "That username is already taken."
        if values["email"] and User.objects.filter(email__iexact=values["email"]).exists():
            errors["email"] = "An account with that email already exists."
        if len(password1) < 6:
            errors["password1"] = "Password must be at least 6 characters."
        if password1 != password2:
            errors["password2"] = "Passwords do not match."

        if not errors:
            with _transaction.atomic():
                # Unique school code, matching the SCH0001 convention that
                # student/parent logins (SchoolCode:ID) depend on.
                existing_codes = list(
                    _School.objects.exclude(code__isnull=True)
                    .values_list("code", flat=True)
                )
                max_n = 0
                for code in existing_codes:
                    m = _re.match(r"^SCH(\d+)$", code)
                    if m:
                        max_n = max(max_n, int(m.group(1)))
                school_code = None
                candidate = max_n + 1
                while candidate <= 999999:
                    trial_code = f"SCH{candidate:04d}"
                    if trial_code not in existing_codes:
                        school_code = trial_code
                        break
                    candidate += 1
                if school_code is None:
                    import secrets as _secrets
                    school_code = f"SCH{_secrets.randbelow(900000) + 100000}"

                school = _School.objects.create(
                    name=values["school_name"], code=school_code
                )
                parts = values["full_name"].split(" ", 1)
                user = User.objects.create_user(
                    username=values["username"],
                    email=values["email"] or None,
                    password=password1,
                    first_name=parts[0],
                    last_name=parts[1] if len(parts) > 1 else "",
                    role="admin",
                    school=school,
                )
                # 30-day trial so every module is reachable immediately.
                # A post_save signal may already have created a subscription
                # row for the new school — update it rather than colliding.
                _Sub.objects.update_or_create(
                    school=school,
                    defaults={
                        "plan_type": "trial",
                        "start_date": _date.today(),
                        "end_date": _date.today() + _td(days=30),
                        "is_active": True,
                    },
                )
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            messages.success(
                request,
                f"Welcome to EduData Hub, {user.first_name or user.username}! "
                f"Your school {school.name} (code {school.code}) is ready — "
                "start by adding students, teachers and classes.",
            )
            return redirect("school_admin_dashboard")

    return render(request, "results/register.html", {
        "errors": errors,
        "values": values,
    })

# ---------------- STUDENTS CRUD ----------------
@login_required
@login_required
@require_perm("can_manage_students")
def student_list(request):

    school = request.user.school
    students = Student.objects.filter(
        school=school
    )

    # Gender Filter (preserved across pagination via query string)
    gender = request.GET.get("gender")

    if gender:
        students = students.filter(gender=gender)

    # Optional dashboard-extension filters: search, class, stream, fee
    # status, student type and data-quality issue.
    from datetime import date as _date
    from datetime import timedelta as _timedelta

    from django.db.models import Q as _Q

    q = (request.GET.get("q") or "").strip()
    class_f = request.GET.get("class") or ""
    stream_f = request.GET.get("stream") or ""
    fee_f = request.GET.get("fee") or ""  # paid | partial | unpaid
    type_f = request.GET.get("type") or ""  # boarder | day
    issue_f = request.GET.get("issue") or ""  # noclass | dob | photo
    state_f = request.GET.get("state") or ""  # admissions lifecycle state

    # Reused for both the register filter and the data-quality chips.
    no_class_q = _Q(student_class__isnull=True) | _Q(student_class__stream__isnull=True)
    _today = _date.today()
    bad_dob_q = (
        _Q(date_of_birth__isnull=True)
        | _Q(date_of_birth__gt=_today)
        | _Q(date_of_birth__lt=_today - _timedelta(days=365 * 30))
    )
    no_photo_q = _Q(photo="") | _Q(photo__isnull=True)

    if class_f:
        students = students.filter(student_class_id=class_f)
    if stream_f:
        students = students.filter(student_class__stream_id=stream_f)
    if q:
        students = students.filter(
            _Q(name__icontains=q)
            | _Q(student_id__icontains=q)
            | _Q(parent_name__icontains=q)
            | _Q(parent_phone__icontains=q)
        )
    if type_f == "boarder":
        students = students.filter(
            student_type__in=["Boarding", "Weekly Boarding"])
    elif type_f == "day":
        students = students.filter(student_type="Day Scholar")
    if issue_f == "noclass":
        students = students.filter(no_class_q)
    elif issue_f == "dob":
        students = students.filter(bad_dob_q)
    elif issue_f == "photo":
        students = students.filter(no_photo_q)
    if state_f:
        students = students.filter(enrolment_state=state_f)

    students = students.select_related(
        "school", "student_class", "student_class__stream", "user",
        "transfer_in__from_school",
    ).order_by("name")

    # School-wide headline, gender, data-quality and lifecycle counts for the
    # header cards (never filtered). One grouped aggregate replaces twelve
    # separate COUNT queries.
    from django.db.models import Count as _Count, Q as _QCount
    school_students = Student.objects.filter(school=school)
    counts = school_students.aggregate(
        total=_Count("id"),
        male=_Count("id", filter=_QCount(gender="Male")),
        female=_Count("id", filter=_QCount(gender="Female")),
        boarders=_Count("id", filter=_QCount(
            student_type__in=["Boarding", "Weekly Boarding"])),
        day=_Count("id", filter=_QCount(student_type="Day Scholar")),
        no_class=_Count("id", filter=no_class_q),
        bad_dob=_Count("id", filter=bad_dob_q),
        no_photo=_Count("id", filter=no_photo_q),
        active=_Count("id", filter=_QCount(enrolment_state="active")),
        graduated=_Count("id", filter=_QCount(enrolment_state="graduated")),
        transferred=_Count("id", filter=_QCount(enrolment_state="transferred")),
        withdrawn=_Count("id", filter=_QCount(enrolment_state="withdrawn")),
    )
    all_students = counts["total"] or 0
    male_count = counts["male"] or 0
    female_count = counts["female"] or 0
    boarder_count = counts["boarders"] or 0
    day_count = counts["day"] or 0
    warnings = {
        "no_class": counts["no_class"] or 0,
        "bad_dob": counts["bad_dob"] or 0,
        "no_photo": counts["no_photo"] or 0,
    }
    # Admissions lifecycle: what the Centre's enrolment / re-enrolment /
    # transfer / graduation actions did to each learner.
    state_counts = {
        "all": all_students,
        "active": counts["active"] or 0,
        "graduated": counts["graduated"] or 0,
        "transferred": counts["transferred"] or 0,
        "withdrawn": counts["withdrawn"] or 0,
    }
    # The Admissions surface context processor shows the same register total;
    # let it reuse this grouped count instead of running COUNT(*) again.
    request._student_register_total = all_students

    # ---- Pagination: 20 records per page ----
    from django.core.paginator import Paginator
    paginator = Paginator(students, 20)
    if not (q or class_f or stream_f or type_f or issue_f or state_f or gender):
        # The header aggregate already counted the unfiltered register.
        paginator.count = all_students
    page_obj = paginator.get_page(request.GET.get("page", 1))

    # Fee badge + rank data for the table columns. One school-wide fee read
    # supplies both the page balances and the outstanding total.
    page_students = list(page_obj.object_list)
    fee_balances = _fee_balance_rows(page_students, school=school)
    fee_status = {sid: fb.get("status") for sid, fb in fee_balances.items()}
    # No school-wide rank aggregate here: the table only shows the latest
    # exam rank per row, and the unused query was a full Result scan.
    exam_ranks = _latest_exam_rank_map(school, page_students)

    # Learners who arrived from another campus of the group are read through
    # select_related("transfer_in__from_school") above: one join for the whole
    # page, never one query per row.

    # Row-action payloads for the in-page edit/delete/view modals.
    from .portal import student_login_credentials
    for _s in page_students:
        _fb = fee_balances.get(_s.id) or {}
        _xr = exam_ranks.get(_s.id) or {}
        _login = student_login_credentials(_s)
        _s.edit_json = json.dumps({
            "id": _s.id, "name": _s.name, "student_id": _s.student_id,
            "gender": _s.gender, "student_class_id": _s.student_class_id,
            "dob_iso": _s.date_of_birth.isoformat() if _s.date_of_birth else "",
            "student_type": _s.student_type,
            "parent_name": _s.parent_name, "parent_phone": _s.parent_phone,
            "prefect_of_class": bool(_s.prefect_of_class),
            "enrolment_state": _s.enrolment_state,
            "photo_url": _s.photo.url if _s.photo else "",
        })
        _s.delete_json = json.dumps({
            "id": _s.id, "name": _s.name, "student_id": _s.student_id,
            "class_name": str(_s.student_class) if _s.student_class else "",
        })
        _s.view_json = json.dumps({
            "id": _s.id, "name": _s.name, "student_id": _s.student_id,
            "gender": _s.gender,
            "class_name": str(_s.student_class) if _s.student_class else "—",
            "stream_name": (str(_s.student_class.stream)
                            if _s.student_class and _s.student_class.stream else "—"),
            "type_label": _s.student_type_label,
            "dob_display": _s.date_of_birth.strftime("%b %d, %Y") if _s.date_of_birth else "—",
            "parent_name": _s.parent_name or "—",
            "parent_phone": _s.parent_phone or "—",
            "prefect": bool(_s.prefect_of_class),
            "photo_url": _s.photo.url if _s.photo else "",
            "fee_status": _fb.get("status"),
            "fee_balance": _fb.get("balance_display", "—"),
            "in_credit": bool(_fb.get("in_credit")),
            "rank": _xr.get("rank"), "of": _xr.get("of"),
            "exam": _xr.get("exam"),
            "enrolment_state": _s.enrolment_state,
            "enrolment_state_label": _s.get_enrolment_state_display(),
            "enrolment_state_note": _s.enrolment_state_note,
            "login_username": _login["username"],
            "login_password": _login["password"],
            "login_default_password": _login["default_password"],
            "login_state": _login["state"],
            "login_url": reverse("login"),
            "detail_url": reverse("student_detail", args=[_s.id]),
        })

    # Outstanding fees is a school-wide headline, so it never changes when the
    # register is filtered; it comes from the same school-wide balances.
    outstanding_total = sum(
        (float((fb["balance"] or 0)) for fb in fee_balances.values()
         if (fb["balance"] or 0) > 0), 0.0,
    )

    from .models import SchoolClass as _SC, Stream as _ST
    # Read classes once with their streams, then let the edit form use the
    # same loaded list instead of querying again while it renders.
    class_qs = (
        _SC.objects.filter(school=school).select_related("stream")
        .order_by("name"))
    classes = list(class_qs)
    edit_form = StudentForm()
    class_field = edit_form.fields["student_class"]
    class_field.queryset = class_qs
    class_field.choices = [(c.pk, str(c)) for c in classes]
    if hasattr(_ST, "school"):
        streams = list(_ST.objects.filter(school=school).order_by("name"))
    else:
        streams = list(_ST.objects.all().order_by("name"))

    def _keep(sid):
        f = fee_status.get(sid)
        return (not fee_f) or (f == fee_f)

    if fee_f:
        page_students = [s for s in page_students if _keep(s.id)]
        paginator_count = len(page_students)
    else:
        paginator_count = paginator.count

    # Widgets for the in-page edit modal (the row payloads fill them in).
    return render(
        request,
        "results/student_list.html",
        {
            "page_obj": page_obj,
            "students": page_students,
            "edit_form": edit_form,
            "total_students": paginator_count,
            "all_students": all_students,
            "male_count": male_count,
            "female_count": female_count,
            "boarder_count": boarder_count,
            "day_count": day_count,
            "warnings": warnings,
            "state_counts": state_counts,
            "selected_gender": gender,
            "fee_status": fee_status,
            "fee_balances": fee_balances,
            "exam_ranks": exam_ranks,
            "outstanding_total": outstanding_total,
            "classes": classes,
            "streams": streams,
            "class_f": class_f,
            "stream_f": stream_f,
            "fee_f": fee_f,
            "type_f": type_f,
            "issue_f": issue_f,
            "state_f": state_f,
            "q": q,
            "has_filters": bool(
                q or class_f or stream_f or fee_f or type_f or issue_f
                or state_f or gender
            ),
        }
    )
@login_required
@require_perm("can_manage_students")
def add_student(request):

    form = StudentForm(request.POST or None, request.FILES or None)

    # Boarders can be given a bed right here; day scholars never get one.
    from django.db import transaction
    from modules.accommodation.models import Bed, BedAllocation

    boarding_types = ("Boarding", "Weekly Boarding")
    school = get_school(request.user) or getattr(request.user, "school", None)

    # Admission numbers follow the school's own format. The editor lives at
    # Admissions → ID number format (and in Control Tower → System Settings).
    from . import student_ids as sid

    id_format = sid.get_or_create_format(school) if school is not None else None
    allow_manual_id = bool(
        sid.clean_config(id_format.config).get("allow_manual")
    ) if id_format is not None else True

    def _form_context():
        return {
            "form": form,
            "vacant_beds": vacant_beds,
            "selected_bed": selected_bed,
            "allow_manual_id": allow_manual_id,
            "manual_student_id": (request.POST.get("student_id") or "").strip(),
            "next_student_id": (
                sid.preview_ids(school, 1)[0] if school is not None else ""
            ),
        }

    vacant_beds = (
        Bed.objects.filter(
            room__dormitory__school=school,
            is_occupied=False,
            is_under_maintenance=False,
        )
        .select_related("room", "room__dormitory", "bed_type")
        .order_by("room__dormitory__name", "room__room_number", "bed_number")
        if school is not None else Bed.objects.none()
    )
    selected_bed = request.POST.get("bed") or ""

    if request.method == "POST":

        if form.is_valid():

            student = form.save(commit=False)

            # =====================================
            # ASSIGN SCHOOL
            # =====================================
            if hasattr(request.user, "school"):
                student.school = request.user.school

            elif hasattr(request.user, "schooladmin"):
                student.school = request.user.schooladmin.school

            else:
                messages.error(
                    request,
                    "User is not linked to a school."
                )
                return redirect("student_list")

            # =====================================
            # PLAN LIMIT ENFORCEMENT (CEO plans)
            # =====================================
            from .plans import plan_limit_reached

            if plan_limit_reached(student.school, "students"):
                messages.error(
                    request,
                    "Student limit reached for this school's subscription "
                    "plan. Ask the CEO to upgrade the plan."
                )
                return redirect("student_list")

            # =====================================
            # OPTIONAL CLEANING
            # =====================================
            student.parent_name = student.parent_name or ""
            student.parent_phone = student.parent_phone or ""

            # =====================================
            # GENDER DEFAULT (SAFETY)
            # =====================================
            if not student.gender:
                student.gender = "Male"

            # =====================================
            # STUDENT ID — school format, or a hand-typed ID
            # =====================================
            manual_id = (request.POST.get("student_id") or "").strip()
            if allow_manual_id and manual_id:
                if (len(manual_id) > 30
                        or not sid.SAFE_ID_RE.match(manual_id)):
                    form.add_error(
                        None,
                        "The ID number may only use letters, digits, /, - and _ "
                        "(up to 30 characters).")
                    return render(request, "results/add_student.html",
                                  _form_context())
                if Student.objects.filter(
                        school=student.school,
                        student_id__iexact=manual_id).exists():
                    form.add_error(
                        None,
                        "That ID number is already used by another learner in "
                        "this school. Choose a different one.")
                    return render(request, "results/add_student.html",
                                  _form_context())
                student.student_id = manual_id
            else:
                try:
                    student.student_id = sid.generate_student_id(student.school)
                except sid.FormatError as exc:
                    messages.error(request, str(exc))
                    return render(request, "results/add_student.html",
                                  _form_context())

            # =====================================
            # BOARDING BED (boarders only)
            # =====================================
            bed = None
            if student.student_type in boarding_types and selected_bed:
                bed = (
                    vacant_beds.filter(pk=selected_bed).first()
                    if str(selected_bed).isdigit()
                    else None
                )
                if bed is None:
                    messages.error(
                        request,
                        "That bed is no longer vacant. Pick another bed, or leave "
                        "the bed blank and allocate it later in Accommodation.",
                    )
                    return render(request, "results/add_student.html",
                                  _form_context())

            # =====================================
            # SAVE
            # =====================================
            student.save()

            # ✅ Audit Log
            AuditLog.objects.create(
                user=request.user,
                school=student.school,
                action="Added student",
                action_type="create",
                action_details=f"Added Student: {student.name} ({student.student_class})",
                model_name="Student",
                object_id=str(student.id),
            )

            # The learner is visible in the Admissions Centre immediately as
            # an enrolled, continuing learner — one register, two views.
            try:
                from modules.admissions import bridge as admissions_bridge

                admissions_bridge.ensure_application_for_student(
                    student, actor=request.user)
            except Exception:
                pass

            # Boarding allocation, claimed atomically so two admissions can
            # never take the same bed.
            if bed is not None:
                with transaction.atomic():
                    claimed = Bed.objects.filter(
                        pk=bed.pk,
                        is_occupied=False,
                        is_under_maintenance=False,
                    ).update(is_occupied=True)
                    if claimed:
                        BedAllocation.objects.create(
                            school=student.school,
                            bed=bed,
                            student=student,
                            allocated_by=request.user,
                            is_active=True,
                        )
                if claimed:
                    AuditLog.objects.create(
                        user=request.user,
                        school=student.school,
                        action="Allocated bed",
                        action_type="create",
                        action_details=(
                            f"Allocated {student.name} to {bed} during admission"
                        ),
                        model_name="BedAllocation",
                        object_id=str(bed.pk),
                    )
                    messages.success(
                        request,
                        f"Bed allocated: {student.name} → {bed}",
                    )
                else:
                    messages.warning(
                        request,
                        f"{bed} was taken while saving — allocate a bed for "
                        f"{student.name} from Accommodation.",
                    )

            messages.success(
                request,
                f"Student {student.name} added successfully ✔"
            )

            return redirect("student_list")

        else:
            print(form.errors)
            messages.error(
                request,
                "Please correct the errors below."
            )

    return render(request, "results/add_student.html", _form_context())


@login_required
@require_perm("can_manage_students")
def student_id_format(request):
    """Admissions → ID number format: one school's admission-number pattern."""
    from . import student_ids as sid

    school = get_school(request.user) or getattr(request.user, "school", None)
    if school is None:
        messages.error(request, "Your account is not linked to a school.")
        return redirect("student_list")

    if request.method == "POST":
        wants_json = request.headers.get("x-requested-with") == "fetch"
        try:
            sid.save_format(school, request.POST.get("payload", ""), request.user)
        except sid.FormatError as exc:
            if wants_json:
                return JsonResponse({"ok": False, "error": str(exc)}, status=400)
            messages.error(request, str(exc))
        else:
            AuditLog.objects.create(
                user=request.user,
                school=school,
                action="Updated student ID format",
                action_type="settings",
                module="admissions",
                model_name="StudentIdFormat",
                object_id="",
                action_details="New admission numbers follow the saved pattern",
            )
            if wants_json:
                return JsonResponse(_id_format_payload(school))
            messages.success(
                request,
                "ID number format saved. New admissions at this school will "
                "use it; existing students keep their IDs.")
            return redirect("student_id_format")

    return render(
        request,
        "results/student_id_format.html",
        {
            "idf": _id_format_payload(school),
            "idf_preview": sid.preview_ids(school, 3),
            "idf_presets": sid.PRESETS,
            "idf_blocks": sid.BLOCK_TYPES,
            "idf_school": school,
        },
    )


def _id_format_payload(school, *, action="", schools=None,
                       can_choose_school=False):
    """JSON handed to the ID-format editor (server is the source of truth)."""
    from django.urls import reverse
    from . import student_ids as sid

    fmt = sid.get_or_create_format(school)
    config = sid.clean_config(fmt.config)
    return {
        "config": config,
        "preview": sid.preview_ids(school, 3, config=config, fmt=fmt),
        "school": {"id": school.pk, "name": school.name,
                   "code": school.code or ""},
        "schools": schools or [],
        "canChooseSchool": can_choose_school,
        "nextNumber": sid.next_sequence(fmt),
        "count": sid.student_count(school),
        "lastIssued": sid.last_issued(school),
        "level": sid.preview_level(school),
        "year": timezone.localdate().year,
        "maxLength": sid.MAX_LENGTH,
        "fieldMax": sid.FIELD_MAX,
        "saveUrl": reverse("settings") if action else reverse("student_id_format"),
        "switchUrl": (reverse("settings") + "?tab=idformat")
                     if can_choose_school else "",
        "action": action,
        "presets": sid.PRESETS,
        "blockTypes": sid.BLOCK_TYPES,
    }


@login_required
@require_perm("can_manage_students")
def edit_student(request, student_id):
    student = get_object_or_404(Student, pk=student_id,
                                school=get_school(request.user))
    # Read before form validation: a ModelForm applies its cleaned data to the
    # instance during is_valid().
    previous_enrolment_state = student.enrolment_state

    # 🔵 Capture OLD data BEFORE edit
    old_data = {
        "student_id": student.student_id,
        "name": student.name,
        "gender": student.gender,
        "class": str(student.student_class),
        "dob": str(student.date_of_birth),
        "parent_name": student.parent_name,
        "parent_phone": student.parent_phone,
    }

    form = StudentForm(
        request.POST or None, request.FILES or None, instance=student
    )

    if request.method == "POST":
        if form.is_valid():

            # Register status is owned by the admissions lifecycle service: it
            # stamps the change time/actor and writes the lifecycle audit
            # entry. Saving it through the form would change the register
            # silently, so the form's value is routed through the service.
            from django.db import transaction
            from modules.admissions import bridge as admissions_bridge
            from modules.admissions import services as admissions_services

            requested_state = (form.cleaned_data.get("enrolment_state")
                               or previous_enrolment_state)
            with transaction.atomic():
                updated_student = form.save(commit=False)
                updated_student.enrolment_state = previous_enrolment_state
                updated_student.save()
                if requested_state != previous_enrolment_state:
                    admissions_services.set_student_state(
                        updated_student, requested_state, actor=request.user)
                # Mirror name / class / parent changes onto the learner's
                # Admissions Centre record (creating it for an older learner).
                admissions_bridge.sync_application_from_student(
                    updated_student, actor=request.user)

            # 🔵 Capture NEW data AFTER edit
            new_data = {
                "student_id": updated_student.student_id,
                "name": updated_student.name,
                "gender": updated_student.gender,
                "class": str(updated_student.student_class),
                "dob": str(updated_student.date_of_birth),
                "parent_name": updated_student.parent_name,
                "parent_phone": updated_student.parent_phone,
            }

            # ✅ Audit Log
            AuditLog.objects.create(
                user=request.user,
                school=updated_student.school,
                action="Edited student",
                action_type="edit",
                action_details=f"Edited Student: {updated_student.name} ({updated_student.student_class})",
                model_name="Student",
                object_id=str(updated_student.id),
                before=old_data,
                after=new_data,
            )

            # The student-list page edits in an in-page modal via fetch:
            # answer JSON so the modal can update the row without navigating.
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({
                    "ok": True,
                    "student": {
                        "id": updated_student.id,
                        "name": updated_student.name,
                        "student_id": updated_student.student_id,
                        "gender": updated_student.gender or "",
                        "student_class_id": updated_student.student_class_id,
                        "class_name": str(updated_student.student_class)
                        if updated_student.student_class else "",
                        "stream_name": (str(updated_student.student_class.stream)
                                        if updated_student.student_class
                                        and updated_student.student_class.stream else ""),
                        "type_label": updated_student.student_type_label,
                        "student_type": updated_student.student_type or "",
                        "dob_iso": (updated_student.date_of_birth.isoformat()
                                    if updated_student.date_of_birth else ""),
                        "dob_display": (updated_student.date_of_birth.strftime("%b %d, %Y")
                                        if updated_student.date_of_birth else ""),
                        "parent_name": updated_student.parent_name,
                        "parent_phone": updated_student.parent_phone,
                        "prefect": bool(updated_student.prefect_of_class),
                        "enrolment_state": updated_student.enrolment_state,
                        "enrolment_state_label":
                            updated_student.get_enrolment_state_display(),
                        "enrolment_state_note": updated_student.enrolment_state_note,
                        "photo_url": updated_student.photo.url if updated_student.photo else "",
                    },
                })
            messages.success(request, "Student updated successfully ✔")
            return redirect("student_list")

        else:
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({"ok": False,
                                     "errors": form.errors}, status=400)
            messages.error(request, "Please correct the errors below.")

    return render(request, "results/edit_student.html", {
        "form": form,
        "student": student,
        # Set when this row was created by a group transfer: the campus can
        # then see the term the family already paid for at the old campus.
        "transfer_in": getattr(student, "transfer_in", None),
    })


@login_required
@require_perm("can_manage_students")
def delete_student(request, student_id):
    student = get_object_or_404(Student, pk=student_id,
                                school=get_school(request.user))
    if request.method == "POST":
        # ✅ Audit Log (before delete so we still have the data)
        AuditLog.objects.create(
            user=request.user,
            school=student.school,
            action="Deleted student",
            action_type="delete",
            action_details=f"Deleted Student: {student.name} ({student.student_class})",
            model_name="Student",
            object_id=str(student.id),
        )
        name = student.name
        student.delete()
        # The student-list page deletes via fetch(): answer JSON so the row
        # removal happens in place (no redirect). Other callers keep the
        # legacy redirect behaviour.
        if request.headers.get("X-Requested-With") == "XMLHttpRequest" \
                or request.content_type == "application/json":
            return JsonResponse({"ok": True, "name": name})
        return redirect("student_list")
    return render(request, "results/delete_student.html", {"student": student})

# ---------------- TEACHERS CRUD ----------------

from django.db.models import Prefetch

@login_required
@require_perm("can_manage_teachers")
def teacher_list(request):

    if not is_school_admin(request.user):
        return redirect("website:home")

    school = request.user.school

    teachers = Teacher.objects.filter(
        school=school
    ).prefetch_related("classes__stream", "subjects")

    return render(request, "results/teacher_list.html", {
        "teachers": teachers
    })

@login_required
def edit_teacher(request, id):

    user = request.user

    # SAFE SCHOOL FETCH
    school = None

    if hasattr(user, "school") and user.school:
        school = user.school

    elif hasattr(user, "schooladmin") and user.schooladmin:
        school = user.schooladmin.school

    else:
        return redirect("website:home")  # or show error page

    teacher = get_object_or_404(Teacher, pk=id, school=school)

    form = TeacherForm(request.POST or None, request.FILES or None, instance=teacher)

    classes = SchoolClass.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school)

    if request.method == "POST":
        if form.is_valid():
            teacher = form.save()

            class_id = (request.POST.get("class") or "").strip()

            teacher_class = None
            if class_id.isdigit():
                teacher_class = SchoolClass.objects.filter(
                    id=class_id,
                    school=school
                ).first()

            # The class relation lives on SchoolClass.teacher, so persist it
            # there (Teacher has no assigned_class column) and clear any
            # previous class this teacher led so switching works.
            SchoolClass.objects.filter(teacher=teacher).exclude(
                pk=teacher_class.pk if teacher_class else None
            ).update(teacher=None)
            if teacher_class is not None:
                SchoolClass.objects.filter(pk=teacher_class.pk).update(
                    teacher=teacher
                )
            teacher.save()

            return redirect("teacher_list")

    return render(request, "results/edit_teacher.html", {
        "form": form,
        "teacher": teacher,
        "classes": classes,
        "subjects": subjects
    })
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm
from django.contrib import messages
from django.core.mail import send_mail
from django.template.loader import render_to_string
from xhtml2pdf import pisa
from io import BytesIO
import openpyxl
from .models import (
    Student,
    Attendance,
    SchoolClass,
    Teacher,
    Exam,
    Result,
    Subject,
    School,
    Fee,
    AuditLog,
    Election,
    ElectionClassRepresentative,
    Candidate,
    Vote,
    SchoolSubscription,
    SchoolFeatureAccess,
    FeeStructure,
    FeeItem,
    Invoice,
    SchoolAdmin)
from collections import Counter
import io
from .forms import ElectionForm
import datetime
from .forms import StudentForm, TeacherForm, ExamForm, ResultForm,UserForm, SchoolFeatureAccessForm
import datetime, json,calendar
from .utils import get_school
from django.db.models import Avg, Sum, Count, F
import json
from django.template.loader import get_template
from .forms import CandidateForm
from django.utils import timezone
from django.db.models import Sum, F, ExpressionWrapper, FloatField
from .forms import FeeForm
from .forms import MessageForm
from .models import Message
from .models import TeacherAttendance
from reportlab.pdfgen import canvas
from datetime import date, datetime, timedelta
from django.utils import timezone
from .models import Message, Notification
from .models import LearningMaterial
from .forms import LearningMaterialForm
from datetime import date
from .decorators import subscription_required, control_tower_required
from results.utils.reports import generate_school_report
from .models import Revenue
from django.db.models import Sum
from .models import ActiveSession
from django.contrib.auth import get_user_model
from .models import SchoolControl
from .forms import SchoolForm
from .models import SystemEvent
from collections import defaultdict
from django.db.models.functions import TruncMonth
from django.db.models import Q
from .forms import CustomUserCreationForm
from .forms import EditProfileForm
from django.http import HttpResponse
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
import datetime as dt
from .models import SchoolEvent
from .utils.utils import get_event_color
from django.http import JsonResponse
from reportlab.lib.pagesizes import A4,landscape
from .models import ResultApproval
from .forms import SchoolClassForm
from django.views.decorators.csrf import csrf_exempt
from .models import TimeSlot, Timetable, TimetableBreak, SchoolClass, Stream, Subject, Teacher
from .utils.permissions import has_access
from .models import StoreItem, StorePurchase, StoreConsumption, StoreAdjustment, format_quantity
from .store_services import (
    StockError, record_adjustment, record_consumption, stock_issues, stock_totals,
)
from .models import DisciplineRecord
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.models import User

from .models import SchoolSubscription



def get_school(user):

    if not user or not user.is_authenticated:
        return None

    # superadmin sees everything
    if user.is_superuser:
        return None

    # ----------------------------
    # 1. SCHOOL ADMIN
    # ----------------------------
    try:
        if getattr(user, "schooladmin", None):
            return user.schooladmin.school
    except Exception:
        pass

    # ----------------------------
    # 2. TEACHER
    # ----------------------------
    try:
        if getattr(user, "teacher", None):
            return user.teacher.school
    except Exception:
        pass

    # ----------------------------
    # 3. STUDENT
    # ----------------------------
    try:
        if getattr(user, "student", None):
            return user.student.school
    except Exception:
        pass

    # ----------------------------
    # 4. DIRECT USER SCHOOL (Cynthia case fix)
    # ----------------------------
    school = getattr(user, "school", None)
    if school:
        return school

    return None

def school_terms(school):
    """Terms selectable for a school: its own terms plus global ones.

    Most schools have no school-specific terms, and legacy data uses
    global terms (school=NULL). Filtering strictly by school would make
    the exam form unsaveable for those schools, so fall back to global.
    """
    qs = Term.objects.filter(school=school)
    if qs.exists():
        return qs
    return Term.objects.filter(school__isnull=True)


def report_card_term_options(school):
    """Every term a report card filter may use: school terms + global terms.

    A school can have a mix of its own terms and legacy global terms, and
    some schools only have global terms. Show both, with the school's own
    term winning when two share a name, so the Term dropdown is never empty.
    """
    if school is None:
        qs = Term.objects.filter(school__isnull=True)
    else:
        qs = Term.objects.filter(Q(school=school) | Q(school__isnull=True))
    seen, out = set(), []
    for term in qs.order_by("name", "-school_id"):
        key = (term.name or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(term)
    return out


def report_card_year_options(school, exams, terms):
    """Years for the Year of Examination filter from exams and term years."""
    years = {e.year for e in exams if getattr(e, "year", None)}
    for term in terms or []:
        academic_year = getattr(term, "academic_year", None)
        name = str(getattr(academic_year, "name", "") or "").strip()
        if name[:4].isdigit():
            years.add(int(name[:4]))
    return sorted(years, reverse=True)

# ---------------- TEACHERS CRUD ----------------

from django.db.models import Prefetch

@login_required
@require_perm("can_manage_teachers")
def teacher_list(request):

    if not is_school_admin(request.user):
        return redirect("website:home")

    school = request.user.school

    teachers = Teacher.objects.filter(
        school=school
    ).prefetch_related("classes__stream", "subjects")

    return render(request, "results/teacher_list.html", {
        "teachers": teachers
    })

@login_required
def _staff_org_from_post(request, school):
    """Resolve the tenant-safe department and additive roles posted by the
    staff/teacher forms. Unknown or cross-school values are discarded."""
    department = None
    department_id = (request.POST.get("department_id") or "").strip()
    if department_id:
        department = StaffDepartment.objects.filter(
            pk=department_id, school=school, is_active=True
        ).first()
    allowed = {value for value, _label in StaffRecord.ROLE_CHOICES}
    roles = []
    for value in request.POST.getlist("additional_roles"):
        if value in allowed and value not in roles:
            roles.append(value)
    return department, roles


def _apply_teacher_org(teacher, department, roles):
    """Keep the teacher's linked StaffRecord as the single source of truth
    for department and additional roles."""
    if not teacher.school_id:
        return
    staff, _created = StaffRecord.objects.get_or_create(
        school_id=teacher.school_id,
        teacher=teacher,
        defaults={
            "name": teacher.full_name or f"Teacher {teacher.pk}",
            "role": "Teacher",
            "email": teacher.email,
            "user": teacher.user,
        },
    )
    staff.department = department
    staff.additional_roles = roles
    staff.save(update_fields=["department", "additional_roles", "updated_at"])


def add_teacher(request, school_id=None):

    # Resolve the tenant before binding the form so department choices are
    # scoped to this school (and never leak another tenant's departments).
    initial_school = getattr(request.user, "school", None)
    if initial_school is None:
        sa = SchoolAdmin.objects.filter(user=request.user).first()
        if sa:
            initial_school = sa.school
    if initial_school is None and (
            str(getattr(request.user, "role", "")).lower() == "ceo"
            or request.user.is_superuser):
        initial_school = School.objects.filter(
            id=(request.POST.get("school") or school_id or 0)
        ).first()

    form = TeacherForm(
        request.POST or None, request.FILES or None, include_task=True,
        school=initial_school,
    )

    if request.method == "POST" and form.is_valid():
        from django.db import transaction
        from django.contrib.auth import get_user_model
        from django.utils.crypto import get_random_string

        try:
            with transaction.atomic():
                teacher = form.save(commit=False)

                # ---- school resolution (tenant isolation) ----
                school = getattr(request.user, "school", None)
                if school is None:
                    sa = SchoolAdmin.objects.filter(user=request.user).first()
                    if sa:
                        school = sa.school
                if school is None and (
                        str(getattr(request.user, "role", "")).lower() == "ceo"
                        or request.user.is_superuser):
                    # Control Tower admins pick the school explicitly
                    # (the school selector is hidden for school admins).
                    school = School.objects.filter(
                        id=(request.POST.get("school") or school_id or 0)
                    ).first()
                if not school:
                    form.add_error(None, "School not found for this user. Contact support.")
                    raise ValueError("no-school")

                # ---- visible duplicate-email validation ----
                if teacher.email and Teacher.objects.filter(
                        email__iexact=teacher.email).exists():
                    form.add_error(
                        "email",
                        "A teacher with this email already exists in the system.")
                    raise ValueError("dup-email")

                # ---- login username: explicit field or derived from email ----
                UserM = get_user_model()
                raw_password = form.cleaned_data.get("password") or get_random_string(10)
                base_u = (
                    form.cleaned_data.get("username").strip()
                    or (teacher.email or teacher.full_name or "teacher").split("@")[0].split()[0][:140]
                    or "teacher"
                )
                base_u = base_u.replace(" ", "_")[:140] or "teacher"
                username, i = base_u, 2
                while UserM.objects.filter(username__iexact=username).exclude(
                        email=(teacher.email or "")).exists():
                    username = f"{base_u}{i}"
                    i += 1

                try:
                    user = UserM.objects.create_user(
                        username=username,
                        email=teacher.email or "",
                        password=raw_password,
                        role="teacher",
                        school=school,
                        first_name=(teacher.full_name or "").split()[0][:150] if teacher.full_name else "",
                        last_name=" ".join((teacher.full_name or "").split()[1:])[:150],
                        must_change_password=True,
                    )
                except Exception:
                    user = None  # email collision or similar — teacher record still saves

                teacher.school = school
                teacher.user = user
                teacher.save()
                form.save_m2m()

                _apply_teacher_org(
                    teacher,
                    form.cleaned_data.get("department"),
                    form.cleaned_data.get("additional_roles") or [],
                )

                if user:
                    from .portal import provision_teacher_account
                    provision_teacher_account(teacher, username, raw_password)

                # Apply the selected task to both permission rows created by
                # the Teacher/Staff signals. Presets are additive and never
                # remove manually granted access.
                from .task_presets import apply_task_to_teacher
                apply_task_to_teacher(teacher, form.cleaned_data.get("task"))

            messages.success(
                request,
                f"Teacher '{teacher.full_name}' saved. Login — username: {username}"
                + (" (password as entered)" if form.cleaned_data.get("password")
                   else f", temporary password: {raw_password}"),
            )
        except ValueError as e:
            if str(e) not in ("no-school", "dup-email"):
                form.add_error(None, f"Could not save teacher: {e}")
        except Exception as e:
            from django.db import IntegrityError
            if isinstance(e, IntegrityError):
                form.add_error(
                    None,
                    "A teacher with these details already exists — check the email address.")
            else:
                form.add_error(None, f"Could not save teacher: {e}")

        if not form.errors:
            return redirect("/teachers-and-staff/?tab=teachers")

    elif request.method == "POST":
        messages.error(request, "Please fix the highlighted errors below.")

    is_ceo = (str(getattr(request.user, "role", "")).lower() == "ceo"
              or request.user.is_superuser)
    if is_ceo and school_id and not request.POST:
        form.fields["school"].initial = school_id
    return render(request, "results/add_teacher.html", {
        "form": form,
        "is_ceo": is_ceo,
    })

@login_required
def edit_teacher(request, id):

    user = request.user

    # SAFE SCHOOL FETCH
    school = None

    if hasattr(user, "school") and user.school:
        school = user.school

    elif hasattr(user, "schooladmin") and user.schooladmin:
        school = user.schooladmin.school

    elif (str(getattr(user, "role", "")).lower() == "ceo"
          or user.is_superuser):
        # CEO / Control Tower accounts have no tenant school of their own;
        # edit within the teacher's current school instead of erroring.
        teacher = get_object_or_404(Teacher, pk=id)
        school = teacher.school
        form = TeacherForm(
            request.POST or None, request.FILES or None, instance=teacher,
            include_task=True, school=school,
        )
        classes = SchoolClass.objects.filter(school=school)
        subjects = Subject.objects.filter(school=school)
        return _save_teacher_edits(request, teacher, school, form, classes, subjects)

    else:
        return redirect("/teachers-and-staff/?tab=teachers")

    teacher = get_object_or_404(Teacher, pk=id, school=school)

    # Capture the tenant school BEFORE binding the form: form.is_valid() runs
    # _post_clean(), which assigns cleaned_data['school'] (None when the POST
    # carries no school field, as with school admins) onto the same instance
    # in place. Capturing afterwards would read that nulled value and the
    # save below would wipe the teacher's school.
    keep_school_id = teacher.school_id

    form = TeacherForm(
        request.POST or None, request.FILES or None, instance=teacher,
        include_task=True, school=school,
    )

    classes = SchoolClass.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school)

    if request.method == "POST":
        return _save_teacher_edits(request, teacher, school, form, classes, subjects)

    return render(request, "results/edit_teacher.html", {
        "form": form,
        "teacher": teacher,
        "classes": classes,
        "subjects": subjects,
        "module_task_options": task_options(),
    })


def _save_teacher_edits(request, teacher, school, form, classes, subjects):
    """Shared POST/render body for edit_teacher (tenant admins and CEO)."""
    if request.method == "POST":
        if form.is_valid():
            # Keep the tenant school: TeacherForm posts no school value for
            # school admins, and a bound ModelForm would blank it on save.
            teacher = form.save(commit=False)
            teacher.school_id = school.pk
            teacher.save()
            form.save_m2m()

            _apply_teacher_org(
                teacher,
                form.cleaned_data.get("department"),
                form.cleaned_data.get("additional_roles") or [],
            )

            # Apply the Additional task preset to both the teacher and staff
            # permission rows. Existing grants are preserved.
            from .task_presets import apply_task_to_teacher
            apply_task_to_teacher(teacher, form.cleaned_data.get("task"))

            class_id = (request.POST.get("class") or "").strip()

            teacher_class = None
            if class_id.isdigit():
                teacher_class = SchoolClass.objects.filter(
                    id=class_id,
                    school=school
                ).first()

            # The class relation lives on SchoolClass.teacher, so persist it
            # there (Teacher has no assigned_class column) and clear any
            # previous class this teacher led so switching works.
            SchoolClass.objects.filter(teacher=teacher).exclude(
                pk=teacher_class.pk if teacher_class else None
            ).update(teacher=None)
            if teacher_class is not None:
                SchoolClass.objects.filter(pk=teacher_class.pk).update(
                    teacher=teacher
                )
            teacher.save()

            # ✅ Audit Log
            AuditLog.objects.create(
                user=request.user,
                school=school,
                action="Edited teacher",
                action_type="edit",
                action_details=f"Edited Teacher: {teacher.full_name}",
                model_name="Teacher",
                object_id=str(teacher.id),
            )

            return redirect("/teachers-and-staff/?tab=teachers")

    return render(request, "results/edit_teacher.html", {
        "form": form,
        "teacher": teacher,
        "classes": classes,
        "subjects": subjects,
        "module_task_options": task_options(),
    })


@login_required
def delete_teacher(request, teacher_id):
    user = request.user
    school = getattr(user, "school", None)
    if school is None and hasattr(user, "schooladmin") and user.schooladmin:
        school = user.schooladmin.school

    if str(getattr(user, "role", "")).lower() == "ceo" or user.is_superuser:
        teacher = get_object_or_404(Teacher, pk=teacher_id)
    else:
        teacher = get_object_or_404(Teacher, pk=teacher_id, school=school)
    if request.method == "POST":
        # ✅ Audit Log (before delete so we still have the data)
        AuditLog.objects.create(
            user=request.user,
            school=teacher.school,
            action="Deleted teacher",
            action_type="delete",
            action_details=f"Deleted Teacher: {teacher.full_name}",
            model_name="Teacher",
            object_id=str(teacher.id),
        )
        teacher.delete()
        return redirect("/teachers-and-staff/?tab=teachers")
    return render(request, "results/delete_teacher.html", {"teacher": teacher})

# ---------------- EXAMS LIST ----------------
@login_required
@require_perm("can_manage_exams")
def exam_list(request):

    user = request.user
    school = get_school(user)

    # Base queryset
    exams = Exam.objects.select_related("school")

    # =========================
    # SUPERUSER (ALL SCHOOLS)
    # =========================
    if user.is_superuser:
        exams = exams.all().order_by("school__name", "-year", "name")

    # =========================
    # SCHOOL USERS (ADMIN / TEACHER / STUDENT)
    # =========================
    else:
        if school:
            exams = exams.filter(school=school)
        else:
            exams = Exam.objects.none()

        exams = exams.order_by("-year", "name")

    active_count = exams.filter(is_active=True).count()

    return render(request, "results/exam_list.html", {
        "exams": exams,
        "school": school,
        "active_count": active_count,
    })

from django.db import IntegrityError

@login_required
def add_exam(request):

    school = get_school(request.user)

    if request.method == "POST":
        form = ExamForm(request.POST)

        # Show this school's terms (plus global terms when it has none)
        form.fields["term"].queryset = school_terms(school)

        if form.is_valid():
            exam = form.save(commit=False)
            exam.school = school

            try:
                exam.save()

                # ✅ Audit Log
                AuditLog.objects.create(
                    user=request.user,
                    school=school,
                    action="Added exam",
                    action_type="create",
                    action_details=f"Added Exam: {exam.name} ({exam.year})",
                    model_name="Exam",
                    object_id=str(exam.id),
                )

                return redirect("exam_list")

            except IntegrityError:
                form.add_error(
                    None,
                    "⚠️ This exam already exists for this year and school."
                )

    else:
        form = ExamForm()

        # Show this school's terms (plus global terms when it has none)
        form.fields["term"].queryset = school_terms(school)

    return render(request, "results/add_exam.html", {
        "form": form
    })

@login_required
def edit_exam(request, exam_id):

    school = get_school(request.user)

    exam = get_object_or_404(
        Exam,
        pk=exam_id,
        school=school
    )

    if request.method == "POST":
        form = ExamForm(request.POST, instance=exam)

        # Show this school's terms (plus global terms when it has none)
        form.fields["term"].queryset = school_terms(school)

        if form.is_valid():
            updated_exam = form.save(commit=False)

            updated_exam.school = school

            updated_exam.save()

            # ✅ Audit Log
            AuditLog.objects.create(
                user=request.user,
                school=school,
                action="Edited exam",
                action_type="edit",
                action_details=f"Edited Exam: {updated_exam.name} ({updated_exam.year})",
                model_name="Exam",
                object_id=str(updated_exam.id),
            )

            return redirect("exam_list")

    else:
        form = ExamForm(instance=exam)

        # Show this school's terms (plus global terms when it has none)
        form.fields["term"].queryset = school_terms(school)

    return render(request, "results/edit_exam.html", {
        "form": form,
        "exam": exam
    })

@login_required
def delete_exam(request, exam_id):

    school = get_school(request.user)

    exam = get_object_or_404(Exam, pk=exam_id, school=school)

    if request.method == "POST":
        # ✅ Audit Log (before delete so we still have the data)
        AuditLog.objects.create(
            user=request.user,
            school=school,
            action="Deleted exam",
            action_type="delete",
            action_details=f"Deleted Exam: {exam.name} ({exam.year})",
            model_name="Exam",
            object_id=str(exam.id),
        )
        exam.delete()
        return redirect("exam_list")

    return render(request, "results/delete_exam.html", {
        "exam": exam
    })


@login_required
def toggle_exam_active(request, exam_id):
    """Toggle the is_active status of an exam via POST (AJAX-friendly). Admin only."""
    user = request.user

    # Only school admins (and a group head office acting on a campus) may
    # toggle exam status. Superusers manage schools through the Django admin,
    # not this view.
    if not is_school_admin(user):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("Only school admins can activate or deactivate exams.")

    school = get_school(user)
    exam = get_object_or_404(Exam, pk=exam_id, school=school)

    if request.method == "POST":
        exam.is_active = not exam.is_active
        exam.save(update_fields=["is_active"])

        AuditLog.objects.create(
            user=request.user,
            school=school,
            action=f"{'Activated' if exam.is_active else 'Deactivated'} exam",
            action_type="edit",
            action_details=f"{'Activated' if exam.is_active else 'Deactivated'} Exam: {exam.name} ({exam.year})",
            model_name="Exam",
            object_id=str(exam.id),
        )

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"is_active": exam.is_active})

        status_word = "activated" if exam.is_active else "deactivated"
        messages.success(request, f"Exam '{exam.name}' {status_word} successfully.")

    return redirect("exam_list")

@login_required
@login_required
@require_perm("can_view_results")
def result_list(request):

    teacher = Teacher.objects.filter(
        email=request.user.email
    ).first()

    if teacher:
        school = teacher.school
    else:
        school = getattr(
            request.user,
            "school",
            None
        )

    if not school:
        return render(
            request,
            "results/result_list.html",
            {
                "rows": [],
                "subjects": [],
                "terms": [],
                "students": [],
                "error": "No school assigned to this user"
            }
        )

    # =====================================
    # FILTERS
    # =====================================

    selected_term = request.GET.get("term")
    selected_student = request.GET.get("student")

    students = Student.objects.filter(
        school=school
    ).select_related(
        "student_class"
    ).order_by("name")

    if selected_student:
        students = students.filter(
            id=selected_student
        )

    subjects = Subject.objects.filter(
        school=school
    ).order_by("name")

    # Deduplicated terms: one row per term name (school-aware)
    term_qs = Term.objects.filter(school=school)
    if not term_qs.exists():
        term_qs = Term.objects.all()
    terms = []
    _seen_terms = {}
    for _t in term_qs.order_by("name"):
        if _t.name not in _seen_terms:
            _seen_terms[_t.name] = _t
            terms.append(_t)

    rows = []

    # School's active grading system drives grade display + colors here.
    gsys_list = grading.get_active_system(school)
    rule_colors = {
        r.grade_code: r.color
        for r in (
            gsys_list.rules.all() if gsys_list else []
        )
    }

    for student in students:

        row = {
            "student": student,
            "subjects": [],
            "result_id": None,
            "term": "-",
        }

        for subject in subjects:

            result_query = Result.objects.filter(
                school=school,
                student=student,
                subject=subject
            ).select_related(
                "exam",
                "exam__term"
            )

            # ==========================
            # TERM FILTER
            # ==========================

            if selected_term:
                result_query = result_query.filter(
                    exam__term_id=selected_term
                )

            result = result_query.order_by("-id").first()

            if result:

                # ==========================
                # GET TERM FROM EXAM
                # ==========================

                if (
                    row["term"] == "-"
                    and result.exam
                    and result.exam.term
                ):
                    row["term"] = result.exam.term.name

                row["subjects"].append({
                    "mark": result.marks,
                    "grade": grading.calculate_grade(
                        result.marks,
                        grading_system=gsys_list,
                    )["grade_code"],
                    "color": rule_colors.get(
                        grading.calculate_grade(
                            result.marks,
                            grading_system=gsys_list,
                        )["grade_code"],
                        "",
                    ),
                    "status": (
                        "S"
                        if result.is_submitted
                        else "D"
                    ),
                    "result_id": result.id,
                })

                if row["result_id"] is None:
                    row["result_id"] = result.id

            else:

                row["subjects"].append({
                    "mark": "-",
                    "grade": "-",
                    "status": "-",
                    "result_id": None,
                })

        rows.append(row)

    return render(
        request,
        "results/result_list.html",
        {
            "rows": rows,
            "subjects": subjects,
            "terms": terms,
            "students": Student.objects.filter(
                school=school
            ).order_by("name"),
            "selected_term": selected_term,
            "selected_student": selected_student,
        }
    )





@login_required
def add_result(request):

    # =====================================
    # GET TEACHER
    # =====================================
    teacher = None

    if getattr(request.user, "role", None) == "teacher":
        teacher = Teacher.objects.filter(
            email=request.user.email
        ).first()

    # =====================================
    # FORM
    # =====================================
    form = ResultForm(
        request.POST or None,
        teacher=teacher
    )

    # =====================================
    # SAVE
    # =====================================
    if request.method == "POST" and form.is_valid():

        selected_term = form.cleaned_data["term"]

        result = form.save(commit=False)

        # =====================================
        # TERM VALIDATION
        # =====================================
        if result.exam:

            if result.exam.term != selected_term:

                messages.error(
                    request,
                    "Selected Exam does not belong to the selected Term."
                )

                return render(
                    request,
                    "results/add_result.html",
                    {
                        "form": form,
                        "teacher": teacher,
                    }
                )

        # =====================================
        # MAX SCORE VALIDATION
        # =====================================
        if result.exam and result.marks is not None:
            try:
                mark_val = float(result.marks)
            except (ValueError, TypeError):
                mark_val = None

            if mark_val is not None and mark_val > result.exam.max_score:
                messages.error(
                    request,
                    f"Mark {mark_val} exceeds the maximum allowed score "
                    f"({result.exam.max_score}) for this exam. Please correct it."
                )
                return render(
                    request,
                    "results/add_result.html",
                    {
                        "form": form,
                        "teacher": teacher,
                    }
                )

        # =====================================
        # SCHOOL
        # =====================================
        if teacher and teacher.school:

            result.school = teacher.school

        elif hasattr(request.user, "school"):

            result.school = request.user.school

        # =====================================
        # SUBMITTED BY
        # =====================================
        result.submitted_by = request.user

        # =====================================
        # GRADING SNAPSHOT
        # =====================================
        # Remember which grading system was active for this entry so the
        # report card stays historically consistent.
        if not result.grading_system_id:
            result.grading_system = grading.get_active_system(result.school)

        # =====================================
        # SAVE RESULT
        # =====================================
        result.save()

        # ✅ Audit Log
        AuditLog.objects.create(
            user=request.user,
            school=result.school,
            action="Added result",
            action_type="create",
            action_details=f"Added Result: {result.student} - {result.subject} ({result.marks} marks)",
            model_name="Result",
            object_id=str(result.id),
        )

        messages.success(
            request,
            "✅ Result added successfully."
        )

        return redirect("result_list")

    # =====================================
    # RENDER PAGE
    # =====================================
    return render(
        request,
        "results/add_result.html",
        {
            "form": form,
            "teacher": teacher,
        }
    )

@login_required
def edit_result(request, result_id):

    result = get_object_or_404(
        Result,
        pk=result_id
    )

    requester_school = get_school(request.user)
    if requester_school is not None and result.school_id != requester_school.pk:
        messages.error(request, "That result belongs to another school.")
        return redirect("dashboard")

    school = result.school

    students = Student.objects.filter(
        school=school
    )

    classes = SchoolClass.objects.filter(
        school=school
    )

    subjects = Subject.objects.filter(
        school=school
    )

    exams = Exam.objects.filter(
        school=school
    )

    terms = Term.objects.filter(
        school=school
    )

    if request.method == "POST":

        # STUDENT
        result.student_id = request.POST.get("student")

        # SUBJECT
        result.subject_id = request.POST.get("subject")

        # EXAM
        result.exam_id = request.POST.get("exam")

        # MARKS
        result.marks = request.POST.get("marks")

        # =====================================
        # MAX SCORE VALIDATION
        # =====================================
        exam_id_post = request.POST.get("exam")
        try:
            exam_for_check = Exam.objects.get(pk=exam_id_post)
            mark_val_check = float(result.marks) if result.marks not in (None, "") else None
            if mark_val_check is not None and mark_val_check > exam_for_check.max_score:
                messages.error(
                    request,
                    f"Mark {mark_val_check} exceeds the maximum allowed score "
                    f"({exam_for_check.max_score}) for this exam. Please correct it."
                )
                return render(request, "results/edit_result.html", {
                    "result": result,
                    "students": students,
                    "classes": classes,
                    "subjects": subjects,
                    "exams": exams,
                    "terms": terms,
                })
        except (Exam.DoesNotExist, ValueError, TypeError):
            pass

        # STATUS
        result.is_submitted = (
            request.POST.get("is_submitted") == "on"
        )

        # UPDATE STUDENT DETAILS

        student = result.student

        student.gender = request.POST.get(
            "gender"
        )

        student.student_class_id = request.POST.get(
            "student_class"
        )

        student.save()

        result.submitted_by = request.user

        result.save()

        # ✅ Audit Log
        AuditLog.objects.create(
            user=request.user,
            school=result.school,
            action="Edited result",
            action_type="edit",
            action_details=f"Edited Result: {result.student} - {result.subject} ({result.marks} marks)",
            model_name="Result",
            object_id=str(result.id),
        )

        messages.success(
            request,
            "✅ Result updated successfully."
        )

        return redirect("result_list")

    # Rich edit experience: school grading scale + recent audit activity.
    gsys = grading.get_active_system(school)
    legend_items = grading.grading_legend(grading_system=gsys)
    import json as _json
    recent_audits = AuditLog.objects.filter(
        model_name="Result", object_id=str(result.id)
    ).order_by("-timestamp")[:5]

    return render(
        request,
        "results/edit_result.html",
        {
            "result": result,
            "students": students,
            "classes": classes,
            "subjects": subjects,
            "exams": exams,
            "terms": terms,
            "grading_legend_items": legend_items,
            "grading_legend_json": _json.dumps(legend_items, default=str),
            "recent_audits": recent_audits,
        }
    )

@login_required
def delete_result(request, result_id):
    result = get_object_or_404(Result, pk=result_id)
    requester_school = get_school(request.user)
    if requester_school is not None and result.school_id != requester_school.pk:
        messages.error(request, "That result belongs to another school.")
        return redirect("dashboard")
    if request.method == "POST":
        # ✅ Audit Log (before delete so we still have the data)
        AuditLog.objects.create(
            user=request.user,
            school=result.school,
            action="Deleted result",
            action_type="delete",
            action_details=f"Deleted Result: {result.student} - {result.subject} ({result.marks} marks)",
            model_name="Result",
            object_id=str(result.id),
        )
        result.delete()
        return redirect("result_list")
    return render(request, "results/delete_result.html", {"result": result})

def _calculate_exam_trends(student):
    """Helper function to calculate exam trend data."""
    exam_labels, exam_points = [], []
    if student:
        gsys = grading.get_active_system(student.school)
        exams = Exam.objects.filter(result__student=student).order_by("year").distinct()
        for ex in exams:
            results = Result.objects.filter(student=student, exam=ex)
            total_points = sum(
                grading.calculate_grade(r.marks, grading_system=gsys)["points"]
                for r in results
            )
            exam_labels.append(ex.name)
            exam_points.append(total_points)
    return exam_labels, exam_points

def _calculate_comparison_data(current_results, previous_results):
    """Helper function to calculate current vs previous exam data."""
    subject_labels = [r.subject.name for r in current_results]
    current_marks = [r.marks for r in current_results]
    previous_marks = [
        next((pr.marks for pr in previous_results if pr.subject == r.subject), 0)
        for r in current_results
    ]
    return subject_labels, current_marks, previous_marks


@login_required
def student_report(request):
    """Student Academic Report card (individual, one-page A4).

    All data comes from ``results.report_cards.build_report_card_context`` —
    the exact same builder the bulk printing workflow uses, so there is one
    authoritative calculation path.
    """
    class_id = request.GET.get("class_id")
    student_id = request.GET.get("student_id")
    exam_id = request.GET.get("exam_id")
    term_id = (request.GET.get("term_id") or "").strip()
    year = (request.GET.get("year") or "").strip()

    school = get_school(request.user)

    # ---- school-scoped option lists -----------------------------------------
    classes = SchoolClass.objects.filter(school=school) if school else SchoolClass.objects.none()
    students = Student.objects.filter(school=school) if school else Student.objects.none()
    if class_id:
        if str(class_id).isdigit():
            students = students.filter(student_class_id=int(class_id))
    all_exams = list(
        Exam.objects.filter(school=school).select_related("term").order_by("-year", "name")
        if school else Exam.objects.none()
    )
    term_options = report_card_term_options(school) if school else []
    year_options = report_card_year_options(school, all_exams, term_options)
    exams = all_exams
    if term_id.isdigit():
        exams = [e for e in exams if e.term_id == int(term_id)]
    if year.isdigit():
        exams = [e for e in exams if str(e.year) == year]
    if exam_id and not any(str(e.id) == str(exam_id) for e in exams):
        exam_id = None
    subjects = Subject.objects.filter(school=school) if school else Subject.objects.none()

    student = None
    exam = None
    if student_id:
        student = (get_object_or_404(Student, pk=student_id, school=school)
                   if school else get_object_or_404(Student, pk=student_id))
    if exam_id:
        exam = (get_object_or_404(Exam, pk=exam_id, school=school)
                if school else get_object_or_404(Exam, pk=exam_id))
    # Cross-tenant guard: a school user may only read reports for their own
    # students/exams even when ids are guessed. Control Tower (school=None)
    # keeps its all-school access.
    if school is not None and student is not None and student.school_id != school.pk:
        student = None
    if school is not None and exam is not None and exam.school_id != school.pk:
        exam = None

    context = build_report_card_context(student, exam, school, request=request)
    context.update({
        "classes": classes,
        "students": students,
        "exams": exams,
        "subjects": subjects,
        "term_options": term_options,
        "year_options": year_options,
        "term_id": term_id,
        "year": year,
        "class_id": class_id,
        "student_id": student_id,
        "exam_id": exam_id,
    })
    return render(request, "results/student_report.html", context)


# ══════════════════════════════════════════════════════════════════════════
# BULK REPORT CARD PRINTING
#
# These views only SELECT students and wrap the shared report-card body in an
# A4 page frame. Calculations and marking up both come from
# `build_report_card_context` / `report_card_body.html`, so the individual and
# the bulk report are always identical — there is no second calculation path
# and no second design.
# ══════════════════════════════════════════════════════════════════════════

from django.http import JsonResponse
from django.utils.text import slugify
from .models import Stream
from .report_cards import ReportCardCache
from .report_exports import _link_callback as _pdf_link_callback

# Sanity cap so a stray request can never try to render a whole school.
BULK_MAX_STUDENTS = 500


def _slug_part(value):
    return slugify(str(value)).replace("-", "_").title()


def _bulk_filename_base(request, school, exam):
    """Grade_9_East_Term_1_2026_Report_Cards (stream only when selected)."""
    parts = []
    class_name = (request.GET.get("class_name") or "").strip()
    stream_id = (request.GET.get("stream_id") or "").strip()
    if class_name:
        parts.append(_slug_part(class_name))
    if stream_id:
        stream = Stream.objects.filter(pk=stream_id, school=school).first() if school else None
        if stream:
            parts.append(_slug_part(stream.name))
    if exam and exam.term:
        parts.append(_slug_part(exam.term.name))
    if exam:
        parts.append(str(exam.year))
    parts.append("Report_Cards")
    return "_".join(p for p in parts if p)


def _bulk_scope(request):
    """Resolve (school, exam, students, error) for the bulk filters.

    Every id supplied by the client is validated against the caller's school,
    so School A can never reach School B's classes, streams, exams or students
    by tampering with the request.
    """
    school = get_school(request.user)
    if school is None:
        return None, None, Student.objects.none(), "No school is linked to your account."

    qs = Student.objects.filter(school=school).select_related(
        "student_class", "student_class__stream", "student_class__teacher"
    )

    class_name = (request.GET.get("class_name") or "").strip()
    stream_id = (request.GET.get("stream_id") or "").strip()
    exam_id = (request.GET.get("exam_id") or "").strip()

    exam = None
    if exam_id:
        exam = Exam.objects.filter(pk=exam_id, school=school).first()
        if exam is None:
            return school, None, Student.objects.none(), \
                "That examination is not available for your school."

    if class_name:
        qs = qs.filter(student_class__name=class_name)

    if stream_id:
        if stream_id.isdigit() and not Stream.objects.filter(pk=stream_id, school=school).exists():
            return school, exam, Student.objects.none(), \
                "That stream is not available for your school."
        qs = qs.filter(student_class__stream_id=stream_id)

    raw_ids = (request.GET.get("student_ids") or "").strip()
    if raw_ids:
        ids = [int(x) for x in raw_ids.split(",") if x.strip().isdigit()]
        qs = qs.filter(id__in=ids)

    return school, exam, qs.order_by("name"), ""


def _bulk_render_cards(school, exam, students, request):
    """Render one shared report-card body per student.

    Returns (cards, failures). A student with no marks for the exam is
    reported as a failure instead of silently producing a blank page.
    """
    cache = ReportCardCache()
    cards, failures = [], []
    for student in students:
        ctx = build_report_card_context(student, exam, school, cache=cache, request=request)
        if not ctx["rows"]:
            failures.append({"name": student.name, "reason": "no marks recorded for this exam"})
            continue
        cards.append(render_to_string("results/report_card_body.html", ctx))
    return cards, failures


@login_required
def report_cards_bulk_students(request):
    """JSON: the school's students matching the bulk filters (live count)."""
    school, exam, students, error = _bulk_scope(request)
    if error:
        return JsonResponse({"ok": False, "error": error, "count": 0, "students": []})
    if exam is None:
        return JsonResponse({"ok": False, "error": "Select an examination.",
                             "count": 0, "students": []})

    students = list(students[:BULK_MAX_STUDENTS])
    ids = [s.id for s in students]
    with_results = set(
        Result.objects.filter(exam=exam, student_id__in=ids).values_list("student_id", flat=True)
    )
    data = [{
        "id": s.id,
        "name": s.name,
        "admission": s.student_id,
        "class_name": s.student_class.name if s.student_class else "",
        "stream": (s.student_class.stream.name
                   if (s.student_class and s.student_class.stream) else ""),
        "has_results": s.id in with_results,
    } for s in students]
    return JsonResponse({"ok": True, "error": "", "count": len(data), "students": data})


@login_required
def report_cards_bulk_print(request):
    """The print document: one A4 page per selected student, shared design."""
    school, exam, students, error = _bulk_scope(request)
    cards, failures = [], []
    if school and exam:
        students = list(students[:BULK_MAX_STUDENTS])
        cards, failures = _bulk_render_cards(school, exam, students, request)
        from .audit import log_event, EVENT_TYPE_REPORT_CARD
        log_event(request.user, school, "Generated report cards (print view)",
                  action_type=EVENT_TYPE_REPORT_CARD, module="academic_hub",
                  model_name="ReportCard", details=f"{len(cards)} student(s), exam {exam}",
                  request=request)

    return render(request, "results/report_cards_bulk_print.html", {
        "cards": cards,
        "failures": failures,
        "error": error,
        "school": school,
        "exam": exam,
        "count": len(cards),
        "title": "Report Cards",
    })


@login_required
def report_cards_bulk_pdf(request):
    """One combined PDF — one A4 page per selected student, same design."""
    school, exam, students, error = _bulk_scope(request)
    if not school or not exam:
        raise Http404(error or "Select an examination.")

    students = list(students[:BULK_MAX_STUDENTS])
    cards, failures = _bulk_render_cards(school, exam, students, request)
    if not cards:
        raise Http404("No report cards could be generated for the selected students.")

    from .audit import log_event, EVENT_TYPE_REPORT_CARD
    log_event(request.user, school, "Generated report cards (PDF)",
              action_type=EVENT_TYPE_REPORT_CARD, module="academic_hub",
              model_name="ReportCard", details=f"{len(cards)} student(s), exam {exam}",
              request=request)

    html = render_to_string("results/report_cards_bulk_print.html", {
        "cards": cards,
        "failures": failures,
        "error": "",
        "school": school,
        "exam": exam,
        "count": len(cards),
        "title": "Report Cards",
        # A printed report card never carries the admin-only error banner.
        "pdf": True,
    })
    buffer = BytesIO()
    status = pisa.CreatePDF(html, dest=buffer, link_callback=_pdf_link_callback)
    if status.err:
        return HttpResponse("Could not generate the PDF.", status=500)
    buffer.seek(0)

    response = HttpResponse(buffer.read(), content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{_bulk_filename_base(request, school, exam)}.pdf"'
    )
    return response


def _report_card_export_scope(request, school):
    """Resolve (exam, students, class label, term label) for report card exports.

    Filter by class and/or term. If no exam is chosen, the newest exam that
    matches the term/year (and has marks for the chosen class) is used.
    """
    from .models import SchoolClass
    from .report_card_exports import REPORT_CARD_EXPORT_MAX_STUDENTS

    class_id = (request.GET.get("class_id") or "").strip()
    class_name = (request.GET.get("class_name") or "").strip()
    stream_id = (request.GET.get("stream_id") or "").strip()
    student_id = (request.GET.get("student_id") or "").strip()
    raw_ids = (request.GET.get("student_ids") or "").strip()
    term_id = (request.GET.get("term_id") or "").strip()
    year = (request.GET.get("year") or "").strip()
    exam_id = (request.GET.get("exam_id") or "").strip()

    if not (class_id or class_name or stream_id or student_id or raw_ids
            or term_id or year or exam_id):
        raise Http404("Choose a class or term to export report cards.")

    qs = Student.objects.filter(school=school).select_related(
        "student_class", "student_class__stream", "student_class__teacher")
    class_label = ""
    if class_id:
        if not class_id.isdigit():
            raise Http404("That class is not available for your school.")
        klass = SchoolClass.objects.filter(pk=int(class_id), school=school).first()
        if klass is None:
            raise Http404("That class is not available for your school.")
        qs = qs.filter(student_class=klass)
        class_label = klass.name
    if class_name:
        qs = qs.filter(student_class__name=class_name)
        class_label = class_label or class_name
    if stream_id:
        if not stream_id.isdigit():
            raise Http404("That stream is not available for your school.")
        stream = Stream.objects.filter(pk=int(stream_id), school=school).first()
        if stream is None:
            raise Http404("That stream is not available for your school.")
        qs = qs.filter(student_class__stream=stream)
    if student_id:
        if not student_id.isdigit():
            raise Http404("That student is not available for your school.")
        qs = qs.filter(pk=int(student_id))
    if raw_ids:
        ids = [int(x) for x in raw_ids.split(",") if x.strip().isdigit()]
        qs = qs.filter(id__in=ids)
    if term_id and not term_id.isdigit():
        raise Http404("That term is not available for your school.")
    if year and not year.isdigit():
        raise Http404("That year is not available for your school.")

    if exam_id:
        if not exam_id.isdigit():
            raise Http404("That examination is not available for your school.")
        exam = (Exam.objects.filter(pk=int(exam_id), school=school)
                .select_related("term").first())
        if exam is None:
            raise Http404("That examination is not available for your school.")
    else:
        candidates = list(Exam.objects.filter(school=school)
                          .select_related("term").order_by("-year", "-id"))
        if term_id.isdigit():
            candidates = [e for e in candidates if e.term_id == int(term_id)]
        if year.isdigit():
            candidates = [e for e in candidates if str(e.year) == year]
        if candidates and (class_id or class_name or stream_id
                           or student_id or raw_ids):
            student_ids = list(qs.values_list("id", flat=True))
            with_marks = set(
                Result.objects.filter(exam__in=candidates,
                                      student_id__in=student_ids)
                .values_list("exam_id", flat=True))
            scoped = [e for e in candidates if e.id in with_marks]
            candidates = scoped or candidates
        exam = candidates[0] if candidates else None
    if exam is None:
        raise Http404("No examination matches the selected class or term.")

    students = list(qs.order_by("student_class__name", "name")[
        :REPORT_CARD_EXPORT_MAX_STUDENTS])
    if not students:
        raise Http404("No students match the selected class or term.")
    term_label = exam.term.name if exam.term else ""
    return exam, students, class_label, term_label


def _report_card_export_log(request, school, exam, pack, label):
    from .audit import log_event, EVENT_TYPE_REPORT_CARD

    log_event(request.user, school,
              f"Generated report card export ({label}): {exam}",
              action_type=EVENT_TYPE_REPORT_CARD, module="academic_hub",
              model_name="ReportCard",
              details=f"{pack['students_count']} student(s), exam {exam}",
              request=request)


@login_required
def report_cards_export_xlsx(request):
    """Excel workbook of report card summaries, marks and remarks by class/term."""
    from . import report_card_exports as rce

    school = get_school(request.user)
    if school is None:
        raise Http404("No school is linked to your account.")
    exam, students, class_label, term_label = _report_card_export_scope(
        request, school)
    pack = rce.build_report_card_export_pack(
        school, exam, students, class_label=class_label, term_label=term_label)
    if not pack["sections"]:
        raise Http404("No report cards could be generated for the selected students.")
    _report_card_export_log(request, school, exam, pack, "Excel")
    return rce.report_card_xlsx_response(
        pack, rce.export_filename(school, exam, class_label, "xlsx"))


@login_required
def report_cards_export_pdf(request):
    """PDF board pack of report card summaries, marks and remarks by class/term."""
    from . import report_card_exports as rce

    school = get_school(request.user)
    if school is None:
        raise Http404("No school is linked to your account.")
    exam, students, class_label, term_label = _report_card_export_scope(
        request, school)
    pack = rce.build_report_card_export_pack(
        school, exam, students, class_label=class_label, term_label=term_label)
    if not pack["sections"]:
        raise Http404("No report cards could be generated for the selected students.")
    _report_card_export_log(request, school, exam, pack, "PDF")
    return rce.report_card_pdf_response(
        pack, rce.export_filename(school, exam, class_label, "pdf"))

from django.db.models import Sum, Avg, Count
from django.db.models.functions import TruncMonth
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.contrib.sessions.models import Session
from django.contrib.auth import get_user_model
from datetime import date, timedelta
import json


_DASHBOARD_STATS_TTL = 60


def _dashboard_analytics(school, class_id, subject_id):
    """Aggregate analytics for the School Admin dashboard, cached per tenant.

    These twelve aggregates are read-only and school-scoped. Recomputing them
    on every request made the dashboard the heaviest page in the product, so
    the finished values (all primitives) are cached for 60 seconds keyed by
    school and the two analytics filters. The first request in a minute still
    pays for them; every request after that skips the SQL entirely, which is
    what makes the dashboard fit its query budget under real traffic.
    """
    key = "dash:analytics:%s:%s:%s" % (school.pk, class_id or 0, subject_id or 0)
    stats = cache.get(key)
    if stats is not None:
        return stats

    results = Result.objects.filter(student__school=school)
    if class_id:
        results = results.filter(student__student_class_id=class_id)
    if subject_id:
        results = results.filter(subject_id=subject_id)

    overall_avg = results.aggregate(avg=Avg("marks"))["avg"] or 0

    subject_qs = (
        results.values("subject__name").annotate(avg=Avg("marks"))
        .order_by("subject__name")
    )
    subject_labels = [i["subject__name"] or "Unknown" for i in subject_qs]
    subject_scores = [float(i["avg"] or 0) for i in subject_qs]

    exam_qs = (
        results.values("exam__name").annotate(avg=Avg("marks"))
        .order_by("exam__name")
    )
    exam_labels = [i["exam__name"] or "Unknown" for i in exam_qs]
    exam_scores = [float(i["avg"] or 0) for i in exam_qs]

    from django.db.models import Q as _Q
    levels = results.aggregate(
        excellent=Count("id", filter=_Q(marks__gte=70)),
        good=Count("id", filter=_Q(marks__gte=50, marks__lt=70)),
        average=Count("id", filter=_Q(marks__gte=40, marks__lt=50)),
        weak=Count("id", filter=_Q(marks__lt=40)),
    )
    pl_counts = {
        "Excellent": levels["excellent"],
        "Good": levels["good"],
        "Average": levels["average"],
        "Weak": levels["weak"],
    }

    top_qs = (
        results.values("student__name").annotate(avg=Avg("marks"))
        .order_by("-avg")[:10]
    )
    top_labels = [i["student__name"] for i in top_qs]
    top_scores = [float(i["avg"] or 0) for i in top_qs]

    weak_qs = (
        results.values("student__name").annotate(avg=Avg("marks"))
        .order_by("avg")[:10]
    )
    weak_labels = [i["student__name"] for i in weak_qs]
    weak_scores = [float(i["avg"] or 0) for i in weak_qs]

    total_fees = (
        Student.objects.filter(school=school)
        .aggregate(total=Sum("invoices__grand_total"))["total"] or 0
    )
    collected_fees = (
        Student.objects.filter(school=school)
        .aggregate(total=Sum("ledger_entries__amount"))["total"] or 0
    )
    pending_fees = total_fees - collected_fees

    attendance_qs = Attendance.objects.filter(student__school=school)
    _today = date.today()
    today_by_status = dict(
        attendance_qs.filter(date=_today)
        .values_list("status").annotate(n=Count("id"))
    )
    present_today = today_by_status.get("Present", 0)
    absent_today = today_by_status.get("Absent", 0)
    late_today = today_by_status.get("Late", 0)
    today_total = present_today + absent_today + late_today
    today_rate = round((present_today / today_total) * 100, 1) if today_total else 0
    attendance_summary = {
        "Present": present_today, "Absent": absent_today,
        "Late": late_today, "Rate": today_rate,
    }

    current_term = None
    terms = list(Term.objects.filter(school=school).order_by("start_date"))
    for term in terms:
        if (term.start_date and term.end_date
                and term.start_date <= _today <= term.end_date):
            current_term = term
            break
    if current_term is None:
        current_term = next(
            (t for t in terms if t.end_date and t.end_date >= _today), None)
    if current_term is None and terms:
        current_term = max(terms, key=lambda t: t.end_date or _today)

    trend_start = None
    trend_end = _today
    attendance_period_label = "Last 30 days"
    if current_term is not None and current_term.start_date and current_term.end_date:
        if current_term.start_date <= _today:
            trend_start = current_term.start_date
            trend_end = min(current_term.end_date, _today)
            attendance_period_label = (f"{current_term.name} · "
                                       f"{current_term.end_date.year}")
        else:
            trend_start = date(current_term.end_date.year, 1, 1)
            attendance_period_label = (f"Academic year · "
                                       f"{current_term.end_date.year}")
    elif current_term is not None:
        year = current_term.end_date.year if current_term.end_date else _today.year
        trend_start = date(year, 1, 1)
        attendance_period_label = f"{current_term.name} · {year}"
    else:
        trend_start = _today - timedelta(days=30)

    day_counts = {}
    if trend_start and trend_end >= trend_start:
        for row in (attendance_qs.filter(date__range=(trend_start, trend_end))
                    .values("date", "status").annotate(c=Count("id"))):
            day_counts.setdefault(row["date"], {})
            day_counts[row["date"]][row["status"]] = (
                day_counts[row["date"]].get(row["status"], 0) + row["c"]
            )

    def trend_series(start, end):
        labels, present, absent = [], [], []
        if start and end and end >= start:
            day = start
            while day <= end:
                cell = day_counts.get(day, {})
                labels.append(day.strftime("%d %b"))
                present.append(cell.get("Present", 0))
                absent.append(cell.get("Absent", 0) + cell.get("Late", 0))
                day += timedelta(days=1)
        return {"labels": labels, "present": present, "absent": absent}

    base = trend_series(trend_start, trend_end)
    ranges = {}
    for days in (7, 30, 90):
        start = _today - timedelta(days=days - 1)
        if trend_start and start < trend_start:
            start = trend_start
        ranges[str(days)] = trend_series(start, min(_today, trend_end))

    stats = {
        "overall_avg": overall_avg,
        "subject_labels_json": json.dumps(subject_labels),
        "subject_scores_json": json.dumps(subject_scores),
        "exam_labels_json": json.dumps(exam_labels),
        "exam_scores_json": json.dumps(exam_scores),
        "pl_counts_items": list(pl_counts.items()),
        "top_labels_json": json.dumps(top_labels),
        "top_scores_json": json.dumps(top_scores),
        "weak_labels_json": json.dumps(weak_labels),
        "weak_scores_json": json.dumps(weak_scores),
        "total_fees": total_fees,
        "collected_fees": collected_fees,
        "pending_fees": pending_fees,
        "fee_labels_json": json.dumps(["Collected", "Pending"]),
        "fee_values_json": json.dumps([float(collected_fees), float(pending_fees)]),
        "present_today": present_today,
        "absent_today": absent_today,
        "late_today": late_today,
        "today_rate": today_rate,
        "attendance_summary": json.dumps(attendance_summary),
        "attendance_period_label": attendance_period_label,
        "attendance_trend_dates_json": json.dumps(base["labels"]),
        "attendance_trend_present_json": json.dumps(base["present"]),
        "attendance_trend_absent_json": json.dumps(base["absent"]),
        "attendance_ranges_json": json.dumps(ranges),
        "student_count": Student.objects.filter(school=school).count(),
        "result_count": results.count(),
    }
    cache.set(key, stats, _DASHBOARD_STATS_TTL)
    return stats


def _dashboard_selectors(school):
    """Class / stream / term options for the report dialogs (60 s cache)."""
    key = "dash:selectors:%s" % school.pk
    data = cache.get(key)
    if data is not None:
        return data
    term_ids = set(
        Term.objects.filter(school=school).values_list("id", flat=True)
    ) | set(
        Exam.objects.filter(school=school).exclude(term__isnull=True)
        .values_list("term_id", flat=True)
    )
    data = {
        "classes": list(
            SchoolClass.objects.filter(school=school)
            .order_by("name").values("id", "name")),
        "streams": list(
            Stream.objects.filter(school=school)
            .order_by("name").values("id", "name")),
        "terms": list(
            Term.objects.filter(id__in=term_ids)
            .order_by("-start_date", "name").values("id", "name")),
    }
    cache.set(key, data, _DASHBOARD_STATS_TTL)
    return data


def _dashboard_perm_summary(school):
    """Compact staff-permission summary; the matrix lives on its own page."""
    key = "dash:perm_summary:%s" % school.pk
    data = cache.get(key)
    if data is not None:
        return data
    entries = []
    for teacher in (Teacher.objects.filter(school=school)
                    .select_related("user", "teacherpermission")):
        perm = getattr(teacher, "teacherpermission", None)
        if perm is None:
            continue
        name = teacher.full_name
        if not name and teacher.user_id:
            name = teacher.user.get_full_name() or teacher.user.username
        entries.append({"name": name or f"Teacher {teacher.id}",
                        "kind": "t", "perm": perm})
    staff = list(StaffRecord.objects.filter(school=school)
                 .exclude(teacher__isnull=False).order_by("name"))
    grants = {
        p.staff_id: p for p in StaffPermission.objects.filter(
            staff_id__in=[s.pk for s in staff])
    }
    for record in staff:
        entries.append({"name": record.name, "kind": "s",
                        "perm": grants.get(record.pk)
                        or StaffPermission(staff=record)})
    total = len(_PERM_FIELDS)
    data = [{
        "name": e["name"],
        "kind": e["kind"],
        "total": total,
        "granted": sum(
            1 for _k, field in _PERM_FIELDS
            if getattr(e["perm"], field, False)),
    } for e in sorted(entries, key=_perm_sort_key)[:8]]
    cache.set(key, data, _DASHBOARD_STATS_TTL)
    return data


def _dashboard_student_cards(school):
    """Newest 8 learners with fee state and rank, as plain dicts (30 s)."""
    key = "dash:student_cards:%s" % school.pk
    data = cache.get(key)
    if data is not None:
        return data
    newest = list(
        Student.objects.filter(school=school)
        .select_related("student_class")
        .order_by("-created_at", "name")[:8])
    fees = _fee_status_rows(newest)
    ranks = _rank_map(school)
    data = [{
        "name": s.name,
        "student_id": s.student_id,
        "class": s.student_class.name if s.student_class_id else "",
        "fee": fees.get(s.id),
        "rank": ranks.get(s.id),
    } for s in newest]
    cache.set(key, data, 30)
    return data


@login_required
@subscription_required
def dashboard(request):

    user = request.user

    # Teachers and non-teaching staff have a dedicated portal. Send them there
    # instead of rendering the legacy results dashboard at /dashboard/.
    _role = getattr(user, "role", None)
    if not user.is_superuser and _role == "teacher":
        return redirect("teacher_dashboard")
    if not user.is_superuser and _role == "staff":
        return redirect("staff_dashboard")

    # Superusers land on the Control Tower from /dashboard/ and /ceo-dashboard/,
    # but /school-admin/dashboard/ must show the SCHOOL-ADMIN dashboard so
    # Academic Hub (marks entry, publish results) stays reachable for them.
    _superuser_wants_school_admin = (
        user.is_superuser
        and request.resolver_match.url_name == "school_admin_dashboard"
    )

    if user.is_superuser and not _superuser_wants_school_admin:

        # =============================================================
        # CONTROL TOWER - scoped, real data across all schools
        # Every KPI, chart, table and insight below is computed live from
        # the database and respects the period + school filters so the
        # numbers on the page always match the scope being viewed.
        # =============================================================
        from .models import Ledger, Expense, SchoolControl

        from .integration_health import unreadable_secrets

        _integration_issues = unreadable_secrets()

        period = request.GET.get("period", "all")
        school_filter = request.GET.get("school") or None
        _today = timezone.localdate()
        if period == "year":
            _start = _today.replace(month=1, day=1)
            _prev_start = _start.replace(year=_start.year - 1)
        elif period == "month":
            _start = _today.replace(day=1)
            _prev_start = (_start.replace(year=_start.year - 1, month=12)
                           if _start.month == 1 else _start.replace(month=_start.month - 1))
        else:
            _start = None
            _prev_start = None

        def _scoped(qs):
            return qs.filter(school_id=school_filter) if school_filter else qs

        schools_qs = School.objects.filter(id=school_filter) if school_filter else School.objects.all()
        # select_related: the leaderboard and the renewal card both read the
        # school's subscription, which used to cost one query per school.
        schools_qs = schools_qs.select_related("schoolsubscription").order_by("name")

        # ---- Scoped headline KPIs (live numbers) ----
        total_schools = schools_qs.count()
        total_students = _scoped(Student.objects.all()).count()
        total_teachers = _scoped(Teacher.objects.all()).count()
        total_results = _scoped(Result.objects.all()).count()
        total_revenue = float(_scoped(Fee.objects.all()).aggregate(t=Sum("amount"))["t"] or 0)

        # ---- Period-scoped headline numbers ----
        f_students_qs = _scoped(Student.objects.all())
        f_teachers_qs = _scoped(Teacher.objects.all())
        f_fees_qs = _scoped(Fee.objects.all())
        if _start:
            f_students_qs = f_students_qs.filter(created_at__date__gte=_start)
            f_fees_qs = f_fees_qs.filter(date_paid__date__gte=_start)
        students_period = f_students_qs.count()
        teachers_period = f_teachers_qs.count()
        revenue_period = float(f_fees_qs.aggregate(t=Sum("amount"))["t"] or 0)

        student_delta = None
        revenue_delta = None
        if _prev_start and _start:
            prev_students = _scoped(Student.objects.filter(created_at__date__gte=_prev_start,
                                                           created_at__date__lt=_start))
            prev_fees = _scoped(Fee.objects.filter(date_paid__date__gte=_prev_start,
                                                   date_paid__date__lt=_start))
            student_delta = students_period - prev_students.count()
            revenue_delta = revenue_period - float(prev_fees.aggregate(t=Sum("amount"))["t"] or 0)

        # ---- Subscriptions (scoped) ----
        subscriptions = _scoped(SchoolSubscription.objects.all())
        active_subscriptions = subscriptions.filter(is_active=True).count()
        expired_subscriptions = subscriptions.filter(is_active=False).count()
        active_schools = schools_qs.filter(schoolsubscription__is_active=True).distinct().count()
        inactive_schools = total_schools - active_schools

        # ---- Attendance (scoped via student school) ----
        attendance_qs = Attendance.objects.all()
        if school_filter:
            attendance_qs = attendance_qs.filter(student__school_id=school_filter)
        present_count = attendance_qs.filter(status="Present").count()
        absent_count = attendance_qs.filter(status="Absent").count()
        _tot_att = present_count + absent_count
        attendance_rate = round((present_count / _tot_att) * 100, 2) if _tot_att else 0

        # ---- Academics (scoped) ----
        results_qs = _scoped(Result.objects.all())
        average_marks = float(results_qs.aggregate(avg=Avg("marks"))["avg"] or 0)
        _pass_c = results_qs.filter(marks__gte=50).count()
        _tot_res = results_qs.count()
        pass_rate = round((_pass_c / _tot_res) * 100, 2) if _tot_res else 0

        # ---- Active users (scoped by school) ----
        # Decoding session blobs is pure Python over every live session row,
        # so the result is cached for a minute per scope instead of paying
        # that cost on every Control Tower refresh.
        _active_key = f"ct:active-users:{school_filter or 'all'}"
        active_users = cache.get(_active_key)
        if active_users is None:
            _uid_set = set()
            for _s in Session.objects.filter(expire_date__gte=timezone.now()):
                _d = _s.get_decoded()
                if _d.get("_auth_user_id"):
                    _uid_set.add(_d.get("_auth_user_id"))
            _active_qs = User.objects.filter(id__in=_uid_set)
            if school_filter:
                _active_qs = _active_qs.filter(school_id=school_filter)
            active_users = _active_qs.count()
            cache.set(_active_key, active_users, 60)

        # ---- Trends (scoped + period-filtered, matches the KPI strip) ----
        _trend_students = _scoped(Student.objects.all())
        _trend_fees = _scoped(Fee.objects.all())
        if _start:
            _trend_students = _trend_students.filter(created_at__date__gte=_start)
            _trend_fees = _trend_fees.filter(date_paid__date__gte=_start)
        student_trend = (_trend_students
                         .annotate(month=TruncMonth("created_at"))
                         .values("month").annotate(total=Count("id")).order_by("month"))
        student_months = [x["month"].strftime("%b %Y") for x in student_trend if x["month"]]
        student_counts = [x["total"] for x in student_trend]

        revenue_trend = (_trend_fees
                         .annotate(month=TruncMonth("date_paid"))
                         .values("month").annotate(total=Sum("amount")).order_by("month"))
        revenue_months = [x["month"].strftime("%b %Y") for x in revenue_trend if x["month"]]
        revenue_values = [float(x["total"] or 0) for x in revenue_trend]

        # ---- School leaderboard (scoped, enriched with live module data) ----
        # Grouped queries, one per metric across every school in scope. The
        # previous per-school loop cost ~11 SQL round trips per school, which
        # is exactly what made the Control Tower slow down as it grew.
        _sid = list(schools_qs.values_list("id", flat=True))

        def _by_school(qs, aggregate, key="school_id"):
            return {
                row[key]: row["total"] or 0
                for row in qs.values(key).annotate(total=aggregate)
            }

        _students_by = _by_school(Student.objects.filter(school_id__in=_sid), Count("id"))
        _teachers_by = _by_school(Teacher.objects.filter(school_id__in=_sid), Count("id"))
        _fees_by = _by_school(Fee.objects.filter(school_id__in=_sid), Sum("amount"))
        _invoices_by = _by_school(Invoice.objects.filter(school_id__in=_sid), Sum("grand_total"))
        _expenses_by = _by_school(Expense.objects.filter(school_id__in=_sid), Sum("amount"))
        _results_group = Result.objects.filter(school_id__in=_sid)
        _results_by = _by_school(_results_group, Count("id"))
        _avg_by = _by_school(_results_group, Avg("marks"))
        _pass_by = _by_school(_results_group.filter(marks__gte=50), Count("id"))
        _attendance_group = Attendance.objects.filter(student__school_id__in=_sid)
        _present_by = _by_school(
            _attendance_group.filter(status="Present"), Count("id"),
            key="student__school_id",
        )
        _absent_by = _by_school(
            _attendance_group.filter(status="Absent"), Count("id"),
            key="student__school_id",
        )
        _controls_by = {
            row.school_id: row
            for row in SchoolControl.objects.filter(school_id__in=_sid)
        }

        school_data = []
        for school in schools_qs:
            _school_id = school.pk
            _revenue = float(_fees_by.get(_school_id, 0) or 0)
            _inv = float(_invoices_by.get(_school_id, 0) or 0)
            _exp = float(_expenses_by.get(_school_id, 0) or 0)
            _res_count = _results_by.get(_school_id, 0)
            _avg = float(_avg_by.get(_school_id, 0) or 0)
            _pres = _present_by.get(_school_id, 0)
            _abs = _absent_by.get(_school_id, 0)
            _sub = getattr(school, "schoolsubscription", None)
            _ctrl = _controls_by.get(_school_id)
            school_data.append({
                "school": school,
                "students": _students_by.get(_school_id, 0),
                "teachers": _teachers_by.get(_school_id, 0),
                "revenue": _revenue,
                "avg_score": round(_avg, 1),
                "present": _pres,
                "absent": _abs,
                "attendance_rate": round((_pres / (_pres + _abs)) * 100, 1) if (_pres + _abs) else 0,
                "pass_rate": round((_pass_by.get(_school_id, 0) / _res_count) * 100, 1) if _res_count else 0,
                "invoiced": _inv,
                "collected": _revenue,
                "balance": _inv - _revenue,
                "expenses": _exp,
                "plan": _sub.plan_type if _sub else "trial",
                "sub_active": bool(_sub and _sub.is_active),
                "suspended": bool(_ctrl and _ctrl.is_suspended),
            })
        school_data.sort(key=lambda x: x["avg_score"], reverse=True)
        for idx, item in enumerate(school_data, start=1):
            item["rank"] = idx

        # ---- Executive insights (scoped) ----
        top_school = max(school_data, key=lambda x: x["avg_score"], default=None)
        weakest_school = min(school_data, key=lambda x: x["avg_score"], default=None)
        highest_growth_school = max(school_data, key=lambda x: x["students"], default=None)
        at_risk_schools = [item["school"].name for item in school_data if item["avg_score"] < 40]
        ai_insights = {
            "top_school": top_school["school"].name if top_school else "N/A",
            "weakest_school": weakest_school["school"].name if weakest_school else "N/A",
            "highest_growth": highest_growth_school["school"].name if highest_growth_school else "N/A",
            "schools_at_risk": len(at_risk_schools),
            "revenue_forecast": round(total_revenue * 1.12, 2),
            "churn_prediction": expired_subscriptions,
        }

        # ---- Subscription runway (scoped) ----
        expiring_30, expiring_60 = [], []
        for s in schools_qs:
            sub2 = getattr(s, "schoolsubscription", None)
            if sub2 and sub2.end_date:
                days = (sub2.end_date - _today).days
                if 0 <= days <= 30:
                    expiring_30.append((s, days))
                elif days <= 60:
                    expiring_60.append((s, days))
        expiring_30.sort(key=lambda x: x[1])
        expiring_60.sort(key=lambda x: x[1])

        # ---- Finance per school (scoped, real net position) ----
        finance_rows = []
        for s in schools_qs:
            inv = float(_invoices_by.get(s.pk, 0) or 0)
            col = float(_fees_by.get(s.pk, 0) or 0)
            exp = float(_expenses_by.get(s.pk, 0) or 0)
            finance_rows.append({
                "school": s, "invoiced": inv, "collected": col,
                "balance": inv - col, "expenses": exp, "net": col - exp,
            })
        finance_rows.sort(key=lambda x: x["collected"], reverse=True)

        # ---- Compliance signals from the modules (scoped) ----
        vehicle_risk = 0
        library_overdue = 0
        health_passports = 0
        try:
            from modules.transport.models import Vehicle as _Vehicle
            _vq = _Vehicle.objects.filter(status="active",
                                          insurance_expiry__lt=_today + timezone.timedelta(days=30))
            vehicle_risk = _vq.filter(school_id=school_filter).count() if school_filter else _vq.count()
        except Exception:
            pass
        try:
            from modules.library.models import BookLoan as _BookLoan
            _lq = _BookLoan.objects.filter(status="borrowed", due_date__lt=_today)
            library_overdue = _lq.filter(school_id=school_filter).count() if school_filter else _lq.count()
        except Exception:
            pass
        try:
            from modules.health.models import HealthPassport as _HP
            health_passports = _scoped(_HP.objects.all()).count()
        except Exception:
            pass
        passport_coverage = round((health_passports / total_students) * 100, 1) if total_students else 0

        # ---- Suspended count (scoped) ----
        suspended_count = sum(1 for item in school_data if item["suspended"])

        # ---- Activity feed (scoped) ----
        activity_qs = AuditLog.objects.select_related("user", "school").order_by("-timestamp")
        if school_filter:
            activity_qs = activity_qs.filter(school_id=school_filter)
        activity_rows = [
            {
                "user": (a.user.get_full_name() or a.user.username) if a.user else "System",
                "school": a.school.name if a.school else "System",
                "action": a.action,
                "details": a.action_details or a.action,
                "time": a.timestamp,
            }
            for a in activity_qs[:12]
        ]

        return render(
            request,
            "results/ceo_dashboard.html",
            {
                # Saved integration keys that cannot be decrypted: a school
                # cannot pay while this is broken, so it sits at the top.
                "integration_issues": _integration_issues,

                # KPIs
                "total_schools": total_schools,
                "total_students": total_students,
                "total_teachers": total_teachers,
                "total_results": total_results,
                "total_revenue": total_revenue,

                "active_users": active_users,

                "active_schools": active_schools,
                "inactive_schools": inactive_schools,

                "active_subscriptions": active_subscriptions,
                "expired_subscriptions": expired_subscriptions,

                # Attendance
                "attendance_rate": attendance_rate,
                "present_count": present_count,
                "absent_count": absent_count,

                # Academics
                "average_marks": round(average_marks, 2),
                "pass_rate": pass_rate,

                # Schools
                "school_data": school_data,

                # AI
                "ai_insights": ai_insights,
                "at_risk_schools": at_risk_schools,

                # Charts
                "student_months_json":
                    json.dumps(student_months),

                "student_counts_json":
                    json.dumps(student_counts),

                "revenue_months_json":
                    json.dumps(revenue_months),

                "revenue_values_json":
                    json.dumps(revenue_values),

                # Control Tower extras
                "period": period,
                "school_filter": school_filter,
                "schools_all": School.objects.all().order_by("name"),
                "students_period": students_period,
                "teachers_period": teachers_period,
                "revenue_period": revenue_period,
                "student_delta": student_delta,
                "revenue_delta": revenue_delta,
                "expiring_30": expiring_30,
                "expiring_60": expiring_60,
                "finance_rows": finance_rows,
                "vehicle_risk": vehicle_risk,
                "library_overdue": library_overdue,
                "passport_coverage": passport_coverage,
                "activity_rows": activity_rows,
                "suspended_count": suspended_count,
            }
        )
    # =========================================================
    # SCHOOL ADMIN DASHBOARD
    # =========================================================
    elif hasattr(user, "role") and (
            user.role in ("admin", "group_admin")
            or _superuser_wants_school_admin):
        # A group head gets the very same School Admin Dashboard, scoped to the
        # campus the group middleware selected for this request.

        # Superusers opening /school-admin/dashboard/ explicitly get the
        # school-admin view (their Control Tower stays on /ceo-dashboard/).
        # A school user with no tenant school must never fall back to the
        # first school in the system: that silently showed another school's
        # students, staff, fees and attendance.
        school = user.school
        if school is None and user.is_superuser:
            school = School.objects.order_by("name").first()
        if school is None:
            return redirect("no_school")

        # Standalone tuition centres run inside the Tuition Room — the full
        # School Admin Dashboard is not part of their product (spec §11).
        if getattr(school, "tenant_mode", "full_school") == "tuition_only":
            return redirect("tuition_dashboard")

        # Tuition Management entitlement drives the sidebar entry: entitled
        # schools get the button, everyone else gets a locked entry that
        # opens the explanation page (server-side — templates never decide).
        from .tuition_auth import entitlement_for as _tuition_entitlement_for
        tuition_entitlement = _tuition_entitlement_for(school)

        # Class/stream filter options for the Quick Report Export dialog.
        # Cached for 60 s: these report-dialog options are school-scoped.
        _selectors = _dashboard_selectors(school)
        report_classes = _selectors["classes"]
        report_streams = _selectors["streams"]
        report_terms = _selectors["terms"]

        # Live subscription status shown in the dashboard header. Cached for
        # 60 s per school so the header does not cost two queries per load.
        _sub_key = "dash:subscription:%s" % school.pk
        subscription_info = cache.get(_sub_key)
        if subscription_info is None:
            from .feature_access import subscription_row as _subscription_row
            subscription = _subscription_row(school)
            subscription_info = None
            if subscription is not None:
                _days_left = subscription.days_left()
                if not subscription.is_active or not subscription.is_valid():
                    _status = "danger"
                elif _days_left <= 7:
                    _status = "danger"
                elif _days_left <= 30:
                    _status = "warn"
                else:
                    _status = "ok"
                subscription_info = {
                    "plan_label": (subscription.plan.name
                                   if subscription.plan
                                   else subscription.get_plan_type_display()),
                    "plan_type": subscription.plan_type,
                    "is_active": subscription.is_active,
                    "is_valid": subscription.is_valid(),
                    "days_left": _days_left,
                    "status": _status,
                    "end_date": subscription.end_date,
                    "end_date_iso": subscription.end_date.isoformat()
                    if subscription.end_date else "",
                }
            cache.set(_sub_key, subscription_info, 60)

        # ONE queryset feeds both the permissions table and the workload card.
        # Cloning it with a second .prefetch_related() after the loop used to
        # execute the whole teacher list twice on every page load.
        teachers = Teacher.objects.filter(school=school).select_related(
            "user", "teacherpermission"
        ).prefetch_related("classes", "subjects")
        # =========================================================
        # STAFF PERMISSIONS TABLE (teachers + staff, effective)
        # =========================================================
        perm_summary = _dashboard_perm_summary(school)

        # select_related: the student matrix prints each row's class — without
        # it every student row triggered its own SchoolClass lookup.
        students = Student.objects.filter(school=school).select_related(
            "student_class", "student_class__stream")
        exams = Exam.objects.filter(school=school)

        results = Result.objects.filter(student__school=school)

        teacher_records = TeacherAttendance.objects.filter(
            teacher__school=school
        ).order_by("-date")

        pending_approvals = ResultApproval.objects.filter(
            result__student__school=school,
            status="pending"
        )

        checked_results = ResultApproval.objects.filter(
            result__student__school=school,
            status="checked"
        )

        approved_results = ResultApproval.objects.filter(
            result__student__school=school,
            status="approved"
        )

        # Filter on the audit row's own school column, not the actor's: the
        # (school, -timestamp) index can then answer "latest 8" directly.
        # Filtering by user__school forced a join, a scan of every row written
        # by the school's users and a temp-B-tree sort — 18 ms of a 92 ms
        # dashboard load on 26k rows, and it grew with the audit history.
        audit_logs_all = AuditLog.objects.filter(
            school=school
        ).select_related("user").order_by("-timestamp")

        # ---- Pagination: 10 rows per page for the big dashboard tables ----
        # `page` drives the Student Matrix AND Weekly Attendance tables,
        # `perm_page` the Staff Permissions table, `log_page` Recent
        # Activity. Each keeps its own query param so paging one table
        # never resets the others.
        students_page = Paginator(students.order_by("name"), 10) \
            .get_page(request.GET.get("page"))
        log_page = Paginator(audit_logs_all, 10) \
            .get_page(request.GET.get("log_page"))

        # ---- Fixed-height dashboard card slices (top-N, sorted) ----
        # Card data is decoupled from the paginated tables above so paging
        # one card never reorders another.
        workload_rows, workload_unassigned = _workload_rows(teachers)
        workload_top = workload_rows[:5]

        # Newest eight learners with fee state + rank come from a 30 s
        # cache: three queries (students, invoices, ranks) become zero.
        students_card = _dashboard_student_cards(school)

        activity_card = list(audit_logs_all[:8])

        # =========================================================
        # FILTERS + CACHED ANALYTICS
        # =========================================================
        analytics_by_class = request.GET.get("analytics_class_id")
        analytics_by_subject = request.GET.get("analytics_subject_id")
        stats = _dashboard_analytics(
            school, analytics_by_class, analytics_by_subject)
        


        week_days = _weekday_list(date.today(), 5)

        # Weekly grid decoupled from the Student Matrix: its own top-8 by
        # attendance rate over the shown weekdays (grouped SQL ranking).
        weekly_top = _weekly_top_rows(school, week_days, limit=8)
        attendance_lookup = {
            row["student"].id: {d: cell for d, cell in zip(week_days, row["cells"])}
            for row in weekly_top
        }
        weekly_students = [row["student"] for row in weekly_top]

        # A saved payment key that cannot be decrypted hides that rail from
        # the pay page. Say it here, before the school tries to pay. SMS keys
        # are not payment rails, so they stay on the Control Tower page.
        from .integration_health import (
            ISSUE_KCB, ISSUE_PAYMENT, unreadable_secrets,
        )

        payment_issues = [
            issue for issue in unreadable_secrets()
            if issue["key"] in (ISSUE_PAYMENT, ISSUE_KCB)]

        return render(request, "results/school_admin_dashboard.html", {
            "teachers": teachers,
            "students": students,
            "exams": exams,
            "results": results,
            "tuition_entitlement": tuition_entitlement,
            "payment_issues": payment_issues,

            "attendance_lookup": attendance_lookup,
            "week_days_display": week_days,
            "weekly_students": weekly_students,

            "workload_rows": workload_rows,
            "workload_top": workload_top,
            "workload_unassigned": workload_unassigned,
            "students_card": students_card,
            "perm_summary": perm_summary,
            "activity_card": activity_card,

            "teacher_records": teacher_records,
            "audit_logs": log_page,

            "students_page": students_page,
            "log_page": log_page,

            "pending_approvals": pending_approvals,
            "checked_results": checked_results,
            "approved_results": approved_results,
            "total_students": stats["student_count"],
            "subscription": subscription_info,
            "import_formats": IMPORT_FORMATS,
            "report_classes": report_classes,
            "report_streams": report_streams,
            "report_terms": report_terms,

            # Cached aggregate block (one entry per dashboard KPI/chart).
            **stats,
        })

    # =========================================================
    # TEACHER DASHBOARD
    # =========================================================
    elif hasattr(user, "role") and user.role == "teacher":

        teacher = get_object_or_404(Teacher, email=user.email)
        school = teacher.school
        students = Student.objects.filter(school=school).select_related(
            "student_class", "student_class__stream")
        exams = Exam.objects.filter(school=school)

        results = Result.objects.filter(student__school=school)

        subject_qs = (
            results.values("subject__name").annotate(avg=Avg("marks"))
            .order_by("subject__name")  # deterministic: backend-independent order
        )
        exam_qs = (
            results.values("exam__name").annotate(avg=Avg("marks"))
            .order_by("exam__name")  # deterministic: backend-independent order
        )
        overall_avg = results.aggregate(avg=Avg("marks"))["avg"] or 0

        today = date.today()

        present_count = Attendance.objects.filter(
            student__school=school,
            date=today,
            status="Present"
        ).count()

        absent_count = Attendance.objects.filter(
            student__school=school,
            date=today,
            status="Absent"
        ).count()

        return redirect("teacher_dashboard")

        return render(request, "results/teacher_dashboard.html", {

            "teacher": teacher,
            "students": students,
            "exams": exams,
            "results": results,

            "subject_labels_json": json.dumps([i["subject__name"] for i in subject_qs]),
            "subject_scores_json": json.dumps([float(i["avg"] or 0) for i in subject_qs]),

            "exam_labels_json": json.dumps([i["exam__name"] for i in exam_qs]),
            "exam_scores_json": json.dumps([float(i["avg"] or 0) for i in exam_qs]),

            "present_count": present_count,
            "absent_count": absent_count,
        })

    # =========================================================
    # FALLBACK
    # =========================================================
    if getattr(user, "role", "") in ("ceo", "super_admin"):
        # Tower-role users (without superuser flag) belong in the Control
        # Tower; /dashboard/ has no school context for them.
        return redirect("ceo_dashboard")
    if getattr(user, "role", "") == "student":
        return redirect("student_dashboard")
    if getattr(user, "role", "") == "parent":
        return redirect("parent_dashboard")
    return redirect("dashboard")


@login_required
def teacher_dashboard(request):

    user = request.user

    # =========================
    # CHECK ROLE SAFELY
    # =========================
    if not hasattr(user, "role") or user.role != "teacher":
        return redirect("website:home")

    # =========================
    # GET TEACHER + SCHOOL (SAFE SOURCE OF TRUTH)
    # =========================
    teacher = get_object_or_404(Teacher, email=user.email)

    school = teacher.school  # 🔥 NEVER use request.user.school

    # =========================
    # CORE DATA
    # =========================
    students = Student.objects.filter(school=school)
    exams = Exam.objects.filter(school=school)
    results = Result.objects.filter(student__school=school)

    # =========================
    # SUBJECT PERFORMANCE CHART
    # =========================
    subject_qs = results.values("subject__name").annotate(avg_marks=Avg("marks"))

    subject_labels = [
        item["subject__name"] or "Unknown" for item in subject_qs
    ]
    subject_scores = [
        float(item["avg_marks"] or 0) for item in subject_qs
    ]

    # =========================
    # EXAM PERFORMANCE CHART
    # =========================
    exam_qs = results.values("exam__name").annotate(avg_marks=Avg("marks"))

    exam_labels = [
        item["exam__name"] or "Unknown" for item in exam_qs
    ]
    exam_scores = [
        float(item["avg_marks"] or 0) for item in exam_qs
    ]

    # =========================
    # TOP STUDENTS
    # =========================
    top_qs = results.values("student__name").annotate(
        avg_marks=Avg("marks")
    ).order_by("-avg_marks")[:10]

    top_labels = [i["student__name"] for i in top_qs]
    top_scores = [float(i["avg_marks"] or 0) for i in top_qs]

    # =========================
    # WEAK STUDENTS
    # =========================
    weak_qs = results.values("student__name").annotate(
        avg_marks=Avg("marks")
    ).order_by("avg_marks")[:10]

    weak_labels = [i["student__name"] for i in weak_qs]
    weak_scores = [float(i["avg_marks"] or 0) for i in weak_qs]

    # =========================
    # ATTENDANCE (TODAY)
    # =========================
    today = date.today()

    present_count = Attendance.objects.filter(
        student__school=school,
        date=today,
        status="Present"
    ).count()

    absent_count = Attendance.objects.filter(
        student__school=school,
        date=today,
        status="Absent"
    ).count()

    # =========================
    # FINAL RENDER
    # =========================
    return redirect("teacher_dashboard")

    return render(request, "results/teacher_dashboard.html", {
        "teacher": teacher,
        "students": students,
        "exams": exams,
        "results": results,

        # charts (IMPORTANT)
        "subject_labels_json": json.dumps(subject_labels),
        "subject_scores_json": json.dumps(subject_scores),

        "exam_labels_json": json.dumps(exam_labels),
        "exam_scores_json": json.dumps(exam_scores),

        "top_labels_json": json.dumps(top_labels),
        "top_scores_json": json.dumps(top_scores),

        "weak_labels_json": json.dumps(weak_labels),
        "weak_scores_json": json.dumps(weak_scores),

        # stats
        "total_students": students.count(),
        "present_count": present_count,
        "absent_count": absent_count,
    })

@login_required
@require_perm("can_mark_attendance")
def mark_attendance(request):
    school = request.user.school
    classes = SchoolClass.objects.filter(school=school)

    class_id = request.GET.get("class_id") or request.POST.get("class_id")
    selected_class = None
    students = []

    if class_id:
        selected_class = get_object_or_404(SchoolClass, id=class_id, school=school)
        students = Student.objects.filter(student_class=selected_class)

    # ✅ Correct usage of date and timedelta
    today = date.today()
    start_of_week = today - timedelta(days=today.weekday())
    week_days = [start_of_week + timedelta(days=i) for i in range(5)]

    if request.method == "POST" and selected_class:
        for student in students:
            status = request.POST.get(f"status_{student.id}")
            if status:
                normalized_status = "Present" if status.lower() == "present" else "Absent"
                Attendance.objects.update_or_create(
                    student=student,
                    date=today,
                    defaults={
                        "status": normalized_status,
                        "updated_by": request.user   # ✅ track who updated
                    }
                )
        messages.success(request, "Attendance updated successfully.")

        if request.user.role == "teacher":
            return redirect("teacher_dashboard")
        elif is_school_admin(request.user):
            return redirect("dashboard")
        return redirect("website:home")

    # Build weekly attendance lookup
    attendance_lookup = {}
    for student in students:
        records = Attendance.objects.filter(student=student, date__in=week_days)
        student_attendance = {rec.date: rec.status for rec in records}
        attendance_lookup[student.id] = student_attendance

    return render(request, "results/mark_attendance.html", {
        "classes": classes,
        "selected_class": class_id,
        "students": students,
        "week_days": week_days,
        "attendance_lookup": attendance_lookup,
    })




@login_required
@require_perm("can_upload_marks")
def upload_marks(request):
    if request.method == "POST":
        from .audit import log_event, EVENT_TYPE_UPLOAD
        log_event(request.user, getattr(request.user, "school", None),
                  "Uploaded marks (Excel import)",
                  action_type=EVENT_TYPE_UPLOAD, module="academic_hub",
                  model_name="Result", request=request)

    school = get_school(request.user)
    gsys_upload = grading.get_active_system(school)

    # Active exams for this school, newest first
    active_exams = Exam.objects.filter(
        is_active=True,
        school=school
    ).select_related("term").order_by("-year", "name") if school else Exam.objects.none()

    if request.method == "POST":

        confirmed = request.POST.get("confirmed") == "yes"

        if confirmed:
            # ── Retrieve file bytes stored in session ──
            stored = request.session.pop("pending_upload", None)
            if not stored:
                messages.error(request, "Session expired. Please upload the file again.")
                return redirect("upload_marks")
            file_bytes = base64.b64decode(stored["file_bytes"])
            exam_id = stored["exam_id"]
            class_id = stored.get("class_id", "")
            stream_id = stored.get("stream_id", "")
            original_filename = stored.get("filename") or "marks_upload.xlsx"
        else:
            file = request.FILES.get("marks_file")
            exam_id = request.POST.get("exam_id", "").strip()
            class_id = request.POST.get("class_id", "").strip()
            stream_id = request.POST.get("stream_id", "").strip()

            if not file:
                messages.error(request, "No file selected.")
                return redirect("upload_marks")

            if not exam_id:
                messages.error(request, "Please select an exam before uploading.")
                return redirect("upload_marks")

            file_bytes = file.read()
            original_filename = file.name or "marks_upload.xlsx"

        # Optional class scope: when provided, student-name matching is
        # restricted to this class (tenant-safe), so identical names in
        # different classes can never collide.
        scope_class = None
        if class_id:
            scope_class = SchoolClass.objects.filter(
                pk=class_id, school=school
            ).first()
            if scope_class is None:
                messages.error(request, "Selected class is invalid.")
                return redirect("upload_marks")

        # Optional stream scope: used when a stream is picked without a
        # specific class — matching is restricted to all classes in it.
        scope_stream = None
        if stream_id and scope_class is None:
            scope_stream = Stream.objects.filter(
                pk=stream_id, school=school
            ).first()
            if scope_stream is None:
                messages.error(request, "Selected stream is invalid.")
                return redirect("upload_marks")

        # Snapshot of the import scope for the persistent upload history.
        if scope_class is not None:
            scope_label = f"Class: {scope_class.name}"
        elif scope_stream is not None:
            scope_label = f"Stream: {scope_stream.name}"
        else:
            scope_label = "Whole school"

        # =====================================================
        # RESOLVE EXAM
        # =====================================================
        try:
            exam = Exam.objects.get(pk=exam_id, is_active=True, school=school)
        except Exam.DoesNotExist:
            messages.error(request, "Selected exam is invalid or not active.")
            return redirect("upload_marks")

        # =====================================================
        # CONFIRMATION CHECK (first submission only)
        # =====================================================
        if not confirmed:
            existing_count = Result.objects.filter(exam=exam).count()
            if existing_count > 0:
                request.session["pending_upload"] = {
                    "file_bytes": base64.b64encode(file_bytes).decode("utf-8"),
                    "filename": original_filename,
                    "exam_id": exam_id,
                    "class_id": class_id,
                    "stream_id": stream_id,
                }
                return render(request, "results/upload_marks_confirm.html", {
                    "exam": exam,
                    "existing_count": existing_count,
                })

        try:

            wb = openpyxl.load_workbook(io.BytesIO(file_bytes))
            ws = wb.active

            headers = [
                str(cell.value).strip() if cell.value else ""
                for cell in ws[1]
            ]

            normalized_headers = [
                h.strip().upper()
                for h in headers
            ]

            # =====================================================
            # VALIDATE EXCEL FORMAT
            # =====================================================
            if normalized_headers[0:2] != ["S/NO", "NAME"]:

                messages.error(
                    request,
                    "Excel must start with S/No and Name columns."
                )

                return redirect("upload_marks")

            subject_headers = headers[2:]

            saved_count = 0
            updated_count = 0
            skipped_count = 0

            unknown_students = []
            invalid_subjects = set()

            # Structured error log for the summary page
            error_log = []

            processed = []

            # =====================================================
            # LOOP THROUGH ROWS
            # =====================================================
            for row_num, row in enumerate(
                ws.iter_rows(min_row=2, values_only=True),
                start=2
            ):

                sno, name, *marks = row

                if not name:
                    continue

                # =================================================
                # NORMALIZE STUDENT NAME
                # =================================================
                normalized_name = (
                    str(name)
                    .replace("_", " ")
                    .strip()
                )

                student_qs = Student.objects.filter(school=school)
                if scope_class is not None:
                    student_qs = student_qs.filter(student_class=scope_class)
                elif scope_stream is not None:
                    student_qs = student_qs.filter(
                        student_class__stream=scope_stream)
                student = student_qs.filter(
                    name__iexact=normalized_name
                ).first()

                if not student:
                    student = student_qs.filter(
                        name__icontains=normalized_name
                    ).first()

                if not student:
                    unknown_students.append(normalized_name)
                    error_log.append({
                        "row": row_num,
                        "student": normalized_name,
                        "subject": "—",
                        "mark": "—",
                        "reason": "Student not found in the system",
                    })
                    continue

                total_marks = 0
                total_points = 0
                subject_results = []

                # =================================================
                # SUBJECT LOOP
                # =================================================
                for subj_name, mark in zip(subject_headers, marks):

                    if not subj_name:
                        continue

                    normalized_subject = str(subj_name).strip()

                    subject = Subject.objects.filter(
                        name__iexact=normalized_subject, school=school
                    ).first()

                    if not subject:
                        invalid_subjects.add(normalized_subject)
                        error_log.append({
                            "row": row_num,
                            "student": normalized_name,
                            "subject": normalized_subject,
                            "mark": mark if mark not in (None, "") else "—",
                            "reason": "Subject not found in the system",
                        })
                        continue

                    # =============================================
                    # CLEAN MARKS
                    # =============================================
                    try:
                        mark_val = (
                            float(mark)
                            if mark not in (None, "")
                            else 0.0
                        )
                    except Exception:
                        mark_val = 0.0
                        error_log.append({
                            "row": row_num,
                            "student": normalized_name,
                            "subject": normalized_subject,
                            "mark": mark,
                            "reason": "Non-numeric mark value — defaulted to 0",
                        })

                    # =============================================
                    # VALIDATE AGAINST MAX SCORE
                    # =============================================
                    if mark_val > exam.max_score:
                        error_log.append({
                            "row": row_num,
                            "student": normalized_name,
                            "subject": normalized_subject,
                            "mark": mark_val,
                            "reason": (
                                f"Mark {mark_val} exceeds exam maximum "
                                f"({exam.max_score}) — entry skipped"
                            ),
                        })
                        skipped_count += 1
                        continue

                    # =============================================
                    # DUPLICATE CHECK
                    # =============================================
                    existing = Result.objects.filter(
                        student=student,
                        subject=subject,
                        exam=exam,
                    ).first()

                    if existing:
                        # Log it as a duplicate (will be updated)
                        error_log.append({
                            "row": row_num,
                            "student": normalized_name,
                            "subject": normalized_subject,
                            "mark": mark_val,
                            "reason": (
                                f"Duplicate — existing mark ({existing.marks}) "
                                "overwritten"
                            ),
                        })

                    # =============================================
                    # SAVE RESULT
                    # =============================================
                    result, created = Result.objects.update_or_create(

                        student=student,
                        subject=subject,
                        exam=exam,

                        defaults={
                            "marks": mark_val,
                            "exam_date": getattr(
                                exam, "date", timezone.now().date()
                            ),
                            "school": (
                                getattr(student, "school", None)
                                or school
                            ),
                            "submitted_by": request.user,
                            "is_submitted": True,
                            # Snapshot: remember which grading system was
                            # active when this mark was recorded.
                            "grading_system": gsys_upload,
                        }
                    )

                    # =============================================
                    # COUNTS
                    # =============================================
                    if created:
                        saved_count += 1
                    else:
                        updated_count += 1
                        # Approval safety net: the post_save signal only
                        # fires on CREATE, so an overwritten mark would
                        # otherwise bypass the approval queue.
                        #   - no approval row      -> create one (pending)
                        #   - mark value changed   -> reset to pending so
    #                             the new value is re-reviewed
                        #   - mark value unchanged -> keep the decision
                        try:
                            mark_changed = (
                                existing is not None
                                and float(existing.marks or 0)
                                != float(result.marks or 0)
                            )
                        except Exception:
                            mark_changed = False
                        approval_row = ResultApproval.objects.filter(
                            result=result
                        ).first()
                        if approval_row is None:
                            ResultApproval.objects.create(
                                result=result,
                                submitted_by=request.user,
                                status="pending",
                            )
                        elif mark_changed and approval_row.status != "pending":
                            approval_row.status = "pending"
                            approval_row.approved_by = None
                            approval_row.checked_by = None
                            approval_row.approved_at = None
                            approval_row.remarks = ""
                            approval_row.save()

                    # =============================================
                    # PERFORMANCE
                    # =============================================
                    g = grading.calculate_grade(mark_val, grading_system=gsys_upload)
                    pl = g["grade_code"]
                    points = g["points"]

                    total_marks += mark_val
                    total_points += points

                    subject_results.append({
                        "subject": normalized_subject,
                        "mark": mark_val,
                        "pl": pl,
                    })

                # =================================================
                # OVERALL PERFORMANCE
                # =================================================
                # Grand PL = combined level of the subjects the student
                # actually sat: average their points and map back to the
                # band carrying that point value.
                grand_pl = ""
                if subject_results:
                    avg_points = total_points / len(subject_results)
                    legend_rows = sorted(
                        grading.grading_legend(grading_system=gsys_upload),
                        key=lambda item: -item["points"],
                    )
                    for item in legend_rows:
                        if item["points"] <= avg_points:
                            grand_pl = item["grade_code"]
                            break
                    if not grand_pl and legend_rows:
                        grand_pl = legend_rows[-1]["grade_code"]

                processed.append({
                    "student": normalized_name,
                    "subjects": subject_results,
                    "total_marks": total_marks,
                    "total_points": total_points,
                    "grand_pl": grand_pl,
                })

            # =====================================================
            # SUCCESS / ERROR MESSAGES
            # =====================================================
            if saved_count > 0 or updated_count > 0:
                messages.success(
                    request,
                    f"{saved_count} new results uploaded and "
                    f"{updated_count} results updated successfully "
                    f"for {len(processed)} students."
                )
            else:
                messages.error(
                    request,
                    "No marks were saved. "
                    "Please check student names and mark values."
                )

            if unknown_students:
                messages.warning(
                    request,
                    "Unknown students skipped: "
                    + ", ".join(unknown_students)
                )

            if invalid_subjects:
                messages.warning(
                    request,
                    "Invalid subject headers: "
                    + ", ".join(invalid_subjects)
                )

            if skipped_count:
                messages.warning(
                    request,
                    f"{skipped_count} mark(s) skipped — exceeded exam "
                    f"maximum score of {exam.max_score}."
                )

            # =====================================================
            # PERSISTENT UPLOAD RECORD + SUMMARY PAGE
            # =====================================================
            # The session only survives this browser session; system
            # administration needs to see who uploaded what, when, with the
            # original workbook available for preview/download afterwards.
            upload_record = None
            try:
                import os as _os
                from django.core.files.base import ContentFile

                upload_record = ResultUpload.objects.create(
                    school=school,
                    exam=exam,
                    exam_name=exam.name,
                    uploaded_by=request.user,
                    original_filename=_os.path.basename(original_filename),
                    file=ContentFile(
                        file_bytes,
                        name=_os.path.basename(original_filename) or "marks_upload.xlsx",
                    ),
                    scope_label=scope_label,
                    subject_headers=list(subject_headers),
                    results=processed,
                    error_log=error_log,
                    saved_count=saved_count,
                    updated_count=updated_count,
                    skipped_count=skipped_count,
                )
            except Exception:
                # A storage failure must never hide the marks that were just
                # saved; the summary still renders from the in-memory result.
                upload_record = None

            recent_uploads = ResultUpload.objects.filter(
                school=school
            ).select_related("uploaded_by", "exam")[:20]

            return render(
                request,
                "results/upload_summary.html",
                {
                    "results": processed,
                    "subject_headers": subject_headers,
                    "saved_count": saved_count,
                    "updated_count": updated_count,
                    "skipped_count": skipped_count,
                    "error_log": error_log,
                    "exam": exam,
                    "upload": upload_record,
                    "recent_uploads": recent_uploads,
                }
            )

        except Exception as e:

            messages.error(
                request,
                f"Upload failed: {str(e)}"
            )

            return redirect("upload_marks")

    # =========================================================
    # GET REQUEST
    # =========================================================
    subjects = Subject.objects.values_list("name", flat=True)
    classes = (
        SchoolClass.objects.filter(school=school).select_related("stream").order_by("name")
        if school else SchoolClass.objects.none()
    )
    streams = (
        Stream.objects.filter(school=school).order_by("name")
        if school else Stream.objects.none()
    )

    return render(
        request,
        "results/upload_marks.html",
        {
            "subjects": subjects,
            "active_exams": active_exams,
            "classes": classes,
            "streams": streams,
        }
    )


@login_required
def download_marks_template(request):
    from .audit import log_event, EVENT_TYPE_DOWNLOAD
    log_event(request.user, getattr(request.user, "school", None),
              "Downloaded marks upload template",
              action_type=EVENT_TYPE_DOWNLOAD, module="academic_hub",
              model_name="MarkTemplate", request=request)
    """Return a pre-built .xlsx marks template for the selected exam."""

    school = get_school(request.user)
    exam_id = request.GET.get("exam_id", "").strip()

    if not exam_id:
        messages.error(request, "Please select an exam first.")
        return redirect("upload_marks")

    try:
        exam = Exam.objects.get(pk=exam_id, school=school)
    except Exam.DoesNotExist:
        messages.error(request, "Exam not found.")
        return redirect("upload_marks")

    # Fetch subjects for this school, ordered by name
    subject_names = list(
        Subject.objects.filter(school=school).order_by("name").values_list("name", flat=True)
    )

    # Build workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Marks"

    # ── Header row ──
    headers = ["S/No", "Name"] + subject_names
    ws.append(headers)

    # Style header row: bold + yellow fill
    from openpyxl.styles import Font, PatternFill, Alignment
    header_fill = PatternFill(start_color="FFD700", end_color="FFD700", fill_type="solid")
    header_font = Font(bold=True)
    for col_idx, _ in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    # ── Sample rows ──
    sample_students = [
        ("1", "John Doe"),
        ("2", "Jane Smith"),
        ("3", "Sample Student"),
    ]
    for sno, name in sample_students:
        row = [sno, name] + ["" for _ in subject_names]
        ws.append(row)

    # Auto-fit column widths (approximate)
    for col in ws.columns:
        max_len = max((len(str(cell.value or "")) for cell in col), default=8)
        ws.column_dimensions[col[0].column_letter].width = max(max_len + 4, 10)

    # ── Build response ──
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    safe_exam_name = exam.name.replace(" ", "_").replace("/", "-")
    filename = f"marks_template_{safe_exam_name}.xlsx"

    response = HttpResponse(
        output.read(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_perm("can_upload_marks")
def add_result_admin(request):
    form = ResultForm(request.POST or None, school=request.user.school)

    if form.is_valid():
        result = form.save(commit=False)

        # FIX 1: assign school properly
        result.school = request.user.school

        # IMPORTANT: ensure student belongs to same school
        result.student = Student.objects.get(
            id=result.student.id,
            school=request.user.school
        )

        # =====================================
        # MAX SCORE VALIDATION
        # =====================================
        if result.exam and result.marks is not None:
            try:
                mark_val = float(result.marks)
            except (ValueError, TypeError):
                mark_val = None

            if mark_val is not None and mark_val > result.exam.max_score:
                messages.error(
                    request,
                    f"Mark {mark_val} exceeds the maximum allowed score "
                    f"({result.exam.max_score}) for this exam. Please correct it."
                )
                return render(request, "results/add_result.html", {"form": form})

        # Grading snapshot: record the school's active system with the mark.
        if not result.grading_system_id:
            result.grading_system = grading.get_active_system(result.school)

        result.save()

        return redirect("result_list")

    return render(request, "results/add_result.html", {"form": form})

from openpyxl import Workbook
from openpyxl.styles import Font


@login_required
def export_results_excel(request):
    """Export Results now uses the Academic Performance report format (the
    report in the top Reports dropdown): every school subject with its
    performance level, Total Marks, Total Points and Grand PL, students
    ranked by Total Points. Same calculations, same exam filter."""
    if request.method != "POST":
        return redirect("export_selection_page")

    exam_id = request.POST.get("exam")
    if not exam_id:
        return redirect("export_selection_page")

    # Resolve the caller's school (teachers are linked via email)
    if request.user.role == "teacher":
        teacher = get_object_or_404(Teacher, email=request.user.email)
        school = teacher.school
    else:
        school = request.user.school

    exam = get_object_or_404(Exam, id=exam_id, school=school)

    # Optional roster filters from the Export Results tab.
    class_id = request.POST.get("class") or ""
    stream_id = request.POST.get("stream") or ""

    from .report_exports import _collect_academic, _excel_response
    title, headers, rows, extra = _collect_academic(
        school, exam, class_id=class_id or None, stream_id=stream_id or None
    )
    return _excel_response(
        title, headers, rows,
        f"{exam.name}_results",
        school=school,
        subtitle=extra.get("exam_name", ""),
    )



@login_required
def update_teacher_permissions(request, teacher_id):
    teacher = get_object_or_404(Teacher, pk=teacher_id, school=request.user.school)

    if request.method == "POST":
        # Example: toggle is_staff or assign roles
        teacher.user.is_staff = request.POST.get("is_staff") == "on"
        teacher.user.save()
        messages.success(request, f"Permissions updated for {teacher.full_name}.")
        return redirect("teacher_list")

    return render(request, "results/update_teacher_permissions.html", {"teacher": teacher})




@login_required
def export_selection_page(request):
    user = request.user
    is_control = bool(
        user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")
    )
    school_id = getattr(user, "school_id", None)
    if is_control:
        exams = Exam.objects.all()
    elif school_id:
        exams = Exam.objects.filter(school_id=school_id)
    else:
        exams = Exam.objects.none()
    return render(request, "results/export_selection.html", {"exams": exams})
@login_required
@require_perm("can_export_results")
def export_results_pdf(request):
    """Export Results now uses the Academic Performance report format - the
    same report available in the top Reports dropdown (exam filter + PDF)."""
    exam_id = request.POST.get("exam") or request.GET.get("exam")
    if not exam_id:
        return redirect("export_selection_page")

    school = get_object_or_404(School, id=request.user.school.id)
    exam = get_object_or_404(Exam, id=exam_id, school=school)

    # Optional roster filters from the Export Results tab.
    class_id = request.POST.get("class") or request.GET.get("class") or ""
    stream_id = request.POST.get("stream") or request.GET.get("stream") or ""

    from .report_exports import _collect_academic, _pdf_response
    title, headers, rows, extra = _collect_academic(
        school, exam, class_id=class_id or None, stream_id=stream_id or None
    )
    return _pdf_response(
        request, title, headers, rows,
        f"{exam.name}_results",
        school=school,
        subtitle=extra.get("exam_name", ""),
    )



@login_required
def school_admin_dashboard(request):
    school = request.user.school

    # Standalone tuition centres run inside the Tuition Room — the full
    # School Admin Dashboard is not part of their product (spec §11).
    if getattr(school, "tenant_mode", "full_school") == "tuition_only":
        return redirect("tuition_dashboard")

    # Tuition Management entitlement drives the sidebar entry: entitled
    # schools get the button, everyone else gets a locked entry that opens
    # the explanation page (server-side check — the template never decides).
    from .tuition_auth import entitlement_for as _tuition_entitlement_for
    tuition_entitlement = _tuition_entitlement_for(school)

    students = Student.objects.filter(school=school)

    # Include exams linked to this school
    exams = Exam.objects.filter(school=school)
    # Class/stream filter options for the Quick Report Export dialog.
    report_classes = SchoolClass.objects.filter(school=school).order_by("name")
    report_streams = Stream.objects.filter(school=school).order_by("name")

    # Build weekdays (Monday–Friday of current week)
    today = date.today()
    start_of_week = today - datetime.timedelta(days=today.weekday())  # Monday
    week_days = [start_of_week + datetime.timedelta(days=i) for i in range(5)]

    # Build attendance lookup for weekly overview.
    # One window query for the whole school instead of one query per learner:
    # the old loop cost a query for every student on the register.
    attendance_lookup = {}
    for student_id, day, status in (
            Attendance.objects
            .filter(student__school=school, date__in=week_days)
            .values_list("student_id", "date", "status")):
        attendance_lookup.setdefault(student_id, {})[day] = status

    return render(request, "results/school_admin_dashboard.html", {
        "students": students,
        "exams": exams,
        "report_classes": report_classes,
        "report_streams": report_streams,  # <-- now available in template
        "week_days": week_days,
        "attendance_lookup": attendance_lookup,
        "tuition_entitlement": tuition_entitlement,
    })

@login_required
def bulk_update_teacher_permissions(request):
    """Bulk-save permissions for teachers (kind 't') and staff (kind 's').

Curriculum Intelligence flags are admin-only grants: they are only applied
when the requester is a CEO/superuser/school admin, so users can never
grant themselves curriculum access from a crafted POST.
"""
    grant_curriculum = request.user.is_superuser or request.user.role in ("ceo", "admin")
    if request.method == "POST":
        school = request.user.school
        # The dashboard table is paginated, so only the rows visible on the
        # posted page have checkboxes in request.POST. Save ONLY those rows —
        # updating every teacher/staff in the school would silently clear the
        # permissions of everyone on other pages (absent checkbox == False).
        def _posted_ids(kind):
            ids = set()
            for key in request.POST:
                matched = False
                for prefix, _field in _PERM_FIELDS:
                    us = f"{prefix}_{kind}_"
                    lg = f"{prefix}_{kind}"
                    if key.startswith(us):
                        tail = key[len(us):]
                    elif key.startswith(lg):
                        tail = key[len(lg):]
                    else:
                        continue
                    if tail.isdigit():
                        ids.add(int(tail))
                    matched = True
                    break
                if not matched:
                    # Curriculum flags live outside _PERM_FIELDS (admin-only
                    # grants) but still identify a posted row - a page where
                    # the admin ticked ONLY Curriculum must still save.
                    for cprefix in (f"curriculum_{kind}_",
                                    f"curriculum_manage_{kind}_"):
                        if key.startswith(cprefix):
                            tail = key[len(cprefix):]
                            if tail.isdigit():
                                ids.add(int(tail))
                            break
            return ids

        teacher_ids = _posted_ids("t")
        staff_ids = _posted_ids("s")

        for teacher in Teacher.objects.filter(school=school, pk__in=teacher_ids):
            perm = teacher.teacherpermission
            _set_perm_fields(perm, teacher.id, request.POST, kind="t")
            if grant_curriculum:
                perm.can_access_curriculum = f"curriculum_t_{teacher.id}" in request.POST
                perm.can_manage_curriculum = f"curriculum_manage_t_{teacher.id}" in request.POST
            perm.save()
        for staff_rec in StaffRecord.objects.filter(school=school, pk__in=staff_ids):
            perm, _ = StaffPermission.objects.get_or_create(staff=staff_rec)
            _set_perm_fields(perm, staff_rec.id, request.POST, kind="s")
            if grant_curriculum:
                perm.can_access_curriculum = f"curriculum_s_{staff_rec.id}" in request.POST
                perm.can_manage_curriculum = f"curriculum_manage_s_{staff_rec.id}" in request.POST
            perm.save()
        messages.success(request, "Staff & teacher permissions updated.")
        _next = request.POST.get("next") or request.GET.get("next")
        if _next and url_has_allowed_host_and_scheme(
                _next, allowed_hosts={request.get_host()}):
            return redirect(_next)
        return redirect("school_admin_dashboard")
    return redirect("school_admin_dashboard")


bulk_update_staff_permissions = bulk_update_teacher_permissions

from django.db.models import F

@desk_required("finance")
def fee_report(request):
    is_control = request.user.role == "ceo" or request.user.is_superuser
    if is_control:
        students = Student.objects.select_related("school").all().order_by("name")
    else:
        students = Student.objects.filter(school=request.user.school).order_by("name")

    # Filters
    student_id = request.GET.get("student_id", "")
    student_name = request.GET.get("student_name", "")
    school_id = request.GET.get("school_id", "")

    if student_id:
        students = students.filter(student_id__icontains=student_id)
    if student_name:
        students = students.filter(name__icontains=student_name)
    if school_id:
        students = students.filter(school_id=school_id)

    from decimal import Decimal as _D
    for s in students:
        due = s.total_invoiced
        paid = s.total_paid
        s.fee_due = due
        s.fee_paid = paid
        # A transfer credit can be more than the bills raised at the new
        # campus. The learner never owes a negative amount: clamp at zero
        # so a covered term shows as cleared, not in credit.
        s.pending = max(due - paid, _D("0"))

    context = {
        "students": students,
        "student_id": student_id,
        "student_name": student_name,
        "school_id": school_id,
        # A school user sees only its own school in the filter; the platform
        # directory of school names belongs to Control Tower.
        "schools": (
            School.objects.all() if is_control
            else School.objects.filter(pk=request.user.school_id)
        ),
    }
    return render(request, "results/fee_report.html", context)



@login_required
@require_perm("can_view_exam_results")
def exam_history(request):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    school = get_school(request.user)

    # ── Only approved results (have a ResultApproval with status='approved') ──
    approved_result_ids = ResultApproval.objects.filter(
        status="approved"
    ).values_list("result_id", flat=True)

    base_qs_kwargs = dict(
        select_related_fields=[
            "student",
            "student__student_class",
            "student__student_class__stream",
            "student__school",
            "exam",
            "exam__term",
            "subject",
            "submitted_by",
        ]
    )

    is_ceo = request.user.role == "ceo" or request.user.is_superuser

    if is_ceo:
        exam_results = (
            Result.objects.filter(id__in=approved_result_ids)
            .select_related(*base_qs_kwargs["select_related_fields"])
            .order_by("-exam__year", "-exam_date",
                      "student__student_class__name", "student__name")
        )
        classes  = SchoolClass.objects.all().order_by("name")
        streams  = Stream.objects.all().order_by("name")
        exams    = Exam.objects.all().select_related("term").order_by("-year", "name")
        subjects = Subject.objects.all().order_by("name")
        schools  = School.objects.all().order_by("name")
    else:
        exam_results = (
            Result.objects.filter(
                id__in=approved_result_ids,
                student__school=school,
            )
            .select_related(*base_qs_kwargs["select_related_fields"])
            .order_by("-exam__year", "-exam_date",
                      "student__student_class__name", "student__name")
        )
        classes  = SchoolClass.objects.filter(school=school).order_by("name")
        streams  = Stream.objects.filter(school=school).order_by("name")
        exams    = Exam.objects.filter(school=school).select_related("term").order_by("-year", "name")
        subjects = Subject.objects.filter(school=school).order_by("name")
        # Never hand a tenant the platform-wide school list.
        schools  = School.objects.filter(pk=school.pk).order_by("name") if school else School.objects.none()

    # ── Filters ────────────────────────────────────────────────────────────
    student_name = request.GET.get("student_name", "").strip()
    class_id     = request.GET.get("class_id",     "").strip()
    stream_id    = request.GET.get("stream_id",    "").strip()
    exam_id      = request.GET.get("exam_id",      "").strip()
    term_id      = request.GET.get("term_id",      "").strip()
    year         = request.GET.get("year",         "").strip()
    subject_id   = request.GET.get("subject_id",   "").strip()
    school_id    = request.GET.get("school_id",    "").strip()

    filters_active = any([
        student_name, class_id, stream_id, exam_id,
        term_id, year, subject_id, school_id,
    ])

    if student_name:
        exam_results = exam_results.filter(student__name__icontains=student_name)
    if class_id:
        exam_results = exam_results.filter(student__student_class_id=class_id)
    if stream_id:
        exam_results = exam_results.filter(student__student_class__stream_id=stream_id)
    if exam_id:
        exam_results = exam_results.filter(exam_id=exam_id)
    if term_id:
        exam_results = exam_results.filter(exam__term_id=term_id)
    if year:
        exam_results = exam_results.filter(exam__year=year)
    if subject_id:
        exam_results = exam_results.filter(subject_id=subject_id)
    if school_id and is_ceo:
        exam_results = exam_results.filter(student__school_id=school_id)

    # ── Paginate the full queryset (20 per page); never truncate the list ──
    total_count = exam_results.count()
    results_for_page = exam_results
    capped_at = None

    # ── Export to Excel ────────────────────────────────────────────────────
    if request.GET.get("export") == "excel":
        wb = Workbook()
        ws = wb.active
        ws.title = "Exam Results"
        ws.append([
            "#", "Student", "Class", "Stream", "Subject",
            "Marks", "Exam", "Term", "Year", "Submitted By", "Date",
        ])
        for idx, r in enumerate(results_for_page, start=1):
            cls    = r.student.student_class
            stream = cls.stream if cls else None
            ws.append([
                idx,
                r.student.name,
                cls.name if cls else "—",
                stream.name if stream else "—",
                r.subject.name,
                r.marks,
                r.exam.name,
                str(r.exam.term) if r.exam.term else "—",
                r.exam.year,
                (r.submitted_by.get_full_name() or r.submitted_by.username)
                    if r.submitted_by else "—",
                str(r.exam_date) if r.exam_date else "—",
            ])
        for col in ws.columns:
            max_len = max(
                (len(str(c.value)) for c in col if c.value), default=10
            )
            ws.column_dimensions[
                get_column_letter(col[0].column)
            ].width = min(max_len + 4, 40)

        from django.http import HttpResponse as _HR
        resp = _HR(
            content_type=(
                "application/vnd.openxmlformats-officedocument"
                ".spreadsheetml.sheet"
            )
        )
        resp["Content-Disposition"] = (
            'attachment; filename="exam_results.xlsx"'
        )
        wb.save(resp)
        return resp

    # ── Pagination ─────────────────────────────────────────────────────────
    paginator  = Paginator(results_for_page, 20)
    page_obj   = paginator.get_page(request.GET.get("page", 1))

    # This list is ordered by approval, so the approval date has to be on it.
    # It lives on ResultApproval, so attach it to the page's rows in one query.
    page_rows = list(page_obj)
    approval_dates = {
        result_id: approved_at or updated_at
        for result_id, approved_at, updated_at in ResultApproval.objects.filter(
            result_id__in=[r.id for r in page_rows], status="approved",
        ).values_list("result_id", "approved_at", "updated_at")
    }
    for row in page_rows:
        row.approved_at = approval_dates.get(row.id)
    page_obj.object_list = page_rows

    # Build a query string without 'page' and 'export' for pagination links
    _qp = request.GET.copy()
    _qp.pop("page",   None)
    _qp.pop("export", None)
    filter_qs = _qp.urlencode()  # e.g. "class_id=3&term_id=2"

    context = {
        "page_obj":       page_obj,
        "exam_results":   page_obj,
        "total_count":    total_count,
        "capped_at":      capped_at,
        "filters_active": filters_active,
        "filter_qs":      filter_qs,
        # filter echo-back
        "student_name": student_name,
        "class_id":     class_id,
        "stream_id":    stream_id,
        "exam_id":      exam_id,
        "term_id":      term_id,
        "year":         year,
        "subject_id":   subject_id,
        "school_id":    school_id,
        # dropdowns
        "terms": (
            Term.objects.all() if is_ceo
            else Term.objects.filter(school=school)
        ).order_by("name"),
        "schools":  schools,
        "classes":  classes,
        "streams":  streams,
        "exams":    exams,
        "subjects": subjects,
    }

    return render(request, "results/exam_history.html", context)


@login_required
@require_perm("can_view_teacher_records")
def teacher_history(request):
    from django.core.paginator import Paginator

    # CEO or superuser sees all schools; everyone else is tenant-locked
    is_control = request.user.role == "ceo" or request.user.is_superuser
    if is_control:
        teacher_records = Teacher.objects.select_related("school").all().order_by("full_name")
    else:
        teacher_records = Teacher.objects.filter(school=request.user.school).order_by("full_name")

    # Filters
    teacher_name = request.GET.get("teacher_name", "").strip()
    school_id = request.GET.get("school_id", "").strip()
    status = request.GET.get("status", "").strip()

    if teacher_name:
        teacher_records = teacher_records.filter(full_name__icontains=teacher_name)
    if school_id:
        teacher_records = teacher_records.filter(school_id=school_id)
    if status == "active":
        teacher_records = teacher_records.filter(date_left__isnull=True)
    elif status == "inactive":
        teacher_records = teacher_records.filter(date_left__isnull=False)

    # Stats (computed on the pre-pagination queryset)
    total_teachers = teacher_records.count()
    active_count = teacher_records.filter(date_left__isnull=True).count()
    inactive_count = teacher_records.filter(date_left__isnull=False).count()
    department_count = teacher_records.order_by().values("teacher_type").distinct().count()

    # Paginate 20 per page
    paginator = Paginator(teacher_records, 20)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)

    context = {
        "page_obj": page_obj,
        "total_teachers": total_teachers,
        "active_count": active_count,
        "inactive_count": inactive_count,
        "on_leave_count": 0,
        "department_count": department_count,
        "teacher_name": teacher_name,
        "school_id": school_id,
        "status": status,
        "schools": (
            School.objects.all() if is_control
            else School.objects.filter(pk=request.user.school_id)
        ),
    }
    return render(request, "results/teacher_history.html", context)

@login_required
@require_perm("can_view_attendance_records")
def attendance_list(request):
    from django.core.paginator import Paginator

    is_ceo = request.user.role == "ceo" or request.user.is_superuser

    base_qs = Attendance.objects.select_related(
        "student__school",
        "student__student_class__stream",
        "updated_by",
    )

    if is_ceo:
        records = base_qs.all().order_by("-date")
    else:
        records = base_qs.filter(student__school=request.user.school).order_by("-date")

    # ---------- Filters ----------
    student_id   = request.GET.get("student_id", "").strip()
    student_name = request.GET.get("student_name", "").strip()
    school_id    = request.GET.get("school_id", "").strip()
    class_id     = request.GET.get("class_id", "").strip()
    stream_id    = request.GET.get("stream_id", "").strip()
    date_from    = request.GET.get("date_from", "").strip()
    date_to      = request.GET.get("date_to", "").strip()
    status_filter = request.GET.get("status", "").strip()

    filters_active = any([student_id, student_name, school_id, class_id,
                          stream_id, date_from, date_to, status_filter])

    if student_id:
        records = records.filter(student__student_id__icontains=student_id)
    if student_name:
        records = records.filter(student__name__icontains=student_name)
    if school_id:
        records = records.filter(student__school_id=school_id)
    if class_id:
        records = records.filter(student__student_class_id=class_id)
    if stream_id:
        records = records.filter(student__student_class__stream_id=stream_id)
    if date_from:
        records = records.filter(date__gte=date_from)
    if date_to:
        records = records.filter(date__lte=date_to)
    if status_filter:
        records = records.filter(status=status_filter)

    # Default (no filters): cap at 200 most recent records
    if not filters_active:
        records = records[:200]

    total_count = len(records) if not filters_active else records.count()

    # Paginate 20 per page
    paginator = Paginator(records, 20)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)

    # Dropdown data for filters
    school_obj = None if is_ceo else request.user.school
    if is_ceo:
        classes = SchoolClass.objects.select_related("stream").all().order_by("name")
        streams = Stream.objects.all().order_by("name")
    else:
        classes = SchoolClass.objects.select_related("stream").filter(school=request.user.school).order_by("name")
        streams = Stream.objects.filter(school=request.user.school).order_by("name")

    # Filter streams by selected class if provided
    streams_for_class = []
    if class_id:
        try:
            sc = (SchoolClass.objects.get(pk=class_id)
                  if is_ceo else SchoolClass.objects.get(pk=class_id, school=request.user.school))
            if sc.stream:
                streams_for_class = [sc.stream]
        except SchoolClass.DoesNotExist:
            pass

    context = {
        "page_obj": page_obj,
        "total_count": total_count,
        "filters_active": filters_active,
        "student_id": student_id,
        "student_name": student_name,
        "school_id": school_id,
        "class_id": class_id,
        "stream_id": stream_id,
        "date_from": date_from,
        "date_to": date_to,
        "status_filter": status_filter,
        "schools": School.objects.all() if is_ceo else [],
        "classes": classes,
        "streams": streams,
        "is_ceo": is_ceo,
    }
    return render(request, "results/attendance_list.html", context)


@login_required
def attendance_list_excel(request):
    """Export attendance records (with applied filters) as .xlsx"""
    is_ceo = request.user.role == "ceo" or request.user.is_superuser

    base_qs = Attendance.objects.select_related(
        "student__school",
        "student__student_class__stream",
        "updated_by",
    )

    records = base_qs.all().order_by("-date") if is_ceo else \
              base_qs.filter(student__school=request.user.school).order_by("-date")

    student_id    = request.GET.get("student_id", "").strip()
    student_name  = request.GET.get("student_name", "").strip()
    school_id     = request.GET.get("school_id", "").strip()
    class_id      = request.GET.get("class_id", "").strip()
    stream_id     = request.GET.get("stream_id", "").strip()
    date_from     = request.GET.get("date_from", "").strip()
    date_to       = request.GET.get("date_to", "").strip()
    status_filter = request.GET.get("status", "").strip()

    if student_id:
        records = records.filter(student__student_id__icontains=student_id)
    if student_name:
        records = records.filter(student__name__icontains=student_name)
    if school_id:
        records = records.filter(student__school_id=school_id)
    if class_id:
        records = records.filter(student__student_class_id=class_id)
    if stream_id:
        records = records.filter(student__student_class__stream_id=stream_id)
    if date_from:
        records = records.filter(date__gte=date_from)
    if date_to:
        records = records.filter(date__lte=date_to)
    if status_filter:
        records = records.filter(status=status_filter)

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance Records"

    header_font  = Font(bold=True, color="FFFFFF")
    header_fill  = PatternFill("solid", fgColor="2B6CB0")
    center_align = Alignment(horizontal="center")

    headers = ["#", "Student Name", "Class", "Stream", "Status", "Teacher", "Date"]
    col_widths = [5, 25, 15, 15, 12, 25, 15]

    for col_idx, (h, w) in enumerate(zip(headers, col_widths), start=1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.font  = header_font
        cell.fill  = header_fill
        cell.alignment = center_align
        ws.column_dimensions[cell.column_letter].width = w

    for row_idx, rec in enumerate(records, start=2):
        cls_name    = rec.student.student_class.name if rec.student.student_class else ""
        stream_name = (rec.student.student_class.stream.name
                       if rec.student.student_class and rec.student.student_class.stream else "")
        teacher     = rec.updated_by.get_full_name() or rec.updated_by.username if rec.updated_by else ""
        ws.append([
            row_idx - 1,
            rec.student.name,
            cls_name,
            stream_name,
            rec.status,
            teacher,
            str(rec.date),
        ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    response = HttpResponse(
        output,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="attendance_records.xlsx"'
    return response


@login_required
def attendance_list_pdf(request):
    """Export attendance records (with applied filters) as PDF with school header."""
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image as RLImage
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    import os

    is_ceo = request.user.role == "ceo" or request.user.is_superuser

    base_qs = Attendance.objects.select_related(
        "student__school",
        "student__student_class__stream",
        "updated_by",
    )

    records = base_qs.all().order_by("-date") if is_ceo else \
              base_qs.filter(student__school=request.user.school).order_by("-date")

    student_id    = request.GET.get("student_id", "").strip()
    student_name  = request.GET.get("student_name", "").strip()
    school_id     = request.GET.get("school_id", "").strip()
    class_id      = request.GET.get("class_id", "").strip()
    stream_id     = request.GET.get("stream_id", "").strip()
    date_from     = request.GET.get("date_from", "").strip()
    date_to       = request.GET.get("date_to", "").strip()
    status_filter = request.GET.get("status", "").strip()

    if student_id:
        records = records.filter(student__student_id__icontains=student_id)
    if student_name:
        records = records.filter(student__name__icontains=student_name)
    if school_id:
        records = records.filter(student__school_id=school_id)
    if class_id:
        records = records.filter(student__student_class_id=class_id)
    if stream_id:
        records = records.filter(student__student_class__stream_id=stream_id)
    if date_from:
        records = records.filter(date__gte=date_from)
    if date_to:
        records = records.filter(date__lte=date_to)
    if status_filter:
        records = records.filter(status=status_filter)

    records = list(records)

    # Determine school context
    school_obj = None
    if not is_ceo and hasattr(request.user, "school"):
        school_obj = request.user.school
    elif school_id:
        try:
            school_obj = School.objects.get(pk=school_id)
        except School.DoesNotExist:
            pass

    # Summary counts
    total   = len(records)
    present = sum(1 for r in records if r.status == "Present")
    absent  = sum(1 for r in records if r.status == "Absent")
    late    = sum(1 for r in records if r.status == "Late")

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=1.5 * cm,
        leftMargin=1.5 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.5 * cm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("Title", parent=styles["Heading1"], fontSize=14,
                                 alignment=1, spaceAfter=4)
    sub_style   = ParagraphStyle("Sub",   parent=styles["Normal"],   fontSize=9,
                                 alignment=1, spaceAfter=2)
    small_style = ParagraphStyle("Small", parent=styles["Normal"],   fontSize=8, alignment=1)

    story = []

    # School logo
    if school_obj and school_obj.logo:
        logo_path = school_obj.logo.path
        if os.path.exists(logo_path):
            story.append(RLImage(logo_path, width=2.5 * cm, height=2.5 * cm))
            story.append(Spacer(1, 0.2 * cm))

    school_name = school_obj.name if school_obj else "All Schools"
    story.append(Paragraph(school_name, title_style))
    story.append(Paragraph("Attendance Records", title_style))

    # Filter summary line
    filter_parts = []
    if date_from:
        filter_parts.append(f"From: {date_from}")
    if date_to:
        filter_parts.append(f"To: {date_to}")
    if filter_parts:
        story.append(Paragraph("  |  ".join(filter_parts), sub_style))

    story.append(Paragraph(
        f"Total: {total}  |  Present: {present}  |  Absent: {absent}  |  Late: {late}",
        sub_style,
    ))
    story.append(Spacer(1, 0.5 * cm))

    # Table
    col_headers = ["#", "Student Name", "Class", "Stream", "Status", "Teacher", "Date"]
    data = [col_headers]

    for idx, rec in enumerate(records, start=1):
        cls_name    = rec.student.student_class.name if rec.student.student_class else ""
        stream_name = (rec.student.student_class.stream.name
                       if rec.student.student_class and rec.student.student_class.stream else "")
        teacher     = rec.updated_by.get_full_name() or rec.updated_by.username if rec.updated_by else ""
        data.append([
            str(idx),
            rec.student.name,
            cls_name,
            stream_name,
            rec.status,
            teacher,
            str(rec.date),
        ])

    col_widths_pdf = [1*cm, 5.5*cm, 3*cm, 3*cm, 2.5*cm, 5*cm, 3*cm]
    table = Table(data, colWidths=col_widths_pdf, repeatRows=1)

    table_style = TableStyle([
        ("BACKGROUND",  (0, 0), (-1, 0),  colors.HexColor("#2B6CB0")),
        ("TEXTCOLOR",   (0, 0), (-1, 0),  colors.white),
        ("FONTNAME",    (0, 0), (-1, 0),  "Helvetica-Bold"),
        ("FONTSIZE",    (0, 0), (-1, 0),  8),
        ("FONTSIZE",    (0, 1), (-1, -1), 7),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EBF4FF")]),
        ("GRID",        (0, 0), (-1, -1), 0.4, colors.grey),
        ("VALIGN",      (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN",       (0, 0), (0,  -1), "CENTER"),
        ("ALIGN",       (4, 0), (4,  -1), "CENTER"),
        ("ALIGN",       (6, 0), (6,  -1), "CENTER"),
        ("TOPPADDING",  (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ])

    # Colour-code status rows
    for row_idx, rec in enumerate(records, start=1):
        if rec.status == "Present":
            table_style.add("BACKGROUND", (4, row_idx), (4, row_idx), colors.HexColor("#C6F6D5"))
            table_style.add("TEXTCOLOR",  (4, row_idx), (4, row_idx), colors.HexColor("#276749"))
        elif rec.status == "Absent":
            table_style.add("BACKGROUND", (4, row_idx), (4, row_idx), colors.HexColor("#FED7D7"))
            table_style.add("TEXTCOLOR",  (4, row_idx), (4, row_idx), colors.HexColor("#9B2C2C"))
        elif rec.status == "Late":
            table_style.add("BACKGROUND", (4, row_idx), (4, row_idx), colors.HexColor("#FEFCBF"))
            table_style.add("TEXTCOLOR",  (4, row_idx), (4, row_idx), colors.HexColor("#744210"))

    table.setStyle(table_style)
    story.append(table)

    doc.build(story)
    buffer.seek(0)

    response = HttpResponse(buffer, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="attendance_records.pdf"'
    return response


@login_required
@require_perm("can_manage_fees")
def fee_defaulters_pdf(request):
    """Fee defaulters PDF, scoped to the signed-in user's school.

    Fee balances are derived from invoices and payments (the legacy
    ``Student.fee_due`` / ``fee_paid`` columns no longer exist, which made
    this endpoint raise FieldError). Subqueries keep it to three queries
    instead of two aggregates per student.
    """
    from decimal import Decimal as _Decimal

    from django.db.models import DecimalField, F, OuterRef, Subquery, Sum, Value
    from django.db.models.functions import Coalesce

    from .models import Fee, Invoice

    money = DecimalField(max_digits=12, decimal_places=2)
    zero = Value(_Decimal("0.00"), output_field=money)
    invoiced = (Invoice.objects.filter(student=OuterRef("pk"))
                .values("student").annotate(t=Sum("grand_total")).values("t"))
    paid = (Fee.objects.filter(student=OuterRef("pk"))
            .values("student").annotate(t=Sum("amount")).values("t"))

    school = get_school(request.user)
    defaulters = (
        Student.objects.filter(school=school)
        .annotate(
            fee_due=Coalesce(Subquery(invoiced, output_field=money), zero),
            fee_paid=Coalesce(Subquery(paid, output_field=money), zero),
        )
        .filter(fee_due__gt=F("fee_paid"))
        .order_by("name")
    )

    # Apply filters from GET params
    class_id = request.GET.get("class_id")
    student_id = request.GET.get("student_id")

    if class_id:
        defaulters = defaulters.filter(student_class_id=class_id)
    if student_id:
        defaulters = defaulters.filter(id=student_id)

    defaulters = list(defaulters)
    for s in defaulters:
        s.pending = s.fee_due - s.fee_paid

    # Load template — the client masthead travels with the report
    template = get_template("results/fee_defaulters_pdf.html")
    html = template.render({"defaulters": defaulters, "school": school,
                            "today": timezone.localdate()})

    # Generate PDF with xhtml2pdf
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = "inline; filename=fee_defaulters.pdf"

    # pisa writes PDF into response
    pisa_status = pisa.CreatePDF(io.StringIO(html), dest=response)

    if pisa_status.err:
        return HttpResponse("Error generating PDF", status=500)

    return response

def _election_school(user):
    """School scope for election views. Returns None for CEO/superusers
    (they see every school). Covers every staff profile style: the direct
    user.school FK, SchoolAdmin profiles and Teacher profiles."""
    if not user.is_authenticated:
        return None
    if user.is_superuser or user.role == "ceo":
        return None
    if getattr(user, "school_id", None):
        return user.school
    if hasattr(user, "schooladmin"):
        return user.schooladmin.school
    if hasattr(user, "teacher"):
        return user.teacher.school
    return None


@login_required
@require_perm("can_manage_elections")
def election_list(request):
    # CEO or superuser sees all schools; a head office sees its whole group,
    # so the group dashboard's Elections button opens every campus at once.
    from .group_access import group_for

    group = group_for(request.user)
    if request.user.role == "ceo" or request.user.is_superuser:
        elections = Election.objects.select_related("school").all().order_by("start_date")
    elif group is not None:
        elections = (Election.objects.filter(school__group=group)
                     .select_related("school").order_by("start_date"))
    else:
        school = _election_school(request.user)
        elections = Election.objects.filter(school=school) if school else Election.objects.none()

    # Filters
    election_name = request.GET.get("election_name", "")
    school_id = request.GET.get("school_id", "")
    election_type = request.GET.get("election_type", "")

    if election_name:
        elections = elections.filter(title__icontains=election_name)
    if school_id:
        elections = elections.filter(school_id=school_id)
    if election_type in ("student", "staff"):
        elections = elections.filter(election_type=election_type)

    # Analytics across the (filtered) set
    kpis = {
        "total": elections.count(),
        "live": sum(1 for e in elections if e.status == "live"),
        "upcoming": sum(1 for e in elections if e.status == "upcoming"),
        "ended": sum(1 for e in elections if e.status == "ended"),
        "total_votes": sum(e.votes_cast for e in elections),
    }

    context = {
        "elections": elections,
        "election_name": election_name,
        "school_id": school_id,
        "election_type": election_type,
        "schools": (School.objects.filter(group=group) if group
                    else School.objects.all()),  # campus filter
        "can_filter_schools": bool(
            group or request.user.role == "ceo" or request.user.is_superuser),
        "kpis": kpis,
    }
    return render(request, "results/election_list.html", context)



@login_required
@require_perm("can_manage_elections")
def election_detail(request, election_id):
    """Admin/staff ballot. Every position is a separate ballot."""
    from .election_services import ballot_positions, cast_from_request

    if request.user.role in ("student", "parent"):
        return redirect("portal_election_detail", election_id=election_id)

    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        school = _election_school(request.user)
        election = get_object_or_404(Election, id=election_id, school=school)

    if request.method == "POST":
        if election.status != "live":
            messages.error(request, "Voting is closed for this election.")
            return redirect("election_results", election_id=election.id)
        vote, error = cast_from_request(
            request, election, voter=request.user, cast_by=request.user,
        )
        if error:
            messages.error(request, error)
        else:
            messages.success(
                request,
                f"Your vote for {vote.candidate.name} ({vote.position}) has been recorded.",
            )
        return redirect("election_detail", election_id=election.id)

    positions = ballot_positions(election, voter=request.user)
    has_voted = any(row["selected_candidate_id"] for row in positions)
    return render(request, "results/election_detail.html", {
        "election": election,
        "positions": positions,
        "candidates": election.candidates.all().order_by("position", "name"),
        "has_voted": has_voted,
    })


@login_required
@require_perm("can_manage_elections")
def election_results(request, election_id):
    """Position-by-position tally for the admin tallying centre."""
    from .election_services import standings

    if request.user.role in ("student", "parent"):
        return redirect("portal_election_detail", election_id=election_id)

    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        school = _election_school(request.user)
        election = get_object_or_404(Election, id=election_id, school=school)

    positions = standings(election)
    candidates = [c for row in positions for c in row["candidates"]]
    winners = [c for row in positions for c in row["winners"]]

    registered_voters = election.voter_count
    total_votes = election.votes_cast
    distinct_voters = election.distinct_voters
    abstained = max(registered_voters - distinct_voters, 0)
    turnout = election.turnout_percent

    palette = ["#6366f1", "#22d3ee", "#f59e0b", "#10b981", "#f43f5e", "#8b5cf6", "#0ea5e9", "#84cc16"]
    candidate_data = []
    chart_labels, chart_counts, chart_pcts = [], [], []
    for i, candidate in enumerate(candidates):
        candidate_data.append({
            "name": candidate.name,
            "position": candidate.position_label,
            "count": candidate.vote_count,
            "percentage": candidate.share,
            "is_winner": candidate.is_winner,
            "color": palette[i % len(palette)],
        })
        chart_labels.append(candidate.name)
        chart_counts.append(candidate.vote_count)
        chart_pcts.append(round(candidate.share, 1))

    context = {
        "election": election,
        "positions": positions,
        "candidates": candidate_data,
        "winners": winners,
        "registered_voters": registered_voters,
        "total_votes": total_votes,
        "distinct_voters": distinct_voters,
        "abstained": abstained,
        "turnout": turnout,
        "chart_labels": json.dumps(chart_labels),
        "chart_counts": json.dumps(chart_counts),
        "chart_pcts": json.dumps(chart_pcts),
    }
    return render(request, "results/election_results.html", context)


@login_required
@require_perm("can_manage_elections")
def create_candidate(request, election_id):
    # CEO or superuser can add candidates to any election
    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        school = _election_school(request.user)
        if school is None:
            messages.error(request, "Invalid role.")
            return redirect("dashboard")

        election = get_object_or_404(Election, id=election_id, school=school)

    is_staff_election = election.election_type == "staff"
    school = election.school

    # Class/stream filter options for the student picker.
    classes = SchoolClass.objects.filter(school=school).order_by("name")
    streams = Stream.objects.filter(school=school).order_by("name")

    sel_class = request.GET.get("class_id", "") or request.POST.get("class_id", "")
    sel_stream = request.GET.get("stream_id", "") or request.POST.get("stream_id", "")

    students = Student.objects.none()
    roster = []
    if not is_staff_election:
        students = Student.objects.filter(school=school).select_related("student_class", "student_class__stream")
        if sel_class:
            students = students.filter(student_class_id=sel_class)
        if sel_stream:
            students = students.filter(student_class__stream_id=sel_stream)
        students = students.order_by("name")
    else:
        # Every staff member INCLUDING teachers, grouped for the picker.
        roster = _staff_roster(school)

    if request.method == "POST":
        person_kind = request.POST.get("person_kind", "")
        person_id = request.POST.get("person_id", "")
        # Grouped staff select submits "kind:id" composite values.
        if person_id and ":" in person_id and not person_kind:
            person_kind, person_id = person_id.split(":", 1)
        post = request.POST.copy()
        person, picked_name = _resolve_election_person(school, person_kind, person_id)
        if picked_name and not (post.get("name") or "").strip():
            # Name auto-fills from the picked student/staff member. Registry
            # entries with no linked account resolve to a name-only pick,
            # which is also filled here; the column is NOT NULL so
            # validation needs it populated.
            post["name"] = picked_name
        form = CandidateForm(post, school=school, election=election)

        if form.is_valid():
            if person is None and not (form.cleaned_data.get("name") or "").strip():
                # Nothing picked from the electorate and no name typed.
                form.add_error("name", "Pick a candidate from the list or type a name.")
            else:
                candidate = form.save(commit=False)
                candidate.election = election
                candidate.scope = form.cleaned_data.get(
                    "scope", Candidate.SCOPE_SCHOOL,
                )
                candidate.eligible_class = (
                    form.cleaned_data.get("eligible_class")
                    if candidate.scope == Candidate.SCOPE_CLASS else None
                )
                if isinstance(person, Student):
                    candidate.student = person
                    candidate.teacher = None
                    candidate.staff = None
                elif isinstance(person, Teacher):
                    candidate.teacher = person
                    candidate.student = None
                    candidate.staff = None
                elif person is not None:
                    candidate.staff = person
                    candidate.student = None
                    candidate.teacher = None
                # person is None but a name was typed: save as a manual
                # (unlinked) candidate for backward compatibility.
                if picked_name:
                    candidate.name = picked_name
                elif person is not None:
                    candidate.name = str(person)
                candidate.save()
                audience = (
                    f" for {candidate.eligible_class} only"
                    if candidate.scope == Candidate.SCOPE_CLASS
                    else " for the whole school"
                )
                messages.success(
                    request,
                    f"Candidate {candidate.name} added"
                    + (f" as {candidate.position}" if candidate.position else "")
                    + audience + ".",
                )
                return redirect("create_candidate", election_id=election.id)
        elif not person and not (form.data.get("name") or "").strip():
            # Nothing picked and nothing typed: replace the bare "required"
            # message with actionable guidance.
            form.add_error("name", "Pick a candidate from the list or type a name.")
    else:
        form = CandidateForm(school=school, election=election)

    return render(request, "results/create_candidate.html", {
        "form": form,
        "election": election,
        "is_staff_election": is_staff_election,
        "classes": classes,
        "streams": streams,
        "students": students,
        "roster": roster,
        "sel_class": sel_class,
        "sel_stream": sel_stream,
    })


def _teacher_label(t):
    """Best display name for a Teacher row: full_name, linked user's name,
    their username, then a stable fallback. Never empty."""
    if t.full_name and t.full_name.strip():
        return t.full_name.strip()
    if t.user:
        name = t.user.get_full_name().strip()
        if name:
            return name
        return t.user.username or f"Teacher #{t.id}"
    return f"Teacher #{t.id}"


def _resolve_election_person(school, person_kind, person_id):
    """Map a candidate-picker choice to (person_object, display_name).

    person_kind is one of: student, teacher, staff_record (manual staff
    registry entry) or staff_user (admin/other staff account). Returns
    (None, "") when the choice is missing or invalid."""
    if not person_kind or not person_id:
        return None, ""

    if person_kind == "student":
        s = Student.objects.filter(id=person_id, school=school).first()
        return (s, s.name) if s else (None, "")

    if person_kind == "teacher":
        t = Teacher.objects.filter(id=person_id, school=school).first()
        if not t:
            return None, ""
        return t, _teacher_label(t)

    if person_kind == "staff_record":
        rec = StaffRecord.objects.filter(id=person_id, school=school).select_related("teacher", "user").first()
        if not rec:
            return None, ""
        if rec.teacher_id:
            return rec.teacher, rec.name or _teacher_label(rec.teacher)
        if rec.user_id:
            return rec.user, rec.name or (rec.user.get_full_name() or rec.user.username)
        # Registry entry with no linked account: keep the name only.
        return None, rec.name

    if person_kind == "staff_user":
        u = (
            User.objects.filter(id=person_id, school=school, is_active=True)
            .exclude(role="student")
            .exclude(role="parent")
            .exclude(is_superuser=True)
            .first()
        )
        if not u:
            return None, ""
        return u, (u.get_full_name() or u.username)

    return None, ""


def _staff_roster(school):
    """All staff of a school INCLUDING teachers, deduplicated.

    Sources: Teacher rows, StaffRecord entries (the auto-synced staff
    registry plus manually added staff) and admin/other staff user accounts
    not already represented. Yields (kind, id, name, meta) tuples."""
    people = []
    seen_teachers, seen_users = set(), set()

    for t in Teacher.objects.filter(school=school).order_by("full_name"):
        label = _teacher_label(t)
        role_bits = ["Teacher" if t.teacher_type == "school" else t.get_teacher_type_display()]
        if t.tsc_number:
            role_bits.append(f"TSC {t.tsc_number}")
        people.append(("teacher", t.id, label, " - ".join(role_bits)))
        seen_teachers.add(t.id)
        if t.user_id:
            seen_users.add(t.user_id)

    for rec in (
        StaffRecord.objects.filter(school=school)
        .exclude(role="Teacher", teacher__isnull=False)
        .select_related("teacher", "user")
        .order_by("name")
    ):
        if rec.teacher_id and rec.teacher_id in seen_teachers:
            if rec.user_id:
                seen_users.add(rec.user_id)
            continue
        if rec.user_id and rec.user_id in seen_users:
            continue
        people.append(("staff_record", rec.id, rec.name, rec.get_role_display()))
        if rec.teacher_id:
            seen_teachers.add(rec.teacher_id)
        if rec.user_id:
            seen_users.add(rec.user_id)

    for u in (
        User.objects.filter(school=school, is_active=True)
        .exclude(role="student")
        .exclude(role="parent")
        .exclude(is_superuser=True)
        .exclude(role="teacher")
        .order_by("first_name", "last_name")
    ):
        if u.id in seen_users:
            continue
        people.append(("staff_user", u.id, u.get_full_name() or u.username, u.get_role_display()))
        seen_users.add(u.id)

    return people


@login_required
@require_perm("can_manage_elections")
def election_people(request, election_id):
    """JSON feed of eligible candidates for an election.

    student elections -> students (filtered by class/stream query params);
    staff elections -> every staff member including teachers."""
    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        school = _election_school(request.user)
        election = get_object_or_404(Election, id=election_id, school=school)

    school = election.school
    people = []

    if election.election_type == "staff":
        for kind, pid, name, meta in _staff_roster(school):
            people.append({"id": pid, "kind": kind, "name": name, "meta": meta})
    else:
        qs = Student.objects.filter(school=school).select_related("student_class", "student_class__stream")
        class_id = request.GET.get("class_id")
        stream_id = request.GET.get("stream_id")
        if class_id:
            qs = qs.filter(student_class_id=class_id)
        if stream_id:
            qs = qs.filter(student_class__stream_id=stream_id)
        for s in qs.order_by("name"):
            meta_bits = []
            if s.student_class:
                meta_bits.append(s.student_class.name)
                if s.student_class.stream:
                    meta_bits.append(s.student_class.stream.name)
            if s.student_id:
                meta_bits.append(s.student_id)
            people.append({"id": s.id, "kind": "student", "name": s.name, "meta": " - ".join(meta_bits)})

    return JsonResponse({"people": people})


@login_required
@require_perm("can_manage_elections")
def create_election(request):
    if request.method == "POST":
        form = ElectionForm(request.POST)
        form.fields["school"].required = False  # admins get their school assigned below
        if form.is_valid():
            election = form.save(commit=False)

            # Assign school based on role
            if request.user.role == "ceo" or request.user.is_superuser:
                # CEO must pick a school from the form
                election.school = form.cleaned_data.get("school")
            elif getattr(request.user, "school", None):
                election.school = request.user.school
            elif hasattr(request.user, "schooladmin"):
                election.school = request.user.schooladmin.school
            elif hasattr(request.user, "teacher"):
                election.school = request.user.teacher.school

            if not election.school_id:
                messages.error(request, "Please select a school for this election.")
                return render(request, "results/create_election.html", {"form": form})

            if election.end_date <= election.start_date:
                messages.error(
                    request, "End date must be after the start date.")
                return render(request, "results/create_election.html", {"form": form})

            election.save()
            if election.election_type == "student":
                messages.success(
                    request,
                    f"Election “{election.title}” created — assign one class "
                    "representative teacher per class.",
                )
                return redirect("election_class_reps", election_id=election.id)
            messages.success(
                request, f"Election “{election.title}” created — now add candidates.")
            return redirect("create_candidate", election_id=election.id)
    else:
        form = ElectionForm()
        form.fields["school"].required = False

    return render(request, "results/create_election.html", {"form": form})


@login_required
@require_perm("can_manage_elections")
def election_class_reps(request, election_id):
    """Assign exactly one representative teacher to every class.

    The school admin reaches this immediately after creating a student
    election. The assigned teacher gets that class's ballot in their portal,
    so learners without devices can still vote under supervision.
    """
    school = _election_school(request.user)
    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        election = get_object_or_404(Election, id=election_id, school=school)
    if election.election_type != "student":
        return redirect("create_candidate", election_id=election.id)

    school = election.school
    classes = list(
        SchoolClass.objects.filter(school=school)
        .annotate(student_count=Count("student"))
        .select_related("stream")
        .order_by("name", "stream__name")
    )
    teachers = list(
        Teacher.objects.filter(school=school).select_related("user").order_by("full_name")
    )
    for teacher in teachers:
        teacher.display_name = _teacher_label(teacher)
    existing = {
        row.school_class_id: row.teacher_id
        for row in ElectionClassRepresentative.objects.filter(election=election)
    }

    if request.method == "POST":
        selected, missing = {}, []
        for klass in classes:
            raw = (request.POST.get(f"teacher_{klass.id}") or "").strip()
            if not raw:
                missing.append(str(klass))
                continue
            teacher = next((t for t in teachers if str(t.id) == raw), None)
            if teacher is None:
                missing.append(str(klass))
                continue
            selected[klass.id] = teacher

        if missing:
            messages.error(
                request,
                "Choose one teacher for every class before continuing: "
                + ", ".join(missing[:6])
                + ("…" if len(missing) > 6 else ""),
            )
        else:
            for klass in classes:
                ElectionClassRepresentative.objects.update_or_create(
                    election=election, school_class=klass,
                    defaults={"teacher": selected[klass.id]},
                )
            election.allow_parent_voting = (
                request.POST.get("allow_parent_voting") == "on"
            )
            election.save(update_fields=["allow_parent_voting"])
            messages.success(
                request,
                "Class representatives saved. Each teacher can now run "
                "their class's ballot from the Elections page in their portal.",
            )
            return redirect("create_candidate", election_id=election.id)

    context = {
        "election": election,
        "classes": classes,
        "class_rows": [
            {"klass": klass, "teacher_id": existing.get(klass.id)}
            for klass in classes
        ],
        "teachers": teachers,
        "existing": existing,
    }
    return render(request, "results/election_class_reps.html", context)


@login_required
@require_perm("can_manage_elections")
def election_monitor(request, election_id):
    """Live oversight of teacher-assisted student voting, by class."""
    school = _election_school(request.user)
    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        election = get_object_or_404(Election, id=election_id, school=school)
    if election.election_type != "student":
        return redirect("election_results", election_id=election.id)

    school = election.school
    classes = list(
        SchoolClass.objects.filter(school=school)
        .annotate(student_count=Count("student"))
        .select_related("stream")
        .order_by("name", "stream__name")
    )
    reps = {
        row.school_class_id: row
        for row in ElectionClassRepresentative.objects.filter(
            election=election,
        ).select_related("teacher__user", "school_class")
    }
    student_votes = Vote.objects.filter(
        election=election, student__isnull=False,
    )
    rows = []
    for klass in classes:
        class_votes = student_votes.filter(student__student_class=klass)
        teacher = reps.get(klass.id).teacher if reps.get(klass.id) else None
        rows.append({
            "school_class": klass,
            "teacher": teacher,
            "teacher_name": _teacher_label(teacher) if teacher else "Not assigned",
            "students": klass.student_count,
            "students_voted": class_votes.values("student_id").distinct().count(),
            "ballots": class_votes.count(),
            "teacher_assisted": class_votes.filter(
                cast_by__role__in=("teacher", "staff"),
            ).count(),
            "last_vote": class_votes.order_by("-timestamp").values_list(
                "timestamp", flat=True,
            ).first(),
        })

    recent_votes = list(
        student_votes.select_related("student", "candidate", "cast_by")
        .order_by("-timestamp")[:100]
    )
    context = {
        "election": election,
        "rows": rows,
        "recent_votes": recent_votes,
        "students_voted": student_votes.values("student_id").distinct().count(),
        "eligible_students": sum(row.student_count for row in classes),
        "total_ballots": student_votes.count(),
        "teacher_assisted": student_votes.filter(
            cast_by__role__in=("teacher", "staff"),
        ).count(),
    }
    return render(request, "results/election_monitor.html", context)


@login_required
def attendance_report(request):
    # CEO or superuser sees all schools
    if request.user.role == "ceo" or request.user.is_superuser:
        records = Attendance.objects.select_related("student__school").all().order_by("-date")
    else:
        records = Attendance.objects.filter(
            student__school=request.user.school
        ).order_by("-date")

    # Filters
    student_id = request.GET.get("student_id", "")
    student_name = request.GET.get("student_name", "")
    school_id = request.GET.get("school_id", "")

    if student_id:
        records = records.filter(student__student_id__icontains=student_id)
    if student_name:
        records = records.filter(student__name__icontains=student_name)
    if school_id:
        records = records.filter(student__school_id=school_id)

    context = {
        "records": records,
        "student_id": student_id,
        "student_name": student_name,
        "school_id": school_id,
        "schools": School.objects.all(),  # for CEO dropdown
    }
    return render(request, "results/attendance_report.html", context)


@login_required
@require_perm("can_upload_summary")
def upload_summary(request):
    """Upload Summary — current/recent marks imports with an audit preview.

    After the POST the upload view renders this template with the parsed
    rows. On a later GET the same page shows the latest upload by default,
    and ``?upload=<id>`` opens any previous import from the same school.
    """
    school = get_school(request.user)
    recent_uploads = ResultUpload.objects.filter(
        school=school
    ).select_related("uploaded_by", "exam")[:20]

    upload = None
    upload_id = request.GET.get("upload")
    if upload_id:
        upload = ResultUpload.objects.filter(
            school=school, pk=upload_id
        ).select_related("uploaded_by", "exam").first()
    elif not request.session.get("upload_results"):
        # Make the most recent import visible without an extra click.
        upload = recent_uploads[0] if recent_uploads else None

    if upload is not None:
        results = upload.results or []
        subject_headers = upload.subject_headers or []
        error_log = upload.error_log or []
        saved_count = upload.saved_count
        updated_count = upload.updated_count
        skipped_count = upload.skipped_count
        exam = upload.exam
    else:
        # Backwards-compatible session preview (e.g. an upload processed
        # before this audit record existed).
        results = request.session.get("upload_results", [])
        subject_headers = request.session.get("subject_headers", [])
        error_log = request.session.get("upload_error_log", [])
        saved_count = request.session.get("upload_saved_count", 0)
        updated_count = request.session.get("upload_updated_count", 0)
        skipped_count = request.session.get("upload_skipped_count", 0)
        exam = None

    return render(request, "results/upload_summary.html", {
        "results": results,
        "subject_headers": subject_headers,
        "error_log": error_log,
        "saved_count": saved_count,
        "updated_count": updated_count,
        "skipped_count": skipped_count,
        "exam": exam,
        "upload": upload,
        "recent_uploads": recent_uploads,
    })


@login_required
@require_perm("can_upload_summary")
def upload_history_file(request, pk):
    """Serve an archived upload to its own school only.

    The general /media/ route is session-protected but not tenant-aware, so
    a marks workbook must never be linked by raw media URL.
    """
    school = get_school(request.user)
    upload = get_object_or_404(ResultUpload, pk=pk, school=school)
    if not upload.file:
        raise Http404("No file stored for this upload")
    filename = upload.original_filename or upload.file.name.rsplit("/", 1)[-1]
    return FileResponse(
        upload.file.open("rb"),
        as_attachment=request.GET.get("download") == "1",
        filename=filename,
    )


from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import render, redirect
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from results.models import Student, Fee, Invoice, Ledger


@desk_required("finance")
def add_fee(request):

    school = request.user.school

    students = Student.objects.filter(school=school).order_by("name")

    if request.method == "POST":

        try:
            with transaction.atomic():

                student_id = request.POST.get("student")
                amount_raw = request.POST.get("amount")
                payment_method = request.POST.get("payment_method")
                date_paid_raw = request.POST.get("date_paid")
                category = request.POST.get("category")

                # ================= NEW: TERM =================
                term = request.POST.get("term") or "Term 1"

                if not student_id or not amount_raw:
                    messages.error(request, "Student and amount are required.")
                    return redirect("add_fee")

                student = Student.objects.get(id=student_id, school=school)
                amount = Decimal(amount_raw)

                # ================= DATE =================
                date_paid = parse_datetime(date_paid_raw) if date_paid_raw else timezone.now()

                if not date_paid:
                    date_paid = timezone.now()

                if timezone.is_naive(date_paid):
                    date_paid = timezone.make_aware(date_paid)

                # ================= SAVE FEE =================
                fee = Fee.objects.create(
                    school=school,
                    student=student,
                    amount=amount,
                    payment_method=payment_method,
                    category=category,
                    date_paid=date_paid,
                    term=term   # ✅ ADDED
                )

                # =====================================================
                # Fee.save() auto-links the matching invoice and writes
                # the single Ledger PAYMENT entry, so the invoice's
                # paid / balance / status stay in sync automatically.
                # =====================================================

            # ✅ Audit Log
            AuditLog.objects.create(
                user=request.user,
                school=school,
                action="Added fee payment",
                action_type="create",
                action_details=f"Added Fee: {student.name} - {category} {amount} ({payment_method}, {term})",
                model_name="Fee",
                object_id=str(fee.id),
            )

            messages.success(request, "Payment recorded successfully!")

            return redirect(
                f"{reverse('accountant_dashboard')}?tab=payments&saved_fee={fee.id}&term={term}"
            )

        except Exception as e:
            print("PAYMENT ERROR:", e)
            messages.error(request, f"Error: {str(e)}")
            return redirect("add_fee")

    # Pre-select the term the last fee was paid for (never Term 1 by default).
    default_term = (
        Fee.objects.filter(school=school)
        .order_by("-date_paid", "-id")
        .values_list("term", flat=True)
        .first()
    )

    return render(request, "results/add_fee.html", {
        "all_students": students,
        "payment_term": default_term,
    })


@login_required
def fee_success(request, pk):
    fee = get_object_or_404(Fee, pk=pk)
    requester_school = get_school(request.user)
    if requester_school is not None and fee.school_id != requester_school.pk:
        messages.error(request, "That receipt belongs to another school.")
        return redirect("dashboard")
    return render(request, "results/fee_success.html", {"fee": fee})

@login_required
def send_message(request):
    if request.method == "POST":
        form = MessageForm(request.POST)

        if form.is_valid():
            msg = form.save(commit=False)
            msg.sender = request.user

            # 🔥 CHECK IF DRAFT
            if "save_draft" in request.POST:
                msg.is_draft = True
                msg.save()
                return redirect("notifications")

            # normal sending
            msg.is_draft = False

            # CEO broadcast
            if request.user.groups.filter(name="CEO").exists():
                admins = User.objects.filter(groups__name="SchoolAdmin")

                for admin in admins:
                    Message.objects.create(
                        sender=request.user,
                        recipient=admin,
                        subject=msg.subject,
                        body=msg.body,
                        is_draft=False,
                        is_important=msg.is_important
                    )
            else:
                msg.save()

            return redirect("notifications")

    else:
        form = MessageForm()

    return render(request, "results/send_message.html", {"form": form})


@login_required
def notifications(request):

    user = request.user

    # Teachers, staff and parents have a private merged inbox; never show
    # them the school-wide notification feed.
    role = getattr(user, "role", "")
    if not user.is_superuser and role in ("teacher", "staff"):
        return redirect("teacher_communication")
    if not user.is_superuser and role == "parent":
        return redirect("parent_communication")

    # =========================
    # INBOX (all school notifications except self actions optional)
    # =========================
    system_notifications = Notification.objects.filter(
        school=user.school
    ).order_by("-created_at")

    unread_count = system_notifications.filter(is_read=False).count()

    # =========================
    # USER-ACTED NOTIFICATIONS
    # (actor = user who triggered it)
    # =========================
    my_notifications = Notification.objects.filter(
        actor=user
    ).order_by("-created_at")

    # =========================
    # STATS
    # =========================
    total_notifications = system_notifications.count()
    my_notifications_count = my_notifications.count()

    return render(request, "results/notifications.html", {

        "system_notifications": system_notifications,
        "my_notifications": my_notifications,

        "unread_count": unread_count,
        "total_notifications": total_notifications,
        "my_notifications_count": my_notifications_count,
    })

@login_required
@require_perm("can_manage_exams")
def create_exam(request):
    # You can later add form handling here
    return render(request, "results/create_exam.html")
from django.shortcuts import render

@login_required
@require_perm("can_manage_exams")
def manage_exams(request):
    user = request.user
    school = get_school(user)
    exams = Exam.objects.select_related("school", "term")
    if user.is_superuser:
        exams = exams.order_by("school__name", "-year", "name")
    elif school:
        exams = exams.filter(school=school).order_by("-year", "name")
    else:
        exams = Exam.objects.none()
    return render(request, "results/manage_exams.html", {"exams": exams})


# --- Teacher/Admin Login Attendance ---


def get_or_create_teacher_for_user(user):
    """
    Ensure every user (teacher or admin) has a Teacher record.
    Admins will get a Teacher record automatically if missing.
    """
    teacher, _ = Teacher.objects.get_or_create(
        email=user.email,
        defaults={
            "full_name": user.get_full_name(),
            "school": getattr(user, "school", None)
        }
    )
    return teacher
@login_required
def teacher_login(request):
    today = date.today()

    # ✅ ROUTE BY ROLE FIRST
    if is_school_admin(request.user):
        return redirect("attendance_report")

    if request.user.role != "teacher":
        messages.error(request, "Only teachers allowed.")
        return redirect("login")

    # ✅ Get teacher safely
    try:
        teacher = Teacher.objects.get(
            email=request.user.email,
            school=request.user.school
        )
    except Teacher.DoesNotExist:
        messages.error(request, "Teacher profile not found.")
        return redirect("login")

    # ✅ Attendance record
    record, created = TeacherAttendance.objects.get_or_create(
        teacher=teacher,
        date=today,
        defaults={
            "status": "Present",
            "login_time": timezone.now()
        }
    )

    if not created:
        record.login_time = timezone.now()
        record.status = "Present"
        record.save()

    messages.success(request, f"Login recorded for {teacher.full_name}")
    return redirect("teacher_dashboard")

@login_required
def teacher_logout(request):
    if request.user.role not in ["teacher", "admin"]:
        messages.error(request, "Invalid role.")
        return redirect("dashboard")

    teacher = request.user.teacher  # ✅ FIXED

    perm = teacher.teacherpermission
    if not perm.can_log_attendance and not is_school_admin(request.user):
        messages.error(request, "You do not have access to log attendance.")
        return redirect("dashboard")

    today = date.today()

    try:
        record = TeacherAttendance.objects.get(teacher=teacher, date=today)
        record.logout_time = timezone.now()
        record.save()

        messages.success(request, f"Logout attendance recorded for {teacher.full_name}.")
    except TeacherAttendance.DoesNotExist:
        messages.error(request, "No login record found for today.")

    if is_school_admin(request.user):
        return redirect("school_admin_dashboard")
    return redirect("teacher_dashboard")

@login_required
def apply_off_duty(request):
    if request.user.role not in ["teacher", "admin"]:
        messages.error(request, "Invalid role.")
        return redirect("dashboard")

    teacher = request.user.teacher  # ✅ FIXED

    perm = teacher.teacherpermission
    if not perm.can_apply_off_duty and not is_school_admin(request.user):
        messages.error(request, "You do not have access to apply off duty.")
        return redirect("dashboard")

    if request.method == "POST":
        reason = request.POST.get("reason")
        today = date.today()

        TeacherAttendance.objects.update_or_create(
            teacher=teacher,
            date=today,
            defaults={
                "status": "OffDuty",
                "reason": reason
            }
        )

        messages.success(request, f"Off duty request submitted for {teacher.full_name}.")

    if is_school_admin(request.user):
        return redirect("school_admin_dashboard")
    return redirect("teacher_dashboard")


def _teacher_attendance_for(request):
    """Teacher attendance rows the signed-in user may actually see.

    Control Tower roles see every school (optionally filtered with
    ``?school=``); everyone else is pinned to their own school.
    """
    user = request.user
    is_control = bool(
        user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")
    )
    qs = TeacherAttendance.objects.select_related("teacher__school").order_by("-date")
    if is_control:
        selected = request.GET.get("school")
        return qs.filter(teacher__school_id=selected) if selected else qs
    school_id = getattr(user, "school_id", None)
    return qs.filter(teacher__school_id=school_id) if school_id else qs.none()


@login_required
@require_perm("can_view_teacher_attendance")
def teacher_attendance_report(request):

    # only admins allowed (a group head office counts as the school admin)
    from .group_access import is_group_head

    if not (request.user.is_superuser or request.user.is_staff
            or is_group_head(request.user)):
        messages.error(request, "Access denied.")

        # IMPORTANT FIX: redirect using URL, not template
        return redirect("teacher_dashboard")  # OR your correct url name

    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    records = _teacher_attendance_for(request)

    if start_date and end_date:
        records = records.filter(date__range=[start_date, end_date])

    return render(request, "results/teacher_attendance_report.html", {
        "teacher_records": records
    })
# --- Export Attendance Report as PDF ---


@login_required
def export_teacher_attendance_pdf(request):
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    records = _teacher_attendance_for(request)

    if start_date and end_date:
        records = records.filter(date__range=[start_date, end_date])

    buffer = io.BytesIO()
    p = canvas.Canvas(buffer)

    width, height = 595, 842  # A4 size
    y = height - 50

    # Branded header: client logo + client name + report name.
    school = getattr(request.user, "school", None)
    try:
        if school is not None and getattr(school, "logo", None):
            from results.utils.storage import resolve_local_path

            with resolve_local_path(school.logo) as logo_path:
                if logo_path:
                    p.drawImage(logo_path, 40, y - 12, 36, 36, mask="auto")
    except Exception:  # pragma: no cover - branding is best effort
        pass
    p.setFont("Helvetica-Bold", 14)
    p.drawString(180, y, "Teacher Attendance Report")
    if school is not None:
        p.setFont("Helvetica", 9)
        p.drawString(180, y - 14, school.name)
    y -= 40

    # Table Header
    p.setFont("Helvetica-Bold", 12)
    headers = ["Teacher", "Class", "Date", "Login", "Logout", "Status", "Reason"]
    col_widths = [100, 80, 70, 80, 80, 70, 100]

    x_positions = [50]
    for w in col_widths[:-1]:
        x_positions.append(x_positions[-1] + w)

    for i, header in enumerate(headers):
        p.drawString(x_positions[i], y, header)

    y -= 20

    # Rows
    p.setFont("Helvetica", 10)

    for record in records:
        teacher_name = record.teacher.get_full_name() if hasattr(record.teacher, "get_full_name") else str(record.teacher)
        class_name = getattr(record.teacher, "teacher_class", "")

        row = [
            teacher_name,
            class_name,
            str(record.date),
            record.login_time.strftime("%H:%M") if record.login_time else "",
            record.logout_time.strftime("%H:%M") if record.logout_time else "",
            record.status,
            record.reason or ""
        ]

        for i, cell in enumerate(row):
            p.drawString(x_positions[i], y, str(cell))

        y -= 18

        if y < 50:
            p.showPage()
            y = height - 50
            p.setFont("Helvetica", 10)

    p.showPage()
    p.save()

    # ✅ CRITICAL FIX (THIS WAS MISSING)
    buffer.seek(0)

    response = HttpResponse(buffer, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="teacher_attendance.pdf"'

    return response

@login_required
def admin_attendance_report(request):
    # Restrict access: only admins/superusers can view records
    if not (request.user.is_superuser or request.user.is_staff):
        messages.error(request, "Access denied. Attendance records are only visible to school admins.")
        return redirect("teacher_dashboard")  # redirect teachers to their own dashboard

    # Admins can filter records, never escape their own school.
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    records = _teacher_attendance_for(request)

    if start_date and end_date:
        records = records.filter(date__range=[start_date, end_date])

    context = {
        "teacher_records": records
    }
    return render(request, "results/admin_attendance_report.html", context)


@login_required
@control_tower_required
def ceo_send_message(request):
    # implement your logic here
    return render(request, "results/ceo_send_message.html")


def _number_to_words(amount):
    """Convert an amount to English words (45000 -> 'Forty Five Thousand')."""
    n = int(round(float(amount)))
    if n <= 0:
        return "Zero"
    ones = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
            "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
            "Seventeen", "Eighteen", "Nineteen"]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]

    def _two(x):
        if x < 20:
            return ones[x]
        return (tens[x // 10] + (" " + ones[x % 10] if x % 10 else "")).strip()

    def _three(x):
        parts = []
        if x // 100:
            parts.append(ones[x // 100] + " Hundred")
        if x % 100:
            parts.append(_two(x % 100))
        return " ".join(parts)

    words = []
    for chunk, label in [(n // 1000000000 % 1000, "Billion"),
                         (n // 1000000 % 1000, "Million"),
                         (n // 1000 % 1000, "Thousand"),
                         (n % 1000, "")]:
        if chunk:
            words.append(_three(chunk) + (" " + label if label else ""))
    return " ".join(words)


def _receipt_context(fee):
    """Term-scoped receipt data shared by the web receipt and the PDF receipt:
    totals for the fee's term, payment breakdown, stamp status and metadata."""
    student = fee.student
    school = student.school
    term = fee.term or "Term 1"

    paid = Fee.objects.filter(student=student, term=term).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    expected = Invoice.objects.filter(student=student, term=term).aggregate(total=Sum("grand_total"))["total"] or Decimal("0.00")
    balance = expected - paid

    if balance <= 0 and paid > 0:
        stamp = "PAID IN FULL"
    elif paid > 0:
        stamp = "PARTIAL"
    else:
        stamp = "PENDING"

    invoice = Invoice.objects.filter(student=student, term=term).order_by("-id").first()

    rows = []
    if invoice is not None:
        for label, value in (("Tuition Fee", invoice.tuition),
                             ("Transport Fee", invoice.transport),
                             ("Other Fees", invoice.other_fees)):
            try:
                if value is not None and float(value) > 0:
                    rows.append((f"{label} ({term})", invoice.invoice_number, value))
            except (TypeError, ValueError):
                continue
    if not rows:
        inv_no = fee.invoice.invoice_number if fee.invoice_id and fee.invoice else "-"
        rows.append((f"{fee.category} Fee ({term})", inv_no, fee.amount))

    subtotal = sum((float(r[2]) for r in rows), 0.0)
    discount = Decimal("0.00")
    total_paid = float(paid)

    dt = fee.date_paid or timezone.now()
    received_by = fee.received_by
    received_by_name = (received_by.get_full_name() or received_by.username) if received_by else "-"

    return {
        "school": school,
        "student": student,
        "fee": fee,
        "term": term,
        "receipt_no": f"RCP/{dt.year}/{dt.month:02d}/{fee.id:06d}",
        "receipt_date": dt,
        "academic_year": dt.year,
        "paid": paid,
        "expected": expected,
        "balance": balance,
        "stamp": stamp,
        "rows": rows,
        "invoice": invoice,
        "subtotal": subtotal,
        "discount": discount,
        "total_paid": total_paid,
        "amount_in_words": _number_to_words(total_paid),
        "received_by": received_by_name,
    }


@desk_required("finance")
def generate_receipt(request, fee_id):
    school = get_school(request.user)
    fee = (
        get_object_or_404(Fee, id=fee_id, school=school)
        if school else get_object_or_404(Fee, id=fee_id)
    )

    return render(request, "results/receipt.html", _receipt_context(fee))

@login_required
@require_perm("can_upload_documents")
def upload_material(request):
    if request.method == "POST":

        title = request.POST.get("title")
        material_type = request.POST.get("material_type")
        file = request.FILES.get("file")

        # IMPORTANT: required fields
        school = request.user.school   # assumes user is linked to school
        uploaded_by = request.user

        if not title or not file or not material_type:
            messages.error(request, "All fields are required.")
            return redirect("upload_material")

        # OPTIONAL: basic file validation
        if material_type == "memo" and not file.name.endswith(".pdf"):
            messages.error(request, "Memos must be PDF files only.")
            return redirect("upload_material")

        if material_type in ["scheme", "lesson"] and not file.name.endswith((".doc", ".docx")):
            messages.error(request, "Schemes and Lesson Plans must be Word documents.")
            return redirect("upload_material")

        LearningMaterial.objects.create(
            title=title,
            material_type=material_type,
            file=file,
            school=school,
            uploaded_by=uploaded_by
        )

        from .audit import log_event, EVENT_TYPE_UPLOAD
        log_event(request.user, school, f"Uploaded document: {title}",
                  action_type=EVENT_TYPE_UPLOAD, module="documents",
                  model_name="LearningMaterial",
                  details=f"{material_type} | {file.name}", request=request)

        messages.success(request, "Material uploaded successfully!")
        return redirect("upload_material")

    school = get_school(request.user)
    materials = LearningMaterial.objects.filter(
        school=school,
    ).select_related("uploaded_by").order_by("-created_at")[:50] if school else []
    return render(request, "results/upload_material.html", {
        "materials": materials,
        "material_count": len(materials),
    })


@login_required
@require_perm("can_upload_documents")
def download_material(request, pk):
    """Download one learning material from the signed-in user's own school."""
    school = get_school(request.user)
    material = get_object_or_404(LearningMaterial, pk=pk, school=school)
    if not material.file:
        raise Http404("No file attached")
    filename = material.file.name.rsplit("/", 1)[-1]
    return FileResponse(
        material.file.open("rb"),
        as_attachment=request.GET.get("download") == "1",
        filename=filename,
    )
# -----------------------
# TEACHER VIEW MATERIALS
# -----------------------
def teacher_materials(request):
    materials = LearningMaterial.objects.filter(
        school=request.user.school
    ).order_by("-created_at")

    return render(request, "results/teacher_materials.html", {
        "materials": materials
    })

@login_required
def school_dashboard(request, school_id):

    # Tenant isolation: only Control Tower may open another school's
    # dashboard. A school account is pinned to its own school, and an
    # account without one gets a 404 rather than the first school's data.
    user = request.user
    is_control = bool(
        user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")
    )
    if is_control:
        school = get_object_or_404(School, id=school_id)
    else:
        school = get_object_or_404(
            School.objects.filter(pk=getattr(user, "school_id", None)),
            id=school_id,
        )

    teachers = Teacher.objects.filter(school=school)
    students = Student.objects.filter(school=school)
    results = Result.objects.filter(school=school)
    materials = LearningMaterial.objects.filter(school=school)

    context = {
        "school": school,

        "teachers": teachers,
        "students": students,
        "results": results,
        "materials": materials,

        # KPIs
        "total_teachers": teachers.count(),
        "total_students": students.count(),
        "total_results": results.count(),
        "total_materials": materials.count(),
    }

    return render(request, "results/school_dashboard.html", context)

@login_required
@require_perm("can_manage_staff")
def teacher_detail(request, teacher_id):

    # Tenant-scoped: a teacher ID from another school must 404, never render.
    teacher = get_object_or_404(
        Teacher, id=teacher_id, school=get_school(request.user))

    # ✅ FIX: match via email instead of teacher.user — still scoped to the
    # teacher's own school so a shared email can never pull another tenant's
    # results or materials into this profile.
    results = Result.objects.filter(
        uploaded_by__email=teacher.email, school=teacher.school)
    materials = LearningMaterial.objects.filter(
        uploaded_by__email=teacher.email, school=teacher.school)

    staff_record = getattr(teacher, "staff_record", None)
    context = {
        "teacher": teacher,
        "school": teacher.school,
        "results": results,
        "materials": materials,
        "staff_record": staff_record,
        "department": staff_record.department if staff_record else None,
        "additional_roles": (
            staff_record.additional_role_labels if staff_record else []
        ),

        "total_results": results.count(),
        "total_materials": materials.count(),
        "subjects": teacher.subjects.all(),
        "phone": (
            (staff_record.phone if staff_record else None)
            or (getattr(teacher.user, "phone", None) if teacher.user_id else None)
        ),
        "payroll_number": staff_record.payroll_number if staff_record else None,
        "national_id": staff_record.national_id if staff_record else None,
        "login_username": teacher.user.username if teacher.user_id else None,
    }

    return render(request, "results/teacher_detail.html", context)

def subscription_expired(request):
    return render(request, "results/subscription_expired.html")


@login_required
def saas_control_center(request):

    if not request.user.is_superuser:
        return redirect("dashboard")

    schools = School.objects.all()
    subscriptions = SchoolSubscription.objects.all()

    data = []

    active_count = 0
    expired_count = 0
    total_revenue = 0  # optional SaaS metric

    for school in schools:

        sub = SchoolSubscription.objects.filter(school=school).first()

        if sub and sub.is_valid():
            status = "Active"
            active_count += 1
        elif sub:
            status = "Expired"
            expired_count += 1
        else:
            status = "None"

        # optional revenue simulation (you can replace later with payments)
        if sub and sub.plan_type == "paid":
            total_revenue += 1000  # example value

        data.append({
            "school": school,
            "subscription": sub,
            "status": status,
            "plan": sub.plan_type if sub else "none",
            "days_left": sub.days_left() if sub and sub.end_date else 0,
        })

    return render(request, "results/saas_control_center.html", {
        "data": data,
        "subscriptions": subscriptions,
        "total_schools": schools.count(),
        "active_count": active_count,
        "expired_count": expired_count,

        # 🔥 NEW SaaS INSIGHTS
        "total_revenue": total_revenue,
        "growth": round((active_count / schools.count()) * 100, 2) if schools.count() else 0,
    })

@login_required
def activate_trial(request, school_id):

    if not request.user.is_superuser:
        return redirect("dashboard")

    school = get_object_or_404(School, id=school_id)

    sub, created = SchoolSubscription.objects.get_or_create(
        school=school,
        defaults={
            "plan_type": "trial",
            "start_date": timezone.now().date(),
            "end_date": timezone.now().date() + timedelta(days=30),
            "is_active": True,
        }
    )

    # update existing safely
    if not created:
        sub.plan_type = "trial"
        sub.start_date = timezone.now().date()
        sub.end_date = timezone.now().date() + timedelta(days=30)
        sub.is_active = True
        sub.save()

    return redirect("saas_control_center")

@login_required
def extend_access(request, school_id, days):

    if not request.user.is_superuser:
        return redirect("dashboard")

    school = get_object_or_404(School, id=school_id)

    sub, created = SchoolSubscription.objects.get_or_create(
        school=school,
        defaults={
            "plan_type": "custom",
            "start_date": timezone.now().date(),
            "end_date": timezone.now().date() + timedelta(days=int(days)),
            "is_active": True,
        }
    )

    if not created:
        if sub.end_date:
            sub.end_date = sub.end_date + timedelta(days=int(days))
        else:
            sub.end_date = timezone.now().date() + timedelta(days=int(days))

        sub.plan_type = "custom"
        sub.is_active = True
        sub.save()

    return redirect("saas_control_center")

@login_required
def activate_paid_plan(request, school_id):

    if not request.user.is_superuser:
        return redirect("dashboard")

    school = get_object_or_404(School, id=school_id)

    sub, created = SchoolSubscription.objects.get_or_create(
        school=school,
        defaults={
            "plan_type": "paid",
            "start_date": timezone.now().date(),
            "end_date": timezone.now().date() + timedelta(days=365),
            "is_active": True,
        }
    )

    if not created:
        sub.plan_type = "paid"
        sub.start_date = timezone.now().date()
        sub.end_date = timezone.now().date() + timedelta(days=365)
        sub.is_active = True
        sub.save()

    return redirect("saas_control_center")




@login_required
def download_school_report(request, school_id):

    school = School.objects.get(id=school_id)
    from .audit import log_event, EVENT_TYPE_DOWNLOAD
    log_event(request.user, school, "Downloaded school report (PDF)",
              action_type=EVENT_TYPE_DOWNLOAD, module="control_tower",
              model_name="School", object_id=school_id, request=request)

    file_path = generate_school_report(school)

    return FileResponse(open(file_path, "rb"), content_type="application/pdf")

from .decorators import control_tower_required

#: Section order shared by the Executive Report page and its PDF twin.
def _exec_google_forms():
    """Google Forms admission connections and response outcomes platform-wide."""
    try:
        from modules.admissions.models import (
            AdmissionFormConnection, AdmissionSubmission,
        )
    except Exception:  # pragma: no cover - module is optional
        return [("Google Forms module", "Not available")]
    connections = AdmissionFormConnection.objects.all()
    submissions = AdmissionSubmission.objects.all()
    total = connections.count()
    active = connections.filter(status="active").count()
    accepting = sum(1 for c in connections if c.is_accepting_applications)
    processed = submissions.filter(status="processed").count()
    reconciled = submissions.filter(status="reconciled").count()
    duplicates = submissions.filter(status="duplicate").count()
    failed = submissions.filter(status="failed").count()
    ignored = submissions.filter(status="ignored").count()
    last = connections.order_by("-last_submission_at").values_list(
        "last_submission_at", flat=True).first()
    schools_connected = connections.values("school_id").distinct().count()
    return [
        ("Schools with a connected form", str(schools_connected)),
        ("Connections", f"{total} ({active} active)"),
        ("Accepting applications now", str(accepting)),
        ("Responses received", str(submissions.count())),
        ("Processed into applications", str(processed)),
        ("Reconciled with existing applications", str(reconciled)),
        ("Duplicates ignored", str(duplicates)),
        ("Failed responses", str(failed)),
        ("Ignored (window closed)", str(ignored)),
        ("Last response", (timezone.localtime(last).strftime("%d %b %Y, %H:%M")
                           if last else "No responses yet")),
    ]


_EXEC_SECTIONS = [
    ("platform", "🏫 Platform Overview"),
    ("revenue", "💰 Revenue & Collections"),
    ("funnel", "🧭 Growth Funnel"),
    ("google_forms", "📝 Google Forms — Admissions"),
    ("website", "🌐 Website & Marketing"),
    ("academics", "🎓 Academic & Engagement"),
    ("assessment", "📝 Exams, Marks & Report Cards"),
    ("tuition", "🎓 Tuition Management"),
    ("operations", "🔒 Operations & Risk"),
]

#: Shared context is recomputed at most this often (seconds) so repeated
#: Executive Report / PDF loads stay instant on large datasets.
#: (Bump the version whenever the context shape changes so a stale cache
#: from the previous shape never leaks into a fresh render.)
EXEC_CTX_CACHE_KEY = "exec_report_ctx_v4"
EXEC_CTX_CACHE_TTL = 90

#: Every school-facing service module and the model whose rows count as its
#: "records" — surfaced in the Executive Report so the CEO sees every
#: service the platform sells, not just the academics core.
_EXEC_SERVICE_RECORDS = [
    ("admissions", "Students", lambda: Student.objects.count()),
    ("staff", "Teachers & Staff", lambda: Teacher.objects.count()),
    ("academic_hub", "Academic Hub", lambda: Exam.objects.count()),
    ("attendance", "Attendance", lambda: Attendance.objects.count()),
    ("documents", "Upload Documents", lambda: _exec_upload_events()),
    ("curriculum", "Curriculum & Planning", lambda: _exec_rec(
        "modules.curriculum.models", "SchemeOfWork")),
    ("library", "Library", lambda: _exec_rec("modules.library.models", "Book")),
    ("tuition", "Tuition", lambda: _exec_rec("results.models", "TuitionProgram")),
    ("assets", "Asset Management", lambda: _exec_rec("results.models", "Asset")),
    ("hr", "Payroll & HR", lambda: _exec_rec("results.models", "PayrollRecord")),
    ("accountant", "Accountant / Payments", lambda: _exec_rec(
        "modules.payments.models", "PaymentTransaction")),
    ("transport", "Transport & Fleet", lambda: _exec_rec(
        "modules.transport.models", "Vehicle")),
    ("accommodation", "Accommodation", lambda: _exec_rec(
        "modules.accommodation.models", "BedAllocation")),
    ("discipline", "Discipline & Behavior", lambda: _exec_rec(
        "modules.discipline.models", "BehaviorRecord")),
    ("health", "Health & Medical", lambda: _exec_rec(
        "modules.health.models", "HealthPassport")),
    ("communication", "Communication & Alerts", lambda: _exec_rec(
        "modules.communication.models", "Message")),
    ("boardroom", "Boardroom & Meetings", lambda: _exec_rec(
        "modules.boardroom.models", "BoardroomMeeting")),
    ("erp", "ERP & Operations", lambda: _exec_rec(
        "modules.erp.models", "PurchaseOrder")),
    ("sports", "Sports & Clubs", lambda: _exec_rec(
        "modules.sports.models", "SportTeam")),
    ("alumni", "Alumni & Fundraising", lambda: _exec_rec(
        "modules.alumni.models", "Alumni")),
    ("calendar", "Calendar & Events", lambda: _exec_rec(
        "modules.sports.models", "CoCurricularEvent")),
    ("elections", "Elections", lambda: _exec_rec("results.models", "Election")),
]


def _exec_rec(module_path, model_name):
    """Count rows of a cross-app model; missing app/table -> None (never crash)."""
    try:
        import importlib
        model = getattr(importlib.import_module(module_path), model_name)
        return model.objects.count()
    except Exception:  # pragma: no cover - defensive: optional apps
        return None


def _exec_upload_events():
    """All-time document upload events (audit-backed)."""
    return AuditLog.objects.filter(action_type="upload").count()

#: Module-availability matrix shown in the Executive Report deep dive
#: (field name on SchoolFeatureAccess, executive-facing label).
_EXEC_MODULE_MATRIX = [
    ("students", "Students"), ("teachers", "Teachers"), ("staff", "Staff"),
    ("attendance", "Attendance"), ("teacher_attendance", "Teacher Attendance"),
    ("exams", "Exams"), ("results", "Results"), ("export_results", "Export Results"),
    ("classes", "Classes"), ("timetable", "Timetable"), ("analytics", "Analytics"),
    ("documents", "Documents"), ("library", "Library"), ("curriculum", "Curriculum"),
    ("events", "Events"), ("alumni", "Alumni"), ("finance", "Finance"),
    ("fees", "Fees"), ("accounting", "Accounting"), ("accounts", "Accounts"),
    ("tuition", "Tuition"), ("assets", "Assets"), ("hr", "HR & Payroll"),
    ("transport", "Transport"), ("health", "Health"), ("sports", "Sports"),
    ("communication", "Communication"), ("erp", "ERP"),
    ("accommodation", "Accommodation"), ("discipline", "Discipline"),
    ("elections", "Elections"), ("approvals", "Approvals"),
]


def _executive_summary():
    """Aggregate cross-system numbers for the confidential Executive Report.

    One source of truth shared by the HTML page and the PDF; returns
    display-ready (label, value) pairs per section so both render identically.
    """
    from modules.billing.models import (
        LedgerEntry, PaymentAttempt, PendingActivation, SubscriptionInvoice,
    )
    from modules.communication.whatsapp import WhatsAppInboundMessage
    from website.models import (
        ContactSection, ConsultationRequest, DemoNote, DemoRequest, FAQ,
        MediaItem, Testimonial,
    )

    today = timezone.now().date()
    month_start = today.replace(day=1)

    def money(x):
        return f"KES {float(x or 0):,.0f}"

    def pct(part, whole):
        return f"{(part / whole * 100):.1f}%" if whole else "—"

    # ---- Platform ----
    total_schools = School.objects.count()
    suspended = SchoolControl.objects.filter(is_suspended=True).count()
    total_students = Student.objects.count()
    new_students = Student.objects.filter(
        created_at__date__gte=month_start).count()
    total_teachers = Teacher.objects.count()
    total_users = User.objects.count()
    subs = SchoolSubscription.objects.all()
    active_subs = subs.filter(is_active=True).count()
    expiring_subs = subs.filter(
        is_active=True, end_date__isnull=False,
        end_date__gte=today, end_date__lte=today + timedelta(days=30),
    ).count()

    # ---- Revenue & collections ----
    fees = Fee.objects.all()
    fees_month = fees.filter(date_paid__date__gte=month_start)
    prev_month = (month_start - timedelta(days=1)).replace(day=1)
    fees_prev = fees.filter(date_paid__date__gte=prev_month,
                            date_paid__date__lt=month_start)
    fee_m = float(fees_month.aggregate(t=Sum("amount"))["t"] or 0)
    fee_p = float(fees_prev.aggregate(t=Sum("amount"))["t"] or 0)
    fee_all = float(fees.aggregate(t=Sum("amount"))["t"] or 0)
    cash_m = float(LedgerEntry.objects.filter(
        account__startswith="cash_", debit_amount__gt=0,
        posted_at__date__gte=month_start,
    ).aggregate(t=Sum("debit_amount"))["t"] or 0)
    unpaid_qs = SubscriptionInvoice.objects.filter(status__in=("sent", "overdue"))
    unpaid_count = unpaid_qs.count()
    unpaid_value = float(unpaid_qs.aggregate(t=Sum("amount"))["t"] or 0)
    attempts = PaymentAttempt.objects.filter(initiated_at__date__gte=month_start)
    att_ok = attempts.filter(status="succeeded").count()
    att_fail = attempts.filter(status="failed").count()
    pending_acts = PendingActivation.objects.filter(status="pending").count()

    # ---- Growth funnel ----
    demos = DemoRequest.objects.all()
    demo_total = demos.count()
    demo_new = demos.filter(status="new").count()
    demo_won = demos.filter(status="converted").count()
    access_live = demos.filter(
        access_user__isnull=False, access_user__is_active=True).count()

    # ---- Academics & engagement ----
    att = Attendance.objects.all()
    pres = att.filter(status="Present").count()
    abse = att.filter(status="Absent").count()
    att_rate = round(pres / (pres + abse) * 100, 1) if (pres + abse) else 0
    res = Result.objects.all()
    res_count = res.count()
    avg_marks = float(res.aggregate(avg=Avg("marks"))["avg"] or 0)
    pass_rate = round(res.filter(marks__gte=50).count() / res_count * 100, 1) \
        if res_count else 0

    # ---- Operations & risk ----
    wa_unread = WhatsAppInboundMessage.objects.filter(is_read=False).count()
    audit_month = AuditLog.objects.filter(
        timestamp__date__gte=month_start).count()

    # ---- Tuition Management (a product we sell, reported like the rest) ----
    from .models import (TuitionEntitlement, TuitionRoomPayment,
                         TuitionRoomStudent, TuitionRoomTeacher,
                         TuitionRoomSession)
    from .tuition_ct import _customer_queryset

    t_customers = _customer_queryset()
    t_total = t_customers.count()
    t_ids = t_customers.values("pk")
    t_ents = list(TuitionEntitlement.objects.filter(school_id__in=t_ids))
    t_active = [e for e in t_ents
                if e.allows_access() and e.status in ("active", "trial")]
    t_trials = [e for e in t_active if e.status == "trial"]
    t_expired = [e for e in t_ents if e.effective_status() == "expired"]
    t_suspended = [e for e in t_ents if e.status == "suspended"]
    t_renewals = [e for e in t_active if e.end_date
                  and today <= e.end_date <= today + timedelta(days=30)]
    t_only = t_customers.filter(tenant_mode="tuition_only").count()
    t_students = TuitionRoomStudent.objects.filter(
        school_id__in=t_ids).count()
    t_tutors = TuitionRoomTeacher.objects.filter(school_id__in=t_ids).count()
    t_sessions = TuitionRoomSession.objects.filter(school_id__in=t_ids).count()
    pay = TuitionRoomPayment.objects.filter(school_id__in=t_ids)
    t_pay_agg = pay.aggregate(n=Count("id"), t=Sum("amount"))
    t_pay_n, t_pay_all = t_pay_agg["n"], t_pay_agg["t"]
    t_pay_m = float(pay.filter(
        date_paid__gte=month_start).aggregate(t=Sum("amount"))["t"] or 0)
    t_actions30 = AuditLog.objects.filter(
        module="tuition", timestamp__date__gte=today - timedelta(days=30)
    ).count()

    tuition_section = [
        ("Tuition customers",
         f"{t_total} of {total_schools} schools ({pct(t_total, total_schools)})"),
        ("Customer mix",
         f"{t_only} tuition-only · {t_total - t_only} full-school add-ons"),
        ("Active entitlements", f"{len(t_active)} ({len(t_trials)} on trial)"),
        ("Renewing in 30 days", str(len(t_renewals))),
        ("Expired / suspended",
         f"{len(t_expired)} expired · {len(t_suspended)} suspended "
         f"· {t_total - len(t_ents)} legacy (no row)"),
        ("Tuition students", str(t_students)),
        ("Tuition tutors", str(t_tutors)),
        ("Tuition sessions booked", str(t_sessions)),
        ("Tuition fees recorded — this month", money(t_pay_m)),
        ("Tuition fees recorded — all time",
         f"{money(float(t_pay_all or 0))} from {t_pay_n or 0} payments"),
        ("Tuition actions — last 30 days", str(t_actions30)),
    ]

    return {
        "platform": [
            ("Schools on the platform", f"{total_schools} ({suspended} suspended)"),
            ("Students", f"{total_students} (+{new_students} this month)"),
            ("Teachers", str(total_teachers)),
            ("User accounts", str(total_users)),
            ("Active subscriptions", str(active_subs)),
            ("Expiring in 30 days", str(expiring_subs)),
        ],
        "revenue": [
            ("School fees collected — this month", money(fee_m)),
            ("School fees collected — last month", money(fee_p)),
            ("School fees collected — all time", money(fee_all)),
            ("Platform subscriptions collected — this month", money(cash_m)),
            ("Unpaid subscription invoices",
             f"{unpaid_count} worth {money(unpaid_value)}"),
            ("Payment attempts this month",
             f"{att_ok} succeeded · {att_fail} failed"),
            ("Awaiting your activation decision", f"{pending_acts} unmatched payments"),
        ],
        "google_forms": _exec_google_forms(),
        "funnel": [
            ("Demo requests received", str(demo_total)),
            ("New / unworked leads", str(demo_new)),
            ("Converted to customers", str(demo_won)),
            ("Demo → customer conversion", pct(demo_won, demo_total)),
            ("Live accounts provisioned for prospects", str(access_live)),
        ],
        "website": [
            ("Demo requests this month", str(demos.filter(
                requested_at__date__gte=month_start).count())),
            ("Leads waiting on follow-up", str(demos.filter(
                status__in=("follow_up", "completed")).count())),
            ("Unassigned leads (nobody working them)",
             str(demos.filter(assigned_to__isnull=True).count())),
            ("Consultation requests this month", str(
                ConsultationRequest.objects.filter(
                    requested_at__date__gte=month_start).count())),
            ("Consultations awaiting first contact",
             str(ConsultationRequest.objects.filter(status="new").count())),
            ("Consultations booked / held",
             f"{ConsultationRequest.objects.filter(status='scheduled').count()} "
             f"/ {ConsultationRequest.objects.filter(status='completed').count()}"),
            ("Published content sections",
             f"{ContactSection.objects.filter(status='published').count()} "
             f"of {ContactSection.objects.count()}"),
            ("FAQs live on the public site",
             f"{FAQ.objects.filter(is_published=True).count()} "
             f"of {FAQ.objects.count()}"),
            ("Testimonials approved / awaiting review",
             f"{Testimonial.objects.filter(status='approved').count()} / "
             f"{Testimonial.objects.filter(status='pending').count()}"),
            ("Media assets uploaded", str(MediaItem.objects.count())),
            ("Demo contact-history notes logged", str(DemoNote.objects.count())),
        ],
        "academics": [
            ("Attendance rate (present vs absent)", f"{att_rate}%"),
            ("Pass rate (marks ≥ 50)", f"{pass_rate}%"),
            ("Average marks", f"{avg_marks:.1f}"),
            ("Results recorded", str(res_count)),
        ],
        "operations": [
            ("Unread WhatsApp messages (platform inbox)", str(wa_unread)),
            ("Audit events this month", str(audit_month)),
        ],
        "tuition": tuition_section,
    }


def _executive_deep_dive():
    """Deep cross-school drill-downs behind the Executive Report.

    Everything the CEO asked to see in one place: per-school operations
    (students/teachers/exams/marks/attendance/report cards/module coverage),
    exam & marks forensics (per-school tables plus who uploaded the most),
    report-card generation counts per school and per user, the module
    availability + real-usage state across all schools, simple 6-month
    trends for every major signal, and the live activity feed.
    """
    import re

    from django.db.models import Max, Q
    from django.db.models.functions import TruncMonth

    from modules.billing.models import LedgerEntry
    from .audit import MODULE_LABELS
    from website.models import ConsultationRequest, DemoRequest

    today = timezone.now().date()
    d30 = today - timedelta(days=30)

    # Six month buckets, oldest first (… , last month, current month).
    month_starts = []
    y, mth = today.year, today.month
    for _ in range(6):
        month_starts.append(date(y, mth, 1))
        mth -= 1
        if mth == 0:
            mth, y = 12, y - 1
    month_starts.reverse()

    def _bucket(key):
        key = key.date() if hasattr(key, "date") else key
        return date(key.year, key.month, 1)

    def _bound(field):
        """Pick the correct __gte form for the given model field name."""
        probe = {
            "created_at": Student._meta.get_field("created_at"),
            "date": Attendance._meta.get_field("date"),
            "timestamp": AuditLog._meta.get_field("timestamp"),
            "date_paid": Fee._meta.get_field("date_paid"),
            "posted_at": LedgerEntry._meta.get_field("posted_at"),
            "requested_at": DemoRequest._meta.get_field("requested_at"),
        }.get(field)
        if probe is not None and probe.get_internal_type() == "DateField":
            return f"{field}__gte"
        return f"{field}__date__gte"

    def monthly_count(qs, field):
        """{month_start: count} over the six-month window."""
        out = {m: 0 for m in month_starts}
        # __date__ keeps DateTimeField filters warning-free (USE_TZ).
        rows = (qs.filter(**{_bound(field): month_starts[0]})
                .annotate(mo=TruncMonth(field)).values("mo")
                .annotate(c=Count("id")))
        for row in rows:
            if row["mo"] is None:
                continue
            k = _bucket(row["mo"])
            if k in out:
                out[k] = row["c"]
        return out

    def monthly_sum(qs, field, value_field):
        out = {m: 0.0 for m in month_starts}
        rows = (qs.filter(**{_bound(field): month_starts[0]})
                .annotate(mo=TruncMonth(field)).values("mo")
                .annotate(t=Sum(value_field)))
        for row in rows:
            if row["mo"] is None:
                continue
            k = _bucket(row["mo"])
            if k in out:
                out[k] = float(row["t"] or 0)
        return out

    def by_school(qs, field="school"):
        return {r[field]: r["c"] for r in qs.values(field).annotate(c=Count("id"))}

    schools = list(School.objects.all().order_by("name"))
    school_names = {s.pk: s.name for s in schools}
    total_schools = len(schools)

    # ---------------------------------------------------- per-school ops
    subs = {s.school_id: s for s in SchoolSubscription.objects.select_related("plan")}
    modules_on = {fa.school_id: len(fa.enabled_modules())
                  for fa in SchoolFeatureAccess.objects.all()}

    students_by = by_school(Student.objects.all())
    teachers_by = by_school(Teacher.objects.filter(school__isnull=False))
    exams_by = by_school(Exam.objects.all())
    marks_by = by_school(Result.objects.all())
    marks30_by = by_school(Result.objects.filter(created_at__date__gte=d30))
    att30_by = by_school(Attendance.objects.filter(date__gte=d30), "student__school")
    last_act = {r["school"]: r["m"] for r in
                AuditLog.objects.filter(school__isnull=False)
                .values("school").annotate(m=Max("timestamp"))}

    # Report cards: one audit event per generation run; bulk runs log
    # "N student(s)" in the details, so cards (not just runs) are counted.
    rc_events, rc_cards, rc_by_user = {}, {}, {}
    for school_id, user_id, details in AuditLog.objects.filter(
            action_type="report_card").values_list(
            "school_id", "user_id", "action_details"):
        rc_events[school_id] = rc_events.get(school_id, 0) + 1
        match = re.search(r"(\d+)\s+student", details or "")
        cards = int(match.group(1)) if match else 1
        rc_cards[school_id] = rc_cards.get(school_id, 0) + cards
        if user_id:
            rc_by_user[user_id] = rc_by_user.get(user_id, 0) + 1
    total_rc_runs = sum(rc_events.values())
    total_rc_cards = sum(rc_cards.values())

    def _status(sub):
        if sub is None:
            return "None"
        return "Active" if sub.is_valid() else "Inactive"

    ops_rows = []
    for s in schools:
        sub = subs.get(s.pk)
        plan = (sub.plan.name if sub and sub.plan_id
                else (sub.get_plan_type_display() if sub else "—"))
        ops_rows.append((
            s.name, plan or "—", _status(sub),
            students_by.get(s.pk, 0), teachers_by.get(s.pk, 0),
            exams_by.get(s.pk, 0), marks_by.get(s.pk, 0),
            marks30_by.get(s.pk, 0), att30_by.get(s.pk, 0),
            rc_cards.get(s.pk, 0),
            f"{modules_on.get(s.pk, 0)}/{len(_EXEC_MODULE_MATRIX)}",
            (timezone.localtime(last_act[s.pk]).strftime("%d %b %Y")
             if s.pk in last_act else "No activity"),
        ))
    ops_rows.sort(key=lambda r: (-r[6], -r[3]))

    # ------------------------------------------- Google Forms admissions
    try:
        from modules.admissions.models import (
            AdmissionFormConnection, AdmissionSubmission,
        )
        gf_conns = {
            row["school_id"]: row for row in
            AdmissionFormConnection.objects.values("school_id").annotate(
                total=Count("id"),
                active=Count("id", filter=Q(status="active")),
            )
        }
        gf_subs = {
            row["school_id"]: row for row in
            AdmissionSubmission.objects.values("school_id").annotate(
                total=Count("id"),
                processed=Count("id", filter=Q(status="processed")),
                failed=Count("id", filter=Q(status="failed")),
                last=Max("received_at"),
            )
        }
        gf_rows = []
        for s_obj in schools:
            c = gf_conns.get(s_obj.pk)
            sub = gf_subs.get(s_obj.pk)
            if not c and not sub:
                continue
            gf_rows.append((
                s_obj.name,
                (c or {}).get("total", 0),
                (c or {}).get("active", 0),
                (sub or {}).get("total", 0),
                (sub or {}).get("processed", 0),
                (sub or {}).get("failed", 0),
                (timezone.localtime(sub["last"]).strftime("%d %b %Y")
                 if sub and sub.get("last") else "No responses"),
            ))
        gf_rows.sort(key=lambda r: (-r[3], r[0]))
    except Exception:  # pragma: no cover - optional module
        gf_rows = []

    # ------------------------------------------- exams / marks / cards
    marks_stats = list(
        Result.objects.values("school__name")
        .annotate(total=Count("id"), avg=Avg("marks"),
                  passed=Count("id", filter=Q(marks__gte=50)))
        .order_by("-total")[:12]
    )
    marks_rows = [(r["school__name"] or "Platform", r["total"],
                   f"{(r['avg'] or 0):.1f}",
                   f"{(r['passed'] / r['total'] * 100):.0f}%" if r["total"] else "—")
                  for r in marks_stats]

    uploader_rows = [((f"{r['submitted_by__first_name']} {r['submitted_by__last_name']}".strip()
                       or r["submitted_by__username"]), r["c"])
                     for r in (Result.objects.filter(submitted_by__isnull=False)
                               .values("submitted_by__username",
                                       "submitted_by__first_name",
                                       "submitted_by__last_name")
                               .annotate(c=Count("id")).order_by("-c")[:5])]

    rc_school_rows = sorted(
        ((school_names.get(sid, "Removed school"), events, rc_cards[sid])
         for sid, events in rc_events.items()),
        key=lambda r: (-r[2], -r[1]))[:12]

    user_names = {u.pk: (u.get_full_name() or u.username)
                  for u in User.objects.filter(pk__in=rc_by_user)}
    generator_rows = sorted(
        ((user_names.get(uid, f"User #{uid}"), n) for uid, n in rc_by_user.items()),
        key=lambda r: -r[1])[:5]

    rc_month = monthly_count(
        AuditLog.objects.filter(action_type="report_card"), "timestamp")
    marks_this_month = Result.objects.filter(
        created_at__date__gte=month_starts[-1]).count()

    assessment = [
        ("Exams on record",
         f"{Exam.objects.count()} ({Exam.objects.filter(is_active=True).count()} active)"),
        ("Marks uploaded — this month", f"{marks_this_month:,}"),
        ("Marks uploaded — all time", f"{Result.objects.count():,}"),
        ("Report cards generated — this month", str(rc_month[month_starts[-1]])),
        ("Report cards generated — all time",
         f"{total_rc_cards:,} cards from {total_rc_runs} runs"),
        ("Busiest school for report cards",
         f"{rc_school_rows[0][0]} — {rc_school_rows[0][2]} cards" if rc_school_rows else "—"),
        ("Top report-card generator",
         f"{generator_rows[0][0]} ({generator_rows[0][1]} runs)" if generator_rows else "—"),
        ("Most active marks uploader", uploader_rows[0][0] if uploader_rows else "—"),
    ]

    # -------------------------------------------------- module state
    enabled_counts = {f: 0 for f, _ in _EXEC_MODULE_MATRIX}
    for fa in SchoolFeatureAccess.objects.all():
        for f, _lbl in _EXEC_MODULE_MATRIX:
            if getattr(fa, f, False):
                enabled_counts[f] += 1
    module_avail_rows = [
        (lbl, enabled_counts[f], total_schools,
         round(enabled_counts[f] / total_schools * 100) if total_schools else 0)
        for f, lbl in _EXEC_MODULE_MATRIX
    ]

    act30 = {r["module"]: r["c"] for r in
             AuditLog.objects.filter(timestamp__date__gte=d30)
             .exclude(module="").values("module").annotate(c=Count("id"))}
    act_all = {r["module"]: r["c"] for r in
               AuditLog.objects.exclude(module="")
               .values("module").annotate(c=Count("id"))}
    schools_using = {r["module"]: r["s"] for r in
                     AuditLog.objects.filter(timestamp__date__gte=d30,
                                             school__isnull=False)
                     .exclude(module="")
                     .values("module").annotate(s=Count("school", distinct=True))}
    # Service records: how many rows every school-facing module holds,
    # side by side with real usage — the full catalogue of services.
    service_labels = {k: lbl for k, lbl, _g in _EXEC_SERVICE_RECORDS}
    service_rows = []
    for key, lbl, getter in _EXEC_SERVICE_RECORDS:
        service_rows.append((
            lbl, getter(), act30.get(key, 0), act_all.get(key, 0),
            schools_using.get(key, 0),
        ))
    # Any other audited bucket (portals, settings, control tower…) shows usage
    # without a records count, so nothing happening in the system is hidden.
    for key in sorted((set(act30) | set(act_all)) - set(service_labels)):
        service_rows.append((
            MODULE_LABELS.get(key, key.title()), None,
            act30.get(key, 0), act_all.get(key, 0), schools_using.get(key, 0),
        ))
    service_rows.sort(key=lambda r: (-r[2], -(r[1] or -1)))

    # ---------------------------------------------------- website & marketing
    from website.models import (
        ContactSection, DemoNote, FAQ, MediaItem, SectionRevision,
        Testimonial,
    )

    pipeline_rows = [(label, DemoRequest.objects.filter(status=code).count())
                     for code, label in DemoRequest.STATUS_CHOICES]
    interest_counts = {}
    for raw in DemoRequest.objects.values_list("interests", flat=True):
        for code in (raw or "").split(","):
            code = code.strip()
            if code:
                interest_counts[code] = interest_counts.get(code, 0) + 1
    area_labels = dict(DemoRequest.AREA_CHOICES)
    area_rows = sorted(((area_labels.get(c, c), n)
                        for c, n in interest_counts.items()),
                       key=lambda r: -r[1])
    website_content_rows = [
        ("Content sections published / total",
         f"{ContactSection.objects.filter(status='published').count()} / "
         f"{ContactSection.objects.count()}"),
        ("Content revisions saved", str(SectionRevision.objects.count())),
        ("FAQs live / total",
         f"{FAQ.objects.filter(is_published=True).count()} / {FAQ.objects.count()}"),
        ("Testimonials approved / pending / rejected",
         f"{Testimonial.objects.filter(status='approved').count()} / "
         f"{Testimonial.objects.filter(status='pending').count()} / "
         f"{Testimonial.objects.filter(status='rejected').count()}"),
        ("Media assets uploaded", str(MediaItem.objects.count())),
        ("Demo contact-history notes", str(DemoNote.objects.count())),
    ]
    recent_lead_rows = [
        (d.requested_at.strftime("%d %b %Y"), d.name, d.organization or "—",
         d.get_status_display())
        for d in DemoRequest.objects.order_by("-requested_at")[:8]
    ]

    # Consultation pipeline — its own workflow, reported beside demos so
    # the CEO sees advisory conversations as well as walkthrough requests.
    consultation_pipeline_rows = [
        (label, ConsultationRequest.objects.filter(status=code).count())
        for code, label in ConsultationRequest.STATUS_CHOICES
    ]
    consultation_topic_rows = sorted(
        ((label, ConsultationRequest.objects.filter(topic=c).count())
         for c, label in ConsultationRequest.TOPIC_CHOICES),
        key=lambda r: -r[1],
    )
    recent_consultation_rows = [
        (c.requested_at.strftime("%d %b %Y"), c.name, c.organization or "—",
         c.get_topic_display(), c.get_status_display())
        for c in ConsultationRequest.objects.order_by("-requested_at")[:8]
    ]

    # -------------------------------------------------------- trends
    def series(d):
        return [d[m] for m in month_starts]

    trend_defs = [
        ("Students added", monthly_count(Student.objects.all(), "created_at"), False),
        ("Marks uploaded", monthly_count(Result.objects.all(), "created_at"), False),
        ("Attendance records", monthly_count(Attendance.objects.all(), "date"), False),
        ("Report cards generated", rc_month, False),
        ("Fees collected (KES)", monthly_sum(
            Fee.objects.exclude(date_paid__isnull=True), "date_paid", "amount"), True),
        ("Platform collections (KES)", monthly_sum(
            LedgerEntry.objects.filter(account__startswith="cash_",
                                       debit_amount__gt=0),
            "posted_at", "debit_amount"), True),
        ("Actions logged (all modules)",
         monthly_count(AuditLog.objects.all(), "timestamp"), False),
        ("Demo requests", monthly_count(DemoRequest.objects.all(), "requested_at"), False),
        ("Consultation requests", monthly_count(
            ConsultationRequest.objects.all(), "requested_at"), False),
    ]
    trend_labels = [m.strftime("%b %Y") for m in month_starts]
    trend_rows = []
    for label, data, is_money in trend_defs:
        values = series(data)
        if is_money:
            values = [int(v) for v in values]
        peak = max(values) if values else 0
        # (display string, bar %) per month — ready for the template/PDF.
        cells = [(f"{v:,}", round(v / peak * 100) if peak else 0) for v in values]
        trend_rows.append((label, cells))

    # -------------------------------------------------- activity feed
    feed_rows = []
    for ev in AuditLog.objects.select_related("user", "school").order_by("-timestamp")[:12]:
        feed_rows.append((
            timezone.localtime(ev.timestamp).strftime("%d %b, %H:%M"),
            ev.school.name if ev.school_id else "Platform-wide",
            (ev.user.get_full_name() or ev.user.username) if ev.user else "System",
            (ev.action or "")[:90],
            MODULE_LABELS.get(ev.module, (ev.module or "—").title()),
        ))

    # -------------------------------------------------- tuition management
    # Customer book, status mix and renewal attention — the numbers that
    # drive expansion / win-back decisions for the Tuition product.
    from .models import TuitionEntitlement, TuitionRoomPayment
    from .tuition_auth import entitlement_map
    from .tuition_ct import _customer_queryset

    t_customers = list(_customer_queryset().order_by("name"))
    t_ids = [s.pk for s in t_customers]
    t_n = len(t_customers)
    t_ent = {e.school_id: e for e in
             TuitionEntitlement.objects.filter(school_id__in=t_ids)}
    t_state = entitlement_map(t_customers)
    t_fees = {r["school"]: float(r["t"] or 0) for r in
              TuitionRoomPayment.objects.filter(school_id__in=t_ids)
              .values("school").annotate(t=Sum("amount"))}

    t_mix = {}
    for _s in t_customers:
        _k = (t_state.get(_s.pk) or {}).get("status", "legacy")
        t_mix[_k] = t_mix.get(_k, 0) + 1
    _t_labels = [("active", "Active (paid)"), ("trial", "Trial"),
                 ("legacy", "Legacy (no row)"), ("expired", "Expired"),
                 ("suspended", "Suspended"), ("disabled", "Not enabled")]
    tuition_status_rows = [
        (label, t_mix.get(key, 0),
         f"{t_mix.get(key, 0) / t_n * 100:.0f}%" if t_n else "0%")
        for key, label in _t_labels
    ]

    def _fee(pk):
        return f"{t_fees.get(pk, 0):,.0f}"

    # Per-customer book, most urgent renewal first (never-expiring rows last).
    t_ranked = []
    for s in t_customers:
        ent = t_ent.get(s.pk)
        state = t_state.get(s.pk) or {}
        row = (
            s.name,
            "Tuition-only" if s.tenant_mode == "tuition_only" else "Add-on",
            (ent.get_plan_display() if ent
             else (s.get_subscription_plan_display()
                   if s.subscription_plan else "—")),
            state.get("label", "—"),
            (ent.end_date.strftime("%d %b %Y")
             if ent and ent.end_date else "No expiry"),
            s.n_students, s.n_tutors, s.n_sessions, _fee(s.pk),
        )
        t_ranked.append((ent.end_date if ent and ent.end_date else date.max,
                         row))
    t_ranked.sort(key=lambda t: (t[0], t[1][0]))
    tuition_customer_rows = [row for _, row in t_ranked][:15]

    # Renewal attention: rows expiring (or already lapsed) inside 60 days,
    # most urgent first (negative = overdue, already past the end date).
    t_renewals = []
    for s in t_customers:
        ent = t_ent.get(s.pk)
        if ent is None or ent.end_date is None:
            continue
        days = (ent.end_date - today).days
        if -60 <= days <= 60:
            when = ("today" if days == 0 else
                    f"{days} d left" if days > 0 else
                    f"{-days} d overdue")
            t_renewals.append((days, (
                s.name, ent.get_plan_display(),
                ent.end_date.strftime("%d %b %Y"), when,
                (t_state.get(s.pk) or {}).get("label", "—"), _fee(s.pk))))
    t_renewals.sort(key=lambda t: (t[0], t[1][0]))
    tuition_renewal_rows = [row for _, row in t_renewals][:12]

    return {
        "assessment": assessment,
        "ops_rows": ops_rows,
        "google_form_rows": gf_rows,
        "marks_rows": marks_rows,
        "uploader_rows": uploader_rows,
        "rc_school_rows": rc_school_rows,
        "generator_rows": generator_rows,
        "module_avail_rows": module_avail_rows,
        "service_rows": service_rows,
        "website_pipeline_rows": pipeline_rows,
        "website_area_rows": area_rows,
        "website_content_rows": website_content_rows,
        "website_lead_rows": recent_lead_rows,
        "website_consultation_rows": consultation_pipeline_rows,
        "website_consultation_topic_rows": consultation_topic_rows,
        "website_recent_consultation_rows": recent_consultation_rows,
        "trend_labels": trend_labels,
        "trend_rows": trend_rows,
        "feed_rows": feed_rows,
        "tuition_status_rows": tuition_status_rows,
        "tuition_customer_rows": tuition_customer_rows,
        "tuition_renewal_rows": tuition_renewal_rows,
    }


def _exec_ctx():
    """One source of truth for the Executive Report page AND its PDF.

    Cached briefly so the deep dive's many aggregate queries never slow
    repeat loads (the CEO refreshing, or page + PDF opened back to back).
    """
    from django.core.cache import cache

    ctx = None
    try:
        ctx = cache.get(EXEC_CTX_CACHE_KEY)
    except Exception:  # pragma: no cover - cache backend best effort
        pass
    if ctx is None:
        ctx = {**_executive_summary(), **_executive_deep_dive()}
        try:
            cache.set(EXEC_CTX_CACHE_KEY, ctx, EXEC_CTX_CACHE_TTL)
        except Exception:  # pragma: no cover - cache backend best effort
            pass
    return ctx


def _exec_pdf_table(story, styles, title, headers, rows, first_col=110):
    """Append a titled, grid-styled table to the executive PDF story."""
    if not rows:
        return
    story.append(Paragraph(title, styles["Heading3"]))
    n = len(headers)
    width = (505 - first_col) / (n - 1) if n > 1 else 505
    table = Table(
        [list(headers)] + [[("" if c is None else str(c)) for c in row] for row in rows],
        hAlign="LEFT", colWidths=[first_col] + [width] * (n - 1), repeatRows=1,
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#15223c")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f1f5f9")]),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]    ))
    story.append(table)
    story.append(Spacer(1, 14))


#: Platform logo bytes for PDF branding, read from staticfiles once per
#: process so page callbacks never touch disk twice.
_EXEC_PDF_LOGO = {"loaded": False, "reader": None}


def _exec_pdf_logo():
    """reportlab ImageReader for the EduData Hub logo (or None if missing)."""
    if not _EXEC_PDF_LOGO["loaded"]:
        _EXEC_PDF_LOGO["loaded"] = True
        try:
            from django.contrib.staticfiles import finders
            from reportlab.lib.utils import ImageReader

            path = finders.find("images/EduData Hub logo design.png")
            if path:
                with open(path, "rb") as fh:
                    _EXEC_PDF_LOGO["reader"] = ImageReader(BytesIO(fh.read()))
        except Exception:  # pragma: no cover - branding is best effort
            pass
    return _EXEC_PDF_LOGO["reader"]


def _exec_pdf_page(canvas, doc):
    """on-page branding for the Executive PDF: header (logo + system name,
    gold rule), diagonal CONFIDENTIAL watermark with the company logo
    ghosted behind it, and a footer with timestamp + page number."""
    canvas.saveState()
    w, h = A4
    img = _exec_pdf_logo()

    # ---- watermark: company logo ghost + diagonal CONFIDENTIAL ----------
    try:
        canvas.setFillAlpha(0.07)
    except Exception:  # pragma: no cover - older reportlab
        pass
    if img:
        try:
            canvas.drawImage(img, w / 2 - 115, h / 2 - 115, 230, 230,
                             mask="auto")
        except Exception:  # pragma: no cover
            pass
    try:
        canvas.setFillAlpha(0.06)
    except Exception:  # pragma: no cover
        pass
    canvas.setFillColor(colors.HexColor("#0f172a"))
    canvas.saveState()
    canvas.translate(w / 2, h / 2)
    canvas.rotate(45)
    canvas.setFont("Helvetica-Bold", 56)
    canvas.drawCentredString(0, -16, "CONFIDENTIAL")
    canvas.restoreState()
    try:
        canvas.setFillAlpha(1.0)
    except Exception:  # pragma: no cover
        pass

    # ---- header: logo + system name + confidentiality line + rule -------
    if img:
        try:
            canvas.drawImage(img, 42, h - 58, 34, 34, mask="auto")
        except Exception:  # pragma: no cover
            pass
    canvas.setFillColor(colors.HexColor("#15223c"))
    canvas.setFont("Helvetica-Bold", 14)
    canvas.drawString(84, h - 38, "EduData Hub")
    canvas.setFont("Helvetica", 8.5)
    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.drawString(84, h - 50,
                      "Executive Report — Confidential · CEO / Super Admin only")
    canvas.setStrokeColor(colors.HexColor("#f5b942"))
    canvas.setLineWidth(1.2)
    canvas.line(42, h - 64, w - 42, h - 64)

    # ---- footer: generation stamp + page number -------------------------
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#94a3b8"))
    canvas.drawString(
        42, 30,
        f"Generated {timezone.localtime().strftime('%d %b %Y, %H:%M')} — "
        "do not forward outside the executive office.")
    canvas.drawRightString(w - 42, 30, f"Page {canvas.getPageNumber()}")
    canvas.restoreState()


@login_required
def school_admin_templates(request):
    """School-admin view of the upload template library.

    Mirrors Control Tower → Templates but stays inside the school dashboard:
    the same on-demand Excel files are generated from IMPORT_FORMATS, which is
    also what the importer validates against.
    """
    from .group_access import is_group_head

    role = getattr(request.user, "role", "") or ""
    if not (request.user.is_superuser
            or role in ("admin", "ceo", "super_admin")
            or is_group_head(request.user)):
        messages.error(request, "School admin access required.")
        return redirect("dashboard")

    from .importers import IMPORT_FORMATS
    return render(request, "results/school_admin_templates.html",
                  {"formats": IMPORT_FORMATS})


@control_tower_required
def ct_templates(request):
    """Control Tower → Templates: every onboarding Excel template in one
    place. Files are generated on download from IMPORT_FORMATS — the exact
    definition ``import_workbook`` validates uploads against — so nothing is
    stored on disk and headers can never drift from the importer."""
    from .importers import IMPORT_FORMATS
    return render(request, "results/ct_templates.html",
                  {"formats": IMPORT_FORMATS})


@control_tower_required
def ceo_pdf_report(request):
    """Confidential Executive Report (HTML) — CEO / Super Admin only.

    Cross-system reporting: platform, revenue, funnel, website & marketing,
    academics, exam & marks forensics, report-card generation, every school
    service's records & activity, module state, 6-month trends and the live
    activity feed — with a branded (logo + confidential watermark) PDF twin
    at ``ceo_executive_pdf``. Never linked from school-facing pages.
    """
    ctx = _exec_ctx()
    ctx["generated_at"] = timezone.localtime()
    ctx["generated_by"] = request.user.get_full_name() or request.user.username
    ctx["sections"] = [(title, ctx[key]) for key, title in _EXEC_SECTIONS]
    response = render(request, "results/ceo_executive_report.html", ctx)
    response["Cache-Control"] = "no-store"
    return response


@control_tower_required
def ceo_executive_pdf(request):
    """Board-ready PDF of the Executive Report — same data, CEO only.

    Branded on every page: platform logo + system name header, a diagonal
    CONFIDENTIAL watermark with the company logo ghosted behind it, and a
    footer with generation time and page numbers.
    """
    ctx = _exec_ctx()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4,
                            topMargin=78, bottomMargin=52)
    styles = getSampleStyleSheet()
    story = [
        Paragraph("CONFIDENTIAL — CEO ONLY", styles["Title"]),
        Paragraph("EduData Hub Executive Report", styles["Heading2"]),
        Paragraph(
            f"Generated {timezone.localtime().strftime('%d %b %Y, %H:%M')} "
            f"for {request.user.get_full_name() or request.user.username} "
            "— do not forward outside the executive office.",
            styles["Normal"],
        ),
        Spacer(1, 14),
    ]
    for key, title in _EXEC_SECTIONS:
        story.append(Paragraph(title, styles["Heading3"]))
        rows = [["Indicator", "Value"]] + [[k, v] for k, v in ctx[key]]
        table = Table(rows, hAlign="LEFT", colWidths=[330, 175])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#15223c")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#f1f5f9")]),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]        ))
        story.append(table)
        story.append(Spacer(1, 14))

    # ---- Deep dive tables (school operations, forensics, modules, trends)
    _exec_pdf_table(
        story, styles, "Report Cards — per School (cards / runs)",
        ["School", "Cards", "Runs"],
        [(r[0], r[2], r[1]) for r in ctx.get("rc_school_rows", [])], first_col=180)
    _exec_pdf_table(
        story, styles, "Top Report-Card Generators",
        ["User", "Generation runs"], ctx.get("generator_rows", []), first_col=280)
    _exec_pdf_table(
        story, styles, "Marks Uploaded — per School",
        ["School", "Marks", "Average", "Pass rate"],
        ctx.get("marks_rows", []), first_col=180)
    _exec_pdf_table(
        story, styles, "Most Active Marks Uploaders",
        ["User", "Marks uploaded"], ctx.get("uploader_rows", []), first_col=280)
    _exec_pdf_table(
        story, styles, "School Operations — All Schools",
        ["School", "Plan", "Status", "Students", "Teachers", "Exams",
         "Marks", "Marks 30d", "Attendance 30d", "Report cards",
         "Modules on", "Last activity"],
        ctx.get("ops_rows", []), first_col=110)
    _exec_pdf_table(
        story, styles, "Google Forms — Admission Connections by School",
        ["School", "Connections", "Active", "Responses", "Processed",
         "Failed", "Last response"],
        ctx.get("google_form_rows", []), first_col=150)
    _exec_pdf_table(
        story, styles, "Tuition Management — Status Mix",
        ["Status", "Customers", "Share"],
        ctx.get("tuition_status_rows", []), first_col=250)
    _exec_pdf_table(
        story, styles, "Tuition Management — Renewal Attention (60 days)",
        ["Customer", "Plan", "Ends", "When", "Status", "Fees KES"],
        ctx.get("tuition_renewal_rows", []), first_col=140)
    _exec_pdf_table(
        story, styles, "Tuition Management — Customer Book (top 15)",
        ["Customer", "Type", "Plan", "Status", "Renews", "Students",
         "Tutors", "Sessions", "Fees KES"],
        ctx.get("tuition_customer_rows", []), first_col=140)
    _exec_pdf_table(
        story, styles, "Website Marketing — Demo Pipeline",
        ["Stage", "Leads"], ctx.get("website_pipeline_rows", []),
        first_col=280)
    _exec_pdf_table(
        story, styles, "Website Marketing — Interest Areas",
        ["Area of interest", "Requests"], ctx.get("website_area_rows", []),
        first_col=280)
    _exec_pdf_table(
        story, styles, "Website Content — CMS State",
        ["Item", "Value"], ctx.get("website_content_rows", []),
        first_col=280)
    _exec_pdf_table(
        story, styles, "Website Marketing — Recent Leads",
        ["Requested", "Name", "Organisation", "Stage"],
        ctx.get("website_lead_rows", []), first_col=110)
    _exec_pdf_table(
        story, styles, "Website Marketing — Consultation Pipeline",
        ["Stage", "Requests"], ctx.get("website_consultation_rows", []),
        first_col=280)
    _exec_pdf_table(
        story, styles, "Website Marketing — Consultation Topics",
        ["Topic", "Requests"], ctx.get("website_consultation_topic_rows", []),
        first_col=280)
    _exec_pdf_table(
        story, styles, "Website Marketing — Recent Consultations",
        ["Requested", "Name", "Organisation", "Topic", "Stage"],
        ctx.get("website_recent_consultation_rows", []), first_col=110)
    _exec_pdf_table(
        story, styles, "Services Across All Schools — Records & Activity",
        ["Service", "Records", "Actions (30d)", "Actions (all time)",
         "Schools active (30d)"],
        ctx.get("service_rows", []), first_col=170)
    _exec_pdf_table(
        story, styles, "Module Availability Across Schools",
        ["Module", "Schools with access", "Coverage"],
        [(r[0], f"{r[1]} of {r[2]}", f"{r[3]}%")
         for r in ctx.get("module_avail_rows", [])], first_col=180)
    _exec_pdf_table(
        story, styles, "6-Month Trends",
        ["Metric"] + ctx.get("trend_labels", []),
        [(r[0], *[c[0] for c in r[1]]) for r in ctx.get("trend_rows", [])],
        first_col=150)
    _exec_pdf_table(
        story, styles, "Live Activity Feed",
        ["When", "School", "User", "Action", "Module"],
        ctx.get("feed_rows", []), first_col=80)
    doc.build(story, onFirstPage=_exec_pdf_page, onLaterPages=_exec_pdf_page)

    # Leak-traceable: every PDF pull is written to the audit trail.
    try:
        AuditLog.objects.create(
            user=request.user, school=None,
            action="Generated confidential Executive Report (PDF)",
            action_type="report", module="control_tower",
            model_name="ExecutiveReport",
        )
    except Exception:  # pragma: no cover - audit must never break the export
        import logging as _logging
        _logging.getLogger(__name__).exception(
            "Executive report audit log failed")

    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = \
        'attachment; filename="EduData_Executive_Report.pdf"'
    response["Cache-Control"] = "no-store"
    return response
@login_required
@control_tower_required
def suspend_school(request, school_id):

    school = get_object_or_404(School, id=school_id)

    control, created = SchoolControl.objects.get_or_create(school=school)
    control.is_suspended = True
    control.is_active = False
    control.suspended_reason = "Suspended by CEO"
    control.save()

    AuditLog.objects.create(
        user=request.user,
        school=school,
        action="SUSPEND_SCHOOL",
        model_name="School",
        object_id=school.id,
        after={"status": "suspended"}
    )

    SystemEvent.objects.create(
        school=school,
        user=request.user,
        event_type="suspend",
        message=f"{school.name} suspended by CEO"
    )

    return redirect("ceo_dashboard")
@login_required
@control_tower_required
def activate_school(request, school_id):

    school = get_object_or_404(School, id=school_id)

    control, created = SchoolControl.objects.get_or_create(school=school)
    control.is_suspended = False
    control.is_active = True
    control.suspended_reason = ""
    control.save()

    AuditLog.objects.create(
        user=request.user,
        school=school,
        action="ACTIVATE_SCHOOL",
        model_name="School",
        object_id=school.id,
        after={"status": "active"}
    )

    return redirect("ceo_dashboard")

from django.contrib.sessions.models import Session

@login_required
def force_logout_all(request, school_id):

    if not request.user.is_superuser:
        return redirect("dashboard")

    sessions = Session.objects.all()
    sessions.delete()

    SystemEvent.objects.create(
        school_id=school_id,
        user=request.user,
        event_type="LOGOUT_ALL",
        model_name="Session",
        description="All users logged out by CEO"
    )

    return redirect("dashboard")


@login_required
def add_school(request):
    """CEO Add School — SaaS onboarding: create the school, auto-provision its
    subscription (trial by default or a chosen plan), billing config and
    module access, then log the event."""
    from .plans import seed_default_plans, apply_plan_to_school, DEFAULT_PLANS

    if not request.user.is_superuser:
        return redirect("dashboard")

    seed_default_plans()
    plans = SubscriptionPlan.objects.filter(
        is_active=True, audience="school").order_by("sort_order", "id")
    total_schools = School.objects.count()

    if request.method == "POST":
        form = SchoolForm(request.POST, request.FILES)
        if form.is_valid():
            # The form asks explicitly whether this customer is standalone or a
            # new campus of a group. Resolve that before anything is written,
            # so a rejected choice cannot leave a half-created school behind.
            # A bare ``group_id`` is still honoured for older clients.
            from . import groups as _group_engine
            scope = (request.POST.get("school_scope")
                     or ("group" if request.POST.get("group_id")
                         else "standalone")).strip()
            if scope not in ("standalone", "group"):
                scope = "standalone"
            group = None
            if scope == "group":
                group = SchoolGroup.objects.filter(
                    pk=request.POST.get("group_id") or 0).first()
                if group is None:
                    messages.error(
                        request,
                        "Choose the school group this campus joins — or "
                        "switch the billing arrangement back to Standalone.")
                    return redirect("add_school")
                if group.capacity_reached():
                    messages.error(
                        request,
                        f"'{group.name}' has used its whole "
                        f"{group.seat_limit_display()}-school allowance. "
                        "Upgrade the group plan before adding another campus.")
                    return redirect("add_school")

            school = form.save()

            # Auto-generate a short unique school code (SCH0001, SCH0002, ...)
            if not school.code:
                seq = total_schools + 1
                while School.objects.filter(code=f"SCH{seq:04d}").exists():
                    seq += 1
                school.code = f"SCH{seq:04d}"
                school.save(update_fields=["code"])

            # Multi-campus: a school created inside a group belongs to the
            # group's account, so the group's plan (and its school allowance)
            # decide what this school gets — never a second, separate plan.
            if group is not None:
                try:
                    _group_engine.attach_school(group, school)
                except _group_engine.GroupPlanError as exc:
                    messages.error(request, str(exc))
                    school.delete()
                    return redirect("add_school")

            # Auto-provision: trial subscription + billing + module access
            from .plans import apply_plan_to_school
            plan_id = request.POST.get("plan_id")
            plan = None
            if group is not None and group.plan is not None and group.is_valid():
                # Already unlocked by the group's paid plan above.
                plan = group.plan
            elif group is None:
                plan = (SubscriptionPlan.objects.filter(
                    id=plan_id, audience="school").first() if plan_id else None)
            if plan is None:
                plan = SubscriptionPlan.objects.filter(
                    plan_type="trial", audience="school").first()
            if plan is not None:
                apply_plan_to_school(plan, school)
            else:
                from datetime import timedelta as _td
                SchoolSubscription.objects.update_or_create(
                    school=school,
                    defaults={"plan_type": "trial", "is_active": True,
                              "end_date": timezone.now().date() + _td(days=14)})
                SchoolBillingConfig.objects.get_or_create(school=school)
                SchoolFeatureAccess.objects.get_or_create(school=school)

            SystemEvent.objects.create(
                school=school,
                user=request.user,
                event_type="update",
                message=f"School '{school.name}' added",
                model_name="School",
                description=f"New school created on plan {plan.name if plan else 'Trial'}",
                ip_address=request.META.get("REMOTE_ADDR")
            )
            AuditLog.objects.create(
                user=request.user, school=school, action="Added school",
                action_type="create", action_details=f"School: {school.name}",
                model_name="School",
                ip_address=request.META.get("REMOTE_ADDR"))

            if group is not None:
                messages.success(
                    request,
                    f"{school.name} added to '{group.name}' as a new campus. "
                    "It inherits the group's plan and allowance — no separate "
                    "billing was created. Set its student ID number format in "
                    "System Settings → Student ID Format.")
            else:
                messages.success(
                    request,
                    f"{school.name} created as a standalone customer on the "
                    f"{plan.name if plan else 'Trial'} plan. Assign modules and "
                    "governance from School Governance anytime — and set its "
                    "student ID number format in System Settings → Student ID "
                    "Format.")
            return redirect("schools")
    else:
        form = SchoolForm()

    return render(request, "results/add_school.html", {
        "form": form, "plans": plans, "total_schools": total_schools,
        "groups": SchoolGroup.objects.select_related("plan")
        .annotate(schools_count=Count("schools")).order_by("name"),
        "active": "add_school",
    })



@login_required
@control_tower_required
def school_feature_access(request, school_id):
    school = get_object_or_404(School, id=school_id)
    access, created = SchoolFeatureAccess.objects.get_or_create(school=school)

    if request.method == "POST":
        form = SchoolFeatureAccessForm(request.POST, instance=access)
        if form.is_valid():
            form.save()
            return redirect("dashboard")
    else:
        form = SchoolFeatureAccessForm(instance=access)

    return render(request, "results/school_feature_access.html", {"form": form, "school": school})

@login_required
def add_user(request):
    """CEO Add User — SaaS account provisioning for any school.

    Two entry points on one page:
      * a **user** for an existing school (the original form), and
      * a **tuition-only client** — one submission creates the standalone
        tenant, assigns it a plan from the CENTRAL catalogue, opens its
        Tuition entitlement and creates the admin login that lands in the
        Tuition Room.
    """
    if not request.user.is_superuser:  # CEO only
        return redirect("dashboard")

    from .forms import TuitionClientCreationForm
    from .plans import apply_plan_to_school, seed_default_plans
    from .models import (SchoolBillingConfig, SchoolSubscription,
                         TuitionEntitlement, UserProfile)
    from django.contrib.auth.models import Group
    from django.db import transaction

    seed_default_plans()

    is_client_post = (request.method == "POST"
                      and request.POST.get("form_type") == "tuition_client")
    is_staff_record_post = (request.method == "POST"
                            and request.POST.get("form_type") == "staff_record")
    client_form = TuitionClientCreationForm(
        request.POST if is_client_post else None)

    if is_staff_record_post:
        # Control Tower can add a non-teaching staff record without creating
        # a login immediately — the same flow as School Admin → Add Staff.
        from .task_presets import apply_task_to_staff
        name = request.POST.get("name", "").strip()
        staff_role = request.POST.get("staff_role", "").strip()
        email = request.POST.get("email", "").strip()
        phone = request.POST.get("phone", "").strip()
        # Repeated `task` boxes: one person may be granted several modules.
        tasks = request.POST.getlist("task")
        school = School.objects.filter(
            pk=request.POST.get("school") or 0).first()
        if not name:
            messages.error(request, "Staff name is required.")
        elif staff_role not in dict(StaffRecord.ROLE_CHOICES):
            messages.error(request, "Please select a valid staff role.")
        elif school is None:
            messages.error(request, "Choose the school this staff member belongs to.")
        else:
            record = StaffRecord.objects.create(
                school=school, name=name, role=staff_role,
                email=email or None, phone=phone or None,
            )
            apply_task_to_staff(record, tasks)
            messages.success(
                request, f"Support staff '{name}' added at {school.name}.")
        return redirect("add_user")

    if is_client_post and client_form.is_valid():
        cd = client_form.cleaned_data
        with transaction.atomic():
            code = (cd.get("centre_code") or "").strip().upper()
            if not code or School.objects.filter(code=code).exists():
                seq = School.objects.count() + 1
                while School.objects.filter(code=f"TUI{seq:04d}").exists():
                    seq += 1
                code = f"TUI{seq:04d}"

            school = School.objects.create(
                name=cd["centre_name"], code=code,
                tenant_mode="tuition_only",
                email=cd.get("email") or None)

            # Billing is central: the SAME SubscriptionPlan catalogue every
            # other customer is billed from (a tuition-only tier is just
            # another row the CEO adds in System Settings).
            plan = SubscriptionPlan.objects.filter(
                pk=cd["plan_id"], is_active=True, audience="tuition").first()
            if plan is not None:
                apply_plan_to_school(plan, school)
            else:
                SchoolSubscription.objects.update_or_create(
                    school=school,
                    defaults={"plan_type": "trial", "is_active": True,
                              "end_date": timezone.now().date()
                              + timedelta(days=14)})
                SchoolBillingConfig.objects.get_or_create(school=school)

            # They bought THIS product, so the module flag is on whatever
            # the plan's preset happens to contain.
            access, _ = SchoolFeatureAccess.objects.get_or_create(school=school)
            access.tuition = True
            access.save(update_fields=["tuition"])

            TuitionEntitlement.objects.update_or_create(
                school=school,
                defaults={
                    "status": cd["entitlement_status"],
                    "plan": cd["tuition_plan"],
                    "start_date": timezone.now().date(),
                    "end_date": cd.get("end_date") or None,
                    "notes": "Provisioned from Control Tower → Add User",
                    "updated_by": request.user,
                })

            user = client_form.save(commit=False)
            user.role = "admin"
            user.school = school
            user.is_staff = True
            user.save()
            UserProfile.objects.update_or_create(
                user=user, defaults={"role": "admin", "school": school})
            group, _ = Group.objects.get_or_create(name="School Admin")
            user.groups.add(group)

        ip = request.META.get("REMOTE_ADDR")
        SystemEvent.objects.create(
            school=school, user=request.user, event_type="update",
            message=f"Tuition-only client '{school.name}' created",
            model_name="School",
            description=(f"Code {code} · plan {plan.name if plan else 'trial'}"
                         f" · {cd['entitlement_status']} tuition entitlement"),
            ip_address=ip)
        AuditLog.objects.create(
            user=request.user, school=school,
            action="Added tuition-only client", action_type="create",
            action_details=(f"Client: {school.name} ({code}) · login: "
                            f"{user.username}"),
            model_name="School", ip_address=ip)
        AuditLog.objects.create(
            user=request.user, school=school, action="Added user",
            action_type="create",
            action_details=f"User: {user.username} (admin, tuition-only client)",
            model_name="User", ip_address=ip)
        messages.success(
            request,
            f"{school.name} is live — code {code}, plan "
            f"{plan.name if plan else 'trial'}, Tuition Management "
            f"{cd['entitlement_status']}. {user.username} signs in and lands "
            "straight in the Tuition Room.")
        return redirect("ct_tuition_detail", school_id=school.pk)

    if request.method == "POST" and not is_client_post:
        form = CustomUserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            role = form.cleaned_data.get("role", "student")
            school = form.cleaned_data.get("school")
            SystemEvent.objects.create(
                school=school, user=request.user, event_type="update",
                message=f"User '{user.username}' created ({role})",
                model_name="User", description="Account provisioned",
                ip_address=request.META.get("REMOTE_ADDR"))
            AuditLog.objects.create(
                user=request.user, school=school, action="Added user",
                action_type="create", action_details=f"User: {user.username} ({role})",
                model_name="User",
                ip_address=request.META.get("REMOTE_ADDR"))
            messages.success(
                request, f"Account created for {user.username} "
                         f"({role.title()}){' at ' + school.name if school else ''}.")
            return redirect("user_list")
    else:
        form = CustomUserCreationForm()

    role_stats = {
        "admins": User.objects.filter(role="admin").count(),
        "teachers": User.objects.filter(role="teacher").count(),
        "students": User.objects.filter(role="student").count(),
        "total": User.objects.count(),
    }
    return render(request, "results/add_user.html", {
        "form": form,
        "client_form": client_form,
        "schools": School.objects.all().order_by("name"),
        "role_stats": role_stats,
        "staff_roles": StaffRecord.ROLE_CHOICES,
        "module_task_options": task_options(),
        "groups": SchoolGroup.objects.order_by("name"),
    })


# =========================================================
# SCHOOL GROUPS (multi-campus customers)
# =========================================================
# A group of schools is one commercial account: it owns the plan, the paid
# period and the school allowance, and results.groups cascades that plan to
# every member school. These screens are the Control Tower side of it; the
# group's own director gets the read-only Group Console below.
def _can_manage_groups(user):
    return bool(
        getattr(user, "is_superuser", False)
        or getattr(user, "role", "") in ("ceo", "super_admin"))


def _group_audit(request, group, action, details, action_type="update"):
    AuditLog.objects.create(
        user=request.user, school=None, action=action, action_type=action_type,
        module="billing", model_name="SchoolGroup", object_id=str(group.pk),
        action_details=details, ip_address=request.META.get("REMOTE_ADDR"))
    SystemEvent.objects.create(
        school=None, user=request.user, event_type="update",
        message=action, model_name="SchoolGroup",
        description=details, ip_address=request.META.get("REMOTE_ADDR"))


@login_required
def ct_groups(request):
    """Control Tower → School Groups: every multi-campus account, plus the
    create form. A group is where a group plan and its school allowance live."""
    from . import groups as group_engine
    from .plans import seed_default_plans

    if not _can_manage_groups(request.user):
        return redirect("dashboard")

    seed_default_plans()

    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        group_type = (request.POST.get("group_type") or "chain").strip()
        if group_type not in dict(SchoolGroup.GROUP_TYPES):
            group_type = "chain"
        director = User.objects.filter(
            pk=request.POST.get("director") or 0).first()

        if not name:
            messages.error(request, "A group name is required.")
            return redirect("ct_groups")
        if SchoolGroup.objects.filter(name__iexact=name).exists():
            messages.error(
                request, f"A group called '{name}' already exists.")
            return redirect("ct_groups")

        group = SchoolGroup.objects.create(
            name=name, group_type=group_type, director=director,
            email=(request.POST.get("email") or "").strip() or None,
            phone=(request.POST.get("phone") or "").strip() or None,
            address=(request.POST.get("address") or "").strip() or None,
            notes=(request.POST.get("notes") or "").strip(),
        )
        if director is not None and director.school_group_id is None:
            director.school_group = group
            director.save(update_fields=["school_group"])

        plan = SubscriptionPlan.objects.filter(
            pk=request.POST.get("plan_id") or 0, is_active=True,
            audience="group").first()
        if plan is not None:
            try:
                group_engine.apply_plan_to_group(
                    plan, group, updated_by=request.user)
            except group_engine.GroupPlanError as exc:
                messages.error(request, str(exc))
            else:
                _group_audit(
                    request, group, f"Group plan activated: {plan.name}",
                    f"{plan.name} · schools<={plan.schools_display} · "
                    f"{group.start_date} to {group.end_date}", "plan_assign")

        _group_audit(
            request, group, "Created school group",
            f"{group.name} ({group.code}) · {group.get_group_type_display()}",
            "create")
        messages.success(
            request,
            f"School group '{group.name}' created — code {group.code}. "
            "Add its schools and assign the group plan below.")
        return redirect("ct_group_detail", group_id=group.pk)

    # ---- Portfolio -----------------------------------------------------
    # One row per group with everything an owner monitors: plan, seats used
    # against allowed, students, teachers, cash collected and expiry. The
    # per-group numbers are aggregated in four queries (not per row), so the
    # page stays fast as the portfolio grows.
    from decimal import Decimal as _Dec

    from django.db.models import Sum as _Sum

    from modules.billing.models import LedgerEntry

    portfolio_groups = list(
        SchoolGroup.objects.select_related("plan", "director")
        .annotate(schools_count=Count("schools")).order_by("name"))

    students_by_group = {
        row["school__group_id"]: row["n"]
        for row in (Student.objects.filter(school__group__isnull=False)
                    .values("school__group_id").annotate(n=Count("id")))
    }
    teachers_by_group = {
        row["school__group_id"]: row["n"]
        for row in (Teacher.objects.filter(school__group__isnull=False)
                    .values("school__group_id").annotate(n=Count("id")))
    }
    revenue_by_group = {
        row["group_id"]: (row["amount"] or _Dec("0"))
        for row in (LedgerEntry.objects.filter(group__isnull=False,
                                               account="revenue")
                    .values("group_id").annotate(amount=_Sum("credit_amount")))
    }

    today = date.today()
    portfolio_rows = []
    totals = {"groups": len(portfolio_groups), "schools": 0, "students": 0,
              "teachers": 0, "revenue": _Dec("0"), "seats": 0,
              "seat_limit": 0, "unlimited": False, "expiring": 0,
              "needs_plan": 0}
    for group in portfolio_groups:
        revenue = revenue_by_group.get(group.pk, _Dec("0"))
        students = students_by_group.get(group.pk, 0)
        teachers = teachers_by_group.get(group.pk, 0)
        days_left = group.days_left() if group.end_date else None
        limit = group.seat_limit()
        expiring = bool(
            group.end_date and 0 <= (group.end_date - today).days <= 30
            and group.effective_status() != "suspended")
        if expiring:
            totals["expiring"] += 1
        if group.plan_id is None:
            totals["needs_plan"] += 1
        totals["schools"] += group.schools_count
        totals["students"] += students
        totals["teachers"] += teachers
        totals["revenue"] += revenue
        totals["seats"] += group.schools_count
        if limit:
            totals["seat_limit"] += limit
        else:
            totals["unlimited"] = True
        portfolio_rows.append({
            "group": group,
            "students": students,
            "teachers": teachers,
            "revenue": revenue,
            "days_left": days_left,
            "seat_limit": limit,
            "seat_pct": (int(min(group.schools_count / limit, 1) * 100)
                         if limit else 0),
            "expiring": expiring,
        })

    return render(request, "results/ct_groups.html", {
        "portfolio_rows": portfolio_rows,
        "portfolio": totals,
        # Kept for the create form and any older template includes.
        "group_rows": portfolio_rows,
        "group_count": totals["groups"],
        "total_grouped_schools": totals["schools"],
        "group_plans": group_engine.group_plan_choices(),
        "group_types": SchoolGroup.GROUP_TYPES,
        "directors": User.objects.filter(
            role="group_admin", school_group__isnull=True).order_by("username"),
        "active": "groups",
    })


@login_required
def ct_group_detail(request, group_id):
    """One group: plan/payment, schools, seats, member logins and unlocks."""
    from . import groups as group_engine

    if not _can_manage_groups(request.user):
        return redirect("dashboard")

    group = get_object_or_404(
        SchoolGroup.objects.select_related("plan", "director"), pk=group_id)
    member_form = None

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        # ---- invoice the group + collect by M-Pesa -----------------
        # This is the money path: the invoice reference is what the group
        # quotes on the paybill, and the provider callback activates the plan
        # for every campus — no operator presses Activate.
        if action == "create_invoice":
            from decimal import Decimal as _Decimal

            from modules.billing.models import SubscriptionInvoice
            from modules.billing.services.payment_orchestrator import (
                PaymentOrchestrator,
            )

            plan = SubscriptionPlan.objects.filter(
                pk=request.POST.get("invoice_plan") or group.plan_id or 0,
                is_active=True, audience="group").first()
            if plan is None:
                messages.error(
                    request, "Choose a School Group plan to invoice.")
                return redirect("ct_group_detail", group_id=group.pk)

            amount = None
            raw_amount = (request.POST.get("invoice_amount") or "").strip()
            if raw_amount:
                try:
                    amount = _Decimal(raw_amount)
                except Exception:
                    messages.error(request, "Invoice amount must be a number.")
                    return redirect("ct_group_detail", group_id=group.pk)

            invoice = SubscriptionInvoice.create_for_group(
                group=group, plan=plan, amount=amount)
            _group_audit(
                request, group, f"Group invoice issued: {invoice.invoice_number}",
                f"{plan.name} · KES {invoice.amount} · reference "
                f"{invoice.payment_reference}", "create")

            phone = (request.POST.get("phone") or "").strip()
            if phone:
                result = PaymentOrchestrator.initiate_payment(
                    school=None, invoice=invoice, phone=phone,
                    user=request.user)
                if result["success"]:
                    messages.success(
                        request,
                        f"{invoice.invoice_number} sent to {phone}. Once the "
                        f"group approves the prompt, {plan.name} activates for "
                        f"all {group.schools.count()} school(s) automatically.")
                else:
                    messages.error(
                        request,
                        f"Invoice {invoice.invoice_number} saved (reference "
                        f"{invoice.payment_reference}) but the M-Pesa prompt "
                        f"could not be sent: {result['message']}")
            else:
                messages.success(
                    request,
                    f"Invoice {invoice.invoice_number} issued — payment "
                    f"reference {invoice.payment_reference}. Quote it on the "
                    f"paybill or bank transfer; the callback activates "
                    f"{plan.name} for the whole group.")
            return redirect("ct_group_detail", group_id=group.pk)

        # ---- group profile ---------------------------------------
        if action == "update":
            name = (request.POST.get("name") or "").strip()
            if not name:
                messages.error(request, "A group name is required.")
            elif SchoolGroup.objects.filter(name__iexact=name).exclude(
                    pk=group.pk).exists():
                messages.error(request, f"'{name}' is already another group.")
            else:
                group.name = name
                group_type = (request.POST.get("group_type")
                              or group.group_type)
                if group_type in dict(SchoolGroup.GROUP_TYPES):
                    group.group_type = group_type
                group.director = User.objects.filter(
                    pk=request.POST.get("director") or 0).first()
                group.email = (request.POST.get("email") or "").strip() or None
                group.phone = (request.POST.get("phone") or "").strip() or None
                group.address = (request.POST.get("address") or "").strip() or None
                group.notes = (request.POST.get("notes") or "").strip()
                group.auto_renew = request.POST.get("auto_renew") == "on"
                group.save()
                if group.director is not None and not group.director.school_group_id:
                    group.director.school_group = group
                    group.director.save(update_fields=["school_group"])
                _group_audit(request, group, "Updated school group",
                             f"{group.name} ({group.code})")
                messages.success(request, "Group details saved.")
            return redirect("ct_group_detail", group_id=group.pk)

        # ---- payment → plan activation (unlocks every school) ----
        if action == "assign_plan":
            plan = SubscriptionPlan.objects.filter(
                pk=request.POST.get("plan_id") or 0, is_active=True).first()
            start = request.POST.get("start_date") or None
            end = request.POST.get("end_date") or None
            amount = None
            raw_amount = (request.POST.get("amount_paid") or "").strip()
            if raw_amount:
                try:
                    from decimal import Decimal as _Decimal
                    amount = _Decimal(raw_amount)
                except Exception:
                    messages.error(request, "Amount paid must be a number.")
                    return redirect("ct_group_detail", group_id=group.pk)
            from django.utils.dateparse import parse_date
            try:
                group_engine.apply_plan_to_group(
                    plan, group,
                    start_date=parse_date(start) if start else None,
                    end_date=parse_date(end) if end else None,
                    updated_by=request.user, amount_paid=amount,
                    payment_reference=(request.POST.get("payment_reference")
                                       or "").strip())
            except group_engine.GroupPlanError as exc:
                messages.error(request, str(exc))
            else:
                _group_audit(
                    request, group, f"Group plan activated: {plan.name}",
                    f"{plan.name} · {group.start_date} to {group.end_date} · "
                    f"paid={amount or 0} ref="
                    f"{group.last_payment_reference or '—'} · "
                    f"unlocked {group.schools.count()} school(s)", "plan_assign")
                messages.success(
                    request,
                    f"{plan.name} activated for {group.name}: "
                    f"{group.schools.count()} school(s) unlocked until "
                    f"{group.end_date:%d %b %Y}.")
            return redirect("ct_group_detail", group_id=group.pk)

        # ---- suspend / resume ------------------------------------
        if action == "toggle_status":
            group.status = "suspended" if group.status != "suspended" else (
                "active" if group.plan else "trial")
            group.save(update_fields=["status"])
            _group_audit(request, group, f"Group {group.get_status_display()}",
                         f"Status set to {group.get_status_display()}")
            messages.success(
                request, f"Group is now {group.get_status_display().lower()}.")
            return redirect("ct_group_detail", group_id=group.pk)

        # ---- membership -----------------------------------------
        if action in ("add_school", "remove_school"):
            school = School.objects.filter(
                pk=request.POST.get("school_id") or 0).first()
            if school is None:
                messages.error(request, "Choose a school first.")
            elif action == "add_school":
                if school.group_id and school.group_id != group.pk:
                    messages.error(
                        request,
                        f"{school.name} already belongs to "
                        f"{school.group.name}. Remove it there first.")
                else:
                    try:
                        group_engine.attach_school(group, school)
                    except group_engine.GroupPlanError as exc:
                        messages.error(request, str(exc))
                    else:
                        _group_audit(
                            request, group, "School added to group",
                            f"{school.name} → {group.name}", "create")
                        messages.success(
                            request,
                            f"{school.name} added to {group.name}"
                            + (" and unlocked by its plan."
                               if group.plan and group.is_valid()
                               else ". Assign the group plan to unlock it."))
            else:
                group_engine.detach_school(group, school)
                _group_audit(request, group, "School removed from group",
                             f"{school.name} × {group.name}", "delete")
                messages.success(
                    request, f"{school.name} removed from {group.name}.")
            return redirect("ct_group_detail", group_id=group.pk)

        # ---- group member login (director / group office) --------
        if action == "add_member":
            from .forms import CustomUserCreationForm
            data = request.POST.copy()
            data["role"] = "group_admin"
            data["school"] = ""
            data["school_group"] = str(group.pk)
            member_form = CustomUserCreationForm(data)
            if member_form.is_valid():
                member = member_form.save()
                _group_audit(
                    request, group, "Added group member",
                    f"Login: {member.username} (group admin)", "create")
                messages.success(
                    request,
                    f"{member.username} can sign in and lands in the "
                    f"{group.name} console.")
                return redirect("ct_group_detail", group_id=group.pk)
            messages.error(
                request, "Could not create that login — check the fields "
                         "below.")
        else:
            return redirect("ct_group_detail", group_id=group.pk)

    if member_form is None:
        from .forms import CustomUserCreationForm
        member_form = CustomUserCreationForm(
            initial={"role": "group_admin", "school_group": group.pk})

    from modules.billing.models import SubscriptionInvoice as _GroupInvoice

    return render(request, "results/ct_group_detail.html", {
        "group": group,
        "group_invoices": _GroupInvoice.objects.filter(group=group)
        .select_related("plan").order_by("-issued_at")[:6],
        "kpis": group_engine.group_kpis(group),
        "school_rows": group_engine.group_school_rows(group),
        "module_rows": group_engine.module_unlock_rows(group),
        "group_plans": group_engine.group_plan_choices(),
        "all_plans_count": SubscriptionPlan.objects.filter(
            is_active=True, audience="school").count(),
        "available_schools": group_engine.schools_available_for_group(group),
        "members": User.objects.filter(
            Q(school_group=group) | Q(directed_school_groups=group))
        .distinct().order_by("username"),
        "directors": User.objects.filter(role="group_admin").order_by(
            "username"),
        "group_types": SchoolGroup.GROUP_TYPES,
        "member_form": member_form,
        "active": "groups",
    })


#: Pages each group desk may open. The head office runs every page; each
#: persona opens only its own cumulative desk. A page that is not listed is
#: head-office only, so a group accountant can never read the whole portfolio.
GROUP_PAGE_PERSONAS = {
    "group_finance": ("head", "accountant"),
    "group_store": ("head", "store"),
    "group_kitchen": ("head", "chef"),
}


def _group_page(request):
    """The group a group login is working in, or a redirect response.

    Also stops one group desk from opening another desk's page: a store
    manager who types the head-office URL is sent back to the store overview,
    not shown enrolment, salaries or the audit trail.
    """
    from . import group_office
    from .group_access import group_home_name
    from .group_office import group_or_none

    group = group_or_none(request)
    if group is None:
        messages.error(request, "This account is not linked to a school group.")
        return None, redirect("dashboard")
    # base.html uses this to skip the cross-campus bar inside the head office
    # itself (which has its own scope selector).
    request.is_group_office = True

    who = group_office.persona(request.user)
    url_name = getattr(getattr(request, "resolver_match", None),
                       "url_name", "")
    allowed = GROUP_PAGE_PERSONAS.get(url_name, ("head",))
    if who not in allowed:
        if who == "none":
            messages.error(
                request,
                "This account runs a campus desk, not the group office. "
                "Open your school from the menu.")
            return None, redirect("dashboard")
        messages.error(
            request,
            "That page belongs to another group desk. Your login opens the "
            f"{who} desk only.")
        return None, redirect(group_home_name(request.user))
    return group, None


@login_required
def group_console(request):
    """The group head office: every campus side by side.

    Read-only across campuses — opening a campus desk is how work is changed,
    exactly as a campus admin would. Every figure is collective: enrolment,
    staffing, attendance, academic averages, fee collection and balances for
    the whole group.
    """
    from . import group_office, groups as group_engine

    group, error = _group_page(request)
    if error is not None:
        return error

    context = group_office.dashboard(request, group)
    # The overview template reads the dashboard context directly; the earlier
    # console's per-school rows, module matrix and member list were not used
    # here and cost a query per campus on every load.
    return render(request, "results/group_head_office.html", context)


@login_required
def group_students(request):
    """Every learner in the group, filterable by campus and searchable."""
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    query = (request.GET.get("q") or "").strip()
    state = (request.GET.get("state") or "").strip()
    rows, counts = group_office.student_register(group, campus, query, state)

    context = group_office.shell(request, group, "students", campus)
    context.update({"rows": rows, "counts": counts, "query": query,
                    "state": state, "scope_campus": campus})
    context["admission_forms"] = _group_admission_forms(group, campus)
    context["transfers"] = group_office.recent_transfers(group, campus)
    return render(request, "results/group_students.html", context)


@login_required
def group_transfer_letter(request, pk):
    """Printable letter for a parent whose learner changed campus.

    The head office hands this to the family. It names both campuses, both
    admission numbers, the move date and the term fees already paid at the
    old campus.
    """
    from .models import StudentTransfer

    group, error = _group_page(request)
    if error is not None:
        return error

    transfer = get_object_or_404(
        StudentTransfer.objects.select_related(
            "student", "previous_student", "from_school", "to_school",
            "moved_by"),
        pk=pk)
    if getattr(transfer.to_school, "group_id", None) != group.pk:
        raise Http404("This transfer is not in your group.")

    return render(
        request, "results/group_transfer_letter.html",
        {"group": group, "transfer": transfer,
         "learner": transfer.student, "today": date.today()})


@login_required
def group_transfers(request):
    """Every inter-campus move in the group, filterable by campus and term."""
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    term = (request.GET.get("term") or "").strip()
    report = group_office.transfers_report(group, campus, term)

    context = group_office.shell(request, group, "transfers", campus)
    context.update(report)
    context.update({
        "scope_campus": campus,
        "term_label_now": group_office.current_term_name(group),
    })
    return render(request, "results/group_transfers.html", context)


@login_required
def group_transfers_download(request, fmt):
    """Download the inter-campus transfers list as Excel or PDF.

    Uses the same campus and term filters as the page, so the file matches
    what the head office sees on screen.
    """
    from . import group_office
    from .report_exports import _excel_response, _pdf_response

    group, error = _group_page(request)
    if error is not None:
        return error
    if fmt not in ("excel", "pdf"):
        raise Http404("Unknown download format.")

    campus = group_office.scope_context(request, group)[0]
    term = (request.GET.get("term") or "").strip()
    report = group_office.transfers_report(group, campus, term)

    headers = ["Learner", "Old admission no", "New admission no",
               "From campus", "To campus", "Term", "Fees carried (KES)",
               "Moved on", "Moved by"]
    rows = []
    for t in report["rows"]:
        by = ""
        if t.moved_by_id:
            by = (t.moved_by.get_full_name()
                  or t.moved_by.username)
        rows.append([
            t.student.name,
            t.old_student_id or "—",
            t.new_student_id or t.student.student_id or "—",
            t.from_school.name,
            t.to_school.name,
            t.term or "—",
            f"{t.fees_paid:.2f}",
            f"{t.moved_at:%d %b %Y}",
            by or "—",
        ])

    title = f"{group.name} — inter-campus transfers"
    scope = campus.name if campus is not None else "All campuses"
    if term:
        scope = f"{scope} · {term}"
    subtitle = f"{scope} · {report['summary']['moves']} moves · KES {report['summary']['fees']:,.2f} carried"
    slug = "group_transfers"
    if campus is not None:
        slug += f"_{campus.pk}"
    if term:
        slug += f"_{term.replace(' ', '_').lower()}"

    if fmt == "excel":
        return _excel_response(
            title, headers, rows, slug, school=campus, subtitle=subtitle,
            org_name=group.name if campus is None else "")
    return _pdf_response(
        request, title, headers, rows, slug, school=campus, subtitle=subtitle)


class _StudentAlreadyMoved(Exception):
    """The origin row left the active register before this POST committed."""


def _clear_pending_messages(request):
    """Drop unread banners from an earlier submit of the same form.

    A resubmitted transfer form must show only the "already transferred"
    note, never the first submit's success banner again.
    """
    from django.contrib.messages import get_messages

    try:
        list(get_messages(request))
    except Exception:
        pass


def _transfer_date(transfer):
    """The day a move was recorded, in the school's local time."""
    when = transfer.moved_at
    if timezone.is_aware(when):
        when = timezone.localtime(when)
    return when.strftime("%d %b %Y")


def _recorded_transfer(student):
    """The move already recorded for this origin row, or ``None``.

    Used after a resubmitted form or a failed request, so the page can tell
    the head office what really happened rather than repeat "transferred" or
    claim a move that did not take place.
    """
    try:
        return (student.transfer_out.select_related("to_school")
                .order_by("-moved_at").first())
    except Exception:
        return None


@login_required
def group_student_transfer(request, pk):
    """Move one learner from this campus to another campus of the group.

    The origin register row stays with the campus that owns its fee and
    result history and is marked *transferred*. The receiving campus gets a
    new row carrying every personal detail, and a :class:`StudentTransfer`
    record keeps the term and the fees the family already paid, so the new
    campus can see the credit instead of billing the term again.
    """
    from . import group_office
    from .group_access import campus_queryset

    group, error = _group_page(request)
    if error is not None:
        return error

    student = get_object_or_404(
        Student.objects.select_related("school", "student_class"), pk=pk)
    if getattr(student.school, "group_id", None) != group.pk:
        raise Http404("This learner is not in your group.")

    if student.enrolment_state != "active":
        # A resubmitted form lands here. Say what really happened instead of
        # a generic refusal, and never move the learner a second time.
        done = _recorded_transfer(student)
        if done is not None:
            if request.method == "POST":
                _clear_pending_messages(request)
            messages.info(
                request,
                f"{student.name} was already transferred to "
                f"{done.to_school.name} on {_transfer_date(done)}. "
                "No second move was made.")
        else:
            messages.error(
                request,
                "Only an active learner can be transferred. "
                f"{student.name} is marked “{student.get_enrolment_state_display()}”.")
        return redirect(f"{reverse('group_students')}?campus={student.school_id}")

    campuses = list(campus_queryset(group).exclude(pk=student.school_id))
    classes = list(SchoolClass.objects.filter(school__in=campuses)
                   .select_related("school")
                   .order_by("school__name", "name"))
    term = group_office.current_term_name(group)
    fee_totals = Fee.objects.filter(
        student=student, term=term, date_paid__year=date.today().year,
    ).aggregate(total=Sum("amount"), payments=Count("id"))
    fees_paid = fee_totals["total"] or 0

    if not campuses:
        messages.info(
            request,
            "This group has only one campus, so there is nowhere to transfer to.")
        return redirect(f"{reverse('group_students')}?campus={student.school_id}")

    failure = None
    if request.method == "POST":
        target_id = (request.POST.get("to_school") or "").strip()
        target = next((c for c in campuses if str(c.pk) == target_id), None)
        class_id = (request.POST.get("student_class") or "").strip()
        klass = None
        if target is None:
            failure = "Choose the campus that will receive this learner."
        elif class_id:
            klass = next((k for k in classes
                          if str(k.pk) == class_id and k.school_id == target.pk),
                         None)
            if klass is None:
                failure = "That class is not on the receiving campus."

        keep_number = request.POST.get("keep_number") == "on"
        note = (request.POST.get("note") or "").strip()[:200]
        new_id = None
        if failure is None and keep_number:
            if (Student.objects.filter(school=target,
                                       student_id__iexact=student.student_id)
                    .exists()):
                failure = ("The receiving campus already has a learner with "
                           f"admission number {student.student_id}. "
                           "Issue a new number instead.")
            else:
                new_id = student.student_id

        if failure is None:
            from django.db import transaction

            from .models import StudentTransfer
            from .student_ids import generate_student_id

            try:
                with transaction.atomic():
                    # Lock the origin row: a double click, or the same form
                    # opened in two tabs, must not create two moves.
                    locked = Student.objects.select_for_update().get(
                        pk=student.pk)
                    if locked.enrolment_state != "active":
                        raise _StudentAlreadyMoved()
                    student = locked
                    new_id = new_id or generate_student_id(target, student)
                    moved = Student.objects.create(
                        school=target,
                        student_id=new_id,
                        name=student.name,
                        gender=student.gender,
                        date_of_birth=student.date_of_birth,
                        student_class=klass,
                        photo=student.photo.name or None,
                        parent_name=student.parent_name,
                        parent_phone=student.parent_phone,
                        father_email=student.father_email,
                        mother_email=student.mother_email,
                        student_type=student.student_type,
                        enrolment_state="active",
                        modified_by=request.user,
                    )
                    transfer = StudentTransfer.objects.create(
                        student=moved,
                        previous_student=student,
                        from_school=student.school,
                        to_school=target,
                        old_student_id=student.student_id,
                        new_student_id=new_id,
                        term=term,
                        academic_year=date.today().year,
                        fees_paid=fees_paid,
                        note=note,
                        moved_by=request.user,
                    )
                    # Show the term money on the receiving campus learner so
                    # nobody bills the family again. The row stays with the
                    # old campus (school, no ledger entry, no invoice link),
                    # so the cash is counted once.
                    if fees_paid > 0 and term in {t for t, _ in Fee.TERM_CHOICES}:
                        Fee.objects.create(
                            school=student.school,
                            student=moved,
                            amount=fees_paid,
                            term=term,
                            category="Fee",
                            payment_method="Transfer credit",
                            transaction_code=(
                                f"TRF-{transfer.pk:05d} · {student.school.name}"
                            )[:100],
                            notes=(
                                f"{term} fees paid at {student.school.name} "
                                "before the transfer."
                            )[:255],
                            date_paid=timezone.now(),
                            transfer_in=transfer,
                        )
                    from modules.admissions import services as admissions_services

                    admissions_services.set_student_state(
                        student, "transferred", actor=request.user,
                        note=(f"Transferred to {target.name} "
                              f"({new_id}).")[:255])
                    AuditLog.objects.create(
                        user=request.user, school=target,
                        action="Student transferred in", action_type="create",
                        action_details=(
                            f"{student.name} ({student.student_id}) from "
                            f"{student.school.name} as {new_id}. "
                            f"Fees paid for {term}: {fees_paid}."),
                        model_name="Student", object_id=str(moved.pk),
                        after={"school": target.name,
                               "student_id": new_id,
                               "from": student.school.name,
                               "term": term,
                               "fees_paid": str(fees_paid)},
                    )
            except _StudentAlreadyMoved:
                student.refresh_from_db()
                done = _recorded_transfer(student)
                if done is not None:
                    _clear_pending_messages(request)
                    messages.info(
                        request,
                        f"{student.name} was already transferred to "
                        f"{done.to_school.name} on {_transfer_date(done)}. "
                        "No second move was made.")
                else:
                    messages.error(
                        request,
                        f"{student.name} is no longer on the active register, "
                        "so no move was made.")
                return redirect(
                    f"{reverse('group_students')}?campus={student.school_id}")
            except Exception:
                import logging

                logging.getLogger(__name__).exception(
                    "Group student transfer failed for student %s", student.pk)
                # The atomic block rolled back, so nothing from this request
                # was saved. Check whether another tab moved the learner
                # while this form was open, and say so instead of blaming
                # the form. A failed check must never hide the message.
                done = None
                try:
                    student.refresh_from_db()
                    done = _recorded_transfer(student)
                except Exception:
                    logging.getLogger(__name__).exception(
                        "Could not re-read student %s after a failed transfer",
                        student.pk)
                if done is not None and student.enrolment_state != "active":
                    _clear_pending_messages(request)
                    messages.info(
                        request,
                        f"{student.name} was already transferred to "
                        f"{done.to_school.name} on {_transfer_date(done)}. "
                        "No second move was made.")
                    return redirect(
                        f"{reverse('group_students')}?campus={student.school_id}")
                failure = ("The transfer did not complete, and nothing from "
                           "this request was saved. Please try again.")

            if failure is None:
                # The move is committed. Tell the receiving campus admin;
                # a failed notice must not turn a saved move into an error
                # page, and the banner must say what really happened.
                import logging

                notified = None
                try:
                    notified = group_office.notify_transfer_in(transfer)
                except Exception:
                    logging.getLogger(__name__).exception(
                        "Transfer %s saved, but the campus notice failed",
                        transfer.pk)
                    notified = -1
                messages.success(
                    request,
                    f"{student.name} moved to {target.name} as {new_id}. "
                    f"The {term} fees paid at {student.school.name} "
                    f"({fees_paid}) travel with the record.")
                if notified == -1:
                    messages.warning(
                        request,
                        f"{student.name} is now on {target.name}, and the "
                        "move is saved. The notification to the receiving "
                        "campus admin could not be sent. Please tell the "
                        "campus admin directly.")
                return redirect(f"{reverse('group_students')}?campus={target.pk}")

        if failure:
            messages.error(request, failure)

    context = group_office.shell(request, group, "students", student.school)
    context.update({
        "student": student,
        "origin": student.school,
        "campuses": campuses,
        "classes": classes,
        "term": term,
        "fees_paid": fees_paid,
        "payment_count": fee_totals["payments"] or 0,
        "transfers": group_office.recent_transfers(group, student.school, 5),
        "scope_school": student.school,
    })
    return render(request, "results/group_student_transfer.html", context)


def _group_admission_forms(group, campus=None):
    """The Google Form each campus has connected, for sharing and download."""
    from .group_access import campus_queryset
    from modules.admissions.models import AdmissionFormConnection

    ids = ([campus.pk] if campus is not None else list(
        campus_queryset(group).values_list("pk", flat=True)))
    if not ids:
        return []
    return list(
        AdmissionFormConnection.objects.filter(school_id__in=ids)
        .select_related("school", "target_class")
        .order_by("school__name", "name"))


@login_required
def group_admission_links(request):
    """Download every campus Google Form link, one per line."""
    from .group_access import campus_queryset
    from modules.admissions.models import AdmissionFormConnection

    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    ids = ([campus.pk] if campus is not None else list(
        campus_queryset(group).values_list("pk", flat=True)))
    rows = (AdmissionFormConnection.objects.filter(school_id__in=ids)
            .select_related("school").order_by("school__name", "name"))

    lines = ["Campus\tForm\tCategory\tStatus\tLink"]
    for form in rows:
        lines.append("\t".join([
            form.school.name,
            form.name,
            form.category or "Admissions",
            "OPEN" if form.applications_open else "CLOSED",
            form.form_url,
        ]))
    if len(lines) == 1:
        lines.append("No Google Form is connected in this scope yet.")

    response = HttpResponse("\n".join(lines),
                            content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="admission-form-links.txt"'
    return response


@login_required
def group_staff(request):
    """Every staff record in the group, filterable by campus and role."""
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    query = (request.GET.get("q") or "").strip()
    role = (request.GET.get("role") or "").strip()
    rows, counts = group_office.staff_register(group, campus, query, role)

    context = group_office.shell(request, group, "staff", campus)
    context.update({"rows": rows, "counts": counts, "query": query,
                    "role": role, "scope_campus": campus,
                    "role_choices": StaffRecord.ROLE_CHOICES})
    return render(request, "results/group_staff.html", context)


@login_required
def group_attendance(request):
    """Attendance hub: overview, learner register, teachers and the week.

    The school admin meets these as separate screens; the head office gets one
    Attendance Overview button with the same work behind tabs, extended to
    every campus of the group.
    """
    from urllib.parse import urlencode

    from . import group_office
    from .group_access import is_group_head

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    tab_keys = [key for key, _label, _note in group_office.ATTENDANCE_TABS]
    tab = request.GET.get("tab") or "overview"
    if tab not in tab_keys:
        tab = "overview"

    raw_day = request.GET.get("date") or ""
    try:
        day = date.fromisoformat(raw_day) if raw_day else timezone.localdate()
    except ValueError:
        day = timezone.localdate()

    def back_to_hub(**extra):
        params = {"tab": tab, "date": day.isoformat()}
        if campus is not None:
            params["campus"] = campus.pk
        params.update(extra)
        return redirect(f"{reverse('group_attendance')}?{urlencode(params)}")

    # ---- Marking a learner register (head office only, one campus) ----
    if request.method == "POST" and tab == "students":
        if not is_group_head(request.user):
            messages.error(request, "Only the group head office can mark a register.")
            return back_to_hub()
        if campus is None:
            messages.error(request, "Choose a campus in the scope bar before marking a register.")
            return back_to_hub()

        post_class = SchoolClass.objects.filter(
            pk=request.POST.get("mark_class") or "", school=campus).first()
        if post_class is None:
            messages.error(request, "Choose a class before saving the register.")
            return back_to_hub()

        saved = 0
        for student in Student.objects.filter(school=campus, student_class=post_class):
            status = request.POST.get(f"status_{student.id}")
            if status in {"Present", "Absent", "Late"}:
                Attendance.objects.update_or_create(
                    student=student, date=day,
                    defaults={"status": status, "updated_by": request.user})
                saved += 1
        messages.success(
            request,
            f"Attendance saved for {saved} learner(s) in {post_class.name} "
            f"at {campus.name} on {day:%d %b %Y}.")
        return back_to_hub(mark_class=post_class.pk)

    context = group_office.shell(request, group, "attendance", campus)
    context.update({
        "scope_campus": campus,
        "target": group_office.ATTENDANCE_TARGET,
        "tab": tab,
        "tabs": group_office.ATTENDANCE_TABS,
        "day": day,
    })

    if tab == "students":
        query = (request.GET.get("q") or "").strip()
        status_filter = request.GET.get("status") or ""
        report = group_office.students_attendance_report(
            group, campus, day, query, status_filter)
        context.update(report)
        context.update({"query": query, "status_filter": status_filter,
                        "statuses": ["Present", "Absent", "Late"],
                        "can_mark": is_group_head(request.user) and campus is not None})

        mark_class = request.GET.get("mark_class") or ""
        if campus is not None and mark_class:
            selected = SchoolClass.objects.filter(
                pk=mark_class, school=campus).first()
            if selected is not None:
                marking_students = list(
                    Student.objects.filter(school=campus, student_class=selected)
                    .order_by("name"))
                context.update({
                    "mark_class": mark_class,
                    "mark_class_obj": selected,
                    "marking_students": marking_students,
                    "existing_marks": {
                        a.student_id: a.status for a in Attendance.objects.filter(
                            student__in=marking_students, date=day)},
                })
    elif tab == "teachers":
        context.update(group_office.teachers_attendance_report(group, campus, day))
    elif tab == "weekly":
        context.update(group_office.weekly_attendance_report(group, campus, day))
    else:
        context.update(group_office.attendance_report(group, campus))

    return render(request, "results/group_attendance.html", context)


def _academic_hub_chrome(request, context, active_tab):
    """Shared tab bar and school drill links for the group Academic Hub."""
    campus = context.get("scope_school")
    campus_qs = f"?campus={campus.pk}" if campus else ""
    context["hub_tab"] = active_tab
    context["hub_tabs"] = [
        {"key": "overview", "label": "Overview", "icon": "grid",
         "caption": "Averages and activity",
         "url": reverse("group_academics") + campus_qs,
         "active": active_tab == "overview"},
        {"key": "joint", "label": "Joint Exams", "icon": "book",
         "caption": "Create and monitor",
         "url": reverse("group_joint_exams") + campus_qs,
         "active": active_tab == "joint"},
        {"key": "results", "label": "Exam Results", "icon": "check",
         "caption": "Approved results register",
         "url": reverse("group_exam_results") + campus_qs,
         "active": active_tab == "results"},
    ]

    # School drill links keep the active tab's filters (search, exam, class,
    # subject) and only change the campus in scope.
    params = request.GET.copy()
    params.pop("campus", None)

    def _campus_url(pk):
        query = params.copy()
        if pk:
            query["campus"] = str(pk)
        encoded = query.urlencode()
        return f"{request.path}?{encoded}" if encoded else request.path

    links = [{
        "pk": "", "name": "All campuses", "code": "",
        "url": _campus_url(None), "selected": campus is None,
    }]
    for option in context.get("scope_options", []):
        links.append({
            "pk": option["pk"], "name": option["name"],
            "code": option.get("code", ""),
            "url": _campus_url(option["pk"]),
            "selected": bool(campus and campus.pk == option["pk"]),
        })
    context["hub_campus_links"] = links
    return context


@login_required
def group_academics(request):
    """Group Academic Hub: averages, approvals and uploads for every campus.

    Joint Exams and Exam Results are tabs of this hub. Their own URLs, views
    and POST targets stay unchanged so the head office can still open them
    directly.
    """
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    report = group_office.academics_report(group, campus)

    # Marks uploads and exam approval only exist per campus, so the hub lists
    # them for every campus in scope.
    from .group_access import campus_queryset

    campus_ids = ([campus.pk] if campus is not None else list(
        campus_queryset(group).values_list("pk", flat=True)))
    recent_uploads = list(
        ResultUpload.objects.filter(school_id__in=campus_ids)
        .select_related("school", "exam", "uploaded_by")
        .order_by("-created_at")[:10]) if campus_ids else []
    pending_approvals = list(
        ResultApproval.objects
        .filter(status="pending", result__school_id__in=campus_ids)
        .select_related("result__school", "result__student", "result__exam",
                        "submitted_by")
        .order_by("-created_at")[:10]) if campus_ids else []

    context = group_office.shell(request, group, "academics", campus)
    context.update(report)
    context.update({"scope_campus": campus,
                    "recent_uploads": recent_uploads,
                    "pending_approvals": pending_approvals})
    context = _academic_hub_chrome(request, context, "overview")
    return render(request, "results/group_academics.html", context)


@login_required
def group_joint_exams(request):
    """Joint Exams desk: list and create group exams, approvals and uploads."""
    from datetime import date

    from . import group_office, joint_exams
    from .models import GroupExam

    group, error = _group_page(request)
    if error is not None:
        return error
    campus = group_office.scope_context(request, group)[0]

    if request.method == "POST":
        try:
            exam = joint_exams.create_joint_exam(group, request.user, request.POST)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"{exam.get_exam_type_display()} '{exam.name}' created for "
                f"{exam.campuses.count()} campus(es). Each campus now has a "
                "normal exam for marks entry.",
            )
            return redirect("group_joint_exam_detail", pk=exam.pk)

    exams = list(
        GroupExam.objects.filter(group=group)
        .prefetch_related("campuses__school", "subjects")
    )
    rows = []
    for exam in exams:
        monitor = joint_exams.monitoring(exam)
        rows.append({
            "exam": exam,
            "campuses": exam.campuses.count(),
            "subjects": exam.subjects.count(),
            "totals": monitor["totals"],
        })
    # Pending approvals and uploads for every campus in scope, so the quick
    # actions (Upload Summary, Exam Approval) land on real lists.
    from .group_access import campus_queryset

    campus_ids = ([campus.pk] if campus is not None else list(
        campus_queryset(group).values_list("pk", flat=True)))
    recent_uploads = list(
        ResultUpload.objects.filter(school_id__in=campus_ids)
        .select_related("school", "exam", "uploaded_by")
        .order_by("-created_at")[:10]) if campus_ids else []
    pending_approvals = list(
        ResultApproval.objects
        .filter(status="pending", result__school_id__in=campus_ids)
        .select_related("result__school", "result__student", "result__exam",
                        "submitted_by")
        .order_by("-created_at")[:10]) if campus_ids else []
    context = group_office.shell(request, group, "academics", campus)
    context.update({
        "exams": rows,
        "campuses": joint_exams.campuses_in_group(group),
        "subject_options": joint_exams.available_subjects(group),
        "grading_systems": joint_exams.available_grading_systems(group),
        "exam_types": GroupExam.TYPE_CHOICES,
        "current_year": date.today().year,
        "form": request.POST if request.method == "POST" else {},
        "selected_campuses": [str(v) for v in request.POST.getlist("campuses")]
        if request.method == "POST" else [],
        "selected_subjects": [str(v) for v in request.POST.getlist("subjects")]
        if request.method == "POST" else [],
        "scope_campus": campus,
        "recent_uploads": recent_uploads,
        "pending_approvals": pending_approvals,
    })
    context = _academic_hub_chrome(request, context, "joint")
    return render(request, "results/group_joint_exams.html", context)


@login_required
def group_joint_exam_detail(request, pk):
    """Monitor one group exam, approve for schools, view joint results."""
    from . import group_office, joint_exams
    from .models import GroupExam

    group, error = _group_page(request)
    if error is not None:
        return error
    exam = get_object_or_404(GroupExam, pk=pk, group=group)
    campus = group_office.scope_context(request, group)[0]

    monitor = joint_exams.monitoring(exam)
    if campus is not None:
        rows = [row for row in monitor["rows"] if row["school"].pk == campus.pk]
        totals = {
            "campuses": len(rows),
            "batches": sum(r["batches"] for r in rows),
            "approved_batches": sum(r["approved_batches"] for r in rows),
            "submitted_batches": sum(r["submitted_batches"] for r in rows),
            "results": sum(r["results"] for r in rows),
            "pending": sum(r["pending_approvals"] for r in rows),
            "published": sum(1 for r in rows if r["published"]),
        }
        monitor = {
            "rows": rows, "subjects": monitor["subjects"], "totals": totals,
            "has_pending": any(row["has_pending"] for row in rows),
        }
    results = joint_exams.results_data(exam, campus=campus)
    context = group_office.shell(request, group, "academics", campus)
    campus_rows = []
    for row in exam.campuses.select_related("school").all():
        campus_rows.append({
            "pk": row.school_id,
            "name": row.school.name,
            "code": row.school.code,
            "selected": bool(campus and campus.pk == row.school_id),
        })
    context.update({
        "exam": exam,
        "monitoring": monitor,
        "results": results,
        "scope_campus": campus,
        "campus_filter_options": campus_rows,
        "grade_scale": results["grade_scale"],
    })
    return render(request, "results/group_joint_exam_detail.html", context)


@login_required
@require_POST
def group_joint_exam_action(request, pk, action):
    """Open/close entry, publish, archive or approve pending marks."""
    from . import joint_exams
    from .models import GroupExam, School

    group, error = _group_page(request)
    if error is not None:
        return error
    exam = get_object_or_404(GroupExam, pk=pk, group=group)

    # Keep the campus filter active after an action from the detail page.
    scope_raw = (request.POST.get("scope_campus") or request.GET.get("campus") or "").strip()
    scope_campus = None
    if scope_raw.isdigit():
        scope_campus = School.objects.filter(
            pk=int(scope_raw), group=group,
        ).first()

    def _back():
        url = reverse("group_joint_exam_detail", args=[exam.pk])
        return f"{url}?campus={scope_campus.pk}" if scope_campus else url

    if action in ("open", "close", "publish", "archive"):
        status = {
            "open": "open", "close": "closed",
            "publish": "published", "archive": "archived",
        }[action]
        joint_exams.set_exam_status(exam, status, request.user)
        messages.success(
            request,
            f"'{exam.name}' is now {exam.get_status_display().lower()}.",
        )
    elif action == "approve_all":
        totals = joint_exams.approve_pending_all(
            exam, request.user, campus=scope_campus,
        )
        scope_note = f" for {scope_campus.name}" if scope_campus else " across the exam"
        messages.success(
            request,
            f"Approved {totals['batches']} marks batch(es) and "
            f"{totals['approvals']} result approval(s){scope_note}.",
        )
    elif action == "approve_campus":
        school = get_object_or_404(
            School, pk=request.POST.get("campus"), group=group,
        )
        row = exam.campuses.filter(school=school).select_related(
            "school", "exam").first()
        if row is None:
            messages.error(request, "That campus is not part of this exam.")
        else:
            totals = joint_exams.approve_pending_for_campus(
                exam, row, request.user,
            )
            messages.success(
                request,
                f"{school.name}: approved {totals['batches']} batch(es) and "
                f"{totals['approvals']} result approval(s).",
            )
    else:
        messages.error(request, "Unknown action.")
    return redirect(_back())


@login_required
def group_joint_exam_export(request, pk, kind, fmt):
    """Download joint ranking or analysis as Excel or PDF."""
    from . import group_office, joint_exams
    from .models import GroupExam

    group, error = _group_page(request)
    if error is not None:
        return error
    exam = get_object_or_404(GroupExam, pk=pk, group=group)
    campus = group_office.scope_context(request, group)[0]
    if kind not in ("results", "analysis"):
        raise Http404("Unknown export")
    if fmt not in ("xlsx", "pdf"):
        raise Http404("Unknown format")
    return joint_exams.export_joint_exam(
        request, exam, kind=kind, fmt=fmt, campus=campus,
    )


@login_required
def group_finance(request):
    """The group accountant's desk: collections, balances and debtors."""
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    report = group_office.finance_report(group, campus)

    # One row per campus with money *and* the operational figures behind it
    # (learners, attendance, averages, approvals) so the accountant sees the
    # whole group, not just the ledger.
    ops_rows, ops_totals = group_office.campus_metrics(group)
    if campus is not None:
        ops_rows = [row for row in ops_rows if row["school"].pk == campus.pk]

    context = group_office.shell(request, group, "finance", campus)
    context.update(report)
    context.update({"scope_campus": campus, "ops_rows": ops_rows,
                    "ops_totals": ops_totals})
    return render(request, "results/group_finance.html", context)


@login_required
def group_store(request):
    """The group store manager's desk: every campus store on one screen.

    Stock, open purchase orders and kitchen requests are grouped across the
    group, and each campus row opens that school's own store desk, where the
    group store manager has the same rights as the school's store manager.
    """
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    report = group_office.store_report(group, campus)

    context = group_office.shell(request, group, "store", campus)
    context.update(report)
    context.update({"scope_campus": campus,
                    "persona": group_office.persona(request.user)})
    return render(request, "results/group_store.html", context)


@login_required
def group_kitchen(request):
    """The group chef's desk: meals, menus and requests for every campus."""
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    report = group_office.kitchen_report(group, campus)

    context = group_office.shell(request, group, "kitchen", campus)
    context.update(report)
    context.update({"scope_campus": campus,
                    "persona": group_office.persona(request.user)})
    return render(request, "results/group_kitchen.html", context)


@login_required
def group_reports(request):
    """One printable group report: every campus, every headline figure.

    The scope bar filters it: All campuses (the default) is the full group,
    a campus narrows the report to that school.
    """
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    start, end = group_office.parse_date_range(request)
    metrics = group_office.dashboard(
        request, group, start=start, end=end, all_time=True)
    academics = group_office.academics_report(
        group, campus, start=start, end=end)
    finance = group_office.finance_report(
        group, campus, start=start, end=end)

    # Charts for the printable report: the same figures as the tables below,
    # so the export page is a visual report and not only a spreadsheet.
    rows = metrics.get("campus_rows", [])
    charts = {
        "campus_compare": {
            "labels": [row["school"].name for row in rows],
            "scores": [row.get("score_value") for row in rows],
            "attendance": [row.get("attendance_pct") for row in rows],
            "collection": [row.get("collection_pct") for row in rows],
            "students": [row.get("students", 0) for row in rows],
        },
        "academics_campus": {
            "labels": [row["school"].name
                       for row in academics.get("campus_rows", [])],
            "values": [row.get("average")
                       for row in academics.get("campus_rows", [])],
            "entries": [row.get("entries", 0)
                        for row in academics.get("campus_rows", [])],
        },
        "academics_subjects": {
            "labels": [row.get("subject") or "Unassigned"
                       for row in academics.get("subject_rows", [])[:10]],
            "values": [row.get("average")
                       for row in academics.get("subject_rows", [])[:10]],
        },
        "finance_campus": {
            "labels": [row["school"].name
                       for row in finance.get("campus_rows", [])],
            "billed": [float(row.get("billed") or 0)
                       for row in finance.get("campus_rows", [])],
            "collected": [float(row.get("paid") or 0)
                          for row in finance.get("campus_rows", [])],
            "outstanding": [float(row.get("balance") or 0)
                            for row in finance.get("campus_rows", [])],
        },
    }
    charts.update(group_office.analytics_charts(group, campus, start=start, end=end))

    context = group_office.shell(request, group, "reports", campus)
    context.update({"metrics": metrics, "academics": academics,
                    "finance": finance, "scope_campus": campus,
                    "charts": charts,
                    "range_start": start, "range_end": end,
                    "range_label": group_office.range_label(start, end)})
    return render(request, "results/group_reports.html", context)


@login_required
def group_report_export(request, report_key, fmt):
    """Export one report for the whole group, or the campus in scope."""
    from . import group_report_exports

    group, error = _group_page(request)
    if error is not None:
        return error

    return group_report_exports.export(request, group, report_key, fmt)


@login_required
def group_campuses(request):
    """The group's campuses: one card per school, in one place.

    The sidebar used to send this button back to the overview anchor, which
    reloaded every chart on the dashboard. This page answers the question the
    button asks — which schools are in the group and how each one is doing —
    with the grouped portfolio figures only.
    """
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    rows, totals = group_office.campus_directory(group)
    if campus is not None:
        rows = [row for row in rows if row["school"].pk == campus.pk]

    context = group_office.shell(request, group, "campuses", campus)
    context.update({"rows": rows, "totals": totals, "scope_campus": campus,
                    "attention": group_office.attention_items(rows)})
    return render(request, "results/group_campuses.html", context)


def _group_analytics_data(group, campus, start, end):
    """All data and chart series for the group analytics board and preview."""
    from . import group_office

    report = group_office.analytics_report(group, campus, start=start, end=end)
    attendance = group_office.attendance_report(group, campus)
    finance = group_office.finance_report(group, campus, start=start, end=end)
    counts = finance.get("counts", {})
    finance_summary = {
        "invoices": counts.get("invoices", 0),
        "overdue": counts.get("overdue", 0),
        "overdue_amount": counts.get("overdue_amount", 0),
        "billed": counts.get("billed", 0),
        "paid": counts.get("paid", 0),
        "balance": counts.get("balance", 0),
        "collection_pct": counts.get("collection_pct"),
    }

    # Every tab and preview card reads the same chart series, built from the
    # reports above so the group keeps one set of queries for the request.
    charts = dict(report.get("charts", {}))
    charts.update(group_office.analytics_charts(
        group, campus, start=start, end=end))
    charts["fees"] = {
        "labels": ["Collected", "Outstanding"],
        "values": [round(float(finance_summary["paid"] or 0)),
                   round(float(finance_summary["balance"] or 0))],
        "pct": finance_summary["collection_pct"],
        "collected": group_office.money_short(finance_summary["paid"]),
        "outstanding": group_office.money_short(finance_summary["balance"]),
    }
    campus_rows = report.get("campus_rows", [])
    charts["campus_compare"] = {
        "labels": [row["school"].name for row in campus_rows],
        "scores": [row.get("score_value") for row in campus_rows],
        "attendance": [row.get("attendance_pct") for row in campus_rows],
        "collection": [row.get("collection_pct") for row in campus_rows],
        "students": [row.get("students", 0) for row in campus_rows],
        "teachers": [row.get("teachers", 0) for row in campus_rows],
    }
    academics_data = report.get("academics", {})
    charts["academics_campus"] = {
        "labels": [row["school"].name
                   for row in academics_data.get("campus_rows", [])],
        "values": [row.get("average") for row in
                   academics_data.get("campus_rows", [])],
        "entries": [row.get("entries", 0) for row in
                    academics_data.get("campus_rows", [])],
    }
    academics_subjects = academics_data.get("subject_rows", [])[:10]
    charts["academics_subjects"] = {
        "labels": [row.get("subject") or "Unassigned"
                   for row in academics_subjects],
        "values": [row.get("average") for row in academics_subjects],
    }
    charts["academics_exams"] = {
        "labels": [row.get("exam") or "Exam"
                   for row in academics_data.get("exam_rows", [])][:8],
        "values": [row.get("average")
                   for row in academics_data.get("exam_rows", [])][:8],
    }
    level_rows = charts.get("levels", {}).get("rows", [])
    charts["level_series"] = {
        "labels": [row.get("level") for row in level_rows],
        "values": [row.get("count", 0) for row in level_rows],
    }
    att_rows = attendance.get("campus_rows", [])
    charts["attendance_by_campus"] = {
        "labels": [row["school"].name for row in att_rows],
        "rates": [row.get("pct") for row in att_rows],
        "present": [row.get("present", 0) for row in att_rows],
        "absent": [row.get("absent", 0) for row in att_rows],
    }
    class_rows = attendance.get("class_rows", [])[:10]
    charts["attendance_classes"] = {
        "labels": [f"{row.get('label')} · {row.get('campus')}"
                   for row in class_rows],
        "rates": [row.get("pct") for row in class_rows],
    }
    finance_rows_chart = finance.get("campus_rows", [])
    charts["finance_campus"] = {
        "labels": [row["school"].name for row in finance_rows_chart],
        "billed": [float(row.get("billed") or 0)
                   for row in finance_rows_chart],
        "collected": [float(row.get("paid") or 0)
                      for row in finance_rows_chart],
        "outstanding": [float(row.get("balance") or 0)
                        for row in finance_rows_chart],
    }
    report["charts"] = charts
    attention = group_office.attention_items(report["campus_rows"])
    return report, attendance, finance, finance_summary, charts, attention


@login_required
def group_analytics(request):
    """Analytics for every campus (or the campus in scope).

    The school admin's Analytics button opens charts and comparisons; the head
    office's version of the same desk does that for the whole group, across
    every campus at once. The tabs mirror the school admin's analytics desk
    (overview, academics, attendance, finance, campuses) and never leave the
    analytics workspace for the main group dashboard.
    """
    from urllib.parse import urlencode

    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    start, end = group_office.parse_date_range(request)
    report, attendance, finance, finance_summary, charts, attention = (
        _group_analytics_data(group, campus, start, end))

    tabs = (
        ("overview", "Overview"),
        ("academics", "Academics"),
        ("attendance", "Attendance"),
        ("finance", "Finance"),
        ("campuses", "Campuses"),
        ("modify", "Custom analytics"),
    )
    tab = (request.GET.get("tab") or "overview").strip().lower()
    if tab not in {key for key, _label in tabs}:
        tab = "overview"

    base = reverse("group_analytics")
    campus_query = {"campus": campus.pk} if campus is not None else {}
    scope_query = dict(campus_query)
    if start is not None:
        scope_query["start"] = start.isoformat()
    if end is not None:
        scope_query["end"] = end.isoformat()
    tab_links = []
    for key, label in tabs:
        query = dict(scope_query)
        if key != "overview":
            query["tab"] = key
        tab_links.append({
            "key": key, "label": label, "active": key == tab,
            "url": base + ("?" + urlencode(query) if query else ""),
        })

    from . import group_analytics_custom as custom

    cards = custom.build_cards(report, attendance, finance, charts, attention)
    selected_view, view_token = custom.resolve_view(request, group)
    if selected_view is not None:
        config = custom.clean_config(selected_view.config)
    else:
        config = custom.group_config(group)
    hidden_sections, card_cols = custom.apply_config(cards, config)
    modify_groups = custom.catalog(cards, config)
    preview = (custom.preview_payload(cards, config, request.GET.get("preview"))
               if tab == "modify" else None)
    views = custom.view_options(request, group)
    view_name = (selected_view.name if selected_view is not None else
                 (custom.MY_VIEW_NAME if view_token == "my"
                  else "Group default"))
    filter_query = {}
    if campus is not None:
        filter_query["campus"] = campus.pk
    if start is not None:
        filter_query["start"] = start.isoformat()
    if end is not None:
        filter_query["end"] = end.isoformat()
    scope_qs = urlencode(filter_query)
    base_query = dict(filter_query)
    if view_token != "group":
        base_query["view"] = view_token
    base_qs = urlencode(base_query)

    context = group_office.shell(request, group, "data_analytics", campus)
    context.update(report)
    context.update({
        "scope_campus": campus,
        "attention": attention,
        "active_tab": tab,
        "analytics_tabs": tab_links,
        "hidden_sections": hidden_sections,
        "card_cols": card_cols,
        "modify_groups": modify_groups,
        "preview": preview,
        "views": views,
        "active_view": view_token,
        "active_view_obj": selected_view,
        "view_name": view_name,
        "view_scope": ("group" if view_token == "group" else "private"),
        "view_shared": bool(selected_view and selected_view.is_shared),
        "can_share": bool(selected_view is not None and
                          selected_view.name != custom.MY_VIEW_NAME and
                          selected_view.owner_id == request.user.id),
        "can_delete": bool(selected_view is not None and
                           selected_view.name != custom.MY_VIEW_NAME and
                           selected_view.owner_id == request.user.id),
        "cards_shown": sum(g["shown"] for g in modify_groups),
        "cards_total": sum(g["total"] for g in modify_groups),
        "scope_qs": scope_qs,
        "base_qs": base_qs,
        "today": date.today(),
        "attendance_rows": attendance.get("campus_rows", []),
        "attendance_classes": attendance.get("class_rows", []),
        "attendance_chronic": attendance.get("chronic", []),
        "attendance_totals": attendance.get("totals", {}),
        "finance_rows": finance.get("campus_rows", []),
        "finance_summary": finance_summary,
        "range_start": start,
        "range_end": end,
        "range_label": group_office.range_label(start, end),
        "range_clear_url": base + (
            "?" + urlencode({
                **({"tab": tab} if tab != "overview" else {}),
                **campus_query,
            })
            if ((tab != "overview") or campus_query)
            else ""
        ),
    })
    return render(request, "results/group_analytics.html", context)


def _group_analytics_custom_cards(group, campus, start, end):
    """Build the group analytics card catalogue for the current scope."""
    from . import group_analytics_custom as custom

    report, attendance, finance, _summary, charts, attention = (
        _group_analytics_data(group, campus, start, end))
    return custom.build_cards(report, attendance, finance, charts, attention)


def _group_analytics_back(request, view_token=""):
    """Return URL to the Custom analytics tab, keeping the scope filters."""
    from urllib.parse import urlencode

    query = {"tab": "modify"}
    for key in ("campus", "start", "end"):
        value = (request.GET.get(key) or "").strip()
        if value:
            query[key] = value
    if view_token and view_token != "group":
        query["view"] = view_token
    return reverse("group_analytics") + "?" + urlencode(query)


@login_required
def group_analytics_preview(request):
    """One card's preview markup for the group Custom analytics builder."""
    from . import group_analytics_custom as custom, group_office

    group, error = _group_page(request)
    if error is not None:
        return JsonResponse({"error": "Not allowed."}, status=403)
    campus = group_office.scope_context(request, group)[0]
    start, end = group_office.parse_date_range(request)
    cards = _group_analytics_custom_cards(group, campus, start, end)
    selected, _token = custom.resolve_view(request, group)
    config = (custom.clean_config(selected.config) if selected is not None
              else custom.group_config(group))
    payload = custom.preview_payload(cards, config, request.GET.get("card"))
    html = render_to_string("results/_group_analytics_preview.html",
                            {"preview": payload}, request=request)
    return JsonResponse({"html": html, "key": payload.get("key") or "",
                         "title": payload.get("title") or ""})


@login_required
@require_POST
def group_analytics_preferences(request):
    """Save the group default, My view or a named group analytics view."""
    from . import group_analytics_custom as custom, group_office
    from .models import GroupAnalyticsView

    group, error = _group_page(request)
    if error is not None:
        return error
    target = (request.POST.get("view") or "group").strip()
    campus = group_office.scope_context(request, group)[0]
    start, end = group_office.parse_date_range(request)
    cards = _group_analytics_custom_cards(group, campus, start, end)
    config = custom.config_from_post(request, cards)

    if target in ("", "group"):
        stored = custom.config_json(config)
        group.analytics_hidden_sections = stored["hidden_sections"]
        group.analytics_hidden_columns = stored["hidden_columns"]
        group.save(update_fields=["analytics_hidden_sections",
                                  "analytics_hidden_columns"])
        redirect_view = "group"
    elif target == "my":
        view = custom.my_view(group, request.user)
        if view is None:
            GroupAnalyticsView.objects.create(
                group=group, owner=request.user, name=custom.MY_VIEW_NAME,
                config=custom.config_json(config))
        else:
            view.config = custom.config_json(config)
            view.save(update_fields=["config", "updated_at"])
        redirect_view = "my"
    elif target.isdigit():
        view = custom.accessible_views(request, group).filter(
            pk=int(target)).first()
        if view is None:
            return HttpResponse("Unknown analytics view.", status=404)
        if view.owner_id != request.user.id:
            return HttpResponse("You cannot edit this view.", status=403)
        view.config = custom.config_json(config)
        view.save(update_fields=["config", "updated_at"])
        redirect_view = str(view.pk)
    else:
        return HttpResponse("Unknown analytics view.", status=404)

    messages.success(
        request,
        "Analytics board updated. Hidden cards stay in this catalogue so you "
        "can bring them back at any time.",
    )
    return redirect(_group_analytics_back(request, redirect_view))


@login_required
@require_POST
def group_analytics_view_create(request):
    """Create a private group analytics view from the current board."""
    from . import group_analytics_custom as custom, group_office
    from .models import GroupAnalyticsView

    group, error = _group_page(request)
    if error is not None:
        return error
    name = " ".join((request.POST.get("name") or "").split())[:80]
    if not name:
        messages.error(request, "Give the view a name first.")
        return redirect(_group_analytics_back(request))
    if name.lower() == custom.MY_VIEW_NAME.lower():
        name = f"{custom.MY_VIEW_NAME} copy"
    source = (request.POST.get("source") or "group").strip()
    source_view, _token = custom.resolve_view(request, group, source)
    config = (custom.clean_config(source_view.config)
              if source_view is not None else custom.group_config(group))
    existing = GroupAnalyticsView.objects.filter(
        group=group, owner=request.user, name=name).first()
    if existing is not None:
        messages.error(request, f"You already have a view called “{name}”.")
        return redirect(_group_analytics_back(request, str(existing.pk)))
    view = GroupAnalyticsView.objects.create(
        group=group, owner=request.user, name=name,
        config=custom.config_json(config))
    messages.success(
        request, f"“{name}” created. It is private until you share it.")
    return redirect(_group_analytics_back(request, str(view.pk)))


@login_required
@require_POST
def group_analytics_view_share(request):
    """Share or unshare one of the caller's saved group analytics views."""
    from . import group_analytics_custom as custom

    group, error = _group_page(request)
    if error is not None:
        return error
    raw = (request.POST.get("view") or "").strip()
    if not raw.isdigit():
        return HttpResponse("Unknown analytics view.", status=404)
    view = custom.accessible_views(request, group).filter(pk=int(raw)).first()
    if view is None:
        return HttpResponse("Unknown analytics view.", status=404)
    if view.owner_id != request.user.id:
        return HttpResponse("You cannot share this view.", status=403)
    if view.name == custom.MY_VIEW_NAME:
        messages.error(
            request,
            "My view is your private layer. Create a named view to share it.")
        return redirect(_group_analytics_back(request, "my"))
    view.is_shared = not view.is_shared
    view.save(update_fields=["is_shared", "updated_at"])
    messages.success(
        request,
        (f"“{view.name}” is now shared with the group head office."
         if view.is_shared else f"“{view.name}” is private again."))
    return redirect(_group_analytics_back(request, str(view.pk)))


@login_required
@require_POST
def group_analytics_view_delete(request):
    """Delete a saved group analytics view (never the group default)."""
    from . import group_analytics_custom as custom

    group, error = _group_page(request)
    if error is not None:
        return error
    raw = (request.POST.get("view") or "").strip()
    if not raw.isdigit():
        return HttpResponse("Unknown analytics view.", status=404)
    view = custom.accessible_views(request, group).filter(pk=int(raw)).first()
    if view is None:
        return HttpResponse("Unknown analytics view.", status=404)
    if view.owner_id != request.user.id:
        return HttpResponse("You cannot delete this view.", status=403)
    name = view.name
    view.delete()
    messages.success(
        request, f"“{name}” deleted. The group default is unchanged.")
    return redirect(_group_analytics_back(request))


def _group_chart_table(key, charts):
    """(headers, rows) for one group chart card, from its chart data."""
    def series(labels, columns):
        labels = labels or []
        headers = ["Label"] + [c[0] for c in columns]
        rows = []
        for index, label in enumerate(labels):
            row = [str(label)]
            for _name, values in columns:
                value = values[index] if values and index < len(values) else ""
                row.append("" if value is None else str(value))
            rows.append(row)
        return headers, rows

    def pair(series_data, first="Label", second="Value"):
        series_data = series_data or {}
        return series(series_data.get("labels"),
                      [(second, series_data.get("values") or [])])

    if key == "ov_subjects_chart":
        return pair(charts.get("subjects"), "Subject", "Average marks")
    if key == "ac_subjects_chart":
        return pair(charts.get("academics_subjects"), "Subject", "Average marks")
    if key == "ov_trend_chart":
        return pair(charts.get("trend"), "Exam", "Average marks")
    if key == "ac_exams_chart":
        return pair(charts.get("academics_exams"), "Exam", "Average marks")
    if key == "ac_campus_chart":
        data = charts.get("academics_campus") or {}
        return series(data.get("labels"), [
            ("Average score", data.get("values") or []),
            ("Entries", data.get("entries") or [])])
    if key in ("ov_levels_chart", "ac_levels_chart"):
        rows = (charts.get("levels") or {}).get("rows") or []
        if rows:
            return ["Level", "Results"], [
                [str(r.get("level", "")), str(r.get("count", 0))] for r in rows]
        return pair(charts.get("level_series"), "Level", "Results")
    if key in ("ov_fees_chart", "fi_fees_chart"):
        return pair(charts.get("fees"), "Bucket", "Amount")
    if key in ("ov_attendance_chart", "at_trend_chart"):
        data = charts.get("attendance") or {}
        return series(data.get("labels"), [
            ("Present", data.get("present") or []),
            ("Absent", data.get("absent") or [])])
    if key in ("ov_campus_chart", "ca_scorecard_chart", "ca_radar_chart"):
        data = charts.get("campus_compare") or {}
        return series(data.get("labels"), [
            ("Avg score", data.get("scores") or []),
            ("Attendance %", data.get("attendance") or []),
            ("Collection %", data.get("collection") or [])])
    if key == "ca_students_chart":
        data = charts.get("campus_compare") or {}
        return series(data.get("labels"), [
            ("Students", data.get("students") or []),
            ("Teachers", data.get("teachers") or [])])
    if key == "fi_monthly_chart":
        return pair(charts.get("finance_monthly"), "Month", "Collected")
    if key == "fi_campus_chart":
        data = charts.get("finance_campus") or {}
        return series(data.get("labels"), [
            ("Billed", data.get("billed") or []),
            ("Collected", data.get("collected") or []),
            ("Outstanding", data.get("outstanding") or [])])
    if key == "at_campus_chart":
        data = charts.get("attendance_by_campus") or {}
        return series(data.get("labels"), [
            ("Present", data.get("present") or []),
            ("Absent", data.get("absent") or []),
            ("Rate %", data.get("rates") or [])])
    if key == "at_status_chart":
        return pair(charts.get("attendance_status"), "Status", "Marks")
    if key == "at_classes_chart":
        data = charts.get("attendance_classes") or {}
        return series(data.get("labels"), [("Rate %", data.get("rates") or [])])
    return [], []


def _group_analytics_export_pack(request, group):
    """Chosen cards and visible columns of the active group analytics view."""
    from . import group_analytics_custom as custom, group_office

    campus = group_office.scope_context(request, group)[0]
    start, end = group_office.parse_date_range(request)
    report, attendance, finance, _summary, charts, attention = (
        _group_analytics_data(group, campus, start, end))
    cards = custom.build_cards(report, attendance, finance, charts, attention)
    selected_view, view_token = custom.resolve_view(request, group)
    if selected_view is not None:
        config = custom.clean_config(selected_view.config)
    else:
        config = custom.group_config(group)
    hidden, card_cols = custom.apply_config(cards, config)
    view_name = (selected_view.name if selected_view is not None else
                 (custom.MY_VIEW_NAME if view_token == "my"
                  else "Group default"))
    scope_parts = [campus.name if campus is not None else "All campuses"]
    if start is not None or end is not None:
        scope_parts.append(group_office.range_label(start, end))
    if selected_view is not None or view_token == "my":
        scope_parts.append(view_name)
    sections = []
    for card in cards:
        if card["key"] in hidden:
            continue
        headers = list(card.get("headers") or [])
        rows = list(card.get("rows") or [])
        if card.get("kind") == "chart" or not headers:
            headers, rows = _group_chart_table(card["key"], charts)
            if not headers:
                headers, rows = ["Note"], [[card.get("subtitle") or "Chart card"]]
        else:
            kept = card_cols.get(card["key"]) or list(range(len(headers)))
            headers = [headers[i] for i in kept if i < len(headers)]
            rows = [[row[i] if i < len(row) else "" for i in kept]
                    for row in rows]
        sections.append({
            "key": card["key"], "tab": card["tab"],
            "tab_label": card.get("tab_label", ""),
            "title": card["title"],
            "subtitle": card.get("subtitle", ""),
            "headers": headers, "rows": rows,
            "empty": card.get("empty") or "No data in this scope yet.",
            "ncols": max(len(headers), 1),
        })
    return {
        "group": group, "sections": sections, "view_name": view_name,
        "scope_label": " · ".join(scope_parts),
    }


@login_required
def group_analytics_export_xlsx(request):
    """Excel workbook: summary + one sheet per chosen group analytics card."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from django.utils import timezone as _tz
    from . import analytics as ana

    group, error = _group_page(request)
    if error is not None:
        return error
    pack = _group_analytics_export_pack(request, group)
    wb = Workbook()
    used = set()
    ws = wb.active
    ws.title = ana._sheet_title("Summary", used)
    ws["A1"] = group.name
    ws["A1"].font = Font(bold=True, size=15, color="12305A")
    ws["A2"] = f"Group analytics · {pack['view_name']} · {pack['scope_label']}"
    ws["A2"].font = Font(size=10, color="64748B")
    ws["A3"] = _tz.localtime().strftime("Exported %d %b %Y, %H:%M")
    ws["A3"].font = Font(size=9, color="94A3B8")
    row = 5
    ws.cell(row=row, column=1, value="Cards in this export").font = Font(bold=True)
    row += 1
    for section in pack["sections"]:
        ws.cell(row=row, column=1, value=section["title"])
        ws.cell(row=row, column=2, value=section.get("tab_label", ""))
        row += 1
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 22

    head_fill = PatternFill("solid", fgColor="087F5B")
    head_font = Font(bold=True, color="FFFFFF", size=10)
    for section in pack["sections"]:
        ws = wb.create_sheet(ana._sheet_title(section["title"], used))
        ws["A1"] = section["title"]
        ws["A1"].font = Font(bold=True, size=13, color="12305A")
        ws["A2"] = section.get("subtitle") or section.get("tab_label", "")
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
                    ws.cell(row=row, column=col,
                            value=ana._cell_text(value))
                row += 1
        else:
            ws.cell(row=row, column=1, value=section.get("empty"))
        for col in range(1, min(max(len(headers), 3), 12) + 1):
            ws.column_dimensions[get_column_letter(col)].width = 18
        ws.sheet_view.showGridLines = False
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    wb.save(response)
    response["Content-Disposition"] = (
        'attachment; filename="group_analytics_workbook.xlsx"')
    return response


@login_required
def group_analytics_export_csv(request):
    """ZIP of one CSV per chosen card, plus summary and filters."""
    import csv
    import io
    import zipfile
    from django.utils import timezone as _tz

    group, error = _group_page(request)
    if error is not None:
        return error
    pack = _group_analytics_export_pack(request, group)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        summary = io.StringIO()
        writer = csv.writer(summary)
        writer.writerow([group.name, "Group analytics export"])
        writer.writerow(["View", pack["view_name"]])
        writer.writerow(["Filters", pack["scope_label"]])
        writer.writerow(["Exported", _tz.localtime().strftime("%d %b %Y %H:%M")])
        writer.writerow([])
        writer.writerow(["Card", "Section"])
        for section in pack["sections"]:
            writer.writerow([section["title"], section.get("tab_label", "")])
        zf.writestr("summary.csv", summary.getvalue())
        for index, section in enumerate(pack["sections"], 1):
            out = io.StringIO()
            writer = csv.writer(out)
            writer.writerow([section["title"]])
            if section.get("subtitle"):
                writer.writerow([section["subtitle"]])
            writer.writerow([])
            if section.get("headers"):
                writer.writerow(section["headers"])
                for row in section.get("rows") or []:
                    writer.writerow([str(c) if c is not None else "" for c in row])
            else:
                writer.writerow([section.get("empty")])
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "_"
                           for ch in section["key"])[:40]
            zf.writestr(f"{index:02d}_{safe}.csv", out.getvalue())
        zf.writestr("filters.txt", "\n".join([
            f"Group: {group.name}",
            f"View: {pack['view_name']}",
            f"Filters: {pack['scope_label']}",
            f"Exported: {_tz.localtime().strftime('%d %b %Y %H:%M')}",
        ]) + "\n")
    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = (
        'attachment; filename="group_analytics_csv.zip"')
    return response


@login_required
def group_analytics_export_pdf(request):
    """Branded PDF board pack of the chosen group analytics cards."""
    from django.utils import timezone as _tz
    from .group_analytics_custom import TABS

    group, error = _group_page(request)
    if error is not None:
        return error
    pack = _group_analytics_export_pack(request, group)
    tab_order = [key for key, _label in TABS]
    labels = dict(TABS)
    groups = []
    for tab_key in tab_order:
        tab_sections = [s for s in pack["sections"] if s["tab"] == tab_key]
        if not tab_sections:
            continue
        rendered_sections = []
        for section in tab_sections:
            rendered_sections.append({
                "title": section["title"],
                "subtitle": section.get("subtitle", ""),
                "headers": section.get("headers") or [],
                "rows": [[{"v": c if c is not None else ""} for c in row]
                         for row in (section.get("rows") or [])],
                "ncols": max(len(section.get("headers") or []), 1),
                "empty": section.get("empty") or "No data in this scope yet.",
                "insights": [],
            })
        groups.append({"tab_label": labels.get(tab_key, tab_key),
                       "sections": rendered_sections})
    html_content = render_to_string("results/analytics_pdf.html", {
        "title": "Group Analytics Board Pack",
        "school_logo_url": "",
        "school_name": group.name,
        "report_heading": "Group Analytics Board Pack",
        "subtitle": f"{pack['view_name']} · {pack['scope_label']}",
        "today": _tz.localdate(),
        "watermark": (group.name[:14].upper() if group.name else "GROUP"),
        "kpi_band": [],
        "kpi_w": 100,
        "insights": [
            f"Cards: {len(pack['sections'])} · View: {pack['view_name']} · Scope: {pack['scope_label']}",
        ],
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
    response["Content-Disposition"] = (
        'attachment; filename="group_analytics_board_pack.pdf"')
    return response


@login_required
def group_exam_results(request):
    """Approved exam results, every campus, filterable across the group."""
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    campus = group_office.scope_context(request, group)[0]
    report = group_office.exam_results_register(
        group, campus,
        exam=(request.GET.get("exam") or "").strip(),
        klass=(request.GET.get("class") or "").strip(),
        subject=(request.GET.get("subject") or "").strip(),
        query=(request.GET.get("q") or "").strip())

    context = group_office.shell(request, group, "exam_results", campus)
    context.update(report)
    context.update({"scope_campus": campus})
    context = _academic_hub_chrome(request, context, "results")
    return render(request, "results/group_exam_results.html", context)


def _group_member(group, member_id):
    """One login that belongs to this group, or ``None``.

    Only logins linked to the group can be changed from its Members page, and
    platform owners (CEO / super admin) are never touched from a tenant.
    """
    from django.db.models import Q as _Q

    member = (User.objects.filter(_Q(school_group=group) |
                                  _Q(directed_school_groups=group),
                                  pk=member_id)
              .distinct().first())
    if member is None:
        return None
    if member.is_superuser or member.role in ("ceo", "super_admin"):
        return None
    return member


def _group_member_create(request, group):
    """Create a group member with a login the head office can hand over."""
    import re

    from . import group_office

    first_name = (request.POST.get("first_name") or "").strip()
    last_name = (request.POST.get("last_name") or "").strip()
    username = (request.POST.get("username") or "").strip()
    email = (request.POST.get("email") or "").strip()
    role = (request.POST.get("role") or "").strip()
    staff_choice = (request.POST.get("staff_role") or "").strip()
    password = request.POST.get("password") or ""
    confirm = request.POST.get("password_confirm") or ""
    campus_id = (request.POST.get("campus") or "").strip()

    allowed_roles = {key for key, _label in group_office.GROUP_MEMBER_ROLES}
    campus = None
    if campus_id.isdigit():
        from .group_access import campus_queryset

        campus = campus_queryset(group).filter(pk=int(campus_id)).first()
    # Only the group head office works across every campus. Every other role
    # holds a staff or teacher record at one school, and that record is what
    # opens its desk.
    needs_campus = role != "group_admin"
    staff_role_options = {key for key, _ in group_office.GROUP_STAFF_ROSTER_ROLES}

    if not username:
        messages.error(request, "Choose a username for the new member.")
    elif not re.match(r"^[\w.@+-]+$", username):
        messages.error(
            request,
            "Usernames may contain letters, digits and @ . + - _ only.")
    elif User.objects.filter(username__iexact=username).exists():
        messages.error(request, f"The username '{username}' is already taken.")
    elif role not in allowed_roles:
        messages.error(request, "Choose a valid login role for the new member.")
    elif needs_campus and campus is None:
        messages.error(
            request,
            "Choose the campus this member works in. Only the group head "
            "office works across every campus; every other role belongs to "
            "one school in the group.")
    elif (role == "staff" and staff_choice
          and staff_choice not in staff_role_options):
        messages.error(
            request, "Choose a valid staff role for the new member.")
    elif len(password) < 6:
        messages.error(request, "The password must be at least 6 characters.")
    elif password != confirm:
        messages.error(request, "The two passwords do not match.")
    else:
        from django.db import transaction

        from .models import StaffRecord, Teacher

        # A group head office login works across every campus, so it is never
        # attached to one school.
        if role == "group_admin":
            campus = None
        # Personas are ordinary staff logins; their own roster role is what
        # opens the accountant, store or kitchen desk for them.
        login_role = (
            "staff" if role in group_office.GROUP_MEMBER_STAFF_ROLES else role)
        staff_role = group_office.GROUP_MEMBER_STAFF_ROLES.get(role)
        if role == "staff":
            # Ordinary staff take the roster role the head office picked, so a
            # bursar or secretary is listed as one on the school staff pages.
            staff_role = (staff_choice
                          or group_office.DEFAULT_STAFF_ROSTER_ROLE)
        # Teacher.email is unique, so a second teacher with the same address is
        # saved without it rather than failing the whole create.
        email_taken = (role == "teacher" and bool(email)
                       and Teacher.objects.filter(
                           email__iexact=email).exists())
        # One transaction: if the staff or teacher record cannot be written,
        # the login is rolled back too, so no member is left half-created.
        with transaction.atomic():
            member = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                role=login_role,
                school=campus,
                school_group=group,
                must_change_password=True,
            )
            if staff_role and campus is not None:
                StaffRecord.objects.create(
                    school=campus, user=member, role=staff_role,
                    name=member.get_full_name() or member.username,
                    email=email or None,
                )
            if role == "teacher" and campus is not None:
                # The teacher portal resolves its Teacher record from the
                # login. Creating it also creates the staff record and the
                # permission row, through the model signals.
                Teacher.objects.create(
                    school=campus, user=member,
                    full_name=member.get_full_name() or member.username,
                    email=None if email_taken else (email or None),
                )
        where = campus.name if campus is not None else "the group head office"
        messages.success(
            request,
            f"{member.get_full_name() or member.username} added to {where}. "
            f"Login — username: {username}. They will be asked to choose a new "
            "password on first sign-in.")
    return redirect("group_members")


def _group_member_credentials(request, group):
    """Change a member's username, password or access from the Members page."""
    import re

    member = _group_member(group, request.POST.get("member") or 0)
    if member is None:
        messages.error(request, "That member is not part of this group.")
        return redirect("group_members")

    username = (request.POST.get("new_username") or "").strip()
    password = request.POST.get("new_password") or ""
    is_active = request.POST.get("is_active") == "on"
    changed = []

    if username and username.lower() != member.username.lower():
        if not re.match(r"^[\w.@+-]+$", username):
            messages.error(
                request,
                "Usernames may contain letters, digits and @ . + - _ only.")
            return redirect("group_members")
        if User.objects.filter(username__iexact=username).exclude(
                pk=member.pk).exists():
            messages.error(request, f"The username '{username}' is already taken.")
            return redirect("group_members")
        member.username = username
        changed.append("username")

    if password:
        if len(password) < 6:
            messages.error(request, "The password must be at least 6 characters.")
            return redirect("group_members")
        member.set_password(password)
        member.must_change_password = True
        changed.append("password")

    if member.is_active != is_active:
        member.is_active = is_active
        changed.append("access" if is_active else "access (sign-in blocked)")

    if changed:
        member.save()
        messages.success(
            request,
            f"Updated {member.get_full_name() or member.username}: "
            f"{', '.join(changed)}.")
    else:
        messages.info(request, "Nothing changed — the credentials are as they were.")
    return redirect("group_members")


@login_required
def group_members(request):
    """Everyone with a login in this group, and the tools to add or fix one.

    The head office can create a member (with the login it hands over) and
    reset an existing member's username or password, so credentials are
    managed from the group instead of by editing a database row.
    """
    from . import group_office
    from .group_access import is_group_head

    group, error = _group_page(request)
    if error is not None:
        return error

    if request.method == "POST":
        if not is_group_head(request.user):
            messages.error(
                request,
                "Only the group head office can add or change group logins.")
            return redirect("group_members")
        action = (request.POST.get("action") or "").strip()
        if action == "create":
            return _group_member_create(request, group)
        if action == "credentials":
            return _group_member_credentials(request, group)
        messages.error(request, "That action is not available on this page.")
        return redirect("group_members")

    from .group_access import campus_queryset

    member_list = list(group_office.members(group))
    counts = {
        "total": len(member_list),
        "head_office": sum(1 for m in member_list if not m.school_id),
        "campus": sum(1 for m in member_list if m.school_id),
        "blocked": sum(1 for m in member_list if not m.is_active),
    }

    context = group_office.shell(request, group, "members")
    context.update({
        "members": member_list,
        "counts": counts,
        "member_roles": group_office.GROUP_MEMBER_ROLES,
        "staff_roles": group_office.GROUP_STAFF_ROSTER_ROLES,
        "default_staff_role": group_office.DEFAULT_STAFF_ROSTER_ROLE,
        "campuses": campus_queryset(group),
        "can_manage": is_group_head(request.user),
    })
    return render(request, "results/group_members.html", context)


@login_required
def group_audit(request):
    """Recent activity across every campus in the group."""
    from . import group_office

    group, error = _group_page(request)
    if error is not None:
        return error

    context = group_office.shell(request, group, "audit")
    context.update({"entries": group_office.audit_feed(group)})
    return render(request, "results/group_audit.html", context)


@login_required
def group_campus_switch(request, school_id):
    """Remember which campus a group login is working in, then open a desk.

    Switching is restricted to the login's own group, and the destination is
    picked from a fixed allow-list so the parameter can never be used as an
    open redirect.
    """
    from .group_access import CAMPUS_SESSION_KEY, group_for

    group = group_for(request.user)
    if group is None:
        messages.error(request, "This account is not linked to a school group.")
        return redirect("dashboard")

    school = get_object_or_404(School, pk=school_id, group=group)
    request.session[CAMPUS_SESSION_KEY] = school.pk

    destinations = {
        "admin": "school_admin_dashboard",
        "accountant": "accountant_dashboard",
        "store": "module_erp:store_dashboard",
        "chef": "module_erp:chef_home",
        "students": "student_list",
        "staff": "teachers_and_staff",
    }
    # No (or an unknown) `to=` lands on the group overview, so the head office
    # can still switch campus and return to its own console.
    home = "group_console"
    target = destinations.get((request.GET.get("to") or "").strip(), home)

    # A persona may only cross to its own campus desk: a store manager cannot
    # use the switcher to open the accountant or admin dashboard.
    from . import group_office

    who = group_office.persona(request.user)
    allowed = {
        "head": set(destinations.values()) | {home},
        "accountant": {"accountant_dashboard"},
        "store": {"module_erp:store_dashboard"},
        "chef": {"module_erp:chef_home"},
    }.get(who, set())
    if target not in allowed:
        messages.error(
            request, "Your login can only open its own campus desk.")
        from .group_access import group_home_name

        return redirect(group_home_name(request.user) if who != "none"
                        else "dashboard")

    return redirect(target)


@login_required
@control_tower_required
def user_list(request):
    # Platform-wide account directory: Control Tower only. A school admin's
    # own users live under Account Management (already school-scoped).
    # The directory renders user.school.name for every row; fetching the
    # school with each user keeps that to one query instead of one per login.
    # The avatar lookup reads the profile and the person's record photo, so
    # they are joined in one query instead of three per row.
    directory = User.objects.select_related(
        "school", "userprofile", "teacher", "staff_record", "student_profile",
    )
    role_choices = User.ROLES
    valid_roles = {value for value, _label in role_choices}

    selected_school = (request.GET.get("school") or "").strip()
    selected_role = (request.GET.get("role") or "").strip()
    query = (request.GET.get("q") or "").strip()

    users = directory.order_by("school__name", "username")
    if selected_school.isdigit():
        users = users.filter(school_id=int(selected_school))
    if selected_role in valid_roles:
        users = users.filter(role=selected_role)
    if query:
        users = users.filter(
            Q(username__icontains=query)
            | Q(email__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(school__name__icontains=query)
        )

    # The KPI strip describes the whole directory even while the table below is
    # narrowed by the filters, so an operator never loses sight of the totals.
    totals = directory.aggregate(
        total=Count("id"),
        school_accounts=Count("id", filter=Q(school__isnull=False)),
        central_accounts=Count("id", filter=Q(school__isnull=True)),
    )
    role_rows = {
        row["role"]: row["count"]
        for row in directory.values("role").annotate(count=Count("id"))
    }
    role_summary = [
        {"value": value, "label": label, "count": role_rows[value]}
        for value, label in role_choices
        if role_rows.get(value)
    ]

    page_obj = Paginator(users, 20).get_page(request.GET.get("page"))
    return render(request, "results/user_list.html", {
        "users": page_obj.object_list,
        "page_obj": page_obj,
        "schools": School.objects.order_by("name"),
        "roles": role_choices,
        "role_summary": role_summary,
        "total_users": totals["total"],
        "school_accounts": totals["school_accounts"],
        "central_accounts": totals["central_accounts"],
        "schools_covered": directory.filter(school__isnull=False)
        .values("school_id").distinct().count(),
        "selected_school": selected_school,
        "selected_role": selected_role,
        "q": query,
        "filtered_count": page_obj.paginator.count,
    })



@login_required
@control_tower_required
def edit_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    if request.method == "POST":
        form = UserForm(request.POST, instance=user)
        if form.is_valid():
            form.save()
            return redirect("user_list")
    else:
        form = UserForm(instance=user)
    return render(request, "results/edit_user.html", {"form": form, "user": user})

@login_required
@control_tower_required
def delete_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    if request.method == "POST":
        user.delete()
        return redirect("user_list")
    return render(request, "results/delete_user.html", {"user": user})


@login_required
@control_tower_required
def overview(request):
    # Platform-wide totals: never expose them to a school tenant.
    total_schools = School.objects.count()
    total_students = Student.objects.count()
    total_teachers = Teacher.objects.count()

    total_attendance = Attendance.objects.count()
    present_count = Attendance.objects.filter(status="Present").count()
    avg_attendance = (present_count / total_attendance * 100) if total_attendance else 0

    student_qs = Student.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    student_months = [s["month"].strftime("%b") for s in student_qs]
    student_counts = [int(s["count"]) for s in student_qs]

    teacher_qs = Teacher.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    teacher_months = [t["month"].strftime("%b") for t in teacher_qs]
    teacher_counts = [int(t["count"]) for t in teacher_qs]

    attendance_qs = Attendance.objects.annotate(month=TruncMonth("date")) \
        .values("month").annotate(
            present=Count("id", filter=Q(status="Present")),
            total=Count("id")
        ).order_by("month")
    attendance_months = [a["month"].strftime("%b") for a in attendance_qs]
    attendance_rates = [(a["present"] / a["total"] * 100) if a["total"] else 0 for a in attendance_qs]

    context = {
        "total_schools": total_schools,
        "total_students": total_students,
        "total_teachers": total_teachers,
        "avg_attendance": avg_attendance,
        "student_months": json.dumps(student_months),
        "student_counts": json.dumps(student_counts),
        "teacher_months": json.dumps(teacher_months),
        "teacher_counts": json.dumps(teacher_counts),
        "attendance_months": json.dumps(attendance_months),
        "attendance_rates": json.dumps(attendance_rates),
    }
    return render(request, "results/overview.html", context)


from django.db.models import Count
from django.shortcuts import render
from .models import School, Student


@login_required
def schools(request):
    """Control Tower Schools — executive directory of every school with live
    usage, plan, subscription runway and governance actions."""
    from .plans import plan_for_school

    if not request.user.is_superuser:  # Control Tower only
        return redirect("dashboard")

    from .models import (
        SchoolControl, SchoolFeatureAccess, SchoolSubscription,
    )

    q = request.GET.get("q", "").strip()
    st = request.GET.get("status", "")
    tab = (request.GET.get("tab") or "schools").strip()
    if tab not in ("schools", "groups"):
        tab = "schools"

    rows = []
    total_students = total_teachers = total_revenue = 0
    on_plan = active_sub = 0

    # Only the schools tab needs the school rows. The groups tab skips the
    # whole school aggregation, so switching tabs does not pay for both.
    if tab == "schools":
        school_qs = School.objects.select_related("group", "group__plan").all()
        if q:
            school_qs = school_qs.filter(name__icontains=q)
        schools_list = list(school_qs.order_by("name"))
        ids = [s.pk for s in schools_list]

        # One grouped query per figure instead of ~14 queries per school.
        student_counts = {
            r["school_id"]: r["n"]
            for r in Student.objects.filter(school_id__in=ids)
            .values("school_id").annotate(n=Count("id"))
        }
        teacher_counts = {
            r["school_id"]: r["n"]
            for r in Teacher.objects.filter(school_id__in=ids)
            .values("school_id").annotate(n=Count("id"))
        }
        revenue_by_school = {
            r["school_id"]: r["t"]
            for r in Fee.objects.filter(school_id__in=ids)
            .values("school_id").annotate(t=Sum("amount"))
        }
        result_stats = {
            r["school_id"]: r
            for r in Result.objects.filter(school_id__in=ids)
            .values("school_id").annotate(
                n=Count("id"), avg=Avg("marks"),
                passed=Count("id", filter=Q(marks__gte=50)))
        }
        attendance_stats = {
            r["student__school_id"]: r
            for r in Attendance.objects.filter(student__school_id__in=ids)
            .values("student__school_id").annotate(
                pres=Count("id", filter=Q(status="Present")),
                absent=Count("id", filter=Q(status="Absent")))
        }
        subs_by_school = {}
        for sub in (SchoolSubscription.objects.filter(school_id__in=ids)
                    .select_related("plan")):
            subs_by_school.setdefault(sub.school_id, sub)
        ctrl_by_school = {
            c.school_id: c
            for c in SchoolControl.objects.filter(school_id__in=ids)
        }
        access_by_school = {
            a.school_id: a
            for a in SchoolFeatureAccess.objects.filter(school_id__in=ids)
        }

        for school in schools_list:
            _students = student_counts.get(school.pk, 0)
            _teachers = teacher_counts.get(school.pk, 0)
            _revenue = float(revenue_by_school.get(school.pk) or 0)
            rs = result_stats.get(school.pk) or {}
            _res_count = rs.get("n", 0)
            _avg = float(rs.get("avg") or 0)
            _passed = rs.get("passed", 0)
            at = attendance_stats.get(school.pk) or {}
            _pres = at.get("pres", 0)
            _abs = at.get("absent", 0)
            sub = subs_by_school.get(school.pk)
            if sub is not None or (school.group_id and school.group.plan_id):
                plan, sub = plan_for_school(school, sub)
            else:
                plan = None
            _ctrl = ctrl_by_school.get(school.pk)
            _access = access_by_school.get(school.pk)
            _mods_on = 0
            if _access is not None:
                _mods_on = sum(
                    1 for f in _access._meta.fields
                    if f.name not in ("id", "school")
                    and f.get_internal_type() == "BooleanField"
                    and getattr(_access, f.name)
                )
            days_left = sub.days_left() if sub and sub.end_date else 0
            sub_active = bool(sub and sub.is_active and sub.is_valid())
            suspended = bool(_ctrl and _ctrl.is_suspended)
            if plan is not None:
                plan_label = plan.name
            elif sub is not None:
                plan_label = sub.get_plan_type_display()
            else:
                plan_label = "Free Trial"
            row_status = "suspended" if suspended else (
                "active" if sub_active else "inactive")
            if st and row_status != st:
                continue

            def _usage(cur, cap):
                if not cap:
                    return 100 if cur else 0, ""
                pct = min(round((cur / cap) * 100), 100)
                cls = "hot" if pct >= 100 else ("warn" if pct >= 80 else "")
                return pct, cls

            stud_pct, stud_cls = _usage(
                _students, plan.max_students if plan else None)
            teach_pct, teach_cls = _usage(
                _teachers, plan.max_teachers if plan else None)

            rows.append({
                "school": school,
                "students": _students,
                "teachers": _teachers,
                "revenue": _revenue,
                "avg_score": round(_avg, 1),
                "attendance_rate":
                    round((_pres / (_pres + _abs)) * 100, 1)
                    if (_pres + _abs) else 0,
                "pass_rate":
                    round((_passed / _res_count) * 100, 1)
                    if _res_count else 0,
                "plan": plan_label,
                "plan_cap": plan.max_students if plan else None,
                "teacher_cap": plan.max_teachers if plan else None,
                "sub_active": sub_active,
                "days_left": days_left,
                "end_date": sub.end_date if sub else None,
                "suspended": suspended,
                "modules_on": _mods_on,
                "status": row_status,
                "stud_pct": stud_pct,
                "stud_class": stud_cls,
                "teach_pct": teach_pct,
                "teach_class": teach_cls,
            })
            total_students += _students
            total_teachers += _teachers
            total_revenue += _revenue
            if sub_active:
                active_sub += 1
            if plan is not None:
                on_plan += 1

        rows.sort(key=lambda x: x["students"], reverse=True)

    # ---- School groups tab --------------------------------------------
    # Every group in the system, with its campus and user counts. Each card
    # opens the group's user list, then one user's details.
    total_groups = SchoolGroup.objects.count()
    group_rows = []
    total_group_users = 0
    if tab == "groups":
        from django.db.models import F

        groups_list = list(
            SchoolGroup.objects.select_related("plan", "director", "director__school")
            .annotate(schools_count=Count("schools", distinct=True))
            .order_by("name"))
        group_ids = [g.pk for g in groups_list]

        # Grouped counts instead of 3+ queries per group.
        school_user_counts = {
            r["school__group_id"]: r["n"]
            for r in User.objects.filter(school__group_id__in=group_ids)
            .values("school__group_id").annotate(n=Count("id"))
        }
        member_counts = {
            r["school_group_id"]: r["n"]
            for r in User.objects.filter(school_group_id__in=group_ids)
            .values("school_group_id").annotate(n=Count("id"))
        }
        # Group members whose school is not already in the same group, so
        # total users counts the overlap once.
        member_only_counts = {
            r["school_group_id"]: r["n"]
            for r in User.objects.filter(school_group_id__in=group_ids)
            .filter(Q(school__group_id__isnull=True)
                    | ~Q(school__group_id=F("school_group_id")))
            .values("school_group_id").annotate(n=Count("id"))
        }

        for group in groups_list:
            school_users = school_user_counts.get(group.pk, 0)
            director = group.director
            director_is_member = bool(
                director and director.school_group_id == group.pk)
            group_users = member_counts.get(group.pk, 0)
            if director and not director_is_member:
                group_users += 1
            total_users = school_users + member_only_counts.get(group.pk, 0)
            if director and not director_is_member:
                director_in_schools = bool(
                    director.school_id
                    and director.school.group_id == group.pk)
                if not director_in_schools:
                    total_users += 1
            total_group_users += total_users
            group_rows.append({
                "group": group,
                "schools_count": group.schools_count,
                "school_users": school_users,
                "group_users": group_users,
                "total_users": total_users,
            })
        total_groups = len(group_rows)

    return render(request, "results/schools.html", {
        "schools": rows,
        "total_schools": len(rows),
        "total_students": total_students,
        "total_teachers": total_teachers,
        "total_revenue": total_revenue,
        "active_subscriptions": active_sub,
        "on_plan": on_plan,
        "q": q,
        "status": st,
        "schools_all": School.objects.all().order_by("name"),
        "tab": tab,
        "group_rows": group_rows,
        "total_groups": total_groups,
        "total_group_users": total_group_users,
    })


@login_required
def ct_group_users(request, group_id):
    """Control Tower → Schools → School groups → one group's users.

    Lists every login linked to the group: group admins, the director and
    every user of the group's schools. Each row opens the user's details.
    """
    if not _can_manage_groups(request.user):
        return redirect("dashboard")

    group = get_object_or_404(
        SchoolGroup.objects.select_related("plan", "director"), pk=group_id)
    campuses = list(School.objects.filter(group=group).order_by("name"))
    campus_ids = [c.pk for c in campuses]

    query = (request.GET.get("q") or "").strip()
    users = (User.objects.select_related("school", "school_group")
             .filter(Q(school_id__in=campus_ids)
                     | Q(school_group=group)
                     | Q(directed_school_groups=group))
             .distinct().order_by("role", "username"))
    if query:
        users = users.filter(
            Q(username__icontains=query)
            | Q(email__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(school__name__icontains=query)
        )
    user_list = list(users)

    return render(request, "results/ct_group_users.html", {
        "group": group,
        "campuses": campuses,
        "users": user_list,
        "user_count": len(user_list),
        "q": query,
        "active": "schools",
    })


@login_required
def ct_user_detail(request, user_id):
    """Control Tower → Schools → School groups → one user's details."""
    if not _can_manage_groups(request.user):
        return redirect("dashboard")

    member = get_object_or_404(
        User.objects.select_related("school", "school_group"), pk=user_id)
    group = member.school_group
    if group is None and member.school_id and member.school.group_id:
        group = member.school.group
    teacher = (Teacher.objects.filter(user=member)
               .select_related("school").first())
    staff = (StaffRecord.objects.filter(user=member)
             .select_related("school").first())

    return render(request, "results/ct_user_detail.html", {
        "member": member,
        "group": group,
        "teacher": teacher,
        "staff": staff,
        "active": "schools",
    })


from django.shortcuts import render
from .models import School, Student


@login_required
def students(request):
    """Student directory. Multi-tenant: non-Control-Tower users are pinned to
    their own school — a crafted ?school= parameter cannot cross tenants."""
    school_id = request.GET.get("school")

    is_control = request.user.is_superuser or getattr(request.user, "role", None) in ("ceo", "super_admin")
    if not is_control:
        school_id = request.user.school_id

    students_qs = Student.objects.select_related(
        "school", "student_class", "transfer_in__from_school"
    ).all()

    if school_id:
        students_qs = students_qs.filter(school_id=school_id)
    elif not is_control:
        # Defensive: a user without a school sees nothing rather than everything.
        students_qs = Student.objects.none()

    schools = School.objects.all() if is_control else School.objects.filter(pk=school_id)

    # The fee columns used to call Student.total_paid / .balance per row, i.e.
    # two aggregate queries per student — a 500-student page fired 1000
    # queries. Same totals, batched into two group-by queries for the page.
    from .models import Fee as _Fee, Invoice as _Invoice
    page_students = list(students_qs.order_by("name"))
    student_ids = [s.id for s in page_students]
    invoiced = dict(
        _Invoice.objects.filter(student_id__in=student_ids)
        .values("student_id").annotate(t=Sum("grand_total"))
        .values_list("student_id", "t")
    )
    paid = dict(
        _Fee.objects.filter(student_id__in=student_ids)
        .values("student_id").annotate(t=Sum("amount"))
        .values_list("student_id", "t")
    )
    # Learners who arrived from another campus are read through the
    # select_related("transfer_in__from_school") join above, so the transfer
    # note costs no extra query per row.
    for student in page_students:
        student.fee_paid_value = paid.get(student.id) or 0
        student.fee_balance_value = (invoiced.get(student.id) or 0) - student.fee_paid_value

    return render(request, "results/students.html", {
        "students": page_students,
        "schools": schools,
        "selected_school": school_id,
    })


@login_required
def teachers(request):
    """Teacher directory — same multi-tenant pinning as the student directory."""
    school_id = request.GET.get("school")

    is_control = request.user.is_superuser or getattr(request.user, "role", None) in ("ceo", "super_admin")
    if not is_control:
        school_id = request.user.school_id

    teachers = Teacher.objects.select_related("school").all()

    if school_id:
        teachers = teachers.filter(school_id=school_id)
    elif not is_control:
        teachers = Teacher.objects.none()

    schools = School.objects.all() if is_control else School.objects.filter(pk=school_id)

    context = {
        "teachers": teachers,
        "schools": schools,
        "selected_school": school_id,
    }
    return render(request, "results/teachers.html", context)


@login_required
def academics(request):
    """Academics overview — pinned to the caller's school for school users."""
    school_id = request.GET.get("school")
    exam_id = request.GET.get("exam")

    is_control = request.user.is_superuser or getattr(request.user, "role", None) in ("ceo", "super_admin")
    if not is_control:
        school_id = request.user.school_id

    # --- Table 1: School Overview ---
    schools = School.objects.all()
    if school_id:
        schools = schools.filter(id=school_id)
    elif not is_control:
        schools = School.objects.none()

    # One annotated query for the whole table. The old loop ran four queries
    # per school (subjects, teachers, exams, admin) and crashed for any school
    # whose admin had no `full_name` attribute.
    school_data = []
    schools = schools.select_related("admin").annotate(
        n_subjects=Count("subject", distinct=True),
        n_teachers=Count("teacher", distinct=True),
        n_exams=Count("exam", distinct=True),
    )
    for school in schools:
        admin = school.admin
        admin_name = (
            admin.get_full_name() or admin.get_username()
        ) if admin else "—"
        school_data.append({
            "name": school.name,
            "subjects": school.n_subjects,
            "teachers": school.n_teachers,
            "exams": school.n_exams,
            "admin": admin_name,
        })

    # --- Table 2: Subject Ranking (scoped to the caller's school) ---
    subjects = Subject.objects.filter(school_id=school_id) if school_id else (
        Subject.objects.all() if is_control else Subject.objects.none()
    )

    from django.db.models import Q

    # Two aggregate columns for the whole ranking instead of two queries per
    # subject (a Control Tower view with 18 schools paid hundreds of queries).
    if exam_id:
        subjects = subjects.annotate(
            avg_score=Avg("result__marks", filter=Q(result__exam_id=exam_id)),
            prev_avg=Avg("result__marks", filter=~Q(result__exam_id=exam_id)),
        )
    else:
        subjects = subjects.annotate(
            avg_score=Avg("result__marks"),
            prev_avg=Avg("result__marks"),
        )

    subject_data = []
    for subject in subjects:
        avg_score = subject.avg_score
        prev_avg = subject.prev_avg

        trend = "—"
        if avg_score is not None and prev_avg is not None:
            if avg_score > prev_avg:
                trend = "↑ Rise"
            elif avg_score < prev_avg:
                trend = "↓ Drop"
            else:
                trend = "→ No Change"

        subject_data.append({
            "name": subject.name,
            "avg_score": avg_score or 0,
            "trend": trend,
        })

    subjects_qs = Subject.objects.filter(school_id=school_id) if school_id else (
        Subject.objects.all() if is_control else Subject.objects.none()
    )
    if is_control:
        exams_qs = Exam.objects.filter(school_id=school_id) if school_id else Exam.objects.all()
    elif school_id:
        exams_qs = Exam.objects.filter(school_id=school_id)
    else:
        exams_qs = Exam.objects.none()

    context = {
        "school_data": school_data,
        "subject_data": subject_data,
        "schools": schools,
        "exams": exams_qs,
        "selected_school": school_id,
        "selected_exam": exam_id,
    }
    return render(request, "results/academics.html", context)


from django.shortcuts import render
from datetime import date
from .models import SchoolSubscription

def finance(request):

    subscriptions = SchoolSubscription.objects.select_related("school").all()

    total_collected = 0
    active_count = 0
    expired_count = 0

    for sub in subscriptions:

        # -----------------------------
        # STATUS LOGIC
        # -----------------------------
        if sub.end_date and sub.end_date >= date.today():
            sub.status = "Active"
            active_count += 1
        else:
            sub.status = "Expired"
            expired_count += 1

        # -----------------------------
        # DAYS LEFT
        # -----------------------------
        if sub.end_date:
            sub.days_left = (sub.end_date - date.today()).days
        else:
            sub.days_left = 0

        # -----------------------------
        # AMOUNT (adjust field names if yours differ)
        # -----------------------------
        sub.amount_paid = getattr(sub, "amount_paid", 0)

        total_collected += sub.amount_paid

    context = {
        "subscriptions": subscriptions,
        "total_collected": total_collected,
        "active_count": active_count,
        "expired_count": expired_count,
    }

    return render(request, "results/finance.html", context)


@login_required
def attendance(request):
    """Legacy attendance register.

    School users are pinned to their own school regardless of the query
    string; only Control Tower roles may switch schools. Without this scope
    the page exposed every school's teacher and student attendance.
    """
    user = request.user
    is_control = bool(
        user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")
    )
    own_school_id = getattr(user, "school_id", None)
    school_id = request.GET.get("school") if is_control else own_school_id
    student_id = request.GET.get("student")
    teacher_id = request.GET.get("teacher")

    # Teacher Attendance
    teacher_records = TeacherAttendance.objects.select_related("teacher__school")
    student_records = Attendance.objects.select_related("student__school")
    teachers = Teacher.objects.all()
    students = Student.objects.all()
    schools = School.objects.all()

    if is_control:
        if school_id:
            teacher_records = teacher_records.filter(teacher__school_id=school_id)
            student_records = student_records.filter(student__school_id=school_id)
            teachers = teachers.filter(school_id=school_id)
            students = students.filter(school_id=school_id)
            schools = schools.filter(pk=school_id)
    else:
        if school_id:
            teacher_records = teacher_records.filter(teacher__school_id=school_id)
            student_records = student_records.filter(student__school_id=school_id)
            teachers = teachers.filter(school_id=school_id)
            students = students.filter(school_id=school_id)
            schools = schools.filter(pk=school_id)
        else:
            teacher_records = teacher_records.none()
            student_records = student_records.none()
            teachers = teachers.none()
            students = students.none()
            schools = schools.none()

    if teacher_id:
        teacher_records = teacher_records.filter(teacher_id=teacher_id)

    teacher_data = [
        {
            "name": rec.teacher.get_full_name() or rec.teacher.username,
            "class": getattr(rec.teacher, "class_name", "—"),
            "login": rec.login_time,
            "logout": rec.logout_time,
            "status": rec.status,
            "reason": rec.reason if rec.status in ("OffDuty", "Off Duty") else "",
            "date": rec.date,
        }
        for rec in teacher_records
    ]

    # Student Attendance
    if student_id:
        student_records = student_records.filter(student_id=student_id)

    student_data = [
        {
            "name": rec.student.name,
            "school": rec.student.school.name,
            "present_date": rec.date if rec.status == "Present" else "",
            "absent_date": rec.date if rec.status == "Absent" else "",
        }
        for rec in student_records
    ]

    context = {
        "teacher_data": teacher_data,
        "student_data": student_data,
        "schools": schools,
        "teachers": teachers,
        "students": students,
        "selected_school": school_id,
        "selected_teacher": teacher_id,
        "selected_student": student_id,
    }
    return render(request, "results/attendance.html", context)


@login_required
def examinations(request):
    total_schools = School.objects.count()
    total_students = Student.objects.count()
    total_teachers = Teacher.objects.count()

    total_attendance = Attendance.objects.count()
    present_count = Attendance.objects.filter(status="Present").count()
    avg_attendance = (present_count / total_attendance * 100) if total_attendance else 0

    student_qs = Student.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    student_months = [s["month"].strftime("%b") for s in student_qs]
    student_counts = [int(s["count"]) for s in student_qs]

    teacher_qs = Teacher.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    teacher_months = [t["month"].strftime("%b") for t in teacher_qs]
    teacher_counts = [int(t["count"]) for t in teacher_qs]

    attendance_qs = Attendance.objects.annotate(month=TruncMonth("date")) \
        .values("month").annotate(
            present=Count("id", filter=Q(status="Present")),
            total=Count("id")
        ).order_by("month")
    attendance_months = [a["month"].strftime("%b") for a in attendance_qs]
    attendance_rates = [(a["present"] / a["total"] * 100) if a["total"] else 0 for a in attendance_qs]

    context = {
        "total_schools": total_schools,
        "total_students": total_students,
        "total_teachers": total_teachers,
        "avg_attendance": avg_attendance,
        "student_months": json.dumps(student_months),
        "student_counts": json.dumps(student_counts),
        "teacher_months": json.dumps(teacher_months),
        "teacher_counts": json.dumps(teacher_counts),
        "attendance_months": json.dumps(attendance_months),
        "attendance_rates": json.dumps(attendance_rates),
    }
    return render(request, 'results/overview.html')



@login_required
def communication(request):

    # ================= INBOX =================
    inbox_messages = Message.objects.filter(
        recipient=request.user,
        is_draft=False
    ).order_by("-created_at")

    unread_count = inbox_messages.filter(is_read=False).count()

    # ================= SENT =================
    sent_messages = Message.objects.filter(
        sender=request.user,
        is_draft=False
    ).order_by("-created_at")

    sent_count = sent_messages.count()

    # ================= DRAFT =================
    draft_messages = Message.objects.filter(
        sender=request.user,
        is_draft=True
    ).order_by("-created_at")

    draft_count = draft_messages.count()

    # ================= IMPORTANT =================
    important_messages = Message.objects.filter(
        sender=request.user,
        is_important=True
    ) | Message.objects.filter(
        recipient=request.user,
        is_important=True
    )

    important_count = important_messages.count()

    # ================= NOTIFICATIONS (FIXED) =================
    # 🔥 SAFE MODE: prevents empty results due to missing school
    if hasattr(request.user, "school") and request.user.school:
        system_notifications = Notification.objects.filter(
            school=request.user.school
        ).order_by("-created_at")
    else:
        system_notifications = Notification.objects.all().order_by("-created_at")

    # ================= SEND MESSAGE =================
    if request.method == "POST":
        form = MessageForm(request.POST)

        if form.is_valid():
            msg = form.save(commit=False)
            msg.sender = request.user

            action = request.POST.get("action")

            # SAVE AS DRAFT
            if action == "draft":
                msg.is_draft = True
                msg.save()

            # SEND MESSAGE
            elif action == "send":
                msg.is_draft = False
                msg.save()

            return redirect("communication")

    else:
        form = MessageForm()

    return render(request, "results/communication.html", {

        # MESSAGE DATA
        "inbox_messages": inbox_messages,
        "sent_messages": sent_messages,
        "draft_messages": draft_messages,
        "important_messages": important_messages,

        # COUNTS
        "unread_count": unread_count,
        "sent_count": sent_count,
        "draft_count": draft_count,
        "important_count": important_count,

        # NOTIFICATIONS (🔥 FIXED)
        "system_notifications": system_notifications,

        # FORM
        "form": form,
    })

@login_required
def toggle_important(request, pk):
    """Toggle is_important on a message the user sent or received."""
    msg = Message.objects.filter(pk=pk).filter(
        Q(sender=request.user) | Q(recipient=request.user)
    ).first()
    if msg:
        msg.is_important = not msg.is_important
        msg.save()
    return redirect("communication")


@login_required
def mark_read(request, pk):
    """Mark an inbox message as read."""
    msg = Message.objects.filter(pk=pk, recipient=request.user).first()
    if msg:
        msg.is_read = True
        msg.save()
    return redirect("communication")


@login_required
def delete_message(request, pk):
    """Delete a message the user owns (sent or received)."""
    msg = Message.objects.filter(pk=pk).filter(
        Q(sender=request.user) | Q(recipient=request.user)
    ).first()
    if msg:
        msg.delete()
    return redirect("communication")


@login_required
def reports(request):
    """Control Tower Reports & Analytics — executive view across every school.

    KPIs, trends, per-school leaderboard, subscription mix and the report
    library. CEO/superusers see all schools (with filters); school admins
    are scoped to their own school only.
    """
    from django.db.models.functions import TruncMonth
    from django.contrib.sessions.models import Session as _Session
    from .plans import plan_for_school

    user = request.user
    is_ceo = user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")

    if is_ceo:
        school_filter = request.GET.get("school") or None
    else:
        _sc = getattr(user, "school", None)
        school_filter = str(_sc.id) if _sc else None

    schools_qs = (School.objects.filter(id=school_filter)
                  if school_filter else School.objects.all()).order_by("name")
    period = request.GET.get("period", "all")

    def _scoped(qs):
        return qs.filter(school_id=school_filter) if school_filter else qs

    _today = timezone.now().date()
    _start = None
    if period == "year":
        _start = _today.replace(month=1, day=1)
    elif period == "month":
        _start = _today.replace(day=1)

    # ---- Headline KPIs (live) ----
    total_schools = schools_qs.count()
    total_students = _scoped(Student.objects.all()).count()
    total_teachers = _scoped(Teacher.objects.all()).count()
    total_results = _scoped(Result.objects.all()).count()
    total_revenue = float(_scoped(Fee.objects.all())
                          .aggregate(t=Sum("amount"))["t"] or 0)
    f_fees = _scoped(Fee.objects.all())
    if _start:
        f_fees = f_fees.filter(date_paid__date__gte=_start)
    revenue_period = float(f_fees.aggregate(t=Sum("amount"))["t"] or 0)

    # ---- Attendance ----
    attendance_qs = Attendance.objects.all()
    if school_filter:
        attendance_qs = attendance_qs.filter(student__school_id=school_filter)
    _pres = attendance_qs.filter(status="Present").count()
    _abs = attendance_qs.filter(status="Absent").count()
    _tot_att = _pres + _abs
    attendance_rate = round((_pres / _tot_att) * 100, 2) if _tot_att else 0

    # ---- Academics ----
    results_qs = _scoped(Result.objects.all())
    average_marks = float(results_qs.aggregate(avg=Avg("marks"))["avg"] or 0)
    _pass_c = results_qs.filter(marks__gte=50).count()
    _tot_res = results_qs.count()
    pass_rate = round((_pass_c / _tot_res) * 100, 2) if _tot_res else 0

    # ---- Subscriptions ----
    subs = _scoped(SchoolSubscription.objects.all())
    active_subscriptions = subs.filter(is_active=True).count()
    expired_subscriptions = subs.filter(is_active=False).count()

    # ---- Active users ----
    _uid_set = set()
    for _s in _Session.objects.filter(expire_date__gte=timezone.now()):
        try:
            _d = _s.get_decoded()
        except Exception:
            continue
        if _d.get("_auth_user_id"):
            _uid_set.add(_d.get("_auth_user_id"))
    _active_qs = User.objects.filter(id__in=_uid_set)
    if school_filter:
        _active_qs = _active_qs.filter(school_id=school_filter)
    active_users = _active_qs.count()

    # ---- Trends ----
    _trend_students = _scoped(Student.objects.all())
    _trend_fees = _scoped(Fee.objects.all())
    if _start:
        _trend_students = _trend_students.filter(created_at__date__gte=_start)
        _trend_fees = _trend_fees.filter(date_paid__date__gte=_start)
    student_trend = (_trend_students
                     .annotate(month=TruncMonth("created_at"))
                     .values("month").annotate(total=Count("id")).order_by("month"))
    student_months = [x["month"].strftime("%b %Y") for x in student_trend if x["month"]]
    student_counts = [x["total"] for x in student_trend]
    revenue_trend = (_trend_fees
                     .annotate(month=TruncMonth("date_paid"))
                     .values("month").annotate(total=Sum("amount")).order_by("month"))
    revenue_months = [x["month"].strftime("%b %Y") for x in revenue_trend if x["month"]]
    revenue_values = [float(x["total"] or 0) for x in revenue_trend]

    # ---- Per-school leaderboard ----
    school_data = []
    for school in schools_qs:
        _st = Student.objects.filter(school=school).count()
        _tch = Teacher.objects.filter(school=school).count()
        _rev = float(Fee.objects.filter(school=school)
                     .aggregate(t=Sum("amount"))["t"] or 0)
        _res = Result.objects.filter(school=school)
        _res_count = _res.count()
        _avg = float(_res.aggregate(avg=Avg("marks"))["avg"] or 0)
        _att = Attendance.objects.filter(student__school=school)
        _pr = _att.filter(status="Present").count()
        _ab = _att.filter(status="Absent").count()
        _plan, _sub = plan_for_school(school)
        school_data.append({
            "school": school,
            "students": _st,
            "teachers": _tch,
            "revenue": _rev,
            "avg_score": round(_avg, 1),
            "attendance_rate": round((_pr / (_pr + _ab)) * 100, 1) if (_pr + _ab) else 0,
            "pass_rate": round((_res.filter(marks__gte=50).count() / _res_count) * 100, 1)
            if _res_count else 0,
            "plan": _plan.name if _plan else (_sub.plan_type if _sub else "—"),
            "sub_active": bool(_sub and _sub.is_active and _sub.is_valid()),
        })
    school_data.sort(key=lambda x: x["avg_score"], reverse=True)
    for idx, item in enumerate(school_data, start=1):
        item["rank"] = idx

    top_school = max(school_data, key=lambda x: x["avg_score"], default=None)
    weakest_school = min(school_data, key=lambda x: x["avg_score"], default=None)
    best_attendance = max(school_data, key=lambda x: x["attendance_rate"], default=None)
    at_risk = [x for x in school_data if x["avg_score"] and x["avg_score"] < 40]

    # ---- Subscription mix ----
    plan_counts = {}
    for item in school_data:
        key = (item["plan"] or "trial").title()
        plan_counts[key] = plan_counts.get(key, 0) + 1

    return render(request, "results/reports.html", {
        "is_ceo": is_ceo,
        "schools": School.objects.all().order_by("name") if is_ceo else schools_qs,
        "school_filter": school_filter or "",
        "period": period,
        "total_schools": total_schools,
        "total_students": total_students,
        "total_teachers": total_teachers,
        "total_results": total_results,
        "total_revenue": total_revenue,
        "revenue_period": revenue_period,
        "attendance_rate": attendance_rate,
        "average_marks": round(average_marks, 1),
        "pass_rate": pass_rate,
        "active_subscriptions": active_subscriptions,
        "expired_subscriptions": expired_subscriptions,
        "active_users": active_users,
        "student_months": student_months,
        "student_counts": student_counts,
        "revenue_months": revenue_months,
        "revenue_values": revenue_values,
        "school_data": school_data,
        "plan_counts": plan_counts,
        "top_school": top_school,
        "weakest_school": weakest_school,
        "best_attendance": best_attendance,
        "at_risk_count": len(at_risk),
        "chart_labels": [x["school"].name for x in school_data],
        "chart_att": [x["attendance_rate"] for x in school_data],
        "chart_pass": [x["pass_rate"] for x in school_data],
    })

from django.shortcuts import render, redirect
from .models import SystemSetting, School, SchoolBillingConfig


def settings(request):
    """CEO System Settings — the plan & pricing control center.

    Three pillars:
      1. Subscription Plans catalog — define tiers (price, billing cycle,
         capacity, module preset, support level).
      2. School Plan Assignments — assign a plan to every school; the plan
         is applied across the whole system (subscription dates, billing,
         capacity limits, module visibility).
      3. Global system rules — system name, currency, access control.
    """
    if not (request.user.is_superuser
            or getattr(request.user, "role", None) in ("ceo", "super_admin")):
        messages.error(request, "CEO access required.")
        return redirect("dashboard")

    # Offers & Promotions Centre — its own dashboard, studio, eligibility
    # engine and exports. Every action is authorised by the CEO guard above.
    from .offers import handle_offers, build_context as build_offers_context

    _offers_response = handle_offers(request)
    if _offers_response is not None:
        return _offers_response

    from .plans import (seed_default_plans, apply_plan_to_school,
                        plan_for_school, MODULE_CHOICES, DEFAULT_PLANS)

    seed_default_plans()

    config = SystemSetting.objects.first()
    if not config:
        config = SystemSetting.objects.create()

    # ============================================================
    # POST actions
    # ============================================================
    if request.method == "POST":
        action = request.POST.get("action", "")

        # ---- Global settings ------------------------------------
        if action == "save_global":
            config.system_name = request.POST.get("system_name", config.system_name)
            config.currency = request.POST.get("currency", config.currency)
            config.academic_year = request.POST.get("academic_year", config.academic_year)
            config.term = request.POST.get("term", config.term)
            config.timezone = request.POST.get("timezone", config.timezone)
            config.registration_enabled = "registration_enabled" in request.POST
            config.default_role = request.POST.get("default_role", config.default_role)
            config.login_attempt_limit = request.POST.get("login_attempt_limit", config.login_attempt_limit)
            config.max_students_per_school = request.POST.get("max_students_per_school", config.max_students_per_school)
            config.attendance_threshold = request.POST.get("attendance_threshold", config.attendance_threshold)
            config.subscription_price = request.POST.get("subscription_price", config.subscription_price)
            config.trial_days = request.POST.get("trial_days", config.trial_days)
            config.pdf_enabled = "pdf_enabled" in request.POST
            config.excel_enabled = "excel_enabled" in request.POST
            config.save()
            messages.success(request, "Global settings saved.")
            return redirect("settings")

        # ---- Top ticker (Banner tab — own save button) ----
        if action == "save_ticker":
            config.ticker_text = request.POST.get("ticker_text", "").strip()
            config.ticker_enabled = "ticker_enabled" in request.POST
            config.ticker_on_dashboards = "ticker_on_dashboards" in request.POST
            try:
                config.ticker_speed = max(4, min(120, int(request.POST.get("ticker_speed") or 18)))
            except Exception:
                config.ticker_speed = 18
            config.ticker_direction = (
                "right" if request.POST.get("ticker_direction") == "right"
                else "left")
            config.save()
            from django.core.cache import cache
            cache.delete("banner_context")
            AuditLog.objects.create(
                user=request.user, school=None,
                action="Updated top ticker",
                action_type="settings", module="settings",
                model_name="SystemSetting", object_id=str(config.pk),
                action_details=(
                    f"ticker={'on' if config.ticker_enabled else 'off'}, "
                    f"speed={config.ticker_speed}s, "
                    f"dir={config.ticker_direction}"),
            )
            messages.success(request, "Ticker settings saved.")
            return redirect("settings")

        # ---- Scheduled update notice (Banner tab — own save button) ----
        if action == "save_update_notice":
            config.update_notice_enabled = "update_notice_enabled" in request.POST
            config.update_title = request.POST.get("update_title", "").strip()[:200]
            config.update_message = request.POST.get("update_message", "").strip()

            def _parse_dt(name):
                raw = (request.POST.get(name) or "").strip()
                if not raw:
                    return None
                try:
                    from django.utils import timezone as _tz
                    import datetime as _dt
                    parsed = _dt.datetime.fromisoformat(raw)
                    if _tz.is_naive(parsed):
                        parsed = _tz.make_aware(parsed)
                    return parsed
                except Exception:
                    return None

            config.update_scheduled_at = _parse_dt("update_scheduled_at")
            config.update_show_until = _parse_dt("update_show_until")
            config.save()
            from django.core.cache import cache
            cache.delete("banner_context")
            AuditLog.objects.create(
                user=request.user, school=None,
                action="Updated scheduled update notice",
                action_type="settings", module="settings",
                model_name="SystemSetting", object_id=str(config.pk),
                action_details=(
                    f"update_notice={'on' if config.update_notice_enabled else 'off'}, "
                    f"title={config.update_title}"),
            )
            messages.success(request, "Update notice saved.")
            return redirect("settings")

        # ---- Student ID format ("Student ID format" tab) ----------
        if action == "save_student_id_format":
            from . import student_ids as sid

            # The tab's editor saves with fetch so the preview and school stay
            # on screen; a plain form post still redirects with a message.
            wants_json = request.headers.get("x-requested-with") == "fetch"

            def _ct_format_payload(selected):
                return _id_format_payload(
                    selected, action="save_student_id_format",
                    schools=[{"id": s.pk, "name": s.name,
                              "code": s.code or ""}
                             for s in School.objects.order_by("name", "id")],
                    can_choose_school=True)

            try:
                school = School.objects.filter(
                    pk=request.POST.get("school_id")).first()
            except (TypeError, ValueError):
                school = None
            if school is None:
                if wants_json:
                    return JsonResponse(
                        {"error": "Choose a school first."}, status=400)
                messages.error(request, "Choose a school first.")
                return redirect(f"{reverse('settings')}?tab=idformat")
            try:
                sid.save_format(school, request.POST.get("payload", ""),
                                request.user)
            except sid.FormatError as exc:
                if wants_json:
                    return JsonResponse({"error": str(exc)}, status=400)
                messages.error(request, str(exc))
            else:
                AuditLog.objects.create(
                    user=request.user, school=school,
                    action="Updated student ID format",
                    action_type="settings", module="settings",
                    model_name="StudentIdFormat", object_id=str(school.pk),
                    action_details=(
                        f"Admission number pattern set for {school.name}"),
                )
                if wants_json:
                    return JsonResponse(_ct_format_payload(school))
                messages.success(
                    request,
                    f"ID number format saved for {school.name}. New "
                    "admissions at that school will use it.")
            return redirect(
                f"{reverse('settings')}?tab=idformat&school={school.pk}")

        # ---- Platform payment configuration (Integrations tab) ----
        if action == "save_payment_config":
            from modules.payments.models import PlatformPaymentConfiguration

            pay_config = PlatformPaymentConfiguration.objects.filter(is_active=True).first()
            pay_config = pay_config or PlatformPaymentConfiguration(provider="mpesa_daraja")
            pay_config.provider = request.POST.get("provider", "mpesa_daraja")
            pay_config.environment = request.POST.get("environment", "sandbox")
            pay_config.callback_url = request.POST.get("callback_url", "").strip()
            try:
                pay_config.token_cache_seconds = max(60, int(request.POST.get("token_cache_seconds") or 3500))
            except Exception:
                pay_config.token_cache_seconds = 3500
            pay_config.is_active = True
            # Secrets are updated only when a new value is supplied; existing
            # ones are never echoed back into the form.
            if request.POST.get("consumer_key"):
                pay_config.set_consumer_key(request.POST.get("consumer_key"))
            if request.POST.get("consumer_secret"):
                pay_config.set_consumer_secret(request.POST.get("consumer_secret"))
            if request.POST.get("passkey"):
                pay_config.set_passkey(request.POST.get("passkey"))
            pay_config.updated_by = request.user
            pay_config.save()
            AuditLog.objects.create(
                user=request.user, school=None,
                action="Updated platform payment configuration",
                action_type="payment_config",
                model_name="PlatformPaymentConfiguration",
                object_id=str(pay_config.pk),
            )
            messages.success(request, "Payment configuration saved.")
            return redirect("settings")

        # ---- SMS provider configuration (Integrations tab) -------
        if action == "save_sms_config":
            from modules.sms.models import SmsSettings

            sms_row = SmsSettings.get_solo()
            sms_row.is_active = request.POST.get("is_active") == "on"
            sms_row.payments_enabled = request.POST.get("payments_enabled") == "on"
            if request.POST.get("partner_id"):
                sms_row.set_partner_id(request.POST.get("partner_id"))
            if request.POST.get("api_key"):
                sms_row.set_api_key(request.POST.get("api_key"))
            if request.POST.get("shortcode"):
                sms_row.set_shortcode(request.POST.get("shortcode"))
            sms_row.updated_by = request.user
            sms_row.save()
            AuditLog.objects.create(
                user=request.user, school=None, action="Updated SMS settings",
                action_type="sms_config", model_name="SmsSettings",
                object_id=str(sms_row.pk),
            )
            messages.success(request, "SMS settings saved.")
            return redirect("settings")

        # ---- WhatsApp Cloud API configuration (Integrations tab) ----
        if action == "save_whatsapp_config":
            from modules.communication.models import WhatsAppSettings

            wa_row = WhatsAppSettings.load()
            wa_row.phone_number_id = request.POST.get("phone_number_id", "").strip()
            if request.POST.get("wa_token"):
                wa_row.set_token(request.POST.get("wa_token").strip())
            if request.POST.get("verify_token"):
                wa_row.set_verify_token(request.POST.get("verify_token").strip())
            wa_row.updated_by = request.user
            wa_row.save()
            from django.core.cache import cache
            cache.delete("wa_live_flag")
            AuditLog.objects.create(
                user=request.user, school=None, action="Updated WhatsApp Cloud API settings",
                action_type="settings", module="settings",
                model_name="WhatsAppSettings", object_id=str(wa_row.pk),
            )
            messages.success(request, "WhatsApp Cloud API settings saved.")
            return redirect("settings")

        # ---- KCB Buni collection configuration (Integrations tab) ----
        if action == "save_kcb_config":
            from modules.billing.models import KcbBuniSettings

            kcb_row = KcbBuniSettings.load()
            kcb_row.enabled = request.POST.get("kcb_enabled") == "on"
            kcb_row.environment = (
                request.POST.get("kcb_environment")
                if request.POST.get("kcb_environment") in ("uat", "production")
                else "uat"
            )
            kcb_row.account_kind = (
                request.POST.get("account_kind")
                if request.POST.get("account_kind") in ("bank_account", "paybill", "till")
                else "bank_account"
            )
            kcb_row.account_number = request.POST.get("account_number", "").strip()
            kcb_row.bank_name = request.POST.get("bank_name", "").strip()
            kcb_row.merchant_code = request.POST.get("merchant_code", "").strip()
            # Secrets: blank input keeps the stored value (masked placeholders).
            if request.POST.get("kcb_consumer_key"):
                kcb_row.set_consumer_key(request.POST.get("kcb_consumer_key").strip())
            if request.POST.get("kcb_consumer_secret"):
                kcb_row.set_consumer_secret(request.POST.get("kcb_consumer_secret").strip())
            if request.POST.get("kcb_api_key"):
                kcb_row.set_api_key(request.POST.get("kcb_api_key").strip())
            kcb_row.api_base = request.POST.get("api_base", "").strip()
            kcb_row.stk_path = request.POST.get("stk_path", "").strip()
            kcb_row.callback_url = request.POST.get("kcb_callback_url", "").strip()
            kcb_row.updated_by = request.user
            kcb_row.save()
            AuditLog.objects.create(
                user=request.user, school=None,
                action="Updated KCB Buni integration settings",
                action_type="settings", module="settings",
                model_name="KcbBuniSettings", object_id=str(kcb_row.pk),
            )
            messages.success(request, "KCB Buni settings saved.")
            return redirect("settings")

        # ---- Email provider configuration (Integrations tab) ------
        if action == "save_email_config":
            from modules.email.models import EmailSettings

            email_row = EmailSettings.get_solo()
            email_row.provider = request.POST.get("provider", "smtp")
            email_row.smtp_host = request.POST.get("smtp_host", "").strip()
            try:
                email_row.smtp_port = max(1, int(request.POST.get("smtp_port") or 587))
            except Exception:
                email_row.smtp_port = 587
            email_row.smtp_use_tls = request.POST.get("smtp_use_tls") == "on"
            if request.POST.get("smtp_username"):
                email_row.set_smtp_username(request.POST.get("smtp_username"))
            if request.POST.get("smtp_password"):
                email_row.set_smtp_password(request.POST.get("smtp_password"))
            if request.POST.get("mailgun_api_key"):
                email_row.set_mailgun_api_key(request.POST.get("mailgun_api_key"))
            email_row.mailgun_domain = request.POST.get("mailgun_domain", "").strip()
            email_row.default_from_email = request.POST.get("default_from_email", "").strip() or email_row.default_from_email
            email_row.default_from_name = request.POST.get("default_from_name", "").strip() or email_row.default_from_name
            email_row.reply_to = request.POST.get("reply_to", "").strip()
            email_row.channel_enabled = request.POST.get("channel_enabled") == "on"
            email_row.payment_receipts_enabled = request.POST.get("payment_receipts_enabled") == "on"
            email_row.updated_by = request.user
            email_row.save()
            AuditLog.objects.create(
                user=request.user, school=None, action="Updated email settings",
                action_type="email_config", model_name="EmailSettings",
                object_id=str(email_row.pk),
            )
            messages.success(request, "Email settings saved.")
            return redirect("settings")

        # ---- Create / update a plan -----------------------------
        if action == "save_plan":
            from decimal import Decimal as _Dec

            from django.db import transaction as _tx

            from modules.billing.services.plan_detector import clear_plan_cache
            from modules.billing.services.plan_sync import PlanSyncService

            def _plan_fail(msg):
                # Fail closed: nothing is written when validation refuses.
                messages.error(request, msg)
                return redirect("settings")

            from django.utils.text import slugify

            plan_type = (request.POST.get("plan_type") or "").strip().lower()
            plan_id = (request.POST.get("plan_id") or "").strip()
            audience = (request.POST.get("audience") or "school").strip().lower()
            tuition_tier = (request.POST.get("tuition_tier") or "standard").strip().lower()
            plan_name = (request.POST.get("name") or "").strip()

            if audience not in {key for key, _ in SubscriptionPlan.AUDIENCES}:
                return _plan_fail("Choose whether this plan is for a full school or Tuition Management only.")
            if tuition_tier not in {key for key, _ in SubscriptionPlan.TUITION_TIERS}:
                return _plan_fail("Choose a valid tuition package (basic, standard or premium).")
            if not plan_name:
                return _plan_fail("Plan name is required.")

            plan = None
            if plan_id:
                plan = SubscriptionPlan.objects.filter(pk=plan_id).first()
            elif plan_type:
                plan = SubscriptionPlan.objects.filter(plan_type=plan_type).first()
            if plan is None:
                if not plan_type:
                    base = f"{audience}_{slugify(plan_name)}"[:20] or "custom"
                    plan_type = base
                    suffix = 2
                    while SubscriptionPlan.objects.filter(plan_type=plan_type).exists():
                        tail = f"_{suffix}"
                        plan_type = f"{base[:20 - len(tail)]}{tail}"
                        suffix += 1
                plan = SubscriptionPlan(plan_type=plan_type)

            if plan.pk and (plan.audience or "school") != audience:
                has_active = SchoolSubscription.objects.filter(
                    plan=plan, is_active=True, end_date__gte=date.today()).exists()
                if has_active:
                    return _plan_fail(
                        "This plan already has active customers. Disable it and "
                        "create a new plan for the other product instead of "
                        "changing its audience."
                    )

            # ---- parse incoming values (fail closed) -----------------
            try:
                new_price = _Dec(str(request.POST.get("price") or 0)).quantize(_Dec("0.01"))
                if new_price < 0:
                    raise ValueError
            except Exception:
                return _plan_fail("Price must be a non-negative number.")
            new_cycle = request.POST.get("billing_cycle") or "term"
            if new_cycle not in {c for c, _ in SubscriptionPlan.BILLING_CYCLES}:
                return _plan_fail("Unknown billing cycle.")
            try:
                new_students = int(request.POST.get("max_students") or 0)
                new_teachers = int(request.POST.get("max_teachers") or 0)
                new_schools = int(request.POST.get("max_schools") or 0)
                new_trial = int(request.POST.get("trial_days") or 0)
                new_sort = int(request.POST.get("sort_order") or 0)
                if min(new_students, new_teachers, new_schools,
                       new_trial, new_sort) < 0:
                    raise ValueError
            except Exception:
                return _plan_fail(
                    "Capacity, schools allowed, trial days and sort order "
                    "must be whole numbers (0 = unlimited).")
            new_modules = (request.POST.getlist("modules")
                           or (list(plan.modules) if plan.pk else []))
            if audience == "tuition" and "tuition" not in new_modules:
                new_modules.append("tuition")
            acked = request.POST.get("ack_warnings") == "1"

            # ---- VALIDATION 1: unique price --------------------------
            # PlanDetector Layer 2 matches payments by amount only (a payment
            # does not carry the plan's billing cycle), so a paid price must
            # be unique across every active plan, not just within its cycle.
            clashes = SubscriptionPlan.objects.filter(
                is_active=True, price=new_price)
            if plan.pk:
                clashes = clashes.exclude(pk=plan.pk)
            clash = clashes.first() if new_price > 0 else None
            if clash is not None:
                return _plan_fail(
                    f"Save blocked: KES {new_price} is already used by the "
                    f"'{clash.name}' plan. PlanDetector matches payments by "
                    "unique amount across billing cycles — choose a different "
                    "price.")

            # ---- VALIDATION 2 & 3: cap / module warnings -------------
            today = date.today()
            active_subs = (
                SchoolSubscription.objects.select_related("school")
                .filter(plan=plan, is_active=True, end_date__gte=today)
                if plan.pk else SchoolSubscription.objects.none())
            over_cap = []
            for _sub in active_subs:
                s_count = Student.objects.filter(school=_sub.school).count()
                t_count = Teacher.objects.filter(school=_sub.school).count()
                if ((new_students and s_count > new_students)
                        or (new_teachers and t_count > new_teachers)):
                    over_cap.append(_sub.school.name)
            removed_modules = ([m for m in plan.modules if m not in new_modules]
                               if plan.pk else [])

            # Groups already running more schools than the new allowance can
            # never add another campus until the plan is raised again.
            over_seats = []
            if plan.pk and audience == "group" and new_schools:
                from .models import SchoolGroup as _SG
                for _g in _SG.objects.filter(plan=plan):
                    if _g.schools.count() > new_schools:
                        over_seats.append(_g.name)

            warnings = []
            if over_seats:
                warnings.append(
                    f"{len(over_seats)} group(s) already have more than "
                    f"{new_schools} schools and could not add another "
                    "campus. Existing schools keep access. Proceed?")
            if over_cap:
                warnings.append(
                    f"{len(over_cap)} schools currently exceed this new "
                    "limit. They will be unable to add new students, but "
                    "existing records will not be deleted. Proceed?")
            if removed_modules:
                warnings.append(
                    "Schools on this plan will immediately lose access to "
                    f"this module ({', '.join(removed_modules)}). Proceed?")
            if warnings and not acked:
                return _plan_fail(
                    "Save blocked — confirm the warnings first. "
                    + " ".join(warnings))

            # ---- save + safe sync in one transaction ----------------
            with _tx.atomic():
                plan.name = plan_name or plan.name or (plan_type or "Custom").title()
                plan.audience = audience
                plan.tuition_tier = tuition_tier
                plan.description = request.POST.get("description", "") or ""
                plan.price = new_price
                plan.billing_cycle = new_cycle
                plan.trial_days = new_trial
                plan.max_students = new_students
                plan.max_teachers = new_teachers
                plan.max_schools = new_schools
                plan.support_level = request.POST.get("support_level") or "basic"
                plan.pdf_enabled = "pdf_enabled" in request.POST
                plan.excel_enabled = "excel_enabled" in request.POST
                plan.is_active = "is_active" in request.POST
                plan.modules = new_modules
                plan.sort_order = new_sort
                plan.save()
                # PlanDetector's 5-minute price cache must see the new price
                # immediately — historical invoices are never altered.
                clear_plan_cache()
                synced = PlanSyncService.sync_active_subscriptions(
                    plan, edited_by=request.user)

            AuditLog.objects.create(
                user=request.user, school=None,
                action=f"Plan '{plan.name}' edited",
                action_type="plan_edit", module="billing",
                model_name="SubscriptionPlan", object_id=str(plan.pk),
                action_details=(
                    f"audience={audience}; tuition_tier={tuition_tier}; "
                    f"price={new_price} cycle={new_cycle}; "
                    f"students<={new_students}; teachers<={new_teachers}; "
                    f"schools<={new_schools}; "
                    f"modules={len(new_modules)}; "
                    f"warnings={' | '.join(warnings) if warnings else 'none'}; "
                    f"risk_acknowledged={acked}; synced_schools={synced}"),
            )
            messages.success(
                request,
                f"Plan '{plan.name}' saved and synced to {synced} active "
                f"school{'s' if synced != 1 else ''}.")
            return redirect("settings")

        # ---- Toggle a plan's availability -----------------------
        if action == "toggle_plan":
            plan = SubscriptionPlan.objects.filter(id=request.POST.get("plan_id")).first()
            if plan:
                plan.is_active = not plan.is_active
                plan.save()
                messages.success(
                    request,
                    f"Plan '{plan.name}' {'enabled' if plan.is_active else 'disabled'}.")
            return redirect("settings")

        # ---- Assign a plan to a school --------------------------
        if action == "assign_plan":
            school = School.objects.filter(id=request.POST.get("school_id")).first()
            plan = SubscriptionPlan.objects.filter(id=request.POST.get("plan_id")).first()
            if school and plan:
                from .plans import validate_plan_for_school

                try:
                    validate_plan_for_school(plan, school)
                except ValueError as exc:
                    messages.error(request, str(exc))
                    return redirect("settings")
                apply_plan_to_school(
                    plan, school,
                    start_date=request.POST.get("start_date") or None,
                    end_date=request.POST.get("end_date") or None,
                    updated_by=request.user)
                AuditLog.objects.create(
                    user=request.user, school=school,
                    action=f"Plan assigned: {plan.name}",
                    action_type="plan_assign", module="billing",
                    model_name="SubscriptionPlan", object_id=str(plan.pk),
                    action_details=(
                        f"audience={plan.audience}; price={plan.price}; "
                        f"cycle={plan.billing_cycle}; modules={len(plan.modules)}"),
                )
                messages.success(
                    request, f"{plan.name} assigned to {school.name} — "
                             f"capacity, billing, modules and entitlement updated.")
            else:
                messages.error(request, "Could not assign plan: school or plan missing.")
            return redirect("settings")

        # ---- EduSport plan catalog -------------------------------
        if action == "save_edusport_plan":
            from decimal import Decimal as _Dec

            from django.utils.text import slugify as _slugify

            from modules.edusport.entitlements import FEATURES as _ES_FEATURES
            from modules.edusport.entitlements import PLAN_FEATURES as _ES_PLAN_FEATURES
            from modules.edusport.models import OrganisationPlan

            plan_id = (request.POST.get("plan_id") or "").strip()
            plan = OrganisationPlan.objects.filter(pk=plan_id).first() if plan_id else None
            name = (request.POST.get("name") or "").strip()
            if not name:
                messages.error(request, "EduSport plan name is required.")
                return redirect("settings")
            try:
                monthly = _Dec(str(request.POST.get("monthly_price") or 0)).quantize(_Dec("0.01"))
                annual = _Dec(str(request.POST.get("annual_price") or 0)).quantize(_Dec("0.01"))
                if monthly < 0 or annual < 0:
                    raise ValueError
            except Exception:
                messages.error(request, "EduSport prices must be non-negative numbers.")
                return redirect("settings")
            try:
                trial_days = int(request.POST.get("trial_days") or 0)
                athlete_limit = int(request.POST.get("athlete_limit") or 0)
                club_limit = int(request.POST.get("club_limit") or 0)
                competition_limit = int(request.POST.get("competition_limit") or 0)
                storage_mb = int(request.POST.get("storage_mb") or 0)
                sort_order = int(request.POST.get("sort_order") or 0)
                if min(trial_days, athlete_limit, club_limit, competition_limit,
                       storage_mb, sort_order) < 0:
                    raise ValueError
            except Exception:
                messages.error(
                    request,
                    "EduSport limits, trial days and sort order must be whole "
                    "numbers (0 = unlimited).")
                return redirect("settings")

            features = [f for f in request.POST.getlist("features") if f in _ES_FEATURES]
            tier = request.POST.get("tier") or "starter"
            if tier not in {key for key, _ in OrganisationPlan.TIERS}:
                tier = "starter"
            if plan is None and not features:
                features = list(_ES_PLAN_FEATURES.get(tier, ()))

            if plan is None:
                slug = (request.POST.get("slug") or _slugify(name)).strip()[:40] or "plan"
                base, suffix = slug, 2
                while OrganisationPlan.objects.filter(slug=slug).exists():
                    tail = f"-{suffix}"
                    slug = f"{base[:40 - len(tail)]}{tail}"
                    suffix += 1
                plan = OrganisationPlan(slug=slug)
            elif request.POST.get("slug"):
                requested = _slugify(request.POST.get("slug"))[:40]
                if requested and requested != plan.slug and not OrganisationPlan.objects.filter(slug=requested).exists():
                    plan.slug = requested

            plan.name = name
            plan.tier = tier
            plan.description = (request.POST.get("description") or "")[:255]
            plan.monthly_price = monthly
            plan.annual_price = annual
            plan.trial_days = min(trial_days, 365)
            plan.athlete_limit = athlete_limit
            plan.club_limit = club_limit
            plan.competition_limit = competition_limit
            plan.storage_mb = storage_mb
            plan.features = features
            plan.is_active = "is_active" in request.POST
            plan.sort_order = min(sort_order, 999)
            plan.save()

            AuditLog.objects.create(
                user=request.user, school=None,
                action=f"EduSport plan '{plan.name}' {'created' if not plan_id else 'edited'}",
                action_type="edusport_plan_edit", module="settings",
                model_name="OrganisationPlan", object_id=str(plan.pk),
                action_details=(
                    f"slug={plan.slug}; tier={plan.tier}; monthly={plan.monthly_price}; "
                    f"annual={plan.annual_price}; features={len(plan.features)}; "
                    f"active={plan.is_active}"),
            )
            messages.success(
                request,
                f"EduSport plan '{plan.name}' saved. Existing subscribers "
                "immediately use the new limits and features.")
            return redirect("settings")

        if action == "activate_edusport_plan":
            from modules.edusport.models import OrganisationPlan, SportsOrganisation
            from modules.edusport.services import activate_subscription

            organisation = SportsOrganisation.objects.filter(
                pk=request.POST.get("organisation_id")).first()
            plan = OrganisationPlan.objects.filter(
                pk=request.POST.get("plan_id"), is_active=True).first()
            if organisation is None or plan is None:
                messages.error(request, "Choose an organisation and an active EduSport plan.")
                return redirect("settings")
            try:
                subscription = activate_subscription(
                    organisation, plan,
                    request.POST.get("billing_cycle") or "monthly",
                    actor=request.user, request=request,
                    amount_paid=request.POST.get("amount_paid") or None,
                    reference=request.POST.get("payment_reference", ""),
                )
            except Exception as exc:  # noqa: BLE001
                messages.error(request, f"EduSport activation failed: {exc}")
                return redirect("settings")
            AuditLog.objects.create(
                user=request.user, school=None,
                action=(f"EduSport plan activated: {plan.name} for "
                        f"{organisation.name} until "
                        f"{subscription.current_period_end:%d %b %Y}"),
                action_type="edusport_activation", module="settings",
                model_name="SportsOrganisationSubscription",
                object_id=str(subscription.pk),
            )
            messages.success(
                request,
                f"{plan.name} activated for {organisation.name}. The plan's "
                "workspace features are unlocked immediately.")
            return redirect("settings")

        # ---- Suspend / restore a subscription -------------------
        if action == "set_subscription_status":
            school = School.objects.filter(id=request.POST.get("school_id")).first()
            sub = SchoolSubscription.objects.filter(school=school).first()
            if sub:
                sub.is_active = request.POST.get("status") == "active"
                sub.save()
                messages.success(
                    request,
                    f"Subscription for {school.name} "
                    f"{'reactivated' if sub.is_active else 'suspended'}.")
            return redirect("settings")

    # ============================================================
    # Context
    # ============================================================
    all_plans = list(
        SubscriptionPlan.objects
        .annotate(active_subscribers=Count(
            "schools", filter=Q(
                schools__is_active=True,
                schools__end_date__gte=date.today())))
        .order_by("sort_order", "id")
    )
    plans = [p for p in all_plans if p.is_active]
    school_plans = [p for p in all_plans if (p.audience or "school") == "school"]
    group_plans = [p for p in all_plans if p.audience == "group"]
    tuition_plans = [p for p in all_plans if p.audience == "tuition"]
    plan_groups = [
        {
            "key": "school", "icon": "🏫", "label": "Full-school plans",
            "sub": "The complete school platform — academics, finance, communication and operations.",
            "plans": school_plans,
        },
        {
            "key": "group", "icon": "🏫🏫",
            "label": "School group plans (multi-campus)",
            "sub": "One account for a chain or campus cluster — the plan's school allowance decides how many schools the group may run.",
            "plans": group_plans,
        },
        {
            "key": "tuition", "icon": "🎓", "label": "Tuition Management only",
            "sub": "Standalone tuition centres — the tuition room only, with a product entitlement that activates automatically on payment.",
            "plans": tuition_plans,
        },
    ]
    school_groups = list(
        SchoolGroup.objects.select_related("plan", "director")
        .annotate(schools_count=Count("schools"))
        .order_by("name"))
    schools = School.objects.all().order_by("name")
    from .models import TuitionEntitlement as _TuitionEntitlement
    from modules.edusport.entitlements import FEATURES as _ES_FEATURES
    from modules.edusport.models import OrganisationPlan, SportsOrganisation

    edusport_plans = list(
        OrganisationPlan.objects
        .annotate(active_subscriptions=Count(
            "subscriptions", filter=Q(subscriptions__status="active")))
        .order_by("sort_order", "monthly_price", "id")
    )
    edusport_orgs = list(
        SportsOrganisation.objects.select_related("subscription__plan")
        .order_by("name")
    )
    edusport_features = [(f, f.replace("_", " ").title()) for f in _ES_FEATURES]

    today = date.today()
    school_rows = []
    for s in schools:
        sub = SchoolSubscription.objects.filter(school=s) \
            .select_related("plan").first()
        plan, _ = plan_for_school(s)
        billing, _ = SchoolBillingConfig.objects.get_or_create(school=s)
        school_rows.append({
            "school": s,
            "sub": sub,
            "plan": plan,
            "billing": billing,
            "students": Student.objects.filter(school=s).count(),
            "teachers": Teacher.objects.filter(school=s).count(),
            "days_left": max((sub.end_date - today).days, 0) if sub and sub.end_date else None,
            "status": "expired" if (sub and not sub.is_valid()) else
                      ("active" if sub and sub.is_active else "none"),
        })

    # Integration status for the Integrations tab (payment + SMS config).
    from modules.payments.models import PlatformPaymentConfiguration
    from modules.sms.models import SmsSettings

    pay_config = PlatformPaymentConfiguration.objects.filter(is_active=True).first()

    def _pay_mask(value, keep=3):
        return (value[:keep] + "*" * max(4, len(value) - keep)) if value else ""

    pay_masked = {}
    if pay_config:
        pay_masked = {
            "consumer_key": _pay_mask(pay_config.consumer_key),
            "consumer_secret": _pay_mask(pay_config.consumer_secret),
            "passkey": _pay_mask(pay_config.passkey),
        }

    sms_row = SmsSettings.get_solo()

    def _sms_mask(value):
        return (value[:3] + "*" * max(4, len(value) - 3)) if value else ""

    from modules.communication.models import WhatsAppSettings as _WASettings

    wa_row = _WASettings.load()

    from modules.billing.models import KcbBuniSettings as _KcbSettings

    _kcb_row = _KcbSettings.load()

    def _wa_mask(value):
        return (value[:6] + "..." + value[-4:]) if len(value or "") > 12 else ("set" if value else "")

    # A stored secret that decrypts to an empty string means the encryption key
    # changed or is missing: the admin must re-save the credentials below.
    from .integration_health import (
        ISSUE_KCB, ISSUE_PAYMENT, ISSUE_SMS, unreadable_secrets,
    )

    _unreadable_keys = {issue["key"] for issue in unreadable_secrets()}
    pay_secrets_unreadable = ISSUE_PAYMENT in _unreadable_keys
    sms_secrets_unreadable = ISSUE_SMS in _unreadable_keys
    kcb_secrets_unreadable = ISSUE_KCB in _unreadable_keys

    from modules.email.models import EmailSettings

    email_row = EmailSettings.get_solo()

    def _email_mask(value):
        return (value[:3] + "*" * max(4, len(value) - 3)) if value else ""

    # Global grading templates (Grading tab). Idempotent seeding; rules are
    # pre-serialized for the preview tables; edit links target the existing
    # superuser-only template editor.
    from . import grading as _grading

    _grading.ensure_builtin_templates()
    grading_templates = []
    for tpl in GradingSystem.objects.filter(school__isnull=True).prefetch_related("rules"):
        grading_templates.append({
            "system": tpl,
            "legend": _grading.grading_legend(grading_system=tpl),
            "rule_count": tpl.rules.count(),
            "schools_using": tpl.derived_systems.filter(school__isnull=False).count(),
        })

    # Plan-editor risk data — powers the client-side guardrails: unique
    # price checks (vs other active plans) and the per-plan list of active
    # schools with live usage for the cap/module warning modals.
    import json as _json

    plan_risk = {"new": {
        "others": [{"name": p.name, "price": str(p.price), "cycle": p.billing_cycle}
                   for p in all_plans if p.is_active],
        "schools": [], "modules": [],
    }}
    for _p in all_plans:
        _others = [{"name": o.name, "price": str(o.price), "cycle": o.billing_cycle}
                   for o in all_plans if o.is_active and o.pk != _p.pk]
        _schools = []
        for _sub in SchoolSubscription.objects.select_related("school").filter(
                plan=_p, is_active=True, end_date__gte=today):
            _schools.append({
                "name": _sub.school.name,
                "students": Student.objects.filter(school=_sub.school).count(),
                "teachers": Teacher.objects.filter(school=_sub.school).count(),
            })
        plan_risk[str(_p.pk)] = {
            "others": _others, "schools": _schools,
            "modules": list(_p.modules),
        }
    plan_risk_json = _json.dumps(plan_risk).replace("<", "\\u003c")

    # ---- Student ID format tab (per school) ---------------------
    # Control Tower sets the admission-number pattern for any school; the
    # school admin sees and edits the exact same row from Admissions.
    ct_schools = list(School.objects.order_by("name", "id"))
    ct_selected = None
    if request.GET.get("school"):
        try:
            ct_selected = School.objects.filter(
                pk=request.GET.get("school")).first()
        except (TypeError, ValueError):
            ct_selected = None
    if ct_selected is None:
        ct_selected = ct_schools[0] if ct_schools else None
    idf = None
    if ct_selected is not None:
        idf = _id_format_payload(
            ct_selected, action="save_student_id_format",
            schools=[{"id": s.pk, "name": s.name, "code": s.code or ""}
                     for s in ct_schools],
            can_choose_school=True)
    active_tab = request.GET.get("tab") or ""
    if active_tab not in ("plans", "schools", "global", "integrations",
                          "grading", "banner", "idformat", "offers"):
        active_tab = ""

    offer_ctx = build_offers_context(request) if active_tab == "offers" else {}

    banner_ctx = SystemSetting.banner_context()
    return render(request, "results/settings.html", {
        **offer_ctx,
        "idf": idf,
        "ct_schools": ct_schools,
        "ct_selected_school": ct_selected,
        "active_tab": active_tab,
        "config": config,
        "update_notice_status": banner_ctx["update_notice_status"],
        "plans": plans,
        "all_plans": all_plans,
        "school_plans": school_plans,
        "group_plans": group_plans,
        "school_groups": school_groups,
        "tuition_plans": tuition_plans,
        "plan_groups": plan_groups,
        "plan_audiences": SubscriptionPlan.AUDIENCES,
        "tuition_tiers": _TuitionEntitlement.PLAN_CHOICES,
        "edusport_plans": edusport_plans,
        "edusport_orgs": edusport_orgs,
        "edusport_features": edusport_features,
        "tuition_customers": School.objects.filter(tenant_mode="tuition_only").count(),
        "schools_on_plan": sum(1 for row in school_rows if row["plan"]),
        "edusport_org_count": len(edusport_orgs),
        "school_rows": school_rows,
        "module_choices": MODULE_CHOICES,
                        "integration_issues": unreadable_secrets(),
                "default_plans": DEFAULT_PLANS,
                "plan_risk_json": plan_risk_json,
        "pay_config": pay_config,
        "pay_masked": pay_masked,
        "pay_secrets_unreadable": pay_secrets_unreadable,
        "sms_secrets_unreadable": sms_secrets_unreadable,
        "sms_settings": sms_row,
        "sms_masked": {
            "partner_id": _sms_mask(sms_row.partner_id),
            "api_key": _sms_mask(sms_row.api_key),
            "shortcode": _sms_mask(sms_row.shortcode),
        },
        "wa_settings": wa_row,
        "wa_masked": {
            "token": _wa_mask(wa_row.token),
            "phone_number_id": wa_row.phone_number_id,
            "verify_token": _wa_mask(wa_row.verify_token),
        },
        "wa_webhook_url": request.build_absolute_uri("/modules/communication/whatsapp/webhook/"),
        "wa_webhook_verify_url": request.build_absolute_uri("/modules/communication/whatsapp/webhook/verify/"),
        "kcb_settings": _kcb_row,
        "kcb_secrets_unreadable": kcb_secrets_unreadable,
        "kcb_masked": {
            "consumer_key": _wa_mask(_kcb_row.consumer_key),
            "consumer_secret": _wa_mask(_kcb_row.consumer_secret),
            "api_key": _wa_mask(_kcb_row.api_key),
        },
        "kcb_callback_url": request.build_absolute_uri("/modules/payments/callback/kcb/"),
        "email_settings": email_row,
        "email_masked": {
            "smtp_username": _email_mask(email_row.smtp_username),
            "mailgun_api_key": _email_mask(email_row.mailgun_api_key),
        },
        "grading_templates": grading_templates,
        "grading_types": GradingSystem.GRADING_TYPES,
    })


@control_tower_required
def activity_log(request):
    """Control Tower Activity Log — audit trail plus live presence tracking."""
    from django.db.models import Q as _Q

    from .presence import live_snapshot

    tab = request.GET.get("tab", "audit")
    _today = timezone.now().date()
    a_type = request.GET.get("type", "")
    a_school = request.GET.get("school", "")
    a_q = request.GET.get("q", "").strip()

    if tab == "live":
        live = live_snapshot(
            school_id=a_school if str(a_school).isdigit() else None,
            role=request.GET.get("role", ""),
            status=request.GET.get("status", ""),
            query=a_q,
        )
        return render(request, "results/activity_log.html", {
            "tab": "live",
            "live": live,
            "schools": School.objects.all().order_by("name"),
            "roles": User.ROLES,
            "f_school": a_school,
            "f_role": request.GET.get("role", ""),
            "f_status": request.GET.get("status", ""),
            "f_q": a_q,
        })

    qs = AuditLog.objects.select_related("user", "school").order_by("-timestamp")
    if a_type:
        qs = qs.filter(action_type=a_type)
    if a_school:
        qs = qs.filter(school_id=a_school)
    if a_q:
        qs = qs.filter(_Q(action__icontains=a_q)
                       | _Q(action_details__icontains=a_q)
                       | _Q(user__username__icontains=a_q))

    total = qs.count()
    today = qs.filter(timestamp__date=_today).count()
    creates = qs.filter(action_type="create").count()
    updates = qs.filter(action_type="update").count()
    deletes = qs.filter(action_type="delete").count()
    actors = qs.values("user_id").distinct().count()

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(request, "results/activity_log.html", {
        "tab": "audit",
        "logs": page_obj,
        "schools": School.objects.all().order_by("name"),
        "f_type": a_type,
        "f_school": a_school,
        "f_q": a_q,
        "total": total,
        "today": today,
        "creates": creates,
        "updates": updates,
        "deletes": deletes,
        "actors": actors,
    })


@control_tower_required
def activity_log_live(request):
    """JSON heartbeat for the Real-time Tracking tab (polled by the page)."""
    from django.core.serializers.json import DjangoJSONEncoder

    from .presence import live_snapshot

    school = request.GET.get("school", "")
    snapshot = live_snapshot(
        school_id=int(school) if school.isdigit() else None,
        role=request.GET.get("role", ""),
        status=request.GET.get("status", ""),
        query=request.GET.get("q", "").strip(),
    )
    return JsonResponse(snapshot, encoder=DjangoJSONEncoder)



def help_support(request):
    return render(request, 'results/help_support.html')


from django.http import HttpResponse

@login_required
def export_pdf(request):
    # your PDF generation logic here
    return HttpResponse("PDF export coming soon")

@login_required
def export_excel(request):
    # your Excel generation logic here
    return HttpResponse("Excel export coming soon")

@login_required
def ai_summary(request):
    # your AI summary logic here
    return HttpResponse("AI summary coming soon")
from django.shortcuts import render

@login_required
def academic_reports(request):
    # Later you can query exam results, performance data, etc.
    # Template lives in results/templates/results/ — the bare name 500'd
    # with TemplateDoesNotExist for every user.
    return render(request, "results/academic_reports.html")
from django.shortcuts import render


@login_required
def report_forms(request):
    # Later you can query student report forms from the DB
    return render(request, "results/report_forms.html")


@login_required
def finance_reports(request):
    # Later you can query fee payments, balances, revenue analytics
    return render(request, "results/finance_reports.html")

# in results/views.py
@login_required
def attendance_reports(request):
    return render(request, "results/attendance_reports.html")



def _avatar_response(request, user):
    """Stream one person's picture with a validator and a cache header."""
    from .avatars import avatar_thumbnail, avatar_version

    found = avatar_thumbnail(user)
    if not found:
        raise Http404("No profile picture")
    payload, mime = found
    etag = '"%s"' % (avatar_version(user) or "none")
    # A versioned URL plus a validator means a repeat visit costs a 304 and a
    # fresh upload is picked up immediately instead of after the old hour-long
    # cache expired (which also served the previous account's photo here).
    if request.headers.get("If-None-Match") == etag:
        response = HttpResponseNotModified()
    else:
        response = HttpResponse(payload, content_type=mime)
        response["Content-Length"] = str(len(payload))
    response["ETag"] = etag
    response["Cache-Control"] = "private, max-age=604800"
    return response


@login_required
def my_avatar(request):
    """Serve the signed-in user's profile picture.

    Pages link here instead of inlining the file as a base64 data URI: a
    120 KB photo used to add ~160 KB to every single response because base64
    is incompressible, and the browser now downloads it once and reuses it.
    """
    return _avatar_response(request, request.user)


@login_required
def user_avatar(request, pk):
    """Serve any user's profile picture, for lists that show other people.

    The plain ``/profile/avatar/`` URL always streams the *signed-in* user,
    so a staff list that used it showed the viewer's face on every row (or a
    broken image when the viewer had no photo). This endpoint names the
    person. A caller may read a picture only inside their own school, or from
    the head office.
    """
    from django.shortcuts import get_object_or_404 as _get_or_404

    target = _get_or_404(User, pk=pk)
    if target.pk != request.user.pk:
        same_school = (
            target.school_id is not None
            and target.school_id == getattr(request.user, "school_id", None)
        )
        head_office = request.user.is_superuser or getattr(
            request.user, "role", "") in ("ceo", "super_admin")
        if not (same_school or head_office):
            raise Http404("No profile picture")
    return _avatar_response(request, target)


@login_required
@login_required
def edit_profile(request):
    if request.method == "POST":
        form = EditProfileForm(
            request.POST,
            request.FILES,
            instance=request.user
        )

        if form.is_valid():
            form.save()
            messages.success(request, "Your profile has been updated.")
            # A head-office login returns to its own dashboard, exactly as a
            # school admin returns to the school dashboard.
            from .group_access import is_group_head

            if is_group_head(request.user):
                return redirect("group_console")
            return redirect("dashboard")

    else:
        form = EditProfileForm(instance=request.user)

    return render(request, "results/edit_profile.html", {"form": form})

def download_weekly_overview(request):
    from .audit import log_event, EVENT_TYPE_DOWNLOAD
    log_event(request.user, getattr(request.user, "school", None),
              "Downloaded weekly attendance overview",
              action_type=EVENT_TYPE_DOWNLOAD, module="attendance",
              model_name="Attendance", request=request)

    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    if not start_date or not end_date:
        return HttpResponse(
            "Please provide both start and end dates.",
            status=400
        )

    try:
        start_date = dt.datetime.strptime(
            start_date,
            "%Y-%m-%d"
        ).date()

        end_date = dt.datetime.strptime(
            end_date,
            "%Y-%m-%d"
        ).date()

    except ValueError:
        return HttpResponse(
            "Invalid date format. Use YYYY-MM-DD.",
            status=400
        )

    # ================= ATTENDANCE =================
    # A school's weekly register must never contain another school's pupils.
    user = request.user
    is_control = bool(
        user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")
    )
    school_id = getattr(user, "school_id", None)
    attendance_records = Attendance.objects.filter(
        date__range=[start_date, end_date]
    )
    students = Student.objects.all()
    if is_control:
        selected_school = request.GET.get("school")
        if selected_school:
            attendance_records = attendance_records.filter(
                student__school_id=selected_school
            )
            students = students.filter(school_id=selected_school)
    elif school_id:
        attendance_records = attendance_records.filter(student__school_id=school_id)
        students = students.filter(school_id=school_id)
    else:
        attendance_records = attendance_records.none()
        students = students.none()

    students = students.order_by("name")

    # ================= CREATE DATE HEADERS =================
    week_days = []

    current_day = start_date

    while current_day <= end_date:
        week_days.append(current_day)
        current_day += dt.timedelta(days=1)

    # ================= ATTENDANCE LOOKUP =================
    # One query for the whole roster instead of one query per pupil.
    records_by_student = {}
    for record in attendance_records.select_related("student"):
        records_by_student.setdefault(record.student_id, {})[record.date] = (
            str(record.status).strip().lower()
        )

    attendance_lookup = {
        student.id: records_by_student.get(student.id, {})
        for student in students
    }

    # ================= TEMPLATE =================
    template = get_template(
        "results/weekly_overview_pdf.html"
    )

    html = template.render({
        "students": students,
        "attendance_lookup": attendance_lookup,
        "week_days": week_days,
        "start_date": start_date,
        "end_date": end_date,
    })

    # ================= PDF =================
    response = HttpResponse(
        content_type="application/pdf"
    )

    response[
        "Content-Disposition"
    ] = "attachment; filename=weekly_overview.pdf"

    pisa_status = pisa.CreatePDF(
        html,
        dest=response
    )

    if pisa_status.err:
        return HttpResponse(
            "Error generating PDF",
            status=500
        )

    return response

@login_required
@require_perm("can_manage_students")
def student_detail(request, pk):
    school = get_school(request.user)
    student = (get_object_or_404(Student, id=pk, school=school)
               if school else get_object_or_404(Student, id=pk))

    from .portal import provision_student_account, student_login_credentials

    # Portal login management: issue the account, or put the password back to
    # the Student ID so the school can hand the credentials out again.
    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create_account":
            user = provision_student_account(student)
            messages.success(
                request,
                f"Portal login ready for {student.name} — username "
                f"{user.username}, password {student.student_id}.",
            )
            AuditLog.objects.create(
                user=request.user, school=student.school,
                action="Created student portal login",
                action_details=f"Created portal login for student: {user.username}",
                model_name="User", object_id=str(user.id),
            )

        elif action == "reset_password" and student.user:
            user = student.user
            user.set_password(student.student_id)
            user.must_change_password = True
            user.is_active = True
            user.save(update_fields=["password", "must_change_password", "is_active"])
            messages.success(
                request,
                f"Password for {student.name} reset to the Student ID "
                f"({student.student_id}). They must choose a new one at first sign-in.",
            )
            AuditLog.objects.create(
                user=request.user, school=student.school,
                action="Reset student portal password",
                action_details=f"Reset portal password for student: {user.username}",
                model_name="User", object_id=str(user.id),
            )

        return redirect("student_detail", pk=student.id)

    return render(request, "results/student_detail.html", {
        "student": student,
        "login": student_login_credentials(student),
        "login_url": request.build_absolute_uri(reverse("login")),
    })

def _can_manage_school_calendar(user):
    """Only school admins (and platform staff) may change calendar entries."""
    return bool(
        user.is_superuser
        or (getattr(user, "role", "") or "").lower() in ("admin", "ceo", "super_admin")
    )


@login_required
def school_calendar_view(request):
    """The school's own events calendar — shared by admins, teachers and staff."""
    school = get_school(request.user)
    events = (SchoolEvent.objects.filter(school=school) if school is not None
              else SchoolEvent.objects.all()).order_by("event_date", "title")
    return render(request, "calendar/school_calendar.html", {
        "events": events,
        "can_manage_events": _can_manage_school_calendar(request.user),
        "today": timezone.localdate(),
    })

@login_required
def calendar_events(request):
    """JSON feed used by FullCalendar on the school calendar page."""
    school = get_school(request.user)
    events = SchoolEvent.objects.filter(school=school) if school is not None else SchoolEvent.objects.all()

    data = []
    for e in events:
        when = e.event_date
        if when is not None and timezone.is_aware(when):
            when = timezone.localtime(when)
        data.append({
            "id": e.id,
            "title": e.title,
            "start": when.strftime("%Y-%m-%d") if when else "",
            "allDay": True,
            "color": "#2563eb",
            "description": e.description or "",
        })

    return JsonResponse(data, safe=False)

@login_required
def add_event(request):
    """Add one school event. FullCalendar and the event list share this row."""
    from django.utils.dateparse import parse_date

    if not _can_manage_school_calendar(request.user):
        messages.error(request, "Only a school administrator can add calendar events.")
        return redirect("school_calendar")
    school = get_school(request.user)

    if request.method == "POST":
        raw_date = request.POST.get("date") or ""
        day = parse_date(raw_date)
        title = (request.POST.get("title") or "").strip()
        if not title or day is None:
            messages.error(request, "An event needs a title and a valid date.")
            return render(request, "calendar/event_form.html", {
                "event": None, "form_data": request.POST,
            })

        SchoolEvent.objects.create(
            school=school,
            title=title[:255],
            description=(request.POST.get("description") or "").strip(),
            event_date=timezone.make_aware(datetime.combine(day, datetime.min.time())),
            created_by=request.user,
        )
        messages.success(request, f"{title} added to the school calendar.")
        return redirect("school_calendar")

    return render(request, "calendar/event_form.html", {
        "event": None, "form_data": {},
    })

@login_required
def event_detail(request, event_id):

    school = get_school(request.user)

    event = get_object_or_404(SchoolEvent, id=event_id, school=school)

    return render(request, "calendar/event_detail.html", {
        "event": event,
        "can_manage_events": _can_manage_school_calendar(request.user),
    })
@login_required
def edit_event(request, event_id):
    """Edit a school event without changing its school or creator."""
    from django.utils.dateparse import parse_date

    if not _can_manage_school_calendar(request.user):
        messages.error(request, "Only a school administrator can edit calendar events.")
        return redirect("school_calendar")
    school = get_school(request.user)
    event = get_object_or_404(SchoolEvent, id=event_id, school=school)

    if request.method == "POST":
        raw_date = request.POST.get("date") or ""
        day = parse_date(raw_date)
        title = (request.POST.get("title") or "").strip()
        if not title or day is None:
            messages.error(request, "An event needs a title and a valid date.")
            return render(request, "calendar/event_form.html", {
                "event": event, "form_data": request.POST,
            })
        event.title = title[:255]
        event.description = (request.POST.get("description") or "").strip()
        event.event_date = timezone.make_aware(datetime.combine(day, datetime.min.time()))
        event.save(update_fields=["title", "description", "event_date"])
        messages.success(request, f"{event.title} updated.")
        return redirect("school_calendar")

    return render(request, "calendar/event_form.html", {"event": event})

@login_required
def delete_event(request, event_id):

    if not _can_manage_school_calendar(request.user):
        messages.error(request, "Only a school administrator can delete calendar events.")
        return redirect("school_calendar")
    school = get_school(request.user)
    event = get_object_or_404(SchoolEvent, id=event_id, school=school)

    if request.method == "POST":
        title = event.title
        event.delete()
        messages.success(request, f"{title} removed from the school calendar.")
        return redirect("school_calendar")

    return render(request, "calendar/delete_event.html", {"event": event})




@login_required
@require_perm("can_manage_fees")
def defaulters_view(request):

    User = get_user_model()
    school = request.user.school

    # =========================================================
    # FILTERS
    # =========================================================
    class_filter = request.GET.get("class")
    term_filter = request.GET.get("term")   # ✅ NEW
    student_filter = request.GET.get("student")     # ✅ NEW: receipt history
    active_tab = request.GET.get("tab", "")         # ✅ NEW: open a specific tab

    # ✅ NEW: after a payment is saved we land here with ?saved_fee=<id> so
    # the dashboard can show the receipt-download dialog.
    saved_fee = None
    saved_fee_id = request.GET.get("saved_fee")
    if saved_fee_id:
        saved_fee = Fee.objects.cash().filter(
            id=saved_fee_id, student__school=school
        ).first()

    # ✅ NEW: most recently used term, so the payment form pre-selects the term
    # the last fee was paid for instead of silently defaulting to Term 1.
    default_term = (
        Fee.objects.filter(school=school)
        .order_by("-date_paid", "-id")
        .values_list("term", flat=True)
        .first()
    )

    # =========================================================
    # PAYMENT HANDLING
    # =========================================================
    if request.method == "POST":
        form = FeeForm(request.POST, user=request.user)

        if form.is_valid():
            fee = form.save(commit=False)
            fee.received_by = request.user
            fee.save()

            # Fee.save() auto-links the invoice and writes the single
            # Ledger PAYMENT entry - invoice stays in sync automatically.

            messages.success(request, "Fee payment recorded successfully!")
            # Show the receipt-download dialog on the fee dashboard instead of
            # jumping straight to the receipt page.
            return redirect(f"{reverse('defaulters')}?saved_fee={fee.id}&term={fee.term}")

    else:
        form = FeeForm(user=request.user)

    # =========================================================
    # STUDENTS BASE QUERY
    # =========================================================
    students_qs = Student.objects.filter(school=school).select_related("student_class")

    if class_filter:
        students_qs = students_qs.filter(student_class__name=class_filter)

    # =========================================================
    # RECEIPT HISTORY — every payment (Fee record) is a receipt
    # =========================================================
    receipts = (
        Fee.objects.filter(school=school)
        .select_related("student", "student__student_class")
        .order_by("-date_paid", "-id")
    )
    if student_filter:
        receipts = receipts.filter(student_id=student_filter)
    if class_filter:
        receipts = receipts.filter(student__student_class__name=class_filter)
    if term_filter:
        receipts = receipts.filter(term=term_filter)

    # ⬇ Download the filtered receipt history as a PDF
    if request.GET.get("download"):
        html_string = render_to_string("results/receipt_history_pdf.html", {
            "school": school,
            # A transfer credit is not a receipt at this campus.
            "receipts": receipts.exclude(payment_method="Transfer credit"),
        })
        result = io.BytesIO()
        pisa.CreatePDF(html_string, dest=result)
        response = HttpResponse(result.getvalue(), content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="receipt_history.pdf"'
        return response

    # =========================================================
    # BULK AGGREGATION — 2 queries instead of 2 per student.
    # The old N+1 loop issued an aggregate query per student and timed
    # out on large schools (proxy 502 upstream error).
    # =========================================================
    paid_qs = Ledger.objects.filter(
        school=school,
        transaction_type="PAYMENT"
    )
    if term_filter:
        paid_qs = paid_qs.filter(description__icontains=term_filter)

    paid_by_student = dict(
        paid_qs.exclude(student_id__isnull=True)
        .values("student_id")
        .annotate(total=Sum("amount"))
        .values_list("student_id", "total")
    )

    invoiced_by_student = dict(
        Invoice.objects.filter(school=school)
        .exclude(student_id__isnull=True)
        .values("student_id")
        .annotate(total=Sum("grand_total"))
        .values_list("student_id", "total")
    )

    all_students = []

    for student in students_qs:

        total_paid = float(paid_by_student.get(student.id, 0) or 0)
        fee_due = float(invoiced_by_student.get(student.id, 0) or 0)

        balance = fee_due - total_paid

        student.fee_due_calc = fee_due
        student.fee_paid_calc = total_paid
        student.balance_value = balance

        if fee_due == 0:
            student.status_calc = "No Invoice"
        elif balance <= 0:
            student.status_calc = "Cleared"
        elif total_paid > 0:
            student.status_calc = "Partial"
        else:
            student.status_calc = "Pending"

        all_students.append(student)

    # =========================================================
    # DEFAULTERS
    # =========================================================
    defaulters = [s for s in all_students if s.balance_value > 0]

    # =========================================================
    # CLASS SUMMARY
    # =========================================================
    class_fee_stats = []

    class_qs = Student.objects.filter(school=school)

    if class_filter:
        class_qs = class_qs.filter(student_class__name=class_filter)

    class_names = class_qs.values_list("student_class__name", flat=True).distinct()

    # Bulk totals per class — 2 queries instead of 2 per student
    paid_by_class = dict(
        Ledger.objects.filter(school=school, transaction_type="PAYMENT")
        .exclude(student__isnull=True)
        .values("student__student_class__name")
        .annotate(total=Sum("amount"))
        .values_list("student__student_class__name", "total")
    )
    if term_filter:
        paid_by_class = dict(
            Ledger.objects.filter(
                school=school,
                transaction_type="PAYMENT",
                description__icontains=term_filter,
            )
            .exclude(student__isnull=True)
            .values("student__student_class__name")
            .annotate(total=Sum("amount"))
            .values_list("student__student_class__name", "total")
        )
    due_by_class = dict(
        Invoice.objects.filter(school=school)
        .exclude(student__isnull=True)
        .values("student__student_class__name")
        .annotate(total=Sum("grand_total"))
        .values_list("student__student_class__name", "total")
    )

    for class_name in class_names:

        total_due = float(due_by_class.get(class_name, 0) or 0)
        total_paid = float(paid_by_class.get(class_name, 0) or 0)

        class_fee_stats.append({
            "student_class__name": class_name,
            "total_due": total_due,
            "total_paid": total_paid,
            "pending": total_due - total_paid,
        })

    # =========================================================
    # CLASSES
    # =========================================================
    classes = Student.objects.filter(school=school)\
        .values("student_class__id", "student_class__name")\
        .distinct()

    # =========================================================
    # TOTAL PAID
    # =========================================================
    paid_qs = Ledger.objects.filter(
        school=school,
        transaction_type="PAYMENT"
    )

    if class_filter:
        paid_qs = paid_qs.filter(student__student_class__name=class_filter)

    if term_filter:
        paid_qs = paid_qs.filter(description__icontains=term_filter)

    total_paid_amount = paid_qs.aggregate(total=Sum("amount"))["total"] or 0

    # =========================================================
    # TODAY TOTAL
    # =========================================================
    today = now().date()

    today_total = Ledger.objects.filter(
        school=school,
        transaction_type="PAYMENT",
        date__date=today
    ).aggregate(total=Sum("amount"))["total"] or 0

    # =========================================================
    # MONTHLY TREND
    # =========================================================
    payment_qs = Ledger.objects.filter(
        school=school,
        transaction_type="PAYMENT"
    )

    if class_filter:
        payment_qs = payment_qs.filter(student__student_class__name=class_filter)

    if term_filter:
        payment_qs = payment_qs.filter(description__icontains=term_filter)

    monthly_map = {}

    for p in payment_qs:
        try:
            month_name = calendar.month_name[p.date.month]
            monthly_map[month_name] = monthly_map.get(month_name, 0) + float(p.amount or 0)
        except:
            continue

    fee_months = list(monthly_map.keys())
    fee_collected_per_month = list(monthly_map.values())

    # =========================================================
    # STATS
    # =========================================================
    total_students = len(all_students)

    cleared_students = len([s for s in all_students if s.status_calc == "Cleared"])
    pending_students = len([s for s in all_students if s.status_calc == "Pending"])
    partial_students = len([s for s in all_students if s.status_calc == "Partial"])

    total_balance = sum(float(s.balance_value or 0) for s in all_students)

    # =========================================================
    # USERS
    # =========================================================
    all_users = User.objects.filter(school=school)

    module_list = ModulePermission.MODULES

    # =========================================================
    # RENDER
    # =========================================================
    return render(request, "results/defaulters.html", {

        "defaulters": defaulters,
        "all_students": all_students,
        "class_fee_stats": class_fee_stats,
        "classes": classes,

        "receipts": receipts,            # ✅ NEW: all payments in Receipt History
        # select_related: the students table prints each student's class, and
        # without it every row costs its own lookup against the class table.
        "students": (Student.objects.filter(school=school)
                     .select_related("student_class").order_by("name")),
        "active_tab": active_tab,        # ✅ NEW: open the Receipt History tab

        "income": total_paid_amount,
        "total_paid_amount": total_paid_amount,
        "today_total": today_total,

        "fee_months_json": fee_months,
        "fee_collected_per_month_json": fee_collected_per_month,

        "form": form,

        "total_students": total_students,
        "cleared_students": cleared_students,
        "pending_students": pending_students,
        "partial_students": partial_students,
        "total_balance": total_balance,

        "all_users": all_users,
        "module_list": module_list,

        "selected_class": class_filter,
        "selected_term": term_filter,   # ✅ NEW
        "payment_term": term_filter or default_term,  # ✅ NEW: form pre-select
        "saved_fee": saved_fee,         # ✅ NEW: receipt-download dialog

        "can_summary": has_access(request.user, "summary", "view"),
        "can_students": has_access(request.user, "students", "view"),
        "can_trends": has_access(request.user, "trend", "view"),
        "can_payments": has_access(request.user, "payments", "view"),
        "can_fee_structure": has_access(request.user, "fee_structure", "view"),
        "can_fee_statements": has_access(request.user, "fee_statement", "view"),
        "can_invoices": has_access(request.user, "invoices", "view"),
        "can_ledger": has_access(request.user, "ledger", "view"),
        "can_daily": has_access(request.user, "daily", "view"),
        "can_methods": has_access(request.user, "methods", "view"),
        "can_exports": has_access(request.user, "exports", "view"),
        "can_store": _can_open_store(request.user),
    })
    

@desk_required("finance")
def defaulters_pdf(request):

    school = request.user.school

    class_filter = request.GET.get("class")
    student_id = request.GET.get("student_id")
    term_filter = request.GET.get("term")   # ✅ NEW

    # =========================================================
    # BASE QUERY
    # =========================================================
    students = Student.objects.filter(school=school)

    if class_filter:
        students = students.filter(student_class__name=class_filter)

    if student_id:
        students = students.filter(student_id__icontains=student_id)

    # =========================================================
    # DEFUALTERS CALCULATION
    # =========================================================
    student_list = []

    for s in students:

        # ============================
        # TOTAL PAID (TERM-AWARE)
        # ============================
        fee_qs = Fee.objects.filter(
            student=s,
            school=school
        )

        if term_filter:
            fee_qs = fee_qs.filter(term=term_filter)

        total_paid = fee_qs.aggregate(
            total=Sum("amount")
        )["total"] or 0

        total_paid = float(total_paid)

        # ============================
        # TOTAL DUE (same term scope as the payments above — an
        # all-term due against one term's payments invented defaulters)
        # ============================
        invoice_qs = Invoice.objects.filter(
            student=s,
            school=school
        )
        if term_filter:
            invoice_qs = invoice_qs.filter(term=term_filter)

        fee_due = invoice_qs.aggregate(
            total=Sum("grand_total")
        )["total"] or 0

        fee_due = float(fee_due or 0)

        pending = fee_due - total_paid

        # ============================
        # ONLY DEFAULTERS
        # ============================
        if pending > 0:
            student_list.append({
                "class": s.student_class.name if s.student_class else "",
                "name": s.name,
                "student_id": s.student_id,
                "term": term_filter or "All Terms",   # ✅ NEW
                "fee_due": fee_due,
                "fee_paid": total_paid,
                "pending": pending
            })

    # =========================================================
    # PDF RESPONSE
    # =========================================================
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="defaulters.pdf"'

    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(A4),
        rightMargin=20,
        leftMargin=20,
        topMargin=20,
        bottomMargin=20
    )

    styles = getSampleStyleSheet()
    elements = []

    elements.extend(_client_pdf_header(
        school, "Fee Defaulters Report",
        term_filter or "All terms"))
    elements.append(Spacer(1, 6))

    # =========================================================
    # TABLE DATA (TERM ADDED)
    # =========================================================
    data = [[
        "Class",
        "Student",
        "Student ID",
        "Term",          # ✅ NEW COLUMN
        "Fee Due",
        "Fee Paid",
        "Pending"
    ]]

    for s in student_list:
        data.append([
            s["class"],
            s["name"],
            s["student_id"],
            s["term"],     # ✅ NEW VALUE
            f"{s['fee_due']}",
            f"{s['fee_paid']}",
            f"{s['pending']}"
        ])

    if not student_list:
        data.append(["No defaulters found", "", "", "", "", "", ""])

    table = Table(data, colWidths=[90, 180, 100, 80, 90, 90, 90])

    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))

    elements.append(table)

    doc.build(elements)

    return response


@login_required
def generate_receipt_pdf(request, pk):

    school = get_school(request.user)
    fee = (
        get_object_or_404(Fee, id=pk, school=school)
        if school else get_object_or_404(Fee, id=pk)
    )

    student = fee.student
    school = student.school

    # ================= SAFE HELPER =================
    def safe(value):
        return "" if value is None else str(value)

    # ================= BALANCE =================
    fee_due = getattr(student, "fee_due", 0) or 0
    fee_paid = getattr(student, "fee_paid", 0) or 0
    balance = fee_due - fee_paid

    # ================= RESPONSE =================
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="receipt_{fee.id}.pdf"'

    doc = SimpleDocTemplate(response, pagesize=A4)
    styles = getSampleStyleSheet()
    elements = []

    # ================= HEADER =================
    school_name = safe(getattr(school, "name", "School"))

    school_address = (
        getattr(school, "location", None)
        or getattr(school, "address", None)
        or "N/A"
    )

    elements.append(Paragraph(f"<b>{school_name}</b>", styles["Title"]))
    elements.append(Paragraph(safe(school_address), styles["Normal"]))
    elements.append(Spacer(1, 12))

    elements.append(Paragraph("<b>FEE PAYMENT RECEIPT</b>", styles["Heading2"]))
    elements.append(Spacer(1, 12))

    # ================= STUDENT INFO =================
    data1 = [
        ["Student", safe(student.name)],
        ["Class", safe(getattr(student.student_class, "name", ""))],
        ["Student ID", safe(student.student_id)],
        ["Date Paid", safe(fee.date_paid)],
    ]

    table1 = Table(data1, colWidths=[160, 300])
    table1.setStyle(TableStyle([
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("BACKGROUND", (0,0), (0,-1), colors.lightgrey),
        ("TEXTCOLOR", (0,0), (-1,-1), colors.black),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("PADDING", (0,0), (-1,-1), 6),
    ]))

    elements.append(table1)
    elements.append(Spacer(1, 15))

    # ================= PAYMENT INFO =================
    data2 = [
        ["Category", safe(getattr(fee, "category", "Fee"))],
        ["Amount", f"{fee.amount}"],
        ["Payment Method", safe(fee.payment_method)],
        ["Total", f"{fee.amount}"],
    ]

    table2 = Table(data2, colWidths=[160, 300])
    table2.setStyle(TableStyle([
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("BACKGROUND", (0,0), (-1,0), colors.whitesmoke),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("PADDING", (0,0), (-1,-1), 6),
    ]))

    elements.append(table2)
    elements.append(Spacer(1, 15))

    # ================= BALANCE =================
    elements.append(Paragraph(f"<b>Balance:</b> {balance}", styles["Normal"]))
    elements.append(Spacer(1, 20))

    # ================= STAMP =================
    elements.append(Paragraph("Official Stamp: __________________________", styles["Normal"]))

    doc.build(elements)

    return response


from django.shortcuts import render, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.db.models import Sum
from django.utils import timezone

from datetime import datetime, date

from .models import Student, Fee, Invoice
from .utils.permissions import has_access


# ================= HELPER (VERY IMPORTANT) =================
def normalize_date(value):
    """
    Converts date/datetime to safe sortable datetime
    """
    if value is None:
        return datetime.min

    if isinstance(value, datetime):
        return value

    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())

    return datetime.min


from decimal import Decimal
from django.shortcuts import get_object_or_404, render
from django.contrib.auth.decorators import login_required
from .models import Student, Ledger


@login_required
def student_statement(request, student_id):

    school = get_school(request.user)
    student = (
        get_object_or_404(Student, id=student_id, school=school)
        if school else get_object_or_404(Student, id=student_id)
    )

    ledger = Ledger.objects.filter(
        student=student
    ).order_by("date")

    statement = []
    running_balance = Decimal("0.00")

    # =========================================================
    # BUILD STATEMENT
    # =========================================================
    for l in ledger:

        amount = Decimal(str(l.amount or 0))

        if l.transaction_type == "INVOICE":
            debit = amount
            credit = Decimal("0.00")
            running_balance += debit

        elif l.transaction_type == "PAYMENT":
            debit = Decimal("0.00")
            credit = amount
            running_balance -= credit

        else:
            debit = Decimal("0.00")
            credit = Decimal("0.00")

        statement.append({
            "date": l.date,
            "type": l.transaction_type,
            "description": l.description,
            "debit": debit,
            "credit": credit,
            "balance": running_balance,
        })

    # =========================================================
    # TOTALS (LEDGER IS SOURCE OF TRUTH)
    # =========================================================
    total_billed = ledger.filter(
        transaction_type="INVOICE"
    ).aggregate(
        total=Sum("amount")
    )["total"] or Decimal("0.00")

    total_paid = ledger.filter(
        transaction_type="PAYMENT"
    ).aggregate(
        total=Sum("amount")
    )["total"] or Decimal("0.00")

    balance = running_balance

    # =========================================================
    # STATUS
    # =========================================================
    if balance <= 0:
        status = "Cleared"
    elif total_paid > 0:
        status = "Partial"
    else:
        status = "Pending"

    return render(request, "results/student_statement.html", {
        "student": student,
        "statement": statement,
        "total_billed": total_billed,
        "total_paid": total_paid,
        "balance": balance,
        "status": status,
    })

    

from django.db.models import Sum
from datetime import timedelta
from django.utils.timezone import now
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse

from reportlab.platypus import (
    SimpleDocTemplate,
    Table,
    TableStyle,
    Paragraph,
    Spacer
)

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import letter, landscape


def _client_pdf_header(school, title, subtitle=""):
    """Branded masthead for ReportLab report exports: client logo, client
    name, report title and generation date — never dashboard KPI cards."""
    from reportlab.platypus import Image as RLImage

    styles = getSampleStyleSheet()
    out = []
    try:
        if school is not None and getattr(school, "logo", None):
            from results.utils.storage import resolve_local_path

            with resolve_local_path(school.logo) as logo_path:
                if logo_path:
                    out.append(RLImage(logo_path, width=40, height=40))
                    out.append(Spacer(1, 6))
    except Exception:  # pragma: no cover - branding is best effort
        pass
    out.append(Paragraph(
        school.name if school is not None else "EduData Hub", styles["Title"]))
    out.append(Paragraph(title, styles["Heading2"]))
    if subtitle:
        out.append(Paragraph(subtitle, styles["Normal"]))
    out.append(Paragraph(
        "Generated %s · EduData Hub" %
        timezone.localtime().strftime("%d %b %Y, %H:%M"), styles["Normal"]))
    out.append(Spacer(1, 12))
    return out


@login_required
def export_finance_pdf(request):
    """Legacy finance-report URL: delegates to the client-branded, report-only
    collections export used by the accountant dashboard."""
    from .finance_exports import build_report_response
    return build_report_response(request, "collections", "pdf")


@login_required
def export_finance_excel(request):
    """Legacy finance-report URL: delegates to the branded collections
    workbook (logo + school name on the sheet, no dashboard chrome)."""
    from .finance_exports import build_report_response
    return build_report_response(request, "collections", "excel")



from django.shortcuts import render, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.db.models import Sum

from .models import Student, Fee, Invoice
from .utils.permissions import has_access


@login_required
def student_statement(request, student_id):

    # ================= PERMISSION =================
    if not has_access(request.user, "statement", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school

    # ================= STUDENT =================
    student = get_object_or_404(Student, id=student_id, school=school)

    # ================= TERM FILTER (NEW) =================
    term_filter = request.GET.get("term")

    # ================= BASE QUERY =================
    payments = Fee.objects.filter(student=student).order_by("date_paid")
    invoices = Invoice.objects.filter(student=student).order_by("created_at")

    # ================= APPLY TERM FILTER =================
    if term_filter:
        payments = payments.filter(term=term_filter)
        invoices = invoices.filter(term=term_filter)

    # ================= TOTAL CREDIT (PAID) =================
    total_paid = payments.aggregate(total=Sum("amount"))["total"] or 0

    # ================= TOTAL DEBIT (BILLED) =================
    total_billed = sum(
        (i.tuition or 0) + (i.transport or 0) + (i.other_fees or 0)
        for i in invoices
    )

    # A transfer credit can be more than the bills here. Clamp outstanding
    # at zero so a covered term shows as cleared, not as a negative debt.
    balance = max(float(total_billed) - float(total_paid), 0.0)

    # ================= STATUS =================
    if balance <= 0:
        status = "Cleared"
    elif total_paid > 0:
        status = "Partial"
    else:
        status = "Pending"

    # ================= STATEMENT BUILD =================
    statement = []
    running_balance = 0.0

    # ================= INVOICES (DEBIT) =================
    for i in invoices:

        debit = float(i.tuition or 0) + float(i.transport or 0) + float(i.other_fees or 0)

        running_balance += debit

        statement.append({
            "date": i.created_at,
            "type": "Invoice",
            "description": f"Invoice #{i.invoice_number}",
            "term": getattr(i, "term", "-"),
            "debit": debit,
            "credit": 0.0,
            "balance": max(running_balance, 0.0),
        })

    # ================= PAYMENTS (CREDIT) =================
    for p in payments:

        credit = float(p.amount)

        running_balance -= credit

        if p.transfer_in_id:
            description = (
                f"{p.term} fees paid at "
                f"{p.transfer_in.from_school.name} before transfer")
        else:
            description = f"Payment via {p.payment_method}"

        statement.append({
            "date": p.date_paid,
            "type": "Payment",
            "description": description,
            "term": getattr(p, "term", "-"),
            "debit": 0.0,
            "credit": credit,
            "balance": max(running_balance, 0.0),
        })

    # ================= SORT =================
    statement = sorted(statement, key=lambda x: x["date"])

    # ================= TERM OPTIONS (FOR UI FILTER) =================
    available_terms = ["Term 1", "Term 2", "Term 3"]

    return render(request, "results/student_statement.html", {
        "student": student,
        "statement": statement,
        "total_paid": total_paid,
        "total_billed": total_billed,
        "balance": balance,
        "status": status,
        "selected_term": term_filter,
        "available_terms": available_terms,
    })


from django.db.models import Sum
from datetime import timedelta
from django.utils.timezone import now
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from reportlab.pdfgen import canvas


@login_required
def daily_collections(request):

    if not has_access(request.user, "daily", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school

    today = now().date()
    yesterday = today - timedelta(days=1)

    # ================= TODAY =================
    collections = Fee.objects.cash().filter(
        student__school=school,
        date_paid__date=today
    ).select_related("student")

    total_today = collections.aggregate(total=Sum("amount"))["total"] or 0

    # ================= YESTERDAY =================
    total_yesterday = Fee.objects.cash().filter(
        student__school=school,
        date_paid__date=yesterday
    ).aggregate(total=Sum("amount"))["total"] or 0

    # ================= BREAKDOWN =================
    cash_total = collections.filter(payment_method__iexact="cash").aggregate(total=Sum("amount"))["total"] or 0
    mpesa_total = collections.filter(payment_method__iexact="mpesa").aggregate(total=Sum("amount"))["total"] or 0
    bank_total = collections.filter(payment_method__iexact="bank").aggregate(total=Sum("amount"))["total"] or 0

    # ================= WEEKLY DATA =================
    week_data = []

    for i in range(6, -1, -1):
        day = today - timedelta(days=i)

        total = Fee.objects.cash().filter(
            student__school=school,
            date_paid__date=day
        ).aggregate(total=Sum("amount"))["total"] or 0

        week_data.append({
            "date": day.strftime("%a"),
            "total": float(total)
        })

    # ================= REPORTLAB PDF EXPORT =================
    if request.GET.get("export") == "pdf":

        response = HttpResponse(content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="daily_collections.pdf"'

        p = canvas.Canvas(response)

        # HEADER
        p.setFont("Helvetica-Bold", 16)
        p.drawString(180, 800, "DAILY COLLECTION REPORT")

        p.setFont("Helvetica", 11)
        p.drawString(250, 780, f"Date: {today}")

        # SUMMARY
        y = 740
        p.setFont("Helvetica-Bold", 12)
        p.drawString(50, y, "SUMMARY")
        y -= 20

        p.setFont("Helvetica", 10)
        p.drawString(50, y, f"Today: KES {total_today}")
        y -= 15

        p.drawString(50, y, f"Yesterday: KES {total_yesterday}")
        y -= 15

        p.drawString(50, y, f"Cash: KES {cash_total}")
        y -= 15

        p.drawString(50, y, f"M-Pesa: KES {mpesa_total}")
        y -= 15

        p.drawString(50, y, f"Bank: KES {bank_total}")
        y -= 25

        # TABLE HEADER
        p.setFont("Helvetica-Bold", 11)
        p.drawString(50, y, "TRANSACTIONS")
        y -= 20

        p.setFont("Helvetica-Bold", 9)
        p.drawString(50, y, "Student")
        p.drawString(220, y, "Amount")
        p.drawString(320, y, "Method")
        y -= 12

        p.line(50, y, 500, y)
        y -= 15

        # TABLE ROWS
        p.setFont("Helvetica", 9)

        for c in collections:

            if y < 60:
                p.showPage()
                y = 800
                p.setFont("Helvetica", 9)

            p.drawString(50, y, str(c.student.name)[:25])
            p.drawString(220, y, f"KES {c.amount}")
            p.drawString(320, y, str(c.payment_method))

            y -= 15

        # FOOTER
        y -= 10
        p.setFont("Helvetica-Bold", 10)
        p.drawString(50, y, f"TOTAL: KES {total_today}")

        p.showPage()
        p.save()

        return response

    # ================= HTML PAGE =================
    return render(request, "results/daily_collections.html", {
        "collections": collections,
        "today": today,
        "total_today": total_today,
        "total_yesterday": total_yesterday,
        "cash_total": cash_total,
        "mpesa_total": mpesa_total,
        "bank_total": bank_total,
        "week_data": week_data,
    })



from django.db.models import Sum, Count
from datetime import timedelta
from django.utils.timezone import now
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse

@login_required
def payment_methods(request):

    if not has_access(request.user, "payments", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school
    today = now().date()

    # ================= TOTALS BY METHOD =================
    methods = Fee.objects.cash().filter(
        student__school=school
    ).values("payment_method").annotate(
        total_amount=Sum("amount"),
        total_transactions=Count("id")
    )

    # ================= TODAY BREAKDOWN =================
    today_methods = Fee.objects.cash().filter(
        student__school=school,
        date_paid__date=today
    ).values("payment_method").annotate(
        total=Sum("amount")
    )

    # ================= CLEAN NORMALIZER =================
    def normalize(method):
        if not method:
            return ""
        return method.strip().lower()

    # ================= WEEKLY TREND (FIXED) =================
    week_data = []

    for i in range(6, -1, -1):
        day = today - timedelta(days=i)

        day_data = Fee.objects.cash().filter(
            student__school=school,
            date_paid__date=day
        ).values("payment_method").annotate(
            total=Sum("amount")
        )

        cash = 0
        mpesa = 0
        bank = 0

        for x in day_data:
            method = normalize(x["payment_method"])
            amount = x["total"] or 0

            if method == "cash":
                cash += amount
            elif method in ["mpesa", "m-pesa"]:
                mpesa += amount
            elif method == "bank":
                bank += amount

        week_data.append({
            "date": day.strftime("%a"),
            "cash": float(cash),
            "mpesa": float(mpesa),
            "bank": float(bank),
        })

    # ================= INSIGHTS =================
    cash_total = sum(
        m["total_amount"] or 0 for m in methods
        if normalize(m["payment_method"]) == "cash"
    )

    mpesa_total = sum(
        m["total_amount"] or 0 for m in methods
        if normalize(m["payment_method"]) in ["mpesa", "m-pesa"]
    )

    bank_total = sum(
        m["total_amount"] or 0 for m in methods
        if normalize(m["payment_method"]) == "bank"
    )

    total_all = cash_total + mpesa_total + bank_total

    # ================= RESPONSE =================
    return render(request, "results/payment_methods.html", {
        "methods": methods,
        "today_methods": today_methods,
        "week_data": week_data,

        "cash_total": cash_total,
        "mpesa_total": mpesa_total,
        "bank_total": bank_total,
        "total_all": total_all,
    })




from django.db.models import Sum
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, HttpResponse
from collections import defaultdict

from .models import Student, Fee
from .utils.permissions import has_access


@login_required
def income_analytics(request):

    if not has_access(request.user, "income", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school
    EXPECTED_FEE = 50000

    # ---------------- TOTAL INCOME ----------------
    total_income = Fee.objects.cash().filter(
        student__school=school
    ).aggregate(total=Sum("amount"))["total"] or 0

    # ---------------- MONTHLY INCOME ----------------
    fees_qs = Fee.objects.cash().filter(
        student__school=school,
        date_paid__isnull=False
    )

    monthly_map = defaultdict(float)

    for f in fees_qs:
        if f.date_paid:
            key = f.date_paid.strftime("%Y-%m")
            monthly_map[key] += float(f.amount or 0)

    months = list(monthly_map.keys())
    totals = list(monthly_map.values())

    # ---------------- PAYMENT METHOD ----------------
    method_data = (
        Fee.objects.cash().filter(student__school=school)
        .values("payment_method")
        .annotate(total=Sum("amount"))
    )

    methods = [x["payment_method"] or "Unknown" for x in method_data]
    method_totals = [float(x["total"] or 0) for x in method_data]

    # ---------------- CLASS PERFORMANCE ----------------
    class_data = (
        Fee.objects.cash().filter(student__school=school)
        .values("student__student_class__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")
    )

    class_labels = [
        x["student__student_class__name"] or "Unknown"
        for x in class_data
    ]

    class_totals = [
        float(x["total"] or 0)
        for x in class_data
    ]

    # ---------------- FORECAST ----------------
    forecast = sum(totals[-3:]) / 3 if len(totals) >= 3 else total_income

    # ---------------- DEFAULTERS (FIXED) ----------------
    students = Student.objects.filter(school=school)

    defaulters = []

    for s in students:
        paid = Fee.objects.filter(student=s).aggregate(
            total=Sum("amount")
        )["total"] or 0

        if float(paid) < EXPECTED_FEE:
            defaulters.append(s)

    # ---------------- RENDER ----------------
    return render(request, "results/income_analytics.html", {
        "total_income": total_income,

        "months": months,
        "totals": totals,

        "methods": methods,
        "method_totals": method_totals,

        "class_labels": class_labels,
        "class_totals": class_totals,

        "forecast": forecast,

        "defaulters": defaulters,
    })



from django.http import HttpResponse
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.utils import timezone

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import (
    SimpleDocTemplate,
    Table,
    TableStyle,
    Paragraph,
    Spacer
)
from reportlab.lib.styles import getSampleStyleSheet

from .models import Fee, Invoice, Student
from .utils.permissions import has_access


@login_required
def ledger_view(request):

    if not has_access(request.user, "ledger", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school

    student_id = request.GET.get("student")
    term_filter = request.GET.get("term")
    export = request.GET.get("export")

    ledger = []

    # =========================================================
    # PAYMENTS
    # =========================================================
    payments = Fee.objects.cash().filter(student__school=school).select_related("student")

    if student_id and student_id != "None":
        payments = payments.filter(student_id=student_id)

    if term_filter:
        payments = payments.filter(term=term_filter)

    for p in payments:
        ledger.append({
            "date": p.date_paid,
            "student": p.student.name,
            "gender": getattr(p.student, "gender", "-"),
            "term": getattr(p, "term", "-"),
            "type": "PAYMENT",
            "amount": float(p.amount),
            "method": p.payment_method,
            "description": f"Fee Payment via {p.payment_method}",
        })

    # =========================================================
    # INVOICES
    # =========================================================
    invoices = Invoice.objects.filter(student__school=school).select_related("student")

    if student_id and student_id != "None":
        invoices = invoices.filter(student_id=student_id)

    if term_filter:
        invoices = invoices.filter(term=term_filter)

    for i in invoices:

        total_amount = float(
            (i.tuition or 0) +
            (i.transport or 0) +
            (i.other_fees or 0)
        )

        ledger.append({
            "date": i.created_at,
            "student": i.student.name,
            "gender": getattr(i.student, "gender", "-"),
            "term": getattr(i, "term", "-"),
            "type": "INVOICE",
            "amount": total_amount,
            "method": "-",
            "description": f"Invoice #{i.invoice_number}",
        })

    # =========================================================
    # SORT
    # =========================================================
    ledger = sorted(
        ledger,
        key=lambda x: x["date"] or timezone.now(),
        reverse=True
    )

    # =========================================================
    # PDF EXPORT (FIXED LAYOUT)
    # =========================================================
    if export == "pdf":

        response = HttpResponse(content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="ledger_report.pdf"'

        doc = SimpleDocTemplate(
            response,
            pagesize=landscape(A4),  # 🔥 FIX: LANDSCAPE (important)
            rightMargin=20,
            leftMargin=20,
            topMargin=20,
            bottomMargin=20
        )

        styles = getSampleStyleSheet()
        elements = []

        elements.extend(_client_pdf_header(
            school, "Finance Ledger Report", "Payments and invoices"))

        data = [[
            "Date", "Student", "Gender", "Term",
            "Type", "Description", "Method", "Amount"
        ]]

        for l in ledger:
            data.append([
                l["date"].strftime("%Y-%m-%d") if l["date"] else "",
                l["student"],
                l["gender"],
                l["term"],
                l["type"],
                l["description"],
                l["method"],
                f"KES {l['amount']}"
            ])

        # 🔥 FIXED COLUMN WIDTHS (fit landscape A4 properly)
        table = Table(data, colWidths=[
            60,   # Date
            90,   # Student
            50,   # Gender
            50,   # Term
            60,   # Type
            180,  # Description (biggest)
            60,   # Method
            70    # Amount
        ])

        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.darkblue),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),  # 🔥 smaller font = better fit
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("PADDING", (0, 0), (-1, -1), 4),
            ("BACKGROUND", (0, 1), (-1, -1), colors.whitesmoke),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))

        elements.append(table)
        doc.build(elements)

        return response

    # =========================================================
    # RENDER HTML
    # =========================================================
    students = Student.objects.filter(school=school).order_by("name")
    ledger_page = Paginator(ledger, 20).get_page(request.GET.get("page"))

    return render(request, "results/ledger.html", {
        "ledger": ledger_page,
        "page_obj": ledger_page,
        "ledger_total": len(ledger),
        "students": students,
        "selected_student": student_id if student_id != "None" else "",
        "selected_term": term_filter,
    })

    # =========================================================
    # STUDENTS
    # =========================================================
    students = Student.objects.filter(school=school).order_by("name")
    ledger_page = Paginator(ledger, 20).get_page(request.GET.get("page"))

    return render(request, "results/ledger.html", {
        "ledger": ledger_page,
        "page_obj": ledger_page,
        "ledger_total": len(ledger),
        "students": students,
        "selected_student": student_id if student_id != "None" else "",
        "selected_term": term_filter,
    })


from .models import Invoice, Student, Ledger
from decimal import Decimal
from django.shortcuts import render, redirect
from django.contrib import messages
from datetime import date
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.contrib.auth.decorators import login_required


@desk_required("finance")
def generate_invoice(request):

    school = request.user.school

    # ================= TERM FILTER (NEW) =================
    term_filter = request.GET.get("term")

    students = Student.objects.filter(school=school)

    invoices = Invoice.objects.filter(school=school)\
        .select_related("student")\
        .prefetch_related("ledger_entries")

    # ================= APPLY TERM FILTER =================
    if term_filter:
        invoices = invoices.filter(term=term_filter)

    # ================= CREATE INVOICE =================
    if request.method == "POST":

        # One student, one class or the whole school. A batch gives every
        # student the same amounts; anyone already invoiced for the term is
        # left alone, so a second click never bills a family twice.
        scope = request.POST.get("scope") or "student"
        if scope not in ("student", "class", "school"):
            scope = "student"

        def _amount(name):
            try:
                return Decimal(str(request.POST.get(name) or 0))
            except (TypeError, ValueError, ArithmeticError):
                return Decimal("0.00")

        tuition = _amount("tuition")
        transport = _amount("transport")
        other_fees = _amount("other_fees")
        total = tuition + transport + other_fees

        # ================= TERM / YEAR / DUE DATE =================
        term = request.POST.get("term", "Term 1")
        academic_year = timezone.now().year
        try:
            due_date = date.fromisoformat(request.POST.get("due_date") or "")
        except (TypeError, ValueError):
            due_date = date.today()

        # ================= WHO GETS THE INVOICE =================
        targets = Student.objects.none()
        scope_label = ""

        if scope == "class":
            class_id = (request.POST.get("student_class") or "").strip()
            student_class = (
                SchoolClass.objects.filter(pk=class_id, school=school).first()
                if class_id.isdigit() else None
            )
            if student_class is None:
                messages.error(request, "Choose a class for this batch.")
                return redirect("generate_invoice")
            targets = Student.objects.filter(school=school, student_class=student_class)
            scope_label = f"class {student_class.name}"
        elif scope == "school":
            targets = Student.objects.filter(school=school)
            scope_label = "the whole school"
        else:
            student = Student.objects.filter(
                pk=request.POST.get("student"), school=school).first()
            if student is None:
                messages.error(request, "Choose a student for this invoice.")
                return redirect("generate_invoice")
            targets = Student.objects.filter(pk=student.pk)
            scope_label = student.name

        if total <= 0:
            messages.error(request, "Enter an amount above zero.")
            return redirect("generate_invoice")

        targets = list(targets.order_by("name"))
        if not targets:
            messages.error(
                request,
                f"There are no students to invoice for {scope_label}.")
            return redirect("generate_invoice")

        created = skipped = covered = 0
        with transaction.atomic():
            for student in targets:
                if Fee.objects.filter(
                    student=student, term=term, transfer_in__isnull=False
                ).exists():
                    covered += 1
                    continue
                if Invoice.objects.filter(
                    student=student, term=term, academic_year=academic_year
                ).exists():
                    skipped += 1
                    continue

                invoice = Invoice.objects.create(
                    student=student,
                    school=school,
                    term=term,
                    academic_year=academic_year,
                    invoice_number=generate_invoice_number(),
                    tuition=tuition,
                    transport=transport,
                    other_fees=other_fees,
                    grand_total=total,
                    due_date=due_date,
                )

                # ================= LEDGER ENTRY =================
                Ledger.objects.create(
                    school=school,
                    student=student,
                    invoice=invoice,
                    transaction_type="INVOICE",
                    amount=total,
                    description=(
                        f"Invoice {invoice.invoice_number} - {term} "
                        f"({academic_year})"
                    ),
                )
                created += 1

        noun = "student" if created == 1 else "students"
        if created:
            messages.success(
                request,
                f"Invoice{'' if created == 1 else 's'} created for {created} "
                f"{noun} — {scope_label} · {term}.")
        if skipped:
            messages.info(
                request,
                f"{skipped} student{'' if skipped == 1 else 's'} already "
                f"had an invoice for {term} and {'was' if skipped == 1 else 'were'} skipped.")
        if covered:
            messages.info(
                request,
                f"{covered} student{'' if covered == 1 else 's'} already "
                f"had {term} fees paid at another campus and "
                f"{'was' if covered == 1 else 'were'} not billed again.")
        if not created and not skipped and not covered:
            messages.info(request, "No invoice was created.")
        return redirect("generate_invoice")

    # ================= ENRICH INVOICES =================
    enriched = []

    for inv in invoices:

        paid = inv.ledger_entries.filter(
            transaction_type="PAYMENT"
        ).aggregate(
            total=Coalesce(Sum("amount"), Decimal("0.00"))
        )["total"]

        balance = inv.grand_total - paid

        enriched.append({
            "invoice": inv,
            "student_paid": paid,
            "balance": balance
        })

    # ================= SUMMARY =================
    total_billed = invoices.aggregate(
        total=Coalesce(Sum("grand_total"), Decimal("0.00"))
    )["total"]

    total_paid = Ledger.objects.filter(
        school=school,
        transaction_type="PAYMENT"
    )

    # apply term filter to payments too (IMPORTANT)
    if term_filter:
        total_paid = total_paid.filter(invoice__term=term_filter)

    total_paid = total_paid.aggregate(
        total=Coalesce(Sum("amount"), Decimal("0.00"))
    )["total"]

    total_balance = total_billed - total_paid

    # ================= RENDER =================
    return render(request, "results/invoice.html", {
        "all_students": students,
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "invoices": enriched,
        "total_billed": total_billed,
        "total_paid": total_paid,
        "total_balance": total_balance,
        "selected_term": term_filter,
        "available_terms": ["Term 1", "Term 2", "Term 3"],
    })


@desk_required("finance")
def fee_structure_view(request):
    school = request.user.school

    classes = SchoolClass.objects.filter(school=school)
    structures = FeeStructure.objects.filter(
        school=school
    ).prefetch_related("items").order_by("-academic_year")

    # ================= POST =================
    if request.method == "POST":

        class_id = request.POST.get("student_class")
        term = request.POST.get("term") or "Term 1"
        tuition_rate = request.POST.get("tuition_rate", "day")

        if not class_id:
            messages.error(request, "Please select a class for the fee structure.")
            return redirect("fee_structure")

        try:
            academic_year = int(request.POST.get("academic_year") or 0)
        except (TypeError, ValueError):
            academic_year = date.today().year

        effective_from = None
        raw_ef = request.POST.get("effective_from") or ""
        if raw_ef:
            try:
                effective_from = date.fromisoformat(raw_ef)
            except ValueError:
                effective_from = None

        def _dec(val):
            try:
                return Decimal(val or 0)
            except (TypeError, ValueError, ArithmeticError):
                return Decimal("0.00")

        structure, created = FeeStructure.objects.update_or_create(
            school=school,
            student_class_id=class_id,
            term=term,
            academic_year=academic_year,
            defaults={
                "tuition_day_scholar": _dec(
                    request.POST.get("tuition_day_scholar")),
                "tuition_boarding": _dec(
                    request.POST.get("tuition_boarding")),
                "tuition_weekly_boarding": _dec(
                    request.POST.get("tuition_weekly_boarding")),
                "effective_from": effective_from,
                "is_active": True,
            },
        )

        # rebuild items (other fees + other charges)
        structure.items.all().delete()

        def _add_items(name_key, amount_key, remarks_key, category):
            names = request.POST.getlist(name_key)
            amounts = request.POST.getlist(amount_key)
            remarks = request.POST.getlist(remarks_key)
            for name, amount, remark in zip(names, amounts, remarks):
                if name and amount:
                    FeeItem.objects.create(
                        fee_structure=structure,
                        item_name=name,
                        amount=_dec(amount),
                        category=category,
                        remarks=remark or "",
                    )

        _add_items("other_name[]", "other_amount[]", "other_remarks[]",
                   "other_fee")
        _add_items("charge_name[]", "charge_amount[]", "charge_remarks[]",
                   "other_charge")
        # legacy single-list support
        _add_items("item_name[]", "item_amount[]", "item_remarks[]",
                   "other_fee")

        # ================= AUTO-GENERATE INVOICES =================
        other_fees = structure.other_fees_total()
        other_charges = structure.other_charges_total()

        def _student_rate(student):
            """Pick the tuition column from the student's enrolment type."""
            return {
                "Day Scholar": "day",
                "Boarding": "boarding",
                "Weekly Boarding": "weekly",
            }.get(student.student_type, tuition_rate)

        students = Student.objects.filter(
            school=school, student_class_id=class_id)
        created_invoices = 0
        already_invoiced = 0

        for student in students:
            if Invoice.objects.filter(
                student=student, term=term, academic_year=academic_year
            ).exists():
                already_invoiced += 1
                continue

            # balance carried forward from earlier terms / years
            brought_forward = Invoice.objects.filter(student=student).exclude(
                term=term, academic_year=academic_year
            ).aggregate(total=Sum("balance"))["total"] or Decimal("0.00")

            invoice = Invoice.objects.create(
                student=student,
                school=school,
                term=term,
                academic_year=academic_year,
                invoice_number=generate_invoice_number(),
                tuition=structure.tuition_amount(_student_rate(student)),
                transport=Decimal("0.00"),
                other_fees=other_fees + other_charges,
                balance_brought_forward=brought_forward,
                due_date=date.today(),
                fee_structure=structure,
            )

            Ledger.objects.create(
                school=school,
                student=student,
                invoice=invoice,
                transaction_type="INVOICE",
                amount=invoice.grand_total,
                description=(
                    f"Invoice {invoice.invoice_number} - {term} ({academic_year})"
                ),
            )
            created_invoices += 1

        action = "updated" if not created else "created"
        msg = (
            f"Fee structure {action} for {structure.student_class.name} · {term} "
            f"{academic_year}. Invoice{'' if created_invoices == 1 else 's'} generated "
            f"for {created_invoices} student{'' if created_invoices == 1 else 's'}."
        )
        if already_invoiced:
            msg += (f" {already_invoiced} student(s) already invoiced for this "
                    f"term — skipped.")
        messages.success(request, msg)

        return redirect("fee_structure")

    return render(
        request,
        "results/fee_structure.html",
        {
            "classes": classes,
            "structures": structures,
        }
    )

from .models import ModulePermission

@login_required
def save_permissions(request):

    if request.method != "POST":
        return HttpResponse("Invalid request", status=400)

    user_id = request.POST.get("user_id")

    if not user_id:
        messages.error(request, "No user selected")
        return redirect("defaulters")

    school = get_school(request.user)
    target_user = (
        get_object_or_404(User, id=user_id, school=school)
        if school else get_object_or_404(User, id=user_id)
    )

    # optional cleanup (prevents duplicates issues)
    ModulePermission.objects.filter(user=target_user).delete()

    for code, label in ModulePermission.MODULES:

        can_view = request.POST.get(f"{code}_view") == "on"
        can_edit = request.POST.get(f"{code}_edit") == "on"

        ModulePermission.objects.create(
            user=target_user,
            module=code,
            can_view=can_view,
            can_edit=can_edit
        )

    messages.success(request, f"Permissions updated for {target_user.username}")

    # Back to the Permissions tab that owns this form — not the retired Fees
    # Dashboard at /defaulters/.
    return redirect(f"{reverse('accountant_dashboard')}?tab=permissions")



@desk_required("finance")
def fee_structure_pdf(request):

    school = getattr(request.user, "school", None)

    structures = FeeStructure.objects.filter(
        school=school
    ).prefetch_related("items") if school else FeeStructure.objects.none()

    template = get_template("pdf/fee_structure_pdf.html")

    html = template.render({
        "structures": structures,
        "request": request,
    })

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="fee_structures.pdf"'

    pisa_status = pisa.CreatePDF(
        html,
        dest=response,
        encoding="UTF-8"
    )

    if pisa_status.err:
        return HttpResponse("Error generating PDF", status=500)

    return response


@login_required
@require_perm("can_manage_approvals")
def approval_dashboard(request):

    school = get_school(request.user)

    approvals_qs = ResultApproval.objects.filter(
        result__school=school
    ).select_related(
        "result",
        "result__student",
        "result__student__student_class",
        "result__student__student_class__stream",
        "result__subject",
        "result__exam",
        "result__exam__term",
        "submitted_by",
        "approved_by",
        "checked_by",
    )

    # ── Filters ──────────────────────────────────────────────────────────
    class_id   = request.GET.get("class_id",   "").strip()
    stream_id  = request.GET.get("stream_id",  "").strip()
    exam_id    = request.GET.get("exam_id",    "").strip()
    status     = request.GET.get("status",     "").strip()
    subject_id = request.GET.get("subject_id", "").strip()

    if class_id:
        approvals_qs = approvals_qs.filter(result__student__student_class_id=class_id)
    if stream_id:
        approvals_qs = approvals_qs.filter(result__student__student_class__stream_id=stream_id)
    if exam_id:
        approvals_qs = approvals_qs.filter(result__exam_id=exam_id)
    if status and status != "all":
        approvals_qs = approvals_qs.filter(status=status)
    if subject_id:
        approvals_qs = approvals_qs.filter(result__subject_id=subject_id)

    approvals_qs = approvals_qs.order_by("-created_at")
    total_count  = approvals_qs.count()

    # ── Pagination (20 per page) ──────────────────────────────────────────
    paginator = Paginator(approvals_qs, 20)
    page_obj  = paginator.get_page(request.GET.get("page", 1))

    _qp = request.GET.copy()
    _qp.pop("page", None)
    filter_qs = _qp.urlencode()

    # ── Class submission summary ──────────────────────────────────────────
    class_summary = (
        SchoolClass.objects.filter(school=school)
        .select_related("stream")
        .annotate(
            total_students=Count("student", distinct=True),
            submitted_results=Count(
                "student__result",
                filter=Q(
                    student__result__is_submitted=True,
                    student__result__school=school,
                ),
                distinct=True,
            ),
            approved_results=Count(
                "student__result",
                filter=Q(student__result__approvals__status="approved"),
                distinct=True,
            ),
            pending_results=Count(
                "student__result",
                filter=Q(student__result__approvals__status="pending"),
                distinct=True,
            ),
            rejected_results=Count(
                "student__result",
                filter=Q(student__result__approvals__status="rejected"),
                distinct=True,
            ),
        )
        .order_by("name")
    )
    for c in class_summary:
        c.not_submitted = max((c.total_students or 0) - (c.submitted_results or 0), 0)

    # ── Subject submission summary ────────────────────────────────────────
    subject_summary = (
        Subject.objects.filter(school=school)
        .annotate(
            total_submitted=Count(
                "result",
                filter=Q(result__is_submitted=True, result__school=school),
                distinct=True,
            ),
            total_approved=Count(
                "result",
                filter=Q(result__approvals__status="approved"),
                distinct=True,
            ),
            total_pending=Count(
                "result",
                filter=Q(result__approvals__status="pending"),
                distinct=True,
            ),
            total_rejected=Count(
                "result",
                filter=Q(result__approvals__status="rejected"),
                distinct=True,
            ),
        )
        .order_by("name")
    )

    classes  = SchoolClass.objects.filter(school=school).select_related("stream").order_by("name")
    streams  = Stream.objects.filter(school=school).order_by("name")
    exams    = Exam.objects.filter(school=school).select_related("term").order_by("-year", "name")
    subjects = Subject.objects.filter(school=school).order_by("name")

    # Teacher-portal mark submissions live in MarkEntryBatch, not in
    # ResultApproval — without this list a teacher's "submitted for approval"
    # never reaches the page the school admin actually opens.
    from .models import MarkEntryBatch

    from .models import Teacher

    mark_batches = list(
        MarkEntryBatch.objects.filter(school=school)
        .exclude(status="draft")
        .select_related("teacher", "school_class", "school_class__stream",
                        "exam", "exam__term", "subject")
        .order_by("-submitted_at", "-created_at")[:60]
    )
    # Teacher login accounts often carry no first/last name — show the staff
    # record's full name so the admin recognises who submitted.
    teacher_names = {
        t.user_id: t.full_name
        for t in Teacher.objects.filter(
            school=school, user_id__in={b.teacher_id for b in mark_batches})
    }
    for batch in mark_batches:
        batch.teacher_display = (
            batch.teacher.get_full_name()
            or teacher_names.get(batch.teacher_id)
            or batch.teacher.username
        )
    pending_batches = [b for b in mark_batches if b.status == "submitted"]

    # The admin cannot approve what they cannot see, so each pending
    # submission carries the students it is for (name, admission number,
    # class, stream, marks). Only pending batches are expanded — approved
    # history stays in the compact table.
    for batch in pending_batches:
        batch.entry_list = list(
            batch.entries.select_related(
                "student",
                "student__student_class",
                "student__student_class__stream",
            ).order_by("student__name")
        )

    return render(request, "results/approval_dashboard.html", {
        "mark_batches": mark_batches,
        "pending_batches": pending_batches,
        "pending_batch_count": len(pending_batches),
        "page_obj":        page_obj,
        "approvals":       page_obj,
        "total_count":     total_count,
        "filter_qs":       filter_qs,
        "class_summary":   class_summary,
        "subject_summary": subject_summary,
        "classes":         classes,
        "streams":         streams,
        "exams":           exams,
        "subjects":        subjects,
        "selected_class":   class_id,
        "selected_stream":  stream_id,
        "selected_exam":    exam_id,
        "selected_status":  status or "all",
        "selected_subject": subject_id,
    })


@login_required
def approve_result(request, pk):
    if request.method != "POST":
        return redirect("approval_dashboard")
    approval = get_object_or_404(ResultApproval, id=pk, result__school=get_school(request.user))
    approval.status      = "approved"
    approval.approved_by = request.user
    approval.approved_at = timezone.now()
    approval.save()
    messages.success(request, f"Result for {approval.result.student.name} approved.")
    return redirect(f"/results/approvals/?{request.POST.get('filter_qs', '')}")


@login_required
def reject_result(request, pk):
    if request.method != "POST":
        return redirect("approval_dashboard")
    approval = get_object_or_404(ResultApproval, id=pk, result__school=get_school(request.user))
    remarks = request.POST.get("remarks", "").strip()
    if not remarks:
        messages.error(request, "A reason is required to reject a result.")
        return redirect(f"/results/approvals/?{request.POST.get('filter_qs', '')}")
    approval.status      = "rejected"
    approval.approved_by = request.user
    approval.approved_at = timezone.now()
    approval.remarks     = remarks
    approval.save()
    messages.warning(request, f"Result for {approval.result.student.name} rejected.")
    return redirect(f"/results/approvals/?{request.POST.get('filter_qs', '')}")


@login_required
def approve_all_class(request, class_id):
    if request.method != "POST":
        return redirect("approval_dashboard")
    school = get_school(request.user)
    now    = timezone.now()
    ResultApproval.objects.filter(
        result__student__student_class_id=class_id,
        result__school=school,
        status__in=["pending", "checked"],
    ).update(
        status="approved",
        approved_by=request.user,
        approved_at=now,
    )
    messages.success(request, "All pending results for the class have been approved.")
    return redirect("approval_dashboard")


@login_required
@require_perm("can_manage_approvals")
def edit_approval(request, pk):
    """School admin edits one exam-result entry listed on the approval table."""
    approval = get_object_or_404(
        ResultApproval, id=pk, result__school=get_school(request.user)
    )
    if request.method != "POST":
        return redirect("approval_dashboard")

    back = f"/results/approvals/?{request.POST.get('filter_qs', '').strip()}"

    marks_raw = str(request.POST.get("marks", "")).strip()
    try:
        marks = float(marks_raw)
    except (TypeError, ValueError):
        marks = None
    if marks is None or not (0 <= marks <= 100):
        messages.error(request, "Marks must be a number between 0 and 100.")
        return redirect(back)

    exam_date_raw = str(request.POST.get("exam_date", "")).strip()
    exam_date = None
    if exam_date_raw:
        try:
            exam_date = date.fromisoformat(exam_date_raw)
        except ValueError:
            messages.error(request, "Exam date must be a valid date.")
            return redirect(back)

    approval.result.marks = marks
    approval.result.exam_date = exam_date
    approval.result.save()
    approval.remarks = request.POST.get("remarks", "").strip() or None
    approval.save()

    messages.success(
        request,
        f"Updated {approval.result.student.name} — {approval.result.subject.name}.",
    )
    return redirect(back)


@login_required
@require_perm("can_manage_approvals")
def delete_approval(request, pk):
    """Delete one exam-result entry (its approval row + the result behind it)."""
    if request.method != "POST":
        return redirect("approval_dashboard")
    approval = get_object_or_404(
        ResultApproval, id=pk, result__school=get_school(request.user)
    )
    back = f"/results/approvals/?{request.POST.get('filter_qs', '').strip()}"
    label = f"{approval.result.student.name} — {approval.result.subject.name}"
    # Deleting the Result cascades to this approval row too, so class/subject
    # summary counts (submitted vs approved+pending+rejected) stay consistent.
    approval.result.delete()
    messages.success(request, f"Deleted {label} from the approval list.")
    return redirect(back)


def no_school(request):
    return render(request, "results/no_school.html")



@login_required
@require_perm("can_manage_subjects")
def subject_list(request):

    school = request.user.school

    subjects = Subject.objects.filter(school=school)

    return render(request, "results/subject_list.html", {
        "subjects": subjects
    })


@login_required
def add_subject(request):

    school = request.user.school

    if request.method == "POST":

        name = (request.POST.get("name") or "").strip()
        code = (request.POST.get("code") or "").strip()

        if not name:
            if _wants_json(request):
                return JsonResponse({"ok": False, "errors": {"name": ["Subject name is required."]}}, status=400)
            messages.error(request, "Subject name is required.")
            return redirect("subject_list")

        subject = Subject.objects.create(
            name=name,
            code=code or None,
            school=school
        )

        if _wants_json(request):
            return JsonResponse({"ok": True, "id": subject.id, "name": subject.name, "code": subject.code or ""})
        return redirect("subject_list")

    return render(request, "results/add_subject.html")

@login_required
def add_class(request):

    teacher = Teacher.objects.filter(email=request.user.email).first()
    school = teacher.school if teacher else request.user.school

    form = SchoolClassForm(request.POST or None, school=school)

    if request.method == "POST":

        if form.is_valid():
            obj = form.save(commit=False)

            obj.school = school

            # 🔥 FORCE CLEAN VALUES (IMPORTANT FIX)
            obj.stream = form.cleaned_data.get("stream")
            obj.teacher = form.cleaned_data.get("teacher")

            obj.save()

            if _wants_json(request):
                return JsonResponse({"ok": True, "id": obj.id, "name": obj.name})
            return redirect("class_list")

        else:
            print("CLASS FORM ERRORS:", form.errors)
            if _wants_json(request):
                return JsonResponse({"ok": False, "errors": form.errors}, status=400)

    return render(request, "results/add_class.html", {
        "form": form
    })

@login_required
def class_list(request):

    teacher = Teacher.objects.filter(email=request.user.email).first()

    if teacher:
        school = teacher.school
    else:
        school = request.user.school

    classes = SchoolClass.objects.filter(school=school)

    return render(request, "results/class_list.html", {
        "classes": classes
    })

@login_required
def edit_class(request, pk):

    school = None

    if is_school_admin(request.user):
        school = get_school(request.user)

    elif request.user.role == "teacher":
        teacher = Teacher.objects.filter(email=request.user.email).first()
        if teacher:
            school = teacher.school

    class_obj = SchoolClass.objects.filter(id=pk, school=school).first()

    if not class_obj:
        return redirect("class_dashboard")

    form = SchoolClassForm(
        request.POST or None,
        instance=class_obj,
        school=school
    )

    if request.method == "POST":
        if form.is_valid():
            form.save()
            if _wants_json(request):
                return JsonResponse({
                    "ok": True, "id": class_obj.id, "name": class_obj.name,
                    "stream": class_obj.stream.name if class_obj.stream else "",
                    "teacher": class_obj.teacher.full_name if class_obj.teacher else "",
                })
            return redirect("class_dashboard")
        if _wants_json(request):
            return JsonResponse({"ok": False, "errors": form.errors}, status=400)

    if _wants_json(request) and request.method == "GET":
        return JsonResponse({
            "ok": True, "id": class_obj.id, "name": class_obj.name,
            "stream_id": class_obj.stream_id, "teacher_id": class_obj.teacher_id,
        })

    return render(request, "results/edit_class.html", {
        "form": form,
        "class_obj": class_obj
    })
@login_required
@require_perm("can_manage_classes")
def class_dashboard(request):

    # ==========================================
    # SAFE SCHOOL FETCH
    # ==========================================
    school = None

    if hasattr(request.user, "school") and request.user.school:
        school = request.user.school

    elif hasattr(request.user, "schooladmin"):
        school = request.user.schooladmin.school

    # ==========================================
    # DATA
    # ==========================================
    classes = SchoolClass.objects.filter(school=school)
    teachers = Teacher.objects.filter(school=school)
    streams = Stream.objects.filter(school=school)   # ✅ ADD THIS

    # ==========================================
    # ADD CLASS
    # ==========================================
    if request.method == "POST":

        name = request.POST.get("name")
        teacher_id = request.POST.get("teacher")
        stream_id = request.POST.get("stream")   # ✅ ADD THIS

        teacher = Teacher.objects.filter(
            id=teacher_id,
            school=school
        ).first()

        SchoolClass.objects.create(
            name=name,
            school=school,
            teacher=teacher,
            stream_id=stream_id if stream_id else None   # ✅ SAVE STREAM
        )

        return redirect("class_dashboard")

    return render(request, "results/class_dashboard.html", {
        "classes": classes,
        "teachers": teachers,
        "streams": streams   # ✅ CRITICAL FIX
    })


from .models import Stream
from .forms import StreamForm

@login_required
def add_stream(request):
    form = StreamForm(request.POST or None)

    if request.method == "POST":
        if form.is_valid():
            stream = form.save(commit=False)

            # assign school automatically
            if hasattr(request.user, "school"):
                stream.school = request.user.school
            elif hasattr(request.user, "schooladmin"):
                stream.school = request.user.schooladmin.school

            stream.save()
            messages.success(request, "Stream added successfully ✔")
            if _wants_json(request):
                return JsonResponse({"ok": True, "id": stream.id, "name": stream.name})
            return redirect("stream_list")
        if _wants_json(request):
            return JsonResponse({"ok": False, "errors": form.errors}, status=400)

    return render(request, "results/add_stream.html", {"form": form})

@login_required
@require_perm("can_manage_streams")
def stream_list(request):
    if hasattr(request.user, "schooladmin"):
        school = request.user.schooladmin.school
    else:
        school = request.user.school

    streams = Stream.objects.filter(school=school)

    return render(request, "results/stream_list.html", {"streams": streams})


from django.db.models import Sum
from django.db.models.functions import Coalesce
from decimal import Decimal

from reportlab.platypus import (
    SimpleDocTemplate,
    Table,
    TableStyle,
    Paragraph,
    Spacer
)

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import letter

from django.http import HttpResponse
from django.contrib.auth.decorators import login_required

@login_required
def download_students_pdf(request):
    from .audit import log_event, EVENT_TYPE_DOWNLOAD
    log_event(request.user, getattr(request.user, "school", None),
              "Downloaded students list (PDF)",
              action_type=EVENT_TYPE_DOWNLOAD, module="admissions",
              model_name="Student", request=request)

    # ======================================
    # SAFE SCHOOL FETCH
    # ======================================
    school = None

    if hasattr(request.user, "schooladmin"):
        school = request.user.schooladmin.school
    elif hasattr(request.user, "school"):
        school = request.user.school
    elif hasattr(request.user, "teacher"):
        teacher = Teacher.objects.filter(user=request.user).first()
        if teacher:
            school = teacher.school

    if not school:
        return HttpResponse("No school assigned", status=403)

    # ======================================
    # STUDENTS
    # ======================================
    students = Student.objects.filter(
        school=school
    ).select_related("student_class", "student_class__stream")

    # ======================================
    # PDF RESPONSE
    # ======================================
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="students_list.pdf"'

    doc = SimpleDocTemplate(response, pagesize=letter)
    styles = getSampleStyleSheet()

    elements = []

    # TITLE
    title = Paragraph("Students List Report", styles["Title"])
    elements.append(title)
    elements.append(Spacer(1, 12))

    # ======================================
    # TABLE HEADER (GENDER ADDED)
    # ======================================
    data = [[
        "#",
        "Name",
        "Gender",   # ✅ ADDED
        "Class",
        "Stream",
        "DOB",
        "Fee Due",
        "Fee Paid",
        "Balance",
        "Parent Name",
        "Phone",
        "Prefect"
    ]]

    # ======================================
    # TABLE DATA
    # ======================================
    for index, s in enumerate(students, start=1):

        class_name = s.student_class.name if s.student_class else "-"
        stream_name = (
            s.student_class.stream.name
            if s.student_class and s.student_class.stream
            else "-"
        )

        # FEES
        fee_due = s.invoices.aggregate(
            total=Coalesce(Sum("grand_total"), Decimal("0.00"))
        )["total"]

        fee_paid = s.payments.aggregate(
            total=Coalesce(Sum("amount"), Decimal("0.00"))
        )["total"]

        balance = fee_due - fee_paid

        # ======================================
        # GENDER FORMAT (CLEAN OUTPUT)
        # ======================================
        gender_display = (
            "Male" if s.gender == "Male"
            else "Female" if s.gender == "Female"
            else "-"
        )

        data.append([
            index,
            s.name,
            gender_display,   # ✅ ADDED
            class_name,
            stream_name,
            s.date_of_birth.strftime("%Y-%m-%d") if s.date_of_birth else "-",
            float(fee_due),
            float(fee_paid),
            float(balance),
            s.parent_name or "-",
            s.parent_phone or "-",
            "Yes" if s.prefect_of_class else "No"
        ])

    # ======================================
    # TABLE STYLE
    # ======================================
    table = Table(data)

    table.setStyle(TableStyle([

        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#185a9d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),

        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),

        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),

        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.whitesmoke, colors.lightgrey]),
    ]))

    elements.append(table)

    doc.build(elements)

    return response


@login_required
def delete_subject(request, id):

    subject = get_object_or_404(Subject, id=id, school=request.user.school)

    if request.method == "POST":
        subject.delete()
        return JsonResponse({"success": True})

    return JsonResponse({"error": "Invalid request"}, status=400)

@login_required
def delete_stream(request, id):
    school = (
        request.user.schooladmin.school
        if hasattr(request.user, "schooladmin")
        else request.user.school
    )
    stream = get_object_or_404(Stream, id=id, school=school)

    if request.method == "POST":
        stream.delete()
        return JsonResponse({"success": True})



from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.views.decorators.http import require_POST
from .forms import TimetableForm
from .utils import get_school


TIMETABLE_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]

# Breaks are school-wide, so they repeat on every weekday rather than being
# stored against one day's time slot. Each school can edit the times (and
# switch the optional remedial break off) from the timetable dashboard.
TIMETABLE_BREAK_DEFS = (
    {"kind": "tea", "label": "TEA BREAK", "ratio": 0.2,
     "duration": 20, "fallback": dt.time(10, 0)},
    {"kind": "large", "label": "LARGE BREAK", "ratio": 0.5,
     "duration": 40, "fallback": dt.time(12, 30)},
    {"kind": "games", "label": "GAMES BREAK", "ratio": 0.8,
     "duration": 30, "fallback": dt.time(15, 0)},
    {"kind": "remedial", "label": "REMEDIAL", "ratio": 1.0,
     "duration": 45, "fallback": dt.time(16, 0)},
)


def _break_end(start, duration):
    minutes = start.hour * 60 + start.minute + duration
    return dt.time((minutes // 60) % 24, minutes % 60)


def _parse_break_time(value):
    for pattern in ("%H:%M", "%H:%M:%S"):
        try:
            return dt.datetime.strptime((value or "").strip(), pattern).time()
        except ValueError:
            continue
    return None


def _timetable_break_schedule(school, timeslots):
    """The break times this school has saved, plus suggested ones for the editor.

    Only saved rows count as the school's schedule: a campus that has not set
    its breaks yet gets no break columns and no legend, because a derived
    schedule is not one the school chose. The editor still receives sensible
    times and its optional breaks switched on, so the first save is one click
    after reviewing them.
    """
    saved = {
        row.kind: row
        for row in TimetableBreak.objects.filter(school=school)
    }
    slots = list(timeslots)
    schedule = []

    for definition in TIMETABLE_BREAK_DEFS:
        row = saved.get(definition["kind"])
        is_saved = row is not None
        if row is not None:
            start, end = row.start_time, row.end_time
            active = row.is_active
        else:
            if slots:
                position = max(
                    1, min(len(slots),
                           int(len(slots) * definition["ratio"] + 0.5)),
                )
                start = slots[position - 1].end_time
            else:
                start = definition["fallback"]
            end = _break_end(start, definition["duration"])
            active = True

        schedule.append({
            "kind": definition["kind"],
            "label": definition["label"],
            "start_time": start,
            "end_time": end,
            "start": start.strftime("%H:%M"),
            "end": end.strftime("%H:%M"),
            "active": active,
            "is_saved": is_saved,
        })

    return schedule


def _timetable_columns(timeslots, break_schedule):
    """Interleave the week's saved, active break columns with the periods."""
    columns = []
    pending = sorted(
        (item for item in break_schedule
         if item["active"] and item["is_saved"]),
        key=lambda item: (item["start_time"], item["kind"]),
    )

    for slot in timeslots:
        while pending and pending[0]["start_time"] <= slot.start_time:
            columns.append({"column": "break", **pending.pop(0)})
        columns.append({"column": "slot", "slot": slot})

    for item in pending:
        columns.append({"column": "break", **item})
    return columns


def _is_school_admin(user):
    return bool(
        getattr(user, "is_superuser", False)
        or getattr(user, "role", "") in ("admin", "ceo", "super_admin")
    )


def _timetable_denied(request):
    messages.error(request, "Only a school admin can change the timetable.")
    return redirect("timetable_grid")


def _time_ranges(slots):
    """Unique (start, end) columns, independent of the slot's day."""
    ranges = {}
    for slot in slots:
        ranges.setdefault((slot.start_time, slot.end_time), slot)
    return sorted(ranges.values(), key=lambda s: (s.start_time, s.end_time))


@login_required
@require_perm("can_view_timetable")
def add_timetable(request):
    if not _is_school_admin(request.user):
        return _timetable_denied(request)

    school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to this account.")
        return redirect("timetable_grid")

    form = TimetableForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        timetable = form.save(commit=False)
        timetable.school = school
        timetable.save()
        messages.success(request, "Lesson added to the timetable.")
        return redirect("timetable_grid")

    return render(request, "results/add_timetable.html", {
        "form": form,
        "school": school,
    })


@login_required
@require_perm("can_view_timetable")
def timetable_grid(request):
    school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to this account.")
        return redirect("login")

    days = TIMETABLE_DAYS
    teacher_view = getattr(request.user, "role", "") == "teacher"
    my_teacher = None
    if teacher_view:
        my_teacher = Teacher.objects.filter(
            school=school, user=request.user).first()

    all_slots = list(TimeSlot.objects.filter(school=school).exclude(day=""))
    timeslots = _time_ranges(all_slots)
    break_schedule = _timetable_break_schedule(school, timeslots)
    timetable_columns = _timetable_columns(timeslots, break_schedule)
    timetable = Timetable.objects.filter(school=school).select_related(
        "subject", "class_obj", "class_obj__stream", "stream", "teacher",
        "timeslot")

    if teacher_view:
        timetable = timetable.filter(
            teacher=my_teacher) if my_teacher else timetable.none()

    classes = SchoolClass.objects.filter(school=school).select_related("stream")
    streams = Stream.objects.filter(school=school)
    subjects = Subject.objects.filter(school=school)
    teachers = Teacher.objects.filter(school=school)

    # Group lessons once, so each cell renders its own short list instead of
    # scanning the whole timetable for every cell. Large schools put 30+
    # lessons in one slot; the template lays them out in a responsive grid.
    lessons_by_slot = {}
    for lesson in timetable:
        key = (
            lesson.timeslot.day,
            lesson.timeslot.start_time,
            lesson.timeslot.end_time,
        )
        lessons_by_slot.setdefault(key, []).append(lesson)
    for items in lessons_by_slot.values():
        items.sort(key=lambda item: (
            str(item.class_obj).lower(),
            str(item.stream or "").lower(),
            str(item.subject).lower(),
        ))
    timetable_rows = []
    for day in days:
        cells = []
        for column in timetable_columns:
            if column["column"] == "break":
                cells.append({"column": "break", "break": column})
            else:
                slot = column["slot"]
                cells.append({
                    "column": "slot",
                    "lessons": lessons_by_slot.get(
                        (day, slot.start_time, slot.end_time), []),
                })
        timetable_rows.append({"day": day, "cells": cells})

    # Breaks belong to a school, so the head office sets them for the campus
    # it is working in — the same right a school admin has on that campus.
    from .group_access import has_school_admin_rights

    return render(request, "results/timetable_grid.html", {
        "days": days,
        "timeslots": timeslots,
        "timetable_columns": timetable_columns,
        "break_schedule": break_schedule,
        "has_active_breaks": any(
            item["active"] and item["is_saved"] for item in break_schedule),
        "has_saved_breaks": any(
            item["is_saved"] for item in break_schedule),
        "can_edit_breaks": has_school_admin_rights(request.user),
        "break_school": school,
        "breaks_saved": request.GET.get("breaks") == "saved",
        "timetable": timetable,
        "classes": classes,
        "streams": streams,
        "subjects": subjects,
        "teachers": teachers,
        "teacher_view": teacher_view,
        "my_teacher": my_teacher,
        "conflicts": timetable,
        "timeslot_choices": all_slots,
        "timetable_rows": timetable_rows,
        "lesson_count": len(timetable),
    })


@login_required
@require_perm("can_view_timetable")
def edit_timetable_breaks(request):
    """Save the school's recurring break times (admin-only)."""
    if request.method != "POST":
        return redirect("timetable_grid")
    from .group_access import has_school_admin_rights

    if not has_school_admin_rights(request.user):
        messages.error(
            request,
            "Only a school admin or the group head office can change break "
            "times.")
        return redirect("timetable_grid")

    school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to this account.")
        return redirect("timetable_grid")

    rows = []
    for definition in TIMETABLE_BREAK_DEFS:
        kind = definition["kind"]
        start = _parse_break_time(request.POST.get(f"start_{kind}"))
        end = _parse_break_time(request.POST.get(f"end_{kind}"))
        if start is None or end is None:
            messages.error(request, f"Enter a valid start and end time for {definition['label'].title()}.")
            return redirect("timetable_grid")
        if end <= start:
            messages.error(request, f"{definition['label'].title()} must end after it starts.")
            return redirect("timetable_grid")
        rows.append((kind, start, end, request.POST.get(f"active_{kind}") == "on"))

    with transaction.atomic():
        for kind, start, end, active in rows:
            TimetableBreak.objects.update_or_create(
                school=school,
                kind=kind,
                defaults={"start_time": start, "end_time": end, "is_active": active},
            )

    messages.success(request, "Break times updated for Monday to Friday.")
    return redirect(f"{reverse('timetable_grid')}?breaks=saved#break-settings")


@login_required
@require_POST
def move_timetable(request):
    if not _is_school_admin(request.user):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)

    try:
        data = json.loads(request.body)
        timetable = Timetable.objects.get(id=data["id"])
        slot = TimeSlot.objects.get(id=data["slot"])
    except (ValueError, KeyError, Timetable.DoesNotExist, TimeSlot.DoesNotExist):
        return JsonResponse({"ok": False, "error": "Lesson or slot not found."}, status=404)

    school = get_school(request.user)
    if school is None or timetable.school_id != school.pk or slot.school_id != school.pk:
        return JsonResponse({"ok": False, "error": "That timetable belongs to another school."}, status=403)

    conflict = Timetable.objects.filter(
        school=school, teacher=timetable.teacher, timeslot=slot
    ).exclude(id=timetable.id).exists()
    if conflict:
        return JsonResponse({
            "status": "error",
            "message": "Teacher already has a lesson at this time!"
        })

    timetable.timeslot = slot
    timetable.save(update_fields=["timeslot"])
    return JsonResponse({"status": "ok"})


@login_required
@require_POST
@require_perm("can_view_timetable")
def auto_schedule(request):
    """Build a complete, conflict-free week for every class.

    Rules:
      * Only this school's classes, subjects, teachers and slots are used.
      * A slot is created for each weekday × existing time range when the
        school's slots have no day set (the legacy data problem).
      * A teacher is only booked for a subject they actually teach; the class
        teacher gets first refusal on their own class.
      * Every class gets at most one lesson per slot, and no teacher is in two
        classes at once; workload is balanced so every assigned teacher gets
        lessons.
      * The school's previous generated timetable is replaced atomically.
    """
    if not _is_school_admin(request.user):
        messages.error(request, "Only a school admin can auto-generate the timetable.")
        return redirect("timetable_grid")

    school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to this account.")
        return redirect("timetable_grid")

    teachers = list(Teacher.objects.filter(school=school).prefetch_related("subjects"))
    subjects = list(Subject.objects.filter(school=school))
    classes = list(SchoolClass.objects.filter(school=school).select_related("stream"))
    ranges = _time_ranges(list(TimeSlot.objects.filter(school=school)))

    if not ranges:
        messages.error(request, "Add at least one time slot before generating the timetable.")
        return redirect("timeslot_list")
    if not teachers or not subjects:
        messages.error(request, "Add teachers and subjects before generating the timetable.")
        return redirect("timetable_grid")

    usable_classes = [c for c in classes if c.stream_id]
    if not usable_classes:
        messages.error(
            request,
            "Every class needs a stream before a timetable can be generated.",
        )
        return redirect("timetable_grid")

    # One slot per weekday per time range. Existing slots are reused, so
    # running this twice never duplicates columns.
    week_slots = []
    for day in TIMETABLE_DAYS:
        for rng in ranges:
            slot, _ = TimeSlot.objects.get_or_create(
                school=school, day=day,
                start_time=rng.start_time, end_time=rng.end_time,
            )
            week_slots.append(slot)
    week_slots.sort(key=lambda s: (TIMETABLE_DAYS.index(s.day), s.start_time))

    taught = {
        t.id: {s.id for s in t.subjects.all()}
        for t in teachers
    }
    pools = {}
    for subject in subjects:
        pool = [t for t in teachers if subject.id in taught.get(t.id, set())]
        # A subject nobody is marked for is offered to all teachers rather
        # than being silently dropped from the timetable.
        pools[subject.id] = pool or teachers

    loads = {t.id: 0 for t in teachers}
    busy = set()
    created = 0
    used_teachers = set()

    try:
        with transaction.atomic():
            Timetable.objects.filter(school=school).delete()
            for class_index, class_obj in enumerate(usable_classes):
                ordered_subjects = subjects[class_index:] + subjects[:class_index]
                for slot_index, slot in enumerate(week_slots):
                    chosen = None
                    for offset in range(len(ordered_subjects)):
                        subject = ordered_subjects[(slot_index + offset) % len(ordered_subjects)]
                        candidates = [
                            t for t in pools[subject.id]
                            if (t.id, slot.id) not in busy
                        ]
                        if not candidates:
                            continue
                        candidates.sort(key=lambda t: (
                            loads[t.id],
                            0 if t.id == class_obj.teacher_id else 1,
                            t.full_name or "",
                        ))
                        chosen = (subject, candidates[0])
                        break

                    if chosen is None:
                        continue
                    subject, teacher = chosen
                    Timetable.objects.create(
                        school=school,
                        class_obj=class_obj,
                        stream=class_obj.stream,
                        subject=subject,
                        teacher=teacher,
                        timeslot=slot,
                    )
                    busy.add((teacher.id, slot.id))
                    loads[teacher.id] += 1
                    used_teachers.add(teacher.id)
                    created += 1
    except Exception:
        messages.error(request, "The timetable could not be generated. Please try again.")
        return redirect("timetable_grid")

    missing = [
        t.full_name for t in teachers
        if t.id not in used_teachers and taught.get(t.id)
    ]
    message = (
        f"Timetable generated: {created} lessons across "
        f"{len(usable_classes)} classes and {len(used_teachers)} teachers."
    )
    if missing:
        message += (
            " No lesson was available for: " + ", ".join(missing)
            + " (check their subject allocation)."
        )
    messages.success(request, message)
    return redirect("timetable_grid")


def teacher_workload(request):

    school = get_school(request.user)

    teachers = Teacher.objects.filter(school=school)

    data = []

    for t in teachers:
        hours = Timetable.objects.filter(teacher=t).count()

        data.append({
            "teacher": t,
            "hours": hours,
            "overloaded": hours > 20
        })

    return render(request, "results/teacher_workload.html", {
        "data": data
    })




@login_required
def check_conflict(request):
    school = get_school(request.user)
    if school is None:
        return JsonResponse({"conflict": False})

    teacher_id = request.GET.get("teacher")
    slot_id = request.GET.get("slot")
    exists = Timetable.objects.filter(
        school=school,
        teacher_id=teacher_id,
        timeslot_id=slot_id,
    ).exists()

    return JsonResponse({"conflict": exists})



@login_required
def timetable_list(request):

    school = get_school(request.user)

    timetable = Timetable.objects.filter(school=school).select_related(
        "class_obj", "stream", "subject", "teacher", "timeslot")

    return render(request, "results/timetable_list.html", {
        "timetable": timetable
    })


from django.contrib.auth.decorators import login_required
from .models import TimeSlot
from .utils import get_school  # adjust if needed


def _ordered_slots(school):
    """Every slot for a school in week order, grouped by weekday."""
    slots = list(TimeSlot.objects.filter(school=school))
    day_index = {day: index for index, day in enumerate(TIMETABLE_DAYS)}
    slots.sort(key=lambda slot: (
        day_index.get(slot.day, 99), slot.start_time, slot.end_time))
    groups = []
    for day in TIMETABLE_DAYS:
        items = [slot for slot in slots if slot.day == day]
        if not items:
            continue
        minutes = sum(
            (datetime.combine(date.today(), slot.end_time)
             - datetime.combine(date.today(), slot.start_time)).seconds // 60
            for slot in items
        )
        groups.append({
            "day": day,
            "slots": items,
            "lesson_minutes": minutes,
            "hours": round(minutes / 60, 1),
        })
    return groups, slots


@login_required
def timeslot_list(request):
    if not _is_school_admin(request.user):
        return _timetable_denied(request)

    school = get_school(request.user)
    groups, slots = _ordered_slots(school)
    used_slot_ids = set(
        Timetable.objects.filter(school=school).values_list(
            "timeslot_id", flat=True)
    )
    for group in groups:
        for slot in group["slots"]:
            slot.is_used = slot.pk in used_slot_ids

    return render(request, "results/timeslot_list.html", {
        "groups": groups,
        "timeslots": slots,
        "total_slots": len(slots),
        "used_slots": len(used_slot_ids),
        "total_hours": round(
            sum(group["lesson_minutes"] for group in groups) / 60, 1),
    })


@login_required
def add_timeslot(request):
    if not _is_school_admin(request.user):
        return _timetable_denied(request)

    from .forms import TimeSlotForm

    school = get_school(request.user)
    form = TimeSlotForm(request.POST or None)
    form.instance.school = school
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Time slot added.")
        return redirect("timeslot_list")

    return render(request, "results/add_timeslot.html", {
        "form": form,
        "school": school,
        "mode": "add",
        "day_order": TIMETABLE_DAYS,
    })


@login_required
def edit_timeslot(request, id):
    if not _is_school_admin(request.user):
        return _timetable_denied(request)

    from .forms import TimeSlotForm

    school = get_school(request.user)
    slot = get_object_or_404(TimeSlot, id=id, school=school)
    form = TimeSlotForm(request.POST or None, instance=slot)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Time slot updated.")
        return redirect("timeslot_list")

    return render(request, "results/add_timeslot.html", {
        "form": form,
        "school": school,
        "mode": "edit",
        "timeslot": slot,
        "day_order": TIMETABLE_DAYS,
    })


@login_required
@require_POST
def delete_timeslot(request, id):
    if not _is_school_admin(request.user):
        return _timetable_denied(request)

    school = get_school(request.user)
    slot = get_object_or_404(TimeSlot, id=id, school=school)
    if Timetable.objects.filter(school=school, timeslot=slot).exists():
        messages.error(
            request,
            "This slot still has lessons. Move or delete them before removing "
            "the slot.",
        )
        return redirect("timeslot_list")
    slot.delete()
    messages.success(request, "Time slot deleted.")
    return redirect("timeslot_list")


from django.shortcuts import render, get_object_or_404, redirect
from .models import Timetable
from .forms import TimetableForm

@login_required
def edit_timetable(request, id):
    if not _is_school_admin(request.user):
        return _timetable_denied(request)

    school = get_school(request.user)
    timetable = get_object_or_404(Timetable, id=id)
    if school is None or timetable.school_id != school.pk:
        messages.error(request, "That lesson belongs to another school.")
        return redirect("timetable_grid")

    form = TimetableForm(request.POST or None, instance=timetable, school=school)

    if request.method == "POST" and form.is_valid():
        lesson = form.save(commit=False)
        lesson.school = school
        lesson.save()
        messages.success(request, "Lesson updated.")
        return redirect("timetable_grid")

    return render(request, "results/edit_timetable.html", {
        "form": form,
        "timetable": timetable
    })

from django.http import HttpResponse
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
from reportlab.lib import colors

from .models import Timetable, TimeSlot

def _timetable_pdf(school, lessons, title, subtitle, filename, include_teacher):
    """Render a complete timetable PDF with every lesson and weekly breaks."""
    from reportlab.lib.styles import ParagraphStyle
    from xml.sax.saxutils import escape

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'

    page_size = landscape(A4)
    doc = SimpleDocTemplate(
        response, pagesize=page_size,
        leftMargin=16, rightMargin=16, topMargin=20, bottomMargin=18,
    )

    title_style = ParagraphStyle(
        "TimetableTitle", fontName="Helvetica-Bold", fontSize=13, leading=15,
        alignment=1, textColor=colors.HexColor("#0f172a"), spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "TimetableSubtitle", fontName="Helvetica", fontSize=6.5, leading=8,
        alignment=1, textColor=colors.HexColor("#64748b"), spaceAfter=5,
    )
    head_style = ParagraphStyle(
        "TimetableHead", fontName="Helvetica-Bold", fontSize=5.3, leading=6.1,
        alignment=1, textColor=colors.white,
    )
    day_style = ParagraphStyle(
        "TimetableDay", fontName="Helvetica-Bold", fontSize=6.6, leading=7.5,
        alignment=1, textColor=colors.HexColor("#0f172a"),
    )
    lesson_style = ParagraphStyle(
        "TimetableLesson", fontName="Helvetica", fontSize=5.1, leading=6.1,
        alignment=0, textColor=colors.HexColor("#0f172a"), splitLongWords=1,
    )
    free_style = ParagraphStyle(
        "TimetableFree", parent=lesson_style, alignment=1,
        textColor=colors.HexColor("#94a3b8"),
    )
    break_style = ParagraphStyle(
        "TimetableBreak", fontName="Helvetica-Bold", fontSize=4.2, leading=5.0,
        alignment=1, textColor=colors.HexColor("#0f172a"),
    )
    break_head_style = ParagraphStyle(
        "TimetableBreakHead", parent=head_style, fontSize=4.3, leading=5.0,
    )

    days = TIMETABLE_DAYS
    ranges = _time_ranges(
        list(TimeSlot.objects.filter(school=school).exclude(day=""))
    )
    break_schedule = _timetable_break_schedule(school, ranges)
    columns = _timetable_columns(ranges, break_schedule)

    lessons_by_slot = {}
    for lesson in lessons:
        key = (
            lesson.timeslot.day,
            lesson.timeslot.start_time,
            lesson.timeslot.end_time,
        )
        lessons_by_slot.setdefault(key, []).append(lesson)
    for items in lessons_by_slot.values():
        items.sort(key=lambda item: (
            str(item.class_obj).lower(),
            str(item.stream or "").lower(),
            str(item.subject).lower(),
        ))

    def lesson_cell(items):
        if not items:
            return Paragraph("FREE", free_style)
        chunks = []
        for lesson in items:
            class_name = escape(str(lesson.class_obj.name))
            if lesson.stream:
                class_name += f" · {escape(str(lesson.stream))}"
            chunk = (
                f"<b>{escape(str(lesson.subject))}</b>"
                f"<br/>{class_name}"
            )
            if include_teacher and lesson.teacher_id:
                chunk += (
                    f"<br/><font size=\"4\" color=\"#475569\">"
                    f"{escape(str(lesson.teacher))}</font>"
                )
            chunks.append(chunk)
        if len(chunks) <= 8:
            return Paragraph("<br/><br/>".join(chunks), lesson_style)

        # Big schools can run 30+ lessons in the same slot. A single stacked
        # paragraph would make the row taller than the page, so lay the block
        # out in sub-columns; the row stays readable and the table can split
        # between days.
        sub_columns = 2 if len(chunks) <= 20 else 3 if len(chunks) <= 36 else 4
        row_count = -(-len(chunks) // sub_columns)
        cells = [
            Paragraph(chunks[index], lesson_style) if index < len(chunks)
            else Paragraph("", lesson_style)
            for index in range(row_count * sub_columns)
        ]
        nested = Table(
            [cells[index:index + sub_columns]
             for index in range(0, len(cells), sub_columns)],
            hAlign="LEFT",
        )
        nested.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ]))
        return nested

    header = [Paragraph("DAY / TIME", head_style)]
    for col in columns:
        if col["column"] == "break":
            label = "<br/>".join(escape(col["label"]).split())
            header.append(Paragraph(
                f"{label}<br/><font size=\"4\">{col['start']}</font>",
                break_head_style,
            ))
        else:
            slot = col["slot"]
            header.append(Paragraph(
                f"{slot.start_time.strftime('%H:%M')}<br/>"
                f"{slot.end_time.strftime('%H:%M')}",
                head_style,
            ))

    rows = [header]
    break_spans = []
    for row_index, day in enumerate(days, start=1):
        row = [Paragraph(day, day_style)]
        for col_index, col in enumerate(columns, start=1):
            if col["column"] == "break":
                if row_index == 1:
                    label = "<br/>".join(escape(col["label"]).split())
                    row.append(Paragraph(
                        f"{label}<br/><font size=\"4\">{col['start']}</font>",
                        break_style,
                    ))
                else:
                    row.append("")
            else:
                slot = col["slot"]
                items = lessons_by_slot.get(
                    (day, slot.start_time, slot.end_time), []
                )
                row.append(lesson_cell(items))
        rows.append(row)

    break_indexes = [
        index for index, col in enumerate(columns, start=1)
        if col["column"] == "break"
    ]
    day_width = 48
    break_width = 28
    usable_width = page_size[0] - 32
    period_count = max(1, len(columns) - len(break_indexes))
    period_width = max(
        46,
        (usable_width - day_width - break_width * len(break_indexes))
        / period_count,
    )
    col_widths = [day_width]
    col_widths += [
        break_width if col["column"] == "break" else period_width
        for col in columns
    ]

    table = Table(rows, colWidths=col_widths, repeatRows=1)
    commands = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
        ("VALIGN", (0, 1), (0, -1), "MIDDLE"),
        ("BACKGROUND", (0, 1), (0, -1), colors.HexColor("#f1f5f9")),
        ("LEFTPADDING", (0, 0), (-1, -1), 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]

    break_colours = {
        "tea": ("#b45309", "#fef3c7"),
        "large": ("#4338ca", "#e0e7ff"),
        "games": ("#047857", "#d1fae5"),
        "remedial": ("#475569", "#f1f5f9"),
    }
    for index in break_indexes:
        kind = columns[index - 1]["kind"]
        head_colour, body_colour = break_colours.get(
            kind, ("#334155", "#f8fafc")
        )
        commands += [
            ("BACKGROUND", (index, 0), (index, 0), colors.HexColor(head_colour)),
            ("BACKGROUND", (index, 1), (index, len(days)), colors.HexColor(body_colour)),
            ("VALIGN", (index, 1), (index, len(days)), "MIDDLE"),
            ("SPAN", (index, 1), (index, len(days))),
        ]

    table.setStyle(TableStyle(commands))

    story = [
        Paragraph(escape(title), title_style),
        Paragraph(escape(subtitle), subtitle_style),
        table,
    ]
    doc.build(story)
    return response


def _timetable_docx(school, lessons, title, subtitle, filename, include_teacher):
    """Render the same weekly grid as an editable Word document."""
    from io import BytesIO

    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    document = Document()
    section = document.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = (
        section.page_height, section.page_width,
    )
    section.left_margin = section.right_margin = Cm(1.2)
    section.top_margin = section.bottom_margin = Cm(1.2)

    heading = document.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = heading.add_run(title)
    run.bold = True
    run.font.size = Pt(15)
    run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    caption = document.add_paragraph()
    caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption_run = caption.add_run(subtitle)
    caption_run.font.size = Pt(8)
    caption_run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    days = TIMETABLE_DAYS
    ranges = _time_ranges(
        list(TimeSlot.objects.filter(school=school).exclude(day=""))
    )
    break_schedule = _timetable_break_schedule(school, ranges)
    columns = _timetable_columns(ranges, break_schedule)

    lessons_by_slot = {}
    for lesson in lessons:
        key = (
            lesson.timeslot.day,
            lesson.timeslot.start_time,
            lesson.timeslot.end_time,
        )
        lessons_by_slot.setdefault(key, []).append(lesson)
    for items in lessons_by_slot.values():
        items.sort(key=lambda item: (
            str(item.class_obj).lower(),
            str(item.stream or "").lower(),
            str(item.subject).lower(),
        ))

    table = document.add_table(rows=1, cols=len(columns) + 1)
    table.style = "Table Grid"
    header = table.rows[0].cells
    header[0].text = "DAY / TIME"
    for index, column in enumerate(columns, start=1):
        if column["column"] == "break":
            header[index].text = f"{column['label']}\n{column['start']}"
        else:
            slot = column["slot"]
            header[index].text = (
                f"{slot.start_time:%H:%M}\n{slot.end_time:%H:%M}"
            )
    for cell in header:
        for paragraph in cell.paragraphs:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for run in paragraph.runs:
                run.bold = True
                run.font.size = Pt(7.5)
        shade = cell._tc.get_or_add_tcPr().makeelement(
            qn("w:shd"), {qn("w:fill"): "0F172A"},
        )
        cell._tc.get_or_add_tcPr().append(shade)

    for day in days:
        row = table.add_row().cells
        row[0].text = day
        for run in row[0].paragraphs[0].runs:
            run.bold = True
            run.font.size = Pt(9)

        for index, column in enumerate(columns, start=1):
            target = row[index]
            if column["column"] == "break":
                if day == days[0]:
                    paragraph = target.paragraphs[0]
                    label = paragraph.add_run(column["label"])
                    label.bold = True
                    label.font.size = Pt(7)
                    label.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
                    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                continue

            slot = column["slot"]
            items = lessons_by_slot.get(
                (day, slot.start_time, slot.end_time), []
            )
            if not items:
                free = target.paragraphs[0].add_run("FREE")
                free.font.size = Pt(6.5)
                free.font.color.rgb = RGBColor(0x94, 0xA3, 0xB8)
                continue

            first = True
            for lesson in items:
                paragraph = target.paragraphs[0] if first else target.add_paragraph()
                first = False
                subject = paragraph.add_run(str(lesson.subject))
                subject.bold = True
                subject.font.size = Pt(7)

                class_name = str(lesson.class_obj.name)
                if lesson.stream:
                    class_name += f" · {lesson.stream}"
                detail = target.add_paragraph()
                detail_run = detail.add_run(class_name)
                detail_run.font.size = Pt(6.5)
                detail_run.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

                if include_teacher and lesson.teacher_id:
                    teacher_paragraph = target.add_paragraph()
                    teacher_run = teacher_paragraph.add_run(str(lesson.teacher))
                    teacher_run.font.size = Pt(6.5)
                    teacher_run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    widths = [Cm(2.1)] + [Cm(1.45)] * len(columns)
    for row in table.rows:
        for index, width in enumerate(widths):
            if index < len(row.cells):
                row.cells[index].width = width

    buffer = BytesIO()
    document.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _timetable_flat_rows(lessons, include_teacher):
    """One row per lesson, in timetable order — the shape Excel and CSV want.

    PDF and Word lay the week out as a grid; a spreadsheet is far more useful as
    a flat list that a bursar can filter, sort and pivot on.
    """
    day_order = {name: i for i, name in enumerate(TIMETABLE_DAYS)}
    rows = []
    for lesson in lessons:
        slot = lesson.timeslot
        row = [
            slot.day,
            slot.start_time.strftime("%H:%M"),
            slot.end_time.strftime("%H:%M"),
            str(lesson.class_obj),
            str(lesson.stream or ""),
            str(lesson.subject),
        ]
        if include_teacher:
            row.append(str(lesson.teacher) if lesson.teacher_id else "")
        row.append(lesson.room or "")
        rows.append(row)
    rows.sort(key=lambda r: (day_order.get(r[0], 99), r[1], r[3], r[4], r[5]))
    return rows


def _timetable_headers(include_teacher):
    headers = ["Day", "Start", "End", "Class", "Stream", "Subject"]
    if include_teacher:
        headers.append("Teacher")
    headers.append("Room")
    return headers


def _timetable_csv(school, lessons, *, title, subtitle, filename, include_teacher):
    """A plain CSV of every lesson, ready for Excel or Google Sheets."""
    import csv

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    # The BOM keeps Excel on Windows from mangling accented names.
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow([title])
    writer.writerow([subtitle])
    writer.writerow([])
    writer.writerow(_timetable_headers(include_teacher))
    for row in _timetable_flat_rows(lessons, include_teacher):
        writer.writerow(row)
    return response


def _timetable_xlsx(school, lessons, *, title, subtitle, filename, include_teacher):
    """A styled .xlsx workbook: title rows, frozen header, filterable table."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    headers = _timetable_headers(include_teacher)
    rows = _timetable_flat_rows(lessons, include_teacher)

    book = Workbook()
    sheet = book.active
    sheet.title = "Timetable"

    sheet.append([title])
    sheet["A1"].font = Font(bold=True, size=14, color="0F172A")
    sheet.append([subtitle])
    sheet["A2"].font = Font(size=9, color="64748B")
    sheet.append([])

    header_row = sheet.max_row + 1
    sheet.append(headers)
    fill = PatternFill("solid", fgColor="1E3C72")
    for cell in sheet[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center")

    for row in rows:
        sheet.append(row)

    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)
    if rows:
        sheet.auto_filter.ref = (
            f"A{header_row}:{get_column_letter(len(headers))}{sheet.max_row}"
        )

    # Rough column widths from the longest value in each column.
    for index, header in enumerate(headers, start=1):
        longest = max(
            [len(str(header))] + [len(str(r[index - 1] or "")) for r in rows]
        )
        sheet.column_dimensions[get_column_letter(index)].width = min(
            max(longest + 2, 10), 34
        )

    buffer = BytesIO()
    book.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _timetable_export(request, school, lessons, *, title, subtitle,
                      base_filename, include_teacher):
    """Download the timetable in the format the user picked.

    PDF and Word lay the week out as a grid; Excel and CSV hand back one row per
    lesson so the same file can be filtered, sorted or pivoted.
    """
    fmt = (request.GET.get("format") or "pdf").strip().lower()
    if fmt in ("docx", "word", "doc"):
        return _timetable_docx(
            school, lessons, title=title, subtitle=subtitle,
            filename=f"{base_filename}.docx", include_teacher=include_teacher,
        )
    if fmt in ("xlsx", "excel", "xls"):
        return _timetable_xlsx(
            school, lessons, title=title, subtitle=subtitle,
            filename=f"{base_filename}.xlsx", include_teacher=include_teacher,
        )
    if fmt == "csv":
        return _timetable_csv(
            school, lessons, title=title, subtitle=subtitle,
            filename=f"{base_filename}.csv", include_teacher=include_teacher,
        )
    return _timetable_pdf(
        school, lessons, title=title, subtitle=subtitle,
        filename=f"{base_filename}.pdf", include_teacher=include_teacher,
    )


@login_required
@require_perm("can_view_timetable")
def download_class_timetable(request):
    from .audit import log_event, EVENT_TYPE_DOWNLOAD

    if not _is_school_admin(request.user):
        messages.error(request, "Only a school admin can download a class timetable.")
        return redirect("timetable_grid")

    school = get_school(request.user)
    if school is None:
        return HttpResponse("No school linked to this account", status=403)

    class_obj = SchoolClass.objects.filter(
        pk=request.GET.get("class") or 0, school=school,
    ).first()
    if class_obj is None:
        messages.error(request, "Choose a class to download.")
        return redirect("timetable_grid")

    stream = None
    stream_id = request.GET.get("stream") or ""
    if stream_id.isdigit():
        stream = Stream.objects.filter(pk=int(stream_id), school=school).first()

    lessons = Timetable.objects.filter(
        school=school, class_obj=class_obj,
    ).select_related(
        "subject", "class_obj", "stream", "teacher", "timeslot"
    ).order_by("timeslot__day", "timeslot__start_time")
    if stream is not None:
        lessons = lessons.filter(stream=stream)

    name = str(class_obj.name)
    if stream is not None:
        name += f" {stream.name}"
    log_event(request.user, school, f"Downloaded timetable for {name}",
              action_type=EVENT_TYPE_DOWNLOAD, module="timetable",
              model_name="Timetable", request=request)

    return _timetable_export(
        request, school, lessons,
        title=f"{name} — Weekly Timetable",
        subtitle=(
            f"{school.name} · Monday to Friday · "
            f"Generated {timezone.localdate().strftime('%d %b %Y')}"
        ),
        base_filename=(name.replace(" ", "_").replace("/", "-") + "_timetable"),
        include_teacher=True,
    )


@login_required
@require_perm("can_view_timetable")
def download_teacher_timetable(request):
    from .audit import log_event, EVENT_TYPE_DOWNLOAD

    school = get_school(request.user)
    if school is None:
        return HttpResponse("No school linked to this account", status=403)

    teacher_id = request.GET.get("teacher")
    if getattr(request.user, "role", "") == "teacher":
        # A teacher can only ever download their own timetable.
        own = Teacher.objects.filter(school=school, user=request.user).first()
        if own is None:
            return HttpResponse("No teacher profile is linked to this account", status=403)
        teacher_id = own.id
    elif not _is_school_admin(request.user):
        return HttpResponse("Not allowed", status=403)

    if not teacher_id:
        return HttpResponse("Teacher ID is required", status=400)
    teacher = Teacher.objects.filter(id=teacher_id, school=school).first()
    if teacher is None:
        return HttpResponse("Teacher not found in this school", status=404)

    log_event(request.user, school, "Downloaded teacher timetable",
              action_type=EVENT_TYPE_DOWNLOAD, module="timetable",
              model_name="Timetable", request=request)

    timetable = Timetable.objects.filter(
        school=school, teacher=teacher
    ).select_related("subject", "class_obj", "stream", "teacher", "timeslot")

    return _timetable_export(
        request, school, timetable,
        title=f"{teacher.full_name or 'Teacher'} — Weekly Timetable",
        subtitle=(
            f"{school.name} · Monday to Friday · "
            f"Generated {timezone.localdate().strftime('%d %b %Y')}"
        ),
        base_filename=f"{teacher.full_name or 'teacher'}_timetable".replace(
            " ", "_"),
        include_teacher=False,
    )


@login_required
@require_perm("can_view_timetable")
def download_master_timetable(request):
    from .audit import log_event, EVENT_TYPE_DOWNLOAD

    if not _is_school_admin(request.user):
        messages.error(request, "Only a school admin can download the master timetable.")
        return redirect("timetable_grid")

    school = get_school(request.user)
    if school is None:
        return HttpResponse("No school linked to this account", status=403)

    log_event(request.user, school, "Downloaded master timetable",
              action_type=EVENT_TYPE_DOWNLOAD, module="timetable",
              model_name="Timetable", request=request)

    timetable = Timetable.objects.filter(school=school).select_related(
        "subject", "class_obj", "stream", "teacher", "timeslot"
    )

    return _timetable_export(
        request, school, timetable,
        title="Weekly Master Timetable",
        subtitle=(
            f"{school.name} · Monday to Friday · "
            f"Generated {timezone.localdate().strftime('%d %b %Y')}"
        ),
        base_filename="master_timetable",
        include_teacher=True,
    )



from django.shortcuts import get_object_or_404
from .models import Invoice

@login_required
def generate_invoice_pdf(request, invoice_id):

    school = request.user.school

    invoice = get_object_or_404(
        Invoice,
        id=invoice_id,
        school=school
    )

    payments = invoice.payments.order_by("date_paid")
    html = render_to_string("results/invoice_pdf.html", {
        "invoice": invoice,
        "payments": payments,
        "school": school,
        "school_logo_url": (
            school.logo.url if getattr(school, "logo", None) else ""
        ),
        "today": timezone.now().date(),
    }, request=request)
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{invoice.invoice_number}.pdf"'
    )
    pisa.CreatePDF(html, dest=response, link_callback=_pdf_link_callback)
    return response



import uuid

# =========================================================
# GENERATE UNIQUE INVOICE NUMBER
# =========================================================
def generate_invoice_number():

    unique_id = str(uuid.uuid4()).split("-")[0].upper()

    return f"INV-{unique_id}"

@desk_required("store")
def store_dashboard(request):

    school = getattr(request.user, "school", None) or get_school(request.user)
    can_store = _can_open_store(request.user)
    is_store_admin = _can_manage_store(request.user)

    # ================= ITEMS =================
    items = list(StoreItem.objects.filter(school=school).order_by("name"))

    # ================= PURCHASES =================
    purchases = list(
        StorePurchase.objects.filter(school=school)
        .select_related("item")
        .order_by("-date")
    )

    # ================= CONSUMPTION =================
    consumptions = list(
        StoreConsumption.objects.filter(school=school)
        .select_related("item", "recorded_by")
        .order_by("-date")
    )

    # ================= ADJUSTMENTS =================
    adjustments = list(
        StoreAdjustment.objects.filter(school=school)
        .select_related("item", "created_by")
        .order_by("-created_at")
    )

    # Stock on hand = purchases + adjustments - consumption, totalled per item
    # in grouped queries instead of aggregate queries per item.
    totals = stock_totals(school) if school else {}

    store_data = []
    total_value = Decimal("0.00")
    negative_rows = []

    for item in items:

        row = totals.get(item.id, {})
        purchased = Decimal(row.get("purchased", 0))
        consumed = Decimal(row.get("consumed", 0))
        adjusted = Decimal(row.get("adjusted", 0))
        available = Decimal(row.get("available", 0))

        # Stock value is never negative: a negative balance is a data problem
        # to correct with an adjustment, not a negative asset.
        item_value = max(available, Decimal("0.00")) * item.unit_value
        total_value += item_value

        # Reorder level is the school's own threshold; fall back to "nothing
        # left" when it has not been configured for the item.
        if available < 0:
            status = "negative"
        elif available == 0:
            status = "out"
        elif item.reorder_level and available <= item.reorder_level:
            status = "low"
        else:
            status = "ok"

        display_row = {
            "id": item.id,
            "name": item.name,
            "sku": item.sku,
            "category": item.get_category_display(),
            "unit": item.unit,
            "purchased": purchased,
            "consumed": consumed,
            "adjusted": adjusted,
            "available": available,
            "purchased_display": format_quantity(purchased, item.unit),
            "consumed_display": format_quantity(consumed, item.unit),
            "adjusted_display": format_quantity(adjusted, item.unit),
            "available_display": format_quantity(available, item.unit),
            "unit_value": item.unit_value,
            "total_value": item_value,
            "condition": item.condition,
            "condition_label": item.get_condition_display(),
            "is_consumable": item.is_consumable,
            "reorder_level": item.reorder_level,
            "status": status,
        }
        store_data.append(display_row)
        if available < 0:
            negative_rows.append(display_row)

    total_spend = sum(
        (p.quantity * p.unit_cost for p in purchases), Decimal("0.00")
    )

    return render(request, "results/store_dashboard.html", {
        "store_data": store_data,
        "items": items,              # all items (purchase form)
        "consumable_items": [i for i in items if i.is_consumable],
        "purchases": purchases,
        "consumptions": consumptions,
        "adjustments": adjustments,
        "categories": StoreItem.CATEGORY_CHOICES,
        "unit_choices": StoreItem._meta.get_field("unit").choices,
        "used_for_choices": StoreConsumption._meta.get_field("used_for").choices,
        "total_items": len(store_data),
        "asset_count": len([i for i in store_data if not i["is_consumable"]]),
        "good_items": len([i for i in store_data if i["condition"] == "GOOD"]),
        "damaged_items": len([
            i for i in store_data if i["condition"] in ("DAMAGED", "LOST")
        ]),
        "out_of_stock": len([i for i in store_data if i["status"] in ("out", "negative")]),
        "low_stock": len([i for i in store_data if i["status"] == "low"]),
        "negative_rows": negative_rows,
        "negative_count": len(negative_rows),
        "total_value": total_value,
        "total_spend": total_spend,
        "adjustment_count": len(adjustments),
        "can_store": can_store,
        "is_store_admin": is_store_admin,
    })


@desk_required("store")
def export_store_pdf(request):

    school = request.user.school

    items = StoreItem.objects.filter(school=school)

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="store_inventory.pdf"'

    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(letter)
    )

    styles = getSampleStyleSheet()

    elements = []

    # =========================
    # BRANDED TITLE
    # =========================
    elements.extend(_client_pdf_header(
        school, "Store Inventory Report", "Stock, usage and value"))

    # =========================
    # TABLE DATA
    # =========================
    data = [[
        "#",
        "Item",
        "Category",
        "Unit",
        "Purchased",
        "Consumed",
        "Available",
        "Unit Value",
        "Total Value",
        "Condition"
    ]]

    total_store_value = 0

    for index, item in enumerate(items, start=1):

        purchased = StorePurchase.objects.filter(
            school=school,
            item=item
        ).aggregate(total=Sum("quantity"))["total"] or 0

        consumed = StoreConsumption.objects.filter(
            school=school,
            item=item
        ).aggregate(total=Sum("quantity"))["total"] or 0

        available = purchased - consumed

        # Stock value is never negative — a negative balance is a data issue
        # shown on the stock issues report, not a negative asset.
        total_value = max(available, 0) * item.unit_value

        total_store_value += total_value

        data.append([
            index,
            item.name,
            item.category,
            item.unit,
            f"{purchased:g} {item.unit}",
            f"{consumed:g} {item.unit}",
            f"{available:g} {item.unit}",
            f"KES {item.unit_value}",
            f"KES {max(total_value, 0)}",
            item.condition
        ])

    # =========================
    # TOTAL ROW
    # =========================
    data.append([
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "TOTAL",
        f"KES {total_store_value}",
        ""
    ])

    # =========================
    # TABLE
    # =========================
    table = Table(data)

    table.setStyle(TableStyle([

        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3c72")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),

        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),

        ("FONTSIZE", (0, 0), (-1, -1), 9),

        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),

        ("ALIGN", (0, 0), (-1, -1), "CENTER"),

        ("BACKGROUND", (0, 1), (-1, -2), colors.whitesmoke),

        ("BACKGROUND", (0, -1), (-1, -1), colors.lightgrey),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),

        ("BOTTOMPADDING", (0, 0), (-1, 0), 10),
    ]))

    elements.append(table)

    doc.build(elements)

    return response

def _can_open_store(user):
    """True when this login may open the store desk.

    The store links in a template and the desk gate behind them must ask the
    same question, so a page never offers a link that bounces the reader to
    their own desk.
    """
    from .desk_access import can_open_desk

    return can_open_desk(user, "store")


def _can_manage_store(user):
    """School admins, platform owners and the store manager itself.

    The Store Manager runs the store desk, so the stock-issues report is a
    report they must be able to open from their own sidebar.
    """
    if getattr(user, "is_superuser", False):
        return True
    if getattr(user, "role", "") in ("admin", "ceo", "super_admin",
                                      "group_admin"):
        return True
    try:
        from .portal import is_store_manager
        return is_store_manager(user)
    except Exception:
        return False


def store_tab_url(tab):
    """Back to the store page with the matching tab open."""
    return f"{reverse('store_dashboard')}?tab={tab}"


@desk_required("store")
def add_store_item(request):

    if request.method == "POST":

        school = getattr(request.user, "school", None) or get_school(request.user)

        unit = request.POST.get("unit") or "piece"
        valid_units = {choice[0] for choice in StoreItem._meta.get_field("unit").choices}

        StoreItem.objects.create(
            school=school,
            name=request.POST.get("name"),
            category=request.POST.get("category"),
            quantity=request.POST.get("quantity") or 0,
            unit_value=request.POST.get("unit_value") or 0,
            unit=unit if unit in valid_units else "piece",
            condition=request.POST.get("condition"),
            is_consumable=request.POST.get("is_consumable") == "True"
        )
        messages.success(request, "Item added to the store.")

    return redirect(store_tab_url("inventory"))


from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required

from .models import StoreItem


@desk_required("store")
def edit_store_item(request, item_id):

    school = getattr(request.user, "school", None) or get_school(request.user)

    item = get_object_or_404(
        StoreItem,
        id=item_id,
        school=school
    )

    if request.method == "POST":

        item.name = request.POST.get("name")
        item.category = request.POST.get("category")

        item.quantity = request.POST.get("quantity")
        item.unit_value = request.POST.get("unit_value")

        unit = request.POST.get("unit") or item.unit
        valid_units = {choice[0] for choice in StoreItem._meta.get_field("unit").choices}
        item.unit = unit if unit in valid_units else item.unit

        item.condition = request.POST.get("condition")

        item.is_consumable = (
            request.POST.get("is_consumable") == "True"
        )

        item.save()
        messages.success(request, f"{item.name} updated.")

        return redirect(store_tab_url("inventory"))

    return render(request,
                  "results/edit_store_item.html",
                  {"item": item,
                   "unit_choices": StoreItem._meta.get_field("unit").choices})


@desk_required("store")
def delete_store_item(request, item_id):
    school = get_school(request.user)
    item = (
        get_object_or_404(StoreItem, id=item_id, school=school)
        if school else get_object_or_404(StoreItem, id=item_id)
    )

    if request.method == "POST":
        item.delete()
        messages.success(request, "Item deleted successfully.")
        return redirect("store_dashboard")

    return redirect("store_dashboard")


@login_required
def add_consumption(request):
    """The one place consumption is recorded — server-validated, never negative."""

    if request.method == "POST":
        school = getattr(request.user, "school", None) or get_school(request.user)
        try:
            entry = record_consumption(
                school=school,
                item_id=request.POST.get("item"),
                quantity=request.POST.get("quantity"),
                used_for=request.POST.get("used_for"),
                notes=request.POST.get("notes", ""),
                user=request.user,
            )
        except StockError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"Recorded {format_quantity(entry.quantity, entry.item.unit)} "
                f"of {entry.item.name}.",
            )

    return redirect(store_tab_url("consumption"))


@login_required
def add_purchase(request):

    if request.method == "POST":
        school = getattr(request.user, "school", None) or get_school(request.user)
        item_id = request.POST.get("item")
        item = StoreItem.objects.filter(pk=item_id, school=school).first()
        if item is None:
            messages.error(request, "That item is not in this school's store.")
            return redirect(store_tab_url("purchases"))
        try:
            quantity = Decimal(str(request.POST.get("quantity") or "").strip())
            unit_cost = Decimal(str(request.POST.get("unit_cost") or "").strip())
        except Exception:
            messages.error(request, "Enter a valid quantity and unit cost.")
            return redirect(store_tab_url("purchases"))
        if quantity <= 0:
            messages.error(request, "Enter a purchase quantity greater than zero.")
            return redirect(store_tab_url("purchases"))

        StorePurchase.objects.create(
            school=school,
            item=item,
            quantity=quantity,
            unit_cost=unit_cost,
            supplier=request.POST.get("supplier"),
        )
        messages.success(
            request,
            f"Recorded {format_quantity(quantity, item.unit)} of {item.name}.",
        )

    return redirect(store_tab_url("purchases"))


@desk_required("store")
def store_adjustment(request):
    """A reasoned correction to an existing stock record (audited)."""

    if request.method == "POST":
        school = getattr(request.user, "school", None) or get_school(request.user)
        try:
            adjustment = record_adjustment(
                school=school,
                item_id=request.POST.get("item"),
                quantity=request.POST.get("quantity"),
                reason=request.POST.get("reason", ""),
                notes=request.POST.get("notes", ""),
                user=request.user,
            )
        except StockError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"Adjustment recorded: {adjustment.item.name} "
                f"{adjustment.quantity_label()} ({adjustment.reason}).",
            )

        if request.POST.get("return_to") == "kitchen":
            return redirect(
                reverse("module_erp:dashboard") + "?section=kitchen&tab=adjustments")

    return redirect(store_tab_url("adjustments"))


@login_required
def store_stock_issues(request):
    """Admin-only report of stock records a school should correct deliberately."""

    school = getattr(request.user, "school", None) or get_school(request.user)
    if not _can_manage_store(request.user):
        messages.error(request, "Only a school admin can open the stock issues report.")
        return redirect("store_dashboard")

    report = stock_issues(school) if school else {
        "negative": [], "fixed_asset_usage": [], "total": 0}

    return render(request, "results/store_stock_issues.html", {
        "report": report,
        "unit_choices": StoreItem._meta.get_field("unit").choices,
        "can_store": _can_open_store(request.user),
    })


from django.template.loader import render_to_string
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404
from django.db.models import Sum
from xhtml2pdf import pisa
import io

@login_required
def download_receipt_pdf(request, fee_id):
    school = get_school(request.user)
    fee = (
        get_object_or_404(Fee, id=fee_id, school=school)
        if school else get_object_or_404(Fee, id=fee_id)
    )

    # A transfer credit is not money received at this campus, so no receipt
    # exists for it. Block the PDF even when the URL is typed by hand; the
    # family keeps the transfer letter from the head office instead.
    if (fee.payment_method == "Transfer credit"
            or getattr(fee, "transfer_in_id", None)):
        return HttpResponse(
            "This payment is a transfer credit from the old campus. "
            "No receipt is issued for it.", status=403)

    from .audit import log_event, EVENT_TYPE_DOWNLOAD
    log_event(request.user, getattr(request.user, "school", None),
              "Downloaded fee receipt (PDF)",
              action_type=EVENT_TYPE_DOWNLOAD, module="accounts",
              model_name="Fee", object_id=fee_id, request=request)

    # Portal users may only download receipts they own: a parent for their
    # children's payments, a learner for their own. Office/accountant flows
    # are unchanged. This closes the generic receipt URL by id.
    if getattr(request.user, "role", "") in ("parent", "student"):
        from modules.payments.services import parent_owns_student

        if not (
            fee.received_by_id == request.user.id
            or parent_owns_student(request.user, fee.student)
        ):
            return HttpResponse("Forbidden", status=403)

    def _link_callback(uri, rel):
        from django.conf import settings
        import os
        if uri.startswith(settings.MEDIA_URL):
            return os.path.join(settings.MEDIA_ROOT, uri[len(settings.MEDIA_URL):])
        return uri

    html_string = render_to_string(
        "results/receipt_pdf.html",
        _receipt_context(fee)
    )

    result = io.BytesIO()
    pisa.CreatePDF(html_string, dest=result, link_callback=_link_callback)

    response = HttpResponse(result.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="receipt_{fee.id}.pdf"'
    return response


@login_required
def generate_receipt_pdf(request, pk):
    """Legacy URL alias → new-format receipt (school logo, term-scoped totals,
    automatic PAID IN FULL / PARTIAL stamp). Defined after the old reportlab
    version so this one wins for URL resolution."""
    return download_receipt_pdf(request, pk)


@login_required
def receipt_history(request):
    """The Receipt History table lives on the Fees Dashboard tab — send users
    there so every payment is visible and downloadable in one place."""
    params = [("tab", "receipt_history")]
    if request.GET.get("student"):
        params.append(("student", request.GET["student"]))
    if request.GET.get("class"):
        params.append(("class", request.GET["class"]))
    query = "&".join(f"{k}={v}" for k, v in params)
    return redirect(f"{reverse('accountant_dashboard')}?{query}")


from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.shortcuts import render
from django.db.models import Q

from results.models import Teacher, AuditLog, UserProfile

User = get_user_model()


_ROLE_LABELS = {
    "ceo": "CEO",
    "super_admin": "Super Admin",
    "superadmin": "Super Admin",
    "admin": "School Admin",
    "teacher": "Teacher",
    "student": "Student",
    "parent": "Parent",
    "user": "User",
}


@login_required
@require_perm("can_manage_accounts")
def account_management(request):

    from .avatars import avatar_url, person_photo_url
    from modules.funzone.rivals import rival_name

    school = request.user.school

    # =========================================================
    # 1. USERS (ONLY THIS SCHOOL)
    # FIX: must use UserProfile OR school field
    # =========================================================
    users_qs = User.objects.filter(
        Q(userprofile__school=school) |
        Q(school=school)
    )
    # PRIVACY: CEO / super-admin / global users are group-level accounts.
    # Their details belong in the Control Tower only, never in a school's
    # Account Management list (they may share a school FK from legacy data).
    users_qs = users_qs.exclude(is_superuser=True).exclude(
        role__in=["ceo", "super_admin", "superadmin", "global"]
    ).distinct()

    # =========================================================
    # 2. TEACHERS (ALWAYS INCLUDED)
    # =========================================================
    teachers_qs = Teacher.objects.filter(school=school)

    # =========================================================
    # 3. BUILD UNIFIED USER LIST
    # =========================================================
    all_users = []

    # --- SYSTEM USERS (admins, students, etc)
    for u in users_qs:

        profile = getattr(u, "userprofile", None)

        # Role comes from the User model — that is the field the whole
        # permission system reads. UserProfile.role is legacy and drifts
        # (e.g. every profile shows "student"); only fall back to it when
        # the User role is truly unset.
        role = "User"
        if hasattr(u, "role") and u.role:
            role = u.role
        elif profile and profile.role:
            role = profile.role

        # ❌ FILTER OUT CE0 / GLOBAL USERS if needed
        if role.lower() in ["ceo", "super_admin", "superadmin", "global"]:
            continue

        # ❌ ONLY USERS WITH SCHOOL
        if not getattr(profile, "school", None) and not getattr(u, "school", None):
            continue

        user_school = getattr(profile, "school", None) or getattr(u, "school", None)

        all_users.append({
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "role": role,
            "role_label": _ROLE_LABELS.get(role, role.title()),
            "school_name": user_school.name if user_school else "-",
            "last_login": u.last_login,
            # The person's own picture, never the viewer's.
            "avatar": avatar_url(u),
            # FunZone names its practice rival from this value, so the admin
            # can set it here instead of asking the staff member to edit
            # their own profile.
            "gender": u.gender,
            "rival": rival_name(u),
        })

    # --- TEACHERS
    # A teacher with a login is already in the system-user list. Avoid showing
    # the same person twice while still including roster-only teachers who
    # have no account yet.
    seen_user_ids = {entry["id"] for entry in all_users if entry["id"]}
    seen_emails = {
        (entry["email"] or "").strip().lower()
        for entry in all_users if entry["email"]
    }
    for t in teachers_qs:
        if t.user_id and t.user_id in seen_user_ids:
            continue
        if t.email and t.email.strip().lower() in seen_emails:
            continue
        all_users.append({
            "id": None,
            "username": t.full_name,
            "email": t.email,
            "role": "Teacher",
            "role_label": _ROLE_LABELS.get("Teacher", "Teacher"),
            "school_name": t.school.name if t.school else "-",
            "last_login": None,
            "avatar": person_photo_url(t),
            # Roster-only teachers have no login, so no FunZone rival.
            "gender": "",
            "rival": "",
        })

    # =========================================================
    # 4. LOGIN LOGS
    # =========================================================
    logs = AuditLog.objects.filter(
        school=school
    ).order_by("-timestamp")[:100]

    # Compact page metrics and role chips for the redesigned admin page.
    # Counts use the canonical role labels already built above, so they match
    # the table exactly (including teacher-only roster rows).
    role_totals = Counter(
        entry.get("role_label") or "User" for entry in all_users
    )
    role_breakdown = [
        {"label": label, "count": count}
        for label, count in role_totals.most_common()
    ]
    active_accounts = sum(1 for entry in all_users if entry["last_login"])

    # Real-time presence is read from the same ActiveSession heartbeat that
    # powers Control Tower, but scoped to this administrator's school only.
    from .presence import live_snapshot
    live = live_snapshot(school_id=school.pk, limit=100) if school else None

    # Standard 20-row page. Search/filter state is kept in the query string.
    q = (request.GET.get("q") or "").strip()
    if q:
        needle = q.lower()
        all_users = [
            entry for entry in all_users
            if needle in " ".join(str(entry.get(k) or "") for k in (
                "username", "email", "role", "role_label", "school_name"
            )).lower()
        ]
    total_users = len(all_users)
    users_page = Paginator(all_users, 20).get_page(request.GET.get("page"))

    return render(request, "results/account_management.html", {
        "users": users_page,
        "page_obj": users_page,
        "total_users": total_users,
        "q": q,
        "logs": logs,
        "live": live,
        "school": school,
        "role_breakdown": role_breakdown,
        "active_accounts": active_accounts,
        "admin_count": role_totals.get("School Admin", 0),
        "teacher_count": role_totals.get("Teacher", 0),
        "student_count": role_totals.get("Student", 0),
        "parent_count": role_totals.get("Parent", 0),
        "gender_choices": User.GENDERS,
    })


@login_required
@require_perm("can_manage_accounts")
def set_user_gender(request, user_id):
    """Set a school account's gender from Account Management.

    FunZone names its practice rival from this value (Rita for female, Morio
    otherwise), so a school admin can set it here instead of asking the staff
    member to open Edit profile. The account must belong to the admin's own
    school, and the choice is limited to the same values as the profile form.
    """
    school = request.user.school
    accounts = User.objects.filter(
        Q(userprofile__school=school) | Q(school=school)
    ).exclude(is_superuser=True).exclude(
        role__in=["ceo", "super_admin", "superadmin", "global"]
    ).distinct()
    account = get_object_or_404(accounts, pk=user_id)

    if request.method == "POST":
        gender = (request.POST.get("gender") or "").strip().lower()
        if gender not in dict(User.GENDERS):
            gender = ""
        account.gender = gender
        account.save(update_fields=["gender"])

        from modules.funzone.rivals import rival_name
        AuditLog.objects.create(
            user=request.user,
            school=school,
            action="Set FunZone rival",
            action_type="update",
            module="core",
            model_name="User",
            object_id=str(account.pk),
            action_details=(
                f"{account.username}: gender {gender or 'not set'} "
                f"(rival {rival_name(account)})"
            )[:255],
        )
        messages.success(
            request,
            f"{account.get_full_name() or account.username} now plays "
            f"against {rival_name(account)} in FunZone.",
        )

    return redirect("account_management")


@login_required
@require_perm("can_manage_accounts")
def school_activity_live(request):
    """School-scoped JSON heartbeat for Account Management → Login Activity.

    Never accepts a school id from the browser: the tenant comes from the
    signed-in administrator, so one school can never inspect another's staff.
    """
    from django.core.serializers.json import DjangoJSONEncoder

    from .presence import live_snapshot

    school = get_school(request.user)
    if school is None:
        return JsonResponse({
            "rows": [], "total_rows": 0, "online_users": 0,
            "offline_users": 0, "active_today": 0, "active_sessions": 0,
            "role_breakdown": [],
        })
    snapshot = live_snapshot(
        school_id=school.pk,
        role=request.GET.get("role", ""),
        status=request.GET.get("status", ""),
        query=request.GET.get("q", "").strip(),
        limit=100,
    )
    return JsonResponse(snapshot, encoder=DjangoJSONEncoder)


@login_required
def data_import(request):
    """School-scoped import centre and Excel upload handler."""
    if not (request.user.is_superuser or getattr(request.user, "role", None) == "admin"):
        return redirect("dashboard")
    if request.method != "POST":
        return render(request, "results/hr_data_import.html", {
            "formats": IMPORT_FORMATS,
        })

    data_type = request.POST.get("data_type", "")
    file_obj = request.FILES.get("file")

    if data_type not in IMPORT_FORMATS:
        messages.error(request, "Unknown data type selected.")
        return redirect("dashboard")
    if not file_obj:
        messages.error(request, "Please choose an Excel (.xlsx) file to upload.")
        return redirect("dashboard")
    if not file_obj.name.lower().endswith(".xlsx"):
        messages.error(request, "Only .xlsx files are supported — download a template first.")
        return redirect("dashboard")
    if request.user.school is None:
        messages.error(request, "Your account is not linked to a school.")
        return redirect("dashboard")

    try:
        result = import_workbook(request.user.school, request.user, data_type, file_obj)
    except Exception as exc:
        messages.error(request, f"Could not read the file: {exc}")
        return redirect("dashboard")

    return render(request, "results/data_import_result.html", {
        "result": result,
        "formats": IMPORT_FORMATS,
    })


@login_required
def data_import_template(request, data_type):
    """Download a ready-to-fill .xlsx template for one data type."""
    if data_type not in IMPORT_FORMATS:
        raise Http404("Unknown data type")
    wb = make_template(data_type)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="template_{data_type}.xlsx"'
    return resp


from django.db.models import Count
from django.db.models.functions import TruncMonth
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required

from .models import DisciplineRecord, Student


@login_required
def discipline_management(request):

    school = request.user.school

    # =====================================================
    # HANDLE STATUS UPDATE (OPEN / CLOSED)
    # =====================================================
    if request.method == "POST" and request.POST.get("action") == "update_status":

        record = get_object_or_404(
            DisciplineRecord,
            id=request.POST.get("record_id"),
            school=school
        )

        record.status = request.POST.get("status")
        record.save()

        return redirect("discipline_management")

    # =====================================================
    # CREATE DISCIPLINE CASE
    # =====================================================
    if request.method == "POST" and request.POST.get("action") == "create_case":

        DisciplineRecord.objects.create(
            school=school,
            student_id=request.POST.get("student"),
            incident_date=request.POST.get("incident_date"),
            offence=request.POST.get("offence"),
            description=request.POST.get("description"),
            severity=request.POST.get("severity"),
            action_taken=request.POST.get("action_taken"),
            reported_by=request.user.username,
            parent_contacted=request.POST.get("parent_contacted") == "on",
            follow_up_required=request.POST.get("follow_up_required") == "on",
        )

        return redirect("discipline_management")

    # =====================================================
    # FILTER BY CLASS
    # =====================================================
    class_id = request.GET.get("class_id")

    records = DisciplineRecord.objects.filter(
        school=school
    ).select_related(
        "student",
        "student__student_class"
    )

    if class_id:
        records = records.filter(student__student_class_id=class_id)

    records = records.order_by("-incident_date")

    # students (for dropdown)
    students = Student.objects.filter(school=school).select_related("student_class")

    # =====================================================
    # SUMMARY CARDS
    # =====================================================
    total_cases = records.count()
    open_cases = records.filter(status="Open").count()
    closed_cases = records.filter(status="Closed").count()
    major_cases = records.filter(severity="Major").count()

    # =====================================================
    # ANALYTICS
    # =====================================================
    common_offences = (
        records.values("offence")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    top_students = (
        records.values("student__name")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    class_cases = (
        records.values("student__student_class__name")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    # =====================================================
    # MONTHLY TREND
    # =====================================================
    trend = (
        records.annotate(month=TruncMonth("incident_date"))
        .values("month")
        .annotate(total=Count("id"))
        .order_by("month")
    )

    trend_months = [
        t["month"].strftime("%b %Y") for t in trend if t["month"]
    ]

    trend_totals = [
        t["total"] for t in trend
    ]

    # =====================================================
    # CONTEXT
    # =====================================================
    return render(request, "results/discipline_management.html", {

        "students": students,
        "records": records,

        "total_cases": total_cases,
        "open_cases": open_cases,
        "closed_cases": closed_cases,
        "major_cases": major_cases,

        "common_offences": common_offences,
        "top_students": top_students,
        "class_cases": class_cases,

        "trend_months": trend_months,
        "trend_totals": trend_totals,
    })



@login_required
def update_discipline_status(request, pk):

    record = get_object_or_404(
        DisciplineRecord,
        id=pk,
        school=request.user.school
    )

    if request.method == "POST":
        record.status = request.POST.get("status")
        record.save()

    return redirect("discipline_management")


@login_required
def discipline_pdf(request):

    school = request.user.school
    class_id = request.GET.get("class_id")

    records = DisciplineRecord.objects.filter(school=school).select_related(
        "student", "student__student_class"
    )

    if class_id:
        records = records.filter(student__student_class_id=class_id)

    records = records.order_by("-incident_date")

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="discipline_report.pdf"'

    doc = SimpleDocTemplate(response)

    styles = getSampleStyleSheet()
    elements = []

    elements.append(Paragraph("Discipline Report", styles["Title"]))
    elements.append(Spacer(1, 12))

    data = [["Date", "Student", "Class", "Offence", "Severity", "Status"]]

    for r in records:
        data.append([
            str(r.incident_date),
            r.student.name,
            r.student.student_class.name,
            r.offence,
            r.severity,
            r.status,
        ])

    table = Table(data)

    table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.grey),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("GRID", (0,0), (-1,-1), 0.5, colors.black),
        ("PADDING", (0,0), (-1,-1), 5),
    ]))

    elements.append(table)

    doc.build(elements)

    return response

# =========================================================
# API: RESET USER PASSWORD (SCHOOL ADMIN ONLY)
# =========================================================
from django.http import JsonResponse
from django.views.decorators.http import require_POST


@login_required
@require_POST
def api_reset_user_password(request, user_id):

    profile = getattr(request.user, "userprofile", None)
    admin_school = getattr(request.user, "school", None) or getattr(profile, "school", None)
    profile_role = getattr(profile, "role", "") or ""
    user_role = getattr(request.user, "role", "") or ""

    is_school_admin = (
        profile_role.lower() == "admin"
        or user_role.lower() == "admin"
    )

    if not is_school_admin or admin_school is None:
        return JsonResponse(
            {"success": False, "error": "Only school admins can reset passwords."},
            status=403,
        )

    try:
        target = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        return JsonResponse(
            {"success": False, "error": "User not found."},
            status=404,
        )

    target_profile = getattr(target, "userprofile", None)
    target_school = getattr(target_profile, "school", None) or getattr(target, "school", None)

    if target_school != admin_school:
        return JsonResponse(
            {"success": False, "error": "You can only reset passwords for users in your school."},
            status=403,
        )

    new_password = (request.POST.get("new_password") or "").strip()
    confirm_password = (request.POST.get("confirm_password") or "").strip()

    if not new_password or not confirm_password:
        return JsonResponse(
            {"success": False, "error": "Both password fields are required."},
            status=400,
        )

    if new_password != confirm_password:
        return JsonResponse(
            {"success": False, "error": "Passwords do not match."},
            status=400,
        )

    if len(new_password) < 6:
        return JsonResponse(
            {"success": False, "error": "Password must be at least 6 characters."},
            status=400,
        )

    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError as DjangoValidationError

    try:
        validate_password(new_password, user=target)
    except DjangoValidationError as exc:
        return JsonResponse(
            {"success": False, "error": " ".join(exc.messages)},
            status=400,
        )

    target.set_password(new_password)
    target.must_change_password = True
    target.save(update_fields=["password", "must_change_password"])

    x_forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    ip = x_forwarded.split(",")[0] if x_forwarded else request.META.get("REMOTE_ADDR")

    AuditLog.objects.create(
        user=request.user,
        school=admin_school,
        action="Reset password",
        action_type="password_reset",
        action_details=f"Reset password for user: {target.username}",
        model_name="User",
        object_id=str(target.id),
        ip_address=ip,
    )

    return JsonResponse({"success": True, "message": f"Password reset for {target.username}."})


# ═══════════════════════════════════════════════════════════════════════
# MODULE 1 — ASSET MANAGEMENT VIEWS
# Assets now live inside the merged "ERP & Operations" module. The old
# dashboard URL 302s into its Assets section; every POST endpoint below is
# unchanged and only redirects to its matching tab afterwards.
# ═══════════════════════════════════════════════════════════════════════

def _erp_assets(tab="register"):
    """Canonical URL for the Assets section of ERP & Operations."""
    return f"{reverse('module_erp:dashboard')}?section=assets&tab={tab}"


@login_required
@require_perm("can_manage_assets")
def asset_dashboard(request):
    """Legacy entry point — Asset Management is now part of ERP & Operations."""
    return redirect(_erp_assets())


@login_required
def add_asset(request):
    if request.method != "POST":
        return redirect(_erp_assets())
    school = get_school(request.user)
    Asset.objects.create(
        school=school,
        asset_id=request.POST.get("asset_id", "").strip(),
        name=request.POST.get("name", "").strip(),
        category=request.POST.get("category", "other"),
        serial_number=request.POST.get("serial_number", "").strip() or None,
        location=request.POST.get("location", "").strip() or None,
        purchase_date=request.POST.get("purchase_date") or None,
        purchase_cost=float(request.POST.get("purchase_cost", 0) or 0),
        current_value=float(request.POST.get("current_value", 0) or 0),
        description=request.POST.get("description", "").strip() or None,
    )
    messages.success(request, "Asset added successfully.")
    return redirect(_erp_assets())


@login_required
def edit_asset(request, pk):
    if request.method != "POST":
        return redirect(_erp_assets())
    school = get_school(request.user)
    asset = get_object_or_404(Asset, pk=pk, school=school)
    asset.asset_id      = request.POST.get("asset_id", asset.asset_id).strip()
    asset.name          = request.POST.get("name", asset.name).strip()
    asset.category      = request.POST.get("category", asset.category)
    asset.serial_number = request.POST.get("serial_number", "").strip() or None
    asset.location      = request.POST.get("location", "").strip() or None
    asset.purchase_cost = float(request.POST.get("purchase_cost", 0) or 0)
    asset.current_value = float(request.POST.get("current_value", 0) or 0)
    asset.status        = request.POST.get("status", asset.status)
    asset.save()
    messages.success(request, f"Asset '{asset.name}' updated.")
    return redirect(_erp_assets())


@login_required
def delete_asset(request, pk):
    if request.method != "POST":
        return redirect(_erp_assets())
    school = get_school(request.user)
    asset = get_object_or_404(Asset, pk=pk, school=school)
    asset.delete()
    messages.success(request, "Asset deleted.")
    return redirect(_erp_assets())


@login_required
def assign_asset(request, pk):
    if request.method != "POST":
        return redirect(_erp_assets())
    school = get_school(request.user)
    asset = get_object_or_404(Asset, pk=pk, school=school)
    AssetAssignment.objects.create(
        asset=asset,
        assigned_to_name=request.POST.get("assigned_to_name", "").strip(),
        date_assigned=request.POST.get("date_assigned"),
        expected_return_date=request.POST.get("expected_return_date") or None,
        notes=request.POST.get("notes", "").strip() or None,
    )
    asset.status = "assigned"
    asset.save()
    messages.success(request, f"'{asset.name}' assigned successfully.")
    return redirect(_erp_assets("assignments"))


@login_required
def return_asset(request, pk):
    if request.method != "POST":
        return redirect(_erp_assets())
    import datetime
    school = get_school(request.user)
    asset = get_object_or_404(Asset, pk=pk, school=school)
    # Mark latest active assignment returned
    asgn = AssetAssignment.objects.filter(asset=asset, returned_date__isnull=True).order_by("-date_assigned").first()
    if asgn:
        asgn.returned_date = datetime.date.today()
        asgn.save()
    asset.status = "available"
    asset.save()
    messages.success(request, f"'{asset.name}' marked as returned.")
    return redirect(_erp_assets("assignments"))


@login_required
def add_maintenance(request, pk):
    if request.method != "POST":
        return redirect(_erp_assets())
    school = get_school(request.user)
    asset = get_object_or_404(Asset, pk=pk, school=school)
    MaintenanceSchedule.objects.create(
        asset=asset,
        maintenance_type=request.POST.get("maintenance_type", "").strip(),
        scheduled_date=request.POST.get("scheduled_date"),
        technician=request.POST.get("technician", "").strip() or None,
        cost=float(request.POST.get("cost", 0) or 0),
        notes=request.POST.get("notes", "").strip() or None,
        status="scheduled",
    )
    asset.status = "under_maintenance"
    asset.save()
    messages.success(request, f"Maintenance scheduled for '{asset.name}'.")
    return redirect(_erp_assets("maintenance"))


@login_required
def complete_maintenance(request, pk):
    if request.method != "POST":
        return redirect(_erp_assets())
    import datetime
    school = get_school(request.user)
    m = get_object_or_404(MaintenanceSchedule, pk=pk, asset__school=school)
    m.status         = "completed"
    m.completed_date = datetime.date.today()
    m.save()
    # Return asset to available
    m.asset.status = "available"
    m.asset.save()
    messages.success(request, "Maintenance marked as completed.")
    return redirect(_erp_assets("maintenance"))


# ═══════════════════════════════════════════════════════════════════════
# MODULE 1 — HR & PAYROLL VIEWS
#
# How the module is wired, end to end:
#
#   1. Staff registry (`StaffRecord`) is the single source of people. It is
#      school-scoped and is kept in sync with school teachers, so a teacher
#      added elsewhere appears here without a second data-entry step.
#   2. A `Contract` holds the employment terms and the contractual basic
#      salary. Contracts drive the payroll snapshot and the leave/HR tables.
#   3. `PayrollRun` is a monthly batch (for example "2026 May"). Creating a
#      run snapshots every staff member's active-contract basic salary into
#      a `PayrollRecord`; allowances, statutory deductions and loans are then
#      entered per record (the system stores what HR enters; it does not
#      calculate Kenyan PAYE/NHIF/NSSF rates itself).
#   4. `PayrollRecord.calculate_and_save()` is the only place gross,
#      deductions and net are derived: gross = basic + allowances,
#      deductions = NHIF + NSSF + PAYE + SACCO + other, net = gross - deductions.
#   5. Closing a run locks its records. Payslips are read-only snapshots;
#      marking a record paid sets `is_paid`/`paid_at` and drives the paid vs
#      pending counters on the dashboard and reports.
#   6. Around payroll sit leave requests (approval can mark attendance and
#      warn about timetable cover), salary advances (pending → approved →
#      repaid), departments, performance reviews and biometric scans.
#
# All money is school-scoped. Every view here is guarded by `can_manage_hr`
# except payslip_view, which also lets an employee read only their own slip.
# ═══════════════════════════════════════════════════════════════════════

@login_required
@require_perm("can_manage_hr")
def hr_set_payroll_number(request, staff_id):
    """Assign or clear an employee's payroll number from HR & Payroll.

    The payroll number is the single reference used by contracts, payslips,
    advances and the teacher/staff profile. It is stored on the staff record,
    so writing it here reflects immediately on Teachers & Staff and on the
    teacher detail page.
    """
    from django.http import HttpResponseNotAllowed

    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to your account.")
        return redirect("hr_dashboard")

    staff = get_object_or_404(StaffRecord, pk=staff_id, school=school)
    number = (request.POST.get("payroll_number") or "").strip()

    if len(number) > 30:
        messages.error(request, "A payroll number can be at most 30 characters.")
    elif number and StaffRecord.objects.filter(
        school=school, payroll_number__iexact=number,
    ).exclude(pk=staff.pk).exists():
        messages.error(
            request,
            f"Payroll number '{number}' is already assigned to another employee.",
        )
    else:
        staff.payroll_number = number or None
        staff.save(update_fields=["payroll_number"])
        AuditLog.objects.create(
            user=request.user,
            school=school,
            action="Updated payroll number",
            action_type="edit",
            action_details=(
                f"Payroll number for {staff.name}: {number or '(cleared)'}"
            ),
            model_name="StaffRecord",
            object_id=str(staff.pk),
        )
        messages.success(
            request,
            f"Payroll number {'saved for ' + staff.name if number else 'cleared for ' + staff.name}.",
        )

    target = request.POST.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return redirect(target)
    return redirect(reverse("hr_workspace_slug", args=["payroll-centre"]))


@login_required
@require_perm("can_manage_hr")
def hr_dashboard(request):
    import calendar as cal

    from .models import (
        User as _User, StaffRecord, contracts_without_completed_exit,
        staff_without_completed_exit, staff_without_ended_contracts,
        sync_teachers_to_staff,
    )
    school = get_school(request.user)

    # Counts first (on the full querysets), then the tables are capped so a
    # school with years of history still renders this page instantly. The
    # dashboard is a summary; each full register has its own page.
    HR_TABLE_LIMIT = 15

    contracts_qs = Contract.objects.filter(
        school=school).select_related("user").order_by("-created_at")
    leave_qs = LeaveRequest.objects.filter(
        school=school).select_related("user", "approved_by").order_by("-created_at")
    payroll_qs = PayrollRecord.objects.filter(
        school=school).select_related("user").order_by("-year", "-month")

    active_contracts = contracts_without_completed_exit(school).count()
    pending_leaves = leave_qs.filter(status="pending").count()

    contracts = list(contracts_qs[:HR_TABLE_LIMIT])
    leave_requests = list(leave_qs[:HR_TABLE_LIMIT])
    payroll_records = list(payroll_qs[:HR_TABLE_LIMIT])
    contracts_total = contracts_qs.count()
    leave_total = leave_qs.count()
    payroll_total = payroll_qs.count()

    now = timezone.now()
    # Use this month when it has payslips, otherwise the most recent period
    # that does: an empty November must not hide September's payroll.
    latest_period = (
        PayrollRecord.objects.filter(school=school)
        .order_by("-year", "-month")
        .values_list("year", "month")
        .first()
    )
    period_year, period_month = (
        latest_period if latest_period else (now.year, now.month)
    )
    payroll_period_label = f"{cal.month_name[period_month]} {period_year}"
    # One aggregate instead of loading every record of the month into Python.
    payroll_month_qs = PayrollRecord.objects.filter(
        school=school, month=period_month, year=period_year,
    )
    payroll_month_totals = payroll_month_qs.aggregate(
        net=Sum("net_salary"),
        gross=Sum("gross_salary"),
        deductions=Sum("total_deductions"),
    )
    payroll_this_month = payroll_month_totals["net"] or Decimal("0")
    payroll_month_count = payroll_month_qs.count()
    payroll_month_paid = payroll_month_qs.filter(is_paid=True).count()
    payroll_month_pending = max(payroll_month_count - payroll_month_paid, 0)
    payroll_paid_pct = round(
        payroll_month_paid / payroll_month_count * 100, 1,
    ) if payroll_month_count else 0

    # Staff users — those with a contract or Teacher/SchoolAdmin in this school
    # Teachers are staff automatically: keep the registry in sync so the
    # contract / leave / payroll dropdowns list every staff member.
    # (Bulk: 2 queries regardless of staff count — see sync_teachers_to_staff.)
    if school is not None:
        sync_teachers_to_staff(school)

    all_staff_records = StaffRecord.objects.filter(
        school=school
    ).select_related("teacher__user").order_by("name")

    # TSC / payroll numbers resolved once here so the HR tables never touch
    # reverse one-to-ones in templates (missing records would 500).
    staff_by_user = {sr.user_id: sr for sr in all_staff_records if sr.user_id}
    # Completed leavers stay in historical tables, but are not offered for
    # new contracts, leave, advances or payslips.
    staff_records = staff_without_completed_exit(school).select_related(
        "teacher__user"
    ).order_by("name")
    # Staff whose contract has ended are not offered for a new contract or
    # payslip, using the same rule as add_contract and generate_payroll.
    # Resolved in one query so the list does not cost two queries per staff.
    contract_staff_records = staff_without_ended_contracts(
        school, staff_records,
    )
    payroll_staff_records = contract_staff_records

    def _attach_numbers(rows):
        for row in rows:
            sr = staff_by_user.get(row.user_id)
            row.payroll_number = sr.payroll_number if sr else None
            row.tsc_number = (
                sr.teacher.tsc_number if sr and sr.teacher_id else None
            )

    _attach_numbers(contracts)
    _attach_numbers(leave_requests)
    _attach_numbers(payroll_records)

    # Everyone who can be a department head: payroll contracts, school
    # admins, and staff records that carry a login of their own.
    staff_users = (
        _User.objects.filter(contracts__school=school).distinct()
        | _User.objects.filter(schooladmin__school=school).distinct()
        | _User.objects.filter(
            staff_record__school=school, staff_record__user__isnull=False,
        ).distinct()
    )
    staff_users = staff_users.order_by("first_name", "username")
    staff_user_choices = list(staff_users)  # evaluate once, reused by 3 modals

    months = [(i, cal.month_name[i]) for i in range(1, 13)]

    # Suggestions & Feedback inbox headline (real counts, one query set).
    try:
        from . import hr_feedback as _fb
        feedback_stats = _fb.hr_inbox_stats(school) if school is not None else None
    except Exception:
        feedback_stats = None

    from .models import (
        BiometricScan,
        PayrollRun,
        SalaryAdvance,
        StaffDepartment,
    )

    advances = list(
        SalaryAdvance.objects.filter(school=school)
        .select_related("user").order_by("-requested_at", "-id")[:50]
    )
    pending_advances = [row for row in advances if row.status == "pending"]
    approved_advances = [row for row in advances if row.status == "approved"]
    pending_advance_total = sum(
        (row.amount for row in pending_advances), Decimal("0"),
    )

    departments = list(
        StaffDepartment.objects.filter(school=school)
        .select_related("head")
        .annotate(staff_count=Count("staff_members", distinct=True))
        .order_by("name")
    )
    role_labels = dict(staff_records.model.ROLE_CHOICES)
    role_breakdown = [
        {
            "label": role_labels.get(row["role"], row["role"] or "Unassigned"),
            "count": row["count"],
        }
        for row in staff_records.values("role").annotate(
            count=Count("id"),
        ).order_by("-count", "role")[:6]
    ]
    role_total = sum(row["count"] for row in role_breakdown) or 1
    for row in role_breakdown:
        row["pct"] = round(row["count"] / role_total * 100)

    department_breakdown = [
        {
            "label": row["department"] or "Unassigned",
            "count": row["count"],
        }
        for row in contracts_without_completed_exit(school)
        .values("department")
        .annotate(count=Count("id")).order_by("-count", "department")[:6]
    ]
    department_total = sum(row["count"] for row in department_breakdown) or 1
    for row in department_breakdown:
        row["pct"] = round(row["count"] / department_total * 100)
    pending_leave_list = [
        row for row in leave_requests if row.status == "pending"
    ][:5]
    latest_run = PayrollRun.objects.filter(school=school).order_by(
        "-start_date", "-id",
    ).first()
    payroll_run_open_count = PayrollRun.objects.filter(
        school=school, is_closed=False).count()
    payroll_run_closed_count = PayrollRun.objects.filter(
        school=school, is_closed=True).count()

    # Figures for the "Current payroll run" card and the run register. These
    # are derived from the linked payslips so the dashboard never disagrees
    # with the run detail page.
    latest_run_record_count = 0
    latest_run_paid_count = 0
    latest_run_pending_count = 0
    latest_run_net = Decimal("0")
    latest_run_gross = Decimal("0")
    latest_run_paid_pct = 0
    if latest_run is not None:
        latest_run_qs = PayrollRecord.objects.filter(
            school=school, payroll_run=latest_run,
        )
        latest_run_totals = latest_run_qs.aggregate(
            net=Sum("net_salary"), gross=Sum("gross_salary"),
        )
        latest_run_net = latest_run_totals["net"] or Decimal("0")
        latest_run_gross = latest_run_totals["gross"] or Decimal("0")
        latest_run_record_count = latest_run_qs.count()
        latest_run_paid_count = latest_run_qs.filter(is_paid=True).count()
        latest_run_pending_count = max(
            latest_run_record_count - latest_run_paid_count, 0,
        )
        if latest_run_record_count:
            latest_run_paid_pct = round(
                latest_run_paid_count / latest_run_record_count * 100, 1,
            )

    biometric_page = Paginator(
        BiometricScan.objects.filter(school=school).select_related("user"), 8
    ).get_page(request.GET.get("scan_page"))

    return render(request, "results/hr_dashboard.html", {
        "contracts":          contracts,
        "contracts_total":    contracts_total,
        "leave_requests":     leave_requests,
        "leave_total":        leave_total,
        "payroll_records":    payroll_records,
        "payroll_total":      payroll_total,
        "table_limit":        HR_TABLE_LIMIT,
        "total_staff":        staff_records.count(),
        "active_contracts":   active_contracts,
        "pending_leaves":     pending_leaves,
        "staff_records":      staff_records,
        "contract_staff_records": contract_staff_records,
        "payroll_staff_records": payroll_staff_records,
        "payroll_this_month": payroll_this_month,
        "payroll_month_gross": payroll_month_totals["gross"] or Decimal("0"),
        "payroll_month_deductions": (
            payroll_month_totals["deductions"] or Decimal("0")
        ),
        "payroll_month_count": payroll_month_count,
        "payroll_month_paid": payroll_month_paid,
        "payroll_month_pending": payroll_month_pending,
        "payroll_paid_pct":   payroll_paid_pct,
        "staff_users":        staff_users,
        "months":             months,
        "current_month_name": cal.month_name[now.month],
        "current_year":       now.year,
        "payroll_period_label": payroll_period_label,
        # Advanced sidebar additions
        "payroll_runs":       PayrollRun.objects.filter(school=school),
        "payroll_run_count":  payroll_run_open_count + payroll_run_closed_count,
        "payroll_run_open_count": payroll_run_open_count,
        "payroll_run_closed_count": payroll_run_closed_count,
        "latest_run":         latest_run,
        "latest_run_record_count": latest_run_record_count,
        "latest_run_paid_count": latest_run_paid_count,
        "latest_run_pending_count": latest_run_pending_count,
        "latest_run_net":     latest_run_net,
        "latest_run_gross":   latest_run_gross,
        "latest_run_paid_pct": latest_run_paid_pct,
        "advances":           advances,
        "pending_advances":   pending_advances[:5],
        "pending_advance_count": len(pending_advances),
        "pending_advance_total": pending_advance_total,
        "approved_advance_count": len(approved_advances),
        "departments":        departments,
        "department_count":   len(departments),
        "role_breakdown":     role_breakdown,
        "department_breakdown": department_breakdown,
        "pending_leave_list": pending_leave_list,
        "biometric_page":     biometric_page,
        "biometric_scans":    biometric_page.object_list,
        "staff_user_choices": staff_user_choices,
        "payroll_run_form_open": request.GET.get("new_run") == "1",
        "feedback_stats": feedback_stats,
    })


# ── HR & Payroll: exit requests (moved here from ERP & Operations > People) ──

def _hr_exits_redirect():
    return redirect(reverse("hr_workspace_slug", args=["exits"]))


@login_required
@require_perm("can_manage_hr")
def hr_exit_add(request):
    """Submit an exit request from the HR workspace."""
    from modules.erp.models import ExitRequest

    school = get_school(request.user)
    if request.method != "POST":
        return _hr_exits_redirect()
    # HR's staff registry (StaffRecord) is the people list the payroll and
    # contract pages use; the legacy Staff table is empty, so reading it here
    # left the Employee dropdown with nothing to choose.
    from .models import staff_without_completed_exit

    staff = staff_without_completed_exit(school).filter(
        pk=request.POST.get("staff_id") or 0
    ).first()
    exit_type = request.POST.get("exit_type", "")
    wanted = request.POST.get("requested_exit_date") or ""
    if not staff or exit_type not in dict(ExitRequest.EXIT_TYPE_CHOICES) or not wanted:
        messages.error(request, "Choose the employee, the exit type and the exit date.")
        return _hr_exits_redirect()
    ExitRequest.objects.create(
        school=school,
        staff=staff,
        exit_type=exit_type,
        requested_exit_date=wanted,
        reason=request.POST.get("reason", ""),
        status="submitted",
    )
    messages.success(
        request,
        f"Exit request submitted for {staff.name}.",
    )
    return _hr_exits_redirect()


@login_required
@require_perm("can_manage_hr")
def hr_exit_approve(request, pk):
    """Approve a staff exit (CSRF-protected POST only)."""
    from modules.erp.models import ExitRequest

    school = get_school(request.user)
    exit_req = get_object_or_404(ExitRequest, pk=pk)
    if school is not None and exit_req.school_id != school.id:
        raise Http404("Exit request not found")
    if request.method == "POST":
        exit_req.status = "approved"
        exit_req.approved_by = request.user
        exit_req.exit_interview_notes = request.POST.get("exit_interview_notes", "")
        exit_req.save()
        messages.success(request, "Exit request approved.")
    return _hr_exits_redirect()


@login_required
@require_perm("can_manage_hr")
def hr_exit_complete(request, pk):
    """Close an exit once clearance is done."""
    from modules.erp.models import ExitRequest

    school = get_school(request.user)
    exit_req = get_object_or_404(ExitRequest, pk=pk)
    if school is not None and exit_req.school_id != school.id:
        raise Http404("Exit request not found")
    if request.method == "POST":
        from django.db import transaction
        from .models import end_contracts_for_exit

        with transaction.atomic():
            exit_req.status = "completed"
            exit_req.clearance_completed = True
            exit_req.save(update_fields=["status", "clearance_completed"])
            end_contracts_for_exit(exit_req)
        messages.success(request, "Exit process completed.")
    return _hr_exits_redirect()


# ── HR & Payroll: performance reviews (moved here from ERP & Operations) ──

@login_required
@require_perm("can_manage_hr")
def hr_performance_reviews(request):
    """Staff performance reviews — an HR & Payroll responsibility."""
    from modules.erp.models import StaffPerformanceReview
    from .models import StaffRecord

    school = get_school(request.user)
    base = StaffPerformanceReview.objects.select_related(
        "staff", "reviewed_by")
    if school is not None:
        base = base.filter(school=school)

    q = request.GET.get("q", "").strip()
    rating = request.GET.get("rating", "").strip()
    rows = base
    if q:
        rows = rows.filter(
            Q(staff__name__icontains=q)
            | Q(staff__email__icontains=q)
            | Q(review_period__icontains=q)
        )
    if rating.isdigit():
        rows = rows.filter(overall_rating=int(rating))

    staff_list = StaffRecord.objects.all()
    if school is not None:
        staff_list = staff_list.filter(school=school)

    return render(request, "results/hr_performance_reviews.html", {
        "reviews": rows.order_by("-review_date")[:100],
        "staff_list": staff_list.select_related("user").order_by(
            "name", "role"),
        "stats": {
            "total": base.count(),
            "average": round(base.aggregate(a=Avg("overall_rating"))["a"] or 0, 1),
            "awaiting": base.filter(staff_acknowledged=False).count(),
            "acknowledged": base.filter(staff_acknowledged=True).count(),
        },
        "filters": {"q": q, "rating": rating},
        "rating_choices": StaffPerformanceReview.RATING_CHOICES,
    })


@login_required
@require_perm("can_manage_hr")
def hr_review_add(request):
    if request.method != "POST":
        return redirect("hr_performance_reviews")
    from modules.erp.models import StaffPerformanceReview
    from .models import StaffRecord

    school = get_school(request.user)
    staff_qs = StaffRecord.objects.all()
    if school is not None:
        staff_qs = staff_qs.filter(school=school)
    staff = get_object_or_404(
        staff_qs, pk=request.POST.get("staff_id"),
    )
    StaffPerformanceReview.objects.create(
        school=school or staff.school,
        staff=staff,
        review_period=(request.POST.get("review_period") or "").strip(),
        overall_rating=int(request.POST.get("overall_rating", 3)),
        teaching_quality=request.POST.get("teaching_quality") or None,
        punctuality=request.POST.get("punctuality") or None,
        teamwork=request.POST.get("teamwork") or None,
        communication=request.POST.get("communication") or None,
        strengths=request.POST.get("strengths", ""),
        areas_for_improvement=request.POST.get("areas_for_improvement", ""),
        goals_next_period=request.POST.get("goals_next_period", ""),
        reviewer_comments=request.POST.get("reviewer_comments", ""),
        reviewed_by=request.user,
        review_date=request.POST.get("review_date") or timezone.localdate(),
    )
    messages.success(
        request,
        f"Performance review added for {staff.name}.",
    )
    return redirect("hr_performance_reviews")


@login_required
@require_perm("can_manage_hr")
def hr_review_edit(request, pk):
    from modules.erp.models import StaffPerformanceReview

    school = get_school(request.user)
    review = get_object_or_404(StaffPerformanceReview, pk=pk)
    if school is not None and review.school_id != school.pk:
        return HttpResponseForbidden()
    if request.method == "POST":
        review.overall_rating = int(request.POST.get("overall_rating", review.overall_rating))
        review.strengths = request.POST.get("strengths", "")
        review.areas_for_improvement = request.POST.get("areas_for_improvement", "")
        review.goals_next_period = request.POST.get("goals_next_period", "")
        review.reviewer_comments = request.POST.get("reviewer_comments", "")
        review.staff_acknowledged = request.POST.get("staff_acknowledged") == "on"
        review.save()
        messages.success(request, "Review updated.")
    return redirect("hr_performance_reviews")


@login_required
@require_perm("can_manage_hr")
def hr_review_delete(request, pk):
    from modules.erp.models import StaffPerformanceReview

    school = get_school(request.user)
    review = get_object_or_404(StaffPerformanceReview, pk=pk)
    if school is not None and review.school_id != school.pk:
        return HttpResponseForbidden()
    if request.method == "POST":
        review.delete()
        messages.success(request, "Review deleted.")
    return redirect("hr_performance_reviews")


@login_required
@require_perm("can_manage_hr")
def add_contract(request):
    if request.method != "POST":
        return redirect("hr_dashboard")
    from .models import (
        resolve_staff_user, staff_has_ended_contract,
        staff_without_completed_exit,
    )
    school = get_school(request.user)
    staff_id = request.POST.get("staff_id") or request.POST.get("user_id")
    staff = get_object_or_404(
        staff_without_completed_exit(school), pk=staff_id)
    user = resolve_staff_user(staff)
    if staff_has_ended_contract(school, staff, user):
        raise Http404("This staff member's contract has ended.")
    Contract.objects.create(
        user=user,
        school=school,
        contract_type=request.POST.get("contract_type", "permanent"),
        start_date=request.POST.get("start_date"),
        end_date=request.POST.get("end_date") or None,
        basic_salary=float(request.POST.get("basic_salary", 0) or 0),
        job_title=request.POST.get("job_title", "").strip() or None,
        department=request.POST.get("department", "").strip() or None,
        kra_pin=request.POST.get("kra_pin", "").strip() or None,
        nhif_number=request.POST.get("nhif_number", "").strip() or None,
        nssf_number=request.POST.get("nssf_number", "").strip() or None,
        bank_name=request.POST.get("bank_name", "").strip() or None,
        bank_account=request.POST.get("bank_account", "").strip() or None,
        notes=request.POST.get("notes", "").strip() or None,
    )
    messages.success(request, "Contract saved.")
    return redirect("hr_dashboard")


@login_required
@require_perm("can_manage_hr")
def add_leave_request(request):
    if request.method != "POST":
        return redirect("hr_dashboard")
    from .models import StaffRecord, resolve_staff_user
    import datetime
    school = get_school(request.user)
    staff_id = request.POST.get("staff_id") or request.POST.get("user_id")
    staff = get_object_or_404(StaffRecord, pk=staff_id, school=school)
    user = resolve_staff_user(staff)
    start = datetime.date.fromisoformat(request.POST.get("start_date"))
    end   = datetime.date.fromisoformat(request.POST.get("end_date"))
    days  = max((end - start).days + 1, 1)
    LeaveRequest.objects.create(
        user=user,
        school=school,
        leave_type=request.POST.get("leave_type", "annual"),
        start_date=start,
        end_date=end,
        days_count=days,
        reason=request.POST.get("reason", "").strip(),
    )
    messages.success(request, "Leave request submitted.")
    return redirect("hr_dashboard")


def _hr_return_url(request, default="hr_dashboard"):
    """Where a leave decision goes back to: the page that sent it.

    The HR workspace approves inside its Leave Management tab; the classic HR
    dashboard keeps its own page. Only local paths are followed.
    """
    nxt = (request.POST.get("next") or "").strip()
    if nxt.startswith("/") and not nxt.startswith("//"):
        return nxt
    return default


@login_required
@require_perm("can_manage_hr")
def approve_leave(request, pk):
    if request.method != "POST":
        return redirect("hr_dashboard")
    school = get_school(request.user)
    lr = get_object_or_404(LeaveRequest, pk=pk, school=school)
    lr.status      = "approved"
    lr.approved_by = request.user
    lr.save()
    # Attendance hand-off + cover advisory (approval only, never on submit).
    from .hr_leave import on_leave_approved
    try:
        leave_summary = on_leave_approved(lr, request.user, request)
    except Exception:
        leave_summary = {}
    if leave_summary.get("attendance_rows_updated"):
        messages.success(
            request,
            f"{leave_summary['attendance_rows_updated']} attendance mark(s) "
            f"set to Off-Duty for the approved dates.",
        )
    if leave_summary.get("lessons_affected"):
        messages.info(
            request,
            f"{leave_summary['lessons_affected']} timetable lesson(s) fall "
            f"inside these dates — arrange cover from the Timetable.",
        )
    from .models import Notification as _Notif
    _Notif.objects.create(
        school=school,
        actor=request.user,
        message=(
            f"✅ Your {lr.get_leave_type_display()} request "
            f"({lr.start_date:%d %b} – {lr.end_date:%d %b}) was APPROVED by "
            f"{request.user.get_full_name() or request.user.username}."
        ),
    )
    messages.success(request, f"Leave for {lr.user.get_full_name()} approved.")
    return redirect(_hr_return_url(request))


@login_required
@require_perm("can_manage_hr")
def reject_leave(request, pk):
    if request.method != "POST":
        return redirect("hr_dashboard")
    school = get_school(request.user)
    lr = get_object_or_404(LeaveRequest, pk=pk, school=school)
    reason = request.POST.get("rejection_reason", "").strip()
    if not reason:
        messages.error(request, "A rejection reason is required.")
        return redirect(_hr_return_url(request))
    lr.status           = "rejected"
    lr.approved_by      = request.user
    lr.rejection_reason = reason
    lr.save()
    from .models import Notification as _Notif
    _Notif.objects.create(
        school=school,
        actor=request.user,
        message=(
            f"❌ Your {lr.get_leave_type_display()} request "
            f"({lr.start_date:%d %b} – {lr.end_date:%d %b}) was rejected. "
            f"Reason: {reason}"
        ),
    )
    messages.warning(request, f"Leave for {lr.user.get_full_name()} rejected.")
    return redirect(_hr_return_url(request))


@login_required
@require_perm("can_manage_hr")
def payroll_runs(request):
    """Payroll Management home: payroll run batches (advanced sidebar UI)."""
    import calendar as cal
    from .models import contracts_without_completed_exit

    school = get_school(request.user)
    runs = list(
        PayrollRun.objects.filter(school=school)
        .annotate(
            staff_count=Count("records", distinct=True),
            net_total=Sum("records__net_salary"),
            paid_count=Count(
                "records",
                filter=Q(records__is_paid=True),
                distinct=True,
            ),
        )
        .order_by("-start_date", "-id")
    )
    for run in runs:
        run.paid_pct = round(
            run.paid_count / run.staff_count * 100, 1,
        ) if run.staff_count else 0
        run.pending_count = max(run.staff_count - run.paid_count, 0)
    payroll_qs = PayrollRecord.objects.filter(school=school)
    payroll_totals = payroll_qs.aggregate(
        net=Sum("net_salary"), gross=Sum("gross_salary"),
    )
    payroll_count = payroll_qs.count()
    paid_count = payroll_qs.filter(is_paid=True).count()
    open_runs = sum(1 for run in runs if not run.is_closed)

    return render(request, "results/payroll_runs.html", {
        "payrolls": runs,
        "payrolls_count": len(runs),
        "open_runs": open_runs,
        "closed_runs": len(runs) - open_runs,
        "current_run": runs[0] if runs else None,
        "payroll_records_count": payroll_count,
        "payroll_paid_count": paid_count,
        "payroll_pending_count": max(payroll_count - paid_count, 0),
        "payroll_net_total": payroll_totals["net"] or Decimal("0"),
        "payroll_gross_total": payroll_totals["gross"] or Decimal("0"),
        "staff_total": contracts_without_completed_exit(school)
        .values("user_id").distinct().count(),
        "months": [(i, cal.month_name[i]) for i in range(1, 13)],
        "current_year": timezone.now().year,
    })


@login_required
@require_perm("can_manage_hr")
def payroll_run_create(request):
    """Create a payroll run and snapshot every active contract into it.

    Only the basic salary is copied at this point. HR then opens each record
    to add allowances and deductions and let the model calculate gross/net —
    creating a run must never invent statutory amounts.
    """
    from django.db import transaction

    from .models import (
        contracts_without_completed_exit, staff_without_completed_exit,
    )
    if request.method != "POST":
        return redirect("payroll_runs")
    school = get_school(request.user)
    try:
        start = dt.date.fromisoformat(request.POST.get("start_date"))
        end = dt.date.fromisoformat(request.POST.get("end_date"))
    except (TypeError, ValueError):
        messages.error(request, "Valid start and end dates are required.")
        return redirect("payroll_runs")
    if end < start:
        messages.error(request, "End date cannot be before the start date.")
        return redirect("payroll_runs")
    month = start.month
    year = start.year
    name = request.POST.get("name", "").strip() or f"{year} {calendar_month_name(month)}"
    if PayrollRun.objects.filter(school=school, name=name).exists():
        messages.error(request, f'A payroll run named "{name}" already exists.')
        return redirect("payroll_runs")

    with transaction.atomic():
        run = PayrollRun.objects.create(
            school=school, name=name, start_date=start, end_date=end,
            created_by=request.user,
        )
        staff_records = staff_without_completed_exit(school)
        contracts_by_user = {}
        for contract in contracts_without_completed_exit(school).order_by("id"):
            contracts_by_user.setdefault(contract.user_id, contract)
        created = 0
        for staff in staff_records:
            user = resolve_staff_user(staff)
            contract = contracts_by_user.get(user.id)
            if contract is None:
                # No active contract: ended contracts stay out of new runs.
                continue
            basic = contract.basic_salary
            record, was_created = PayrollRecord.objects.get_or_create(
                user=user, school=school, month=month, year=year,
                defaults={
                    "basic_salary": basic,
                    "payroll_run": run,
                    "created_by": request.user,
                },
            )
            if not was_created and record.payroll_run_id is None:
                record.payroll_run = run
                record.save(update_fields=["payroll_run"])
            created += 1
    # A run is never left as a pile of blank payslips: the engine fills the
    # earnings, statutory deductions and advance recoveries immediately.
    stats = hr_payroll.calculate_run(run, user=request.user)
    messages.success(
        request,
        (
            f"Payroll run \"{name}\" created with {created} staff record(s) "
            f"and {stats['created'] + stats['updated']} payslip(s) "
            "calculated automatically."
        ),
    )
    return redirect("payroll_runs")


def calendar_month_name(month):
    import calendar
    return calendar.month_name[month]


@login_required
@require_perm("can_manage_hr")
def payroll_run_detail(request, pk):
    school = get_school(request.user)
    run = get_object_or_404(PayrollRun, pk=pk, school=school)
    records = run.records.select_related("user").order_by("user__first_name")
    totals = records.aggregate(
        gross=Sum("gross_salary"), net=Sum("net_salary"),
        deductions=Sum("total_deductions"),
    )
    records_count = records.count()
    paid_count = records.filter(is_paid=True).count()
    return render(request, "results/payroll_run_detail.html", {
        "run": run, "records": records,
        "records_count": records_count,
        "paid_count": paid_count,
        "pending_count": max(records_count - paid_count, 0),
        "paid_pct": round(paid_count / records_count * 100, 1) if records_count else 0,
        "records_gross_total": totals["gross"] or Decimal("0"),
        "records_net_total": totals["net"] or Decimal("0"),
        "records_deductions_total": totals["deductions"] or Decimal("0"),
    })


@login_required
@require_perm("can_manage_hr")
def payroll_run_edit(request, pk):
    school = get_school(request.user)
    run = get_object_or_404(PayrollRun, pk=pk, school=school)
    if request.method == "POST":
        if run.is_closed:
            messages.error(request, "This payroll run is closed and cannot be edited.")
            return redirect("payroll_runs")
        name = request.POST.get("name", "").strip()
        try:
            start = dt.date.fromisoformat(request.POST.get("start_date"))
            end = dt.date.fromisoformat(request.POST.get("end_date"))
        except (TypeError, ValueError):
            messages.error(request, "Valid dates are required.")
            return redirect("payroll_run_edit", pk)
        if end < start:
            messages.error(request, "End date cannot be before the start date.")
            return redirect("payroll_run_edit", pk)
        if name and PayrollRun.objects.filter(school=school, name=name).exclude(pk=run.pk).exists():
            messages.error(request, f'A payroll run named "{name}" already exists.')
            return redirect("payroll_run_edit", pk)
        run.name = name or run.name
        run.start_date = start
        run.end_date = end
        run.save()
        messages.success(request, "Payroll run updated.")
        return redirect("payroll_runs")
    return render(request, "results/payroll_run_edit.html", {"run": run})


@login_required
@require_perm("can_manage_hr")
def payroll_run_delete(request, pk):
    school = get_school(request.user)
    run = get_object_or_404(PayrollRun, pk=pk, school=school)
    if request.method == "POST":
        if run.is_closed:
            messages.error(request, "This payroll run is closed and cannot be deleted.")
        else:
            name = run.name
            run.delete()
            messages.success(request, f'Payroll run "{name}" deleted.')
    return redirect("payroll_runs")


@login_required
@require_perm("can_manage_hr")
def payroll_run_close(request, pk):
    """Close (finalise) a run, or re-open it for corrections.

    Closing is the finalisation step: payslips are numbered, rendered to PDF
    and stored, and the school is notified — not just a boolean flip.
    """
    school = get_school(request.user)
    run = get_object_or_404(PayrollRun, pk=pk, school=school)
    if request.method == "POST":
        if run.is_closed:
            run.is_closed = False
            run.save(update_fields=["is_closed"])
            messages.success(request, f'Payroll run "{run.name}" re-opened.')
        else:
            result = hr_payroll.finalise_run(run, user=request.user)
            messages.success(
                request,
                (
                    f'Payroll run "{run.name}" finalised — '
                    f"{result['generated']} payslip PDF(s) generated and the "
                    "school notified."
                ),
            )
    return redirect("payroll_runs")


@login_required
@require_perm("can_manage_hr")
def salary_advance_add(request):
    if request.method != "POST":
        return redirect("hr_dashboard")
    school = get_school(request.user)
    staff_id = request.POST.get("staff_id")
    staff = get_object_or_404(StaffRecord, pk=staff_id, school=school)
    user = resolve_staff_user(staff)
    try:
        amount = Decimal(str(request.POST.get("amount", "0") or "0"))
    except Exception:
        amount = Decimal("0")
    if amount <= 0:
        messages.error(request, "Advance amount must be greater than zero.")
        return redirect("hr_dashboard")
    SalaryAdvance.objects.create(
        school=school, user=user, amount=amount,
        reason=request.POST.get("reason", "").strip(),
        installments=max(int(request.POST.get("installments", 1) or 1), 1),
    )
    messages.success(request, "Salary advance recorded.")
    return redirect("hr_dashboard")


@login_required
@require_perm("can_manage_hr")
def salary_advance_decide(request, pk):
    if request.method != "POST":
        return redirect("hr_dashboard")
    school = get_school(request.user)
    adv = get_object_or_404(SalaryAdvance, pk=pk, school=school)
    decision = request.POST.get("decision")
    if decision in ("approved", "rejected"):
        adv.status = decision
        adv.decided_by = request.user
        adv.save(update_fields=["status", "decided_by"])
        messages.success(request, f"Advance {decision}.")
    elif decision == "repaid" and adv.status == "approved":
        adv.status = "repaid"
        adv.save(update_fields=["status"])
        messages.success(request, "Advance marked repaid.")
    return redirect("hr_dashboard")


@login_required
@require_perm("can_manage_hr")
def department_add(request):
    """Create a department from wherever it was requested.

    Both the classic command centre and the HR workspace post here, so the
    redirect honours a safe ``next`` and otherwise returns to the dashboard.
    """
    if request.method != "POST":
        return redirect("hr_dashboard")

    def _back():
        target = request.POST.get("next") or ""
        if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("hr_dashboard")

    school = get_school(request.user)
    name = request.POST.get("name", "").strip()
    if not name:
        messages.error(request, "Department name is required.")
        return _back()
    if StaffDepartment.objects.filter(school=school, name=name).exists():
        messages.error(request, f'Department "{name}" already exists.')
        return _back()
    head_id = request.POST.get("head_id")
    # School isolation: a department head must belong to THIS school — never
    # an arbitrary user id posted from the client.
    head = None
    if head_id:
        from django.db.models import Q
        head = User.objects.filter(pk=head_id).filter(
            Q(school=school) | Q(teacher__school=school)
            | Q(contracts__school=school) | Q(schooladmin__school=school)
            | Q(staff_record__school=school)
        ).first()
        if head is None:
            messages.error(request, "That user is not a member of this school.")
            return _back()
    StaffDepartment.objects.create(
        school=school, name=name,
        head=head,
        description=request.POST.get("description", "").strip(),
    )
    messages.success(request, f'Department "{name}" created.')
    return _back()


@login_required
@require_perm("can_manage_hr")
def department_delete(request, pk):
    school = get_school(request.user)
    dep = get_object_or_404(StaffDepartment, pk=pk, school=school)
    if request.method == "POST":
        # Clear the assignment on staff records first so the directory never
        # keeps a dangling department label after a delete.
        from .models import StaffRecord
        StaffRecord.objects.filter(department=dep).update(department=None)
        dep.delete()
        messages.success(request, "Department deleted.")
    target = request.POST.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(target)
    return redirect("hr_dashboard")


@login_required
@require_perm("can_manage_hr")
def biometric_import(request):
    """Import a CSV of biometric scans (staff_email,direction,scanned_at)."""
    if request.method != "POST":
        return redirect("hr_dashboard")
    school = get_school(request.user)
    import csv as _csv
    import io as _io
    upload = request.FILES.get("csv_file")
    if not upload:
        messages.error(request, "Choose a CSV file to import.")
        return redirect("hr_dashboard")
    created = skipped = 0
    # School isolation: only THIS school's members can be matched by email.
    # A cross-tenant match would attach another school's staff account to our
    # scans and confirm whether an email exists in the system.
    from django.db.models import Q
    school_users = User.objects.filter(
        Q(school=school) | Q(teacher__school=school)
        | Q(contracts__school=school) | Q(schooladmin__school=school)
    ).distinct()
    by_email = {
        u.email.lower(): u for u in school_users if u.email
    }
    try:
        reader = _csv.DictReader(_io.TextIOWrapper(upload.file, encoding="utf-8"))
        for row in reader:
            email = (row.get("staff_email") or "").strip().lower()
            when_raw = (row.get("scanned_at") or "").strip()
            direction = (row.get("direction") or "in").strip().lower()
            if direction not in ("in", "out"):
                direction = "in"
            try:
                when = timezone.datetime.fromisoformat(when_raw)
            except (TypeError, ValueError):
                skipped += 1
                continue
            user = by_email.get(email)
            if user is None:
                skipped += 1
                continue
            BiometricScan.objects.create(
                school=school, user=user, scanned_at=when,
                direction=direction, device_id=(row.get("device_id") or "").strip(),
            )
            created += 1
    except Exception:
        messages.error(request, "Could not read that CSV file.")
        return redirect("hr_dashboard")
    messages.success(
        request, f"Imported {created} scan(s); skipped {skipped} row(s)."
    )
    return redirect("hr_dashboard")


@login_required
@require_perm("can_manage_hr")
def payroll_reports(request):
    """Payroll summary report across runs and months."""
    import calendar as cal
    school = get_school(request.user)
    records = PayrollRecord.objects.filter(school=school).select_related("user")
    by_month = {}
    for pr in records:
        key = (pr.year, pr.month)
        agg = by_month.setdefault(
            key, {"gross": Decimal("0"), "deductions": Decimal("0"), "net": Decimal("0"), "count": 0}
        )
        agg["gross"] += pr.gross_salary
        agg["deductions"] += pr.total_deductions
        agg["net"] += pr.net_salary
        agg["count"] += 1
    rows = [
        {
            "label": f"{cal.month_name[m]} {y}",
            **agg,
        }
        for (y, m), agg in sorted(by_month.items(), reverse=True)
    ]
    return render(request, "results/payroll_reports.html", {
        "rows": rows,
        "runs": PayrollRun.objects.filter(school=school),
    })


@login_required
@require_perm("can_manage_hr")
def generate_payroll(request):
    """Create or update one staff member's payslip for a month.

    This is the manual entry path used when HR needs to add allowances,
    statutory deductions, loans or notes. Closed payroll runs reject edits;
    after saving, `calculate_and_save()` recomputes gross/net so the stored
    totals can never drift from the line items.
    """
    if request.method != "POST":
        return redirect("hr_dashboard")
    from .models import (
        resolve_staff_user, staff_has_ended_contract,
        staff_without_completed_exit,
    )
    school = get_school(request.user)
    staff_id = request.POST.get("staff_id") or request.POST.get("user_id")
    staff = get_object_or_404(staff_without_completed_exit(school), pk=staff_id)
    user   = resolve_staff_user(staff)
    if staff_has_ended_contract(school, staff, user):
        raise Http404("This staff member's contract has ended.")

    # A closed PayrollRun locks its records: block the alternative write
    # path (this endpoint) exactly as payroll_run_edit already does.
    try:
        _month = int(request.POST.get("month", 1))
        _year = int(request.POST.get("year", timezone.now().year))
    except (TypeError, ValueError):
        _month, _year = timezone.now().month, timezone.now().year
    if PayrollRecord.objects.filter(
        user=user, school=school, month=_month, year=_year,
        payroll_run__is_closed=True,
    ).exists():
        messages.error(
            request,
            "This month belongs to a closed payroll run and cannot be edited. "
            "Re-open the run first.",
        )
        return redirect("payroll_runs")

    # Clamp every input to 8 integer digits (99,999,999.99), the tightest
    # capacity among PayrollRecord's DecimalFields (max_digits=10, dp=2).
    # Oversized values crash the HR page with decimal.InvalidOperation on
    # read-back, so we never store anything larger.
    MAX_PAYROLL_INPUT = Decimal("99999999")

    def _f(key):
        try:
            d = Decimal(str(request.POST.get(key, 0) or 0))
        except Exception:
            return Decimal("0")
        if d < 0:
            return Decimal("0")
        if d > MAX_PAYROLL_INPUT:
            return MAX_PAYROLL_INPUT
        return d

    pr, created = PayrollRecord.objects.get_or_create(
        user=user, school=school,
        month=int(request.POST.get("month", 1)),
        year=int(request.POST.get("year", timezone.now().year)),
        defaults={"created_by": request.user},
    )
    pr.basic_salary      = _f("basic_salary")
    pr.house_allowance   = _f("house_allowance")
    pr.transport_allow   = _f("transport_allow")
    pr.medical_allowance = _f("medical_allowance")
    pr.other_allowances  = _f("other_allowances")
    pr.nhif              = _f("nhif")
    pr.nssf              = _f("nssf")
    pr.paye              = _f("paye")
    pr.sacco_loan        = _f("sacco_loan")
    pr.other_deductions  = _f("other_deductions")
    pr.notes             = request.POST.get("notes", "").strip() or None
    pr.calculate_and_save()
    messages.success(request, f"Payslip {'created' if created else 'updated'} for {user.get_full_name()}.")
    return redirect("hr_dashboard")


def _payslip_for_user(request, pk):
    """The payslip, if this user may read it; otherwise redirect/raise.

    HR officers see every payslip in their school; an employee may only ever
    read their own. Every lookup is school-scoped, so a foreign pk 404s.
    """
    school = get_school(request.user)
    if school is None:
        raise Http404("Payslips are only available inside a school.")
    record = get_object_or_404(PayrollRecord, pk=pk, school=school)
    allowed = (
        record.user_id == request.user.id
        or has_perm_flag(request.user, "can_manage_hr")
    )
    if allowed:
        return record
    messages.error(request, "You do not have permission to view this payslip.")
    if getattr(request.user, "role", None) == "teacher":
        return redirect("teacher_dashboard")
    return redirect("login")


@login_required
def payslip_view(request, pk):
    record = _payslip_for_user(request, pk)
    if not isinstance(record, PayrollRecord):
        return record
    context = hr_payroll.payslip_context(record, request=request)
    return render(request, "results/payslip.html", context)


@login_required
def payslip_pdf(request, pk):
    """Download (or store on first view) the rendered payslip PDF."""
    record = _payslip_for_user(request, pk)
    if not isinstance(record, PayrollRecord):
        return record
    payee = (
        (record.user.get_full_name() or record.user.username)
        .replace(" ", "-")
    )
    filename = f"payslip-{payee}-{record.year}-{record.month:02d}.pdf"
    if record.payslip_pdf:
        return FileResponse(
            record.payslip_pdf.open("rb"), as_attachment=True,
            filename=filename, content_type="application/pdf",
        )
    try:
        pdf = hr_payroll.payslip_pdf_bytes(record, request=request)
    except RuntimeError:
        messages.error(request, "The payslip PDF could not be generated.")
        return redirect("payslip_view", pk=record.pk)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def payslip_verify_redirect(request):
    return redirect("payslip_verify", code=request.GET.get("code", ""))


def payslip_verify(request, code):
    """Public check behind the payslip QR: employer, period, net and status.

    Only the employee's initials and the money already printed on the slip are
    shown; the code itself is unguessable and nothing can be edited here.
    """
    summary = hr_payroll.public_payslip_summary(code)
    if summary is None:
        return render(request, "results/payslip_verify.html",
                      {"summary": None, "code": code}, status=404)
    return render(request, "results/payslip_verify.html",
                  {"summary": summary, "code": code})


@login_required
@require_perm("can_manage_hr")
def mark_payroll_paid(request, pk):
    if request.method != "POST":
        return redirect("hr_dashboard")
    school = get_school(request.user)
    pr = get_object_or_404(PayrollRecord, pk=pk, school=school)
    if pr.payroll_run_id and pr.payroll_run.is_closed:
        messages.error(
            request,
            "This record belongs to a closed payroll run. Re-open the run "
            "before changing its payment status.",
        )
        return redirect("payroll_runs")
    hr_payroll.mark_record_paid(pr)
    messages.success(
        request,
        "Payroll record marked as paid and its payment reference stamped.",
    )
    return redirect("hr_dashboard")


@login_required
@require_perm("can_manage_hr")
def hr_payroll_calculate(request):
    """Automatically calculate every payslip for a run (or for one month).

    HR adds contracts, rules and approved advances — the engine produces the
    payslips, statutory deductions and advance recoveries.
    """
    if request.method != "POST":
        return redirect("hr_workspace_slug", slug="payroll-centre")
    school = get_school(request.user)
    run_id = request.POST.get("run_id") or None

    if run_id:
        run = get_object_or_404(PayrollRun, pk=run_id, school=school)
        if run.is_closed:
            messages.error(
                request,
                "This payroll run is closed. Re-open it before recalculating.",
            )
            return redirect("payroll_run_detail", pk=run.pk)
        stats = hr_payroll.calculate_run(run, user=request.user)
        redirect_to = "payroll_run_detail"
        redirect_kwargs = {"pk": run.pk}
    else:
        now = timezone.now()
        try:
            year = int(request.POST.get("year") or now.year)
            month = int(request.POST.get("month") or now.month)
        except (TypeError, ValueError):
            year, month = now.year, now.month
        if not 1 <= month <= 12:
            month = now.month
        stats = hr_payroll.calculate_period(
            school, year, month, user=request.user)
        redirect_to = "hr_workspace_slug"
        redirect_kwargs = {"slug": "payroll-centre"}

    messages.success(
        request,
        (
            f"Payroll calculated automatically — {stats['created']} created, "
            f"{stats['updated']} recalculated, gross KES "
            f"{stats['gross']:,.2f}, net KES {stats['net']:,.2f}."
        ),
    )
    if stats["skipped"]:
        messages.warning(
            request,
            (
                f"{stats['skipped']} active contract(s) have no basic salary "
                "and were skipped."
            ),
        )
    if stats["locked"]:
        messages.warning(
            request,
            f"{stats['locked']} payslip(s) are in a closed run and were left "
            "untouched.",
        )
    return redirect(redirect_to, **redirect_kwargs)


@login_required
@require_perm("can_manage_hr")
def hr_payroll_finalise(request, pk):
    """Close a run: issue numbered payslips, generate PDFs and notify."""
    if request.method != "POST":
        return redirect("payroll_runs")
    school = get_school(request.user)
    run = get_object_or_404(PayrollRun, pk=pk, school=school)
    if run.records.count() == 0:
        messages.error(
            request,
            "Calculate this run's payslips before finalising it.",
        )
        return redirect("payroll_run_detail", pk=run.pk)
    result = hr_payroll.finalise_run(run, user=request.user)
    messages.success(
        request,
        (
            f"Payroll finalised — {result['generated']} payslip PDF(s) "
            f"generated and the school notified."
        ),
    )
    return redirect("payroll_run_detail", pk=run.pk)


@login_required
@require_perm("can_manage_hr")
def statutory_rule_save(request):
    """Add an effective-dated rule set (a new record, never an edit in place)."""
    if request.method != "POST":
        return redirect("hr_workspace_slug", slug="statutory-deductions")
    school = get_school(request.user)

    def _num(key, default):
        try:
            value = Decimal(str(request.POST.get(key, "") or default))
        except Exception:
            return Decimal(str(default))
        return max(value, Decimal("0"))

    try:
        effective_from = dt.date.fromisoformat(
            request.POST.get("effective_from", ""))
    except (TypeError, ValueError):
        messages.error(request, "Choose the date this rule set takes effect.")
        return redirect("hr_workspace_slug", slug="statutory-deductions")

    if StatutoryRule.objects.filter(
        school=school, effective_from=effective_from
    ).exists():
        messages.error(
            request,
            f"A rule set already exists for {effective_from:%d %b %Y}. "
            "Choose a different effective date.",
        )
        return redirect("hr_workspace_slug", slug="statutory-deductions")

    StatutoryRule.objects.create(
        school=school,
        name=request.POST.get("name", "").strip()
        or f"Rules from {effective_from:%b %Y}",
        effective_from=effective_from,
        personal_relief=_num("personal_relief", 2400),
        nssf_rate=_num("nssf_rate", 6),
        nssf_ceiling=_num("nssf_ceiling", 18000),
        shif_rate=_num("shif_rate", 2.75),
        housing_levy_rate=_num("housing_levy_rate", 1.5),
        house_allowance_rate=_num("house_allowance_rate", 0),
        transport_allowance=_num("transport_allowance", 0),
        medical_allowance=_num("medical_allowance", 0),
        created_at=timezone.now(),
    )
    messages.success(
        request,
        f"New statutory rule set saved effective {effective_from:%d %b %Y}. "
        "Payslips calculated from that date use it automatically.",
    )
    return redirect("hr_workspace_slug", slug="statutory-deductions")


# ═══════════════════════════════════════════════════════════════════════
# MODULE 2 — ACCOUNTING & CASHBOOK VIEWS
# ═══════════════════════════════════════════════════════════════════════

@login_required
@require_perm("can_manage_accounting")
def accounting_dashboard(request):
    import json
    from django.db.models import Sum
    from .models import BankAccount, Expense, CashbookEntry, Budget, Fee

    school = get_school(request.user)
    now    = timezone.now()

    # ── Income from fee system ────────────────────────────────────────
    total_fee_income = float(
        Fee.objects.cash().filter(student__school=school)
        .aggregate(t=Sum("amount"))["t"] or 0
    )

    # ── Other income from cashbook ────────────────────────────────────
    other_income = float(
        CashbookEntry.objects.filter(school=school, entry_type="income")
        .aggregate(t=Sum("amount"))["t"] or 0
    )

    gross_income = total_fee_income + other_income

    # ── Total expenses ────────────────────────────────────────────────
    total_expenses = float(
        Expense.objects.filter(school=school)
        .aggregate(t=Sum("amount"))["t"] or 0
    )

    net_surplus = gross_income - total_expenses

    # ── Expense breakdowns ────────────────────────────────────────────
    all_expenses    = Expense.objects.filter(school=school).select_related("bank_account")
    recent_expenses = all_expenses[:10]
    expense_count   = all_expenses.count()

    exp_cat_qs = (
        Expense.objects.filter(school=school)
        .values("category")
        .annotate(t=Sum("amount"))
        .order_by("-t")
    )
    expense_by_category = {
        e["category"].replace("_", " ").title(): float(e["t"] or 0)
        for e in exp_cat_qs
    }
    exp_cats_json    = json.dumps(list(expense_by_category.keys()))
    exp_amounts_json = json.dumps(list(expense_by_category.values()))

    # ── Fee monthly chart data ────────────────────────────────────────
    from collections import defaultdict as _dd
    monthly_map = _dd(float)
    for f in Fee.objects.cash().filter(student__school=school, date_paid__isnull=False):
        if f.date_paid and f.date_paid.year == now.year:
            monthly_map[f.date_paid.strftime("%b")] += float(f.amount or 0)
    import calendar as _cal
    months_ordered = [_cal.month_abbr[i] for i in range(1, now.month + 1)]
    fee_months_json  = json.dumps(months_ordered)
    fee_totals_json  = json.dumps([monthly_map.get(m, 0) for m in months_ordered])

    # ── Cashbook ──────────────────────────────────────────────────────
    cashbook_entries = CashbookEntry.objects.filter(school=school).select_related("bank_account")[:60]
    cashbook_income  = float(
        CashbookEntry.objects.filter(school=school, entry_type="income")
        .aggregate(t=Sum("amount"))["t"] or 0
    )
    cashbook_expense = float(
        CashbookEntry.objects.filter(school=school, entry_type="expense")
        .aggregate(t=Sum("amount"))["t"] or 0
    )
    cashbook_balance = cashbook_income - cashbook_expense

    # ── Bank accounts ─────────────────────────────────────────────────
    bank_accounts = BankAccount.objects.filter(school=school, is_active=True)

    # ── Budgets ───────────────────────────────────────────────────────
    budgets = Budget.objects.filter(school=school).prefetch_related("line_items")

    # Expenses and cashbook are the two long ledgers on this workspace; both
    # use the standard 20-row page while their totals stay whole-school.
    expense_page = Paginator(all_expenses.order_by("-date", "-id"), 20).get_page(
        request.GET.get("page")
    )
    cashbook_page = Paginator(cashbook_entries, 20).get_page(request.GET.get("page"))

    return render(request, "results/accounting_dashboard.html", {
        "expense_page":       expense_page,
        "cashbook_page":      cashbook_page,
        "total_fee_income":   total_fee_income,
        "other_income":       other_income,
        "gross_income":       gross_income,
        "total_expenses":     total_expenses,
        "net_surplus":        net_surplus,
        "expense_count":      expense_count,
        "all_expenses":       expense_page,
        "recent_expenses":    recent_expenses,
        "expense_by_category": expense_by_category,
        "exp_cats_json":      exp_cats_json,
        "exp_amounts_json":   exp_amounts_json,
        "fee_months_json":    fee_months_json,
        "fee_totals_json":    fee_totals_json,
        "cashbook_entries":   cashbook_page,
        "cashbook_income":    cashbook_income,
        "cashbook_expense":   cashbook_expense,
        "cashbook_balance":   cashbook_balance,
        "bank_accounts":      bank_accounts,
        "budgets":            budgets,
        "current_year":       now.year,
    })


@login_required
def add_expense(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import BankAccount, Expense
    school = get_school(request.user)

    ba_id = request.POST.get("bank_account_id")
    bank_account = None
    if ba_id:
        try:
            bank_account = BankAccount.objects.get(pk=ba_id, school=school)
        except BankAccount.DoesNotExist:
            pass

    Expense.objects.create(
        school=school,
        category=request.POST.get("category", "other"),
        amount=float(request.POST.get("amount", 0) or 0),
        description=request.POST.get("description", "").strip(),
        vendor=request.POST.get("vendor", "").strip() or None,
        reference=request.POST.get("reference", "").strip() or None,
        receipt_number=request.POST.get("receipt_number", "").strip() or None,
        payment_method=request.POST.get("payment_method", "cash"),
        bank_account=bank_account,
        date=request.POST.get("date"),
        created_by=request.user,
    )
    messages.success(request, "Expense recorded successfully.")
    return redirect("accounting_dashboard")


@login_required
def delete_expense(request, pk):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import Expense
    school = get_school(request.user)
    exp = get_object_or_404(Expense, pk=pk, school=school)
    exp.delete()
    messages.success(request, "Expense deleted.")
    return redirect("accounting_dashboard")


@login_required
def add_bank_account(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import BankAccount
    school = get_school(request.user)

    BankAccount.objects.create(
        school=school,
        name=request.POST.get("name", "").strip(),
        bank_name=request.POST.get("bank_name", "").strip(),
        account_number=request.POST.get("account_number", "").strip() or None,
        branch=request.POST.get("branch", "").strip() or None,
        balance=float(request.POST.get("balance", 0) or 0),
        is_petty_cash=bool(request.POST.get("is_petty_cash")),
    )
    messages.success(request, "Bank account added.")
    return redirect("accounting_dashboard")


@login_required
def add_cashbook_entry(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import BankAccount, CashbookEntry
    school = get_school(request.user)

    ba_id = request.POST.get("bank_account_id")
    bank_account = None
    if ba_id:
        try:
            bank_account = BankAccount.objects.get(pk=ba_id, school=school)
        except BankAccount.DoesNotExist:
            pass

    CashbookEntry.objects.create(
        school=school,
        entry_type=request.POST.get("entry_type", "income"),
        category=request.POST.get("category", "").strip(),
        amount=float(request.POST.get("amount", 0) or 0),
        description=request.POST.get("description", "").strip(),
        bank_account=bank_account,
        payment_method=request.POST.get("payment_method", "cash") or None,
        receipt_number=request.POST.get("receipt_number", "").strip() or None,
        reference=request.POST.get("reference", "").strip() or None,
        date=request.POST.get("date"),
        created_by=request.user,
    )
    messages.success(request, "Cashbook entry added.")
    return redirect("accounting_dashboard")


@login_required
def add_budget(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import Budget
    school = get_school(request.user)

    Budget.objects.create(
        school=school,
        title=request.POST.get("title", "").strip(),
        fiscal_year=int(request.POST.get("fiscal_year", timezone.now().year)),
        total_income_budget=float(request.POST.get("total_income_budget", 0) or 0),
        total_expense_budget=float(request.POST.get("total_expense_budget", 0) or 0),
        notes=request.POST.get("notes", "").strip() or None,
        created_by=request.user,
    )
    messages.success(request, "Budget created.")
    return redirect("accounting_dashboard")


@login_required
def approve_budget(request, pk):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import Budget
    school = get_school(request.user)
    budget = get_object_or_404(Budget, pk=pk, school=school)
    budget.status      = "approved"
    budget.approved_by = request.user
    budget.save()
    messages.success(request, f"Budget '{budget.title}' approved.")
    return redirect("accounting_dashboard")


# =========================================================
# TEACHERS & STAFF (combined workspace)
# =========================================================
@login_required
@require_perm("can_manage_staff")
def teachers_and_staff(request):
    """Combined Teachers & Staff workspace (UI reorganization only).

    Reuses the existing staff_management and teacher_list data-gathering —
    same models, same tenant scoping, same permission gate. The add buttons
    open the existing staff modal form (POST handled inline with identical
    logic) and link to the existing add_teacher page. `?tab=` selects the
    directory: staff / teachers / non_teaching.
    """
    from .models import StaffRecord, sync_teachers_to_staff

    if not is_school_admin(request.user):
        return redirect("website:home")

    school = get_school(request.user)

    # Handle the Add-Staff modal POST exactly as staff_management does,
    # plus optional login credentials (username + password) for the new
    # staff member's portal account.
    if request.method == "POST" and school:
        department, additional_roles = _staff_org_from_post(request, school)
        name = request.POST.get("name", "").strip()
        role = request.POST.get("role", "").strip()
        email = request.POST.get("email", "").strip()
        phone = request.POST.get("phone", "").strip()
        national_id = request.POST.get("national_id", "").strip()
        payroll_number = request.POST.get("payroll_number", "").strip()
        # Repeated `task` boxes: one person may be granted several modules.
        tasks = request.POST.getlist("task")
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")

        if not name:
            messages.error(request, "Staff name is required.")
        elif role not in dict(StaffRecord.ROLE_CHOICES):
            messages.error(request, "Please select a valid role.")
        elif password and len(password) < 6:
            messages.error(request, "Password must be at least 6 characters.")
        elif username and User.objects.filter(username__iexact=username).exists():
            messages.error(
                request, f"Username '{username}' is already taken.")
        else:
            rec = StaffRecord.objects.create(
                school=school,
                name=name,
                role=role,
                department=department,
                additional_roles=additional_roles,
                email=email or None,
                phone=phone or None,
                national_id=national_id or None,
                payroll_number=payroll_number or None,
                police_clearance=request.FILES.get("police_clearance"),
                national_id_file=request.FILES.get("national_id_file"),
                photo=request.FILES.get("photo"),
            )
            from .models import apply_role_permissions
            from .task_presets import apply_task_to_staff
            apply_role_permissions(rec)
            apply_task_to_staff(rec, tasks)
            if username and password:
                first = name.split()[0][:150] if name.split() else ""
                last = " ".join(name.split()[1:])[:150]
                login_user = User.objects.create_user(
                    username=username,
                    email=email or "",
                    password=password,
                    role="staff",
                    school=school,
                    first_name=first,
                    last_name=last,
                    must_change_password=True,
                )
                rec.user = login_user
                rec.save(update_fields=["user"])
                messages.success(
                    request,
                    f"Staff member '{name}' added. Login — username: {username}, "
                    "password as entered (they will be asked to change it on "
                    "first login).")
            else:
                messages.success(
                    request, f"Staff member '{name}' added successfully.")
        return redirect("teachers_and_staff")

    tab = request.GET.get("tab", "staff")
    if tab not in ("staff", "teachers", "non_teaching"):
        tab = "staff"

    from django.db.models import Q as _Q

    q = (request.GET.get("q") or "").strip()
    role_f = request.GET.get("role") or ""
    department_f = (request.GET.get("department") or "").strip()
    login_f = request.GET.get("login") or ""       # yes | no
    docs_f = request.GET.get("docs") or ""         # yes | no
    missing_f = request.GET.get("missing") or ""   # payroll

    # Directory-wide numbers for the header cards and "needs attention"
    # chips. Counted in SQL so the page stays cheap for large schools.
    base_staff = StaffRecord.objects.filter(school=school) if school else StaffRecord.objects.none()
    blank = _Q(police_clearance="") | _Q(police_clearance__isnull=True)
    blank_id = _Q(national_id_file="") | _Q(national_id_file__isnull=True)
    no_docs_q = blank & blank_id
    no_payroll_q = _Q(payroll_number="") | _Q(payroll_number__isnull=True)
    total_staff = base_staff.count() if school else 0
    teacher_count = (base_staff.filter(role="Teacher").count() if school else 0)
    non_teaching_count = (base_staff.exclude(role="Teacher").count() if school else 0)
    have_login = base_staff.exclude(user__isnull=True).count() if school else 0
    missing_login = total_staff - have_login
    missing_payroll = base_staff.filter(no_payroll_q).count() if school else 0
    no_docs = base_staff.filter(no_docs_q).count() if school else 0
    docs_on_file = total_staff - no_docs

    # ---- Staff directory (same queries as staff_management) ----
    staff_list = StaffRecord.objects.none()
    if school:
        sync_teachers_to_staff(school)
        staff_list = StaffRecord.objects.filter(school=school).select_related(
            "teacher", "teacher__teacherpermission", "user", "staffpermission",
            "department",
        )
        if tab == "teachers":
            staff_list = staff_list.filter(role="Teacher")
        elif tab == "non_teaching":
            staff_list = staff_list.exclude(role="Teacher")
        if q:
            staff_list = staff_list.filter(
                _Q(name__icontains=q) | _Q(email__icontains=q)
                | _Q(phone__icontains=q) | _Q(national_id__icontains=q)
                | _Q(payroll_number__icontains=q)
                | _Q(user__username__icontains=q)
                | _Q(teacher__tsc_number__icontains=q)
            )
        if role_f:
            staff_list = staff_list.filter(role=role_f)
        if department_f:
            if department_f == "unassigned":
                staff_list = staff_list.filter(department__isnull=True)
            elif department_f.isdigit():
                staff_list = staff_list.filter(department_id=department_f)
        if login_f == "yes":
            staff_list = staff_list.exclude(user__isnull=True)
        elif login_f == "no":
            staff_list = staff_list.filter(user__isnull=True)
        if docs_f == "yes":
            staff_list = staff_list.exclude(no_docs_q)
        elif docs_f == "no":
            staff_list = staff_list.filter(no_docs_q)
        if missing_f == "payroll":
            staff_list = staff_list.filter(no_payroll_q)
        staff_list = staff_list.order_by("name")

    # ---- Teacher directory (same query as teacher_list) ----
    teachers = Teacher.objects.none()
    if school:
        teachers = list(
            Teacher.objects.filter(school=school)
            .select_related("user", "teacherpermission", "staff_record",
                            "staff_record__user", "staff_record__department")
            .prefetch_related("classes__stream", "subjects")
        )
        for t in teachers:
            sr = getattr(t, "staff_record", None)
            t.payroll_number = sr.payroll_number if sr else None
            t.login_username = (
                t.user.username if t.user_id else
                (sr.user.username if sr and sr.user_id else None)
            )
            t.department = sr.department if sr else None
            t.additional_roles = (
                sr.additional_role_labels if sr else []
            )
            t.module_access = module_access_summary(
                getattr(t, "teacherpermission", None)
            )

    for member in staff_list:
        perm = (
            getattr(member, "staffpermission", None)
            or (member.teacher.teacherpermission
                if member.teacher_id and getattr(member.teacher, "teacherpermission", None)
                else None)
        )
        member.module_access = module_access_summary(perm)
        member.has_police = bool(member.police_clearance)
        member.has_national_id_file = bool(member.national_id_file)
        member.profile_docs = sum(
            1 for flag in (member.photo, member.police_clearance,
                           member.national_id_file) if flag)

    # The teachers tab is a Python list; apply the same search/login filters.
    if teachers and (q or login_f or department_f):
        needle = q.lower()
        def _matches(t):
            if department_f:
                if department_f == "unassigned" and t.department:
                    return False
                if department_f.isdigit() and (
                    not t.department or str(t.department.pk) != department_f
                ):
                    return False
            if login_f == "yes" and not t.login_username:
                return False
            if login_f == "no" and t.login_username:
                return False
            if not needle:
                return True
            haystack = " ".join(str(x) for x in (
                t.full_name, getattr(t, "email", ""), t.tsc_number,
                t.payroll_number, t.login_username) if x)
            return needle in haystack.lower()
        teachers = [t for t in teachers if _matches(t)]

    # One standard 20-row page for whichever directory tab is active.
    directory = teachers if tab == "teachers" else staff_list
    page_obj = Paginator(directory, 20).get_page(request.GET.get("page"))
    if tab == "teachers":
        teachers = page_obj
    else:
        staff_list = page_obj

    departments = list(
        StaffDepartment.objects.filter(school=school, is_active=True)
        .order_by("name")) if school else []

    return render(request, "results/teachers_and_staff.html", {
        "active_tab": tab,
        "staff_list": staff_list,
        "page_obj": page_obj,
        "directory_total": page_obj.paginator.count,
        "departments": departments,
        "department_f": department_f,
        "roles": StaffRecord.ROLE_CHOICES,
        "docs_on_file": docs_on_file,
        "total_staff": total_staff,
        "have_login": have_login,
        "missing_login": missing_login,
        "missing_payroll": missing_payroll,
        "no_docs": no_docs,
        "teachers": teachers,
        "teacher_count": teacher_count,
        "non_teaching_count": non_teaching_count,
        "school_name": school.name if school else "",
        "module_task_options": task_options(),
        "q": q,
        "role_f": role_f,
        "login_f": login_f,
        "docs_f": docs_f,
        "missing_f": missing_f,
        "has_filters": bool(q or role_f or login_f or docs_f or missing_f),
    })


@login_required
def id_cards(request, kind="student"):
    """ID card generation — front and back for students, teachers and staff.

    One page serves every directory in the dashboard: ``kind`` picks whose
    cards are drawn, and the tabs at the top switch between them. Tuition
    tutors get the same page from Tuition Management (see
    ``tuition_views.tuition_id_cards``), because they are a separate tenant's
    people.
    """
    from django.db.models import Q

    from . import id_cards as card_builder
    from .models import SchoolClass, StaffRecord, Teacher

    if not is_school_admin(request.user):
        return redirect("/")

    school = get_school(request.user) or getattr(request.user, "school", None)
    if not school:
        return redirect("school_admin_dashboard")

    # Tutors are handled by Tuition Management, so they are not a tab here.
    kinds = [
        (key, meta) for key, meta in card_builder.CARD_KINDS.items()
        if key != "tutor"
    ]
    kind = kind if kind in dict(kinds) else "student"

    q = request.GET.get("q", "").strip()
    class_f = request.GET.get("class", "").strip()
    stream_f = request.GET.get("stream", "").strip()
    role_f = request.GET.get("role", "").strip()
    limit = 200

    cards, capped = [], False
    if kind == "student":
        people = Student.objects.filter(school=school)
        if q:
            people = people.filter(
                Q(name__icontains=q) | Q(student_id__icontains=q))
        if class_f:
            people = people.filter(student_class_id=class_f)
        if stream_f:
            people = people.filter(student_class__stream_id=stream_f)
        people = people.select_related(
            "student_class", "student_class__stream",
        ).order_by("student_class__name", "name")
        capped = people.count() > limit
        cards = card_builder.student_cards(people[:limit], school)
    elif kind == "teacher":
        people = Teacher.objects.filter(school=school).select_related(
            "staff_record").prefetch_related("subjects")
        if q:
            people = people.filter(
                Q(full_name__icontains=q) | Q(tsc_number__icontains=q))
        people = people.order_by("full_name")
        capped = people.count() > limit
        cards = card_builder.teacher_cards(people[:limit], school)
    else:
        # Teachers already have their own tab (and their own model), so the
        # staff directory here is the non-teaching side of the register.
        people = StaffRecord.objects.filter(school=school).exclude(
            role="Teacher").select_related("teacher")
        if q:
            people = people.filter(
                Q(name__icontains=q) | Q(national_id__icontains=q)
                | Q(payroll_number__icontains=q))
        if role_f:
            people = people.filter(role=role_f)
        people = people.order_by("name")
        capped = people.count() > limit
        cards = card_builder.staff_cards(people[:limit], school)

    return render(request, "results/id_cards.html", {
        "kind": kind,
        "kind_label": dict(kinds)[kind]["label"],
        "kinds": kinds,
        "show_kind_tabs": True,
        "cards": cards,
        "capped": capped,
        "q": q,
        "class_f": class_f,
        "stream_f": stream_f,
        "role_f": role_f,
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "streams": Stream.objects.filter(school=school).order_by("name"),
        "roles": [
            (value, label) for value, label in StaffRecord.ROLE_CHOICES
            if value != "Teacher"
        ],
        "back_url": (
            reverse("student_list") if kind == "student"
            else reverse("teachers_and_staff")
        ),
        "base_template": "base.html",
    })


# =========================================================
# STAFF MANAGEMENT
# =========================================================
@login_required
@require_perm("can_manage_staff")
def staff_management(request):
    from .models import StaffRecord, sync_teachers_to_staff

    school = get_school(request.user)

    # Teachers are staff automatically: backfill existing teachers into the
    # staff registry (role "Teacher") so they appear in the table.
    sync_teachers_to_staff(school)

    role_filter = request.GET.get("role", "")

    staff_qs = StaffRecord.objects.filter(school=school)
    if role_filter:
        staff_qs = staff_qs.filter(role=role_filter)

    if request.method == "POST":
        department, additional_roles = _staff_org_from_post(request, school)
        name = request.POST.get("name", "").strip()
        role = request.POST.get("role", "").strip()
        email = request.POST.get("email", "").strip()
        phone = request.POST.get("phone", "").strip()
        national_id = request.POST.get("national_id", "").strip()
        payroll_number = request.POST.get("payroll_number", "").strip()
        # Repeated `task` boxes: one person may be granted several modules.
        tasks = request.POST.getlist("task")
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")

        if not name:
            messages.error(request, "Staff name is required.")
        elif role not in dict(StaffRecord.ROLE_CHOICES):
            messages.error(request, "Please select a valid role.")
        elif password and len(password) < 6:
            messages.error(request, "Password must be at least 6 characters.")
        elif username and User.objects.filter(username__iexact=username).exists():
            messages.error(request, f"Username '{username}' is already taken.")
        else:
            rec = StaffRecord.objects.create(
                school=school,
                name=name,
                role=role,
                department=department,
                additional_roles=additional_roles,
                email=email or None,
                phone=phone or None,
                national_id=national_id or None,
                payroll_number=payroll_number or None,
                police_clearance=request.FILES.get("police_clearance"),
                national_id_file=request.FILES.get("national_id_file"),
                photo=request.FILES.get("photo"),
            )
            from .models import apply_role_permissions
            from .task_presets import apply_task_to_staff
            apply_role_permissions(rec)
            apply_task_to_staff(rec, tasks)
            if username and password:
                first = name.split()[0][:150] if name.split() else ""
                last = " ".join(name.split()[1:])[:150]
                login_user = User.objects.create_user(
                    username=username,
                    email=email or "",
                    password=password,
                    role="staff",
                    school=school,
                    first_name=first,
                    last_name=last,
                    must_change_password=True,
                )
                rec.user = login_user
                rec.save(update_fields=["user"])
                messages.success(
                    request,
                    f"Staff member '{name}' added. Login — username: {username}, "
                    "password as entered (they will be asked to change it on "
                    "first login).")
            else:
                messages.success(
                    request, f"Staff member '{name}' added successfully.")

        return redirect("staff_management")

    staff_list = staff_qs
    docs_on_file = sum(
        1 for s in staff_list
        if s.police_clearance or s.national_id_file
    )
    context = {
        "staff_list": staff_list,
        "roles": StaffRecord.ROLE_CHOICES,
        "role_filter": role_filter,
        "total_staff": staff_list.count(),
        "docs_on_file": docs_on_file,
        "module_task_options": task_options(),
    }
    return render(request, "results/staff.html", context)


@login_required
@require_perm("can_manage_staff")
def edit_staff(request, pk):
    from .models import StaffRecord

    if request.method != "POST":
        return redirect("staff_management")

    school = get_school(request.user)
    staff = get_object_or_404(StaffRecord, pk=pk, school=school)

    staff.name = request.POST.get("name", "").strip() or staff.name
    staff.role = request.POST.get("role", staff.role)
    staff.department, staff.additional_roles = _staff_org_from_post(
        request, school
    )
    staff.email = request.POST.get("email", "").strip() or None
    staff.phone = request.POST.get("phone", "").strip() or None
    staff.national_id = request.POST.get("national_id", "").strip() or None
    if "payroll_number" in request.POST:
        staff.payroll_number = request.POST.get("payroll_number", "").strip() or None

    if request.FILES.get("police_clearance"):
        staff.police_clearance = request.FILES["police_clearance"]
    if request.FILES.get("national_id_file"):
        staff.national_id_file = request.FILES["national_id_file"]
    if request.FILES.get("photo"):
        staff.photo = request.FILES["photo"]

    # ----- login credentials (username / password) -----
    new_username = (request.POST.get("username") or "").strip()
    new_password = request.POST.get("password") or ""

    login_user = staff.user or (
        staff.teacher.user
        if staff.teacher_id and staff.teacher.user_id else None
    )

    if new_password and len(new_password) < 6:
        messages.error(request, "Password must be at least 6 characters.")
        return redirect("teachers_and_staff")

    current_username = login_user.username if login_user else ""
    if new_username and new_username.lower() != current_username.lower():
        if User.objects.filter(username__iexact=new_username).exclude(
                pk=login_user.pk if login_user else None).exists():
            messages.error(request, f"Username '{new_username}' is already taken.")
            return redirect("teachers_and_staff")

    if new_username or new_password:
        if login_user is None:
            if not (new_username and new_password):
                messages.error(
                    request,
                    "To create a login, provide both username and password.")
                return redirect("teachers_and_staff")
            first = staff.name.split()[0][:150] if staff.name.split() else ""
            last = " ".join(staff.name.split()[1:])[:150]
            login_user = User.objects.create_user(
                username=new_username,
                email=staff.email or "",
                password=new_password,
                role="staff",
                school=staff.school,
                first_name=first,
                last_name=last,
                must_change_password=True,
            )
            staff.user = login_user
        else:
            if new_username:
                login_user.username = new_username
            if new_password:
                login_user.set_password(new_password)
                login_user.must_change_password = True
            login_user.save()

    staff.save()
    from .models import apply_role_permissions
    apply_role_permissions(staff)

    # Apply every ticked module preset to the staff row and, when this person
    # is also a teacher, to their teacher permission row. Existing grants are
    # preserved; an empty selection does not remove access.
    from .task_presets import apply_task_to_staff
    apply_task_to_staff(staff, request.POST.getlist("task"))

    messages.success(request, f"Staff member '{staff.name}' updated successfully.")
    return redirect("staff_management")


@login_required
def delete_staff(request, pk):
    from .models import StaffRecord

    if request.method != "POST":
        return redirect("staff_management")

    school = get_school(request.user)
    staff = get_object_or_404(StaffRecord, pk=pk, school=school)
    name = staff.name
    staff.delete()
    messages.success(request, f"Staff member '{name}' deleted.")
    return redirect("staff_management")


# =========================================================
# ACCOUNTANT DASHBOARD — MERGED FINANCE WORKSPACE
# One page, every tab gated by what the admin granted.
# =========================================================

#: The finance sections, grouped the way an accountant works. In the portal
#: these are rows of the ONE portal sidebar (``portal_workspace``); the admin
#: finance page keeps its horizontal tab strip. A section the account may not
#: open is not listed at all, so the sidebar never offers a locked door.
_ACCOUNTANT_SIDEBAR = (
    ("Fees & billing", (
        ("fee_structure", "Fee Structure", "💰"),
        ("invoices", "Invoices", "🧾"),
        ("payments", "Payments & Receipts", "💳"),
        ("defaulters", "Defaulters", "📋"),
        ("statements", "Statements", "📄"),
    )),
    ("Collections", (
        ("students", "Students", "👨‍🎓"),
        ("trends", "Trends", "📈"),
        ("receipt_history", "Receipt History", "🧾"),
        ("income", "Income Analytics", "📊"),
        ("daily", "Daily Collections", "📅"),
        ("methods", "Payment Methods", "💳"),
    )),
    ("Books", (
        ("ledger", "Ledger", "📒"),
        ("cashbook", "Cashbook & Banks", "💵"),
        ("expenses", "Expenses", "💸"),
        ("budgets", "Budgets", "📋"),
    )),
    ("Operations", (
        ("store", "Store", "🏫"),
        ("payroll", "Payroll", "🧑‍💼"),
        ("reports", "Reports", "📑"),
        ("permissions", "Permissions", "🔐"),
    )),
)


@desk_required("finance")
def accountant_dashboard(request):
    from .models import (
        BankAccount, Budget, CashbookEntry, Expense, FeeStructure, PayrollRecord,
    )
    import calendar as _calendar

    # Central finance hub: any money permission grants access; the tabs
    # themselves stay permission-gated below so each user only sees what
    # the school admin allowed (data privacy).
    _sp0 = _sidebar_perms(request.user)
    from .portal import is_accountant as _is_accountant

    if not (request.user.is_superuser
            or getattr(request.user, "role", None) in (
                "ceo", "admin", "group_admin")
            or _is_accountant(request.user)
            or _sp0.get("accountant") or _sp0.get("fees") or _sp0.get("accounting")):
        messages.error(
            request,
            "You do not have permission to access this page. "
            "Ask your school admin to enable it for you.",
        )
        if getattr(request.user, "role", None) == "teacher":
            return redirect("teacher_dashboard")
        return redirect("login")

    # ---- Resolve school (staff are linked via StaffRecord email) ----
    school = getattr(request.user, "school", None)
    if school is None:
        rec = StaffRecord.objects.filter(email__iexact=request.user.email).first()
        if rec is not None:
            school = rec.school
    if school is None:
        school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to your account.")
        return redirect("login")

    # ---------------- TERM / YEAR FILTERS ----------------
    term_filter = request.GET.get("term", "")
    try:
        year_filter = int(request.GET.get("year", "") or timezone.now().year)
    except (TypeError, ValueError):
        year_filter = timezone.now().year
    active_tab = request.GET.get("tab", "overview")

    # ---------------- PER-TAB PERMISSION FLAGS ----------------
    sp = _sidebar_perms(request.user)
    if _is_accountant(request.user) and not (
            sp.get("fees") or sp.get("accounting") or sp.get("accountant")):
        # The finance desk belongs to the accountant by role, even before an
        # admin grants individual flags: the campus accountant portal behaves
        # the same in every campus of the group.
        sp = {**sp, "accountant": True, "fees": True, "accounting": True}

    def _any(*flags):
        return any(flags)

    _fees_ok = sp.get("fees", False)
    _acct_ok = sp.get("accounting", False)
    _is_admin = (request.user.is_superuser
                 or getattr(request.user, "role", None) in (
                     "ceo", "admin", "group_admin"))
    tab_flags = {
        "overview": True,
        "fee_structure": _any(_fees_ok, has_access(request.user, "fee_structure", "view")),
        "invoices": _any(_fees_ok, has_access(request.user, "invoices", "view")),
        "payments": _any(_fees_ok, has_access(request.user, "payments", "view")),
        "students": _any(_fees_ok, has_access(request.user, "students", "view")),
        "statements": _any(_fees_ok, has_access(request.user, "fee_statement", "view")),
        "trends": _any(_fees_ok, has_access(request.user, "trend", "view")),
        "receipt_history": _any(_fees_ok, has_access(request.user, "payments", "view")),
        "income": _any(_fees_ok, has_access(request.user, "summary", "view")),
        "daily": _any(_fees_ok, has_access(request.user, "daily", "view")),
        "methods": _any(_fees_ok, has_access(request.user, "methods", "view")),
        "store": _any(_fees_ok, _can_open_store(request.user)),
        "permissions": _is_admin,
        "defaulters": _any(_fees_ok, has_access(request.user, "summary", "view")),
        "ledger": _any(_acct_ok, has_access(request.user, "ledger", "view")),
        "cashbook": _acct_ok,
        "expenses": _acct_ok,
        "budgets": _acct_ok,
        "payroll": sp.get("hr", False),
        "reports": _any(sp.get("export_results", False), has_access(request.user, "exports", "view")),
    }

    # ---------------- POST HANDLERS (all inline, stay on this page) ----------------
    def _money(raw):
        """Posted amount as float; 0.0 for blank/garbage so the handler can
        reject it with a message instead of raising a 500."""
        try:
            return float(str(raw or "").strip() or 0)
        except (TypeError, ValueError):
            return 0.0

    def _posted_date(raw):
        """Posted ISO date, defaulting to today. The modal date inputs are
        optional but both models require a date (empty string raised)."""
        try:
            return date.fromisoformat(str(raw).strip()) if raw else timezone.localdate()
        except (TypeError, ValueError):
            return timezone.localdate()

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "payment" and tab_flags["payments"]:
            form = FeeForm(request.POST, user=request.user)
            if form.is_valid():
                fee = form.save(commit=False)
                fee.received_by = request.user
                fee.save()
                messages.success(request, "Fee payment recorded successfully!")
                q = f"tab=payments&saved_fee={fee.id}&term={fee.term}"
                return redirect(f"{reverse('accountant_dashboard')}?{q}")
            messages.error(request, "Payment could not be recorded. Check the details.")

        elif action == "expense" and tab_flags["expenses"]:
            ba_id = request.POST.get("bank_account_id")
            bank_account = None
            if ba_id:
                try:
                    bank_account = BankAccount.objects.get(pk=ba_id, school=school)
                except BankAccount.DoesNotExist:
                    pass
            amount = _money(request.POST.get("amount"))
            if amount <= 0:
                messages.error(request, "Expense not saved: enter an amount above zero.")
                return redirect(f"{reverse('accountant_dashboard')}?tab=expenses")
            Expense.objects.create(
                school=school,
                category=request.POST.get("category", "other"),
                amount=amount,
                description=request.POST.get("description", "").strip() or "Expense",
                vendor=request.POST.get("vendor", "").strip() or None,
                reference=request.POST.get("reference", "").strip() or None,
                receipt_number=request.POST.get("receipt_number", "").strip() or None,
                payment_method=request.POST.get("payment_method", "cash"),
                bank_account=bank_account,
                date=_posted_date(request.POST.get("date")),
                created_by=request.user,
            )
            messages.success(request, "Expense recorded successfully.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=expenses")

        elif action == "bank" and tab_flags["cashbook"]:
            name = request.POST.get("name", "").strip()
            if not name:
                messages.error(request, "Bank account not saved: give it a name.")
                return redirect(f"{reverse('accountant_dashboard')}?tab=cashbook")
            BankAccount.objects.create(
                school=school,
                name=name,
                bank_name=request.POST.get("bank_name", "").strip(),
                account_number=request.POST.get("account_number", "").strip() or None,
                branch=request.POST.get("branch", "").strip() or None,
                balance=_money(request.POST.get("balance")),
                is_petty_cash=bool(request.POST.get("is_petty_cash")),
            )
            messages.success(request, "Bank account added.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=cashbook")

        elif action == "cashbook" and tab_flags["cashbook"]:
            ba_id = request.POST.get("bank_account_id")
            bank_account = None
            if ba_id:
                try:
                    bank_account = BankAccount.objects.get(pk=ba_id, school=school)
                except BankAccount.DoesNotExist:
                    pass
            amount = _money(request.POST.get("amount"))
            if amount <= 0:
                messages.error(request, "Cashbook entry not saved: enter an amount above zero.")
                return redirect(f"{reverse('accountant_dashboard')}?tab=cashbook")
            CashbookEntry.objects.create(
                school=school,
                entry_type=request.POST.get("entry_type", "income"),
                category=request.POST.get("category", "").strip(),
                amount=amount,
                description=request.POST.get("description", "").strip() or "Entry",
                bank_account=bank_account,
                payment_method=request.POST.get("payment_method", "cash") or None,
                receipt_number=request.POST.get("receipt_number", "").strip() or None,
                reference=request.POST.get("reference", "").strip() or None,
                date=_posted_date(request.POST.get("date")),
                created_by=request.user,
            )
            messages.success(request, "Cashbook entry added.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=cashbook")

        elif action == "budget" and tab_flags["budgets"]:
            title = request.POST.get("title", "").strip()
            if not title:
                messages.error(request, "Budget not saved: give it a title.")
                return redirect(f"{reverse('accountant_dashboard')}?tab=budgets")
            try:
                fiscal_year = int(request.POST.get("fiscal_year") or "")
            except (TypeError, ValueError):
                fiscal_year = timezone.now().year
            Budget.objects.create(
                school=school,
                title=title,
                fiscal_year=fiscal_year,
                total_income_budget=_money(request.POST.get("total_income_budget")),
                total_expense_budget=_money(request.POST.get("total_expense_budget")),
                notes=request.POST.get("notes", "").strip() or None,
                created_by=request.user,
            )
            messages.success(request, "Budget created.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=budgets")

        elif action == "approve_budget" and tab_flags["budgets"]:
            from django.shortcuts import get_object_or_404 as _g404
            b = _g404(Budget, pk=request.POST.get("budget_id"), school=school)
            b.status = "approved"
            b.approved_by = request.user
            b.save()
            messages.success(request, f"Budget '{b.title}' approved.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=budgets")

        return redirect(f"{reverse('accountant_dashboard')}?tab={active_tab}")

    # ---------------- PAYMENT FORM ----------------
    form = FeeForm(user=request.user)

    # ---------------- KPIs (bulk queries, no N+1) ----------------
    fee_qs = Fee.objects.cash().filter(student__school=school)
    inv_qs = Invoice.objects.filter(school=school)
    if term_filter:
        fee_qs = fee_qs.filter(term=term_filter)
        inv_qs = inv_qs.filter(term=term_filter)

    collected = float(fee_qs.aggregate(t=Sum("amount"))["t"] or 0)
    invoices_count = inv_qs.count()
    invoices_value = float(inv_qs.aggregate(t=Sum("grand_total"))["t"] or 0)
    receipts_count = fee_qs.count()
    receipts_value = collected
    outstanding = float(inv_qs.aggregate(t=Sum("balance"))["t"] or 0)
    total_expenses = float(Expense.objects.filter(school=school)
                           .aggregate(t=Sum("amount"))["t"] or 0)
    net_position = collected - total_expenses

    # ---------------- RECEIPTS (with student/class filters + PDF) ----------------
    student_filter = request.GET.get("student")
    class_filter = request.GET.get("class")
    receipts_qs = (fee_qs.select_related("student", "student__student_class")
                          .order_by("-date_paid", "-id"))
    if student_filter:
        receipts_qs = receipts_qs.filter(student_id=student_filter)
    if class_filter:
        receipts_qs = receipts_qs.filter(student__student_class__name=class_filter)
    receipts = receipts_qs[:40]

    # Receipt history download: a standalone, client-branded report (logo,
    # school name, only the receipt table) with the same student/class/term
    # filters as the tab. Never a render of the dashboard itself.
    if request.GET.get("download") and tab_flags["payments"]:
        from .finance_exports import build_report_response
        return build_report_response(request, "receipts", "pdf")

    # ---------------- DEFAULTERS (per student, bulk) ----------------
    # Position comes from the invoice the student was billed (its own paid
    # amount already includes every linked Fee payment), plus receipts not
    # tied to any invoice. The Ledger is a journal, not the billing record:
    # older payments and direct receipts exist only as Fees, which is why a
    # ledger-only balance hid real defaulters (and never matched the invoice
    # Outstanding figure on the same page).
    positions = (
        inv_qs.exclude(student_id__isnull=True)
        .values("student_id")
        .annotate(due=Sum("grand_total"), paid=Sum("paid_amount"))
    )
    invoiced_by_student = {
        row["student_id"]: float(row["due"] or 0) for row in positions}
    paid_by_student = {
        row["student_id"]: float(row["paid"] or 0) for row in positions}

    # Direct receipts (Fee rows with no invoice) belong to the student too.
    # They respect the same term filter as the invoices, so a single term's
    # balance is not distorted by payments made in another term.
    direct_fees = Fee.objects.filter(student__school=school, invoice__isnull=True)
    if term_filter:
        direct_fees = direct_fees.filter(term=term_filter)
    for sid, amount in (direct_fees.exclude(student_id__isnull=True)
                        .values("student_id").annotate(t=Sum("amount"))
                        .values_list("student_id", "t")):
        paid_by_student[sid] = paid_by_student.get(sid, 0.0) + float(amount or 0)

    # Latest billed term per student, for the Students / Statements tabs.
    latest_term = {}
    for sid, term in (Invoice.objects.filter(school=school)
                      .order_by("id").values_list("student_id", "term")):
        latest_term[sid] = term

    student_rows = list(
        Student.objects.filter(school=school)
        .select_related("student_class").order_by("name"))
    defaulters = []
    for s in student_rows:
        due = float(invoiced_by_student.get(s.id, 0) or 0)
        paid = float(paid_by_student.get(s.id, 0) or 0)
        bal = due - paid
        s.term_calc = latest_term.get(s.id, "")
        if bal > 0:
            s.due_total = due
            s.paid_total = paid
            s.balance_total = bal
            defaulters.append(s)
    defaulters.sort(key=lambda x: x.balance_total, reverse=True)
    top_defaulters = defaulters[:10]

    # ---------------- CLASS SUMMARY (for defaulters chart) ----------------
    due_by_class = dict(
        inv_qs.exclude(student__isnull=True)
        .values("student__student_class__name").annotate(t=Sum("grand_total"))
        .values_list("student__student_class__name", "t")
    )
    paid_by_class = {}
    for row in (inv_qs.exclude(student__isnull=True)
                .values("student__student_class__name")
                .annotate(t=Sum("paid_amount"))):
        paid_by_class[row["student__student_class__name"]] = float(row["t"] or 0)
    for row in (direct_fees.exclude(student__isnull=True)
                .values("student__student_class__name")
                .annotate(t=Sum("amount"))):
        name = row["student__student_class__name"]
        paid_by_class[name] = paid_by_class.get(name, 0.0) + float(row["t"] or 0)
    class_names = []
    seen_class_names = set()
    for s in student_rows:
        cls_name = s.student_class.name if s.student_class_id else None
        if cls_name not in seen_class_names:
            seen_class_names.add(cls_name)
            class_names.append(cls_name)
    class_fee_stats = []
    for cls_name in class_names:
        d = float(due_by_class.get(cls_name, 0) or 0)
        p = float(paid_by_class.get(cls_name, 0) or 0)
        class_fee_stats.append({"name": cls_name, "due": d, "paid": p,
                                "pending": max(d - p, 0.0)})

    # ---------------- CHART DATA ----------------
    from django.db.models.functions import TruncDate, TruncMonth
    monthly_map = {}
    for row in (Fee.objects.cash()
                .filter(student__school=school, date_paid__isnull=False,
                        date_paid__year=year_filter)
                .annotate(month=TruncMonth("date_paid"))
                .values("month").annotate(total=Sum("amount"))):
        month = row["month"]
        if month:
            monthly_map[_calendar.month_abbr[month.month]] = float(
                row["total"] or 0)
    months_ordered = [_calendar.month_abbr[i] for i in range(1, 13)]
    fee_months_json = json.dumps(months_ordered)
    fee_totals_json = json.dumps([monthly_map.get(m, 0) for m in months_ordered])

    exp_month_map = {}
    for e in Expense.objects.filter(school=school):
        if e.date and e.date.year == year_filter:
            m = e.date.strftime("%b") if hasattr(e.date, "strftime") else e.date
            exp_month_map[m] = exp_month_map.get(m, 0) + float(e.amount or 0)
    exp_totals_json = json.dumps([exp_month_map.get(m, 0) for m in months_ordered])

    exp_cat_qs = (Expense.objects.filter(school=school)
                  .values("category").annotate(t=Sum("amount")).order_by("-t"))
    exp_cats_json = json.dumps(
        [e["category"].replace("_", " ").title() for e in exp_cat_qs])
    exp_amounts_json = json.dumps([float(e["t"] or 0) for e in exp_cat_qs])

    def_class_json = json.dumps([c["name"] or "Unassigned" for c in class_fee_stats])
    def_pending_json = json.dumps([c["pending"] for c in class_fee_stats])

    # ---------------- RECENT ACTIVITY FEED ----------------
    activity = []
    for f in (Fee.objects.cash().filter(student__school=school)
              .select_related("student").order_by("-date_paid", "-id")[:60]):
        activity.append({
            "icon": "💳", "title": f"Payment — {f.student.name}",
            "meta": f"{f.term} · {f.category} · {f.payment_method}",
            "amount": float(f.amount or 0), "date": f.date_paid,
            "type": "in", "fee_id": f.id,
        })
    for e in (Expense.objects.filter(school=school)
              .order_by("-date", "-id")[:60]):
        activity.append({
            "icon": "💸", "title": f"Expense — {e.get_category_display()}",
            "meta": (e.description or "")[:60],
            "amount": float(e.amount or 0), "date": e.date,
            "type": "out",
        })
    # Payments carry a datetime, expenses carry a date; normalise both to a
    # timestamp before sorting (a raw sort raised TypeError and blanked the
    # whole dashboard as soon as both kinds of activity existed).
    def _activity_stamp(item):
        value = item.get("date")
        if value is None:
            return timezone.now().timestamp()
        if hasattr(value, "timestamp"):
            return value.timestamp()
        return timezone.datetime.combine(
            value, timezone.datetime.min.time()).timestamp()

    activity.sort(key=_activity_stamp, reverse=True)
    # Recent Activity is paged 10 at a time in the template; keep the source
    # bounded so a busy school never loads an unbounded feed.
    activity = activity[:200]

    # ---------------- TAB DATA (only when granted) ----------------
    fee_structures = []
    if tab_flags["fee_structure"]:
        fee_structures = (FeeStructure.objects.filter(school=school)
                          .select_related("student_class").prefetch_related("items")
                          .order_by("-academic_year", "-id")[:30])

    invoices = []
    if tab_flags["invoices"]:
        inv_rows = inv_qs.select_related(
            "student", "student__student_class").order_by("-id")[:40]
        for inv in inv_rows:
            invoices.append({
                "inv": inv,
                "paid": float(inv.paid_amount or 0),
                "balance": float(inv.balance or 0),
            })

    ledger = []
    if tab_flags["ledger"]:
        for p in Fee.objects.filter(student__school=school).select_related("student")[:80]:
            ledger.append({"date": p.date_paid, "student": p.student.name,
                           "term": p.term, "type": "PAYMENT",
                           "amount": float(p.amount), "method": p.payment_method,
                           "description": f"Fee payment via {p.payment_method}"})
        for i in inv_qs.select_related("student")[:80]:
            ledger.append({"date": i.created_at, "student": i.student.name,
                           "term": i.term, "type": "INVOICE",
                           "amount": float(i.grand_total or 0), "method": "-",
                           "description": f"Invoice #{i.invoice_number}"})
        ledger.sort(key=lambda x: x["date"] or timezone.now(), reverse=True)
        ledger = ledger[:80]

    cashbook_entries = []
    bank_accounts = []
    if tab_flags["cashbook"]:
        cashbook_entries = (CashbookEntry.objects.filter(school=school)
                            .select_related("bank_account").order_by("-date")[:40])
        bank_accounts = BankAccount.objects.filter(school=school, is_active=True)
        cb_inc = float(CashbookEntry.objects.filter(school=school, entry_type="income")
                       .aggregate(t=Sum("amount"))["t"] or 0)
        cb_exp = float(CashbookEntry.objects.filter(school=school, entry_type="expense")
                       .aggregate(t=Sum("amount"))["t"] or 0)
    else:
        cb_inc = cb_exp = 0.0
    cashbook_balance = cb_inc - cb_exp

    expenses = []
    if tab_flags["expenses"]:
        expenses = (Expense.objects.filter(school=school)
                    .select_related("bank_account").order_by("-date")[:40])

    budgets = []
    if tab_flags["budgets"]:
        budgets = Budget.objects.filter(school=school).prefetch_related("line_items")

    payroll_records = []
    if tab_flags["payroll"]:
        payroll_records = (PayrollRecord.objects.filter(school=school)
                           .select_related("user").order_by("-year", "-month")[:40])

    # ---------------- CONTEXT ----------------
    context = {
        "school": school,
        "term_filter": term_filter,
        "year_filter": year_filter,
        "active_tab": active_tab,
        "tab_flags": tab_flags,

        # KPIs
        "collected": collected,
        "outstanding": outstanding,
        "invoices_count": invoices_count,
        "invoices_value": invoices_value,
        "receipts_count": receipts_count,
        "receipts_value": receipts_value,
        "total_expenses": total_expenses,
        "net_position": net_position,

        # charts
        "fee_months_json": fee_months_json,
        "fee_totals_json": fee_totals_json,
        "exp_totals_json": exp_totals_json,
        "exp_cats_json": exp_cats_json,
        "exp_amounts_json": exp_amounts_json,
        "def_class_json": def_class_json,
        "def_pending_json": def_pending_json,

        # overview
        "activity": activity,
        "defaulters": defaulters,
        "top_defaulters": top_defaulters,
        "class_fee_stats": class_fee_stats,

        # forms + lists
        "form": form,
        # select_related: the students table prints each student's class, and
        # without it every row costs its own lookup against the class table.
        "students": student_rows,
        "receipts": receipts,
        "saved_fee": None,
        "fee_structures": fee_structures,
        "invoices": invoices,
        "ledger": ledger,
        "cashbook_entries": cashbook_entries,
        "cashbook_balance": cashbook_balance,
        "cashbook_income": cb_inc,
        "cashbook_expense": cb_exp,
        "bank_accounts": bank_accounts,
        "expenses": expenses,
        "budgets": budgets,
        "payroll_records": payroll_records,
        "available_terms": ["Term 1", "Term 2", "Term 3"],
        "available_years": list(range(timezone.now().year, timezone.now().year - 6, -1)),
    }

    # ---------------- STUDENT FINANCE RECORDS (Fees Dashboard) ----------------
    from collections import defaultdict as _dd2
    from django.db.models import Count as _Count
    from django.contrib.auth import get_user_model as _gum

    all_students = []
    for s in student_rows:
        due = float(invoiced_by_student.get(s.id, 0) or 0)
        paid = float(paid_by_student.get(s.id, 0) or 0)
        # A transfer credit can be more than the bills here. Clamp pending at
        # zero so the learner shows as cleared, never with a negative debt.
        balance = max(due - paid, 0.0)
        s.fee_due_calc = due
        s.fee_paid_calc = paid
        s.balance_value = balance
        s.term_calc = latest_term.get(s.id, "")
        if due == 0 and paid == 0:
            s.status_calc = "No Invoice"
        elif balance <= 0:
            s.status_calc = "Cleared"
        elif paid > 0:
            s.status_calc = "Partial"
        else:
            s.status_calc = "Pending"
        all_students.append(s)

    total_students = len(all_students)
    cleared_students = sum(1 for s in all_students if s.status_calc == "Cleared")
    pending_students = sum(1 for s in all_students if s.status_calc == "Pending")
    partial_students = sum(1 for s in all_students if s.status_calc == "Partial")
    total_balance = sum(float(s.balance_value or 0) for s in all_students)
    # Keep every money total on the same source as the tables above: receipts
    # (Fee rows, term-filtered) and invoice balances. Ledger-only totals
    # disagreed with the Invoices and Defaulters tabs on the same page.
    total_paid_amount = collected
    today_total = 0.0  # filled from the single grouped daily query below

    # Per-class summary table (same shape as the old Fees Dashboard summary)
    summary_class_stats = []
    for cls_name in class_names:
        d = float(due_by_class.get(cls_name, 0) or 0)
        p = float(paid_by_class.get(cls_name, 0) or 0)
        summary_class_stats.append({
            "student_class__name": cls_name or "Unassigned",
            "total_due": d, "total_paid": p, "pending": max(d - p, 0.0),
        })

    # ---------------- INCOME ANALYTICS ----------------
    total_income = collected if not term_filter else float(
        Fee.objects.cash().filter(student__school=school)
        .aggregate(t=Sum("amount"))["t"] or 0)
    income_months, income_totals = [], []
    for row in (Fee.objects.cash()
                .filter(student__school=school, date_paid__isnull=False)
                .annotate(month=TruncMonth("date_paid"))
                .values("month").annotate(total=Sum("amount"))
                .order_by("month")):
        if row["month"]:
            income_months.append(row["month"].strftime("%Y-%m"))
            income_totals.append(float(row["total"] or 0))
    income_methods = []
    income_method_totals = []
    for md in (Fee.objects.cash().filter(student__school=school)
               .values("payment_method").annotate(total=Sum("amount"))):
        income_methods.append(md["payment_method"] or "Unknown")
        income_method_totals.append(float(md["total"] or 0))
    income_class_labels = []
    income_class_totals = []
    for cd in (Fee.objects.cash().filter(student__school=school)
               .values("student__student_class__name")
               .annotate(total=Sum("amount")).order_by("-total")):
        income_class_labels.append(cd["student__student_class__name"] or "Unknown")
        income_class_totals.append(float(cd["total"] or 0))
    forecast = (sum(income_totals[-3:]) / 3 if len(income_totals) >= 3
                else total_income)

    # ---------------- DAILY COLLECTIONS ----------------
    _today = timezone.now().date()
    _yesterday = _today - timezone.timedelta(days=1)
    day_qs = Fee.objects.cash().filter(student__school=school, date_paid__date=_today)
    today_rows = list(day_qs.values("payment_method").annotate(total=Sum("amount")))
    today_methods = today_rows
    total_today = sum(float(row["total"] or 0) for row in today_rows)
    today_total = total_today
    total_yesterday = float(
        Fee.objects.cash().filter(student__school=school, date_paid__date=_yesterday)
        .aggregate(t=Sum("amount"))["t"] or 0)

    def _today_method_total(name):
        return sum(float(row["total"] or 0) for row in today_rows
                   if (row["payment_method"] or "").lower() == name)

    cash_total = _today_method_total("cash")
    mpesa_total = _today_method_total("mpesa")
    bank_total = _today_method_total("bank")
    week_start = _today - timezone.timedelta(days=6)
    daily_totals = {}
    for row in (Fee.objects.cash()
                .filter(student__school=school,
                        date_paid__date__gte=week_start,
                        date_paid__date__lte=_today)
                .annotate(day=TruncDate("date_paid"))
                .values("day").annotate(total=Sum("amount"))):
        if row["day"] is not None:
            daily_totals[row["day"]] = float(row["total"] or 0)
    week_data = []
    for i in range(6, -1, -1):
        day = _today - timezone.timedelta(days=i)
        week_data.append({
            "date": day.strftime("%a"),
            "total": daily_totals.get(day, 0.0),
        })

    # ---------------- PAYMENT METHODS ----------------
    methods_data = (Fee.objects.cash().filter(student__school=school)
                    .values("payment_method")
                    .annotate(total_amount=Sum("amount"),
                              total_transactions=_Count("id"))
                    .order_by("-total_amount"))
    method_by_day = {}
    for row in (Fee.objects.cash()
                .filter(student__school=school,
                        date_paid__date__gte=week_start,
                        date_paid__date__lte=_today)
                .annotate(day=TruncDate("date_paid"))
                .values("day", "payment_method")
                .annotate(total=Sum("amount"))):
        day = row["day"]
        if day is None:
            continue
        key = (row["payment_method"] or "").strip().lower()
        bucket = method_by_day.setdefault(
            day, {"cash": 0.0, "mpesa": 0.0, "bank": 0.0})
        if key == "cash":
            bucket["cash"] += float(row["total"] or 0)
        elif key in ("mpesa", "m-pesa"):
            bucket["mpesa"] += float(row["total"] or 0)
        elif key == "bank":
            bucket["bank"] += float(row["total"] or 0)
    method_week_data = []
    for i in range(6, -1, -1):
        day = _today - timezone.timedelta(days=i)
        bucket = method_by_day.get(
            day, {"cash": 0.0, "mpesa": 0.0, "bank": 0.0})
        method_week_data.append({"date": day.strftime("%a"),
                                 "cash": bucket["cash"],
                                 "mpesa": bucket["mpesa"],
                                 "bank": bucket["bank"]})
    m_cash = sum(float(m["total_amount"] or 0) for m in methods_data
                 if (m["payment_method"] or "").strip().lower() == "cash")
    m_mpesa = sum(float(m["total_amount"] or 0) for m in methods_data
                  if (m["payment_method"] or "").strip().lower() in ("mpesa", "m-pesa"))
    m_bank = sum(float(m["total_amount"] or 0) for m in methods_data
                 if (m["payment_method"] or "").strip().lower() == "bank")
    m_all = m_cash + m_mpesa + m_bank

    # ---------------- PERMISSIONS (admin only) ----------------
    all_users = _gum().objects.filter(school=school)
    module_list = ModulePermission.MODULES
    # Saved module permissions per user, so the Permissions tab opens showing
    # what is actually granted. The form used to render every box unchecked,
    # and saving then wiped the selected user's access.
    module_perms = {}
    for mp in ModulePermission.objects.filter(user__school=school):
        module_perms.setdefault(str(mp.user_id), {})[mp.module] = {
            "view": mp.can_view, "edit": mp.can_edit,
        }
    module_perms_json = json.dumps(module_perms)
    classes = []
    seen_classes = set()
    for s in student_rows:
        key = (s.student_class_id,
               s.student_class.name if s.student_class_id else None)
        if key not in seen_classes:
            seen_classes.add(key)
            classes.append({"student_class__id": key[0],
                            "student_class__name": key[1]})

    week_labels = json.dumps([w["date"] for w in week_data])
    week_totals = json.dumps([w["total"] for w in week_data])
    method_week_labels = json.dumps([w["date"] for w in method_week_data])
    method_cash = json.dumps([w["cash"] for w in method_week_data])
    method_mpesa = json.dumps([w["mpesa"] for w in method_week_data])
    method_bank = json.dumps([w["bank"] for w in method_week_data])

    context.update({
        "all_students": all_students,
        "today": timezone.now().date(),
        "today_receipts": (Fee.objects.cash().filter(
            student__school=school, date_paid__date=_today)
            .select_related("student", "student__student_class")
            .order_by("-date_paid", "-id")[:40]),
        "week_labels": week_labels,
        "week_totals": week_totals,
        "method_week_labels": method_week_labels,
        "method_cash": method_cash,
        "method_mpesa": method_mpesa,
        "method_bank": method_bank,
        "total_students": total_students,
        "cleared_students": cleared_students,
        "pending_students": pending_students,
        "partial_students": partial_students,
        "total_balance": total_balance,
        "total_paid_amount": total_paid_amount,
        "today_total": today_total,
        "summary_class_stats": summary_class_stats,
        "student_filter": student_filter,
        "class_filter": class_filter,
        "classes": classes,
        "total_income": total_income,
        "income_months": income_months,
        "income_totals": income_totals,
        "income_methods": income_methods,
        "income_method_totals": income_method_totals,
        "income_class_labels": income_class_labels,
        "income_class_totals": income_class_totals,
        "forecast": forecast,
        "total_today": total_today,
        "total_yesterday": total_yesterday,
        "cash_total": cash_total,
        "mpesa_total": mpesa_total,
        "bank_total": bank_total,
        "week_data": week_data,
        "methods_data": methods_data,
        "today_methods": today_methods,
        "method_week_data": method_week_data,
        "m_cash": m_cash,
        "m_mpesa": m_mpesa,
        "m_bank": m_bank,
        "m_all": m_all,
        "all_users": all_users,
        "module_list": module_list,
        "module_perms_json": module_perms_json,
        "is_admin_user": _is_admin,
    })

    saved_fee_id = request.GET.get("saved_fee")
    if saved_fee_id:
        context["saved_fee"] = Fee.objects.cash().filter(
            id=saved_fee_id, student__school=school).first()

    # The Accountant works inside their own portal shell, so the finance
    # workspace keeps the portal sidebar (dashboard, calendar, private inbox,
    # news) instead of dropping them into the admin chrome. Admins keep the
    # standalone finance page they already know.
    from .portal import is_accountant as _is_accountant
    if _is_accountant(request.user):
        from .portal_views import _portal_ctx
        context.update(_portal_ctx(request.user, {}, request))
        # The finance sections are rows of the one portal sidebar, grouped the
        # way an accountant works. The open section is marked here so the
        # first paint already shows the right row; the body's JS keeps it in
        # step when a row switches the section without a reload.
        current = active_tab or "overview"
        groups = []
        for label, sections in _ACCOUNTANT_SIDEBAR:
            rows = [{"key": tab, "label": text, "icon": icon, "url": f"?tab={tab}",
                     "active": current == tab}
                    for tab, text, icon in sections if tab_flags.get(tab)]
            if rows:
                groups.append({"label": label, "items": rows, "open": True})
        context["portal_workspace"] = groups
        # The shell prints this in the header badge and the profile card.
        context["portal_role"] = "accountant"
        context.setdefault("page_title", "Accountant Dashboard")
        context.setdefault("page_subtitle", "Fees • Payments • Books")
        return render(request, "results/portal/accountant_dashboard.html", context)

    return render(request, "results/accountant_dashboard.html", context)
