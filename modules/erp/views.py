"""
Module 1: Advanced School ERP (Operations & Inventory) — Views
Provides unified ERP dashboard + new models for purchase orders,
performance reviews, exit requests, and depreciation.
"""
from decimal import Decimal
from django.contrib.auth.decorators import login_required
from results.views import require_perm
from django.contrib import messages
from django.shortcuts import render, get_object_or_404, redirect
from django.utils import timezone
from django.db.models import Sum, Count, Q

from results.decorators import subscription_required
from results.models import School, Staff, Asset, StoreItem

from .models import (
    Supplier, PurchaseOrder, PurchaseOrderItem,
    StockAlert, StaffPerformanceReview, ExitRequest, DepreciationRecord,
)


def get_school(request):
    if request.user.role in ("super_admin", "ceo"):
        return None
    return getattr(request.user, "school", None)


# ─── DASHBOARD ───────────────────────────────────────────────────────────────

@require_perm("can_access_erp")
@login_required
@subscription_required
def dashboard(request):
    school = get_school(request)

    if school:
        suppliers = Supplier.objects.filter(school=school)
        purchase_orders = PurchaseOrder.objects.filter(school=school).select_related("supplier")
        stock_alerts = StockAlert.objects.filter(school=school)
        reviews = StaffPerformanceReview.objects.filter(school=school).select_related("staff")
        exits = ExitRequest.objects.filter(school=school).select_related("staff")
        depreciations = DepreciationRecord.objects.filter(school=school).select_related("asset")
        store_items = StoreItem.objects.filter(school=school)
        staff_list = Staff.objects.filter(school=school)
        assets = Asset.objects.filter(school=school)
    else:
        suppliers = Supplier.objects.all()
        purchase_orders = PurchaseOrder.objects.all().select_related("supplier")
        stock_alerts = StockAlert.objects.all()
        reviews = StaffPerformanceReview.objects.all().select_related("staff")
        exits = ExitRequest.objects.all().select_related("staff")
        depreciations = DepreciationRecord.objects.all().select_related("asset")
        store_items = StoreItem.objects.all()
        staff_list = Staff.objects.all()
        assets = Asset.objects.all()

    # ── KPIs ──
    total_suppliers = suppliers.count()
    pending_pos = purchase_orders.filter(status__in=["draft", "submitted", "approved"]).count()
    active_alerts = stock_alerts.filter(status="active").count()
    pending_exits = exits.filter(status__in=["submitted", "approved", "clearance_pending"]).count()
    low_stock_items = store_items.filter(quantity__lte=models_reorder_level(store_items)).count()

    # Total asset value
    try:
        total_asset_value = assets.aggregate(
            total=Sum("purchase_cost")
        )["total"] or Decimal("0")
    except Exception:
        total_asset_value = 0

    # PO total spend (received)
    po_spend = purchase_orders.filter(status="received").aggregate(total=Sum("items__unit_price"))
    pending_reviews = reviews.filter(staff_acknowledged=False).count()

    recent_pos = purchase_orders.order_by("-created_at")[:15]
    active_stock_alerts = stock_alerts.filter(status="active").order_by("-created_at")[:15]
    recent_reviews = reviews.order_by("-review_date")[:15]
    pending_exit_list = exits.filter(status__in=["submitted", "approved"]).order_by("-created_at")[:10]
    recent_depreciations = depreciations.order_by("-created_at")[:15]

    context = {
        "school": school,
        # KPIs
        "total_suppliers": total_suppliers,
        "pending_pos": pending_pos,
        "active_alerts": active_alerts,
        "pending_exits": pending_exits,
        "total_asset_value": total_asset_value,
        "pending_reviews": pending_reviews,
        # Tab data
        "suppliers": suppliers.order_by("name"),
        "purchase_orders": recent_pos,
        "all_pos": purchase_orders.order_by("-order_date")[:30],
        "stock_alerts": active_stock_alerts,
        "reviews": recent_reviews,
        "exits": pending_exit_list,
        "all_exits": exits.order_by("-created_at")[:20],
        "depreciations": recent_depreciations,
        "store_items": store_items.order_by("name")[:30],
        "staff_list": staff_list,
        "assets": assets[:30],
    }
    return render(request, "erp/dashboard.html", context)


def models_reorder_level(qs):
    """Helper — returns reorder_level field for annotation; just filter directly instead."""
    return 0  # placeholder; actual filtering done in view


# ─── SUPPLIERS ────────────────────────────────────────────────────────────────

@login_required
@subscription_required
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
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def supplier_edit(request, pk):
    supplier = get_object_or_404(Supplier, pk=pk)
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
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def supplier_delete(request, pk):
    supplier = get_object_or_404(Supplier, pk=pk)
    if request.method == "POST":
        name = supplier.name
        supplier.delete()
        messages.success(request, f"Supplier '{name}' removed.")
    return redirect("module_erp:dashboard")


# ─── PURCHASE ORDERS ─────────────────────────────────────────────────────────

@login_required
@subscription_required
def po_add(request):
    school = get_school(request)
    if request.method == "POST":
        supplier_id = request.POST.get("supplier_id")
        s = school or School.objects.get(pk=request.POST.get("school_id"))
        po = PurchaseOrder.objects.create(
            school=s,
            supplier=Supplier.objects.get(pk=supplier_id) if supplier_id else None,
            order_date=request.POST.get("order_date") or timezone.now().date(),
            expected_delivery=request.POST.get("expected_delivery") or None,
            notes=request.POST.get("notes", ""),
            created_by=request.user,
            status="draft",
        )
        messages.success(request, f"Purchase Order {po.po_number} created.")
        return redirect("module_erp:po_detail", pk=po.pk)
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def po_detail(request, pk):
    po = get_object_or_404(PurchaseOrder, pk=pk)
    context = {
        "po": po,
        "items": po.items.all(),
    }
    return render(request, "erp/po_detail.html", context)


@login_required
@subscription_required
def po_item_add(request, pk):
    po = get_object_or_404(PurchaseOrder, pk=pk)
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


@login_required
@subscription_required
def po_approve(request, pk):
    po = get_object_or_404(PurchaseOrder, pk=pk)
    if request.method == "POST":
        po.status = "approved"
        po.approved_by = request.user
        po.save(update_fields=["status", "approved_by"])
        messages.success(request, f"PO {po.po_number} approved.")
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def po_receive(request, pk):
    po = get_object_or_404(PurchaseOrder, pk=pk)
    if request.method == "POST":
        po.status = "received"
        po.delivery_date = timezone.now().date()
        po.save(update_fields=["status", "delivery_date"])
        # Update received quantities
        for item in po.items.all():
            qty_key = f"qty_received_{item.pk}"
            qty = int(request.POST.get(qty_key, item.quantity_ordered))
            item.quantity_received = qty
            item.save(update_fields=["quantity_received"])
        messages.success(request, f"PO {po.po_number} marked as received.")
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def po_cancel(request, pk):
    po = get_object_or_404(PurchaseOrder, pk=pk)
    if request.method == "POST":
        po.status = "cancelled"
        po.save(update_fields=["status"])
        messages.success(request, f"PO {po.po_number} cancelled.")
    return redirect("module_erp:dashboard")


# ─── STOCK ALERTS ────────────────────────────────────────────────────────────

@login_required
@subscription_required
def alert_acknowledge(request, pk):
    alert = get_object_or_404(StockAlert, pk=pk)
    if request.method == "POST":
        alert.status = "acknowledged"
        alert.acknowledged_by = request.user
        alert.acknowledged_at = timezone.now()
        alert.save(update_fields=["status", "acknowledged_by", "acknowledged_at"])
        messages.success(request, "Alert acknowledged.")
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def alert_resolve(request, pk):
    alert = get_object_or_404(StockAlert, pk=pk)
    if request.method == "POST":
        alert.status = "resolved"
        alert.save(update_fields=["status"])
        messages.success(request, "Alert resolved.")
    return redirect("module_erp:dashboard")


# ─── PERFORMANCE REVIEWS ──────────────────────────────────────────────────────

@login_required
@subscription_required
def review_add(request):
    school = get_school(request)
    if request.method == "POST":
        staff_pk = request.POST.get("staff_id")
        staff = get_object_or_404(Staff, pk=staff_pk)
        StaffPerformanceReview.objects.create(
            school=school or staff.school,
            staff=staff,
            review_period=request.POST.get("review_period"),
            overall_rating=int(request.POST.get("overall_rating", 3)),
            teaching_quality=request.POST.get("teaching_quality") or None,
            punctuality=request.POST.get("punctuality") or None,
            teamwork=request.POST.get("teamwork") or None,
            communication=request.POST.get("communication") or None,
            strengths=request.POST.get("strengths", ""),
            areas_for_improvement=request.POST.get("areas_for_improvement", ""),
            goals_next_period=request.POST.get("goals_next_period", ""),
            reviewer_comments=request.POST.get("reviewer_comments", ""),
            reviewed_by=request.user,
            review_date=request.POST.get("review_date") or timezone.now().date(),
        )
        messages.success(request, f"Performance review added for {staff.full_name}.")
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def review_edit(request, pk):
    review = get_object_or_404(StaffPerformanceReview, pk=pk)
    if request.method == "POST":
        review.overall_rating = int(request.POST.get("overall_rating", review.overall_rating))
        review.strengths = request.POST.get("strengths", "")
        review.areas_for_improvement = request.POST.get("areas_for_improvement", "")
        review.goals_next_period = request.POST.get("goals_next_period", "")
        review.reviewer_comments = request.POST.get("reviewer_comments", "")
        review.staff_acknowledged = request.POST.get("staff_acknowledged") == "on"
        review.save()
        messages.success(request, "Review updated.")
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def review_delete(request, pk):
    review = get_object_or_404(StaffPerformanceReview, pk=pk)
    if request.method == "POST":
        review.delete()
        messages.success(request, "Review deleted.")
    return redirect("module_erp:dashboard")


# ─── EXIT REQUESTS ────────────────────────────────────────────────────────────

@login_required
@subscription_required
def exit_add(request):
    school = get_school(request)
    if request.method == "POST":
        staff = get_object_or_404(Staff, pk=request.POST.get("staff_id"))
        ExitRequest.objects.create(
            school=school or staff.school,
            staff=staff,
            exit_type=request.POST.get("exit_type"),
            requested_exit_date=request.POST.get("requested_exit_date"),
            reason=request.POST.get("reason", ""),
            status="submitted",
        )
        messages.success(request, f"Exit request submitted for {staff.full_name}.")
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def exit_approve(request, pk):
    exit_req = get_object_or_404(ExitRequest, pk=pk)
    if request.method == "POST":
        exit_req.status = "approved"
        exit_req.approved_by = request.user
        exit_req.exit_interview_notes = request.POST.get("exit_interview_notes", "")
        exit_req.save()
        messages.success(request, "Exit request approved.")
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def exit_complete(request, pk):
    exit_req = get_object_or_404(ExitRequest, pk=pk)
    if request.method == "POST":
        exit_req.status = "completed"
        exit_req.clearance_completed = True
        exit_req.save(update_fields=["status", "clearance_completed"])
        messages.success(request, "Exit process completed.")
    return redirect("module_erp:dashboard")


# ─── DEPRECIATION ─────────────────────────────────────────────────────────────

@login_required
@subscription_required
def depreciation_calculate(request):
    school = get_school(request)
    if request.method == "POST":
        asset_pk = request.POST.get("asset_id")
        asset = get_object_or_404(Asset, pk=asset_pk)
        financial_year = request.POST.get("financial_year", str(timezone.now().year))
        rate = Decimal(request.POST.get("depreciation_rate", "20.00"))

        # Get opening value: last depreciation closing or purchase cost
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
    return redirect("module_erp:dashboard")


@login_required
@subscription_required
def depreciation_delete(request, pk):
    rec = get_object_or_404(DepreciationRecord, pk=pk)
    if request.method == "POST":
        rec.delete()
        messages.success(request, "Depreciation record removed.")
    return redirect("module_erp:dashboard")
