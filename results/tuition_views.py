"""
Tuition Room — complete view set.
All views scoped to request.user.school.
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.contrib import messages
from django.db.models import Sum, Count, Q, Avg, Max, Case, When, Value
from django.db.models.fields import IntegerField
from django.db.models.functions import TruncMonth
from django.utils import timezone
from decimal import Decimal, InvalidOperation
import io, json
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

from .models import (
    School,
    TuitionRoomSubject,
    TuitionRoomTeacher,
    TuitionRoomSession,
    TuitionRoomStudent,
    TuitionRoomAssessment,
    TuitionRoomQuestion,
    TuitionStudentResult,
    TuitionAttendanceRecord,
    TuitionRoomFeeStructure,
    TuitionRoomPayment,
    TuitionTutorPayment,
    TuitionTeacherAccess,
    TuitionLiveClass,
    SchoolSubscription,
)


# ─── helpers ────────────────────────────────────────────────────────────────

def _school(user):
    """Delegates to the single tenant resolver (user.school semantics)."""
    from .tenant import user_school_only

    return user_school_only(user)


def _teacher_accounts_for_linking(school, current_tutor=None):
    """Teacher logins in this school that can still be linked to a tutor.

    A login can own at most one ``TuitionRoomTeacher`` profile (the FK is
    one-to-one), so accounts already linked to another tutor are excluded.
    The tutor currently being edited is left in the queryset so their own
    link stays selected instead of disappearing from the dropdown.
    """
    if school is None:
        return []
    User = get_user_model()
    taken = TuitionRoomTeacher.objects.filter(
        school=school, user__isnull=False)
    if current_tutor is not None:
        taken = taken.exclude(pk=current_tutor.pk)
    return (User.objects.filter(school=school, role='teacher')
            .exclude(pk__in=taken.values('user_id'))
            .order_by('first_name', 'last_name', 'username'))


def _link_tutor_login(tutor, account):
    """Attach a teacher login and make the Tutor Portal usable immediately.

    A link with every section flag off is technically linked but the portal
    still refuses entry, which is the confusing half-fixed state teachers hit.
    Newly linked tutors therefore get the normal teaching sections. Existing
    access choices are never overwritten.
    """
    tutor.user = account
    tutor.save(update_fields=['user'])
    access, _ = TuitionTeacherAccess.objects.get_or_create(teacher=tutor)
    section_fields = (
        'can_subjects', 'can_sessions', 'can_students', 'can_assessment',
        'can_timetable', 'can_attendance', 'can_analytics',
    )
    if not any(getattr(access, field) for field in section_fields
               + ('can_teachers', 'can_finance', 'can_admin')):
        for field in section_fields:
            setattr(access, field, True)
        access.save(update_fields=list(section_fields))
    return access


def _get_school_obj(model, pk, school, field='school'):
    """Return model instance validated against school, or None if pk is falsy/invalid."""
    if not pk:
        return None
    try:
        return model.objects.get(pk=pk, **{field: school})
    except (model.DoesNotExist, ValueError, TypeError):
        return None


def _edit_target(model, pk, school, prefetch=None):
    """The row a list page was asked to edit (``?edit=<pk>``), or None.

    A pk from another tenant — or a non-numeric one — is ignored so the list
    page still renders and nothing about foreign rows leaks.
    """
    if not pk:
        return None
    try:
        qs = model.objects.filter(pk=pk, school=school)
    except (ValueError, TypeError):
        return None
    if prefetch:
        qs = qs.prefetch_related(prefetch)
    return qs.first()


def _wb_header(ws, headers, widths=None):
    hf    = Font(bold=True, color='FFFFFF')
    hfill = PatternFill('solid', fgColor='1F4788')
    ctr   = Alignment(horizontal='center')
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=i, value=h)
        c.font = hf; c.fill = hfill; c.alignment = ctr
        if widths and i - 1 < len(widths):
            ws.column_dimensions[c.column_letter].width = widths[i - 1]


# ─── dashboard ──────────────────────────────────────────────────────────────

@login_required
def tuition_dashboard(request):
    # Authorization (entitlement + can_manage_tuition + role) is enforced by
    # tuition_guard at the URL layer — see results/tuition_urls.py.
    from datetime import timedelta

    from .tuition_auth import allowed_sections, linked_tutor

    user   = request.user
    school = _school(user)
    today  = timezone.now().date()
    sections = allowed_sections(user, school)

    # ── Whose dashboard is this? ───────────────────────────────────────────
    # Platform operators and school admins run the tenant-wide overview. A
    # login that is linked to a TuitionRoomTeacher gets the tutor's own view:
    # its own sessions, its own students, and never tenant-wide money its
    # section flags do not cover (a tutor holding only `can_attendance` used
    # to see the whole centre's outstanding balance here).
    role = getattr(user, "role", "") or ""
    tutor = None if (user.is_superuser
                     or role in ("admin", "ceo", "super_admin")) \
        else linked_tutor(user, school)
    is_tutor     = tutor is not None
    show_finance = "finance" in sections

    scope        = {"teacher": tutor} if is_tutor else {}
    sessions     = TuitionRoomSession.objects.filter(school=school, **scope)
    active       = sessions.filter(date__gte=today)
    nonactive    = sessions.filter(date__lt=today)
    # Session hours are a fixed per-type mapping: aggregate in SQL instead of
    # loading every session row into Python on each dashboard load.
    from .models import TR_SESSION_TIME_DATA
    hours_case = Case(
        *[
            When(session_type=stype, then=Value(hours))
            for stype, (_start, _end, hours) in TR_SESSION_TIME_DATA.items()
        ],
        default=Value(0),
        output_field=IntegerField(),
    )
    total_hours = sessions.aggregate(h=Sum(hours_case))["h"] or 0

    # ── Operational sections (all DB aggregates — no per-row loading) ────
    today_sessions = sessions.filter(date=today).select_related(
        "subject", "teacher").order_by("session_type")
    upcoming_sessions = sessions.filter(date__gt=today).select_related(
        "subject", "teacher").order_by("date")[:8]

    since = today - timedelta(days=30)
    # A tutor's attendance rate covers the students enrolled in *their*
    # sessions only — expressed as a subquery so a student in several of
    # their sessions cannot inflate the count through a join.
    att_scope = {}
    if is_tutor:
        att_scope = {"student__in": TuitionRoomStudent.objects.filter(
            school=school, sessions__teacher=tutor)}
    att = TuitionAttendanceRecord.objects.filter(
        student__school=school, date__gte=since,
        **att_scope).aggregate(
        total=Count("pk"),
        present=Count("pk", filter=Q(status="Present")))
    att_rate = (round(att["present"] / att["total"] * 100, 1)
                if att["total"] else None)

    # Money stays Decimal end-to-end; balances are the school-wide tuition
    # charges minus posted tuition payments (Tuition Room ledger only — the
    # school Fees/Invoice ledger is deliberately not mixed in). It is only
    # computed — and only rendered — for a viewer whose sections include
    # `finance`; everyone else gets zeros and the cards are hidden.
    billed = paid_total = collected_month = Decimal("0")
    outstanding = Decimal("0")
    recent_payments = []
    if show_finance:
        billed = (TuitionRoomFeeStructure.objects.filter(session__school=school)
                  .aggregate(t=Sum("amount"))["t"] or Decimal("0"))
        paid_total = (TuitionRoomPayment.objects.filter(school=school)
                      .aggregate(t=Sum("amount"))["t"] or Decimal("0"))
        collected_month = (TuitionRoomPayment.objects.filter(
            school=school, date_paid__month=today.month,
            date_paid__year=today.year).aggregate(t=Sum("amount"))["t"]
            or Decimal("0"))
        outstanding = max(billed - paid_total, Decimal("0"))
        recent_payments = (TuitionRoomPayment.objects.filter(school=school)
                           .select_related("student").order_by("-date_paid")[:5])

    assessment_scope = {}
    if is_tutor:
        assessment_scope = {"subject__in": TuitionRoomSubject.objects.filter(
            sessions__teacher=tutor)}
    due_assessments = TuitionRoomAssessment.objects.filter(
        school=school, date__gte=today, **assessment_scope).count()

    student_scope = {"sessions__teacher": tutor} if is_tutor else {}
    my_subject_count = (TuitionRoomSubject.objects.filter(
        school=school, sessions__teacher=tutor).distinct().count()
        if is_tutor else 0)

    # ── Tutor KPI strip (Part 4B) ─────────────────────────────────────────
    # Six figures, every one computed from this tutor's own records — a
    # centre-wide number must never land on the tutor dashboard.
    today_count = upcoming_count = pending_assessments = 0
    if is_tutor:
        today_count = today_sessions.count()
        upcoming_count = sessions.filter(date__gt=today).count()
        # "Pending" = an assessment this tutor owns whose date has passed but
        # which still has no recorded results at all.
        pending_assessments = (
            TuitionRoomAssessment.objects
            .filter(school=school, date__lte=today)
            .filter(Q(invigilator=tutor) | Q(subject__sessions__teacher=tutor))
            .annotate(n_results=Count("results", distinct=True))
            .filter(n_results=0).distinct().count())

    # ── The tutor's own money (spec: shown live, only once taught) ────────
    # Scoped to this tutor and to ``is_taught=True``: before the admin marks
    # the session taught there is nothing here at all, and another tutor's
    # rows are never reachable. This is the tutor's own pay, so it is not
    # gated behind ``can_finance`` — that flag guards the tenant's books.
    tutor_earnings = []
    tutor_due = tutor_paid_out = tutor_earned = Decimal("0")
    if is_tutor:
        earned_qs = (TuitionTutorPayment.objects
                     .filter(school=school, teacher=tutor, is_taught=True)
                     .select_related('session__subject'))
        tutor_earnings = earned_qs[:12]
        tutor_due = (earned_qs.filter(is_paid=False)
                     .aggregate(t=Sum('amount'))['t'] or Decimal("0"))
        tutor_paid_out = (earned_qs.filter(is_paid=True)
                          .aggregate(t=Sum('amount'))['t'] or Decimal("0"))
        tutor_earned = tutor_due + tutor_paid_out

    context = {
        "section":          "dashboard",
        "school":           school,
        "today":            today,
        "total_teachers":   TuitionRoomTeacher.objects.filter(school=school).count(),
        "total_students":   (TuitionRoomStudent.objects.filter(
            school=school, **student_scope).distinct().count()
            if is_tutor else TuitionRoomStudent.objects.filter(
                school=school).count()),
        "active_sessions":  active.count(),
        "nonactive_sessions": nonactive.count(),
        "total_hours":      total_hours,
        "recent_sessions":  sessions.select_related('subject', 'teacher').order_by('-date')[:6],
        # new operational sections
        "today_sessions":   today_sessions,
        "upcoming_sessions": upcoming_sessions,
        "att_rate":         att_rate,
        "att_total":        att["total"],
        "billed":           billed,
        "paid_total":       paid_total,
        "collected_month":  collected_month,
        "outstanding":      outstanding,
        "due_assessments":  due_assessments,        "recent_payments": recent_payments,
        # Template conditionals address sections by key (``{% if
        # sections.finance %}``), and Django's dot-lookup silently resolves
        # missing keys to False — on a plain set EVERY branch was dead, so no
        # quick action or section link ever rendered for any role. A dict of
        # granted sections makes the flags real again; Python callers still
        # use the set returned by ``allowed_sections``.
        "sections":         {sec: True for sec in sections},
        # tutor-vs-manager view (spec §3B — the Tutor Dashboard shows the
        # tutor's own assigned work, never the tenant's books)
        "is_tutor":         is_tutor,
        "tutor":            tutor,
        "show_finance":     show_finance,
        "my_subject_count": my_subject_count,
        # tutor KPI strip (self-scoped, Part 4B)
        "today_count":      today_count,
        "upcoming_count":   upcoming_count,
        "pending_assessments": pending_assessments,
        # tutor earnings — own rows, taught only
        "tutor_earnings":   tutor_earnings,
        "tutor_due":        tutor_due,
        "tutor_paid_out":   tutor_paid_out,
        "tutor_earned":     tutor_earned,
    }
    return render(request, 'results/tuition/dashboard.html', context)


# ─── subjects ───────────────────────────────────────────────────────────────

@login_required
def tuition_subjects(request):
    school = _school(request.user)

    if request.method == 'POST':
        name       = request.POST.get('name', '').strip()
        t_ids      = request.POST.getlist('teacher_ids')
        if name:
            subj, created = TuitionRoomSubject.objects.get_or_create(school=school, name=name)
            if t_ids:
                subj.tuition_teachers.set(
                    TuitionRoomTeacher.objects.filter(pk__in=t_ids, school=school))
            messages.success(request, f'Subject "{name}" {"added" if created else "updated"}.')
        return redirect('tuition_subjects')

    subjects = TuitionRoomSubject.objects.filter(school=school)\
        .prefetch_related('tuition_teachers')\
        .annotate(n_sessions=Count('sessions'))
    return render(request, 'results/tuition/subjects.html', {
        'section':  'subjects',
        'subjects': subjects,
        'teachers': TuitionRoomTeacher.objects.filter(school=school),
        'school':   school,
    })


@login_required
def tuition_delete_subject(request, pk):
    school = _school(request.user)
    get_object_or_404(TuitionRoomSubject, pk=pk, school=school).delete()
    messages.success(request, 'Subject deleted.')
    return redirect('tuition_subjects')


# ─── teachers ───────────────────────────────────────────────────────────────

@login_required
def tuition_teachers(request):
    school = _school(request.user)

    if request.method == 'POST':
        name   = request.POST.get('name', '').strip()
        phone  = request.POST.get('phone', '').strip()
        email  = request.POST.get('email', '').strip()
        days   = int(request.POST.get('days_available') or 0)
        s_ids  = request.POST.getlist('subject_ids')
        account_id = request.POST.get('login_user')
        if name:
            account = None
            if account_id:
                account = get_user_model().objects.filter(
                    pk=account_id, school=school, role='teacher').first()
                if account is None:
                    messages.error(request, 'Choose a teacher login from this school.')
                    return redirect('tuition_teachers')
                if TuitionRoomTeacher.objects.filter(
                        school=school, user=account).exists():
                    messages.error(
                        request, f'{account.get_full_name() or account.username} '
                        'is already linked to another tutor profile.')
                    return redirect('tuition_teachers')
            t = TuitionRoomTeacher.objects.create(
                school=school, name=name, phone=phone, email=email, days_available=days)
            if s_ids:
                t.subjects.set(TuitionRoomSubject.objects.filter(pk__in=s_ids, school=school))
            if account is not None:
                _link_tutor_login(t, account)
                messages.success(
                    request,
                    f'Teacher "{name}" added and linked to '
                    f'{account.get_full_name() or account.username}.',
                )
            else:
                TuitionTeacherAccess.objects.get_or_create(teacher=t)
                messages.success(request, f'Teacher "{name}" added.')
        return redirect('tuition_teachers')

    fn  = request.GET.get('name', '').strip()
    fs  = request.GET.get('subject', '').strip()
    qs  = TuitionRoomTeacher.objects.filter(school=school).select_related(
        'user').prefetch_related('subjects')
    if fn: qs = qs.filter(name__icontains=fn)
    if fs: qs = qs.filter(subjects__pk=fs)
    edit_teacher = _edit_target(
        TuitionRoomTeacher, request.GET.get('edit'), school, 'subjects')

    return render(request, 'results/tuition/teachers.html', {
        'section':        'teachers',
        'teachers':       qs,
        'subjects':       TuitionRoomSubject.objects.filter(school=school),
        'filter_name':    fn,
        'filter_subject': fs,
        'edit_teacher':   edit_teacher,
        'teacher_accounts': _teacher_accounts_for_linking(
            school, current_tutor=edit_teacher),
        'school':         school,
    })


@login_required
def tuition_id_cards(request):
    """ID cards for the centre's tutors — front and back, ready to print."""
    from django.urls import reverse

    from .id_cards import tutor_cards

    school = _school(request.user)
    if school is None:
        return redirect('tuition_dashboard')

    q = request.GET.get('q', '').strip()
    tutors = TuitionRoomTeacher.objects.filter(
        school=school).prefetch_related('subjects')
    if q:
        tutors = tutors.filter(name__icontains=q)

    return render(request, 'results/id_cards.html', {
        'kind':           'tutor',
        'kind_label':     'Tutors',
        'show_kind_tabs': False,
        'kinds':          [],
        'cards':          tutor_cards(tutors.order_by('name'), school),
        'q':              q,
        'capped':         False,
        'classes':        [],
        'streams':        [],
        'roles':          [],
        'back_url':       reverse('tuition_teachers'),
        'base_template':  'results/tuition/base.html',
    })


@login_required
def tuition_teacher_edit(request, pk):
    """Edit an existing tutor's own details (never another tenant's).

    Only the fields the list page shows are editable; the tutor's portal
    access flags stay in the Admin Room, where they already belong.
    """
    school = _school(request.user)
    teacher = get_object_or_404(TuitionRoomTeacher, pk=pk, school=school)

    if request.method != 'POST':
        return redirect('tuition_teachers')

    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, 'A teacher needs a name.')
        return redirect('tuition_teachers')

    try:
        days = int(request.POST.get('days_available') or 0)
    except (TypeError, ValueError):
        days = 0

    login_posted = 'login_user' in request.POST
    account_id = request.POST.get('login_user')
    account = None
    if account_id:
        account = get_user_model().objects.filter(
            pk=account_id, school=school, role='teacher').first()
        if account is None:
            messages.error(request, 'Choose a teacher login from this school.')
            return redirect('tuition_teachers')
        clash = TuitionRoomTeacher.objects.filter(
            school=school, user=account).exclude(pk=teacher.pk).exists()
        if clash:
            messages.error(
                request, f'{account.get_full_name() or account.username} '
                'is already linked to another tutor profile.')
            return redirect('tuition_teachers')

    teacher.name = name
    teacher.phone = request.POST.get('phone', '').strip()
    teacher.email = request.POST.get('email', '').strip()
    teacher.days_available = max(days, 0)
    teacher.save()
    teacher.subjects.set(TuitionRoomSubject.objects.filter(
        pk__in=request.POST.getlist('subject_ids'), school=school))
    if account_id:
        _link_tutor_login(teacher, account)
        messages.success(
            request,
            f'Teacher "{name}" updated and linked to '
            f'{account.get_full_name() or account.username}.',
        )
    else:
        # An explicit empty selection unlinks the login while keeping the tutor
        # profile, sessions and history intact. Older forms that omit the field
        # entirely leave an existing link untouched.
        if login_posted and teacher.user_id:
            teacher.user = None
            teacher.save(update_fields=['user'])
        messages.success(request, f'Teacher "{name}" updated.')
    return redirect('tuition_teachers')


@login_required
def tuition_delete_teacher(request, pk):
    school = _school(request.user)
    get_object_or_404(TuitionRoomTeacher, pk=pk, school=school).delete()
    messages.success(request, 'Teacher deleted.')
    return redirect('tuition_teachers')


@login_required
def tuition_teachers_by_subject(request):
    """AJAX — teachers for a given subject."""
    school     = _school(request.user)
    subject_id = request.GET.get('subject_id')
    teachers   = list(TuitionRoomTeacher.objects.filter(
        school=school, subjects__pk=subject_id).values('id', 'name'))
    return JsonResponse({'teachers': teachers})


# ─── sessions ───────────────────────────────────────────────────────────────

@login_required
def tuition_sessions(request):
    school = _school(request.user)

    if request.method == 'POST':
        subject = _get_school_obj(TuitionRoomSubject, request.POST.get('subject'), school)
        teacher = _get_school_obj(TuitionRoomTeacher, request.POST.get('teacher'), school)
        date = request.POST.get('date')
        stype = request.POST.get('session_type')
        # Conflict detection: one tutor cannot run two sessions in the same
        # fixed window on the same day (TR_SESSION_TIME_DATA slots).
        if teacher and date and stype and TuitionRoomSession.objects.filter(
                school=school, teacher=teacher, date=date,
                session_type=stype).exists():
            messages.error(
                request,
                f'{teacher.name} is already booked for a {stype.replace("_", " ")} '
                f'session on {date}. Choose another tutor, day or time slot.',
            )
            return redirect('tuition_sessions')
        TuitionRoomSession.objects.create(
            school       = school,
            session_type = stype,
            subject      = subject,
            teacher      = teacher,
            date         = date,
            is_recurring = request.POST.get('is_recurring') == 'on',
        )
        messages.success(request, 'Session booked successfully.')
        return redirect('tuition_sessions')

    fs = request.GET.get('subject', '').strip()
    ft = request.GET.get('teacher', '').strip()
    qs = TuitionRoomSession.objects.filter(school=school).select_related('subject', 'teacher').order_by('-date')
    if fs: qs = qs.filter(subject__pk=fs)
    if ft: qs = qs.filter(teacher__pk=ft)

    return render(request, 'results/tuition/sessions.html', {
        'section':        'sessions',
        'sessions':       qs,
        'subjects':       TuitionRoomSubject.objects.filter(school=school),
        'teachers':       TuitionRoomTeacher.objects.filter(school=school),
        'session_types':  TuitionRoomSession._meta.get_field('session_type').choices,
        'filter_subject': fs,
        'filter_teacher': ft,
        'school':         school,
    })


@login_required
def tuition_delete_session(request, pk):
    school = _school(request.user)
    get_object_or_404(TuitionRoomSession, pk=pk, school=school).delete()
    messages.success(request, 'Session deleted.')
    return redirect('tuition_sessions')


@login_required
def tuition_sessions_excel(request):
    school = _school(request.user)
    fs = request.GET.get('subject', '')
    ft = request.GET.get('teacher', '')
    qs = TuitionRoomSession.objects.filter(school=school).select_related('subject', 'teacher').order_by('-date')
    if fs: qs = qs.filter(subject__pk=fs)
    if ft: qs = qs.filter(teacher__pk=ft)

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Sessions'
    _wb_header(ws, ['#', 'Session', 'Time', 'Date', 'Subject', 'Teacher', 'Status'],
               [5, 24, 16, 13, 22, 22, 10])
    for i, s in enumerate(qs, 1):
        ws.append([i, s.get_session_type_display(), s.time_range, str(s.date),
                   str(s.subject or ''), str(s.teacher or ''), s.status_display])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    r = HttpResponse(out, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    r['Content-Disposition'] = 'attachment; filename="tuition_sessions.xlsx"'
    return r


# ─── students ───────────────────────────────────────────────────────────────@login_required
def tuition_students(request):
    from django.core.paginator import Paginator

    school = _school(request.user)

    if request.method == 'POST':
        name  = request.POST.get('name', '').strip()
        date  = request.POST.get('date_registered')
        s_ids = request.POST.getlist('sessions')
        if name and date:
            teacher = _get_school_obj(TuitionRoomTeacher, request.POST.get('teacher'), school)
            # Duplicate guard: a student with the same name already enrolled
            # in the same sessions is refused rather than silently duplicated.
            dup = TuitionRoomStudent.objects.filter(
                school=school, name__iexact=name).first()
            if dup is not None and not request.POST.get('allow_duplicate'):
                messages.error(
                    request,
                    f'A tuition student named "{name}" already exists. '
                    'Open the existing record instead, or tick "Create anyway" '
                    'if this is a different person.',
                )
                return redirect('tuition_students')
            # Conflict detection: two chosen sessions in the same fixed slot
            # would double-book the student (same date + session window).
            clash = {}
            for sess in TuitionRoomSession.objects.filter(
                    pk__in=s_ids, school=school):
                key = (sess.date, sess.session_type)
                clash.setdefault(key, []).append(sess)
            if any(len(v) > 1 for v in clash.values()):
                messages.error(
                    request,
                    'Two of the selected sessions fall in the same time slot — '
                    'the student cannot attend both. Pick one per slot.',
                )
                return redirect('tuition_students')
            st = TuitionRoomStudent.objects.create(
                school=school, name=name,
                gender      = request.POST.get('gender', ''),
                grade_level = request.POST.get('grade_level', '').strip(),
                teacher     = teacher,
                date_registered = date,
            )
            if s_ids:
                st.sessions.set(TuitionRoomSession.objects.filter(pk__in=s_ids, school=school))
            messages.success(request, f'Student "{name}" added.')
        return redirect('tuition_students')

    fn  = request.GET.get('name', '').strip()
    fse = request.GET.get('session', '').strip()
    flag = request.GET.get('flag', '').strip()
    qs = TuitionRoomStudent.objects.filter(school=school).select_related('teacher').prefetch_related(
        'sessions', 'user_links__parent', 'user_links__student_user')
    if fn:  qs = qs.filter(name__icontains=fn)
    if fse: qs = qs.filter(sessions__pk=fse)

    page = Paginator(qs.order_by('name'), 20).get_page(request.GET.get('page'))
    ids = [st.pk for st in page.object_list]

    # Three grouped SQL aggregates for the visible page only — never one
    # query per row, never the whole table loaded into Python.
    paid_map = dict(
        TuitionRoomPayment.objects.filter(school=school, student_id__in=ids)
        .values('student_id').annotate(t=Sum('amount')).values_list('student_id', 't'))
    billed_map = dict(
        TuitionRoomFeeStructure.objects.filter(
            session__school=school, session__enrolled_students__in=ids)
        .values('session__enrolled_students')
        .annotate(t=Sum('amount')).values_list('session__enrolled_students', 't'))
    att_map = {r['student_id']: r for r in
               TuitionAttendanceRecord.objects.filter(student_id__in=ids)
               .values('student_id').annotate(
                   total=Count('pk'),
                   present=Count('pk', filter=Q(status='Present')))}

    rows = []
    for st in page.object_list:
        billed = billed_map.get(st.pk) or Decimal('0')
        paid = paid_map.get(st.pk) or Decimal('0')
        att = att_map.get(st.pk) or {'total': 0, 'present': 0}
        rate = round(att['present'] / att['total'] * 100, 1) if att['total'] else None
        rows.append({
            'student': st,
            'guardians': [l.parent for l in st.user_links.all() if l.parent_id],
            'portal_user': next((l.student_user for l in st.user_links.all()
                                 if l.student_user_id), None),
            'billed': billed, 'paid': paid,
            'balance': max(billed - paid, Decimal('0')),
            'att_rate': rate, 'att_total': att['total'],
        })

    if flag == 'balance':
        rows = [r for r in rows if r['balance'] > 0]
    elif flag == 'low_att':
        rows = [r for r in rows if r['att_rate'] is not None and r['att_rate'] < 80]

    return render(request, 'results/tuition/students.html', {
        'section':         'students',
        'page':            page,
        'rows':            rows,
        'students':        page.object_list,  # template compat
        'sessions':        TuitionRoomSession.objects.filter(school=school).select_related('subject'),
        'teachers':        TuitionRoomTeacher.objects.filter(school=school),
        'filter_name':     fn,
        'filter_session':  fse,
        'filter_flag':     flag,
        'edit_student':    _edit_target(
            TuitionRoomStudent, request.GET.get('edit'), school, 'sessions'),
        'school':          school,
    })


@login_required
def tuition_student_edit(request, pk):
    """Edit a tuition student's details.

    The same guards the create flow already uses apply here: name and date
    are required, a same-named colleague must be acknowledged, and two
    sessions in one time slot are refused. The student row is looked up
    inside the caller's own school, so a foreign pk is a 404.
    """
    school = _school(request.user)
    student = get_object_or_404(TuitionRoomStudent, pk=pk, school=school)

    if request.method != 'POST':
        return redirect('tuition_students')

    name = request.POST.get('name', '').strip()
    date = request.POST.get('date_registered')
    if not (name and date):
        messages.error(request, 'A student needs a name and a registration date.')
        return redirect('tuition_students')

    duplicate = (TuitionRoomStudent.objects
                 .filter(school=school, name__iexact=name)
                 .exclude(pk=student.pk).first())
    if duplicate is not None and not request.POST.get('allow_duplicate'):
        messages.error(
            request,
            f'Another tuition student is already named "{name}". Edit that '
            'record instead, or tick "Save anyway" if this is a different person.',
        )
        return redirect('tuition_students')

    chosen = list(TuitionRoomSession.objects.filter(
        pk__in=request.POST.getlist('sessions'), school=school))
    slots = {}
    for session in chosen:
        slots.setdefault((session.date, session.session_type), []).append(session)
    if any(len(v) > 1 for v in slots.values()):
        messages.error(
            request,
            'Two of the selected sessions fall in the same time slot — '
            'the student cannot attend both. Pick one per slot.',
        )
        return redirect('tuition_students')

    student.name = name
    student.gender = request.POST.get('gender', '')
    student.grade_level = request.POST.get('grade_level', '').strip()
    student.teacher = _get_school_obj(
        TuitionRoomTeacher, request.POST.get('teacher'), school)
    student.date_registered = date
    student.save()
    student.sessions.set(chosen)
    messages.success(request, f'Student "{name}" updated.')
    return redirect('tuition_students')


@login_required
def tuition_students_excel(request):
    school = _school(request.user)
    fn  = request.GET.get('name', '')
    fse = request.GET.get('session', '')
    qs  = TuitionRoomStudent.objects.filter(school=school).select_related('teacher').prefetch_related('sessions')
    if fn:  qs = qs.filter(name__icontains=fn)
    if fse: qs = qs.filter(sessions__pk=fse)

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Students'
    _wb_header(ws, ['#', 'Name', 'Sessions Registered', 'Gender', 'Grade Level', 'Teacher', 'Date Registered'],
               [5, 22, 34, 10, 14, 22, 16])
    for i, st in enumerate(qs, 1):
        snames = ', '.join(str(s) for s in st.sessions.all()[:4])
        ws.append([i, st.name, snames, st.gender, st.grade_level,
                   str(st.teacher or ''), str(st.date_registered)])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    r = HttpResponse(out, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    r['Content-Disposition'] = 'attachment; filename="tuition_students.xlsx"'
    return r


# ─── assessment ─────────────────────────────────────────────────────────────

def _sitting_minutes(value):
    """Whole minutes from a form field — 0/blank/garbage means "not set"."""
    try:
        minutes = int(str(value or '').strip())
    except (TypeError, ValueError):
        return 0
    return max(0, minutes)


def _pass_mark(value, default=50):
    try:
        mark = int(str(value or '').strip())
    except (TypeError, ValueError):
        return default
    return min(100, max(0, mark))


def _sitting_rules(post):
    """(duration_minutes, extra_minutes, pass_mark) from the setup form.

    ``untimed`` wins over any minutes left in the box: the paper is stored
    with no duration at all so nothing downstream can invent a deadline.
    """
    if post.get('untimed') == 'on':
        duration = None
    else:
        duration = _sitting_minutes(post.get('duration_minutes')) or None
    return duration, _sitting_minutes(post.get('extra_minutes')), _pass_mark(post.get('pass_mark'))


@login_required
def tuition_assessment(request):
    school = _school(request.user)

    if request.method == 'POST':
        name  = request.POST.get('name', '').strip()
        date  = request.POST.get('date')
        if name and date:
            subject     = _get_school_obj(TuitionRoomSubject, request.POST.get('subject'), school)
            invigilator = _get_school_obj(TuitionRoomTeacher, request.POST.get('invigilator'), school)
            duration, extra, pass_mark = _sitting_rules(request.POST)
            a = TuitionRoomAssessment.objects.create(
                school        = school, name=name,
                subject       = subject,
                examiner_name = request.POST.get('examiner_name', '').strip(),
                invigilator   = invigilator,
                date          = date,
                start_time    = request.POST.get('start_time') or None,
                end_time      = request.POST.get('end_time') or None,
                duration_minutes = duration,
                extra_minutes    = extra,
                pass_mark        = pass_mark,
            )
            s_ids = request.POST.getlist('student_ids')
            if s_ids:
                a.assigned_students.set(TuitionRoomStudent.objects.filter(pk__in=s_ids, school=school))
            messages.success(request, f'Assessment "{name}" created.')
        return redirect('tuition_assessment')

    fn  = request.GET.get('name', '').strip()
    fd  = request.GET.get('date', '').strip()
    qs  = TuitionRoomAssessment.objects.filter(school=school)\
        .select_related('subject', 'invigilator')\
        .annotate(n_assigned=Count('assigned_students')).order_by('-date')
    if fn: qs = qs.filter(name__icontains=fn)
    if fd: qs = qs.filter(date=fd)

    results = TuitionStudentResult.objects.filter(
        assessment__school=school).select_related('student', 'assessment')

    return render(request, 'results/tuition/assessment.html', {
        'section':      'assessment',
        'assessments':  qs,
        'results':      results,
        'subjects':     TuitionRoomSubject.objects.filter(school=school),
        'teachers':     TuitionRoomTeacher.objects.filter(school=school),
        'students':     TuitionRoomStudent.objects.filter(school=school),
        'filter_name':  fn,
        'filter_date':  fd,
        'school':       school,
    })


@login_required
def tuition_assessment_detail(request, pk):
    school = _school(request.user)
    a = get_object_or_404(
        TuitionRoomAssessment.objects.select_related('subject', 'invigilator')
        .prefetch_related('assigned_students', 'questions'),
        pk=pk, school=school)

    if request.method == 'POST':
        action = request.POST.get('action', 'add_question')

        if action == 'update_settings':
            from .tuition_exams import reschedule_attempts
            duration, extra, pass_mark = _sitting_rules(request.POST)
            a.duration_minutes = duration
            a.extra_minutes = extra
            a.pass_mark = pass_mark
            a.save(update_fields=['duration_minutes', 'extra_minutes', 'pass_mark'])
            # The rules are live, not frozen at creation: sittings still open
            # are re-based on the new window (and a sitting that only closed
            # because the old window was short reopens). Submitted papers and
            # their results are untouched.
            rescheduled = reschedule_attempts(a)
            rules = (f'{duration} min + {extra} min extra' if a.is_timed
                     else 'no time limit')
            tail = (f' {rescheduled} sitting{rescheduled == 1 and "" or "s"} '
                    'in progress updated.' if rescheduled else
                    ' No sittings were in progress.')
            messages.success(
                request,
                f'Sitting rules saved: {rules}, pass mark {pass_mark}%.{tail}',
            )
            return redirect('tuition_assessment_detail', pk=pk)

        if action == 'record_result':
            # Score entry: only students assigned to THIS assessment, only
            # within the assessment's own marks total, update-or-create on
            # the (assessment, student) unique constraint — never a new row
            # per submission.
            student = _get_school_obj(
                TuitionRoomStudent, request.POST.get('student_id'), school)
            if student is None or not a.assigned_students.filter(
                    pk=student.pk).exists():
                messages.error(
                    request,
                    'Choose a student assigned to this assessment.',
                )
                return redirect('tuition_assessment_detail', pk=pk)
            total_marks = a.questions.aggregate(t=Sum('marks'))['t'] or 0
            absent = request.POST.get('is_absent') == 'on'
            try:
                score = Decimal(str(request.POST.get('score') or '0').strip() or '0')
            except (InvalidOperation, ValueError, TypeError):
                score = None
            if not absent and (score is None or score < 0
                                or (total_marks and score > total_marks)):
                messages.error(
                    request,
                    f'Enter a score between 0 and {total_marks or "—"} marks, '
                    'or tick Absent.',
                )
                return redirect('tuition_assessment_detail', pk=pk)
            TuitionStudentResult.objects.update_or_create(
                assessment=a, student=student,
                defaults={'score': score or 0, 'is_absent': absent},
            )
            messages.success(
                request, f'Result recorded for {student.name}.')
            return redirect('tuition_assessment_detail', pk=pk)

        qt = request.POST.get('question_text', '').strip()
        if qt:
            TuitionRoomQuestion.objects.create(
                assessment     = a,
                question_text  = qt,
                question_type  = request.POST.get('question_type', 'mcq'),
                marks          = int(request.POST.get('marks') or 1),
                choice_a       = request.POST.get('choice_a', '').strip(),
                choice_b       = request.POST.get('choice_b', '').strip(),
                choice_c       = request.POST.get('choice_c', '').strip(),
                choice_d       = request.POST.get('choice_d', '').strip(),
                correct_answer = request.POST.get('correct_answer', '').strip(),
            )
            messages.success(request, 'Question added.')
        return redirect('tuition_assessment_detail', pk=pk)

    questions   = a.questions.all()
    total_marks = questions.aggregate(t=Sum('marks'))['t'] or 0
    results     = a.results.select_related('student')
    for r in results:
        r.pct = r.percent()
        r.passed = r.passed()
    return render(request, 'results/tuition/assessment_detail.html', {
        'section':      'assessment',
        'assessment':   a,
        'questions':    questions,
        'total_marks':  total_marks,
        'results':      results,
        'attempts':     a.attempts.select_related('student').order_by('-started_at')[:20],
        'school':       school,
    })


@login_required
def tuition_delete_question(request, pk):
    school = _school(request.user)
    q = get_object_or_404(TuitionRoomQuestion, pk=pk, assessment__school=school)
    a_pk = q.assessment_id
    q.delete()
    messages.success(request, 'Question deleted.')
    return redirect('tuition_assessment_detail', pk=a_pk)


@login_required
def tuition_assessment_excel(request):
    school = _school(request.user)
    fn = request.GET.get('name', '')
    fd = request.GET.get('date', '')
    qs = TuitionRoomAssessment.objects.filter(school=school).select_related('subject', 'invigilator').order_by('-date')
    if fn: qs = qs.filter(name__icontains=fn)
    if fd: qs = qs.filter(date=fd)

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Assessments'
    _wb_header(ws, ['#', 'Assessment', 'Subject', 'Examiner', 'Invigilator', 'Status', 'Date', 'Start', 'End', 'Students'],
               [5, 28, 18, 20, 20, 8, 13, 10, 10, 10])
    for i, a in enumerate(qs, 1):
        ws.append([i, a.name, str(a.subject or ''), a.examiner_name,
                   str(a.invigilator or ''), a.status, str(a.date),
                   str(a.start_time), str(a.end_time), a.assigned_students.count()])

    ws2 = wb.create_sheet('Results')
    _wb_header(ws2, ['Assessment', 'Student', 'Score', 'Absent'], [28, 22, 10, 10])
    for r in TuitionStudentResult.objects.filter(assessment__school=school).select_related('assessment', 'student'):
        ws2.append([r.assessment.name, r.student.name, str(r.score), 'Yes' if r.is_absent else 'No'])

    out = io.BytesIO(); wb.save(out); out.seek(0)
    resp = HttpResponse(out, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="tuition_assessments.xlsx"'
    return resp


# ─── timetable ──────────────────────────────────────────────────────────────

@login_required
def tuition_timetable(request):
    school = _school(request.user)
    fst = request.GET.get('student', '')
    ft  = request.GET.get('teacher', '')

    selected_student = None
    student_sessions = []
    if fst:
        try:
            selected_student = TuitionRoomStudent.objects.get(pk=fst, school=school)
            student_sessions = selected_student.sessions.select_related(
                'subject', 'teacher').annotate(
                n_students=Count('enrolled_students')).order_by('date')
        except TuitionRoomStudent.DoesNotExist:
            pass

    selected_teacher = None
    teacher_sessions = []
    if ft:
        try:
            selected_teacher = TuitionRoomTeacher.objects.get(pk=ft, school=school)
            teacher_sessions = TuitionRoomSession.objects.filter(
                teacher=selected_teacher).select_related('subject').annotate(
                n_students=Count('enrolled_students')).order_by('date')
        except TuitionRoomTeacher.DoesNotExist:
            pass

    return render(request, 'results/tuition/timetable.html', {
        'section':          'timetable',
        'students':         TuitionRoomStudent.objects.filter(school=school),
        'teachers':         TuitionRoomTeacher.objects.filter(school=school),
        'student_sessions': student_sessions,
        'teacher_sessions': teacher_sessions,
        'all_sessions':     TuitionRoomSession.objects.filter(school=school)
                                .select_related('subject', 'teacher')
                                .annotate(n_students=Count('enrolled_students'))
                                .order_by('date'),
        'selected_student': selected_student,
        'selected_teacher': selected_teacher,
        'filter_student':   fst,
        'filter_teacher':   ft,
        'school':           school,
    })


# ─── attendance ─────────────────────────────────────────────────────────────

@login_required
def tuition_attendance(request):
    school = _school(request.user)
    fse = request.GET.get('session', '').strip()
    fst = request.GET.get('student', '').strip()

    records = TuitionAttendanceRecord.objects.filter(
        student__school=school).select_related('student', 'session__subject').order_by('-date')
    if fse: records = records.filter(session__pk=fse)
    if fst: records = records.filter(student__pk=fst)

    return render(request, 'results/tuition/attendance.html', {
        'section':         'attendance',
        'sessions':        TuitionRoomSession.objects.filter(school=school).select_related('subject').order_by('-date'),
        'records':         records,
        'students':        TuitionRoomStudent.objects.filter(school=school),
        'filter_session':  fse,
        'filter_student':  fst,
        'school':          school,
    })


@login_required
def tuition_session_students_json(request, session_pk):
    """AJAX — students for a session + today's existing attendance."""
    school  = _school(request.user)
    session = get_object_or_404(TuitionRoomSession, pk=session_pk, school=school)
    today   = str(timezone.now().date())

    enrolled = list(session.enrolled_students.values('id', 'name'))
    if not enrolled:
        enrolled = list(TuitionRoomStudent.objects.filter(school=school).values('id', 'name'))

    existing = {str(r.student_id): r.status
                for r in TuitionAttendanceRecord.objects.filter(session=session, date=today)}
    for s in enrolled:
        s['status'] = existing.get(str(s['id']), 'Present')

    return JsonResponse({'students': enrolled, 'date': today, 'session_name': str(session)})


@login_required
def tuition_mark_attendance(request):
    """POST (JSON body) — save attendance for a session."""
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    school  = _school(request.user)
    data    = json.loads(request.body)
    session = get_object_or_404(TuitionRoomSession, pk=data.get('session_id'), school=school)
    date    = data.get('date', str(timezone.now().date()))
    marker  = request.user.get_full_name() or request.user.username

    # Validate each student belongs to this school before saving
    valid_student_ids = set(
        TuitionRoomStudent.objects.filter(school=school).values_list('pk', flat=True))
    saved = 0
    for rec in data.get('records', []):
        sid = rec.get('student_id')
        if sid not in valid_student_ids:
            continue  # silently skip cross-school IDs
        TuitionAttendanceRecord.objects.update_or_create(
            student_id=sid, session=session, date=date,
            defaults={'status': rec.get('status', 'Present'), 'marked_by': marker},
        )
        saved += 1
    return JsonResponse({'ok': True, 'message': f'Attendance saved for {saved} student(s).'})


@login_required
def tuition_attendance_excel(request):
    school = _school(request.user)
    fse = request.GET.get('session', '')
    fst = request.GET.get('student', '')
    qs  = TuitionAttendanceRecord.objects.filter(
        student__school=school).select_related('student', 'session__subject').order_by('-date')
    if fse: qs = qs.filter(session__pk=fse)
    if fst: qs = qs.filter(student__pk=fst)

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Attendance'
    _wb_header(ws, ['#', 'Date', 'Student', 'Session', 'Status', 'Marked By'],
               [5, 13, 22, 30, 10, 22])
    for i, r in enumerate(qs, 1):
        ws.append([i, str(r.date), r.student.name, str(r.session), r.status, r.marked_by])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    resp = HttpResponse(out, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="tuition_attendance.xlsx"'
    return resp


# ─── finance ────────────────────────────────────────────────────────────────

@login_required
def tuition_finance(request):
    school = _school(request.user)

    if request.method == 'POST':
        action = request.POST.get('action')

        def _positive_amount(raw):
            """Server-side money validation: Decimal only, strictly positive.
            Returns None when invalid so nothing is written."""
            try:
                value = Decimal(str(raw or '').strip())
            except (InvalidOperation, ValueError, TypeError):
                return None
            if value <= 0 or value.as_tuple().exponent < -2:
                return None
            return value

        if action == 'add_fee':
            session = _get_school_obj(TuitionRoomSession, request.POST.get('session_id'), school)
            item    = request.POST.get('item_name', '').strip()
            amt     = _positive_amount(request.POST.get('amount'))
            if session and item and amt:
                TuitionRoomFeeStructure.objects.create(
                    session=session, item_name=item, amount=amt)
                messages.success(request, 'Fee item added.')
            else:
                messages.error(request, 'Enter a valid amount (a positive number with at most 2 decimals).')

        elif action == 'del_fee':
            TuitionRoomFeeStructure.objects.filter(
                pk=request.POST.get('fee_id'), session__school=school).delete()
            messages.success(request, 'Fee item removed.')

        elif action == 'add_payment':
            session = _get_school_obj(TuitionRoomSession, request.POST.get('session_id'), school)
            student = _get_school_obj(TuitionRoomStudent, request.POST.get('student_id'), school)
            amt     = _positive_amount(request.POST.get('amount'))
            if session and student and amt:
                # Confirm-first flow: the template posts a marker after the
                # confirmation step; a bare crafted POST is still accepted
                # (server-side validity above) but never with invalid money.
                TuitionRoomPayment.objects.create(
                    school=school, student=student, session=session,
                    item=request.POST.get('item', '').strip(), amount=amt)
                messages.success(request, 'Payment recorded.')
            else:
                messages.error(request, 'Payment not recorded — choose session, student and a valid positive amount.')

        elif action == 'add_tutor_pay':
            """Set what a tutor is owed for one session (Finance Room → Tutor
            Payment). Amount only — nothing here is visible to the tutor
            until the same admin marks the session as taught."""
            session = _get_school_obj(TuitionRoomSession, request.POST.get('session_id'), school)
            teacher = _get_school_obj(TuitionRoomTeacher,
                                       request.POST.get('teacher_id'), school)
            amt = _positive_amount(request.POST.get('amount'))
            if session and teacher and amt:
                _, created = TuitionTutorPayment.objects.update_or_create(
                    school=school, session=session, teacher=teacher,
                    defaults={
                        'amount': amt,
                        'note': request.POST.get('note', '').strip()[:200],
                        'created_by': request.user,
                    },
                )
                messages.success(
                    request,
                    'Tutor payment %s for %s.' %
                    ('added' if created else 'updated', teacher.name))
            else:
                messages.error(
                    request,
                    'Tutor payment not saved — choose a session, a tutor and '
                    'a valid positive amount.')

        elif action in ('tutor_pay_taught', 'tutor_pay_paid'):
            # Server-side, tenant-scoped: a crafted pk from another school
            # simply does not match and the row is left untouched.
            obj = TuitionTutorPayment.objects.filter(
                pk=request.POST.get('pay_id'), school=school).first()
            if obj is None:
                messages.error(request, 'Tutor payment not found.')
            else:
                want = request.POST.get('value', '1') != '0'
                if action == 'tutor_pay_taught':
                    obj.is_taught = want
                    obj.taught_at = timezone.now() if want else None
                    label = 'Session marked as taught' if want \
                        else 'Session marked as not taught'
                else:
                    obj.is_paid = want
                    obj.paid_at = timezone.now() if want else None
                    label = 'Tutor payment marked as paid' if want \
                        else 'Tutor payment reopened'
                obj.save(update_fields=['is_taught', 'taught_at', 'is_paid',
                                        'paid_at', 'updated_at'])
                messages.success(request, f'{label} — {obj.teacher.name}.')

        elif action == 'del_tutor_pay':
            obj = TuitionTutorPayment.objects.filter(
                pk=request.POST.get('pay_id'), school=school).first()
            if obj is None:
                messages.error(request, 'Tutor payment not found.')
            else:
                obj.delete()
                messages.success(request, 'Tutor payment removed.')

        return redirect('tuition_finance')

    fstu = request.GET.get('student', '')
    fdt  = request.GET.get('date', '')

    from django.core.paginator import Paginator as _Paginator

    all_payments = TuitionRoomPayment.objects.filter(school=school)\
        .select_related('student', 'session__subject').order_by('-date_paid')
    if fstu: all_payments = all_payments.filter(student__pk=fstu)
    if fdt:  all_payments = all_payments.filter(date_paid=fdt)
    # Paginated: the payment ledger is unbounded, the page is not.
    all_payments = _Paginator(all_payments, 20).get_page(
        request.GET.get('pay_page'))

    payment_summary = (
        TuitionRoomPayment.objects.filter(school=school)
        .values('student__id', 'student__name', 'session__id')
        .annotate(total_paid=Sum('amount'), last_date=Max('date_paid'))
        .order_by('-last_date')
    )

    tutor_totals = TuitionTutorPayment.objects.filter(school=school).aggregate(
        total=Sum('amount'),
        taught=Sum('amount', filter=Q(is_taught=True)),
        paid=Sum('amount', filter=Q(is_paid=True)),
    )

    return render(request, 'results/tuition/finance.html', {
        'section':         'finance',
        'sessions':        TuitionRoomSession.objects.filter(school=school)
                            .annotate(n_fees=Count('fee_structures'))
                            .prefetch_related('fee_structures')
                            .select_related('subject').order_by('-date'),
        'students':        TuitionRoomStudent.objects.filter(school=school),
        'payment_summary': payment_summary,
        'all_payments':    all_payments,
        'filter_student':  fstu,
        'filter_date':     fdt,
        'school':          school,
        # ── Tutor Payment tab ────────────────────────────────────────
        'tutor_teachers':  TuitionRoomTeacher.objects.filter(
            school=school).order_by('name'),
        'tutor_payments':  TuitionTutorPayment.objects.filter(school=school)
                           .select_related('teacher', 'session__subject')
                           .order_by('-created_at'),
        'tp_total':        tutor_totals['total'] or Decimal('0'),
        'tp_taught':       tutor_totals['taught'] or Decimal('0'),
        'tp_paid':         tutor_totals['paid'] or Decimal('0'),
    })


@login_required
def tuition_finance_excel(request):
    school = _school(request.user)
    etype  = request.GET.get('type', 'payments')
    fstu   = request.GET.get('student', '')
    fdt    = request.GET.get('date', '')

    wb = openpyxl.Workbook()

    if etype == 'fee_structure':
        ws = wb.active; ws.title = 'Fee Structure'
        _wb_header(ws, ['#', 'Session', 'Item', 'Amount (KES)'], [5, 30, 24, 15])
        for i, fs in enumerate(TuitionRoomFeeStructure.objects.filter(
                session__school=school).select_related('session__subject'), 1):
            ws.append([i, str(fs.session), fs.item_name, float(fs.amount)])

    elif etype == 'statement':
        ws = wb.active; ws.title = 'Fee Statement'
        _wb_header(ws, ['#', 'Student', 'Session', 'Item', 'Amount (KES)', 'Date'], [5, 22, 30, 22, 15, 13])
        qs = TuitionRoomPayment.objects.filter(school=school)\
            .select_related('student', 'session__subject').order_by('-date_paid')
        if fstu: qs = qs.filter(student__pk=fstu)
        if fdt:  qs = qs.filter(date_paid=fdt)
        for i, p in enumerate(qs, 1):
            ws.append([i, p.student.name, str(p.session), p.item, float(p.amount), str(p.date_paid)])

    else:
        ws = wb.active; ws.title = 'Payments'
        _wb_header(ws, ['#', 'Student', 'Session', 'Total Paid (KES)', 'Last Payment'], [5, 22, 30, 18, 15])
        qs = (TuitionRoomPayment.objects.filter(school=school)
              .values('student__id', 'student__name', 'session__id')
              .annotate(total=Sum('amount'), last=Max('date_paid')).order_by('-last'))
        if fstu: qs = qs.filter(student__pk=fstu)
        for i, row in enumerate(qs, 1):
            try:
                sess_name = str(TuitionRoomSession.objects.get(pk=row['session__id']))
            except Exception:
                sess_name = ''
            ws.append([i, row['student__name'], sess_name, float(row['total']), str(row['last'])])

    out = io.BytesIO(); wb.save(out); out.seek(0)
    resp = HttpResponse(out, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="tuition_finance_{etype}.xlsx"'
    return resp


# ─── admin room ─────────────────────────────────────────────────────────────

@login_required
def _create_tuition_login(request, school):
    """Create a login that belongs to the Tuition Room ONLY.

    The account is a plain manager-role user of this tenant with no school
    Teacher/StaffRecord behind it, linked to a ``TuitionRoomTeacher`` row —
    so on sign-in it lands directly in the Tuition Room (never the School
    Admin Dashboard) and is governed entirely by the Admin Room section
    flags below. Standalone tenants are covered by the tenant rule too.
    """
    from django.contrib.auth import get_user_model

    User = get_user_model()
    name = (request.POST.get("tutor_name") or "").strip()
    email = (request.POST.get("tutor_email") or "").strip().lower() or None
    username = (request.POST.get("username") or "").strip()
    password = request.POST.get("password") or ""

    if not name or not username or len(password) < 6:
        messages.error(
            request,
            "Tutor name, username and a password of at least 6 characters "
            "are required.",
        )
        return redirect("tuition_admin_room")
    if User.objects.filter(username__iexact=username).exists():
        messages.error(request, f'Username "{username}" is already taken.')
        return redirect("tuition_admin_room")

    tutor = None
    if email:
        tutor = TuitionRoomTeacher.objects.filter(
            school=school, email__iexact=email).first()
    if tutor is None:
        tutor = TuitionRoomTeacher.objects.filter(
            school=school, name__iexact=name).first()
    if tutor is None:
        tutor = TuitionRoomTeacher.objects.create(
            school=school, name=name, email=email or "")
    elif tutor.user_id:
        messages.error(
            request,
            f'"{tutor.name}" already has the login "{tutor.user.username}".',
        )
        return redirect("tuition_admin_room")

    parts = name.split()
    user = User.objects.create_user(
        username=username,
        email=email or "",
        password=password,
        role="teacher",
        school=school,
        first_name=parts[0][:150] if parts else "",
        last_name=" ".join(parts[1:])[:150],
        must_change_password=True,
    )
    tutor.user = user
    tutor.save(update_fields=["user"])
    TuitionTeacherAccess.objects.get_or_create(teacher=tutor)
    messages.success(
        request,
        f'Login created for {tutor.name} — they land in the Tuition Room '
        f'only. Sign in as "{username}", then grant their sections below.',
    )
    return redirect("tuition_admin_room")


def tuition_admin_room(request):
    school   = _school(request.user)
    teachers = TuitionRoomTeacher.objects.filter(school=school)
    for t in teachers:
        TuitionTeacherAccess.objects.get_or_create(teacher=t)

    if request.method == 'POST':
        if request.POST.get("action") == "create_login":
            return _create_tuition_login(request, school)
        teachers = teachers.select_related('access')
        for t in teachers:
            ac = t.access
            ac.can_subjects   = f'can_subjects_{t.pk}'   in request.POST
            ac.can_teachers   = f'can_teachers_{t.pk}'   in request.POST
            ac.can_sessions   = f'can_sessions_{t.pk}'   in request.POST
            ac.can_students   = f'can_students_{t.pk}'   in request.POST
            ac.can_assessment = f'can_assessment_{t.pk}' in request.POST
            ac.can_timetable  = f'can_timetable_{t.pk}'  in request.POST
            ac.can_attendance = f'can_attendance_{t.pk}' in request.POST
            ac.can_finance    = f'can_finance_{t.pk}'    in request.POST
            ac.can_admin      = f'can_admin_{t.pk}'      in request.POST
            ac.can_analytics  = f'can_analytics_{t.pk}'  in request.POST
            ac.save()
        messages.success(request, 'Access permissions updated.')
        return redirect('tuition_admin_room')

    return render(request, 'results/tuition/admin_room.html', {
        'section':  'admin',
        'teachers': teachers.select_related('access'),
        'school':   school,
    })


# ─── analytics ──────────────────────────────────────────────────────────────

@login_required
def tuition_analytics(request):
    school = _school(request.user)
    today  = timezone.now().date()

    # Finance
    total_revenue    = TuitionRoomPayment.objects.filter(school=school)\
        .aggregate(t=Sum('amount'))['t'] or 0
    revenue_gender   = list(TuitionRoomPayment.objects.filter(school=school)
        .values('student__gender').annotate(total=Sum('amount')).order_by('student__gender'))
    monthly_revenue  = list(TuitionRoomPayment.objects.filter(school=school)
        .annotate(month=TruncMonth('date_paid'))
        .values('month').annotate(total=Sum('amount')).order_by('month'))

    # Sessions (enrolled count pre-aggregated — never N+1 in the template)
    sessions = TuitionRoomSession.objects.filter(school=school)\
        .select_related('subject')\
        .annotate(n_students=Count('enrolled_students'))

    # Assessments
    assessments = TuitionRoomAssessment.objects.filter(school=school)\
        .annotate(student_count=Count('assigned_students')).order_by('-date')

    # Attendance
    att_all     = TuitionAttendanceRecord.objects.filter(student__school=school)
    att_total   = att_all.count()
    att_present = att_all.filter(status='Present').count()
    overall_rate = round(att_present / att_total * 100, 1) if att_total else 0

    low_att = [s for s in TuitionRoomStudent.objects.filter(school=school).annotate(
        tot=Count('tuition_attendance'),
        pres=Count('tuition_attendance', filter=Q(tuition_attendance__status='Present')),
    ) if s.tot > 0 and s.pres / s.tot * 100 < 80]

    # Teacher impact — two grouped SQL queries, never one per teacher.
    tutors = list(TuitionRoomTeacher.objects.filter(school=school)
                  .prefetch_related("subjects"))
    students_by_teacher = {
        r["teacher"]: r["n"] for r in
        TuitionRoomStudent.objects.filter(
            school=school, teacher__in=tutors)
        .values("teacher").annotate(n=Count("pk"))}
    avg_by_teacher = {
        r["student__teacher"]: r["a"] for r in
        TuitionStudentResult.objects.filter(
            student__school=school, student__teacher__in=tutors)
        .values("student__teacher").annotate(a=Avg("score"))}
    teacher_impact = []
    for t in tutors:
        teacher_impact.append({
            "teacher": t, "subjects": t.subjects_list(),
            "students": students_by_teacher.get(t.pk, 0),
            "avg_score": float(round(avg_by_teacher.get(t.pk) or 0, 1)),
        })

    subscriptions = SchoolSubscription.objects.filter(school=school).order_by('-start_date')

    # Chart data (JSON for Chart.js)
    gender_labels = [r['student__gender'] or 'Unknown' for r in revenue_gender]
    gender_data   = [float(r['total']) for r in revenue_gender]
    month_labels  = [r['month'].strftime('%b %Y') if r['month'] else '' for r in monthly_revenue]
    month_data    = [float(r['total']) for r in monthly_revenue]

    return render(request, 'results/tuition/analytics.html', {
        'section':          'analytics',
        'total_revenue':    total_revenue,
        'revenue_gender':   revenue_gender,
        'recent_payments':  TuitionRoomPayment.objects.filter(school=school)
                             .select_related('student', 'session__subject').order_by('-date_paid')[:20],
        'sessions':         sessions.order_by('-date'),
        'assessments':      assessments,
        'overall_rate':     overall_rate,
        'low_att_students': low_att,
        'teacher_impact':   teacher_impact,
        'subscriptions':    subscriptions,
        'gender_labels':    json.dumps(gender_labels),
        'gender_data':      json.dumps(gender_data),
        'month_labels':     json.dumps(month_labels),
        'month_data':       json.dumps(month_data),
        'school':           school,
    })
# ─── live classes ────────────────────────────────────────────────────────────
# Live (synchronous) tuition classes with a La Suite Meet video room: tutors
# and students meet in real time with audio, video, screen sharing and chat.

def _live_room_name(title):
    import secrets
    base = "".join(c if c.isalnum() else "-" for c in title.lower()).strip("-")[:40]
    base = base or "tuition"
    return f"tuition-{base}-{secrets.token_hex(3)}"


@login_required
def tuition_live(request):
    school = _school(request.user)
    today = timezone.now().date()

    qs = TuitionLiveClass.objects.filter(school=school).select_related(
        "subject", "teacher").annotate(n_students=Count("students"))
    live = [c for c in qs if c.is_live]
    upcoming = [c for c in qs if c.status == "scheduled" and not c.is_live
                and c.date >= today]
    past = [c for c in qs if c.status == "ended"]
    cancelled = [c for c in qs if c.status == "cancelled"]

    context = {
        'section':          'live',
        'school':           school,
        'live':             live,
        'upcoming':         upcoming,
        'past':             past,
        'cancelled':        cancelled,
        'total_classes':    qs.count(),
        'live_count':       len(live),
        'upcoming_count':   len(upcoming),
        'past_count':       len(past),
        'total_students':   TuitionRoomStudent.objects.filter(school=school).count(),
        'subjects':         TuitionRoomSubject.objects.filter(school=school),
        'teachers':         TuitionRoomTeacher.objects.filter(school=school),
        'students':         TuitionRoomStudent.objects.filter(school=school),
    }
    return render(request, "results/tuition/live.html", context)


@login_required
def tuition_live_create(request):
    school = _school(request.user)
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        date = request.POST.get("date") or ""
        start_time = request.POST.get("time") or "09:00"
        duration = int(request.POST.get("duration") or 60)
        if not title or not date:
            messages.error(request, "Title and date are required.")
            return redirect("tuition_live_create")
        subject = _get_school_obj(TuitionRoomSubject, request.POST.get("subject"), school)
        teacher = _get_school_obj(TuitionRoomTeacher, request.POST.get("teacher"), school)
        try:
            timezone.datetime.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M")
        except ValueError:
            messages.error(request, "Invalid class time.")
            return redirect("tuition_live_create")

        cls = TuitionLiveClass.objects.create(
            school=school,
            subject=subject,
            teacher=teacher,
            title=title,
            description=(request.POST.get("description") or "").strip(),
            date=date,
            start_time=start_time,
            duration_minutes=max(duration, 15),
            room_name=_live_room_name(title),
        )
        student_ids = request.POST.getlist("students")
        if student_ids:
            cls.students.add(*TuitionRoomStudent.objects.filter(
                school=school, id__in=student_ids))
        messages.success(request, f"Live class “{title}” scheduled.")
        return redirect("tuition_live")

    context = {
        'section':   'live',
        'school':    school,
        'subjects':  TuitionRoomSubject.objects.filter(school=school),
        'teachers':  TuitionRoomTeacher.objects.filter(school=school),
        'students':  TuitionRoomStudent.objects.filter(school=school).order_by("name"),
        'today':     timezone.now().strftime("%Y-%m-%d"),
        'next_time': (timezone.now() + timezone.timedelta(hours=1)).strftime("%H:%M"),
    }
    return render(request, "results/tuition/live_form.html", context)


@login_required
def tuition_live_detail(request, pk):
    school = _school(request.user)
    cls = get_object_or_404(TuitionLiveClass, pk=pk, school=school)
    context = {
        'section': 'live',
        'school':  school,
        'cls':     cls,
        'students': cls.students.all().order_by("name"),
    }
    return render(request, "results/tuition/live_detail.html", context)


@login_required
def tuition_live_room(request, pk):
    school = _school(request.user)
    cls = get_object_or_404(TuitionLiveClass, pk=pk, school=school)
    if cls.status == "scheduled":
        cls.status = "live"
        cls.save(update_fields=["status"])
    display_name = (request.user.get_full_name() or request.user.username)
    from results.utils.meet import build_meet_url
    # Stable identity first: a tutor whose login account is linked to this
    # class (TuitionRoomTeacher.user) is the moderator regardless of display
    # name. Legacy rows without the link fall back to the name comparison.
    from .tuition_auth import linked_tutor
    linked = linked_tutor(request.user, school)
    is_tutor = bool(
        (cls.teacher_id and linked is not None and linked.pk == cls.teacher_id)
        or (cls.teacher and cls.teacher.name == display_name)
    )
    meet_url = build_meet_url(cls.room_name, display_name, moderator=is_tutor)
    context = {
        'cls':         cls,
        'meet_url':    meet_url,
        'display_name': display_name,
    }
    return render(request, "results/tuition/live_room.html", context)


@login_required
def tuition_live_end(request, pk):
    school = _school(request.user)
    cls = get_object_or_404(TuitionLiveClass, pk=pk, school=school)
    cls.status = "ended"
    cls.save(update_fields=["status"])
    messages.success(request, "Live class ended.")
    return redirect("tuition_live_detail", pk=pk)


@login_required
def tuition_live_cancel(request, pk):
    school = _school(request.user)
    cls = get_object_or_404(TuitionLiveClass, pk=pk, school=school)
    cls.status = "cancelled"
    cls.save(update_fields=["status"])
    messages.success(request, "Live class cancelled.")
    return redirect("tuition_live")
