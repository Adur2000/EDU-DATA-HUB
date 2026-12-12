"""Small helpers for the Control Tower sidebar."""
from django import template

from ..models import Issue

register = template.Library()


@register.simple_tag
def open_issue_count():
    """How many reports still need an answer (the sidebar badge)."""
    try:
        return Issue.objects.filter(status__in=Issue.OPEN_STATUSES).count()
    except Exception:
        return 0
