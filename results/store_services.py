"""Stock arithmetic and the write paths for the school store.

There is exactly one place a consumption entry is recorded and exactly one
place an adjustment is recorded. Both re-read the item under
``select_for_update`` inside a database transaction, so two people recording
stock at the same moment cannot oversell it: the second request waits for the
first to commit and then validates against the new balance.

Existing rows are never rewritten here. A school fixes a bad record by posting
an explicit ``StoreAdjustment`` with a required reason, which is written to the
audit log.
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum

from .audit import EVENT_TYPE_UPDATE, log_event
from .models import (
    StoreAdjustment,
    StoreConsumption,
    StoreItem,
    StorePurchase,
    format_quantity,
)

ZERO = Decimal("0.00")


class StockError(Exception):
    """A stock entry the school must fix before it can be saved."""


def to_decimal(value):
    """Parse a posted number, rejecting blanks and nonsense."""
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise StockError("Enter a valid quantity.")


def _totals(model, school, item_id=None):
    qs = model.objects.filter(school=school)
    if item_id is not None:
        qs = qs.filter(item_id=item_id)
    return qs.aggregate(total=Sum("quantity"))["total"] or ZERO


def stock_totals(school, item_id=None):
    """Available stock per item in one grouped query per ledger.

    ``available = purchases + adjustments - consumption``.
    """
    purchased_qs = (StorePurchase.objects.filter(school=school)
                    .values("item_id").annotate(total=Sum("quantity")).order_by())
    consumed_qs = (StoreConsumption.objects.filter(school=school)
                   .values("item_id").annotate(total=Sum("quantity")).order_by())
    adjusted_qs = (StoreAdjustment.objects.filter(school=school)
                   .values("item_id").annotate(total=Sum("quantity")).order_by())

    purchased = {r["item_id"]: r["total"] or ZERO for r in purchased_qs}
    consumed = {r["item_id"]: r["total"] or ZERO for r in consumed_qs}
    adjusted = {r["item_id"]: r["total"] or ZERO for r in adjusted_qs}

    ids = set(purchased) | set(consumed) | set(adjusted)
    if item_id is not None:
        ids = {item_id}

    rows = {}
    for pk in ids:
        bought = Decimal(purchased.get(pk, 0))
        used = Decimal(consumed.get(pk, 0))
        fixed = Decimal(adjusted.get(pk, 0))
        rows[pk] = {
            "purchased": bought,
            "consumed": used,
            "adjusted": fixed,
            "available": bought + fixed - used,
        }
    return rows


def item_available(item):
    """The live balance for one item (recomputed from the ledgers)."""
    totals = stock_totals(item.school_id, item_id=item.pk)
    return totals.get(item.pk, {}).get("available", ZERO)


def record_consumption(*, school, item_id, quantity, used_for, notes="", user=None):
    """Record stock issued out of the store — the only consumption write path.

    Raises ``StockError`` for anything the store must not accept: a missing or
    foreign item, a fixed asset, a non-positive quantity, or an entry larger
    than the stock on hand.
    """
    qty = to_decimal(quantity)
    if qty <= 0:
        raise StockError("Enter a quantity greater than zero.")

    with transaction.atomic():
        item = (StoreItem.objects.select_for_update()
                .filter(pk=item_id, school=school).first())
        if item is None:
            raise StockError("That item is not in this school's store.")

        if not item.is_consumable:
            raise StockError(
                f"{item.name} is a fixed asset, so it cannot be consumed. "
                "Track it on the Assets tab."
            )

        available = item_available(item)
        if qty > available:
            raise StockError(
                f"Only {format_quantity(available, item.unit)} available "
                f"for {item.name}."
            )

        valid_used_for = {choice[0] for choice in
                          StoreConsumption._meta.get_field("used_for").choices}
        if used_for not in valid_used_for:
            raise StockError("Choose what the stock was used for.")

        return StoreConsumption.objects.create(
            school=school,
            item=item,
            quantity=qty,
            used_for=used_for,
            notes=notes or "",
            recorded_by=user if getattr(user, "is_authenticated", False) else None,
        )


def record_adjustment(*, school, item_id, quantity, reason, notes="", user=None):
    """Record a deliberate stock correction and audit it.

    Quantity may be positive (found stock / correction upwards) or negative
    (write-off / correction downwards). A reason is mandatory; the before and
    after balances are stored on the audit row.
    """
    qty = to_decimal(quantity)
    if qty == 0:
        raise StockError("An adjustment needs a non-zero quantity.")
    reason = (reason or "").strip()
    if not reason:
        raise StockError("A reason is required for every stock adjustment.")

    with transaction.atomic():
        item = (StoreItem.objects.select_for_update()
                .filter(pk=item_id, school=school).first())
        if item is None:
            raise StockError("That item is not in this school's store.")

        before = item_available(item)
        after = before + qty

        adjustment = StoreAdjustment.objects.create(
            school=school,
            item=item,
            quantity=qty,
            reason=reason[:255],
            notes=notes or "",
            created_by=user if getattr(user, "is_authenticated", False) else None,
        )

        log_event(
            user, school,
            f"Stock adjustment: {item.name} {adjustment.quantity_label()}",
            action_type=EVENT_TYPE_UPDATE,
            module="assets",
            model_name="StoreAdjustment",
            object_id=adjustment.pk,
            details=f"{reason} (available {before:g} → {after:g} {item.unit})",
            request=None,
            before={"available": str(before)},
            after={"available": str(after)},
        )
        return adjustment


def stock_issues(school):
    """Every record a school should correct, with the numbers behind it.

    Never changes the rows: this is the report a school works through and
    fixes one at a time with a reasoned Stock adjustment.
    """
    totals = stock_totals(school)
    items = StoreItem.objects.filter(school=school).order_by("name")

    negative = []
    fixed_asset_usage = []

    consumed_rows = (
        StoreConsumption.objects.filter(school=school, item__is_consumable=False)
        .values("item_id").annotate(total=Sum("quantity")).order_by()
    )
    consumed_map = {r["item_id"]: r["total"] or ZERO for r in consumed_rows}

    for item in items:
        row = totals.get(item.id, {})
        available = row.get("available", ZERO)
        if available < 0:
            negative.append({
                "item": item,
                "purchased": row.get("purchased", ZERO),
                "consumed": row.get("consumed", ZERO),
                "adjusted": row.get("adjusted", ZERO),
                "available": available,
            })
        if not item.is_consumable and consumed_map.get(item.id):
            fixed_asset_usage.append({
                "item": item,
                "consumed": consumed_map[item.id],
                "available": available,
            })

    return {
        "negative": negative,
        "fixed_asset_usage": fixed_asset_usage,
        "total": len(negative) + len(fixed_asset_usage),
    }
