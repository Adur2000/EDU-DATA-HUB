"""Kitchen console: the numbers and the write paths for menu → requisition → store.

The kitchen is the store's biggest customer, so nothing here keeps its own
stock. A requisition becomes ordinary ``StoreConsumption`` rows through
``results.store_services.record_consumption``; the store's ledger stays the one
source of truth and two people issuing stock at once cannot oversell it.

Costs are always quantity × the item's current unit value, the same figure the
store reports, so the kitchen dashboard and the store dashboard can never
disagree.
"""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone

from results.models import (
    Attendance,
    StoreConsumption,
    StoreItem,
    Student,
    Term,
)

from .headcount import dining_headcount
from results.store_services import (
    StockError,
    item_available,
    record_consumption,
    stock_totals,
)

from .models import (
    KitchenApprovalSetting,
    KitchenBudget,
    KitchenMealService,
    KitchenMenu,
    KitchenRecipe,
    KitchenRecipeIngredient,
    KitchenRequisition,
    KitchenRequisitionLine,
    KitchenWasteLog,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
)

ZERO = Decimal("0.00")
OPEN_STATUSES = ("awaiting_approval", "ready_to_issue")

#: A single requisition above this value needs a school admin to approve it.
APPROVAL_LIMIT = Decimal("20000")


class KitchenError(Exception):
    """A kitchen action the school must fix before it can be saved."""


def to_decimal(value, label="quantity"):
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise KitchenError(f"Enter a valid {label}.")


def to_int(value, default=0):
    try:
        return max(int(str(value).strip() or default), 0)
    except (TypeError, ValueError):
        return default


def money(value):
    return f"KES {value:,.0f}"


def week_bounds(day=None):
    """Monday → Sunday of the week containing ``day`` (ISO weeks)."""
    day = day or timezone.localdate()
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def current_term(school):
    today = timezone.localdate()
    return (
        Term.objects.filter(school=school, start_date__lte=today, end_date__gte=today).first()
        or Term.objects.filter(school=school).order_by("-start_date").first()
    )


def consumption_value(entries):
    return sum((e.quantity * (e.item.unit_value or ZERO) for e in entries), ZERO)


# ─── Read side ──────────────────────────────────────────────────────────────

def kitchen_items(school):
    return list(StoreItem.objects.filter(school=school, category="kitchen").order_by("name"))


def kitchen_rows(school):
    """Kitchen stock rows: available against the reorder level."""
    items = kitchen_items(school)
    totals = stock_totals(school) if school else {}
    rows = []
    for item in items:
        row = totals.get(item.id, {})
        available = row.get("available", ZERO)
        reorder = item.reorder_level or ZERO
        target = reorder if reorder else max(row.get("purchased", ZERO), available)
        pct = 0
        if target:
            pct = int(min(max(available / target * 100, 0), 100))
        elif available > 0:
            pct = 100
        if available < 0:
            status = "negative"
        elif available == 0:
            status = "out"
        elif reorder and available <= reorder:
            status = "low"
        else:
            status = "ok"
        rows.append({
            "item": item,
            "available": available,
            "available_display": item.qty_label(available),
            "target": target,
            "target_display": item.qty_label(target),
            "pct": pct,
            "status": status,
            "value": max(available, ZERO) * (item.unit_value or ZERO),
        })
    return rows


def today_menu(school, day):
    return list(
        KitchenMenu.objects.filter(school=school, date=day)
        .select_related("recipe")
        .order_by("meal")
    )


def week_menu(school, day=None):
    monday, sunday = week_bounds(day)
    return list(
        KitchenMenu.objects.filter(school=school, date__range=(monday, sunday))
        .select_related("recipe")
        .order_by("date", "meal")
    )


def week_ingredients(menus):
    """Ingredient lines the week's planned dishes need, grouped by store item.

    A dish without a recipe contributes nothing: the kitchen has not told us
    what it is made of, so guessing numbers would be worse than showing none.
    """
    needed = {}
    for entry in menus:
        if not entry.recipe_id:
            continue
        portions = entry.expected_portions or entry.recipe.base_portions
        for line in entry.recipe.ingredients.select_related("item"):
            qty = line.quantity_for(portions)
            row = needed.setdefault(line.item_id, {
                "item": line.item, "quantity": ZERO, "dishes": [],
            })
            row["quantity"] += qty
            row["dishes"].append(entry.dish)
    return list(needed.values())


def open_requisitions(school):
    return (KitchenRequisition.objects.filter(school=school, status__in=OPEN_STATUSES)
            .select_related("menu", "requested_by").prefetch_related("lines__item"))


def requisition_lines_detail(requisition, totals=None):
    """Per-line stock position used by the detail page and the approval form."""
    school = requisition.school
    totals = totals if totals is not None else stock_totals(school)
    rows = []
    for line in requisition.lines.select_related("item").all():
        available = totals.get(line.item_id, {}).get("available", ZERO)
        qty = line.quantity
        shortfall = qty - available if qty > available else ZERO
        rows.append({
            "line": line,
            "item": line.item,
            "available": available,
            "available_display": line.item.qty_label(available),
            "requested_display": line.item.qty_label(line.requested_qty),
            "approved_display": line.item.qty_label(line.approved_qty),
            "value": qty * (line.item.unit_value or ZERO),
            "shortfall": shortfall,
            "shortfall_display": line.item.qty_label(shortfall),
            "status": "out" if available <= 0 else ("short" if shortfall else "ok"),
        })
    return rows


def meals_between(school, start, end):
    return KitchenMealService.objects.filter(school=school, date__range=(start, end))


def week_meal_chart(school, day=None):
    """Mon–Sun served counts for the chart on Today and Reports."""
    monday, sunday = week_bounds(day)
    served = {}
    for row in meals_between(school, monday, sunday):
        entry = served.setdefault(row.date, {"students": 0, "staff": 0, "boarders": 0})
        entry["students"] += row.students
        entry["staff"] += row.staff
        entry["boarders"] += row.boarders
    rows = []
    peak = 0
    for offset in range(7):
        date = monday + timedelta(days=offset)
        entry = served.get(date, {"students": 0, "staff": 0, "boarders": 0})
        total = entry["students"] + entry["staff"] + entry["boarders"]
        peak = max(peak, entry["students"] + entry["staff"])
        rows.append({"date": date, "label": date.strftime("%a"), **entry, "total": total})
    for row in rows:
        row["pct"] = int(row["total"] / peak * 100) if peak else 0
        # Chart heights are percentages of the busiest day, so a school of any
        # size gets the same readable bars instead of pixel counts.
        row["students_pct"] = int(row["students"] / peak * 100) if peak else 0
        row["staff_pct"] = int(row["staff"] / peak * 100) if peak else 0
    return rows


def today_cost(school, day):
    """Food issued today and what it cost per person actually fed."""
    entries = (StoreConsumption.objects
               .filter(school=school, item__category="kitchen", date__date=day)
               .select_related("item"))
    entries = list(entries)
    value = consumption_value(entries)
    served = sum(m.total_served for m in meals_between(school, day, day))
    return {
        "entries": entries,
        "value": value,
        "value_display": money(value),
        "served": served,
        "per_person": (value / served) if served else ZERO,
        "per_person_display": money(value / served) if served else "—",
    }


def term_cost(school, day=None):
    term = current_term(school)
    day = day or timezone.localdate()
    if term and term.start_date and term.end_date:
        start, end = term.start_date, term.end_date
    else:
        start = day.replace(day=1)
        end = day
    entries = list(
        StoreConsumption.objects
        .filter(school=school, item__category="kitchen", date__date__range=(start, end))
        .select_related("item")
    )
    spent = consumption_value(entries)
    budget = None
    if term:
        budget = KitchenBudget.objects.filter(
            school=school,
            academic_year=str(term.start_date.year if term.start_date else day.year),
            term=term.name,
        ).first()
    pct = 0
    if budget and budget.amount:
        pct = int(min(spent / budget.amount * 100, 100))
    return {
        "term": term,
        "start": start,
        "end": end,
        "spent": spent,
        "spent_display": money(spent),
        "budget": budget,
        "budget_display": money(budget.amount) if budget else "—",
        "pct": pct,
    }


def needs_attention(school, day):
    """Things the kitchen must act on today, in the order they hurt most."""
    attention = []
    totals = stock_totals(school)
    menus = today_menu(school, day) + list(
        KitchenMenu.objects.filter(school=school, date=day + timedelta(days=1))
    )

    seen = set()
    for entry in menus:
        if not entry.recipe_id:
            continue
        portions = entry.expected_portions or entry.recipe.base_portions
        for line in entry.recipe.ingredients.select_related("item"):
            if line.item_id in seen:
                continue
            available = totals.get(line.item_id, {}).get("available", ZERO)
            needed = line.quantity_for(portions)
            if available >= needed:
                continue
            seen.add(line.item_id)
            attention.append({
                "kind": "stock",
                "title": f"{line.item.name} is short for {entry.get_meal_display()}",
                "detail": (
                    f"{line.item.qty_label(available)} in stock, "
                    f"{line.item.qty_label(needed)} needed for {entry.dish}."
                ),
                "severity": "danger" if available <= 0 else "warning",
                "action_label": "Request purchase",
                "action_url": f"?section=kitchen&tab=requisitions&new=1&menu={entry.pk}",
            })

    stale = timezone.now() - timedelta(hours=3)
    for req in open_requisitions(school):
        if req.status == "awaiting_approval" and req.created_at <= stale:
            attention.append({
                "kind": "approval",
                "title": f"{req.number} has waited over 3 hours for approval",
                "detail": f"{req.get_meal_display()} · {req.date:%a, %d %b} · {money(req.total_value)}",
                "severity": "warning",
                "action_label": "Review",
                "action_url": reverse(
                    "module_erp:kitchen_requisition_detail", args=[req.pk]),
            })
    return attention


def kitchen_overview(school, day=None):
    """Everything the kitchen tabs render, in one place."""
    day = day or timezone.localdate()
    rows = kitchen_rows(school)
    menu_today = today_menu(school, day)
    meals_today = list(meals_between(school, day, day))
    services = {m.meal: m for m in meals_today}
    lunch = services.get("lunch")
    staff_today = sum(m.staff for m in meals_today)
    students_today = sum(m.students + m.boarders for m in meals_today)
    awaiting = open_requisitions(school).filter(status="awaiting_approval")
    menus_week = week_menu(school, day)
    needed = week_ingredients(menus_week)
    totals = stock_totals(school)
    short_week = 0
    for row in needed:
        available = totals.get(row["item"].id, {}).get("available", ZERO)
        if available < row["quantity"]:
            short_week += 1
    cost = today_cost(school, day)
    term = term_cost(school, day)

    stock_watch = []
    for row in needed:
        available = totals.get(row["item"].id, {}).get("available", ZERO)
        target = row["quantity"] or row["item"].reorder_level or ZERO
        pct = int(min(max(available / target * 100, 0), 100)) if target else 0
        stock_watch.append({
            "item": row["item"],
            "available_display": row["item"].qty_label(available),
            "needed_display": row["item"].qty_label(row["quantity"]),
            "pct": pct,
            "status": ("out" if available <= 0 else
                       "low" if available < row["quantity"] else "ok"),
        })
    stock_watch.sort(key=lambda r: (r["status"] == "ok", r["pct"]))

    return {
        "day": day,
        "rows": rows,
        "out_count": len([r for r in rows if r["status"] in ("out", "negative")]),
        "low_count": len([r for r in rows if r["status"] == "low"]),
        "stock_value": sum((r["value"] for r in rows), ZERO),
        "menu_today": menu_today,
        "meals_today": meals_today,
        "meals_today_total": sum(m.total_served for m in meals_today),
        "lunch_students": (lunch.students + lunch.boarders) if lunch else 0,
        "staff_meals": staff_today,
        "students_today": students_today,
        "awaiting": awaiting,
        "awaiting_count": awaiting.count(),
        "short_week": short_week,
        "cost": cost,
        "term": term,
        "needs_attention": needs_attention(school, day),
        "requisitions": list(
            KitchenRequisition.objects.filter(school=school)
            .select_related("menu", "requested_by")
            .prefetch_related("lines__item")[:6]
        ),
        "week_chart": week_meal_chart(school, day),
        "stock_watch": stock_watch[:6],
    }


def requisition_detail(requisition):
    totals = stock_totals(requisition.school)
    lines = requisition_lines_detail(requisition, totals)
    return {
        "requisition": requisition,
        "lines": lines,
        "short_lines": [row for row in lines if row["shortfall"] > 0],
        "total_value": sum((row["value"] for row in lines), ZERO),
        "total_value_display": money(sum((row["value"] for row in lines), ZERO)),
        "totals": totals,
    }


# ─── Write side ─────────────────────────────────────────────────────────────

def log_meals(*, school, date, meal, students, staff, boarders, notes="", user=None):
    """Upsert the served counts for one meal — one row per day and meal."""
    service, _created = KitchenMealService.objects.update_or_create(
        school=school, date=date, meal=meal,
        defaults={
            "students": to_int(students),
            "staff": to_int(staff),
            "boarders": to_int(boarders),
            "notes": (notes or "")[:255],
            "recorded_by": user,
        },
    )
    return service


def plan_menu(*, school, date, meal, dish, students, staff, boarders, user=None):
    """Plan one dish, defaulting the diner counts to the live headcount.

    A chef should not have to retype boarders and staff every morning: when a
    count is left blank the day's register/roster figure is used, so the
    portions the store is asked for match the people actually in school.
    """
    dish = (dish or "").strip()
    if not dish:
        raise KitchenError("Enter the dish the kitchen will cook.")
    counts = dining_headcount(school, date)
    entry, _created = KitchenMenu.objects.update_or_create(
        school=school, date=date, meal=meal,
        defaults={
            "dish": dish[:200],
            "expected_students": to_int(students) or counts["day_scholars"],
            "expected_staff": (to_int(staff)
                               or counts["teachers"] + counts["support_staff"]),
            "boarders": to_int(boarders) or counts["boarders"],
            "created_by": user,
        },
    )
    return entry


def set_menu_status(*, school, entry_id, status):
    if status not in dict(KitchenMenu.STATUS_CHOICES):
        raise KitchenError("Unknown menu status.")
    entry = KitchenMenu.objects.filter(school=school, pk=entry_id).first()
    if entry is None:
        raise KitchenError("That menu entry is not in this school.")
    entry.status = status
    if status == "served" and not entry.served_portions:
        entry.served_portions = entry.expected_portions
    entry.save(update_fields=["status", "served_portions"])
    return entry


def create_recipe(*, school, name, meal_type, base_portions, ingredients, user=None):
    """Create a recipe and its ingredient lines.

    ``ingredients`` is a list of ``(item_id, quantity)``; blank rows are skipped
    so the form can offer a few empty rows without complaining.
    """
    name = (name or "").strip()
    if not name:
        raise KitchenError("Give the recipe a name.")
    portions = to_int(base_portions)
    if portions <= 0:
        raise KitchenError("Base portions must be greater than zero.")
    if meal_type not in dict(KitchenRecipe.MEAL_CHOICES):
        raise KitchenError("Choose a meal for the recipe.")

    cleaned = []
    for item_id, quantity in ingredients:
        if not item_id:
            continue
        qty = to_decimal(quantity or "", "quantity")
        if qty <= 0:
            raise KitchenError("Every ingredient needs a quantity greater than zero.")
        item = StoreItem.objects.filter(pk=item_id, school=school).first()
        if item is None:
            raise KitchenError("That ingredient is not in this school's store.")
        cleaned.append((item, qty))
    if not cleaned:
        raise KitchenError("Add at least one ingredient.")

    with transaction.atomic():
        recipe, _created = KitchenRecipe.objects.update_or_create(
            school=school, name=name[:200],
            defaults={"meal_type": meal_type, "base_portions": portions,
                      "created_by": user},
        )
        KitchenRecipeIngredient.objects.filter(recipe=recipe).delete()
        for item, qty in cleaned:
            KitchenRecipeIngredient.objects.create(recipe=recipe, item=item, quantity=qty)
    return recipe


def create_requisition(*, school, user, date, meal, note="", menu=None, lines=None):
    """Request ingredients for one meal.

    ``lines`` is a list of ``(item_id, quantity, note)``. When a menu entry is
    supplied and no lines are posted, the quantities are generated from its
    recipe scaled to the expected portions — the "Generated from the lunch
    menu" path.
    """
    menu = menu or KitchenMenu.objects.filter(school=school, date=date, meal=meal).first()
    rows = []
    for item_id, quantity, line_note in (lines or []):
        if not item_id:
            continue
        rows.append((item_id, quantity, line_note))
    if not rows and menu is not None and menu.recipe_id:
        # The menu's own counts first; when nobody typed them, the live
        # headcount (boarders, day scholars, teachers, support staff) — never
        # a bare recipe base that ignores who is in school.
        portions = (menu.expected_portions
                    or dining_headcount(school, date)["total"]
                    or menu.recipe.base_portions)
        for line in menu.recipe.ingredients.select_related("item"):
            rows.append((line.item_id, line.quantity_for(portions), ""))
    if not rows:
        raise KitchenError(
            "This requisition has no ingredients. Pick a menu dish with a recipe, "
            "or add the items by hand."
        )

    with transaction.atomic():
        requisition = KitchenRequisition.objects.create(
            school=school,
            number=KitchenRequisition.next_number(school),
            menu=menu,
            date=date,
            meal=meal,
            note=(note or "")[:2000],
            requested_by=user,
        )
        seen = set()
        for item_id, quantity, line_note in rows:
            item = StoreItem.objects.filter(pk=item_id, school=school).first()
            if item is None:
                raise KitchenError("One of those items is not in this school's store.")
            if item.pk in seen:
                continue
            seen.add(item.pk)
            qty = to_decimal(quantity, "quantity")
            if qty <= 0:
                raise KitchenError(f"Enter a quantity for {item.name}.")
            KitchenRequisitionLine.objects.create(
                requisition=requisition, item=item, requested_qty=qty,
                note=(line_note or "")[:255],
            )
    return requisition


def _requisition_for(school, pk):
    req = (KitchenRequisition.objects.filter(school=school, pk=pk)
           .select_related("menu", "requested_by").first())
    if req is None:
        raise KitchenError("That requisition is not in this school.")
    return req


# ─── Approval routing ───────────────────────────────────────────────────────
# The school admin decides whose desk kitchen requisitions land on. With no
# one assigned the console keeps its default (any ERP user below the limit);
# once approvers are named, only those people and the school admins may approve.

def is_school_admin(user):
    return bool(
        getattr(user, "is_superuser", False)
        or getattr(user, "role", "") in ("admin", "ceo", "super_admin")
    )


def approval_setting(school):
    if school is None:
        return None
    return (KitchenApprovalSetting.objects.filter(school=school)
            .prefetch_related("approvers").first())


def approvers_for(school):
    """The users the school admin has put in charge of approving."""
    setting = approval_setting(school)
    return list(setting.approvers.all()) if setting else []


def assigned_approver_ids(school):
    setting = approval_setting(school)
    return set(setting.approvers.values_list("id", flat=True)) if setting else set()


def approver_options(school):
    """School users who could be handed requisition approval."""
    if school is None:
        return []
    from django.contrib.auth import get_user_model
    return list(
        get_user_model().objects.filter(school=school, is_active=True)
        .exclude(role__in=("student", "parent"))
        .order_by("first_name", "last_name", "username")
    )


def set_approvers(*, school, user, user_ids):
    """Replace the approver list for a school (school admin only)."""
    if not is_school_admin(user):
        raise KitchenError("Only a school admin can choose who approves requisitions.")
    from django.contrib.auth import get_user_model
    setting, _created = KitchenApprovalSetting.objects.get_or_create(school=school)
    valid = get_user_model().objects.filter(
        school=school, is_active=True, pk__in=[pk for pk in user_ids if pk]
    )
    setting.approvers.set(valid)
    return setting


def _can_approve(user, requisition):
    """School admins approve any value; everyone else below the threshold.

    When the school admin has assigned approvers, the desk is narrowed to
    those people: an unassigned ERP user can read the requisition but cannot
    approve it. This mirrors the panel on the detail page ("School admin
    approves above KES 20,000 and sees all costs").
    """
    if is_school_admin(user):
        return True
    # The chef asks; the store decides. Approval stays with the store manager
    # and the school admin so one person never both requests and approves.
    from results.portal import is_school_chef
    if is_school_chef(user):
        return False
    # The store manager runs the store desk: they approve the kitchen's
    # requests and then issue them. A named-approver list adds desks; it is
    # never a reason to lock the store manager out of their own console.
    from results.portal import is_store_manager
    if is_store_manager(user):
        return True
    approver_ids = assigned_approver_ids(requisition.school)
    if approver_ids and getattr(user, "pk", None) not in approver_ids:
        return False
    if requisition.total_value <= APPROVAL_LIMIT:
        return True
    return False


def approve_requisition(*, school, user, pk, approved=None, note=""):
    """Approve with the store's quantities, never above the stock on hand.

    ``approved`` maps line id → quantity. Missing lines keep their requested
    quantity. Approval does not move stock; issuing does.
    """
    with transaction.atomic():
        req = _requisition_for(school, pk)
        if req.status not in ("awaiting_approval", "changes_requested", "ready_to_issue"):
            raise KitchenError(f"{req.number} is already {req.get_status_display().lower()}.")
        if not _can_approve(user, req):
            approver_ids = assigned_approver_ids(school)
            if approver_ids and getattr(user, "pk", None) not in approver_ids:
                raise KitchenError(
                    f"{req.number} is waiting for the approvers your school admin "
                    "named. Ask them to approve it, or to add you as an approver."
                )
            raise KitchenError(
                f"{req.number} is above KES {APPROVAL_LIMIT:,.0f}; a school admin must approve it."
            )
        totals = stock_totals(school)
        for line in req.lines.select_related("item"):
            available = totals.get(line.item_id, {}).get("available", ZERO)
            raw = (approved or {}).get(str(line.pk), approved.get(line.pk) if approved else None)
            qty = line.requested_qty if raw in (None, "") else to_decimal(raw, "approved quantity")
            if qty < 0:
                raise KitchenError("Approved quantities cannot be negative.")
            if qty > available:
                raise KitchenError(
                    f"{line.item.name}: approving {line.item.qty_label(qty)} exceeds "
                    f"the {line.item.qty_label(available)} in the store. "
                    "Reduce it, or start a purchase request for the shortfall."
                )
            line.approved_qty = qty
            line.save(update_fields=["approved_qty"])
        req.status = "ready_to_issue"
        req.decided_by = user
        req.decided_at = timezone.now()
        req.decision_note = (note or "")[:255]
        req.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
    return req


def request_changes(*, school, user, pk, note=""):
    with transaction.atomic():
        req = _requisition_for(school, pk)
        if req.status not in ("awaiting_approval", "ready_to_issue", "changes_requested"):
            raise KitchenError(f"{req.number} can no longer be changed.")
        req.status = "changes_requested"
        req.decided_by = user
        req.decided_at = timezone.now()
        req.decision_note = (note or "The store asked for changes.")[:255]
        req.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
    return req


def reject_requisition(*, school, user, pk, note=""):
    with transaction.atomic():
        req = _requisition_for(school, pk)
        if req.status in ("received", "closed", "rejected"):
            raise KitchenError(f"{req.number} is already {req.get_status_display().lower()}.")
        req.status = "rejected"
        req.decided_by = user
        req.decided_at = timezone.now()
        req.decision_note = (note or "Rejected by the store.")[:255]
        req.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
    return req


def _can_issue(user, requisition):
    """Issuing is the store's handover, never the kitchen's own move.

    The person who asked for the ingredients must not also walk them out of
    the store: the store manager, a school admin, or ERP staff trusted with
    the store (``can_manage_assets``) hand the stock over.
    """
    if is_school_admin(user):
        return True
    from results.portal import is_school_chef, is_store_manager
    if is_school_chef(user):
        return False
    if is_store_manager(user):
        return True
    try:
        from results.views import has_perm_flag
        return has_perm_flag(user, "can_manage_assets")
    except Exception:
        return False


def issue_requisition(*, school, user, pk):
    """Issue an approved requisition into the kitchen.

    Every line goes through ``record_consumption`` inside one transaction, so a
    line that no longer has enough stock rolls the whole issue back and the
    kitchen gets a clear message instead of a half-issued requisition.
    """
    with transaction.atomic():
        req = _requisition_for(school, pk)
        if not _can_issue(user, req):
            raise KitchenError(
                f"Only the store can issue {req.number}. Ask the store manager "
                "to hand the items over."
            )
        if req.status == "awaiting_approval":
            raise KitchenError(f"Approve {req.number} before issuing it.")
        if req.status not in ("ready_to_issue",):
            raise KitchenError(f"{req.number} is already {req.get_status_display().lower()}.")
        for line in req.lines.select_related("item"):
            # A line approved at zero is a deliberate "do not issue this";
            # there is nothing to take out of the store for it.
            if not line.quantity or line.quantity <= 0:
                continue
            try:
                record_consumption(
                    school=school,
                    item_id=line.item_id,
                    quantity=line.quantity,
                    used_for="FOOD",
                    notes=f"{req.number} — {req.get_meal_display()} · {req.date:%d %b}",
                    user=user,
                )
            except StockError as exc:
                raise KitchenError(str(exc))
        req.status = "received"
        req.issued_by = user
        req.issued_at = timezone.now()
        req.received_at = req.issued_at
        req.save(update_fields=["status", "issued_by", "issued_at", "received_at"])
    return req


def close_requisition(*, school, user, pk):
    with transaction.atomic():
        req = _requisition_for(school, pk)
        if req.status != "received":
            raise KitchenError("Only a received requisition can be closed.")
        req.status = "closed"
        req.closed_at = timezone.now()
        req.save(update_fields=["status", "closed_at"])
    return req


def start_purchase_request(*, school, user, pk):
    """Turn the shortfall into a draft purchase order for the store.

    Only the quantity the store cannot cover is ordered, at the item's current
    unit value, so the buyer sees exactly what is missing.
    """
    with transaction.atomic():
        req = _requisition_for(school, pk)
        if req.purchase_order_id:
            return req.purchase_order
        totals = stock_totals(school)
        short = []
        for line in req.lines.select_related("item"):
            available = totals.get(line.item_id, {}).get("available", ZERO)
            gap = line.quantity - available
            if gap > 0:
                short.append((line.item, gap))
        if not short:
            raise KitchenError("Nothing is short — every line fits in the store.")
        supplier = (Supplier.objects.filter(school=school, category="food", is_active=True).first()
                    or Supplier.objects.filter(school=school, is_active=True).first())
        order = PurchaseOrder.objects.create(
            school=school,
            supplier=supplier,
            status="draft",
            notes=f"Shortfall for kitchen requisition {req.number} ({req.date:%d %b %Y}).",
            created_by=user,
        )
        for item, qty in short:
            PurchaseOrderItem.objects.create(
                order=order,
                item_name=item.name,
                description=f"Kitchen shortfall for {req.number}",
                quantity_ordered=max(int(qty), 1),
                unit=item.unit,
                unit_price=item.unit_value or ZERO,
            )
        req.purchase_order = order
        req.save(update_fields=["purchase_order"])
    return order


def log_waste(*, school, user, date, item_id=None, description="", quantity, unit, reason,
              notes=""):
    qty = to_decimal(quantity, "wasted quantity")
    if qty <= 0:
        raise KitchenError("Enter a wasted quantity greater than zero.")
    if reason not in dict(KitchenWasteLog.REASON_CHOICES):
        raise KitchenError("Choose why the food was wasted.")
    item = None
    value = ZERO
    if item_id:
        item = StoreItem.objects.filter(pk=item_id, school=school).first()
        if item is None:
            raise KitchenError("That item is not in this school's store.")
        unit = item.unit
        value = qty * (item.unit_value or ZERO)
    if not item and not (description or "").strip():
        raise KitchenError("Say what was wasted, or pick a stock item.")
    return KitchenWasteLog.objects.create(
        school=school,
        date=date,
        item=item,
        description=(description or "")[:200],
        quantity=qty,
        unit=(unit or "kg")[:20],
        reason=reason,
        estimated_value=value,
        notes=(notes or "")[:255],
        recorded_by=user,
    )


def set_budget(*, school, academic_year, term, amount):
    if not term:
        raise KitchenError("Enter the term the budget covers.")
    value = to_decimal(amount or "0", "budget")
    if value < 0:
        raise KitchenError("The budget cannot be negative.")
    budget, _created = KitchenBudget.objects.update_or_create(
        school=school, academic_year=str(academic_year)[:9], term=str(term)[:20],
        defaults={"amount": value},
    )
    return budget


def waste_summary(school, start, end):
    rows = list(
        KitchenWasteLog.objects.filter(school=school, date__range=(start, end))
        .select_related("item")
    )
    value = sum((row.estimated_value for row in rows), ZERO)
    issued = consumption_value(list(
        StoreConsumption.objects.filter(
            school=school, item__category="kitchen", date__date__range=(start, end),
        ).select_related("item")
    ))
    pct = (value / issued * 100) if issued else ZERO
    return {
        "rows": rows,
        "value": value,
        "value_display": money(value),
        "issued": issued,
        "pct": pct,
        "pct_display": f"{pct:.1f}%",
    }


def reports_context(school, day=None):
    day = day or timezone.localdate()
    monday, sunday = week_bounds(day)
    term = term_cost(school, day)
    waste = waste_summary(school, term["start"], term["end"])
    meals = list(meals_between(school, term["start"], term["end"]))
    served = sum(m.total_served for m in meals)
    food_cost = term["spent"]
    top_items = (
        StoreConsumption.objects
        .filter(school=school, item__category="kitchen",
                date__date__range=(term["start"], term["end"]))
        .values("item__name", "item__unit")
        .annotate(total_qty=Sum("quantity"))
        .order_by("-total_qty")[:8]
    )
    return {
        "day": day,
        "week_start": monday,
        "week_end": sunday,
        "term": term,
        "waste": waste,
        "served": served,
        "food_cost": food_cost,
        "cost_per_meal": (food_cost / served) if served else ZERO,
        "top_items": top_items,
        "week_chart": week_meal_chart(school, day),
        "meals": KitchenMealService.objects.filter(school=school).order_by("-date", "meal")[:30],
    }


def service_board(menus):
    """Today's dishes in the three columns the kitchen actually works in.

    Planned → start cooking → preparing → mark served. The cards are the same
    ``KitchenMenu`` rows the planner writes, so the board and the menu can
    never disagree about what is on today.
    """
    board = {"planned": [], "preparing": [], "served": []}
    for entry in menus:
        board.setdefault(entry.status if entry.status in board else "planned", []).append(entry)
    return board


def dish_readiness(school, menus):
    """Per dish: how much of its recipe the store can cover right now.

    A dish is ready when every ingredient it needs is in stock; anything else
    is a gap the chef can turn into a requisition. Dishes without a recipe say
    so instead of guessing quantities.
    """
    totals = stock_totals(school)
    rows = []
    for entry in menus:
        recipe = getattr(entry, "recipe", None)
        if recipe is None:
            rows.append({
                "entry": entry, "known": False, "ready": 0, "total": 0,
                "status": "unknown",
                "note": "No recipe linked yet",
            })
            continue
        portions = entry.expected_portions or recipe.base_portions
        ready = total = 0
        gaps = []
        for line in recipe.ingredients.select_related("item"):
            total += 1
            need = line.quantity_for(portions)
            available = totals.get(line.item_id, {}).get("available", ZERO)
            if available >= need:
                ready += 1
            else:
                missing = (need - available) if available > 0 else need
                gaps.append({"item": line.item,
                             "missing_display": line.item.qty_label(missing)})
        if not total:
            status = "unknown"
        elif ready == total:
            status = "ok"
        elif ready == 0:
            status = "out"
        else:
            status = "low"
        rows.append({
            "entry": entry, "known": True, "ready": ready, "total": total,
            "status": status, "gaps": gaps[:2],
            "note": f"{ready} of {total} ready" if total else "Recipe has no ingredients yet",
        })
    return rows


def tomorrow_forecast(school, day=None):
    """Tomorrow's lunch, estimated from live school data (not a guess).

    Every diner group comes from the school's own records via
    ``headcount.dining_headcount``: boarders and day scholars are split by
    ``Student.student_type`` with today's registers overlaid once they are
    marked, teachers come from today's teacher attendance (else the roster) and
    support staff from the staff register. The menu's planned counts are shown
    beside that estimate so a chef can see what still needs adjusting; they are
    never the source of the number.
    """
    day = day or timezone.localdate()
    tomorrow = day + timedelta(days=1)
    menus = today_menu(school, tomorrow)
    lunch = [m for m in menus if m.meal == "lunch"]
    source = lunch or menus
    planned = sum(m.expected_portions for m in source)
    counts = dining_headcount(school, day)
    portions = counts["total"] or planned
    cost = today_cost(school, day)
    per_head = cost["per_person"]
    return {
        "date": tomorrow,
        # Headline groups (and the register/roster provenance flags).
        **counts,
        # Kept for callers/templates that used the old shape.
        "present": counts["day_scholars"],
        "enrolled": counts["enrolled_day_scholars"],
        "planned": planned,
        "portions": portions,
        "value": (portions * per_head).quantize(Decimal("0.01")),
        "value_display": money(portions * per_head) if portions else "—",
        "has_menu": bool(source),
    }


def kitchen_context(request, school, tab):
    """Template context for the seven kitchen tabs.

    One place decides what each tab needs, so the view stays a router and the
    template only renders. ``school`` is always the caller's tenant.
    """
    from django.utils.dateparse import parse_date

    day = parse_date((request.GET.get("date") or "").strip()) or timezone.localdate()
    overview = kitchen_overview(school, day)
    week = week_menu(school, day)
    monday, sunday = week_bounds(day)

    ctx = {
        "kitchen": overview,
        "kitchen_day": day,
        "kitchen_tab_name": tab,
        "kitchen_items": kitchen_items(school),
        "kitchen_week": week,
        "kitchen_week_start": monday,
        "kitchen_week_end": sunday,
        "meal_choices": KitchenRecipe.MEAL_CHOICES,
        "menu_statuses": KitchenMenu.STATUS_CHOICES,
        "waste_reasons": KitchenWasteLog.REASON_CHOICES,
        "requisition_statuses": KitchenRequisition.STATUS_CHOICES,
        "approval_limit": APPROVAL_LIMIT,
        "is_school_admin": bool(
            getattr(request.user, "is_superuser", False)
            or getattr(request.user, "role", "") in ("admin", "ceo", "super_admin")
        ),
        "erp_tab_badges": {"requisitions": overview["awaiting_count"]},
    }
    # The Today tab is the chef's console: a live service board, whether the
    # store can cover today's dishes, and tomorrow's forecast.
    ctx["service_board"] = service_board(overview["menu_today"])
    ctx["readiness"] = (dish_readiness(school, overview["menu_today"])
                        if tab == "today" else [])
    ctx["forecast"] = tomorrow_forecast(school, day) if tab == "today" else None
    gaps = len([r for r in ctx["readiness"] if r["status"] in ("low", "out")])
    ctx["readiness_summary"] = {"gaps": gaps, "ok": gaps == 0}

    ctx["kitchen_kpis"] = [
        {"label": "Meals today", "value": overview["meals_today_total"],
         "note": f"of {sum(m.expected_portions for m in overview['menu_today']) or '—'} planned",
         "tone": "brand"},
        {"label": "Students (lunch)", "value": overview["lunch_students"],
         "note": "students and boarders served", "tone": "blue"},
        {"label": "Staff meals", "value": overview["staff_meals"],
         "note": "served today", "tone": "success"},
        {"label": "Awaiting approval", "value": overview["awaiting_count"],
         "note": "requisitions", "tone": "warning"},
        {"label": "Short for this week", "value": overview["short_week"],
         "note": "ingredients", "tone": "danger"},
        {"label": "Cost / student today", "value": overview["cost"]["per_person_display"],
         "note": "issued food value", "tone": "brand"},
    ]

    requested_open = str(request.GET.get("open") or "").strip()
    if requested_open.isdigit():
        open_req = KitchenRequisition.objects.filter(
            school=school, pk=int(requested_open)
        ).select_related("menu", "requested_by").first()
        if open_req:
            ctx["open_requisition"] = requisition_detail(open_req)

    if tab == "menu":
        upcoming = (KitchenMenu.objects.filter(school=school, date__gt=day)
                    .select_related("recipe").order_by("date", "meal")[:30])
        ctx["kitchen_upcoming"] = upcoming
    elif tab == "requisitions":
        status = (request.GET.get("status") or "").strip()
        rows = (KitchenRequisition.objects.filter(school=school)
                .select_related("menu", "requested_by").prefetch_related("lines__item"))
        if status in dict(KitchenRequisition.STATUS_CHOICES):
            rows = rows.filter(status=status)
        ctx["kitchen_requisitions"] = list(rows[:60])
        ctx["requisition_filter"] = status
        # The approver's own queue, independent of the filter above: these are
        # the requisitions actually waiting on a decision right now.
        waiting = (KitchenRequisition.objects.filter(
            school=school, status="awaiting_approval")
            .select_related("menu", "requested_by").prefetch_related("lines__item")
            .order_by("created_at"))
        ctx["awaiting_requisitions"] = [
            {"requisition": req, "can_approve": _can_approve(request.user, req),
             "over_limit": req.total_value > APPROVAL_LIMIT}
            for req in waiting[:20]
        ]
        ctx["approvers"] = approvers_for(school)
        ctx["approver_options"] = approver_options(school)
        ctx["can_assign_approvers"] = is_school_admin(request.user)
        ctx["assigned_approver_ids"] = assigned_approver_ids(school)
    elif tab == "meals":
        ctx["kitchen_meals"] = list(
            KitchenMealService.objects.filter(school=school).select_related("recorded_by")[:60]
        )
        ctx["meal_today"] = {m.meal: m for m in overview["meals_today"]}
    elif tab == "recipes":
        ctx["kitchen_recipes"] = list(
            KitchenRecipe.objects.filter(school=school).prefetch_related("ingredients__item")
        )
    elif tab == "waste":
        ctx["kitchen_waste"] = list(
            KitchenWasteLog.objects.filter(school=school).select_related("item")[:60]
        )
        ctx["waste_totals"] = waste_summary(school, monday, sunday)
    elif tab == "reports":
        ctx["kitchen_reports"] = reports_context(school, day)

    # Which modal the header buttons asked for (?open=meals, ?new=1 …).
    modal = (request.GET.get("open") or "").strip()
    if modal in ("meals", "menu", "recipe", "waste", "budget"):
        ctx["kitchen_modal"] = modal
    elif request.GET.get("new"):
        ctx["kitchen_modal"] = "requisition"
    return ctx
