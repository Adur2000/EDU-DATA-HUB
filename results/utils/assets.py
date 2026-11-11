"""Shared asset figures for the ERP & Operations module.

The old Asset Management dashboard summed ``Asset.current_value`` while the
ERP dashboard summed ``purchase_cost`` — two different "total asset value"
numbers for the same school. Everything now goes through this module so the
figure is identical on the overview, the asset register and the KPI cards.
"""
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Sum


def format_kes(value, decimals=0):
    """1234567 -> 'KES 1,234,567' (one money format across the module)."""
    try:
        amount = Decimal(str(value if value is not None else 0))
    except (InvalidOperation, TypeError, ValueError):
        amount = Decimal("0")
    if decimals:
        return f"KES {amount:,.{decimals}f}"
    return f"KES {amount:,.0f}"


def asset_queryset(school):
    from results.models import Asset

    return Asset.objects.filter(school=school) if school is not None else Asset.objects.all()


def asset_totals(school):
    """One canonical snapshot of a school's asset base."""
    qs = asset_queryset(school)
    totals = qs.aggregate(
        count=Count("id"),
        purchase=Sum("purchase_cost"),
        value=Sum("current_value"),
    )
    by_status = {
        row["status"]: row["n"]
        for row in qs.order_by().values("status").annotate(n=Count("id"))
    }
    return {
        "count": totals["count"] or 0,
        "available": by_status.get("available", 0),
        "assigned": by_status.get("assigned", 0),
        "maintenance": by_status.get("under_maintenance", 0),
        "retired": by_status.get("retired", 0),
        "purchase_cost": totals["purchase"] or Decimal("0"),
        "current_value": totals["value"] or Decimal("0"),
    }


def asset_value_by_category(school, limit=6):
    """Current value grouped by category, biggest first, with bar widths."""
    rows = (
        asset_queryset(school)
        .order_by()
        .values("category")
        .annotate(value=Sum("current_value"), n=Count("id"))
        .order_by("-value")
    )
    labels = dict(asset_queryset(school).model.CATEGORY_CHOICES)
    rows = list(rows)[:limit]
    peak = max((row["value"] or 0 for row in rows), default=0)
    return [
        {
            "label": labels.get(row["category"], row["category"]),
            "value": row["value"] or 0,
            "count": row["n"],
            "pct": round(100 * float(row["value"] or 0) / float(peak)) if peak else 0,
        }
        for row in rows
    ]
