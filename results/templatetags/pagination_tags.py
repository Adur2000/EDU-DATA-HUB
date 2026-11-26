"""Ten-per-page pagination for data-heavy cards (accountant dashboard).

Pagination happens on the server: the view keeps building the same context it
always has, and this tag slices each table's queryset/list with Django's
Paginator. Only ten rows reach the HTML, so a school with thousands of
students renders the same size page as a small one.

Each table gets its own ``p_<key>`` query parameter; the pager keeps every
other GET value (tab, term, year, filters), so paging never loses the current
view.
"""

from django import template
from django.core.paginator import Paginator
from django.http import QueryDict

register = template.Library()

PER_PAGE = 10


@register.simple_tag(takes_context=True)
def paginate(context, items, key, per_page=PER_PAGE):
    """Return the requested page of ``items`` for the table named ``key``."""
    request = context.get("request")
    try:
        number = int(request.GET.get(f"p_{key}", 1)) if request else 1
    except (TypeError, ValueError):
        number = 1
    return Paginator(items, per_page).get_page(number)


@register.simple_tag(takes_context=True)
def pager_url(context, key, number, tab=None):
    """URL for another page of ``key``, preserving tab/filters.

    ``tab`` is the panel that owns the table: every tab is rendered at once,
    so the pager cannot rely on the tab that was active when the page loaded.
    """
    request = context.get("request")
    params = request.GET.copy() if request else QueryDict(mutable=True)
    params[f"p_{key}"] = number
    target_tab = tab or context.get("active_tab")
    if target_tab:
        params["tab"] = target_tab
    return "?" + params.urlencode()
