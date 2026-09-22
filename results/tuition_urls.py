from django.urls import path
from . import tuition_views as tv

urlpatterns = [
    # dashboard
    path('', tv.tuition_dashboard, name='tuition_dashboard'),

    # subjects
    path('subjects/', tv.tuition_subjects, name='tuition_subjects'),
    path('subjects/<int:pk>/delete/', tv.tuition_delete_subject, name='tuition_delete_subject'),

    # teachers
    path('teachers/', tv.tuition_teachers, name='tuition_teachers'),
    path('teachers/<int:pk>/delete/', tv.tuition_delete_teacher, name='tuition_delete_teacher'),
    path('teachers/by-subject/', tv.tuition_teachers_by_subject, name='tuition_teachers_by_subject'),

    # sessions
    path('sessions/', tv.tuition_sessions, name='tuition_sessions'),
    path('sessions/<int:pk>/delete/', tv.tuition_delete_session, name='tuition_delete_session'),
    path('sessions/export/excel/', tv.tuition_sessions_excel, name='tuition_sessions_excel'),

    # students
    path('students/', tv.tuition_students, name='tuition_students'),
    path('students/export/excel/', tv.tuition_students_excel, name='tuition_students_excel'),

    # assessment
    path('assessment/', tv.tuition_assessment, name='tuition_assessment'),
    path('assessment/<int:pk>/', tv.tuition_assessment_detail, name='tuition_assessment_detail'),
    path('assessment/question/<int:pk>/delete/', tv.tuition_delete_question, name='tuition_delete_question'),
    path('assessment/export/excel/', tv.tuition_assessment_excel, name='tuition_assessment_excel'),

    # timetable
    path('timetable/', tv.tuition_timetable, name='tuition_timetable'),

    # attendance
    path('attendance/', tv.tuition_attendance, name='tuition_attendance'),
    path('attendance/session/<int:session_pk>/students/', tv.tuition_session_students_json, name='tuition_session_students_json'),
    path('attendance/mark/', tv.tuition_mark_attendance, name='tuition_mark_attendance'),
    path('attendance/export/excel/', tv.tuition_attendance_excel, name='tuition_attendance_excel'),

    # finance
    path('finance/', tv.tuition_finance, name='tuition_finance'),
    path('finance/export/excel/', tv.tuition_finance_excel, name='tuition_finance_excel'),

    # admin room
    path('admin-room/', tv.tuition_admin_room, name='tuition_admin_room'),

    # analytics
    path('analytics/', tv.tuition_analytics, name='tuition_analytics'),

    # ── live classes (La Suite Meet video rooms) ─────────────────────────────
    path('live/', tv.tuition_live, name='tuition_live'),
    path('live/new/', tv.tuition_live_create, name='tuition_live_create'),
    path('live/<int:pk>/', tv.tuition_live_detail, name='tuition_live_detail'),
    path('live/<int:pk>/room/', tv.tuition_live_room, name='tuition_live_room'),
    path('live/<int:pk>/end/', tv.tuition_live_end, name='tuition_live_end'),
    path('live/<int:pk>/cancel/', tv.tuition_live_cancel, name='tuition_live_cancel'),
]
