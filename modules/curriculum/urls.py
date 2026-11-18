from django.urls import path

from . import views

app_name = "module_curriculum"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("teacher-dashboard/", views.teacher_dashboard, name="teacher_dashboard"),
    path("school-dashboard/", views.school_dashboard, name="school_dashboard"),
    path("control-tower/", views.control_dashboard, name="control_dashboard"),
    path("documents/upload/", views.upload_document, name="upload_document"),
    path("documents/<int:pk>/action/", views.document_action, name="document_action"),
    path("calendars/create/", views.create_calendar, name="create_calendar"),
    path("schemes/create/", views.create_scheme, name="create_scheme"),
    path("schemes/library/", views.scheme_library, name="scheme_library"),
    path("schemes/<int:pk>/", views.scheme_detail, name="scheme_detail"),
    path("schemes/<int:pk>/status/", views.update_scheme_status, name="update_scheme_status"),
    path("schemes/<int:pk>/publish/", views.publish_scheme, name="publish_scheme"),
    path("schemes/<int:pk>/adopt/", views.adopt_scheme, name="adopt_scheme"),
    path(
        "schemes/<int:pk>/regenerate/", views.regenerate_scheme,
        name="regenerate_scheme",
    ),
    path(
        "schemes/<int:pk>/regenerate/week/<int:week_number>/",
        views.regenerate_week, name="regenerate_week",
    ),
    path(
        "schemes/<int:pk>/week-counts/", views.update_week_lesson_counts,
        name="update_week_lesson_counts",
    ),
    path(
        "schemes/<int:pk>/entries/add/", views.add_scheme_entry,
        name="add_scheme_entry",
    ),
    path(
        "entries/<int:entry_pk>/edit/", views.edit_scheme_entry,
        name="edit_scheme_entry",
    ),
    path(
        "entries/<int:entry_pk>/delete/", views.delete_scheme_entry,
        name="delete_scheme_entry",
    ),
    path(
        "entries/<int:entry_pk>/reorder/", views.reorder_scheme_entry,
        name="reorder_scheme_entry",
    ),
    path("schemes/<int:pk>/docx/", views.export_scheme_docx, name="export_scheme_docx"),
    path("schemes/<int:pk>/pdf/", views.export_scheme_pdf, name="export_scheme_pdf"),
    path("lessons/create/", views.create_lesson, name="create_lesson"),
    path("lessons/<int:pk>/", views.lesson_detail, name="lesson_detail"),
    path("lessons/<int:pk>/status/", views.update_lesson_status, name="update_lesson_status"),
    path("lessons/<int:pk>/docx/", views.export_lesson_docx, name="export_lesson_docx"),
    path("lessons/<int:pk>/pdf/", views.export_lesson_pdf, name="export_lesson_pdf"),
    path("lessons/<int:lesson_pk>/taught/", views.mark_taught, name="mark_taught"),
    path("teacher-today/", views.teacher_today, name="teacher_today"),
    path("control-centre/", views.control_centre, name="control_centre"),
    path("control-centre/<str:tab>/", views.control_centre, name="control_centre_tab"),
    path("review/<int:document_id>/", views.section_review, name="section_review"),
    path("review/section/<int:section_id>/", views.section_review_action, name="section_review_action"),
    path("review/<int:document_id>/bulk/", views.bulk_review_action, name="bulk_review_action"),
    path("resources/upload/", views.upload_resource, name="upload_resource"),
    path("resources/<int:pk>/action/", views.resource_action, name="resource_action"),
    path("reindex/", views.reindex_content, name="reindex_content"),
    path("versions/<int:pk>/action/", views.version_action, name="version_action"),
    path("calendars/<int:pk>/action/", views.calendar_action, name="calendar_action"),
    path("calendars/manual/", views.manual_calendar, name="manual_calendar"),
    path(
        "calendars/manual/<int:draft_pk>/pdf/", views.manual_calendar_pdf,
        name="manual_calendar_pdf",
    ),
    path(
        "calendars/manual/<int:draft_pk>/docx/", views.manual_calendar_docx,
        name="manual_calendar_docx",
    ),
    path("adopt/", views.adopt_content, name="adopt_content"),
    path("planner/", views.weekly_planner, name="weekly_planner"),
    path("search/", views.curriculum_search, name="search"),
    path("entries/<int:entry_pk>/regenerate/", views.regenerate_entry, name="regenerate_entry"),
    path(
        "entries/<int:entry_pk>/reflection/", views.update_entry_reflection,
        name="update_entry_reflection",
    ),
]
