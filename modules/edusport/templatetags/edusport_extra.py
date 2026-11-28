"""Small presentation filters for the competition screens."""
from django import template

from modules.sports.registry import rules_for

register = template.Library()


@register.filter
def sport_icon(code):
    return rules_for(code)["icon"]


@register.filter
def sport_name(code):
    return rules_for(code)["name"]


@register.filter
def result_tone(status):
    return {
        "approved": "green",
        "submitted": "warn",
        "disputed": "danger",
        "scheduled": "",
    }.get(status, "")
