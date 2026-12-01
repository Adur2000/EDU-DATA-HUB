from django.urls import path
from . import views

app_name = "module_erp"

urlpatterns = [
    # Main tabbed dashboard
    path("", views.dashboard, name="dashboard"),

    # ── Store Manager portal ────────────────────────────────────────────
    # The store desk: today's queue, approvals and stock health, inside the
    # store manager's own portal shell (ONE sidebar, every section in it).
    path("store/", views.store_manager_dashboard, name="store_dashboard"),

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

    # ── Performance Reviews moved to HR & Payroll ─────────────────────────
    # (/hr/performance-reviews/ — see results.urls)

    # ── Chef portal ──────────────────────────────────────────────────────
    # The kitchen console inside the chef's own portal shell (one sidebar:
    # Today, Menu planner, Requisitions, Meals, Recipes, Waste, Reports).
    path("chef/", views.chef_home, name="chef_home"),

    # Exit requests are an HR & Payroll process now:
    # /hr/workspace/exits/ (see results.hr_workspaces).

    # ── Kitchen ───────────────────────────────────────────────────────────
    path("kitchen/requisitions/new/", views.kitchen_requisition_new, name="kitchen_requisition_new"),
    path("kitchen/requisitions/<int:pk>/", views.kitchen_requisition_detail, name="kitchen_requisition_detail"),
    path("kitchen/requisitions/<int:pk>/approve/", views.kitchen_requisition_approve, name="kitchen_requisition_approve"),
    path("kitchen/requisitions/<int:pk>/changes/", views.kitchen_requisition_changes, name="kitchen_requisition_changes"),
    path("kitchen/requisitions/<int:pk>/reject/", views.kitchen_requisition_reject, name="kitchen_requisition_reject"),
    path("kitchen/requisitions/<int:pk>/issue/", views.kitchen_requisition_issue, name="kitchen_requisition_issue"),
    path("kitchen/requisitions/<int:pk>/close/", views.kitchen_requisition_close, name="kitchen_requisition_close"),
    path("kitchen/requisitions/<int:pk>/purchase/", views.kitchen_requisition_purchase, name="kitchen_requisition_purchase"),
    path("kitchen/approvers/", views.kitchen_approvers_set, name="kitchen_approvers_set"),
    path("kitchen/meals/log/", views.kitchen_meals_log, name="kitchen_meals_log"),
    path("kitchen/menu/plan/", views.kitchen_menu_plan, name="kitchen_menu_plan"),
    path("kitchen/recipes/add/", views.kitchen_recipe_add, name="kitchen_recipe_add"),
    path("kitchen/waste/add/", views.kitchen_waste_add, name="kitchen_waste_add"),
    path("kitchen/budget/set/", views.kitchen_budget_set, name="kitchen_budget_set"),
    path("kitchen/export/<str:kind>.csv", views.kitchen_export, name="kitchen_export"),

    # ── Depreciation ──────────────────────────────────────────────────────
    path("depreciation/calculate/", views.depreciation_calculate, name="depreciation_calculate"),
    path("depreciation/<int:pk>/delete/", views.depreciation_delete, name="depreciation_delete"),
]
