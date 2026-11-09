"""Tuition Management routes — the permission map for the whole product.

Every route below is wrapped at the URL layer (so a new route cannot be
added without an explicit decision) using ``tuition_guard(section)`` from
:mod:`results.tuition_auth`:

    section ""        → entitlement + can_manage_tuition only (overview pages)
    section "subjects"  → + TuitionTeacherAccess.can_subjects
    section "teachers"  → + can_teachers
    section "sessions"  → + can_sessions   (also used by Live Classes)
    section "students"  → + can_students
    section "assessment"→ + can_assessment
    section "timetable" → + can_timetable
    section "attendance"→ + can_attendance
    section "finance"   → + can_finance    (payments, exports)
    section "admin"     → + can_admin      (Admin Room, portals admin, import)
    section "analytics" → + can_analytics

SSO routes stay unguarded: they only mint/validate the signed hop — the
dashboard they land on enforces entitlement + permission. Portal routes use
``tuition_portal_guard`` (role + entitlement, no can_manage_tuition).
"""

from functools import wraps

from django.urls import path

from . import tuition_cert_views as cv
from . import tuition_library as tl
from . import tuition_views as tv
from . import tuition_phase1_views as p1
from . import tuition_portals as tp
from . import tuition_settings as ts
from .tuition_auth import tuition_access_denied, tuition_guard, tuition_portal_guard

g = tuition_guard  # local shorthand for the section map below
_learn = tuition_portal_guard(["student"])  # Student Learning Portal pages


def _tutor(section):
    """``tuition_guard(section)`` for the Tutor Portal, with the caller's own
    tutor identity proved *first*.

    A student, parent or unlinked manager who edits a ``/tuition/my/...`` URL
    gets a 404 rather than a redirect that names where they were turned back
    from. Every other rule — login, entitlement, section flags, POST and
    export denial — still runs inside ``tuition_guard`` untouched.
    """
    guarded = g(section)

    def decorator(view_func):
        inner = guarded(view_func)

        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if getattr(request.user, "is_authenticated", False):
                tp._tutor_identity(request)  # Http404 unless a linked tutor
            return inner(request, *args, **kwargs)

        return wrapper

    return decorator

urlpatterns = [
    # ── access state (why tuition is unavailable) ──────────────────────────
    path('access/', tuition_access_denied, name='tuition_access_denied'),

    # dashboard
    path('', g("")(tv.tuition_dashboard), name='tuition_dashboard'),

    # subjects
    path('subjects/', g("subjects")(tv.tuition_subjects), name='tuition_subjects'),
    path('subjects/<int:pk>/delete/', g("subjects")(tv.tuition_delete_subject), name='tuition_delete_subject'),

    # teachers
    path('teachers/', g("teachers")(tv.tuition_teachers), name='tuition_teachers'),
    path('teachers/<int:pk>/delete/', g("teachers")(tv.tuition_delete_teacher), name='tuition_delete_teacher'),
    path('teachers/<int:pk>/edit/', g("teachers")(tv.tuition_teacher_edit), name='tuition_teacher_edit'),
    path('teachers/by-subject/', g("teachers")(tv.tuition_teachers_by_subject), name='tuition_teachers_by_subject'),
    path('id-cards/', g("teachers")(tv.tuition_id_cards), name='tuition_id_cards'),

    # sessions
    path('sessions/', g("sessions")(tv.tuition_sessions), name='tuition_sessions'),
    path('sessions/<int:pk>/delete/', g("sessions")(tv.tuition_delete_session), name='tuition_delete_session'),
    path('sessions/export/excel/', g("sessions")(tv.tuition_sessions_excel), name='tuition_sessions_excel'),

    # students
    path('students/', g("students")(tv.tuition_students), name='tuition_students'),
    path('students/<int:pk>/edit/', g("students")(tv.tuition_student_edit), name='tuition_student_edit'),
    path('students/export/excel/', g("students")(tv.tuition_students_excel), name='tuition_students_excel'),

    # assessment
    path('assessment/', g("assessment")(tv.tuition_assessment), name='tuition_assessment'),
    path('assessment/<int:pk>/', g("assessment")(tv.tuition_assessment_detail), name='tuition_assessment_detail'),
    path('assessment/question/<int:pk>/delete/', g("assessment")(tv.tuition_delete_question), name='tuition_delete_question'),
    path('assessment/export/excel/', g("assessment")(tv.tuition_assessment_excel), name='tuition_assessment_excel'),

    # timetable
    path('timetable/', g("timetable")(tv.tuition_timetable), name='tuition_timetable'),

    # attendance
    path('attendance/', g("attendance")(tv.tuition_attendance), name='tuition_attendance'),
    path('attendance/session/<int:session_pk>/students/', g("attendance")(tv.tuition_session_students_json), name='tuition_session_students_json'),
    path('attendance/mark/', g("attendance")(tv.tuition_mark_attendance), name='tuition_mark_attendance'),
    path('attendance/export/excel/', g("attendance")(tv.tuition_attendance_excel), name='tuition_attendance_excel'),

    # finance
    path('finance/', g("finance")(tv.tuition_finance), name='tuition_finance'),
    path('finance/export/excel/', g("finance")(tv.tuition_finance_excel), name='tuition_finance_excel'),

    # admin room
    path('admin-room/', g("admin")(tv.tuition_admin_room), name='tuition_admin_room'),

    # settings — subscription billing (pays the Control Tower) + the centre's
    # own client payment methods. can_admin only: tutors never see money here.
    path('settings/', g("admin")(ts.tuition_settings), name='tuition_settings'),

    # analytics
    path('analytics/', g("analytics")(tv.tuition_analytics), name='tuition_analytics'),

    # ── Library (shared with the school for full-school tenants, the
    #    tenant's own library for standalone centres — see tuition_library.py)
    path('library/', g("")(tl.tuition_library), name='tuition_library'),
    path('library/kiosk/', g("")(tl.tuition_library_kiosk), name='tuition_library_kiosk'),

    # ── live classes (La Suite Meet video rooms) ─────────────────────────
    path('live/', g("live")(tv.tuition_live), name='tuition_live'),
    path('live/new/', g("live")(tv.tuition_live_create), name='tuition_live_create'),
    path('live/<int:pk>/', g("live")(tv.tuition_live_detail), name='tuition_live_detail'),
    path('live/<int:pk>/room/', g("live")(tv.tuition_live_room), name='tuition_live_room'),
    path('live/<int:pk>/end/', g("live")(tv.tuition_live_end), name='tuition_live_end'),
    path('live/<int:pk>/cancel/', g("live")(tv.tuition_live_cancel), name='tuition_live_cancel'),

    # ── Phase 1: SSO (unsigned entry just redirects; the dashboard enforces) ─
    path('sso/', p1.tuition_sso_entry, name='tuition_sso_entry'),
    path('sso/launch/', p1.tuition_sso_launch, name='tuition_sso_launch'),

    # ── Phase 1: Import (Type A only) ────────────────────────────────────
    path('import/', g("admin")(p1.tuition_import), name='tuition_import'),

    # ── Phase 1: Unified notification log ────────────────────────────────
    path('notifications/', g("")(p1.tuition_notifications_log), name='tuition_notifications_log'),

    # ── Phase 1: Parent portal (admin accounts + parent view) ────────────
    path('parents/', g("admin")(p1.tuition_parent_admin), name='tuition_parent_admin'),
    path('parents/link/', g("admin")(p1.tuition_parent_link), name='tuition_parent_link'),
    path('parents/unlink/<int:pk>/', g("admin")(p1.tuition_parent_unlink), name='tuition_parent_unlink'),
    path('portal/parent/', tuition_portal_guard(["parent"])(p1.tuition_parent_portal), name='tuition_parent_portal'),

    # ── Phase 1: Student portal (admin accounts + student view) ──────────
    path('students-portal/', g("admin")(p1.tuition_student_admin), name='tuition_student_admin'),
    path('students-portal/provision/', g("admin")(p1.tuition_student_provision), name='tuition_student_provision'),
    path('portal/student/', tuition_portal_guard(["student"])(p1.tuition_student_portal), name='tuition_student_portal'),

    # ── Tutor Portal: dedicated workspace routes ─────────────────────────
    # Same section flags as every other management route — a new route cannot
    # quietly open a section the Admin Room has not granted this tutor.
    path('my/subjects/',          _tutor("subjects")(tp.tutor_subjects),       name='tuition_tutor_subjects'),
    path('my/subjects/<int:pk>/', _tutor("subjects")(tp.tutor_subject_detail), name='tuition_tutor_subject_detail'),
    path('my/students/',          _tutor("students")(tp.tutor_students),       name='tuition_tutor_students'),
    path('my/timetable/',         _tutor("timetable")(tp.tutor_timetable),     name='tuition_tutor_timetable'),
    # Self-service: a tutor may always see their own pay (never the ledger).
    path('my/earnings/',          _tutor("")(tp.tutor_earnings),               name='tuition_tutor_earnings'),
    path('my/notifications/',     _tutor("")(tp.tutor_notifications),          name='tuition_tutor_notifications'),

    # ── Student Learning Portal: dedicated routes ────────────────────────
    path('learn/subjects/',                 _learn(tp.student_subjects),         name='tuition_student_subjects'),
    path('learn/subjects/<int:pk>/',        _learn(tp.student_subject_detail),   name='tuition_student_subject_detail'),
    path('learn/timetable/',                _learn(tp.student_timetable),        name='tuition_student_timetable'),
    path('learn/sessions/',                 _learn(tp.student_sessions),         name='tuition_student_sessions'),
    path('learn/assessments/',              _learn(tp.student_assessments),      name='tuition_student_assessments'),
    path('learn/assessments/<int:pk>/',     _learn(tp.student_assessment_detail), name='tuition_student_assessment_detail'),
    # Sitting a paper: start fixes the server-side deadline, answer unlocks
    # the next question, submit marks it. All three re-prove ownership.
    path('learn/assessments/<int:pk>/start/',  _learn(tp.student_assessment_start),  name='tuition_student_assessment_start'),
    path('learn/assessments/<int:pk>/answer/', _learn(tp.student_assessment_answer), name='tuition_student_assessment_answer'),
    path('learn/assessments/<int:pk>/submit/', _learn(tp.student_assessment_submit), name='tuition_student_assessment_submit'),
    path('learn/library/',                  _learn(tp.student_library),          name='tuition_student_library'),
    path('learn/results/',                  _learn(tp.student_results),          name='tuition_student_results'),
    path('learn/attendance/',               _learn(tp.student_attendance),       name='tuition_student_attendance'),
    path('learn/live/',                     _learn(tp.student_live),             name='tuition_student_live'),
    path('learn/live/<int:pk>/join/',       _learn(tp.student_live_join),        name='tuition_student_live_join'),    path('learn/notifications/',            _learn(tp.student_notifications),         name='tuition_student_notifications'),

    # ── Certificates (tenant-branded, verifiable, revocable) ─────────────────
    # Management is can_admin: tutors never issue certificates implicitly.
    path('certificates/',                    g("admin")(cv.certificate_dashboard),        name='tuition_certificate_dashboard'),
    path('certificates/new/',                g("admin")(cv.certificate_create),           name='tuition_certificate_create'),
    path('certificates/register/',           g("admin")(cv.certificate_register),         name='tuition_certificate_register'),
    path('certificates/register/export/',    g("admin")(cv.certificate_export),           name='tuition_certificate_export'),
    path('certificates/settings/',           g("admin")(cv.certificate_settings),         name='tuition_certificate_settings'),
    path('certificates/verify/',             g("admin")(cv.certificate_verify_lookup),    name='tuition_certificate_verify_lookup'),
    path('certificates/<int:pk>/',           g("admin")(cv.certificate_detail),           name='tuition_certificate_detail'),
    path('certificates/<int:pk>/pdf/',       g("admin")(cv.certificate_pdf),              name='tuition_certificate_pdf'),
    path('certificates/<int:pk>/revoke/',    g("admin")(cv.certificate_revoke),           name='tuition_certificate_revoke'),
    # Public verification: reached from the QR code, no login, minimum data.
    path('certificate/verify/<str:ref>/',    cv.certificate_verify,                       name='tuition_certificate_verify'),
    # Portals — the owner is proved by the link table inside each view.
    path('learn/certificates/',              _learn(cv.student_certificates),             name='tuition_student_certificates'),
    path('learn/certificates/<int:pk>/pdf/', _learn(cv.student_certificate_pdf),          name='tuition_student_certificate_pdf'),
    path('my/certificates/',                 _tutor("students")(cv.tutor_certificates),   name='tuition_tutor_certificates'),
]