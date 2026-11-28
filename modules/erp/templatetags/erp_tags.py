"""Template helpers for ERP & Operations (money formatting + status tones)."""
from django import template

from results.utils.assets import format_kes

register = template.Library()


@register.filter
def kes(value, decimals=0):
    """{{ asset.purchase_cost|kes }} -> 'KES 96,000' (one money format)."""
    try:
        decimals = int(decimals)
    except (TypeError, ValueError):
        decimals = 0
    return format_kes(value, decimals)


@register.filter
def status_tone(status):
    """Asset status -> pill tone class."""
    return {
        "available": "success",
        "assigned": "blue",
        "under_maintenance": "warning",
        "retired": "grey",
    }.get(status, "grey")


@register.filter
def po_tone(status):
    """Purchase-order status -> pill tone class."""
    return {
        "draft": "grey",
        "submitted": "warning",
        "approved": "blue",
        "received": "success",
        "cancelled": "grey",
    }.get(status, "grey")


@register.filter
def dict_get(mapping, key):
    """{{ counts|dict_get:tab_key }} — a safe lookup in a plain dict."""
    if not hasattr(mapping, "get"):
        return None
    return mapping.get(key)


@register.filter
def req_tone(status):
    """Kitchen requisition status -> pill tone class."""
    return {
        "awaiting_approval": "warning",
        "ready_to_issue": "blue",
        "received": "success",
        "closed": "grey",
        "changes_requested": "warning",
        "rejected": "danger",
    }.get(status, "grey")


@register.filter
def meal_icon(meal):
    return {
        "breakfast": "☕", "lunch": "🍛", "supper": "🍲", "snack": "🍎",
    }.get(meal, "🍽️")
