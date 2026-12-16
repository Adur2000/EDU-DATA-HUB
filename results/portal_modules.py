"""Teacher portal modules (Parts 2-7, 9) and admin modules (Parts 5, 10).

Design notes:
- Every query is tenant-scoped (school FK) and role-guarded server-side.
- Reuses existing models: SchemeOfWork/LessonPlan (curriculum), LearningMaterial
  (memos), Attendance, TeacherAttendance, LeaveRequest, Result, ReportCard PDF
  pipeline (report_cards.py), Notification, grading.calculate_grade.
- New models only where nothing existed: MarkEntry/Batch, ResultPublication,
  ResultNotification, MaterialDownloadLog, MemoReadReceipt, ModuleAccessLog.
"""
from __future__ import annotations

import calendar as cal
import zipfile
from datetime import date, datetime, time, timedelta
from io import BytesIO

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash, get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.template.loader import render_to_string
from django.db.models import Avg, Count, Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from decimal import Decimal, InvalidOperation

from .grading import calculate_grade
from .models import (
    School, SchoolClass, Stream, Subject, Student, Teacher, Exam, Result,
    Attendance, TeacherAttendance, LearningMaterial, Timetable, Term,
    MarkEntry, MarkEntryBatch, ResultPublication, ResultNotification,
    ResultApproval, Notification,
    MaterialDownloadLog, MemoReadReceipt, ModuleAccessLog, AuditLog,
)
from .portal import teacher_for_user

User = get_user_model()


def _school_of(user):
    return getattr(user, "school", None)


def _teacher_of(user):
    try:
        return user.teacher
    except Exception:
        return None


def _require_teacher(user):
    """Redirect helper: None if OK, else a redirect response."""
    if getattr(user, "role", None) != "teacher":
        return redirect("teacher_dashboard")
    return None


def _require_admin(user):
    role = getattr(user, "role", None)
    if role != "admin" and not user.is_superuser:
        return redirect("school_admin_dashboard")
    return None


# =========================================================================
# PART 2 — Learning Material (4 tabs)
# =========================================================================

def _teacher_assigned(teacher):
    """(subjects, class_ids) the teacher is assigned to (None-safe)."""
    if teacher is None:
        return [], []
    subjects = list(teacher.subjects.all())
    class_ids = list(teacher.classes.values_list("id", flat=True))
    class_ids += list(
        SchoolClass.objects.filter(teacher=teacher).values_list("id", flat=True)
    )
    return subjects, class_ids


@login_required
def teacher_materials(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    teacher = _teacher_of(user)
    school = _school_of(user)
    tab = request.GET.get("tab", "schemes")
    if tab not in ("schemes", "lessons", "memos", "curriculum"):
        tab = "schemes"

    subjects, class_ids = _teacher_assigned(teacher)

    ctx = {
        "tab": tab,
        "teacher": teacher,
        "page_title": "Learning Material",
        "page_subtitle": "Schemes • Lesson Plans • Memos • Curriculum Intelligence",
    }

    if tab == "schemes":
        from modules.curriculum.models import SchemeOfWork, SchemeAdoption
        # Schemes the school adopted (its editable copies) always show, plus
        # any approved scheme for the teacher's assigned subjects.
        adopted_ids = set(SchemeAdoption.objects.filter(
            school=school, status="active"
        ).values_list("school_scheme_id", flat=True))
        adopted_q = Q(id__in=adopted_ids)
        qs = (SchemeOfWork.objects.filter(
            Q(school=school) | Q(school__isnull=True)
        )
              .filter(adopted_q | Q(status="approved"))
              .select_related("subject", "grade", "term"))
        if subjects:
            qs = qs.filter(adopted_q | Q(subject_id__in=[s.id for s in subjects]))
        ctx["schemes"] = qs[:100]
        ctx["adopted_scheme_ids"] = adopted_ids

    elif tab == "lessons":
        from modules.curriculum.models import LessonPlan
        # Only approved lesson plans count as adopted by the school. Drafts
        # and plans still under review stay in the curriculum workspace.
        qs = LessonPlan.objects.filter(school=school, status="approved")
        week = request.GET.get("week")
        year = request.GET.get("year")
        if week:
            qs = qs.filter(lesson_date__week=week)
        if year:
            qs = qs.filter(lesson_date__year=year)
        ctx["lessons"] = qs.select_related("subject", "school_class")[:100]

    elif tab == "memos":
        qs = (LearningMaterial.objects.filter(
            school=school, material_type="memo")
            .select_related("uploaded_by").order_by("-created_at"))
        urgency = request.GET.get("urgency")
        dfrom = request.GET.get("date_from")
        if urgency:
            qs = qs.filter(title__icontains=urgency)
        if dfrom:
            qs = qs.filter(created_at__date__gte=dfrom)
        memos = list(qs)
        ids = [m.id for m in memos]
        read_ids = set(MemoReadReceipt.objects.filter(
            teacher=user, memo_id__in=ids
        ).values_list("memo_id", flat=True))
        ctx["memos"] = memos
        ctx["memo_read_ids"] = read_ids

    else:  # curriculum intelligence
        from modules.curriculum.models import SchemeOfWork, LessonPlan, TeachingRecord
        schemes = SchemeOfWork.objects.filter(
            Q(school=school) | Q(school__isnull=True), teacher=user
        )
        lessons = LessonPlan.objects.filter(school=school, teacher=user)
        total_planned = cal.monthrange(date.today().year, date.today().month)[1]
        taught = TeachingRecord.objects.filter(teacher=user).count()
        ctx["ci"] = {
            "schemes_total": schemes.count(),
            "schemes_approved": schemes.filter(status="approved").count(),
            "lessons_total": lessons.count(),
            "lessons_approved": lessons.filter(status="approved").count(),
            "taught_records": taught,
        }
        ctx["empty_ci"] = schemes.count() == 0 and lessons.count() == 0

    return render(request, "results/portal/teacher_materials.html", ctx)


def _safe_material_filename(title, suffix):
    import re
    stem = re.sub(r"[^A-Za-z0-9]+", "-", (title or "").strip()).strip("-")
    return f"{stem or 'document'}{suffix}"


def _curriculum_file_response(request, kind, obj, inline):
    """Build a Word (download) or PDF (view) file for a curriculum record."""
    from modules.curriculum.services import (
        lesson_docx, render_pdf, scheme_docx, scheme_rows,
    )
    from modules.curriculum.views import _export_brand

    teacher = _teacher_of(request.user)
    tsc_number = getattr(teacher, "tsc_number", "") or ""
    if kind == "scheme":
        if inline:
            stream = render_pdf(
                "curriculum/scheme_pdf.html",
                {
                    "scheme": obj,
                    "tsc_number": tsc_number,
                    "rows": scheme_rows(obj),
                    "brand": _export_brand(
                        obj.school, "Scheme of Work",
                        f"{obj.subject.name} · {obj.grade.name}",
                    ),
                },
            )
            return FileResponse(
                stream, as_attachment=False,
                filename=_safe_material_filename(obj.title, ".pdf"),
                content_type="application/pdf",
            )
        stream = scheme_docx(obj, tsc_number=tsc_number)
        stream.seek(0)
        return FileResponse(
            stream, as_attachment=True,
            filename=_safe_material_filename(obj.title, ".docx"),
            content_type=(
                "application/vnd.openxmlformats-officedocument"
                ".wordprocessingml.document"
            ),
        )

    if inline:
        stream = render_pdf(
            "curriculum/lesson_pdf.html",
            {
                "lesson": obj,
                "tsc_number": tsc_number,
                "brand": _export_brand(
                    obj.school, "Lesson Plan",
                    f"{obj.subject.name} · {obj.school_class.name}",
                ),
            },
        )
        return FileResponse(
            stream, as_attachment=False,
            filename=_safe_material_filename(obj.title, ".pdf"),
            content_type="application/pdf",
        )
    stream = lesson_docx(obj, tsc_number=tsc_number)
    stream.seek(0)
    return FileResponse(
        stream, as_attachment=True,
        filename=_safe_material_filename(obj.title, ".docx"),
        content_type=(
            "application/vnd.openxmlformats-officedocument"
            ".wordprocessingml.document"
        ),
    )


@login_required
def teacher_material_download(request, kind, pk):
    """Logs engagement, then serves the file inline (view) or attached."""
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    school = _school_of(user)
    inline = request.GET.get("view") == "1"

    if kind == "memo":
        obj = get_object_or_404(LearningMaterial, pk=pk, school=school, material_type="memo")
        MemoReadReceipt.objects.get_or_create(memo=obj, teacher=user)
        title, fobj = obj.title, obj.file
    elif kind == "scheme":
        from modules.curriculum.models import SchemeAdoption, SchemeOfWork
        adopted_ids = set(SchemeAdoption.objects.filter(
            school=school, status="active"
        ).values_list("school_scheme_id", flat=True))
        obj = get_object_or_404(
            SchemeOfWork.objects.filter(
                Q(school=school) | Q(school__isnull=True)
            )
            .filter(Q(id__in=adopted_ids) | Q(status="approved"))
            .select_related(
                "school", "subject", "grade", "term", "academic_year",
                "teacher", "calendar",
            ),
            pk=pk,
        )
        title, fobj = obj.title, None
    else:
        from modules.curriculum.models import LessonPlan
        obj = get_object_or_404(
            LessonPlan.objects.filter(
                school=school, status="approved"
            ).select_related(
                "school", "subject", "school_class", "teacher",
                "scheme_entry",
            ),
            pk=pk,
        )
        title, fobj = obj.title, None

    MaterialDownloadLog.objects.create(
        teacher=user, material_kind=kind, material_id=pk, title=title,
        school=school)
    from .audit import log_event, EVENT_TYPE_DOWNLOAD
    log_event(user, school, f"Downloaded {kind}: {title}",
              action_type=EVENT_TYPE_DOWNLOAD, module="documents",
              model_name="MaterialDownload", object_id=pk,
              details=kind, request=request)

    if kind in ("scheme", "lesson"):
        try:
            return _curriculum_file_response(request, kind, obj, inline)
        except Exception:
            messages.error(request, f"Could not prepare '{title}' for download.")
            return redirect("teacher_materials")

    if fobj:
        try:
            filename = fobj.name.rsplit("/", 1)[-1]
            if inline:
                return FileResponse(
                    fobj.open("rb"), as_attachment=False, filename=filename,
                )
            return FileResponse(
                fobj.open("rb"), as_attachment=True, filename=filename,
            )
        except Exception:
            pass
    messages.error(request, f"The file for '{title}' is not available.")
    return redirect("teacher_materials")


# =========================================================================
# PART 3 — Marks Entry (teacher)
# =========================================================================

def _teacher_assignments(teacher):
    """Classes the teacher may enter marks for + subjects per class (None-safe)."""
    if teacher is None:
        return set(), []
    class_ids = set(teacher.classes.values_list("id", flat=True)) | set(
        SchoolClass.objects.filter(teacher=teacher).values_list("id", flat=True))
    subjects = list(teacher.subjects.all())
    return class_ids, subjects


def _upsert_batch(school, teacher_user, klass, exam, subject, status="draft"):
    batch, _ = MarkEntryBatch.objects.get_or_create(
        school_class=klass, exam=exam, subject=subject,
        defaults={"school": school, "teacher": teacher_user, "status": status})
    return batch


def _same_name_class_hint(school, klass, allowed_ids=None):
    """Same-name classes in this school that actually have students.

    Schools often keep one class per stream with the same display name
    ("Grade 9" in East and in north). A teacher assigned the empty twin
    sees "No students" and assumes the whole grade is empty; this finds
    the sibling classes where the learners actually are.

    allowed_ids: class ids the current user may load (None = all, admin).
    """
    if klass is None:
        return []
    hints = []
    for c in (SchoolClass.objects.filter(school=school, name=klass.name)
              .exclude(pk=klass.pk).select_related("stream")):
        n = Student.objects.filter(school=school, student_class=c).count()
        if n:
            label = f"{c.name} · {c.stream.name}" if c.stream else c.name
            hints.append({
                "cls": c, "label": label, "count": n,
                "stream_id": c.stream_id or "",
                "allowed": True if allowed_ids is None else c.pk in allowed_ids,
            })
    return hints


def teacher_marks_entry(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    teacher = _teacher_of(user)
    school = _school_of(user)
    class_ids, subjects = _teacher_assignments(teacher)

    classes = SchoolClass.objects.filter(school=school, id__in=class_ids).select_related("stream")
    exams = Exam.objects.filter(school=school).order_by("-year", "-id")[:30]

    # Optional stream filter — narrows the teacher's assigned class list.
    streams = Stream.objects.filter(
        school=school, schoolclass__id__in=class_ids
    ).distinct().order_by("name")
    sel_stream = request.GET.get("stream") or request.POST.get("stream") or ""
    if sel_stream:
        classes = classes.filter(stream_id=sel_stream)

    klass = exams_sel = None
    sel_class = request.GET.get("class") or request.POST.get("class")
    sel_exam = request.GET.get("exam") or request.POST.get("exam")
    sel_subject = request.GET.get("subject") or request.POST.get("subject")

    ctx = {
        "classes": classes, "exams": exams, "subjects": subjects,
        "streams": streams, "sel_stream": sel_stream,
        "page_title": "Marks Entry",
        "page_subtitle": "Enter • Validate • Submit for approval",
    }

    if sel_class and sel_exam and sel_subject:
        if int(sel_class) not in class_ids:
            messages.error(request, "You are not assigned to that class.")
            return redirect("teacher_marks_entry")
        klass = get_object_or_404(SchoolClass, pk=sel_class, school=school)
        exam = get_object_or_404(Exam, pk=sel_exam, school=school)
        subject = get_object_or_404(Subject, pk=sel_subject, school=school)

        if (exam.group_exam_id
                and exam.group_exam.status in ("closed", "published", "archived")):
            messages.warning(
                request,
                f"Mark entry for '{exam.name}' is "
                f"{exam.group_exam.get_status_display().lower()} by the group head office.",
            )
            return redirect("teacher_marks_entry")

        batch = MarkEntryBatch.objects.filter(
            school_class=klass, exam=exam, subject=subject).first()
        if batch and batch.status in ("submitted", "approved"):
            messages.warning(request, f"This batch is {batch.get_status_display()} — locked for editing.")
            return redirect("teacher_marks_results")

        students = (Student.objects.filter(school=school, student_class=klass)
                    .order_by("name"))
        existing = {m.student_id: m for m in MarkEntry.objects.filter(
            school_class=klass, exam=exam, subject=subject, teacher=user)}

        if request.method == "POST":
            action = request.POST.get("action", "draft")
            try:
                with transaction.atomic():
                    batch = _upsert_batch(school, user, klass, exam, subject)
                    now = timezone.now()
                    for s in students:
                        raw = (request.POST.get(f"score_{s.id}") or "").strip()
                        remark = (request.POST.get(f"remark_{s.id}") or "").strip()
                        m = existing.get(s.id) or MarkEntry(
                            teacher=user, student=s, subject=subject,
                            school_class=klass, exam=exam)
                        if raw == "":
                            m.score = None
                            m.grade = ""
                            if action == "submit" and remark:
                                m.remark = remark
                        else:
                            val = Decimal(raw)
                            if val < 0 or val > 100:
                                raise ValueError(f"Score for {s.name} must be 0-100")
                            m.score = val
                            m.grade = calculate_grade(val)["grade_code"]
                            m.remark = remark
                        m.batch = batch
                        if action == "submit":
                            m.status = "submitted"
                            m.submitted_at = now
                        else:
                            m.status = "draft"
                        m.save()
                    batch.status = "submitted" if action == "submit" else "draft"
                    if action == "submit":
                        batch.submitted_at = now
                    batch.save()
                msg = "submitted for approval" if action == "submit" else "saved as draft"
                messages.success(request, f"Marks {msg} ({students.count()} students).")
                if action == "submit":
                    # Put the submission in front of the school admin instead
                    # of relying on them to open the marks queue by hand.
                    try:
                        Notification.objects.create(
                            school=school, actor=user,
                            message=(f"{user.get_full_name() or user.username} submitted "
                                     f"{subject.name} marks for {klass.name} "
                                     f"({exam.name}) — awaiting your approval."),
                        )
                    except Exception:  # noqa: BLE001 — never block a submission
                        pass
            except ValueError as e:
                messages.error(request, str(e))
            return redirect("teacher_marks_entry")
        else:
            ctx.update({
                "klass": klass, "exam": exam, "subject": subject,
                "students": students, "existing": existing,
                "locked": False,
                "sibling_classes": _same_name_class_hint(
                    school, klass, allowed_ids=class_ids),
            })

    return render(request, "results/portal/teacher_marks_entry.html", ctx)


@login_required
def teacher_marks_results(request):
    """Approved marks visible to any teacher assigned to the subject/class."""
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    teacher = _teacher_of(user)
    school = _school_of(user)
    class_ids, subjects = _teacher_assignments(teacher)

    classes = SchoolClass.objects.filter(school=school, id__in=class_ids)
    exams = Exam.objects.filter(school=school).order_by("-year", "-id")[:30]
    ctx = {
        "classes": classes, "exams": exams, "subjects": subjects,
        "page_title": "Results (Approved Marks)",
        "page_subtitle": "Visible once approved by the School Admin",
    }
    sel = {k: request.GET.get(k) for k in ("class", "exam", "subject")}
    if all(sel.values()):
        qs = MarkEntry.objects.filter(
            school_class_id=sel["class"], exam_id=sel["exam"],
            subject_id=sel["subject"], status="approved",
        ).select_related("student", "subject", "exam")
        if int(sel["class"]) not in class_ids and subjects:
            qs = qs.filter(subject_id__in=[s.id for s in subjects])
        ctx["marks"] = qs.order_by("student__name")
        ctx["klass"] = SchoolClass.objects.filter(pk=sel["class"], school=school).first()
        ctx["exam"] = Exam.objects.filter(pk=sel["exam"], school=school).first()
        ctx["subject"] = Subject.objects.filter(pk=sel["subject"], school=school).first()
    return render(request, "results/portal/teacher_marks_results.html", ctx)


# =========================================================================
# PART 4 — Attendance (two tabs)
# =========================================================================

@login_required
def teacher_attendance(request):
    """Two-tab attendance page: self-service + student marking."""
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    teacher = _teacher_of(user)
    school = _school_of(user)
    tab = request.GET.get("tab", "self")
    if tab not in ("self", "students"):
        tab = "self"

    today = timezone.localdate()
    month_first = today.replace(day=1)
    month_days = cal.monthrange(today.year, today.month)[1]

    # ---- self data ----
    ta_today = TeacherAttendance.objects.filter(teacher=user, date=today).first()
    self_rows = TeacherAttendance.objects.filter(
        teacher=user, date__gte=month_first).order_by("-date")[:31]
    from .models import LeaveRequest
    leaves = LeaveRequest.objects.filter(user=user).order_by("-created_at")[:12]

    # ---- student data ----
    my_classes = SchoolClass.objects.filter(
        Q(teacher=teacher) | Q(id__in=teacher.classes.values_list("id", flat=True))
        if teacher else Q(pk__in=[]),
        school=school)
    marking_class_id = request.GET.get("class")
    marking_date = request.GET.get("date") or today.isoformat()
    students = existing = None
    marking_class = None
    if marking_class_id:
        marking_class = my_classes.filter(pk=marking_class_id).first()
        if marking_class:
            students = Student.objects.filter(
                school=school, student_class=marking_class).order_by("name")
            try:
                d = datetime.strptime(marking_date, "%Y-%m-%d").date()
            except ValueError:
                d = today
            existing = {a.student_id: a for a in Attendance.objects.filter(
                student__student_class=marking_class, date=d)}
    classes_students = {
        c.id: Student.objects.filter(student_class=c).count() for c in my_classes
    }

    ctx = {
        "tab": tab,
        "ta_today": ta_today,
        "self_rows": self_rows,
        "leaves": leaves,
        "my_classes": my_classes,
        "marking_class": marking_class,
        "students": students,
        "existing": existing,
        "marking_date": marking_date,
        "today": today,
        "classes_students": classes_students,
        "page_title": "Attendance",
        "page_subtitle": "My attendance • Student attendance",
    }
    return render(request, "results/portal/teacher_attendance.html", ctx)


@login_required
@require_POST
def teacher_self_attendance(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    action = request.POST.get("action")
    today = timezone.localdate()
    now = timezone.now()

    if action == "clock_in":
        ta, created = TeacherAttendance.objects.get_or_create(
            teacher=user, date=today,
            defaults={"login_time": now, "status": "Present"})
        if not created and not ta.login_time:
            ta.login_time = now
            ta.status = "Present"
            ta.save()
        messages.success(request, "Clocked in ✓")
    elif action == "clock_out":
        ta = TeacherAttendance.objects.filter(teacher=user, date=today).first()
        if ta and not ta.logout_time:
            ta.logout_time = now
            ta.save(update_fields=["logout_time"])
            messages.success(request, "Clocked out ✓")
        else:
            messages.warning(request, "No open clock-in for today.")
    elif action in ("leave", "offday"):
        from datetime import datetime as _dt

        from .models import LeaveRequest, Notification

        school = _school_of(user)
        if school is None:
            messages.error(
                request,
                "Your account is not linked to a school, so the leave "
                "request cannot be routed to your School Admin.",
            )
            return redirect("teacher_attendance_tabs")

        offday = action == "offday"
        raw_reason = request.POST.get("reason", "")
        reason = ("[Off-day request] " + raw_reason) if offday else raw_reason
        leave_type = "unpaid" if offday else request.POST.get("leave_type", "annual")

        start_raw = request.POST.get("start_date") or str(today)
        end_raw = request.POST.get("end_date") or start_raw
        try:
            start_d = _dt.strptime(str(start_raw), "%Y-%m-%d").date()
        except ValueError:
            start_d = today
        try:
            end_d = _dt.strptime(str(end_raw), "%Y-%m-%d").date()
        except ValueError:
            end_d = start_d
        if end_d < start_d:
            end_d = start_d
        days = (end_d - start_d).days + 1

        lr = LeaveRequest.objects.create(
            user=user, school=school,
            leave_type=leave_type,
            start_date=start_d,
            end_date=end_d,
            days_count=days,
            reason=reason,
            status="pending",
        )

        # Tell the school's admins a leave request is waiting on them.
        type_label = lr.get_leave_type_display()
        who = user.get_full_name() or user.username
        range_txt = f"{start_d:%d %b %Y}" + (
            f" – {end_d:%d %b %Y}" if end_d != start_d else "")
        for _admin in get_user_model().objects.filter(
                school=school, role="admin", is_active=True):
            Notification.objects.create(
                school=school,
                actor=user,
                message=(
                    f"📋 {who} requested {type_label} ({days} day"
                    f"{'s' if days != 1 else ''}, {range_txt}) — approve it in "
                    f"HR & Payroll → Leave Requests. Ref #{lr.pk}."
                ),
            )

        if offday:
            messages.success(request, "Off-day request submitted to the School Admin.")
        else:
            messages.success(
                request,
                f"Leave application submitted to the School Admin "
                f"({days} day{'s' if days != 1 else ''}).")
    return redirect("teacher_attendance_tabs")


@login_required
@require_POST
def teacher_student_attendance(request):
    """Class teacher only; editable until midnight of that day; idempotent."""
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    teacher = _teacher_of(user)
    school = _school_of(user)

    klass_id = request.POST.get("class")
    klass = SchoolClass.objects.filter(school=school, pk=klass_id).first()
    is_class_teacher = klass and (
        klass.teacher_id == (teacher.id if teacher else None)
        or klass in teacher.classes.all()
    )
    if not is_class_teacher:
        messages.error(request, "You are not the class teacher for this class. Contact your administrator.")
        return redirect("teacher_attendance_tabs")

    try:
        d = datetime.strptime(request.POST.get("date") or "", "%Y-%m-%d").date()
    except ValueError:
        d = timezone.localdate()
    if d < timezone.localdate():
        messages.error(request, "Past dates are locked — contact the School Admin to amend.")
        return redirect("teacher_attendance_tabs")

    saved = 0
    for key, val in request.POST.items():
        if key.startswith("status_"):
            sid = int(key.split("_", 1)[1])
            student = Student.objects.filter(pk=sid, school=school, student_class=klass).first()
            if not student:
                continue
            obj, created = Attendance.objects.update_or_create(
                student=student, date=d,
                defaults={"status": val, "updated_by": user})
            saved += 1
    messages.success(request, f"Attendance saved for {saved} students ({d}).")
    return redirect(f"/teacher/attendance/?tab=students&class={klass_id}&date={d.isoformat()}")


# =========================================================================
# PART 4.4 — Admin: Attendance Overview (teacher + student tabs)
# =========================================================================

@login_required
def admin_attendance_overview(request):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    tab = request.GET.get("tab", "teachers")
    if tab not in ("teachers", "students"):
        tab = "teachers"

    d = request.GET.get("date")
    try:
        day = datetime.strptime(d, "%Y-%m-%d").date() if d else timezone.localdate()
    except ValueError:
        day = timezone.localdate()

    teacher_rows = (TeacherAttendance.objects.filter(
        teacher__school=school, date=day).select_related("teacher"))
    student_qs = Attendance.objects.filter(
        student__school=school, date=day).select_related("student", "student__student_class")

    klass = request.GET.get("class")
    status_f = request.GET.get("status")
    if tab == "students":
        if klass:
            student_qs = student_qs.filter(student__student_class_id=klass)
        if status_f:
            student_qs = student_qs.filter(status=status_f)

    # ── Marking register (same mechanics as the former Students Attendance
    # page: Attendance.update_or_create keyed by student+date). The admin
    # picks class + stream + date; stream narrows the classes listed. ──
    streams = Stream.objects.filter(school=school).order_by("name")
    sel_stream = request.GET.get("stream") or ""
    mark_classes = SchoolClass.objects.filter(school=school).order_by("name")
    if sel_stream:
        mark_classes = mark_classes.filter(stream_id=sel_stream)

    sel_mark_class = request.GET.get("mark_class") or ""
    marking_students = []
    existing_marks = {}
    sel_mark_class_obj = None
    if sel_mark_class:
        sel_mark_class_obj = SchoolClass.objects.filter(
            pk=sel_mark_class, school=school).first()
        if sel_mark_class_obj:
            marking_students = list(
                Student.objects.filter(
                    school=school, student_class=sel_mark_class_obj
                ).order_by("name"))
            existing_marks = {
                a.student_id: a.status
                for a in Attendance.objects.filter(
                    student__in=marking_students, date=day)}

    if request.method == "POST":
        post_class = SchoolClass.objects.filter(
            pk=request.POST.get("mark_class") or "", school=school).first()
        post_day = day
        pd = request.POST.get("date")
        try:
            post_day = datetime.strptime(pd, "%Y-%m-%d").date() if pd else day
        except ValueError:
            pass
        if post_class is None:
            messages.error(request, "Choose a class before saving the register.")
            return redirect(f"{reverse('admin_attendance_overview')}?tab=students&date={post_day:%Y-%m-%d}")
        saved = 0
        for student in Student.objects.filter(school=school, student_class=post_class):
            status = request.POST.get(f"status_{student.id}")
            if status in {"Present", "Absent", "Late"}:
                Attendance.objects.update_or_create(
                    student=student, date=post_day,
                    defaults={"status": status, "updated_by": user})
                saved += 1
        messages.success(
            request,
            f"Attendance saved for {saved} student(s) in {post_class.name} on {post_day:%d %b %Y}.")
        return redirect(
            f"{reverse('admin_attendance_overview')}?tab=students&date={post_day:%Y-%m-%d}"
            f"&mark_class={post_class.pk}")

    ctx = {
        "tab": tab,
        "day": day,
        "teacher_rows": teacher_rows,
        "student_rows": student_qs.order_by("student__name")[:300],
        "classes": SchoolClass.objects.filter(school=school),
        "statuses": ["Present", "Absent", "Late"],
        "sel_class": klass or "", "sel_status": status_f or "",
        "streams": streams, "sel_stream": sel_stream,
        "mark_classes": mark_classes,
        "sel_mark_class": sel_mark_class,
        "sel_mark_class_obj": sel_mark_class_obj,
        "marking_students": marking_students,
        "existing_marks": existing_marks,
        "stats": {
            "teachers_present": teacher_rows.filter(status="Present").count(),
            "teachers_absent": teacher_rows.filter(status="Absent").count(),
            "students_present": student_qs.filter(status="Present").count(),
            "students_absent": student_qs.filter(status="Absent").count(),
            "students_late": student_qs.filter(status="Late").count(),
            "on_leave": LeaveRequestCount(school, day),
        },
        "page_title": "Attendance Overview",
        "page_subtitle": "Teachers • Students • Mark register • Daily summary",
    }
    return render(request, "results/portal/admin_attendance_overview.html", ctx)


def LeaveRequestCount(school, day):
    from .models import LeaveRequest
    return LeaveRequest.objects.filter(
        school=school, status="approved",
        start_date__lte=day, end_date__gte=day).count()


# =========================================================================
# PART 5 — Admin: Marks Entry + Approval queue
# =========================================================================

def _admin_school(request):
    school = _school_of(request.user)
    if school is None and request.user.is_superuser:
        school = School.objects.first()
    return school


@login_required
def admin_marks_entry(request):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    tab = request.GET.get("tab", "entry")
    if tab not in ("entry", "queue"):
        tab = "entry"

    classes = SchoolClass.objects.filter(school=school).select_related("stream")
    exams = Exam.objects.filter(school=school).order_by("-year", "-id")[:30]
    subjects = Subject.objects.filter(school=school)

    # Optional stream filter — narrows the class list, same pattern as
    # Upload Marks / Publish Results.
    streams = Stream.objects.filter(school=school).order_by("name")
    sel_stream = request.GET.get("stream") or request.POST.get("stream") or ""
    if sel_stream:
        classes = classes.filter(stream_id=sel_stream)

    ctx = {
        "tab": tab, "classes": classes, "exams": exams, "subjects": subjects,
        "streams": streams, "sel_stream": sel_stream,
        "page_title": "Marks Entry (Admin)",
        "page_subtitle": "Any class • Approve • Return",
    }
    if tab == "queue":
        ctx["batches"] = (MarkEntryBatch.objects.filter(school=school)
                          .exclude(status="draft")
                          .select_related("teacher", "school_class", "exam", "subject"))
        ctx["pending_count"] = ctx["batches"].filter(status="submitted").count()
        return render(request, "results/portal/admin_marks_entry.html", ctx)

    sel_class = request.GET.get("class") or request.POST.get("class")
    sel_exam = request.GET.get("exam") or request.POST.get("exam")
    sel_subject = request.GET.get("subject") or request.POST.get("subject")
    if sel_class and sel_exam and sel_subject:
        klass = get_object_or_404(SchoolClass, pk=sel_class, school=school)
        exam = get_object_or_404(Exam, pk=sel_exam, school=school)
        subject = get_object_or_404(Subject, pk=sel_subject, school=school)
        if (exam.group_exam_id
                and exam.group_exam.status in ("published", "archived")):
            messages.warning(
                request,
                f"'{exam.name}' is {exam.group_exam.get_status_display().lower()} "
                "by the group head office. Marks can no longer be changed.",
            )
            return redirect("admin_marks_entry")
        students = Student.objects.filter(school=school, student_class=klass).order_by("name")
        existing = {m.student_id: m for m in MarkEntry.objects.filter(
            school_class=klass, exam=exam, subject=subject)}

        if request.method == "POST":
            action = request.POST.get("action", "draft")
            with transaction.atomic():
                batch = _upsert_batch(school, user, klass, exam, subject)
                now = timezone.now()
                for s in students:
                    raw = (request.POST.get(f"score_{s.id}") or "").strip()
                    remark = (request.POST.get(f"remark_{s.id}") or "").strip()
                    m = existing.get(s.id) or MarkEntry(
                        teacher=user, student=s, subject=subject,
                        school_class=klass, exam=exam)
                    if raw != "":
                        val = Decimal(raw)
                        if val < 0 or val > 100:
                            messages.error(request, f"Score for {s.name} must be 0-100.")
                            return redirect(request.path)
                        m.score = val
                        m.grade = calculate_grade(val)["grade_code"]
                        m.remark = remark
                    # Admin has full rights: may edit even submitted batches
                    if action == "submit":
                        m.status = "submitted"
                        m.submitted_at = now
                    elif action == "approve":
                        m.status = "approved"
                        m.approved_at = now
                        m.approved_by = user
                    m.batch = batch
                    m.save()
                batch.teacher = batch.teacher or user
                batch.status = {"submit": "submitted", "approve": "approved"}.get(action, "draft")
                if action == "approve":
                    batch.approved_at = now
                    batch.approved_by = user
                batch.save()
                if action == "approve":
                    sync_batch_to_results(batch, approver=user)
            messages.success(request, "Marks saved.")
            stream_q = f"&stream={sel_stream}" if sel_stream else ""
            return redirect(f"{request.path}?tab=entry&class={klass.id}&exam={exam.id}&subject={subject.id}{stream_q}")
        else:
            ctx.update({
                "klass": klass, "exam": exam, "subject": subject,
                "students": students, "existing": existing,
                "is_admin": True,
                "sibling_classes": _same_name_class_hint(school, klass),
            })
    return render(request, "results/portal/admin_marks_entry.html", ctx)


@login_required
@require_POST
def admin_marks_batch_action(request, batch_id, action):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    batch = get_object_or_404(MarkEntryBatch, pk=batch_id, school=school)
    # The group head office may publish a joint exam before every campus has
    # finished approvals. A school admin must still be able to approve and
    # publish its own results; only mark editing is closed.
    now = timezone.now()
    if action == "approve":
        with transaction.atomic():
            batch.status = "approved"
            batch.approved_at = now
            batch.approved_by = user
            batch.entries.update(status="approved", approved_at=now, approved_by=user)
            written = sync_batch_to_results(batch, approver=user)
        messages.success(
            request, f"Batch approved ✓ — {written} mark(s) now on the report cards.")
    elif action == "return":
        batch.status = "returned"
        batch.entries.update(status="returned")
        messages.success(request, "Batch returned to the teacher for correction.")
    elif action == "delete":
        batch.entries.all().delete()
        batch.delete()
        messages.success(request, "Batch deleted.")
    else:
        messages.error(request, "Unknown action.")
        return redirect("admin_marks_entry")
    batch.save()
    return redirect("/school-admin/marks-entry/?tab=queue")


@login_required
@require_POST
def admin_marks_bulk_approve(request):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    ids = request.POST.getlist("batch")
    now = timezone.now()
    batches = list(MarkEntryBatch.objects.filter(
        school=school, pk__in=ids, status="submitted"
    ))
    written = 0
    with transaction.atomic():
        for batch in batches:
            batch.status = "approved"
            batch.approved_at = now
            batch.approved_by = user
            batch.save(update_fields=["status", "approved_at", "approved_by"])
            batch.entries.update(status="approved", approved_at=now, approved_by=user)
            written += sync_batch_to_results(batch, approver=user)
    messages.success(
        request, f"{len(batches)} batch(es) approved — {written} mark(s) published to report cards.")
    return redirect("/school-admin/marks-entry/?tab=queue")


# =========================================================================
# PART 6 — Teacher profile (photo, editable fields)
# =========================================================================

@login_required
def teacher_profile(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    teacher = _teacher_of(user)
    if request.method == "POST":
        form = TeacherProfileForm(request.POST, request.FILES, instance=teacher, user=user)
        if form.is_valid():
            form.save()
            messages.success(request, "Profile updated — changes are live in Teachers & Staff too.")
            return redirect("teacher_profile")
    else:
        form = TeacherProfileForm(instance=teacher, user=user)
    return render(request, "results/portal/teacher_profile.html", {
        "form": form, "teacher": teacher,
        "page_title": "My Profile",
        "page_subtitle": "Editable: photo, name, email, phone, bio",
    })


from django import forms as djforms


class TeacherProfileForm(djforms.ModelForm):
    first_name = djforms.CharField(required=False, max_length=150)
    last_name = djforms.CharField(required=False, max_length=150)

    class Meta:
        model = Teacher
        fields = ["photo", "email"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.initial["first_name"] = user.first_name
            self.initial["last_name"] = user.last_name

    def save(self, commit=True):
        teacher = super().save(commit)
        user = self._user
        user.first_name = self.cleaned_data.get("first_name", "")[:150]
        user.last_name = self.cleaned_data.get("last_name", "")[:150]
        user.email = teacher.email or user.email
        user.save(update_fields=["first_name", "last_name", "email"])
        # keep Teacher.full_name in sync (single source: User + Teacher)
        teacher.full_name = (user.get_full_name() or teacher.full_name or "").strip()[:200]
        teacher.save(update_fields=["full_name"])
        return teacher


def _form_user_patcher(form, user):
    form._user = user


_orig_init = TeacherProfileForm.__init__


def _patched_init(self, *args, **kwargs):
    user = kwargs.pop("user", None)
    _orig_init(self, *args, **kwargs)
    self._user = user


TeacherProfileForm.__init__ = _patched_init


# =========================================================================
# PART 7 — Teacher settings
# =========================================================================

@login_required
def teacher_settings(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    section = request.POST.get("section") or request.GET.get("section", "profile")

    if request.method == "POST":
        if section == "account":
            pw1 = request.POST.get("new_password1", "")
            pw2 = request.POST.get("new_password2", "")
            if pw1 != pw2:
                messages.error(request, "Passwords do not match.")
            elif len(pw1) < 8:
                messages.error(request, "Password must be at least 8 characters.")
            else:
                user.set_password(pw1)
                user.save(update_fields=["password"])
                update_session_auth_hash(request, user)
                messages.success(request, "Password changed ✓")
        elif section == "notifications":
            from modules.communication.models import NotificationPreference
            pref, _ = NotificationPreference.objects.get_or_create(user=user)
            pref.sms_enabled = request.POST.get("sms") == "on"
            pref.email_enabled = request.POST.get("email") == "on"
            pref.digest_type = request.POST.get("digest", "instant")
            pref.save()
            messages.success(request, "Notification preferences saved ✓")
        elif section == "preferences":
            user.timezone = request.POST.get("timezone", "Africa/Nairobi")[:40]
            user.save(update_fields=["timezone"])
            messages.success(request, "Preferences saved ✓")
        return redirect("teacher_settings")

    prefs = None
    try:
        from modules.communication.models import NotificationPreference
        prefs = NotificationPreference.objects.get(user=user)
    except Exception:
        pass
    return render(request, "results/portal/teacher_settings.html", {
        "section": section, "prefs": prefs,
        "page_title": "Settings",
        "page_subtitle": "Profile • Account • Notifications • Preferences",
    })


# =========================================================================
# PART 8 — Module lock / upgrade page
# =========================================================================

LOCKABLE_MODULES = {
    "transport": {
        "label": "Transport & Fleet",
        "icon": "🚌",
        "features": ["Routes, vehicles and driver records",
                     "Student transport allocation",
                     "Live route status and alerts",
                     "Transport attendance reports"],
    },
    "health": {
        "label": "Health & Medical Records",
        "icon": "🏥",
        "features": ["Digital health passports",
                     "Sick-bay visits and treatments",
                     "Immunisation and wellness tracking",
                     "Parent health notifications"],
    },
    "erp": {
        "label": "ERP & Operations",
        "icon": "📦",
        "features": ["Asset register, assignments and depreciation",
                     "Procurement and purchase orders",
                     "Stores, inventory and stock alerts",
                     "Staff performance reviews and exit requests"],
    },
    "library": {
        "label": "Library Management",
        "icon": "📚",
        "features": ["Full catalogue management",
                     "Borrowing and returns",
                     "Overdue reminders",
                     "Reading analytics"],
    },
    "sports": {
        "label": "Sports & Co-curricular",
        "icon": "🏅",
        "features": ["Teams, clubs and activities",
                     "Fixtures and events calendar",
                     "Participation tracking",
                     "Achievements records"],
    },
    "accommodation": {
        "label": "Accommodation & Boarding",
        "icon": "🛏",
        "features": ["Dorm management",
                     "Bed allocation",
                     "Boarding registers",
                     "Matron reports"],
    },
    "discipline": {
        "label": "Discipline & Behaviour",
        "icon": "⚖",
        "features": ["Incident tracking",
                     "Action workflows",
                     "Parent notifications",
                     "Behaviour analytics"],
    },
    "alumni": {
        "label": "Alumni & Fundraising",
        "icon": "🎓",
        "features": ["Alumni registry",
                     "Fundraising campaigns",
                     "Event management",
                     "Donation tracking"],
    },
    "boardroom": {
        "label": "Boardroom & Meetings",
        "icon": "🏛",
        "features": ["Meeting scheduling",
                     "Minutes and actions",
                     "Video links",
                     "Governance reports"],
    },
    "communication": {
        "label": "Communication & Alerts",
        "icon": "💬",
        "features": ["Direct, group and broadcast messaging",
                     "Automated alert triggers",
                     "In-app notifications",
                     "Delivery logs and read receipts"],
    },
    "analytics": {
        "label": "Analytics",
        "icon": "📊",
        "features": ["Performance dashboards",
                     "Trend and comparison charts",
                     "Class and subject breakdowns",
                     "Exportable reports"],
    },
    "results": {
        "label": "Results Management",
        "icon": "📝",
        "features": ["Exam results and histories",
                     "Marks upload and summaries",
                     "Report cards",
                     "Publishing and notifications"],
    },
    "marks": {
        "label": "Marks Entry",
        "icon": "✏️",
        "features": ["Enter and submit marks for approval",
                     "Draft saving and batch tracking",
                     "Returned-batch corrections",
                     "Class and subject scoping"],
    },
    "exams": {
        "label": "Exams & Assessments",
        "icon": "🗂",
        "features": ["Exam registration and scheduling",
                     "Assessment records",
                     "Max-score configuration",
                     "Term and year organisation"],
    },
    "timetable": {
        "label": "Timetable",
        "icon": "🕐",
        "features": ["Full school timetable grid",
                     "Personal teaching schedule",
                     "Room and slot management",
                     "Printable exports"],
    },
    "curriculum": {
        "label": "Curriculum & Planning",
        "icon": "🧠",
        "features": ["Scheme of work builder",
                     "Lesson plans",
                     "Curriculum coverage tracking",
                     "Approval workflow"],
    },
    "teachers": {
        "label": "Teacher Records",
        "icon": "👩‍🏫",
        "features": ["Teacher profiles and histories",
                     "Performance records",
                     "Workload overview",
                     "Exportable registers"],
    },
    "attendance": {
        "label": "Attendance Records",
        "icon": "📋",
        "features": ["Daily and weekly registers",
                     "Attendance analytics",
                     "Parent notifications",
                     "Downloadable reports"],
    },
    "elections": {
        "label": "Elections",
        "icon": "🗳",
        "features": ["Candidate and voter management",
                     "Live vote counting",
                     "Results announcement",
                     "Audit trail"],
    },
    "approvals": {
        "label": "Exam Approval",
        "icon": "✔",
        "features": ["Approval queue for marks",
                     "Reviewer workflows",
                     "Audit history",
                     "Bulk actions"],
    },
    "sms": {
        "label": "SMS Channel",
        "icon": "📩",
        "features": ["Bulk parent SMS",
                     "Templates and placeholders",
                     "Delivery logs",
                     "Cost tracking"],
    },
}


# LOCKABLE_MODULES key -> TeacherPermission/StaffPermission field that the
# School Admin's Staff Permissions card uses to grant the same module.
_PERM_KEY_TO_FIELD = {
    "marks": "can_upload_marks",
    "results": "can_view_results",
    "exams": "can_manage_exams",
    "attendance": "can_mark_attendance",
    "timetable": "can_view_timetable",
    "analytics": "can_view_analytics",
    "communication": "can_access_communication",
    "discipline": "can_access_discipline",
    "library": "can_access_library",
    "sports": "can_access_sports",
    "curriculum": "can_access_curriculum",
    "transport": "can_access_transport",
    "health": "can_access_health",
    "erp": "can_access_erp",
    "accommodation": "can_access_accommodation",
    "elections": "can_manage_elections",
    "approvals": "can_manage_approvals",
}


def school_module_locked(user, key):
    """True when the school's plan/feature matrix excludes this module.

    Read-only lookup (no get): a missing row means nothing is locked.
    """
    school = _school_of(user)
    if school is None:
        return False
    if getattr(user, "is_superuser", False):
        return False
    try:
        from .feature_access import access_row
        fa = access_row(school)
        return fa is not None and not getattr(fa, key, True)
    except Exception:
        return False


@login_required
def module_locked(request, key):
    """Professional upgrade page — leaks no module data."""
    user = request.user
    meta = LOCKABLE_MODULES.get(key)
    if meta is None:
        # Never 404: a locked click must always land on the Access-Denied
        # experience, so unknown/stale keys get a generic card instead.
        meta = {
            "label": "This module",
            "icon": "🔒",
            "features": ["Full access to every feature on upgrade",
                         "Onboarding and data migration support",
                         "Priority support channel"],
        }
    school = _school_of(user)
    locked = school_module_locked(user, key)
    # Staff-permission denial (school admin toggled this person off) vs plan
    # lock: the copy and CTAs differ — an admin grant fixes the former.
    perm_denied = False
    try:
        if getattr(user, "role", None) == "teacher" and not locked:
            from .views import _perm_record_for
            perm = _perm_record_for(user)
            perm_denied = perm is not None and not getattr(
                perm, _PERM_KEY_TO_FIELD.get(key, ""), False)
    except Exception:
        perm_denied = False
    if request.GET.get("reason") == "perm":
        perm_denied = True
    plan = None
    try:
        from .plans import plan_for_school
        plan, _sub = plan_for_school(school)
    except Exception:
        pass
    if user.is_authenticated and school:
        ModuleAccessLog.objects.create(
            school=school, user=user, module_clicked=key[:60], was_locked=locked)
    # Sidebar clicks open this as a popup (fetch + X-Requested-With); direct
    # visits still get the full upgrade page.
    template = "results/portal/partials/module_locked_card.html" \
        if request.headers.get("x-requested-with") == "XMLHttpRequest" \
        else "results/portal/module_locked.html"
    return render(request, template, {
        "module": meta, "module_key": key, "locked": locked,
        "perm_denied": perm_denied,
        "plan_name": getattr(plan, "name", None) or "current",
        "page_title": f"{meta['label']} — Access",
    })


# =========================================================================
# PART 9 — Teacher report cards
# =========================================================================

def _teacher_report_classes(teacher, school):
    if teacher is None:
        return SchoolClass.objects.none()
    class_ids = set(teacher.classes.values_list("id", flat=True)) | set(
        SchoolClass.objects.filter(teacher=teacher).values_list("id", flat=True))
    return SchoolClass.objects.filter(school=school, id__in=class_ids)


def _class_published_exams(school, klass):
    """Published exams for a class, newest first (latest publication wins)."""
    pubs = (ResultPublication.objects
            .filter(school=school, school_class=klass, exam__isnull=False)
            .select_related("exam", "exam__term")
            .order_by("-published_at"))
    newest = {}
    for pub in pubs:
        newest.setdefault(pub.exam_id, pub)
    exams = [pub.exam for pub in newest.values() if pub.status == "published"]
    exams.sort(key=lambda e: (e.year or 0, e.id), reverse=True)
    return exams


def _teacher_exam_for(request, school, klass):
    """Published exam matching ?exam=... or the newest one; None if locked."""
    exams = _class_published_exams(school, klass)
    wanted = (request.GET.get("exam") or "").strip()
    if wanted:
        chosen = next((e for e in exams if str(e.id) == wanted), None)
        return chosen
    return exams[0] if exams else None


@login_required
def teacher_report_cards(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    teacher = _teacher_of(user)
    school = _school_of(user)
    classes = _teacher_report_classes(teacher, school)
    from .views import report_card_term_options, report_card_year_options
    terms = report_card_term_options(school)
    school_exams = list(Exam.objects.filter(school=school).select_related("term"))
    years = report_card_year_options(school, school_exams, terms)
    sel_class = (request.GET.get("class") or "").strip()
    sel_student = (request.GET.get("student") or "").strip()
    sel_term = (request.GET.get("term") or "").strip()
    sel_year = (request.GET.get("year") or "").strip()
    # The student list always has options: all learners in the teacher's
    # classes before a class is picked, then that class's learners.
    student_options = Student.objects.filter(school=school).order_by("name")
    class_ids = list(classes.values_list("id", flat=True))
    if sel_class.isdigit():
        klass = classes.filter(pk=sel_class).first()
        if klass:
            student_options = student_options.filter(student_class=klass)
    elif class_ids:
        student_options = student_options.filter(student_class_id__in=class_ids)
    ctx = {
        "classes": classes,
        "terms": terms[:24],
        "years": years,
        "student_options": student_options,
        "selected_class": sel_class,
        "selected_student": sel_student,
        "selected_term": sel_term,
        "selected_year": sel_year,
        "page_title": "Report Cards",
        "page_subtitle": "Visible after the School Admin publishes results",
    }
    if sel_class:
        klass = classes.filter(pk=sel_class).first()
        if klass:
            published_exams = _class_published_exams(school, klass)
            filtered = published_exams
            if sel_term.isdigit():
                filtered = [e for e in filtered if e.term_id == int(sel_term)]
            if sel_year.isdigit():
                filtered = [e for e in filtered if str(e.year) == sel_year]
            chosen = None
            wanted_exam = (request.GET.get("exam") or "").strip()
            if wanted_exam:
                chosen = next((e for e in filtered if str(e.id) == wanted_exam), None)
            if chosen is None and filtered:
                chosen = filtered[0]
            published = chosen is not None
            students_qs = (Student.objects.filter(
                school=school, student_class=klass).order_by("name"))
            ctx["klass"] = klass
            ctx["published"] = published
            ctx["has_publications"] = bool(published_exams)
            ctx["chosen_exam"] = chosen
            ctx["exam_id"] = chosen.id if chosen else ""
            if sel_student.isdigit():
                students_qs = students_qs.filter(pk=sel_student)
            ctx["students"] = students_qs
    return render(request, "results/portal/teacher_report_cards.html", ctx)


def _check_teacher_class_access(user, klass):
    teacher = _teacher_of(user)
    return klass and klass.school_id == _school_of(user).id and klass in (
        set(teacher.classes.all()) | set(
            SchoolClass.objects.filter(teacher=teacher)))


def _render_report_pdf(school, student, exam, request):
    """One student's PDF via the existing report-card pipeline (pisa)."""
    from xhtml2pdf import pisa
    from .report_cards import ReportCardCache, build_report_card_context
    from .report_exports import _link_callback as _pdf_link_callback
    ctx = build_report_card_context(student, exam, school, cache=ReportCardCache(), request=request)
    if not ctx.get("rows"):
        return None
    html = render_to_string("results/report_cards_bulk_print.html", {
        "cards": [render_to_string("results/report_card_body.html", ctx)],
        "failures": [], "error": "", "school": school, "exam": exam,
        "count": 1, "title": "Report Card", "pdf": True,
    })
    buffer = BytesIO()
    status = pisa.CreatePDF(html, dest=buffer, link_callback=_pdf_link_callback)
    if status.err:
        return None
    return buffer.getvalue()


def _published_exam_for(school, klass):
    pub = ResultPublication.objects.filter(
        school=school, school_class=klass, status="published").first()
    return (pub.exam if pub else None) or Exam.objects.filter(school=school).order_by("-id").first()


@login_required
def teacher_report_card_pdf(request, student_id):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    school = _school_of(user)
    student = get_object_or_404(Student, pk=student_id, school=school)
    klass = student.student_class
    if not klass or not _check_teacher_class_access(user, klass):
        messages.error(request, "You are not assigned to this class.")
        return redirect("teacher_report_cards")
    exam = _teacher_exam_for(request, school, klass)
    if exam is None:
        messages.warning(request, "Results for this class have not been published yet.")
        return redirect("teacher_report_cards")
    pdf = _render_report_pdf(school, student, exam, request)
    if pdf is None:
        messages.warning(request, "No report card could be generated for this student.")
        return redirect("teacher_report_cards")
    from .audit import log_event, EVENT_TYPE_REPORT_CARD
    log_event(user, school, f"Generated report card (PDF): {student.name}",
              action_type=EVENT_TYPE_REPORT_CARD, module="academic_hub",
              model_name="ReportCard", object_id=student.id,
              details=f"class {klass}", request=request)
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="report_card_{student.student_id or student.id}.pdf"'
    return resp


@login_required
def teacher_report_card_zip(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    school = _school_of(user)
    klass = SchoolClass.objects.filter(
        pk=request.GET.get("class"), school=school).first()
    if not klass or not _check_teacher_class_access(user, klass):
        messages.error(request, "You are not assigned to this class.")
        return redirect("teacher_report_cards")
    exam = _teacher_exam_for(request, school, klass)
    if exam is None:
        messages.warning(request, "Results have not been published yet.")
        return redirect("teacher_report_cards")
    students = Student.objects.filter(school=school, student_class=klass)
    sel_student = (request.GET.get("student") or "").strip()
    if sel_student.isdigit():
        students = students.filter(pk=sel_student)
    buf = BytesIO()
    made = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for s in students:
            pdf = _render_report_pdf(school, s, exam, request)
            if pdf:
                zf.writestr(f"{s.student_id or s.id}_{s.name}.pdf", pdf)
                made += 1
    if not made:
        messages.warning(request, "No report cards could be generated.")
        return redirect("teacher_report_cards")
    from .audit import log_event, EVENT_TYPE_REPORT_CARD
    log_event(user, school, f"Generated report cards (ZIP): {klass.name}",
              action_type=EVENT_TYPE_REPORT_CARD, module="academic_hub",
              model_name="ReportCard", details=f"{made} student(s)",
              request=request)
    resp = HttpResponse(buf.getvalue(), content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="report_cards_{klass.name}.zip"'
    return resp


@login_required
def teacher_report_card_print(request):
    """One combined print-ready page (same HTML the PDF pipeline uses)."""
    from .report_cards import ReportCardCache, build_report_card_context
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    school = _school_of(user)
    klass = SchoolClass.objects.filter(
        pk=request.GET.get("class"), school=school).first()
    if not klass or not _check_teacher_class_access(user, klass):
        messages.error(request, "You are not assigned to this class.")
        return redirect("teacher_report_cards")
    exam = _teacher_exam_for(request, school, klass)
    if exam is None:
        messages.warning(request, "Results have not been published yet.")
        return redirect("teacher_report_cards")
    cache = ReportCardCache()
    cards, failures = [], []
    students = Student.objects.filter(school=school, student_class=klass)
    sel_student = (request.GET.get("student") or "").strip()
    if sel_student.isdigit():
        students = students.filter(pk=sel_student)
    for s in students:
        ctx = build_report_card_context(s, exam, school, cache=cache, request=request)
        if ctx.get("rows"):
            cards.append(render_to_string("results/report_card_body.html", ctx))
        else:
            failures.append({"name": s.name, "reason": "no marks recorded"})
    from .audit import log_event, EVENT_TYPE_REPORT_CARD
    log_event(user, school, f"Generated report cards (print): {klass.name}",
              action_type=EVENT_TYPE_REPORT_CARD, module="academic_hub",
              model_name="ReportCard", details=f"{len(cards)} student(s)",
              request=request)
    return render(request, "results/report_cards_bulk_print.html", {
        "cards": cards, "failures": failures, "error": "",
        "school": school, "exam": exam, "count": len(cards),
        "title": f"Report Cards — {klass.name}", "pdf": False,
    })


def _teacher_export_scope(request, school):
    """Resolve (klass, exam, students, error) for a teacher report card export."""
    from .report_card_exports import REPORT_CARD_EXPORT_MAX_STUDENTS

    raw_class = (request.GET.get("class") or "").strip()
    klass = (SchoolClass.objects.filter(pk=raw_class, school=school).first()
             if raw_class.isdigit() else None)
    if not klass or not _check_teacher_class_access(request.user, klass):
        return None, None, None, "You are not assigned to this class."
    published = _class_published_exams(school, klass)
    sel_term = (request.GET.get("term") or "").strip()
    sel_year = (request.GET.get("year") or "").strip()
    if sel_term.isdigit():
        published = [e for e in published if e.term_id == int(sel_term)]
    if sel_year.isdigit():
        published = [e for e in published if str(e.year) == sel_year]
    wanted = (request.GET.get("exam") or "").strip()
    chosen = next((e for e in published if str(e.id) == wanted), None) if wanted else None
    if chosen is None and not wanted and published:
        chosen = published[0]
    if chosen is None:
        return klass, None, None, "Results for this class have not been published yet."
    students = Student.objects.filter(
        school=school, student_class=klass).order_by("name")
    sel_student = (request.GET.get("student") or "").strip()
    if sel_student.isdigit():
        students = students.filter(pk=int(sel_student))
    students = list(students[:REPORT_CARD_EXPORT_MAX_STUDENTS])
    if not students:
        return klass, chosen, [], "No students match the selected filters."
    return klass, chosen, students, ""


def _teacher_export_response(request, ext):
    from . import report_card_exports as rce

    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    school = _school_of(user)
    klass, exam, students, error = _teacher_export_scope(request, school)
    if error:
        messages.error(request, error)
        return redirect("teacher_report_cards")
    term_label = exam.term.name if exam.term else ""
    pack = rce.build_report_card_export_pack(
        school, exam, students, class_label=klass.name,
        term_label=term_label)
    if not pack["sections"]:
        messages.warning(request, "No report cards could be generated for this class.")
        return redirect("teacher_report_cards")
    from .audit import log_event, EVENT_TYPE_REPORT_CARD
    label = "PDF" if ext == "pdf" else "Excel"
    log_event(user, school,
              f"Generated report card export ({label}): {klass.name}",
              action_type=EVENT_TYPE_REPORT_CARD, module="academic_hub",
              model_name="ReportCard",
              details=f"{pack['students_count']} student(s), exam {exam}",
              request=request)
    filename = rce.export_filename(school, exam, klass.name, ext)
    if ext == "pdf":
        return rce.report_card_pdf_response(pack, filename)
    return rce.report_card_xlsx_response(pack, filename)


@login_required
def teacher_report_cards_export_pdf(request):
    return _teacher_export_response(request, "pdf")


@login_required
def teacher_report_cards_export_xlsx(request):
    return _teacher_export_response(request, "xlsx")


# =========================================================================
# PART 10 — Admin: Publish Results
# =========================================================================

def _resolve_selection_target(school, sel_class, sel_stream):
    """Resolve the class/stream dropdown into (kind, target).

    kind is "class" (target = SchoolClass) or "stream" (target = Stream).
    Falls back to (None, None) when the ids do not belong to this school.
    """
    if sel_stream:
        stream = Stream.objects.filter(pk=sel_stream, school=school).first()
        if stream:
            return "stream", stream
    if sel_class:
        klass = SchoolClass.objects.filter(pk=sel_class, school=school).first()
        if klass:
            return "class", klass
    return None, None


def _publish_checklist(school, target_kind, target, exam):
    """Pre-publish verification (Part 10.2).

    target may be a SchoolClass or a Stream; for a Stream the checklist
    aggregates every class in that stream.

    Marks are reconciled from BOTH approval pipelines so manual entry,
    structured marks entry, and Excel uploads are treated identically:

      - ``Result`` rows approved via ``ResultApproval`` (created by manual
        "Add Result" AND by the Excel "Upload Marks" flow), and
      - ``MarkEntry`` rows with status="approved" (structured marks entry).

    A mark counts as approved when either pipeline approves it; a mark is
    pending only when it exists but is approved in neither.
    """
    if exam is None:
        exam = Exam.objects.filter(school=school).order_by("-id").first()

    if target_kind == "stream":
        classes_in_stream = SchoolClass.objects.filter(school=school, stream=target)
        students = Student.objects.filter(
            school=school, student_class__in=classes_in_stream)
        mark_entries = MarkEntry.objects.filter(
            exam=exam, school_class__in=classes_in_stream)
        label = target.name
    else:
        students = Student.objects.filter(school=school, student_class=target)
        mark_entries = MarkEntry.objects.filter(school_class=target, exam=exam)
        label = target.name if target else ""

    student_ids = set(students.values_list("id", flat=True))

    # Pipeline 1: Result rows carrying a ResultApproval decision.
    # Result rows themselves are existence evidence for both the manual
    # entry flow and the Excel upload flow (upload_marks upserts Results).
    result_rows = Result.objects.filter(exam=exam, student_id__in=student_ids)
    result_approved_ids = set(
        ResultApproval.objects.filter(
            result__in=result_rows, status="approved",
        ).values_list("result__student_id", flat=True)
    )
    result_any_ids = set(result_rows.values_list("student_id", flat=True))

    # Pipeline 2: structured MarkEntry workflow.
    me_approved_ids = set(
        mark_entries.filter(status="approved").values_list("student_id", flat=True)
    )
    me_any_ids = set(mark_entries.values_list("student_id", flat=True))

    # Union: a student is "complete" when approved in either pipeline.
    approved_union = result_approved_ids | me_approved_ids
    # Pending = marks exist somewhere but neither pipeline approved them yet.
    pending = len((result_any_ids | me_any_ids) - approved_union)
    # Incomplete = students with NO mark anywhere for this exam.
    incomplete = [s for s in students if s.id not in (result_any_ids | me_any_ids)]

    total = len(student_ids)
    approved = len(approved_union)
    subjects_required = Subject.objects.filter(school=school).count()
    return {
        "exam": exam, "total": total, "approved": approved,
        "pending": pending,
        "incomplete_students": incomplete,
        "can_publish": total > 0 and approved > 0 and len(incomplete) == 0 and pending == 0,
        "subjects_required": subjects_required,
        "label": label,
    }


def sync_batch_to_results(batch, approver=None):
    """Write an approved marks batch into ``Result`` rows.

    Structured marks entry (teacher portal) stores ``MarkEntry`` rows, while
    report cards, publishing and the family portals all read ``Result``.
    Approval is the point where the two meet — without this sync the marks
    are approved but can never appear on a report card.

    Returns the number of Result rows written.
    """
    from .grading import get_active_system

    try:
        grading_system = get_active_system(batch.school)
    except Exception:  # noqa: BLE001 — legacy grading still works
        grading_system = None

    now = timezone.now()
    term = getattr(batch.exam, "term", None)
    exam_date = term.end_date if term else None
    written = 0
    result_ids = []
    entries = (batch.entries.exclude(score__isnull=True)
               .select_related("student", "subject"))
    for entry in entries:
        result, created = Result.objects.get_or_create(
            student=entry.student,
            subject=entry.subject,
            exam=batch.exam,
            defaults={
                "school": batch.school,
                "marks": float(entry.score),
                "is_submitted": True,
                "grading_system": grading_system,
                "exam_date": exam_date,
            },
        )
        if not created:
            fields = {
                "marks": float(entry.score),
                "school": batch.school,
                "is_submitted": True,
            }
            # The results list shows the sitting date; backfill it when the
            # marks came from a batch and the row had none.
            if exam_date and result.exam_date is None:
                fields["exam_date"] = exam_date
            Result.objects.filter(pk=result.pk).update(**fields)
        else:
            # Creating with submitted_by would raise a second, pending
            # ResultApproval (post_save signal); the batch approval already
            # IS the approval for these marks, so record provenance silently.
            Result.objects.filter(pk=result.pk).update(submitted_by=batch.teacher)
        result_ids.append(result.pk)
        written += 1

    if result_ids:
        # The Exam Results list only reads results carrying an approved
        # ResultApproval, so the batch decision has to leave one behind for
        # every student — otherwise the marks are approved and still invisible
        # in the results list. Pending ones are settled; missing ones created.
        existing = {
            a.result_id: a
            for a in ResultApproval.objects.filter(result_id__in=result_ids)
        }
        for result_id in result_ids:
            approval = existing.get(result_id)
            if approval is None:
                ResultApproval.objects.create(
                    result_id=result_id,
                    status="approved",
                    submitted_by=batch.teacher,
                    approved_by=approver,
                    approved_at=now,
                    remarks=(f"Approved with {batch.subject.name} marks batch "
                             f"for {batch.school_class.name}."),
                )
            elif approval.status != "approved":
                approval.status = "approved"
                approval.approved_by = approver
                approval.approved_at = now
                approval.save(update_fields=[
                    "status", "approved_by", "approved_at", "updated_at",
                ])
    return written


def _publish_back_url(pub):
    """Redirect back to the Publish Results page for the publication's scope."""
    return f"/school-admin/publish-results/?class={pub.school_class_id}"


def _resolve_publish_exam(school, raw_exam):
    """The chosen school exam, or the latest one when no exam is chosen."""
    qs = Exam.objects.filter(school=school)
    raw_exam = str(raw_exam or "").strip()
    exam = qs.filter(pk=raw_exam).first() if raw_exam.isdigit() else None
    return exam or qs.order_by("-id").first()


@login_required
def admin_publish_results(request):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    classes = SchoolClass.objects.filter(school=school)
    streams = Stream.objects.filter(school=school).order_by("name")
    # Un-sliced queryset for lookups; the template dropdown uses the
    # separately-sliced exams_dd below (a sliced qs cannot be re-filtered).
    exams_all = Exam.objects.filter(school=school).order_by("-year", "-id")
    exams_dd = exams_all[:30]

    ctx = {
        "classes": classes, "exams": exams_dd, "streams": streams,
        "page_title": "Publish Results",
        "page_subtitle": "Checklist • Publish • Notify • Log",
    }
    sel_class = request.GET.get("class") or ""
    sel_stream = request.GET.get("stream") or ""
    sel_exam = request.GET.get("exam") or ""
    target_kind, target = _resolve_selection_target(school, sel_class, sel_stream)
    if target is not None:
        exam = _resolve_publish_exam(school, sel_exam)
        if exam is not None:
            publication = ResultPublication.objects.filter(
                school=school, exam=exam)
            if target_kind == "class":
                publication = publication.filter(school_class=target)
            else:
                publication = publication.filter(school_class__stream=target)
            publication = publication.order_by("-published_at").first()
        else:
            publication = None
        ctx.update({
            "target_kind": target_kind,
            "target": target,
            "sel_stream": target.pk if target_kind == "stream" else "",
            "exam_sel": exam,
            "checklist": _publish_checklist(school, target_kind, target, exam),
            "publication": publication,
        })
    ctx["log"] = (ResultNotification.objects.filter(
        publication__school=school).select_related("student", "publication")[:100])
    return render(request, "results/portal/admin_publish_results.html", ctx)



@login_required
@require_POST
def admin_publish_confirm(request):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    sel_class = request.POST.get("class") or ""
    sel_stream = request.POST.get("stream") or ""
    target_kind, target = _resolve_selection_target(school, sel_class, sel_stream)
    exam = _resolve_publish_exam(school, request.POST.get("exam"))
    if target is None or exam is None:
        messages.error(request, "Choose a class and an exam before publishing.")
        return redirect("admin_publish_results")
    check = _publish_checklist(school, target_kind, target, exam)
    if not check["can_publish"]:
        messages.error(request, "Cannot publish — resolve the checklist issues first.")
        back = (f"stream={target.id}" if target_kind == "stream"
                else f"class={target.id}")
        return redirect(f"/school-admin/publish-results/?{back}&exam={exam.id}")

    def _already_live(klass):
        latest = (ResultPublication.objects
                  .filter(school=school, school_class=klass, exam=exam)
                  .order_by("-published_at").first())
        return bool(latest and latest.status == "published")

    # ResultPublication.school_class is NOT NULL, so a stream publish fans
    # out into one publication per class in the stream — every student keeps
    # a class-scoped publication row that the portals' is_published() check
    # understands.
    published_labels = []
    with transaction.atomic():
        if target_kind == "stream":
            classes_in_stream = list(
                SchoolClass.objects.filter(school=school, stream=target)
            )
            pubs_by_class_id = {}
            for klass in classes_in_stream:
                if _already_live(klass):
                    continue
                pub = ResultPublication.objects.create(
                    school=school,
                    school_class=klass,
                    exam=exam,
                    term=(exam.term.name if exam.term else ""),
                    year=exam.year,
                    published_by=user, status="published")
                pubs_by_class_id[klass.id] = pub
            students = Student.objects.filter(
                school=school, student_class__in=classes_in_stream
            ).select_related("student_class")
            rows = []
            for s in students:
                pub = pubs_by_class_id.get(s.student_class_id)
                if pub is None:
                    continue
                for ch in ("sms", "email", "in_app"):
                    rows.append(ResultNotification(
                        publication=pub, student=s, channel=ch,
                        status="pending", recipient_label=s.parent_name or s.name))
            ResultNotification.objects.bulk_create(rows)
        elif _already_live(target):
            messages.info(
                request,
                f"Results for {target.name} ({exam.name}) are already published.")
            return redirect(
                f"/school-admin/publish-results/?class={target.id}&exam={exam.id}")
        else:
            pub = ResultPublication.objects.create(
                school=school,
                school_class=target,
                exam=exam,
                term=(exam.term.name if exam.term else ""),
                year=exam.year,
                published_by=user, status="published")
            students = Student.objects.filter(school=school, student_class=target)
            rows = []
            for s in students:
                for ch in ("sms", "email", "in_app"):
                    rows.append(ResultNotification(
                        publication=pub, student=s, channel=ch,
                        status="pending", recipient_label=s.parent_name or s.name))
            ResultNotification.objects.bulk_create(rows)
    label = check.get("label") or target.name
    messages.success(request, f"Results published for {label}. Send notifications below.")
    back = (f"stream={target.id}" if target_kind == "stream"
            else f"class={target.id}")
    return redirect(f"/school-admin/publish-results/?{back}&exam={exam.id}")


@login_required
@require_POST
def admin_send_notifications(request, pub_id):
    """Batched send with per-row skip/fail logging — never crashes."""
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    pub = get_object_or_404(ResultPublication, pk=pub_id, school=school)
    channels = request.POST.getlist("channels") or ["sms", "email", "in_app"]
    custom = request.POST.get("message", "")
    sent = failed = skipped = 0

    for n in pub.notifications.select_related("student"):
        if n.status == "sent":
            continue
        s = n.student
        if n.channel == "in_app":
            suser = getattr(s, "user", None)
            if suser is not None:
                try:
                    from modules.communication.models import Notification as AppNotification
                    AppNotification.objects.create(
                        school=s.school, user=suser,
                        title="Results published",
                        body=custom or f"Results for {s.name} have been published.",
                        notification_type="success")
                except Exception:
                    pass
            sent += 1
            n.status, n.sent_at = "sent", timezone.now()
            n.save()
            continue
        if n.channel == "sms":
            phone = (s.parent_phone or "").strip()
            if not phone:
                n.status, n.error = "skipped", "No parent phone on record"
                n.save(); skipped += 1
                continue
            ok = False
            try:
                from modules.sms.services import enqueue_sms
                enqueue_sms(
                    school=s.school, sender=user, phone=phone,
                    recipient_name=s.parent_name or s.name,
                    message=custom or f"Results published for {s.name}.",
                    source="result_publication")
                ok = True
            except ImportError:
                n.status, n.error = "failed", "SMS service not configured"
            except Exception as e:
                n.status, n.error = "failed", str(e)[:200]
            if ok:
                n.status, n.sent_at = "sent", timezone.now()
                sent += 1
            else:
                if not n.error:
                    n.error = "send failed"
                failed += 1
            n.save()
        else:  # email
            email = (s.father_email or s.mother_email or "").strip()
            if not email:
                n.status, n.error = "skipped", "No parent email on record"
                n.save(); skipped += 1
                continue
            try:
                from django.core.mail import send_mail
                send_mail(
                    subject="Results published",
                    message=custom or f"Results for {s.name} have been published.",
                    from_email=None, recipient_list=[email], fail_silently=True)
                n.status, n.sent_at = "sent", timezone.now()
                sent += 1
            except Exception as e:
                n.status, n.error = "failed", str(e)[:200]
                failed += 1
            n.save()
    messages.success(request, f"Notifications: {sent} sent · {failed} failed · {skipped} skipped.")
    return redirect(_publish_back_url(pub))


@login_required
@require_POST
def admin_retry_notifications(request, pub_id):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    pub = get_object_or_404(ResultPublication, pk=pub_id, school=school)
    pub.notifications.filter(status__in=("failed", "pending")).update(status="pending", error="")
    messages.info(request, "Failed notifications queued for retry.")
    return redirect(_publish_back_url(pub))


@login_required
@require_POST
def admin_unpublish(request, pub_id):
    user = request.user
    golive = _require_admin(user)
    if golive:
        return golive
    school = _admin_school(request)
    pub = get_object_or_404(ResultPublication, pk=pub_id, school=school)
    if pub.status != "published":
        messages.warning(request, "Already unpublished.")
        return redirect("admin_publish_results")
    if timezone.now() - pub.published_at > timedelta(hours=24):
        messages.error(request, "Unpublish window (24h) has passed.")
        return redirect("admin_publish_results")
    pub.status = "unpublished"
    pub.unpublished_by = user
    pub.unpublished_at = timezone.now()
    pub.save()
    AuditLog.objects.create(
        user=user, school=school, action=f"Unpublished results for {pub.school_class}",
        action_type="update", model_name="ResultPublication", object_id=str(pub.id))
    messages.success(request, "Results unpublished (hidden from portals).")
    return redirect(_publish_back_url(pub))


# =========================================================================
# PARTS 11 & 12 — Parent / Student results pages
# =========================================================================

def _students_for_parent(user):
    try:
        from modules.payments.models import StudentParentLink
    except ImportError:
        from .models import StudentParentLink  # legacy fallback
    ids = list(StudentParentLink.objects.filter(parent=user).values_list("student_id", flat=True))
    if not ids and getattr(user, "school_id", None):
        phone = getattr(user, "username", "")
        ids = list(Student.objects.filter(
            school_id=user.school_id, parent_phone__endswith=phone[-9:],
        ).values_list("id", flat=True)) if phone else []
    return Student.objects.filter(id__in=ids).select_related("student_class", "school")


@login_required
def parent_results(request):
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect("parent_dashboard")
    children = _students_for_parent(user)
    sel = request.GET.get("child")
    child = None
    if sel:
        child = children.filter(pk=sel).first()
    child = child or children.first()
    from .report_cards import build_report_card_context, published_exam_rows

    rows = published_exam_rows(child) if child else []
    years = sorted({str(r["year"]) for r in rows if r["year"]}, reverse=True)
    terms = sorted({r["term"] for r in rows if r["term"]})
    sel_year = (request.GET.get("year") or "").strip()
    sel_term = (request.GET.get("term") or "").strip()
    sel_exam = (request.GET.get("exam") or "").strip()
    filtered = [
        r for r in rows
        if (not sel_year or str(r["year"]) == sel_year)
        and (not sel_term or r["term"] == sel_term)
    ]
    chosen = None
    if sel_exam.isdigit():
        chosen = next((r for r in rows if r["exam"].id == int(sel_exam)), None)
    if chosen is None and filtered:
        chosen = filtered[-1]

    card_ctx = None
    card_html = ""
    if child and chosen:
        try:
            card_ctx = build_report_card_context(child, chosen["exam"], child.school)
        except Exception:
            card_ctx = None
    if card_ctx and card_ctx.get("rows"):
        card_html = render_to_string("results/report_card_body.html", card_ctx)
    return render(request, "results/portal/parent_results.html", {
        "children": children, "child": child, "card": card_ctx,
        "card_html": card_html,
        "all_rows": rows, "chosen": chosen,
        "years": years, "terms": terms,
        "sel_year": sel_year, "sel_term": sel_term, "sel_exam": sel_exam,
        "page_title": "Results",
        "page_subtitle": "Published report cards for your children",
    })


@login_required
def student_results(request):
    """Every report card the school has published to this learner.

    Published-only by construction: the exam list comes from
    :func:`report_cards.published_exam_rows`, so an exam whose publication was
    revoked (or never published) cannot be opened, listed or downloaded here.
    """
    user = request.user
    if getattr(user, "role", None) != "student":
        return redirect("student_dashboard")
    student = getattr(user, "student_profile", None)

    from .report_cards import (
        ReportCardCache, build_report_card_context, published_exam_rows,
    )

    rows = published_exam_rows(student) if student else []
    years = sorted({r["year"] for r in rows}, reverse=True)
    terms = sorted({r["term"] for r in rows if r["term"]})

    sel_year = (request.GET.get("year") or "").strip()
    sel_term = (request.GET.get("term") or "").strip()
    sel_exam = (request.GET.get("exam") or "").strip()

    filtered = [
        r for r in rows
        if (not sel_year or str(r["year"]) == sel_year)
        and (not sel_term or r["term"] == sel_term)
    ]

    # An explicit exam always wins (it is still gated by the published list);
    # otherwise show the newest card matching the filters.
    chosen = None
    if sel_exam.isdigit():
        chosen = next((r for r in rows if r["exam"].id == int(sel_exam)), None)
    if chosen is None and filtered:
        chosen = filtered[-1]

    card_ctx = None
    card_html = ""
    if student and chosen:
        try:
            # No request: the card's footer "Report URL" points at the
            # school-admin screen, which a learner cannot open.
            card_ctx = build_report_card_context(
                student, chosen["exam"], student.school)
        except Exception:  # noqa: BLE001 - a bad card never breaks the page
            card_ctx = None
    if card_ctx:
        # Rendered here (not included in the page) because the card body owns
        # names like `rows`/`sat` that the results page also uses; rendering
        # separately keeps the page context out of the card entirely.
        card_html = render_to_string("results/report_card_body.html", card_ctx)

    # ---- progress across every published exam (filters do not hide progress)
    cache = ReportCardCache()
    trend = []
    for r in rows:
        avg = cache.avg_pct(student, r["exam"]) if student else None
        trend.append({
            "exam": r["exam"],
            "term": r["term"],
            "year": r["year"],
            "avg": round(avg, 1) if avg is not None else None,
            "selected": bool(chosen and r["exam"].id == chosen["exam"].id),
        })
    scored = [t for t in trend if t["avg"] is not None]
    latest = scored[-1] if scored else None
    previous = scored[-2] if len(scored) > 1 else None
    best = max(scored, key=lambda t: t["avg"]) if scored else None
    weakest = min(scored, key=lambda t: t["avg"]) if scored else None
    delta = (
        round(latest["avg"] - previous["avg"], 1)
        if latest and previous else None
    )

    # ---- per-subject movement between the last two published exams
    subject_moves = []
    if len(scored) >= 2:
        prev_exam, curr_exam = previous["exam"], latest["exam"]
        prev_marks = {
            r.subject_id: r for r in cache.results(student, prev_exam)
        }
        for r in cache.results(student, curr_exam):
            before = prev_marks.get(r.subject_id)
            if before is None:
                continue
            prev_pct = round(
                before.marks / (prev_exam.max_score or 100) * 100, 1)
            now_pct = round(r.marks / (curr_exam.max_score or 100) * 100, 1)
            subject_moves.append({
                "subject": r.subject.name,
                "before": prev_pct,
                "now": now_pct,
                "diff": round(now_pct - prev_pct, 1),
            })
        subject_moves.sort(key=lambda m: m["diff"], reverse=True)

    return render(request, "results/portal/student_results.html", {
        "student": student,
        "card": card_ctx,
        "card_html": card_html,
        "published_rows": filtered,
        "all_rows": rows,
        "years": years,
        "terms": terms,
        "sel_year": sel_year,
        "sel_term": sel_term,
        "sel_exam": chosen["exam"].id if chosen else "",
        "sel_exam_str": str(chosen["exam"].id) if chosen else "",
        "chosen": chosen,
        "trend": trend,
        "scored": scored,
        "latest": latest,
        "previous": previous,
        "best": best,
        "weakest": weakest,
        "delta": delta,
        "subject_moves": subject_moves,
        "page_title": "My Results",
        "page_subtitle": "Published report cards • Progress • Downloads",
    })


# =========================================================================
# Teacher Analytics — real performance/attendance numbers for MY classes
# =========================================================================
@login_required
def teacher_analytics(request):
    user = request.user
    golive = _require_teacher(user)
    if golive:
        return golive
    school = _school_of(user)
    teacher = _teacher_of(user)
    subjects, class_ids = _teacher_assigned(teacher)

    classes = SchoolClass.objects.filter(school=school, id__in=class_ids) \
        if class_ids else SchoolClass.objects.none()
    exams = Exam.objects.filter(school=school).order_by("-year", "-id")[:8]

    # --- Marks analysis (approved entries only) -----------------------------
    # MarkEntry has no school FK: scope through exam and class.
    marks = MarkEntry.objects.filter(
        status="approved",
        exam__school=school,
        school_class_id__in=class_ids,
    ) if class_ids else MarkEntry.objects.none()

    subject_rows = []
    for s in subjects:
        m = marks.filter(subject=s)
        agg = m.aggregate(avg=Avg("score"), n=Count("id"))
        subject_rows.append({
            "subject": s,
            "avg": round(agg["avg"], 1) if agg["avg"] is not None else None,
            "count": agg["n"],
        })

    exam_rows = []
    for e in exams:
        m = marks.filter(exam=e)
        agg = m.aggregate(avg=Avg("score"), n=Count("id"))
        exam_rows.append({
            "exam": e,
            "avg": round(agg["avg"], 1) if agg["avg"] is not None else None,
            "count": agg["n"],
        })

    # --- Class overview -----------------------------------------------------
    class_rows = []
    for k in classes:
        students_n = Student.objects.filter(school=school, student_class=k).count()
        m = marks.filter(school_class=k)
        agg = m.aggregate(avg=Avg("score"), n=Count("id"))
        att = Attendance.objects.filter(student__student_class=k)
        att_agg = att.aggregate(
            total=Count("id"),
            present=Count("id", filter=Q(status__iexact="present")),
        )
        rate = round(100 * att_agg["present"] / att_agg["total"]) if att_agg["total"] else None
        class_rows.append({
            "klass": k,
            "students": students_n,
            "avg": round(agg["avg"], 1) if agg["avg"] is not None else None,
            "marks": agg["n"],
            "attendance": rate,
        })

    # --- Top & needing-support students across my classes -------------------
    top = (marks.values("student__name", "student__id")
           .annotate(avg=Avg("score"), n=Count("id"))
           .order_by("-avg")[:8])
    support = (marks.values("student__name", "student__id")
               .annotate(avg=Avg("score"), n=Count("id"))
               .order_by("avg")[:8])

    # --- My attendance as a staff member -------------------------------------
    my_att = TeacherAttendance.objects.filter(teacher=user).order_by("-date")[:30]
    my_att_agg = TeacherAttendance.objects.filter(teacher=user).aggregate(
        total=Count("id"),
        present=Count("id", filter=Q(status__iexact="present")),
    )
    my_rate = (round(100 * my_att_agg["present"] / my_att_agg["total"])
               if my_att_agg["total"] else None)

    ctx = {
        "page_title": "Analytics",
        "page_subtitle": "Performance & attendance across my classes",
        "classes": classes,
        "subject_rows": subject_rows,
        "exam_rows": exam_rows,
        "class_rows": class_rows,
        "top": top,
        "support": support,
        "my_rate": my_rate,
        "my_att": my_att,
        "total_marks": marks.count(),
        "pending": MarkEntryBatch.objects.filter(
            school=school, status="pending").count(),
    }
    return render(request, "results/portal/teacher_analytics.html", ctx)


# ==========================================================================
# PART — HR & STAFF SERVICES  (Teacher / Staff portal)
# ==========================================================================
# Both portal boxes below write the SAME SuggestionFeedback rows that the HR
# inbox reads (see results/hr_feedback.py): one record, one reference, no
# copies. Nothing HR-internal is ever added to these contexts.

_FB_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".doc", ".docx", ".txt", ".xlsx"}
_FB_MAX_BYTES = 10 * 1024 * 1024
_STAFF_REQUEST_KINDS = {
    "service_request", "attendance_correction", "missed_checkin", "duty_change",
}


def _fb_school(user):
    """School behind a portal login — user.school, else their Teacher row."""
    school = _school_of(user)
    if school is None:
        school = getattr(_teacher_of(user), "school", None)
    return school


def _clean_attachment(upload):
    """Server-side attachment validation: extension + size."""
    import os as _os
    if upload is None or not getattr(upload, "name", ""):
        return None, None
    ext = _os.path.splitext(upload.name)[1].lower()
    if ext not in _FB_EXT:
        return None, (
            "Unsupported file type. Allowed: "
            + ", ".join(sorted(e.lstrip(".") for e in _FB_EXT)) + "."
        )
    if upload.size and upload.size > _FB_MAX_BYTES:
        return None, "Attachment is too large (maximum 10 MB)."
    return upload, None


def _handle_feedback_post(request, user, school, *, source_portal,
                           submitter_type):
    """Shared submission handler for the teacher and parent feedback boxes.

    Returns the redirect name when the request was a POST (success or error),
    or None when the caller should fall through to rendering the page.
    """
    from . import hr_feedback
    from .models import StaffDepartment

    title = (request.POST.get("title") or "").strip()
    description = (request.POST.get("description") or "").strip()
    category = (request.POST.get("category") or "").strip()
    kind = (request.POST.get("kind") or "suggestion").strip()

    allowed_kinds = {"suggestion"}
    if submitter_type in ("teacher", "staff"):
        allowed_kinds |= _STAFF_REQUEST_KINDS
    if kind not in allowed_kinds:
        kind = "suggestion"

    if not title or not description:
        messages.error(request, "Please add both a title and a description.")
        return "teacher_hr_services" if source_portal == "teacher_portal" else "parent_feedback"

    attachment, error = _clean_attachment(request.FILES.get("attachment"))
    if error:
        messages.error(request, error)
        return "teacher_hr_services" if source_portal == "teacher_portal" else "parent_feedback"

    related_child = related_class = related_department = None
    if submitter_type == "parent":
        child_id = request.POST.get("child")
        children = list(_students_for_parent(user))
        related_child = None
        if child_id:
            # Authorised relationship only: a parent may reference their own
            # linked child/children and nothing else.
            related_child = next(
                (c for c in children if str(c.pk) == str(child_id)), None
            )
            if related_child is None:
                messages.error(
                    request,
                    "You can only reference a child linked to your own account.",
                )
                return "parent_feedback"
        related_class = related_child.student_class if related_child else None
    else:
        dep_id = request.POST.get("department")
        if dep_id:
            related_department = StaffDepartment.objects.filter(
                pk=dep_id, school=school, is_active=True
            ).first()

    try:
        submission = hr_feedback.create_submission(
            school=school,
            submitter_type=submitter_type,
            source_portal=source_portal,
            kind=kind,
            title=title,
            description=description,
            category=category,
            submitted_by=user,
            attachment=attachment,
            related_child=related_child,
            related_class=related_class,
            related_department=related_department,
            wants_confidential=request.POST.get("confidential") in ("1", "on", "true"),
            request=request,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return "teacher_hr_services" if source_portal == "teacher_portal" else "parent_feedback"

    messages.success(
        request,
        f"Submitted ✓ — your reference is {submission.reference}. "
        "Track it below; HR will respond here.",
    )
    return "teacher_hr_services" if source_portal == "teacher_portal" else "parent_feedback"


@login_required
def teacher_hr_services(request):
    """HR & Staff Services: leave requests, balances, and the suggestion /
    feedback box for teachers and non-teaching staff."""
    user = request.user
    role = getattr(user, "role", None)
    if role not in ("teacher", "staff"):
        return redirect("teacher_dashboard")
    school = _fb_school(user)

    if request.method == "POST":
        if school is None:
            messages.error(
                request,
                "Your account is not linked to a school, so this cannot be "
                "routed to HR yet.",
            )
            return redirect("teacher_hr_services")
        target = _handle_feedback_post(
            request, user, school,
            source_portal="teacher_portal",
            submitter_type="teacher" if role == "teacher" else "staff",
        )
        if target:
            return redirect(target)

    from . import hr_feedback, hr_leave
    from .models import LeaveRequest, StaffDepartment, SuggestionFeedback
    from .portal_views import _portal_ctx

    _kind_choices = SuggestionFeedback._meta.get_field("kind").choices
    cfg = hr_feedback.settings_for(school)
    summary = hr_feedback.status_summary(
        school, submitted_by=user, source_portal="teacher_portal"
    )
    ctx = _portal_ctx(user, {}, request)
    ctx.update({
        "page_title": "HR & Staff Services",
        "page_subtitle": "Leave • Requests • Suggestions & Feedback",
        "school": school,
        "summary": summary,
        "rows": hr_feedback.portal_rows(user, source_portal="teacher_portal"),
        "leaves": LeaveRequest.objects.filter(user=user).select_related(
            "approved_by"
        )[:25],
        "balances": hr_leave.balances(user),
        # One glance summary: leave, sick leave, OffDuty and what is pending.
        "leave_summary": hr_leave.portal_summary(user),
        "departments": StaffDepartment.objects.filter(
            school=school, is_active=True
        ).order_by("name") if school else StaffDepartment.objects.none(),
        "categories": (cfg.teacher_category_list if cfg else []),
        "service_kinds": [
            (key, label) for key, label in _kind_choices
            if key in ("service_request", "attendance_correction",
                       "missed_checkin", "duty_change")
        ],
        "attachment_error": None,
    })
    return render(request, "results/portal/teacher_hr_services.html", ctx)


@login_required
def parent_feedback(request):
    """Parent suggestion box: one authoritative record routed to the HR inbox.
    Parents see only their own submissions and only what the school lets
    them see back — never HR notes, never another family's rows."""
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect("parent_dashboard")
    children = list(_students_for_parent(user))
    school = children[0].school if children else getattr(user, "school", None)

    if request.method == "POST":
        target = _handle_feedback_post(
            request, user, school,
            source_portal="parent_portal",
            submitter_type="parent",
        )
        if target:
            return redirect(target)

    from . import hr_feedback
    from .portal_views import _grouped_nav, _portal_ctx

    cfg = hr_feedback.settings_for(school)
    rows = hr_feedback.portal_rows(user, source_portal="parent_portal")
    summary = hr_feedback.status_summary(
        school, submitted_by=user, source_portal="parent_portal"
    )
    hr_feedback.mark_seen(user)  # opening the page clears the unread badge

    ctx = _portal_ctx(user, {}, request)
    ctx.update({
        "page_title": "Suggestions & Feedback",
        "page_subtitle": "Share an idea, a concern or a compliment",
        "children": children,
        "school": school,
        "summary": summary,
        "rows": rows,
        "categories": (cfg.parent_category_list if cfg else []),
        "parent_see_progress": (cfg.parent_see_progress if cfg else True),
    })
    ctx["nav_grouped"] = _grouped_nav(ctx["nav"])
    return render(request, "results/portal/parent_feedback.html", ctx)
