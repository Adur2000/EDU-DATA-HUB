from django.urls import path
from . import views

app_name = "module_erp"

urlpatterns = [
    # Main tabbed dashboard
    path("", views.dashboard, name="dashboard"),

    # ── Suppliers ─────────────────────────────────────────────────────────
    path("suppliers/add/", views.supplier_add, name="supplier_add"),
    path("suppliers/<int:pk>/edit/", views.supplier_edit, name="supplier_edit"),
    path("suppliers/<int:pk>/delete/", views.supplier_delete, name="supplier_delete"),

    # ── Purchase Orders ───────────────────────────────────────────────────
    path("purchase-orders/add/", views.po_add, name="po_add"),
    path("purchase-orders/<int:pk>/", views.po_detail, name="po_detail"),
    path("purchase-orders/<int:pk>/approve/", views.po_approve, name="po_approve"),
    path("purchase-orders/<int:pk>/receive/", views.po_receive, name="po_receive"),
    path("purchase-orders/<int:pk>/cancel/", views.po_cancel, name="po_cancel"),
    path("purchase-orders/<int:pk>/item/add/", views.po_item_add, name="po_item_add"),

    # ── Stock Alerts ──────────────────────────────────────────────────────
    path("stock-alerts/acknowledge/<int:pk>/", views.alert_acknowledge, name="alert_acknowledge"),
    path("stock-alerts/resolve/<int:pk>/", views.alert_resolve, name="alert_resolve"),

    # ── Performance Reviews ───────────────────────────────────────────────
    path("performance/add/", views.review_add, name="review_add"),
    path("performance/<int:pk>/edit/", views.review_edit, name="review_edit"),
    path("performance/<int:pk>/delete/", views.review_delete, name="review_delete"),

    # ── Exit Requests ─────────────────────────────────────────────────────
    path("exit/add/", views.exit_add, name="exit_add"),
    path("exit/<int:pk>/approve/", views.exit_approve, name="exit_approve"),
    path("exit/<int:pk>/complete/", views.exit_complete, name="exit_complete"),

    # ── Depreciation ──────────────────────────────────────────────────────
    path("depreciation/calculate/", views.depreciation_calculate, name="depreciation_calculate"),
    path("depreciation/<int:pk>/delete/", views.depreciation_delete, name="depreciation_delete"),
]
