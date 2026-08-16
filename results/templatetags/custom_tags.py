from django import template

register = template.Library()

@register.filter
def get_item(dictionary, key):
    """Safely get a value from a dictionary by key."""
    if isinstance(dictionary, dict):
        return dictionary.get(key)
    return None

@register.filter
def get_item(dictionary, key):
    return dictionary.get(key)
