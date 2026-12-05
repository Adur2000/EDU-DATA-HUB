"""Tutor Portal and Student Learning Portal views.

These pages are the *destination* half of the two tuition portals. They are
registered in :mod:`results.tuition_urls` under a ``tuition_guard(section)``
(manager routes) or ``tuition_portal_guard(["student"])`` (student routes) so
authorisation stays exactly where it already lives — nothing here is trusted
from a querystring, hidden field or modified URL.

Every page resolves its owner server-side:

* ``_tutor_identity``  → the caller's own ``TuitionRoomTeacher`` row, or 404.
* ``_student_identity``→ the caller's own ``TuitionStudentUserLink`` row, or 404.

so a tutor can never reach another tutor's students by editing an id, and a
student can never reach another student's results.
"""

from datetime import datetime, timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Min, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models import (
    TR_SESSION_TIME_DATA,
    TuitionAssessmentAttempt,
    TuitionAttendanceRecord,
    TuitionLiveClass,
    TuitionNotification,
    TuitionRoomAssessment,
    TuitionRoomSession,
    TuitionRoomStudent,
    TuitionRoomSubject,
    TuitionStudentResult,
    TuitionStudentUserLink,
    TuitionTutorPayment,
)
from .tuition_auth import linked_tutor
from .tuition_exams import (
    current_question,
    is_expired,
    progress,
    record_response,
    remaining_seconds,
    start_attempt,
    submit as submit_attempt,
    sync_attempt,
)


# ─── identity (resolved server-side, never from a querystring) ───────────────

def _school(user):
    """Delegates to the single tenant resolver (user.school semantics)."""
    from .tenant import user_school_only

    return user_school_only(user)


def _tutor_identity(request):
    """(school, TuitionRoomTeacher) for the caller, or 404.

    Fails closed: a manager who is not linked to a tuition class record has no
    tutor portal, regardless of what their section flags say.
    """
    school = _school(request.user)
    tutor = linked_tutor(request.user, school)
    if tutor is None:
        raise Http404()
    return school, tutor


def _student_identity(request):
    """(school, TuitionRoomStudent) for the caller, or 404.

    ``tuition_portal_guard`` already proved the role and entitlement; this
    proves *which* student, through the link table only.
    """
    school = _school(request.user)
    if school is None:
        raise Http404()
    link = (TuitionStudentUserLink.objects
            .filter(student_user=request.user, tuition_student__school=school)
            .select_related("tuition_student").first())
    if link is None:
        raise Http404()
    return school, link.tuition_student


def _paginate(request, queryset, per_page=12):
    try:
        page = int(request.GET.get("page") or 1)
    except (TypeError, ValueError):
        page = 1
    return Paginator(queryset, per_page).get_page(max(page, 1))


def _time_band(session):
    start, end, _hours = TR_SESSION_TIME_DATA.get(session.session_type, ("", "", 0))
    return f"{start}–{end}" if start else ""


# ─── TUTOR PORTAL ────────────────────────────────────────────────────────────

def tutor_subjects(request):
    """Every subject this tutor actually teaches (via sessions or M2M)."""
    school, tutor = _tutor_identity(request)
    today = timezone.now().date()

    subjects = (
        TuitionRoomSubject.objects
        .filter(school=school)
        .filter(Q(sessions__teacher=tutor) | Q(tuition_teachers=tutor))
        .annotate(
            n_sessions=Count("sessions", filter=Q(sessions__teacher=tutor),
                             distinct=True),
            n_students=Count("sessions__enrolled_students",
                             filter=Q(sessions__teacher=tutor), distinct=True),
            n_upcoming=Count("sessions",
                             filter=Q(sessions__teacher=tutor,
                                      sessions__date__gte=today),
                             distinct=True),
            next_date=Min("sessions__date",
                          filter=Q(sessions__teacher=tutor,
                                   sessions__date__gte=today)),
        )
        .distinct().order_by("name")
    )
    return render(request, "results/tuition/tutor_subjects.html", {
        "section": "tutor_subjects",
        "school": school,
        "tutor": tutor,
        "subjects": subjects,
        "today": today,
    })


def tutor_subject_detail(request, pk):
    """One subject: the tutor's sessions, students and upcoming work."""
    school, tutor = _tutor_identity(request)
    today = timezone.now().date()
    subject = get_object_or_404(
        TuitionRoomSubject, pk=pk, school=school)

    sessions = (TuitionRoomSession.objects
                .filter(school=school, teacher=tutor, subject=subject)
                .select_related("subject")
                .annotate(n_students=Count("enrolled_students"))
                .order_by("date", "session_type"))
    students = (TuitionRoomStudent.objects
                .filter(school=school)
                .filter(Q(teacher=tutor) | Q(sessions__teacher=tutor))
                .distinct().order_by("name"))
    return render(request, "results/tuition/tutor_subject_detail.html", {
        "section": "tutor_subjects",
        "school": school,
        "tutor": tutor,
        "subject": subject,
        "upcoming": sessions.filter(date__gte=today),
        "past": sessions.filter(date__lt=today)[:25],
        "students": students,
        "today": today,
    })


def tutor_students(request):
    """Only the students assigned to this tutor — searchable and paginated."""
    school, tutor = _tutor_identity(request)
    q = (request.GET.get("q") or "").strip()

    students = (TuitionRoomStudent.objects
                .filter(school=school)
                .filter(Q(teacher=tutor) | Q(sessions__teacher=tutor))
                .distinct()
                .annotate(n_sessions=Count("sessions",
                                           filter=Q(sessions__teacher=tutor),
                                           distinct=True))
                .order_by("name"))
    if q:
        students = students.filter(name__icontains=q)

    page_obj = _paginate(request, students, 12)
    ids = [s.pk for s in page_obj.object_list]

    # One query each for the whole page — never one per student (N+1).
    att = {}
    if ids:
        for row in (TuitionAttendanceRecord.objects
                    .filter(student_id__in=ids, session__teacher=tutor)
                    .values("student_id")
                    .annotate(total=Count("pk"),
                              present=Count("pk", filter=Q(status="Present")))):
            att[row["student_id"]] = (row["present"], row["total"])

    latest = {}
    if ids:
        for res in (TuitionStudentResult.objects
                    .filter(student_id__in=ids, assessment__school=school)
                    .select_related("assessment")
                    .order_by("-assessment__date", "-id")):
            latest.setdefault(res.student_id, res)

    for s in page_obj.object_list:
        p, t = att.get(s.pk, (0, 0))
        s.att_rate = round(p / t * 100) if t else None
        s.att_total, s.att_present = t, p
        s.latest_result = latest.get(s.pk)

    return render(request, "results/tuition/tutor_students.html", {
        "section": "tutor_students",
        "school": school,
        "tutor": tutor,
        "page_obj": page_obj,
        "q": q,
        "total_students": students.count(),
    })


def tutor_timetable(request):
    """This tutor's own timetable, with scheduling conflicts made visible."""
    school, tutor = _tutor_identity(request)
    today = timezone.now().date()

    sessions = (TuitionRoomSession.objects
                .filter(school=school, teacher=tutor)
                .select_related("subject")
                .annotate(n_students=Count("enrolled_students"))
                .order_by("date", "session_type"))

    # Two sessions sharing a date + time band overlap — flag them rather than
    # quietly hiding the clash.
    conflicts = {
        (row["date"], row["session_type"])
        for row in (TuitionRoomSession.objects
                    .filter(school=school, teacher=tutor)
                    .values("date", "session_type")
                    .annotate(n=Count("pk")).filter(n__gt=1))
    }

    def mark(qs):
        return [{"s": s, "conflict": (s.date, s.session_type) in conflicts}
                for s in qs]

    return render(request, "results/tuition/tutor_timetable.html", {
        "section": "tutor_timetable",
        "school": school,
        "tutor": tutor,
        "today": today,
        "today_sessions": mark(sessions.filter(date=today)),
        "week": mark(sessions.filter(date__gt=today,
                                     date__lte=today + timedelta(days=7))),
        "later": mark(sessions.filter(date__gt=today + timedelta(days=7))[:30]),
        "past": mark(sessions.filter(date__lt=today).reverse()[:10]),
        "conflicts": conflicts,
        "bands": TR_SESSION_TIME_DATA,
    })


def tutor_earnings(request):
    """The tutor's own money. Never the tenant's ledger.

    ``is_taught=False`` rows are excluded here *and* in the aggregates, so an
    amount the administrator has not confirmed never reaches the screen.
    """
    school, tutor = _tutor_identity(request)

    rows = list(TuitionTutorPayment.objects
                .filter(school=school, teacher=tutor, is_taught=True)
                .select_related("session", "session__subject")
                .order_by("-session__date", "-id"))

    total = sum((r.amount for r in rows), 0)
    paid = sum((r.amount for r in rows if r.is_paid), 0)
    due = sum((r.amount for r in rows if not r.is_paid), 0)

    page_obj = _paginate(request, rows, 15)
    return render(request, "results/tuition/tutor_earnings.html", {
        "section": "tutor_earnings",
        "school": school,
        "tutor": tutor,
        "page_obj": page_obj,
        "rows": page_obj.object_list,
        "tp_total": total,
        "tp_paid": paid,
        "tp_due": due,
        "n_sessions": len(rows),
        "n_paid": sum(1 for r in rows if r.is_paid),
    })


def tutor_notifications(request):
    """Session reminders, schedule changes and admin announcements."""
    school, tutor = _tutor_identity(request)
    qs = (TuitionNotification.objects
          .filter(school=school)
          .filter(Q(recipient=request.user) | Q(recipient_type="teacher"))
          .select_related("recipient"))
    return render(request, "results/tuition/tutor_notifications.html", {
        "section": "tutor_notifications",
        "school": school,
        "tutor": tutor,
        "page_obj": _paginate(request, qs, 15),
        "n_unread": qs.filter(read_at__isnull=True).count(),
    })


# ─── STUDENT LEARNING PORTAL ─────────────────────────────────────────────────

def student_subjects(request):
    """Subjects the student is enrolled in through their sessions."""
    school, st = _student_identity(request)
    today = timezone.now().date()

    subjects = (TuitionRoomSubject.objects
                .filter(school=school, sessions__enrolled_students=st)
                .distinct().order_by("name"))

    results = (TuitionStudentResult.objects
               .filter(student=st, assessment__school=school)
               .select_related("assessment", "assessment__subject"))
    latest_by_subject = {}
    for res in results:
        if res.assessment.subject_id:
            latest_by_subject.setdefault(res.assessment.subject_id, res)

    # Materialised once: the nested loop below must not re-query per subject.
    upcoming = list(TuitionRoomSession.objects
                    .filter(school=school, enrolled_students=st, date__gte=today)
                    .select_related("subject", "teacher")
                    .order_by("date", "session_type")[:150])
    next_by_subject, count_by_subject = {}, {}
    for s in upcoming:
        count_by_subject[s.subject_id] = count_by_subject.get(s.subject_id, 0) + 1
        next_by_subject.setdefault(s.subject_id, s)

    cards = []
    for subj in subjects:
        nxt = next_by_subject.get(subj.pk)
        cards.append({
            "subject": subj,
            "next": nxt,
            "n_upcoming": count_by_subject.get(subj.pk, 0),
            "tutor": nxt.teacher.name if nxt and nxt.teacher else "",
            "latest": latest_by_subject.get(subj.pk),
        })

    return render(request, "results/tuition/student_subjects.html", {
        "section": "student_subjects",
        "school": school,
        "student": st,
        "cards": cards,
        "today": today,
    })


def student_subject_detail(request, pk):
    school, st = _student_identity(request)
    today = timezone.now().date()
    # `.distinct().first()` rather than get_object_or_404: a multi-valued
    # lookup joins the M2M and would raise MultipleObjectsReturned.
    subject = (TuitionRoomSubject.objects
               .filter(pk=pk, school=school, sessions__enrolled_students=st)
               .distinct().first())
    if subject is None:
        raise Http404()

    sessions = (TuitionRoomSession.objects
                .filter(school=school, subject=subject, enrolled_students=st)
                .select_related("teacher")
                .annotate(n_students=Count("enrolled_students"))
                .order_by("date", "session_type"))
    results = (TuitionStudentResult.objects
               .filter(student=st, assessment__school=school,
                       assessment__subject=subject)
               .select_related("assessment").order_by("-assessment__date"))
    return render(request, "results/tuition/student_subject_detail.html", {
        "section": "student_subjects",
        "school": school,
        "student": st,
        "subject": subject,
        "upcoming": sessions.filter(date__gte=today),
        "past": sessions.filter(date__lt=today)[:25],
        "results": results,
        "today": today,
    })


def student_timetable(request):
    school, st = _student_identity(request)
    today = timezone.now().date()
    sessions = (st.sessions.select_related("subject", "teacher")
                .annotate(n_students=Count("enrolled_students"))
                .order_by("date", "session_type"))

    conflicts = {
        (row["date"], row["session_type"])
        for row in (TuitionRoomSession.objects
                    .filter(school=school, enrolled_students=st)
                    .values("date", "session_type")
                    .annotate(n=Count("pk")).filter(n__gt=1))
    }

    def mark(qs):
        return [{"s": s, "conflict": (s.date, s.session_type) in conflicts}
                for s in qs]

    return render(request, "results/tuition/student_timetable.html", {
        "section": "student_timetable",
        "school": school,
        "student": st,
        "today": today,
        "today_sessions": mark(sessions.filter(date=today)),
        "week": mark(sessions.filter(date__gt=today,
                                     date__lte=today + timedelta(days=7))),
        "later": mark(sessions.filter(date__gt=today + timedelta(days=7))[:30]),
        "conflicts": conflicts,
        "bands": TR_SESSION_TIME_DATA,
    })


def student_sessions(request):
    """Upcoming / completed sessions for this student only."""
    school, st = _student_identity(request)
    today = timezone.now().date()

    sessions = (st.sessions.select_related("subject", "teacher")
                .annotate(n_students=Count("enrolled_students"))
                .order_by("date", "session_type"))
    return render(request, "results/tuition/student_sessions.html", {
        "section": "student_sessions",
        "school": school,
        "student": st,
        "today": today,
        "upcoming": sessions.filter(date__gte=today),
        "past": sessions.filter(date__lt=today)[:40],
        "n_total": sessions.count(),
    })


def student_assessments(request):
    """Assessments assigned to this student.

    The tuition model has no submission workflow, so nothing is faked here:
    an assessment is *Scheduled* or *Done* by date, and *Marked* only when a
    ``TuitionStudentResult`` row actually exists.
    """
    school, st = _student_identity(request)
    today = timezone.now().date()

    assessments = (st.assessments.filter(school=school)
                   .select_related("subject", "invigilator")
                   .order_by("date"))
    marked = set(TuitionStudentResult.objects
                 .filter(student=st, assessment__school=school)
                 .values_list("assessment_id", flat=True))
    attempts = {att.assessment_id: att for att in TuitionAssessmentAttempt.objects
                .filter(student=st, assessment__school=school)}

    for a in assessments:
        a.is_marked = a.pk in marked
        attempt = attempts.get(a.pk)
        if attempt is not None:
            attempt = sync_attempt(attempt)
        if a.is_marked or (attempt and attempt.status == "submitted"):
            a.state = "Marked"
        elif attempt and attempt.status == "in_progress":
            a.state = "In progress"
        elif attempt and attempt.status == "expired":
            a.state = "Time up"
        elif a.date < today:
            a.state = "Done — awaiting result"
        else:
            a.state = "Scheduled"

    return render(request, "results/tuition/student_assessments.html", {
        "section": "student_assessments",
        "school": school,
        "student": st,
        "today": today,
        "upcoming": [a for a in assessments if a.date >= today],
        "past": [a for a in assessments if a.date < today],
        "n_marked": len(marked),
    })


def _assigned_assessment(pk, school, st):
    """The assessment this student was assigned to in *this* tenant, or 404.

    ``assigned_students=st`` is part of the lookup, so an assessment the
    student was not assigned to (or one from another tenant) is a 404.
    """
    return get_object_or_404(
        TuitionRoomAssessment.objects
        .select_related("subject", "invigilator")
        .prefetch_related("questions"),
        pk=pk, school=school, assigned_students=st)


def student_assessment_detail(request, pk):
    """The sitting page: start card, the one open question, or the result.

    The paper is served one question at a time — the next question does not
    reach the page until the current one has been answered — and the timer
    counts against a server-side deadline (``expires_at``), never the
    browser's clock. Correct answers are never rendered while a sitting is
    open, only in the result summary after submission.
    """
    school, st = _student_identity(request)
    assessment = _assigned_assessment(pk, school, st)

    questions = sorted(assessment.questions.all(), key=lambda q: q.pk)
    total_marks = sum(q.marks for q in questions)
    result = assessment.results.filter(student=st).first()
    attempt = (TuitionAssessmentAttempt.objects
               .filter(assessment=assessment, student=st).first())
    if attempt is not None:
        attempt = sync_attempt(attempt)

    today = timezone.localdate()
    in_progress = bool(attempt and attempt.status == "in_progress")
    active_q = current_question(questions, attempt) if in_progress else None
    answered = (attempt.responses.count() if attempt is not None else 0)

    return render(request, "results/tuition/student_assessment_detail.html", {
        "section": "student_assessments",
        "school": school,
        "student": st,
        "assessment": assessment,
        "questions": questions,
        "total_marks": total_marks,
        "result": result,
        "attempt": attempt,
        "in_progress": in_progress,
        "active_q": active_q,
        "answered": answered,
        "progress": progress(questions, attempt) if in_progress else None,
        "remaining": remaining_seconds(attempt) if in_progress else None,
        "is_open_today": assessment.date <= today,
        "today": today,
    })


def student_assessment_start(request, pk):
    """Open the sitting (POST only) and fix the deadline server-side."""
    school, st = _student_identity(request)
    assessment = _assigned_assessment(pk, school, st)
    back = redirect("tuition_student_assessment_detail", pk=assessment.pk)
    if request.method != "POST":
        return back

    if assessment.date > timezone.localdate():
        messages.error(
            request,
            f"This paper opens on {assessment.date:%d %b %Y}. "
            "Come back then to sit it.")
        return back
    if not assessment.questions.exists():
        messages.error(request, "This paper has no questions yet.")
        return back

    attempt = start_attempt(assessment, st)
    if attempt.status == "expired":
        messages.error(request, "The time for this paper has already run out.")
    return back


def student_assessment_answer(request, pk):
    """Save the answer to the one unlocked question, then show the next.

    Everything is re-proved here: the caller's own student link, the
    assessment's tenant, that the sitting is still open, that the clock has
    not run out, and that the submitted question is exactly the current one
    (so a crafted POST cannot answer ahead or reopen a locked question).
    """
    school, st = _student_identity(request)
    assessment = _assigned_assessment(pk, school, st)
    back = redirect("tuition_student_assessment_detail", pk=assessment.pk)
    if request.method != "POST":
        return back

    attempt = (TuitionAssessmentAttempt.objects
               .filter(assessment=assessment, student=st).first())
    if attempt is None:
        messages.error(request, "Start the assessment before answering.")
        return back
    attempt = sync_attempt(attempt)
    if attempt.status != "in_progress":
        messages.error(
            request,
            "Time is up — this paper can no longer accept answers.")
        return back

    questions = sorted(assessment.questions.all(), key=lambda q: q.pk)
    active_q = current_question(questions, attempt)
    if active_q is None:
        return back
    try:
        submitted_pk = int(request.POST.get("question_id") or 0)
    except (TypeError, ValueError):
        submitted_pk = 0
    if submitted_pk != active_q.pk:
        messages.error(
            request, "That question is not open yet. Answer them in order.")
        return back

    if active_q.question_type == "mcq":
        choice = (request.POST.get("choice") or "").strip().upper()
        if choice not in ("A", "B", "C", "D"):
            messages.error(request, "Choose one of the options.")
            return back
        record_response(attempt, active_q, choice=choice)
    else:
        text = (request.POST.get("answer_text") or "").strip()
        if not text:
            messages.error(request, "Write your answer before continuing.")
            return back
        record_response(attempt, active_q, answer_text=text)

    return back


def student_assessment_submit(request, pk):
    """Close the sitting. Refused (with a warning) once time has run out."""
    school, st = _student_identity(request)
    assessment = _assigned_assessment(pk, school, st)
    back = redirect("tuition_student_assessment_detail", pk=assessment.pk)
    if request.method != "POST":
        return back

    attempt = (TuitionAssessmentAttempt.objects
               .filter(assessment=assessment, student=st).first())
    if attempt is None:
        messages.error(request, "Start the assessment before submitting it.")
        return back
    attempt = sync_attempt(attempt)
    if attempt.status == "expired":
        messages.error(
            request,
            "Time is up. This assessment can no longer be submitted — "
            "your answers were not accepted. Contact your tutor.")
        return back
    if attempt.status == "submitted":
        messages.info(request, "This paper has already been submitted.")
        return back

    questions = sorted(assessment.questions.all(), key=lambda q: q.pk)
    submit_attempt(attempt, questions)
    messages.success(
        request,
        "Assessment submitted and marked. Your result is below.")
    return back


def student_results(request):
    """The student's own recorded results — and nothing else.

    ``TuitionStudentResult`` rows only exist once a tutor recorded them, so
    unpublished work simply is not there. No grade is derived: tuition has no
    configured grading scale, so scores are shown exactly as recorded.
    """
    school, st = _student_identity(request)
    all_results = list(TuitionStudentResult.objects
                       .filter(student=st, assessment__school=school)
                       .select_related("assessment", "assessment__subject")
                       .order_by("-assessment__date", "-id"))

    # A bar length relative to the student's own best score, plus the real
    # outcome: percentage of the paper and pass/fail against the assessment's
    # pass mark (set by the tutor when the paper is prepared).
    best = max((float(r.score) for r in all_results), default=0)
    for r in all_results:
        r.share = round(float(r.score) / best * 100) if best else 0
        r.pct = r.percent()
        r.passed = r.passed()

    return render(request, "results/tuition/student_results.html", {
        "section": "student_results",
        "school": school,
        "student": st,
        "page_obj": _paginate(request, all_results, 15),
        "n_results": len(all_results),
        "best": best,
    })


def student_attendance(request):
    school, st = _student_identity(request)
    records = (TuitionAttendanceRecord.objects
               .filter(student=st, student__school=school)
               .select_related("session", "session__subject")
               .order_by("-date", "-id"))
    total = records.count()
    present = records.filter(status="Present").count()
    absent = total - present
    rate = round(present / total * 100, 1) if total else None

    return render(request, "results/tuition/student_attendance.html", {
        "section": "student_attendance",
        "school": school,
        "student": st,
        "page_obj": _paginate(request, records, 15),
        "total": total,
        "present": present,
        "absent": absent,
        "rate": rate,
        "recent": records[:20],
    })


def student_library(request):
    """The tenant's library, read-only for the signed-in student.

    This is the student-facing side of the same library the school side uses:
    books and their availability, e-books/videos, and the centre's resource
    list. Nothing here can borrow, reserve, fine or edit — those stay behind
    the librarian's permissions — but the catalogue is no longer shown as a
    locked feature.
    """
    school, st = _student_identity(request)

    from modules.library.models import Book, EBook, LibraryResource

    books = (Book.objects.filter(school=school)
             .select_related("author", "publisher")
             .prefetch_related("copies"))
    ebooks = EBook.objects.filter(school=school).select_related("uploader")
    resources = LibraryResource.objects.filter(school=school)

    q = (request.GET.get("q") or "").strip()
    if q:
        books = books.filter(Q(title__icontains=q) | Q(subject__icontains=q)
                             | Q(author__name__icontains=q))
        ebooks = ebooks.filter(Q(title__icontains=q) | Q(subject__icontains=q))

    return render(request, "results/tuition/student_library.html", {
        "section": "student_library",
        "school": school,
        "student": st,
        "books": _paginate(request, books.order_by("title")),
        "ebooks": ebooks.order_by("title"),
        "resources": resources.order_by("resource_type", "title"),
        "q": q,
        "n_books": books.count(),
    })


def student_live(request):
    """La Suite Meet classes this student is enrolled in."""
    school, st = _student_identity(request)
    today = timezone.now().date()

    classes = (TuitionLiveClass.objects
               .filter(school=school, students=st)
               .select_related("subject", "teacher")
               .distinct().order_by("-date", "-start_time"))
    upcoming = [c for c in classes if c.date >= today and c.status != "ended"]
    past = [c for c in classes if c.date < today or c.status == "ended"]

    return render(request, "results/tuition/student_live.html", {
        "section": "student_live",
        "school": school,
        "student": st,
        "upcoming": upcoming,
        "past": past,
        "today": today,
    })


def student_live_join(request, pk):
    """Student entry into a live room.

    Role and entitlement are proven by ``tuition_portal_guard``; enrolment is
    proven here (the student must actually be on the class), and the class
    must be open. Only then does the existing La Suite Meet room view run —
    it keeps its own tenant check and its moderator matching.
    """
    from .tuition_views import tuition_live_room

    school, st = _student_identity(request)
    # `.distinct().first()`: the M2M join can yield more than one row for a
    # single class, which get_object_or_404 would report as MultipleObjects.
    cls = (TuitionLiveClass.objects
           .filter(pk=pk, school=school, students=st)
           .distinct().first())
    if cls is None or cls.status in ("ended", "cancelled"):
        raise Http404()

    # Same naive-local clock the model itself uses in ``is_live``: open from
    # 15 minutes before the start until 30 minutes after the scheduled end.
    now = datetime.now()
    start = datetime.combine(cls.date, cls.start_time)
    end = start + timedelta(minutes=cls.duration_minutes)
    if not (start - timedelta(minutes=15) <= now <= end + timedelta(minutes=30)):
        raise Http404()
    return tuition_live_room(request, pk)


def student_notifications(request):
    """Reminders, live-class notices, deadlines and admin announcements."""
    school, st = _student_identity(request)
    qs = (TuitionNotification.objects
          .filter(school=school)
          .filter(Q(recipient=request.user) | Q(recipient_type="student"))
          .select_related("recipient"))
    return render(request, "results/tuition/student_notifications.html", {
        "section": "student_notifications",
        "school": school,
        "student": st,
        "page_obj": _paginate(request, qs, 15),
        "n_unread": qs.filter(read_at__isnull=True).count(),
    })
