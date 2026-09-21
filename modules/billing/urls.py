from django.urls import path

from . import views_ct

app_name = "module_billing"

urlpatterns = [
    # Control Tower
    path("revenue/", views_ct.revenue_dashboard, name="revenue_dashboard"),
    path("school/<int:school_id>/ledger/", views_ct.school_ledger, name="school_ledger"),
    path("reconciliation/", views_ct.reconciliation, name="reconciliation"),
    path("pending-activations/", views_ct.pending_activations, name="pending_activations"),
    path("activation-log/", views_ct.activation_log, name="activation_log"),
    path("api/failed-attempts/", views_ct.failed_attempts_api, name="failed_attempts_api"),
]
