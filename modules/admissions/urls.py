from django.urls import path

from . import views

app_name = "module_admissions"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("sync-register/", views.sync_register, name="sync_register"),

    # Application workspace
    path("applications/new/", views.application_new, name="application_new"),
    path("applications/<int:pk>/", views.application_detail, name="application_detail"),
    path("applications/<int:pk>/offer-letter/", views.offer_letter, name="offer_letter"),
    path("applications/<int:pk>/documents/<int:doc_id>/download/",
         views.document_download, name="document_download"),

    # The 18 sections of the Admissions Centre
    path("enquiries/", views.queue, {"stage": "enquiries"}, name="enquiries"),
    path("applications/", views.queue, {"stage": "applications"}, name="applications"),
    path("review/", views.queue, {"stage": "review"}, name="review"),
    path("documents/", views.queue, {"stage": "documents"}, name="documents"),
    path("assessments/", views.queue, {"stage": "assessments"}, name="assessments"),
    path("decisions/", views.queue, {"stage": "decisions"}, name="decisions"),
    path("offers/", views.queue, {"stage": "offers"}, name="offers"),
    path("registration/", views.queue, {"stage": "registration"}, name="registration"),
    path("payments/", views.queue, {"stage": "payments"}, name="payments"),
    path("enrolment/", views.queue, {"stage": "enrolment"}, name="enrolment"),
    path("onboarding/", views.queue, {"stage": "onboarding"}, name="onboarding"),
    path("re-enrolment/", views.queue, {"stage": "reenrolment"}, name="reenrolment"),
    path("transfers/", views.queue, {"stage": "transfers"}, name="transfers"),
    path("graduates/", views.queue, {"stage": "graduates"}, name="graduates"),
    path("reports/", views.reports, name="reports"),
    path("settings/", views.settings_view, name="settings"),

    # Google Forms integration
    path("responses/", views.form_responses, name="form_responses"),
    path("connections/", views.connections, name="connections"),
    path("form-links/", views.form_links, name="form_links"),
    path("connections/new/", views.connection_new, name="connection_new"),
    path("connections/<int:pk>/", views.connection_detail, name="connection_detail"),
    path("connections/<int:pk>/script/", views.connection_script, name="connection_script"),

    # Server-side integration endpoint (no session; HMAC authenticated)
    path("integrations/google-forms/<int:pk>/", views.google_forms_endpoint,
         name="google_forms_endpoint"),
]
