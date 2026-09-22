from django import template
from urllib.parse import urlencode

register = template.Library()


@register.filter
def get_item(dictionary, key):
    """Safely get a value from a dictionary by key."""
    if isinstance(dictionary, dict):
        return dictionary.get(key)
    return None


@register.simple_tag
def page_url(request, param, number):
    """URL for page `number` of the paginated table identified by `param`,
    preserving every other query parameter (filters, other tables' pages)."""
    qs = request.GET.copy()
    try:
        number = int(number)
    except (TypeError, ValueError):
        number = 1
    if number <= 1:
        qs.pop(param, None)
    else:
        qs[param] = number
    encoded = qs.urlencode()
    return request.path + ("?" + encoded if encoded else "")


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
