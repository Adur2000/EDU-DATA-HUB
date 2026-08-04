from django.urls import path
from . import views

app_name = "module_health"

urlpatterns = [
    # Main tabbed dashboard
    path("", views.dashboard, name="dashboard"),

    # ── Health Passports ──────────────────────────────────────────────────
    path("passport/create/<int:student_pk>/", views.passport_create, name="passport_create"),
    path("passport/<int:pk>/", views.passport_detail, name="passport_detail"),
    path("passport/<int:pk>/edit/", views.passport_edit, name="passport_edit"),

    # Allergy CRUD (within passport)
    path("passport/<int:passport_pk>/allergy/add/", views.allergy_add, name="allergy_add"),
    path("allergy/<int:pk>/delete/", views.allergy_delete, name="allergy_delete"),

    # Chronic conditions
    path("passport/<int:passport_pk>/condition/add/", views.condition_add, name="condition_add"),
    path("condition/<int:pk>/delete/", views.condition_delete, name="condition_delete"),

    # Immunizations
    path("passport/<int:passport_pk>/immunization/add/", views.immunization_add, name="immunization_add"),
    path("immunization/<int:pk>/delete/", views.immunization_delete, name="immunization_delete"),

    # Growth metrics
    path("passport/<int:passport_pk>/growth/add/", views.growth_add, name="growth_add"),
    path("growth/<int:pk>/delete/", views.growth_delete, name="growth_delete"),

    # ── Clinic Visits ─────────────────────────────────────────────────────
    path("clinic/visit/add/", views.visit_add, name="visit_add"),
    path("clinic/visit/<int:pk>/", views.visit_detail, name="visit_detail"),
    path("clinic/visit/<int:pk>/edit/", views.visit_edit, name="visit_edit"),
    path("clinic/visit/<int:pk>/delete/", views.visit_delete, name="visit_delete"),
    path("clinic/visit/<int:visit_pk>/prescription/add/", views.prescription_add, name="prescription_add"),

    # ── Medication Inventory ──────────────────────────────────────────────
    path("medication/add/", views.medication_add, name="medication_add"),
    path("medication/<int:pk>/edit/", views.medication_edit, name="medication_edit"),
    path("medication/<int:pk>/delete/", views.medication_delete, name="medication_delete"),
    path("medication/<int:pk>/restock/", views.medication_restock, name="medication_restock"),

    # ── Consent Forms ─────────────────────────────────────────────────────
    path("consent/add/", views.consent_add, name="consent_add"),
    path("consent/<int:pk>/delete/", views.consent_delete, name="consent_delete"),

    # ── Mental Health ─────────────────────────────────────────────────────
    path("wellness/checkin/add/", views.wellness_add, name="wellness_add"),
    path("wellness/checkin/<int:pk>/delete/", views.wellness_delete, name="wellness_delete"),
    path("wellness/checkin/<int:pk>/review/", views.wellness_review, name="wellness_review"),

    path("counselor/appointment/add/", views.appointment_add, name="appointment_add"),
    path("counselor/appointment/<int:pk>/complete/", views.appointment_complete, name="appointment_complete"),
    path("counselor/appointment/<int:pk>/delete/", views.appointment_delete, name="appointment_delete"),

    path("anonymous/report/add/", views.anonymous_report_add, name="anonymous_report_add"),
    path("anonymous/report/<int:pk>/review/", views.anonymous_report_review, name="anonymous_report_review"),

    # ── PDF Export ────────────────────────────────────────────────────────
    path("passport/<int:pk>/pdf/", views.passport_pdf, name="passport_pdf"),
]
