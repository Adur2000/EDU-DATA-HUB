"""Template tags for the payments module."""
from django import template

register = template.Library()


@register.simple_tag
def payment_status_class(status):
    return {
        "processing": "pay-row--processing",
        "success": "pay-row--success",
        "failed": "pay-row--failed",
    }.get(status, "")
