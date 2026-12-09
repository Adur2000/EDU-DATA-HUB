"""
Module 1: ERP & Operations (Assets, Procurement, Inventory, People) — Views

Asset Management (previously its own sidebar module in the ``results`` app)
and this ERP module now share ONE shell and ONE entry URL. Every old URL is
still served: the asset dashboard 302s to the Assets section, and the asset
POST endpoints are untouched apart from where they redirect afterwards.

Sections and sub-tabs are derived from the current URL:
    /modules/erp/                                  -> Overview
    /modules/erp/?section=assets&tab=register      -> Assets / Register
    /modules/erp/?section=procurement&tab=suppliers
    /modules/erp/?section=inventory&tab=stock-alerts

The kitchen console shares this shell for the store manager; the Chef gets the
same pages inside their own portal sidebar (see ``results.portal``).

People processes now belong to HR & Payroll: performance reviews live at
``/hr/performance-reviews/`` and exit requests at ``/hr/workspace/exits/``, so
neither is listed here any more.

Permissions are unchanged: the Assets section keeps ``can_manage_assets``;
Procurement, Inventory and Kitchen keep ``can_access_erp``.
"""
import csv
import functools
import math
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from results.decorators import subscription_required
from results.models import (
    Asset, School, Staff, StoreAdjustment, StoreConsumption, StoreItem,
    format_quantity,
)
from results.store_services import stock_totals
from results.utils.assets import asset_queryset, asset_totals, asset_value_by_category, format_kes
from results.views import has_perm_flag

from .models import (
    DepreciationRecord,
    KitchenMealService,
    KitchenMenu,
    KitchenRecipe,
    KitchenRequisition,
    KitchenWasteLog,
    PurchaseOrder,
    PurchaseOrderItem,
    StockAlert,
    Supplier,
)

# ─── Sections, tabs and the permission each section keeps ────────────────────

SECTIONS = [
    {"key": "overview", "label": "Overview", "tabs": []},
    {"key": "assets", "label": "Assets", "tabs": [
        ("register", "Register"),
        ("assignments", "Assignments"),
        ("maintenance", "Maintenance"),
        ("depreciation", "Depreciation"),
    ]},
    {"key": "procurement", "label": "Procurement", "tabs": [
        ("suppliers", "Suppliers"),
        ("purchase-orders", "Purchase Orders"),
    ]},
    {"key": "inventory", "label": "Inventory", "tabs": [
        ("stock-alerts", "Stock Alerts"),
    ]},
    {"key": "kitchen", "label": "Kitchen", "tabs": [
        ("today", "Today"),
        ("menu", "Menu planner"),
        ("requisitions", "Requisitions"),
        ("meals", "Meals served"),
        ("recipes", "Recipes"),
        ("waste", "Waste log"),
        ("reports", "Reports"),
    ]},
    # Exit requests moved to HR & Payroll (/hr/workspace/exits/): they are a
    # people/HR process, not stock or assets.
]

SECTION_PERM = {
    "assets": "can_manage_assets",
    "procurement": "can_access_erp",
    "inventory": "can_access_erp",
    "kitchen": "can_access_erp",
}
DEFAULT_TAB = {
    "assets": "register",
    "procurement": "suppliers",
    "inventory": "stock-alerts",
    "kitchen": "today",
}
LOCK_KEY = {"assets": "assets", "procurement": "erp", "inventory": "erp",
            "kitchen": "erp"}

ASSET_STATUS = dict(Asset.STATUS_CHOICES)
PO_STATUS_PILL = {
    "draft": "grey", "submitted": "warning", "approved": "blue",
    "received": "success", "cancelled": "grey",
}


def get_school(request):
    """The requester's tenant school, or None for Control Tower.

    A school-linked account is always pinned to its own school; only an
    account without a school may read across tenants.
    """
    school = getattr(request.user, "school", None)
    if school is not None:
        return school
    return None


def section_url(section, tab=None, extra=""):
    """Canonical in-module URL for a section (and optional sub-tab)."""
    url = reverse("module_erp:dashboard")
    if section == "overview":
        return f"{url}{extra}"
    url = f"{url}?section={section}"
    if tab:
        url += f"&tab={tab}"
    return f"{url}{extra}"


def _deny(request, section):
    """Same Access-Denied behaviour the rest of the platform uses.

    A signed-in portal user is never sent back to the sign-in page for a
    section they may not open: the chef keeps the kitchen console and the
    store manager keeps the store desk.
    """
    lock_key = LOCK_KEY.get(section, "erp")
    if getattr(request.user, "role", None) == "teacher":
        return redirect(reverse("module_locked", kwargs={"key": lock_key}) + "?reason=perm")
    messages.error(
        request,
        "You do not have permission to open that part of ERP & Operations. "
        "Ask your school admin to enable it for you.",
    )
    if is_school_chef(request.user):
        return redirect("module_erp:chef_home")
    if is_store_manager(request.user):
        return redirect("module_erp:store_dashboard")
    return redirect("login")


def erp_gate(view_func):
    """The module is open when the user may use EITHER half of it."""

    @login_required
    @subscription_required
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from modules.sports.access import is_platform_staff

        # The chef works in the kitchen console and uses the requisition
        # endpoints it posts to. Everything else in the module (assets,
        # procurement, purchase orders, inventory) stays closed to them.
        if is_school_chef(request.user):
            allowed = (view_func.__name__ == "dashboard"
                       or view_func.__name__.startswith("kitchen"))
            if allowed:
                return view_func(request, *args, **kwargs)
            messages.error(
                request,
                "The kitchen console is your workspace. Assets, procurement "
                "and stock are run by the store manager.",
            )
            return redirect("module_erp:chef_home")

        # The store manager owns the module: stock, assets, procurement, the
        # kitchen and its approvals, whatever the per-staff checkboxes say.
        if is_store_manager(request.user):
            if get_school(request) is None and not is_platform_staff(request.user):
                messages.error(
                    request,
                    "Your account is not linked to a school. Ask the Control "
                    "Tower to connect it before using ERP & Operations.",
                )
                return redirect("module_erp:store_dashboard")
            return view_func(request, *args, **kwargs)

        if (has_perm_flag(request.user, "can_access_erp")
                or has_perm_flag(request.user, "can_manage_assets")):
            # Every ERP queryset is filtered by the caller's school. An account
            # with no school would otherwise fall through to "all schools", so
            # it is refused here instead of leaking the whole platform.
            if get_school(request) is None and not is_platform_staff(request.user):
                messages.error(
                    request,
                    "Your account is not linked to a school. Ask the Control "
                    "Tower to connect it before using ERP & Operations.",
                )
                return redirect("login")
            return view_func(request, *args, **kwargs)
        if getattr(request.user, "role", None) == "teacher":
            return redirect(reverse("module_locked", kwargs={"key": "erp"}) + "?reason=perm")
        messages.error(
            request,
            "You do not have permission to access ERP & Operations. "
            "Ask your school admin to enable it for you.",
        )
        return redirect("login")

    return wrapper


def allowed_sections(user):
    """The sections this login may open.

    The chef gets the kitchen only (no Overview, Assets, Procurement or
    Inventory); everyone else follows the permission flags.
    """
    if is_school_chef(user):
        return [s for s in SECTIONS if s["key"] == "kitchen"]
    # The Store Manager is the centre of ERP & Operations: every section and
    # sub-tab the school admin sees, kitchen approvals included.
    if is_store_manager(user):
        return list(SECTIONS)
    rows = [SECTIONS[0]]
    for section in SECTIONS[1:]:
        if has_perm_flag(user, SECTION_PERM[section["key"]]):
            rows.append(section)
    return rows


def is_school_chef(user):
    """The school's chef (StaffRecord role) — owns the kitchen console."""
    try:
        from results.portal import is_school_chef as _check
        return _check(user)
    except Exception:
        return False


def is_store_manager(user):
    """The school's Store Manager (StaffRecord role) — owns the store desk."""
    try:
        from results.portal import is_store_manager as _check
        return _check(user)
    except Exception:
        return False


def erp_context(request):
    """Shared shell context: which sections the user may open.

    A Store Manager reads the same module but inside their own portal: the
    portal's single sidebar lists every section and sub-tab, so the module's
    own chrome is swapped for the portal shell instead of being shown twice.
    """
    ctx = {
        "erp_sections": allowed_sections(request.user),
        "can_assets": has_perm_flag(request.user, "can_manage_assets"),
        "can_ops": has_perm_flag(request.user, "can_access_erp"),
    }
    if is_store_manager(request.user):
        from results.portal_views import _portal_ctx

        from .store_manager import workspace_groups

        ctx.update(_portal_ctx(request.user, {}, request))
        ctx["portal_role"] = "store manager"
        # The store desk stays first, then the ERP console, then "My school".
        # Passing the ERP rows as their own sidebar group (instead of appending
        # them after everything) keeps the manager's tools together.
        groups = workspace_groups(request)
        sidebar = list(ctx.get("nav_grouped") or [])
        ctx["nav_grouped"] = sidebar[:1] + groups + sidebar[1:]
        ctx["portal_workspace"] = []
        ctx["erp_shell_template"] = "erp/erp_shell_portal.html"
    elif is_school_chef(request.user):
        # The chef sees the kitchen console inside their own portal shell. The
        # kitchen tabs are rows of that sidebar, so the module's pill strip is
        # not repeated on the page.
        from results.portal_views import _portal_ctx

        ctx.update(_portal_ctx(request.user, {}, request))
        ctx["portal_role"] = "school chef"
        ctx["portal_chef"] = True
        ctx["erp_shell_template"] = "erp/erp_shell_portal.html"
    return ctx


def school_object(model, request, pk):
    """One ERP row the caller's school owns; anything else is a 404.

    Every write endpoint resolves its target through this helper — a guessed id
    can never reach another school's supplier, purchase order or asset.
    """
    school = get_school(request)
    qs = model.objects.filter(school=school) if school else model.objects.none()
    return get_object_or_404(qs, pk=pk)


# ─── Shared figures for the overview ─────────────────────────────────────────

def _donut(parts, total, radius=52):
    """SVG donut segments (stroke-dasharray / -dashoffset) for a total."""
    circumference = 2 * math.pi * radius
    rows = []
    cursor = 0.0
    for label, count, color in parts:
        if not count:
            continue
        length = circumference * count / total
        rows.append({
            "label": label,
            "count": count,
            "color": color,
            "dash": f"{length:.2f} {circumference - length:.2f}",
            "offset": f"{-cursor:.2f}",
        })
        cursor += length
    return rows


def _asset_register(request, school):
    qs = asset_queryset(school).order_by("-created_at")
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    status = request.GET.get("status", "").strip()
    location = request.GET.get("location", "").strip()
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(asset_id__icontains=q)
            | Q(serial_number__icontains=q) | Q(location__icontains=q)
        )
    if category:
        qs = qs.filter(category=category)
    if status:
        qs = qs.filter(status=status)
    if location:
        qs = qs.filter(location=location)
    return qs, {"q": q, "category": category, "status": status, "location": location}


def _assets_csv(rows):
    response = HttpResponse(content_type="text/csv")
    stamp = timezone.localdate().isoformat()
    response["Content-Disposition"] = f'attachment; filename="assets-{stamp}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Asset ID", "Name", "Category", "Serial number", "Location",
                     "Purchase cost (KES)", "Current value (KES)", "Status"])
    for asset in rows:
        writer.writerow([
            asset.asset_id, asset.name, asset.get_category_display(),
            asset.serial_number or "", asset.location or "",
            asset.purchase_cost, asset.current_value, asset.get_status_display(),
        ])
    return response


# ─── DASHBOARD (Overview + every section) ────────────────────────────────────

@erp_gate
def dashboard(request):
    school = get_school(request)
    sections = allowed_sections(request.user)
    allowed_keys = {section["key"] for section in sections}

    section = request.GET.get("section", "").strip() or "overview"
    if section not in allowed_keys:
        return _deny(request, section)

    live_section = next(s for s in SECTIONS if s["key"] == section)
    tabs = live_section["tabs"]
    tab = request.GET.get("tab", "").strip() or DEFAULT_TAB.get(section, "")
    if tabs and tab not in [key for key, _label in tabs]:
        tab = tabs[0][0]

    ctx = erp_context(request)
    ctx.update({
        "school": school,
        "erp_section": section,
        "erp_tab": tab,
        "erp_tabs": tabs,
        "today": timezone.localdate(),
        "overview_url": section_url("overview"),
    })
    can_assets = ctx["can_assets"]
    can_ops = ctx["can_ops"]

    # Shared scoped querysets (cheap, reused by several sections)
    if school:
        suppliers = Supplier.objects.filter(school=school)
        purchase_orders = PurchaseOrder.objects.filter(school=school).select_related("supplier")
        stock_alerts = StockAlert.objects.filter(school=school)
        depreciations = DepreciationRecord.objects.filter(school=school).select_related("asset")
        staff_list = Staff.objects.filter(school=school)
    else:
        suppliers = Supplier.objects.all()
        purchase_orders = PurchaseOrder.objects.all().select_related("supplier")
        stock_alerts = StockAlert.objects.all()
        depreciations = DepreciationRecord.objects.all().select_related("asset")
        staff_list = Staff.objects.all()

    ctx["staff_list"] = staff_list.select_related("user").order_by(
        "user__first_name", "user__last_name", "user__username"
    )
    ctx["suppliers"] = suppliers.order_by("name")

    # ── ASSETS section ──
    if section == "assets":
        asset_qs, filters = _asset_register(request, school)
        if request.GET.get("export") == "assets":
            return _assets_csv(asset_qs)
        ctx["filters"] = filters
        ctx["asset_categories"] = Asset.CATEGORY_CHOICES
        ctx["asset_statuses"] = Asset.STATUS_CHOICES
        ctx["asset_locations"] = (
            asset_queryset(school).exclude(location__isnull=True).exclude(location="")
            .order_by().values_list("location", flat=True).distinct().order_by("location")
        )
        ctx["asset_total_count"] = asset_queryset(school).count()
        if tab == "assignments":
            from results.models import AssetAssignment
            ctx["assignments"] = (
                AssetAssignment.objects.filter(asset__school=school)
                .select_related("asset").order_by("-date_assigned")
                if school else AssetAssignment.objects.all().select_related("asset").order_by("-date_assigned")
            )
        elif tab == "maintenance":
            from results.models import MaintenanceSchedule
            ctx["maintenance_records"] = (
                MaintenanceSchedule.objects.filter(asset__school=school).select_related("asset")
                .order_by("-scheduled_date")
                if school else MaintenanceSchedule.objects.all().select_related("asset").order_by("-scheduled_date")
            )
        elif tab == "depreciation":
            ctx["all_assets"] = asset_queryset(school).order_by("name")
        else:
            page_obj = Paginator(asset_qs, 20).get_page(request.GET.get("page"))
            ctx["page_obj"] = page_obj
            ctx["assets"] = page_obj.object_list
            ctx["filtered_count"] = page_obj.paginator.count

    # ── PROCUREMENT section ──
    elif section == "procurement":
        search = request.GET.get("q", "").strip()
        status = request.GET.get("status", "").strip()
        ctx["supplier_categories"] = Supplier.CATEGORY_CHOICES
        ctx["po_statuses"] = PurchaseOrder.STATUS_CHOICES
        if tab == "purchase-orders":
            rows = purchase_orders
            if search:
                rows = rows.filter(Q(po_number__icontains=search) | Q(supplier__name__icontains=search))
            if status:
                rows = rows.filter(status=status)
            ctx["all_pos"] = rows.order_by("-order_date")[:50]
        else:
            rows = suppliers
            if search:
                rows = rows.filter(Q(name__icontains=search) | Q(contact_person__icontains=search)
                                   | Q(email__icontains=search))
            ctx["supplier_rows"] = rows.order_by("name")
        ctx["filters"] = {"q": search, "status": status}

    # ── INVENTORY section ──
    elif section == "inventory":
        search = request.GET.get("q", "").strip()
        rows = stock_alerts.filter(status="active")
        if search:
            rows = rows.filter(item_name__icontains=search)
        ctx["stock_alerts"] = rows.order_by("-created_at")
        ctx["filters"] = {"q": search}
        ctx["alert_counts"] = {
            "active": stock_alerts.filter(status="active").count(),
            "acknowledged": stock_alerts.filter(status="acknowledged").count(),
            "resolved": stock_alerts.filter(status="resolved").count(),
        }
        ctx["store_items"] = (StoreItem.objects.filter(school=school) if school
                              else StoreItem.objects.all()).order_by("-quantity")[:10]

    # ── KITCHEN section ──
    # The kitchen console (menu → requisition → store) lives in kitchen.py so
    # the view stays a router and every number comes from the store ledger.
    elif section == "kitchen":
        if school is None:
            messages.error(
                request,
                "Connect this account to a school before using the kitchen console.",
            )
            return redirect(reverse("module_erp:dashboard"))
        from .kitchen import kitchen_context
        ctx.update(kitchen_context(request, school, tab))

    # ── OVERVIEW ──
    else:
        today = timezone.localdate()
        summary = asset_totals(school)
        ctx["asset_summary"] = summary
        ctx["asset_total_display"] = format_kes(summary["current_value"])
        ctx["asset_purchase_display"] = format_kes(summary["purchase_cost"])

        if can_assets:
            ctx["donut"] = _donut(
                [("Available", summary["available"], "var(--brand)"),
                 ("Assigned", summary["assigned"], "var(--blue)"),
                 ("Maintenance", summary["maintenance"], "var(--warning)"),
                 ("Retired", summary["retired"], "#94a3b8")],
                summary["count"],
            )
            ctx["categories"] = asset_value_by_category(school)
            ctx["upcoming_maintenance"] = (
                maintenance_qs(school).exclude(status="completed").order_by("scheduled_date")[:3]
            )

        if can_ops:
            ctx["recent_pos"] = purchase_orders.order_by("-created_at")[:5]
            ctx["recent_pos"] = list(ctx["recent_pos"].prefetch_related("items"))
            for po in ctx["recent_pos"]:
                po.status_pill = PO_STATUS_PILL.get(po.status, "grey")

        # ── Needs attention: only queues the user can act on ──
        attention = []
        if can_ops:
            # Kitchen requisitions are approvals, not just kitchen housekeeping.
            # Without this row the queue was only discoverable inside
            # Kitchen → Requisitions, so a school admin never saw it.
            if school:
                kitchen_waiting = KitchenRequisition.objects.filter(
                    school=school, status="awaiting_approval").count()
                if kitchen_waiting:
                    attention.append({
                        "tone": "warning",
                        "text": (
                            f"{kitchen_waiting} kitchen requisition"
                            f"{'s' if kitchen_waiting != 1 else ''} await approval"
                        ),
                        "cta": "Approve",
                        "href": section_url(
                            "kitchen", "requisitions", "&status=awaiting_approval"),
                    })
            active_alerts = stock_alerts.filter(status="active").count()
            awaiting = purchase_orders.filter(status="submitted").count()
            if active_alerts:
                attention.append({
                    "tone": "danger", "text": f"{active_alerts} stock alert{'s' if active_alerts != 1 else ''} active",
                    "cta": "Review", "href": section_url("inventory", "stock-alerts"),
                })
            if awaiting:
                attention.append({
                    "tone": "warning", "text": f"{awaiting} purchase order{'s' if awaiting != 1 else ''} await approval",
                    "cta": "Review", "href": section_url("procurement", "purchase-orders"),
                })
        if can_assets:
            overdue = maintenance_qs(school).exclude(status="completed").filter(
                scheduled_date__lt=today).count()
            if overdue:
                attention.append({
                    "tone": "warning", "text": f"{overdue} maintenance job{'s' if overdue != 1 else ''} overdue",
                    "cta": "View", "href": section_url("assets", "maintenance"),
                })
        ctx["attention"] = attention

        ctx["kpi_assets"] = [
            {"label": "Total assets", "value": summary["count"], "tone": "brand"},
            {"label": "Available", "value": summary["available"], "tone": "success"},
            {"label": "Assigned", "value": summary["assigned"], "tone": "blue"},
            {"label": "Under maintenance", "value": summary["maintenance"], "tone": "warning"},
            {"label": "Total asset value", "value": format_kes(summary["current_value"]), "tone": "brand"},
        ]
        ctx["kpi_ops"] = [
            {"label": "Active suppliers", "value": suppliers.count(), "tone": "blue"},
            {"label": "Pending POs", "value": purchase_orders.filter(
                status__in=["draft", "submitted", "approved"]).count(), "tone": "warning"},
            {"label": "Stock alerts", "value": stock_alerts.filter(status="active").count(), "tone": "danger"},
            {"label": "Kitchen awaiting", "value": (
                KitchenRequisition.objects.filter(school=school, status="awaiting_approval").count()
                if school else 0), "tone": "blue"},
        ]

    section_templates = {
        "overview": "erp/dashboard.html",
        "assets": {
            "register": "erp/assets_register.html",
            "assignments": "erp/assets_assignments.html",
            "maintenance": "erp/assets_maintenance.html",
            "depreciation": "erp/assets_depreciation.html",
        },
        "procurement": {
            "suppliers": "erp/procurement_suppliers.html",
            "purchase-orders": "erp/procurement_orders.html",
        },
        "inventory": {"stock-alerts": "erp/inventory_alerts.html"},
        # One console: the seven kitchen tabs share a template and switch on
        # erp_tab, so a new tab never needs a template lookup entry.
        "kitchen": "erp/kitchen.html",
    }
    template = (section_templates[section]
                if section in ("overview", "kitchen")
                else section_templates[section][tab])
    return render(request, template, ctx)


@login_required
@subscription_required
def chef_home(request):
    """The chef's portal home: today's kitchen console, in their own shell.

    A redirect rather than a render, so the console keeps ONE URL per tab and
    the sidebar rows, bookmarks and the Back button all agree.
    """
    if not is_school_chef(request.user):
        return redirect("module_erp:dashboard")
    return redirect(
        f"{reverse('module_erp:dashboard')}?section=kitchen&tab=today")


@login_required
@subscription_required
def store_manager_dashboard(request):
    """The Store Manager portal: today's store desk on one page.

    Open to the Store Manager role and to anyone who may use ERP & Operations
    (a school admin previewing the desk). Every figure comes from the same
    ledgers the rest of the module reads — see ``store_manager.overview``.
    """
    from . import store_manager

    school = get_school(request)
    if school is None:
        messages.error(
            request,
            "Your account is not linked to a school. Ask the Control Tower to "
            "connect it before using the store desk.",
        )
        return redirect("dashboard")
    if not (is_store_manager(request.user)
            or has_perm_flag(request.user, "can_access_erp")
            or has_perm_flag(request.user, "can_manage_assets")):
        messages.error(
            request,
            "You do not have permission to open the store desk. Ask your "
            "school admin to enable ERP & Operations for you.",
        )
        return redirect("dashboard")
    if not is_store_manager(request.user):
        # Everyone else already has the full ERP console (this desk is the
        # store manager's own portal workspace, with their sidebar).
        return redirect("module_erp:dashboard")

    ctx = erp_context(request)
    ctx.update({
        "school": school,
        "erp_section": "store",
        "erp_tab": "",
        "erp_tabs": [],
        "today": timezone.localdate(),
        "overview_url": section_url("overview"),
    })
    ctx.update(store_manager.overview(school))
    return render(request, "erp/store_portal.html", ctx)


def maintenance_qs(school):
    from results.models import MaintenanceSchedule

    return (MaintenanceSchedule.objects.filter(asset__school=school) if school
            else MaintenanceSchedule.objects.all())


# ─── SUPPLIERS ────────────────────────────────────────────────────────────────

@erp_gate
def supplier_add(request):
    school = get_school(request)
    if request.method == "POST":
        Supplier.objects.create(
            school=school or School.objects.get(pk=request.POST.get("school_id")),
            name=request.POST.get("name"),
            contact_person=request.POST.get("contact_person", ""),
            phone=request.POST.get("phone", ""),
            email=request.POST.get("email", ""),
            address=request.POST.get("address", ""),
            category=request.POST.get("category", "other"),
            tax_id=request.POST.get("tax_id", ""),
            payment_terms=request.POST.get("payment_terms", ""),
            notes=request.POST.get("notes", ""),
        )
        messages.success(request, "Supplier added.")
    return redirect(section_url("procurement", "suppliers"))


@erp_gate
def supplier_edit(request, pk):
    supplier = school_object(Supplier, request, pk)
    if request.method == "POST":
        supplier.name = request.POST.get("name", supplier.name)
        supplier.contact_person = request.POST.get("contact_person", "")
        supplier.phone = request.POST.get("phone", "")
        supplier.email = request.POST.get("email", "")
        supplier.address = request.POST.get("address", "")
        supplier.category = request.POST.get("category", supplier.category)
        supplier.tax_id = request.POST.get("tax_id", "")
        supplier.payment_terms = request.POST.get("payment_terms", "")
        supplier.notes = request.POST.get("notes", "")
        supplier.save()
        messages.success(request, f"{supplier.name} updated.")
    return redirect(section_url("procurement", "suppliers"))


@erp_gate
def supplier_delete(request, pk):
    supplier = school_object(Supplier, request, pk)
    if request.method == "POST":
        name = supplier.name
        supplier.delete()
        messages.success(request, f"Supplier '{name}' removed.")
    return redirect(section_url("procurement", "suppliers"))


# ─── PURCHASE ORDERS ─────────────────────────────────────────────────────────

@erp_gate
def po_add(request):
    school = get_school(request)
    if request.method == "POST":
        supplier_id = request.POST.get("supplier_id")
        s = school or School.objects.get(pk=request.POST.get("school_id"))
        po = PurchaseOrder.objects.create(
            school=s,
            supplier=(school_object(Supplier, request, supplier_id)
                      if supplier_id else None),
            order_date=request.POST.get("order_date") or timezone.now().date(),
            expected_delivery=request.POST.get("expected_delivery") or None,
            notes=request.POST.get("notes", ""),
            created_by=request.user,
            status="draft",
        )
        messages.success(request, f"Purchase Order {po.po_number} created.")
        return redirect("module_erp:po_detail", pk=po.pk)
    return redirect(section_url("procurement", "purchase-orders"))


@erp_gate
def po_detail(request, pk):
    po = school_object(PurchaseOrder, request, pk)
    ctx = erp_context(request)
    ctx.update({
        "po": po,
        "items": po.items.all(),
        "erp_section": "procurement",
        "erp_tab": "purchase-orders",
        "erp_tabs": next(s["tabs"] for s in SECTIONS if s["key"] == "procurement"),
        "po_status_pill": PO_STATUS_PILL.get(po.status, "grey"),
        "overview_url": section_url("overview"),
    })
    return render(request, "erp/po_detail.html", ctx)


@erp_gate
def po_item_add(request, pk):
    po = school_object(PurchaseOrder, request, pk)
    if request.method == "POST":
        PurchaseOrderItem.objects.create(
            order=po,
            item_name=request.POST.get("item_name"),
            description=request.POST.get("description", ""),
            quantity_ordered=int(request.POST.get("quantity_ordered", 1)),
            unit=request.POST.get("unit", "units"),
            unit_price=request.POST.get("unit_price", "0"),
        )
        messages.success(request, "Item added to PO.")
    return redirect("module_erp:po_detail", pk=pk)


@erp_gate
def po_approve(request, pk):
    po = school_object(PurchaseOrder, request, pk)
    if request.method == "POST":
        po.status = "approved"
        po.approved_by = request.user
        po.save(update_fields=["status", "approved_by"])
        messages.success(request, f"PO {po.po_number} approved.")
    return redirect(section_url("procurement", "purchase-orders"))


@erp_gate
def po_receive(request, pk):
    po = school_object(PurchaseOrder, request, pk)
    if request.method == "POST":
        po.status = "received"
        po.delivery_date = timezone.now().date()
        po.save(update_fields=["status", "delivery_date"])
        for item in po.items.all():
            qty_key = f"qty_received_{item.pk}"
            qty = int(request.POST.get(qty_key, item.quantity_ordered))
            item.quantity_received = qty
            item.save(update_fields=["quantity_received"])
        messages.success(request, f"PO {po.po_number} marked as received.")
    return redirect(section_url("procurement", "purchase-orders"))


@erp_gate
def po_cancel(request, pk):
    po = school_object(PurchaseOrder, request, pk)
    if request.method == "POST":
        po.status = "cancelled"
        po.save(update_fields=["status"])
        messages.success(request, f"PO {po.po_number} cancelled.")
    return redirect(section_url("procurement", "purchase-orders"))


# ─── STOCK ALERTS ────────────────────────────────────────────────────────────

@erp_gate
def alert_acknowledge(request, pk):
    alert = school_object(StockAlert, request, pk)
    if request.method == "POST":
        alert.status = "acknowledged"
        alert.acknowledged_by = request.user
        alert.acknowledged_at = timezone.now()
        alert.save(update_fields=["status", "acknowledged_by", "acknowledged_at"])
        messages.success(request, "Alert acknowledged.")
    return redirect(section_url("inventory", "stock-alerts"))


@erp_gate
def alert_resolve(request, pk):
    alert = school_object(StockAlert, request, pk)
    if request.method == "POST":
        alert.status = "resolved"
        alert.save(update_fields=["status"])
        messages.success(request, "Alert resolved.")
    return redirect(section_url("inventory", "stock-alerts"))


# ─── DEPRECIATION ─────────────────────────────────────────────────────────────

@erp_gate
def depreciation_calculate(request):
    school = get_school(request)
    if request.method == "POST":
        asset_pk = request.POST.get("asset_id")
        asset = school_object(Asset, request, asset_pk)
        financial_year = request.POST.get("financial_year", str(timezone.now().year))
        rate = Decimal(request.POST.get("depreciation_rate", "20.00"))

        last = DepreciationRecord.objects.filter(asset=asset).order_by("-financial_year").first()
        opening = last.closing_value if last else (asset.purchase_cost or Decimal("0"))

        depreciation_amount = (opening * rate / Decimal("100")).quantize(Decimal("0.01"))
        closing = max(opening - depreciation_amount, Decimal("0"))

        rec, created = DepreciationRecord.objects.get_or_create(
            asset=asset,
            financial_year=financial_year,
            defaults={
                "school": school or asset.school,
                "opening_value": opening,
                "depreciation_amount": depreciation_amount,
                "closing_value": closing,
                "depreciation_rate": rate,
                "calculated_by": request.user,
            },
        )
        if created:
            messages.success(request, f"Depreciation calculated for {asset.name} – {financial_year}.")
        else:
            messages.warning(request, f"Depreciation for {asset.name} – {financial_year} already exists.")
    return redirect(section_url("assets", "depreciation"))


@erp_gate
def depreciation_delete(request, pk):
    rec = school_object(DepreciationRecord, request, pk)
    if request.method == "POST":
        rec.delete()
        messages.success(request, "Depreciation record removed.")
    return redirect(section_url("assets", "depreciation"))


# ─── KITCHEN: menu → requisition → store ─────────────────────────────────────
#
# Every write below lands on the same redirect helper so the tab (and the
# requisition the user was reading) survives the POST. Stock only moves in
# ``issue_requisition`` and only through ``results.store_services``.

def kitchen_url(tab="today", **params):
    url = f"{reverse('module_erp:dashboard')}?section=kitchen&tab={tab}"
    for key, value in params.items():
        if value not in (None, ""):
            url += f"&{key}={value}"
    return url


def _kitchen_day(request):
    return parse_date((request.POST.get("date") or "").strip()) or timezone.localdate()


@erp_gate
def kitchen_requisition_detail(request, pk):
    from . import kitchen as kt

    school = get_school(request)
    req = (KitchenRequisition.objects.filter(school=school, pk=pk)
           .select_related("menu", "requested_by", "decided_by", "issued_by")
           .first())
    if req is None:
        messages.error(request, "That requisition is not in this school.")
        return redirect(kitchen_url("requisitions"))

    data = kt.requisition_detail(req)
    kitchen_section = next(s for s in SECTIONS if s["key"] == "kitchen")
    ctx = erp_context(request)
    ctx.update({
        "erp_section": "kitchen",
        "erp_tab": "requisitions",
        "erp_tabs": kitchen_section["tabs"],
        "erp_tab_badges": {
            "requisitions": KitchenRequisition.objects.filter(
                school=school, status="awaiting_approval").count()
        },
        "requisition": req,
        "lines": data["lines"],
        "short_lines": data["short_lines"],
        "total_value": data["total_value"],
        "total_value_display": data["total_value_display"],
        "approval_limit": kt.APPROVAL_LIMIT,
        "can_approve": req.status in ("awaiting_approval", "changes_requested")
        and kt._can_approve(request.user, req),
        "can_issue": kt._can_issue(request.user, req),
        "needs_admin": req.total_value > kt.APPROVAL_LIMIT,
        "is_school_admin": kt.is_school_admin(request.user),
        "assigned_approvers": kt.approvers_for(school),
        "is_assigned_approver": request.user.pk in kt.assigned_approver_ids(school),
        "steps": [
            ("Requested", req.requested_by, req.created_at),
            ("Approval", req.decided_by, req.decided_at),
            ("Issued by store", req.issued_by, req.issued_at),
            ("Received by kitchen", req.issued_by, req.received_at),
            ("Closed", None, req.closed_at),
        ],
    })
    return render(request, "erp/kitchen_requisition.html", ctx)


@erp_gate
def kitchen_requisition_new(request):
    from . import kitchen as kt

    if request.method != "POST":
        return redirect(kitchen_url("requisitions", new=1))
    school = get_school(request)
    day = _kitchen_day(request)
    meal = request.POST.get("meal") or "lunch"
    menu = None
    if request.POST.get("menu"):
        menu = KitchenMenu.objects.filter(school=school, pk=request.POST.get("menu")).first()
    lines = []
    for index in range(1, 16):
        item_id = request.POST.get(f"item_{index}")
        qty = request.POST.get(f"qty_{index}")
        if item_id and qty:
            lines.append((item_id, qty, request.POST.get(f"note_{index}", "")))
    try:
        req = kt.create_requisition(
            school=school, user=request.user, date=day, meal=meal,
            note=request.POST.get("note", ""), menu=menu, lines=lines,
        )
    except kt.KitchenError as exc:
        messages.error(request, str(exc))
        return redirect(kitchen_url("requisitions", new=1, menu=menu.pk if menu else "",
                                    date=day.isoformat()))
    messages.success(request, f"{req.number} sent to the store for approval.")
    return redirect("module_erp:kitchen_requisition_detail", pk=req.pk)


@erp_gate
def kitchen_requisition_approve(request, pk):
    from . import kitchen as kt

    if request.method == "POST":
        school = get_school(request)
        approved = {
            key[len("approved_"):]: value
            for key, value in request.POST.items()
            if key.startswith("approved_")
        }
        try:
            req = kt.approve_requisition(
                school=school, user=request.user, pk=pk,
                approved=approved, note=request.POST.get("decision_note", ""),
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"{req.number} approved — the store can now issue it.",
            )
    return redirect("module_erp:kitchen_requisition_detail", pk=pk)


@erp_gate
def kitchen_requisition_changes(request, pk):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            req = kt.request_changes(
                school=get_school(request), user=request.user, pk=pk,
                note=request.POST.get("decision_note", ""),
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.warning(request, f"{req.number}: the store asked for changes.")
    return redirect("module_erp:kitchen_requisition_detail", pk=pk)


@erp_gate
def kitchen_requisition_reject(request, pk):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            req = kt.reject_requisition(
                school=get_school(request), user=request.user, pk=pk,
                note=request.POST.get("decision_note", ""),
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.warning(request, f"{req.number} rejected.")
    return redirect("module_erp:kitchen_requisition_detail", pk=pk)


@erp_gate
def kitchen_requisition_issue(request, pk):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            req = kt.issue_requisition(school=get_school(request), user=request.user, pk=pk)
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"{req.number} issued — the stock ledger has the consumption entry.",
            )
    return redirect("module_erp:kitchen_requisition_detail", pk=pk)


@erp_gate
def kitchen_requisition_close(request, pk):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            req = kt.close_requisition(school=get_school(request), user=request.user, pk=pk)
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"{req.number} closed.")
    return redirect("module_erp:kitchen_requisition_detail", pk=pk)


@erp_gate
def kitchen_requisition_purchase(request, pk):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            order = kt.start_purchase_request(
                school=get_school(request), user=request.user, pk=pk,
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"Draft purchase order {order.po_number} created for the shortfall.",
            )
    return redirect("module_erp:kitchen_requisition_detail", pk=pk)


@erp_gate
def kitchen_approvers_set(request):
    """School admin names who approves kitchen requisitions.

    With nobody named the console keeps its default (any ERP user below the
    limit). Naming approvers narrows the desk to those people plus school
    admins, so a requisition has an owner instead of a guessing game.
    """
    from . import kitchen as kt

    if request.method != "POST":
        return redirect(kitchen_url("requisitions"))
    try:
        kt.set_approvers(
            school=get_school(request), user=request.user,
            user_ids=request.POST.getlist("approvers"),
        )
    except kt.KitchenError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Kitchen requisition approvers updated.")
    return redirect(kitchen_url("requisitions"))


@erp_gate
def kitchen_meals_log(request):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            service = kt.log_meals(
                school=get_school(request), date=_kitchen_day(request),
                meal=request.POST.get("meal") or "lunch",
                students=request.POST.get("students"),
                staff=request.POST.get("staff"),
                boarders=request.POST.get("boarders"),
                notes=request.POST.get("notes", ""), user=request.user,
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"{service.total_served} meals recorded for {service.get_meal_display().lower()}.",
            )
    return redirect(kitchen_url("meals"))


@erp_gate
def kitchen_menu_plan(request):
    from . import kitchen as kt

    entry_id = request.GET.get("menu_id") or request.POST.get("menu_id")
    status = request.GET.get("status") or request.POST.get("status")
    if entry_id and status:
        # "Start cooking" / "Mark served" on the Today tab post here. A status
        # change is not a menu plan, so it must short-circuit before the POST
        # branch below — otherwise an empty dish was "planned" and the button
        # only ever produced an error.
        try:
            kt.set_menu_status(school=get_school(request),
                               entry_id=entry_id, status=status)
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Menu status updated.")
        return redirect(kitchen_url("today"))

    if request.method == "POST":
        try:
            entry = kt.plan_menu(
                school=get_school(request), date=_kitchen_day(request),
                meal=request.POST.get("meal") or "lunch",
                dish=request.POST.get("dish", ""),
                students=request.POST.get("students"),
                staff=request.POST.get("staff"),
                boarders=request.POST.get("boarders"),
                user=request.user,
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Menu saved for {entry.get_meal_display().lower()}.")
        return redirect(kitchen_url("menu"))

    return redirect(kitchen_url("menu"))


@erp_gate
def kitchen_recipe_add(request):
    from . import kitchen as kt

    if request.method == "POST":
        ingredients = list(zip(
            request.POST.getlist("item[]"), request.POST.getlist("quantity[]")
        ))
        try:
            recipe = kt.create_recipe(
                school=get_school(request), name=request.POST.get("name", ""),
                meal_type=request.POST.get("meal_type") or "lunch",
                base_portions=request.POST.get("base_portions"),
                ingredients=ingredients, user=request.user,
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Recipe “{recipe.name}” saved.")
    return redirect(kitchen_url("recipes"))


@erp_gate
def kitchen_waste_add(request):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            kt.log_waste(
                school=get_school(request), user=request.user, date=_kitchen_day(request),
                item_id=request.POST.get("item") or None,
                description=request.POST.get("description", ""),
                quantity=request.POST.get("quantity"),
                unit=request.POST.get("unit") or "kg",
                reason=request.POST.get("reason") or "spoiled",
                notes=request.POST.get("notes", ""),
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Waste recorded.")
    return redirect(kitchen_url("waste"))


@erp_gate
def kitchen_budget_set(request):
    from . import kitchen as kt

    if request.method == "POST":
        try:
            budget = kt.set_budget(
                school=get_school(request),
                academic_year=request.POST.get("academic_year") or timezone.now().year,
                term=request.POST.get("term", ""),
                amount=request.POST.get("amount"),
            )
        except kt.KitchenError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Kitchen budget set to {budget}.")
    return redirect(kitchen_url("reports"))


@erp_gate
def kitchen_export(request, kind):
    from . import kitchen as kt

    school = get_school(request)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="kitchen-{kind}-{timezone.localdate()}.csv"'
    writer = csv.writer(response)

    if kind == "requisitions":
        writer.writerow(["Requisition", "Date", "Meal", "Status", "Lines",
                         "Value (KES)", "Requested by"])
        for req in (KitchenRequisition.objects.filter(school=school)
                    .select_related("requested_by").prefetch_related("lines")):
            writer.writerow([
                req.number, req.date, req.get_meal_display(), req.get_status_display(),
                req.lines.count(), f"{req.total_value:.2f}",
                req.requested_by.get_full_name() if req.requested_by else "",
            ])
    elif kind == "waste":
        writer.writerow(["Date", "Item", "Description", "Quantity", "Unit",
                         "Reason", "Value (KES)", "Recorded by"])
        for row in (KitchenWasteLog.objects.filter(school=school)
                    .select_related("item", "recorded_by")):
            writer.writerow([
                row.date, row.item.name if row.item_id else "", row.description,
                f"{row.quantity:g}", row.unit, row.get_reason_display(),
                f"{row.estimated_value:.2f}",
                row.recorded_by.get_full_name() if row.recorded_by else "",
            ])
    else:
        term = kt.current_term(school)
        start = term.start_date if term and term.start_date else timezone.localdate()
        writer.writerow(["Date", "Item", "Quantity", "Unit", "Used for", "Notes", "Recorded by"])
        entries = (StoreConsumption.objects
                   .filter(school=school, item__category="kitchen", date__date__gte=start)
                   .select_related("item", "recorded_by"))
        for row in entries:
            writer.writerow([
                row.date.strftime("%Y-%m-%d %H:%M"), row.item.name, f"{row.quantity:g}",
                row.item.unit, row.get_used_for_display(), row.notes or "",
                row.recorded_by.get_full_name() if row.recorded_by else "",
            ])
    return response
