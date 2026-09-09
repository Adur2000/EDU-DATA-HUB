from django.urls import path

from . import views

app_name = "module_curriculum"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("teacher-dashboard/", views.teacher_dashboard, name="teacher_dashboard"),
    path("school-dashboard/", views.school_dashboard, name="school_dashboard"),
    path("control-tower/", views.control_dashboard, name="control_dashboard"),
    path("documents/upload/", views.upload_document, name="upload_document"),
    path("calendars/create/", views.create_calendar, name="create_calendar"),
    path("schemes/create/", views.create_scheme, name="create_scheme"),
    path("schemes/<int:pk>/", views.scheme_detail, name="scheme_detail"),
    path("schemes/<int:pk>/status/", views.update_scheme_status, name="update_scheme_status"),
    path("schemes/<int:pk>/docx/", views.export_scheme_docx, name="export_scheme_docx"),
    path("schemes/<int:pk>/pdf/", views.export_scheme_pdf, name="export_scheme_pdf"),
    path("lessons/create/", views.create_lesson, name="create_lesson"),
    path("lessons/<int:pk>/", views.lesson_detail, name="lesson_detail"),
    path("lessons/<int:pk>/status/", views.update_lesson_status, name="update_lesson_status"),
]
