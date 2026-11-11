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
