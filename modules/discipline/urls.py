from django.urls import path

from . import views

app_name = "module_discipline"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("record/", views.record_behavior, name="record_behavior"),
    path("quick-record/", views.quick_record, name="quick_record"),
    path("log/", views.log, name="log"),
    path("records/<int:record_id>/", views.record_detail, name="record_detail"),
    path("records/<int:record_id>/approve/", views.approve_record, name="approve_record"),
    path("records/<int:record_id>/reject/", views.reject_record, name="reject_record"),

    path("progressive/", views.progressive_discipline, name="progressive"),
    path("rules/add/", views.rule_add, name="rule_add"),
    path("rules/<int:rule_id>/delete/", views.rule_delete, name="rule_delete"),

    path("interventions/", views.interventions, name="interventions"),
    path("interventions/add/", views.intervention_add, name="intervention_add"),
    path("interventions/<int:plan_id>/update/", views.intervention_update, name="intervention_update"),

    path("probation/", views.probation, name="probation"),
    path("probation/add/", views.probation_add, name="probation_add"),
    path("probation/<int:record_id>/update/", views.probation_update, name="probation_update"),

    path("reports/", views.reports, name="reports"),
    path("students/<int:student_id>/report-card/", views.report_card, name="report_card"),

    path("parent/", views.parent_behavior, name="parent_behavior"),
    path("records/<int:record_id>/appeal/", views.appeal_record, name="appeal_record"),
]
