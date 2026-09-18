from django import template

register = template.Library()

@register.filter
def get_item(dictionary, key):
    """Safely get a value from a dictionary by key."""
    if isinstance(dictionary, dict):
        return dictionary.get(key)
    return None


@register.filter
def sign(value):
    """Format an integer with an explicit sign, e.g. +5 / -3 / 0."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return value
    return f"{value:+d}"
