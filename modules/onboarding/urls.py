from django.urls import path

from . import documents_views, portal_views, views

app_name = "onboarding"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),

    # Applications
    path("applications/new/", views.application_new, name="application_new"),
    path("applications/<int:pk>/", views.application_detail, name="application_detail"),
    path("applications/<int:pk>/edit/", views.application_edit, name="application_edit"),
    path("applications/<int:pk>/transition/", views.case_transition, name="case_transition"),
    path("applications/<int:pk>/approve/", views.case_approve, name="case_approve"),
    path("applications/<int:pk>/activate/", views.case_activate, name="case_activate"),
    path("applications/<int:pk>/invitation/", views.send_invitation, name="send_invitation"),
    path("applications/<int:pk>/generate/", documents_views.generate_documents, name="generate_documents"),
    path("applications/<int:pk>/pack/", documents_views.case_pack_pdf, name="pack_pdf"),

    # Documents
    path("applications/<int:pk>/documents/<int:doc_pk>/", documents_views.document_view, name="document_view"),
    path("applications/<int:pk>/documents/<int:doc_pk>/pdf/", documents_views.document_pdf, name="document_pdf"),
    path("applications/<int:pk>/documents/send/", documents_views.document_send, name="document_send"),
    path("applications/<int:pk>/documents/<int:doc_pk>/body/", documents_views.save_document_body, name="document_body"),
    path("applications/<int:pk>/documents/<int:doc_pk>/decide/", documents_views.document_decide, name="document_decide"),
    path("applications/<int:pk>/documents/<int:doc_pk>/regenerate/", documents_views.regenerate_document, name="document_regenerate"),
    path("applications/<int:pk>/documents/<int:doc_pk>/signed/", documents_views.document_upload_signed, name="document_upload_signed"),
    path("applications/<int:pk>/documents/<int:doc_pk>/signed/download/", documents_views.signed_file_download, name="signed_file_download"),

    # Case workspace
    path("applications/<int:pk>/dpa/save/", views.activity_save, name="activity_save"),
    path("applications/<int:pk>/dpa/delete/", views.activity_delete, name="activity_delete"),
    path("tasks/<int:pk>/", views.task_update, name="task_update"),
    path("applications/<int:pk>/renewals/", views.renewal_create, name="renewal_create"),
    path("applications/<int:pk>/renewals/<int:renewal_id>/decide/", views.renewal_decide, name="renewal_decide"),
    path("applications/<int:pk>/changes/", views.change_request_create, name="change_request_create"),
    path("applications/<int:pk>/changes/<int:change_id>/decide/", views.change_request_decide, name="change_request_decide"),
    path("applications/<int:pk>/data-return/", views.data_return_save, name="data_return_save"),
    path("applications/<int:pk>/data-return/certify/", views.data_return_certify, name="data_return_certify"),

    # Templates
    path("templates/new/", documents_views.template_new, name="template_new"),
    path("templates/<int:pk>/edit/", documents_views.template_edit, name="template_edit"),
    path("templates/<int:pk>/preview/", documents_views.template_preview, name="template_preview"),
    path("templates/<int:pk>/publish/", documents_views.template_publish, name="template_publish"),
    path("templates/<int:pk>/duplicate/", documents_views.template_duplicate, name="template_duplicate"),
    path("templates/<int:pk>/archive/", documents_views.template_archive, name="template_archive"),
    path("templates/publish-seeded/", documents_views.template_publish_all_seeded, name="template_publish_all"),

    # Subprocessors
    path("subprocessors/new/", portal_views.subprocessor_new, name="subprocessor_new"),
    path("subprocessors/<int:pk>/edit/", portal_views.subprocessor_edit, name="subprocessor_edit"),
    path("subprocessors/<int:pk>/status/", portal_views.subprocessor_status, name="subprocessor_status"),

    # Settings / team / email templates
    path("settings/save/", portal_views.settings_save, name="settings_save"),
    path("settings/email/<slug:key>/", portal_views.email_template_edit, name="email_template_edit"),
    path("settings/team/", portal_views.team_member_save, name="team_member_save"),
    path("settings/team/<int:pk>/remove/", portal_views.team_member_remove, name="team_member_remove"),

    # Client portal (expiring token, no school account required)
    path("client/<str:token>/", portal_views.client_portal, name="client_portal"),
    path("client/<str:token>/pack/", portal_views.client_pack_pdf, name="client_pack_pdf"),
    path("client/<str:token>/documents/<int:doc_id>/", portal_views.client_document_pdf, name="client_document_pdf"),
    path("client/<str:token>/documents/<int:doc_id>/upload/", portal_views.client_upload, name="client_upload"),
    path("client/<str:token>/documents/<int:doc_id>/accept/", portal_views.client_accept, name="client_accept"),
]
