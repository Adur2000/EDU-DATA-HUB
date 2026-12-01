"""Store Manager portal — the whole store desk on one page, one sidebar.

The store manager owns the physical store: what came in, what went out, what
the kitchen asked for, and who signed it off. Nothing here keeps its own stock
and nothing here writes a second ledger — every figure is read from the same
tables the rest of ERP & Operations uses (``StorePurchase`` /
``StoreConsumption`` / ``StoreAdjustment`` through ``stock_totals``, the
kitchen requisitions, purchase orders and stock alerts). That is what makes
the store overview, the kitchen console and the finance books agree.

The module also builds the portal's sidebar: every ERP section and its sub-tabs
becomes a row of the ONE store-manager sidebar, so the module never needs a
second navigation of its own.
"""
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from django.db.models import F, Sum
from django.urls import reverse
from django.utils import timezone

from results.models import (
    StoreAdjustment,
    StoreConsumption,
    StoreItem,
    StorePurchase,
)

from .models import (
    KitchenMenu,
    KitchenRequisition,
    PurchaseOrder,
    StockAlert,
)

ZERO = Decimal("0.00")

#: Days of history behind the average daily draw (and the cover figure).
LOOKBACK_DAYS = 30

SECTION_ICON = {
    "assets": "🧰",
    "procurement": "🛒",
    "inventory": "📦",
    "kitchen": "🍲",
    "people": "🧑‍💼",
}


def money(value):
    return f"KES {Decimal(value or 0):,.0f}"


def _daily_draw(school):
    """Average quantity used per day per item over the lookback window."""
    since = timezone.now() - timedelta(days=LOOKBACK_DAYS)
    rows = (StoreConsumption.objects
            .filter(school=school, date__gte=since)
            .values("item_id").annotate(total=Sum("quantity")).order_by())
    return {r["item_id"]: (r["total"] or ZERO) / LOOKBACK_DAYS for r in rows}


def stock_rows(school):
    """One row per item: what is on the shelf, how long it lasts, what to buy.

    ``available`` comes from the ledgers, never from ``StoreItem.quantity``, so
    a purchase, an issue and an adjustment can never disagree with this page.
    """
    from results.store_services import stock_totals

    items = list(StoreItem.objects.filter(school=school)
                 .select_related("supplier").order_by("name"))
    totals = stock_totals(school) if school else {}
    daily = _daily_draw(school) if school else {}

    rows = []
    for item in items:
        data = totals.get(item.id, {})
        available = Decimal(data.get("available", ZERO) or ZERO)
        reorder = Decimal(item.reorder_level or ZERO)
        per_day = daily.get(item.id, ZERO)
        cover = None
        if per_day > 0:
            cover = int((available / per_day).to_integral_value(rounding=ROUND_CEILING))
        if available <= 0:
            status = "out"
        elif reorder and available <= reorder:
            status = "low"
        else:
            status = "ok"
        # Suggest enough to cover another lookback window of real usage; with
        # no usage history fall back to twice the reorder level.
        target = (per_day * LOOKBACK_DAYS) if per_day > 0 else (reorder * 2)
        suggest = target - available
        if suggest < 0:
            suggest = ZERO
        rows.append({
            "item": item,
            "available": available,
            "available_display": item.qty_label(available),
            "reorder": reorder,
            "status": status,
            "cover": cover,
            "value": max(available, ZERO) * (item.unit_value or ZERO),
            "suggest": suggest,
            "suggest_display": item.qty_label(suggest) if suggest > 0 else "—",
            "supplier": item.supplier,
            "unit_value": item.unit_value or ZERO,
        })
    return rows


def _kpis(school, rows, today):
    month_start = today.replace(day=1)
    spend = (StorePurchase.objects.filter(school=school, date__date__gte=month_start)
             .aggregate(total=Sum(F("quantity") * F("unit_cost")))
             .get("total") or ZERO)
    out = [r for r in rows if r["status"] == "out"]
    low = [r for r in rows if r["status"] == "low"]
    covered = [r for r in rows if r["cover"] is not None]
    lowest = min(covered, key=lambda r: r["cover"]) if covered else None
    stock_value = sum((r["value"] for r in rows), ZERO)
    return [
        {"label": "Stock value", "value": money(stock_value),
         "note": "from the ledgers", "tone": "brand"},
        {"label": "Items tracked", "value": len(rows), "note": "in this school's store",
         "tone": "blue"},
        {"label": "Out of stock", "value": len(out),
         "note": "cannot be issued today" if out else "nothing empty", "tone": "danger"},
        {"label": "Low stock", "value": len(low), "note": "at or below reorder level",
         "tone": "warning"},
        {"label": "Lowest cover", "value": f"{lowest['cover']} days" if lowest else "—",
         "note": lowest["item"].name if lowest else "no usage history", "tone": "warning"},
        {"label": "Spend this month", "value": money(spend),
         "note": f"since {month_start:%d %b}", "tone": "success"},
    ]


def _work_queue(school, now):
    """Everything waiting on the store desk today, newest pressure first."""
    rows = []

    for req in (KitchenRequisition.objects
                .filter(school=school, status="awaiting_approval")
                .prefetch_related("lines__item").order_by("created_at")[:4]):
        hours = max(int((now - req.created_at).total_seconds() // 3600), 0)
        rows.append({
            "tone": "warn",
            "title": f"{req.number} waiting for approval",
            "meta": (f"{req.get_meal_display()} · {req.date:%a %d %b} · "
                     f"{money(req.total_value)} at store prices · {hours}h"),
            "url": reverse("module_erp:kitchen_requisition_detail", args=[req.pk]),
            "action": "Review",
            "post_url": reverse("module_erp:kitchen_requisition_approve", args=[req.pk]),
            "post_label": "Approve",
        })

    for req in (KitchenRequisition.objects
                .filter(school=school, status="ready_to_issue")
                .order_by("decided_at")[:4]):
        rows.append({
            "tone": "info",
            "title": f"{req.number} approved and ready to issue",
            "meta": f"{req.get_meal_display()} · {req.date:%a %d %b} · {money(req.total_value)}",
            "url": reverse("module_erp:kitchen_requisition_detail", args=[req.pk]),
            "action": "Open",
            "post_url": reverse("module_erp:kitchen_requisition_issue", args=[req.pk]),
            "post_label": "Issue",
        })

    for po in (PurchaseOrder.objects
               .filter(school=school, status="approved")
               .select_related("supplier").order_by("expected_delivery")[:4]):
        when = po.expected_delivery
        rows.append({
            "tone": "info",
            "title": f"{po.po_number} approved, waiting for goods",
            "meta": (f"{po.supplier.name if po.supplier else 'No supplier'} · "
                     f"{(when.strftime('%a %d %b') if when else 'no delivery date set')}"),
            "url": reverse("module_erp:po_detail", args=[po.pk]),
            "action": "Open",
            "post_url": reverse("module_erp:po_receive", args=[po.pk]),
            "post_label": "Mark received",
        })

    for po in (PurchaseOrder.objects
               .filter(school=school, status="received")
               .select_related("supplier").order_by("-delivery_date")[:2]):
        rows.append({
            "tone": "danger",
            "title": f"{po.po_number} received but not booked into stock",
            "meta": ("Stock only changes when the delivery is counted in — "
                     "book it so the ledger matches the shelf."),
            "url": reverse("module_erp:po_detail", args=[po.pk]),
            "action": "Open",
            "post_url": reverse("module_erp:dashboard") + "?section=inventory&tab=stock-alerts",
            "post_label": "Open store",
        })

    for alert in (StockAlert.objects.filter(school=school, status="active")
                  .order_by("-created_at")[:4]):
        rows.append({
            "tone": "warn",
            "title": f"{alert.item_name} needs attention",
            "meta": f"{alert.get_alert_type_display()} · {alert.current_quantity} on hand "
                    f"against a reorder level of {alert.reorder_level}",
            "url": reverse("module_erp:dashboard") + "?section=inventory&tab=stock-alerts",
            "action": "Open",
            "post_url": reverse("module_erp:alert_acknowledge", args=[alert.pk]),
            "post_label": "Acknowledge",
        })
    return rows


def _attention(school, rows):
    """Short, actionable flags — never a wall of alerts."""
    out = []
    empty = [r for r in rows if r["status"] == "out"]
    if empty:
        names = ", ".join(r["item"].name for r in empty[:3])
        out.append({
            "tone": "danger",
            "title": f"{names} out of stock",
            "body": "Nothing on the shelf, so the next kitchen requisition cannot be issued.",
            "cta": "Reorder",
            "href": reverse("module_erp:store_dashboard") + "#reorder",
        })

    low = [r for r in rows if r["status"] == "low"]
    if low:
        names = ", ".join(r["item"].name for r in low[:3])
        out.append({
            "tone": "warning",
            "title": f"{names} at or below the reorder level",
            "body": f"{len(low)} item{'s' if len(low) != 1 else ''} will run out before the next delivery.",
            "cta": "Reorder",
            "href": reverse("module_erp:store_dashboard") + "#reorder",
        })

    # A price jump on the last purchase is a real budgeting signal.
    seen = set()
    for purchase in (StorePurchase.objects.filter(school=school)
                     .select_related("item").order_by("-date")[:120]):
        if purchase.item_id in seen:
            continue
        seen.add(purchase.item_id)
        current = purchase.item.unit_value or ZERO
        if not purchase.unit_cost or not current:
            continue
        change = (current - purchase.unit_cost) / purchase.unit_cost * 100
        if change >= 10:
            out.append({
                "tone": "warning",
                "title": f"{purchase.item.name} costs {change:.0f}% more than the last purchase",
                "body": f"Last bought at {money(purchase.unit_cost)} per unit; the store now values it at {money(current)}.",
                "cta": "Review",
                "href": reverse("store_dashboard") + "#purchaseForm",
            })
        if len(out) >= 4:
            break
    return out[:4]


def _issued_against_plan(school, today):
    """What was issued this week against what the menu said it would need.

    The plan is the week's menu recipes scaled to their portions — the same
    arithmetic the kitchen console uses, so a gap here means a wrong quantity
    or a wrong recipe, not a different definition of "plan".
    """
    start = today - timedelta(days=today.weekday())
    end = start + timedelta(days=6)
    plan = {}
    for entry in (KitchenMenu.objects.filter(school=school, date__gte=start, date__lte=end)
                  .select_related("recipe")):
        if not entry.recipe_id:
            continue
        portions = ((entry.expected_students or 0) + (entry.expected_staff or 0)
                    + (entry.boarders or 0))
        if portions <= 0:
            continue
        for ingredient in entry.recipe.ingredients.select_related("item"):
            plan[ingredient.item_id] = (
                plan.get(ingredient.item_id, ZERO)
                + ingredient.quantity_for(portions)
            )

    issued_rows = (StoreConsumption.objects
                   .filter(school=school, date__date__gte=start, date__date__lte=end)
                   .values("item_id").annotate(total=Sum("quantity")).order_by())
    issued = {r["item_id"]: r["total"] or ZERO for r in issued_rows}

    ids = set(plan) | set(issued)
    items = {i.id: i for i in StoreItem.objects.filter(school=school, id__in=ids)}
    rows = []
    for pk in ids:
        item = items.get(pk)
        if item is None:
            continue
        planned = plan.get(pk, ZERO)
        actual = issued.get(pk, ZERO)
        pct = None
        if planned > 0:
            pct = int((actual - planned) / planned * 100)
        rows.append({
            "item": item,
            "plan": item.qty_label(planned) if planned else "—",
            "issued": item.qty_label(actual) if actual else "—",
            "diff": pct,
            "tone": "danger" if (pct or 0) > 10 else ("info" if (pct or 0) < -10 else ""),
        })
    rows.sort(key=lambda r: abs(r["diff"] or 0), reverse=True)
    return {"label": f"{start:%d %b} – {end:%d %b}", "rows": rows[:6]}


def _movements(school, limit=6):
    events = []
    for p in (StorePurchase.objects.filter(school=school).select_related("item")
              .order_by("-date")[:limit]):
        events.append({
            "when": p.date, "icon": "＋", "tone": "in",
            "title": f"{p.item.name} {p.item.qty_label(p.quantity)} purchased · "
                     f"{money(p.quantity * p.unit_cost)}",
            "meta": f"{timezone.localtime(p.date):%a %H:%M}"
                    + (f" · {p.supplier}" if p.supplier else ""),
        })
    for c in (StoreConsumption.objects.filter(school=school).select_related("item", "recorded_by")
              .order_by("-date")[:limit]):
        events.append({
            "when": c.date, "icon": "－", "tone": "out",
            "title": f"{c.item.name} {c.item.qty_label(c.quantity)} issued to {c.get_used_for_display().lower()}",
            "meta": f"{timezone.localtime(c.date):%a %H:%M}"
                    + (f" · {c.recorded_by.get_full_name() or c.recorded_by.username}"
                       if c.recorded_by_id else ""),
        })
    for a in (StoreAdjustment.objects.filter(school=school).select_related("item")
              .order_by("-created_at")[:limit]):
        events.append({
            "when": a.created_at, "icon": "±", "tone": "adjust",
            "title": f"{a.item.name} adjusted {a.item.qty_label(a.quantity)} · {a.reason}",
            "meta": f"{timezone.localtime(a.created_at):%a %H:%M}",
        })
    events.sort(key=lambda e: e["when"], reverse=True)
    return events[:limit]


def _stock_health(rows, limit=6):
    """Days of cover per item, ordered worst first (the ones that need a PO)."""
    covered = [r for r in rows if r["cover"] is not None and r["cover"] < 10 ** 6]
    covered.sort(key=lambda r: r["cover"])
    health = covered[:limit]
    worst = max((r["cover"] for r in health), default=1) or 1
    for r in health:
        r["pct"] = max(min(int(r["cover"] / worst * 100), 100), 4)
    return health


def overview(school, today=None):
    """Every number the store overview prints, assembled from the live ledgers."""
    today = today or timezone.localdate()
    rows = stock_rows(school) if school else []
    low_or_out = [r for r in rows if r["status"] != "ok"]
    reorder = sorted(rows, key=lambda r: (r["status"] != "out", r["status"] != "low",
                                          -(r["suggest"] or ZERO)))
    return {
        "store_kpis": _kpis(school, rows, today) if school else [],
        "store_queue": _work_queue(school, timezone.now()) if school else [],
        "store_attention": _attention(school, rows) if school else [],
        "store_plan": _issued_against_plan(school, today) if school else {"label": "", "rows": []},
        "store_reorder_rows": [r for r in reorder if r["status"] != "ok"][:5],
        "store_low_count": len(low_or_out),
        "store_movements": _movements(school) if school else [],
        "store_health": _stock_health(rows),
    }


def workspace_groups(request):
    """The store desk as rows of the portal's ONE sidebar.

    Group 1 is the store manager's own desk (overview, ledger, issues); group 2
    is every ERP & Operations section with its sub-tabs, filtered to what this
    account may open so the sidebar never offers a locked door.
    """
    from results.views import has_perm_flag

    from .views import SECTION_PERM, SECTIONS, section_url

    user = request.user
    path = (request.path or "").rstrip("/")
    on_store_desk = path.endswith("/modules/erp/store")
    section = (request.GET.get("section") or "").strip()
    tab = (request.GET.get("tab") or "").strip()

    desk = [
        {"key": "store-overview", "label": "Store overview", "icon": "📦",
         "url": reverse("module_erp:store_dashboard"), "active": on_store_desk},
        {"key": "store-ledger", "label": "Stock ledger", "icon": "📒",
         "url": reverse("store_dashboard"), "active": False},
        {"key": "store-issues", "label": "Stock issues", "icon": "📤",
         "url": reverse("store_stock_issues"), "active": False},
    ]

    erp = []
    for row in SECTIONS:
        perm = SECTION_PERM.get(row["key"])
        if perm and not has_perm_flag(user, perm):
            continue
        if row["key"] == "overview":
            erp.append({"key": "erp-overview", "label": "ERP overview", "icon": "📊",
                        "url": section_url("overview"),
                        "active": section in ("", "overview") and not on_store_desk})
            continue
        erp.append({
            "key": f"erp-{row['key']}", "label": row["label"],
            "icon": SECTION_ICON.get(row["key"], "•"),
            "url": section_url(row["key"]),
            "active": section == row["key"] and not tab,
        })
        for key, label in row["tabs"]:
            erp.append({
                "key": f"erp-{row['key']}-{key}", "label": label, "icon": "·",
                "url": section_url(row["key"], key), "sub": True,
                "active": section == row["key"] and tab == key,
            })

    return [
        {"label": "Store desk", "items": desk, "open": True},
        {"label": "ERP & Operations", "items": erp, "open": True},
    ]
