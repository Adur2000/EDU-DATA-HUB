from django import template

register = template.Library()

@register.filter
def get_item(dictionary, key):
    """Safely get a value from a dictionary by key."""
    if isinstance(dictionary, dict):
        return dictionary.get(key)
    return None


@register.filter
def attr(obj, name):
    """Attribute/field lookup on a model instance (None-safe)."""
    try:
        return getattr(obj, str(name), None)
    except Exception:
        return None


@register.filter
def in_list(value, the_list):
    """Membership test: {{ x|in_list:some_list }}."""
    try:
        return value in the_list
    except TypeError:
        return False


@register.filter
def sign(value):
    """Format an integer with an explicit sign, e.g. +5 / -3 / 0."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return value
    return f"{value:+d}"
