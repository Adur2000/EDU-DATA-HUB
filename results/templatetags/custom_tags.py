from django import template
from urllib.parse import urlencode

register = template.Library()


@register.filter
def data_uri(filefield):
    """Inline an ImageField as a data URI so it always renders.

    Uploaded avatars and logos live under MEDIA_ROOT, which is not served on
    every deployment (protected media answers 404 outside DEBUG). Inlining
    the bytes keeps the header, tables and PDFs showing the real picture
    instead of a broken-image icon.
    """
    import base64
    import os

    if not filefield:
        return ""
    try:
        if not filefield.storage.exists(filefield.name):
            return ""
        with filefield.open("rb") as handle:
            payload = handle.read()
    except (ValueError, OSError, AttributeError):
        return ""
    suffix = os.path.splitext(filefield.name)[1].lower()
    mime = {
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }.get(suffix, "image/jpeg")
    return f"data:{mime};base64," + base64.b64encode(payload).decode()


@register.filter
def media_url(filefield):
    """URL for an ImageField/FileField only when the file really exists.

    A record can point at a file that is no longer in storage (an ephemeral
    disk, a restored database, a pruned volume). ``.url`` still returns a
    path in that case, which the browser renders as a broken image. Returning
    "" lets the template fall back to its placeholder instead.
    """
    if not filefield:
        return ""
    try:
        if not filefield.storage.exists(filefield.name):
            return ""
        return filefield.url
    except (ValueError, OSError, AttributeError, NotImplementedError):
        return ""


@register.filter
def news_cover_url(article):
    """URL that streams a news story's picture, or "" when there is none.

    The picture is served by the News Centre itself, not by the shared
    ``/media/`` route, so a proxy or a cached 404 on that route can never
    leave a published story without its image.
    """
    import os

    field = getattr(article, "featured_image", None)
    pk = getattr(article, "pk", None)
    if not field or not pk:
        return ""
    try:
        if not field.storage.exists(field.name):
            return ""
    except (ValueError, OSError, AttributeError, NotImplementedError):
        return ""
    from django.urls import reverse

    url = reverse("module_communication:news_cover", args=[pk])
    # A replaced picture keeps the story's URL, so stamp the file time on it
    # and the browser fetches the new picture instead of the old one.
    import hashlib

    try:
        stamp = int(os.path.getmtime(field.storage.path(field.name)))
    except (NotImplementedError, ValueError, OSError, AttributeError):
        # A bucket file has no local time; its name is unique per upload.
        stamp = int(hashlib.md5(field.name.encode("utf-8")).hexdigest()[:8], 16)
    return f"{url}?v={stamp}"


@register.filter
def user_avatar(user):
    """Data URI for a user's picture, whichever model holds the upload.

    Kept for PDFs and print views, which cannot fetch an extra resource.
    HTML pages use ``user_avatar_url`` so the browser caches the picture once
    instead of carrying a base64 copy of it in every response.
    """
    from results.avatars import avatar_bytes
    found = avatar_bytes(user)
    if not found:
        return ""
    import base64
    payload, mime = found
    return f"data:{mime};base64," + base64.b64encode(payload).decode()


@register.filter
def user_avatar_url(user):
    """Cacheable URL for the user's picture, or "" when there is none."""
    from results.avatars import avatar_field, avatar_version
    if not user or not avatar_field(user):
        return ""
    from django.urls import reverse
    # The version changes with the file: browsers can cache the picture hard,
    # and a new upload (or a different signed-in account) gets a new URL.
    version = avatar_version(user)
    url = reverse("my_avatar")
    return f"{url}?v={version}" if version else url


@register.filter
def person_avatar_url(user):
    """Cacheable URL for *this* person's picture, or "" when there is none.

    ``user_avatar_url`` always streams the signed-in user, which is right for
    a header but wrong for a list of other accounts: every row used to show
    the viewer's face, or nothing when the viewer had no photo. This one
    names the person in the URL.
    """
    from results.avatars import person_avatar_url as _url_for
    return _url_for(user) or ""


@register.filter
def display_name(user):
    """The name to greet a user by, never an empty string.

    Order: account first/last name, then the staff record name, then the
    login handle (capitalised) so a header never reads like a raw username.
    """
    if not user:
        return ""
    full = ""
    get_full_name = getattr(user, "get_full_name", None)
    if callable(get_full_name):
        full = (get_full_name() or "").strip()
    if full:
        return full
    # The profile and staff rows were already loaded by the header avatar's
    # single select_related query; ask that copy instead of two fresh SELECTs.
    from results.avatars import user_with_records
    person = user_with_records(user)
    for relation in ("staff_record", "userprofile"):
        try:
            obj = getattr(person, relation)
        except Exception:
            continue
        for field in ("name", "full_name"):
            value = (getattr(obj, field, "") or "").strip()
            if value:
                return value
    handle = (getattr(user, "username", "") or "").strip()
    return handle.capitalize() if handle.islower() else handle


@register.filter
def get_item(dictionary, key):
    """Safely get a value from a dictionary by key."""
    if isinstance(dictionary, dict):
        return dictionary.get(key)
    return None


@register.simple_tag
def level_shares(counts):
    """Performance-band shares that always add up to 100%.

    ``counts`` is the ``pl_counts.items()`` sequence: band -> number of
    results in that band. Shares are each band's count over the TOTAL results
    (not the student count), rounded with the largest-remainder method so the
    printed percentages sum to exactly 100 while staying proportional.

    Returns ``{"rows": [{"level", "count", "pct", "width"}], "total": N}``;
    ``rows`` is empty when there are no results (the template then shows its
    empty state instead of dividing by zero).
    """
    items = list(counts or ())
    total = sum(int(count or 0) for _level, count in items)
    if total <= 0:
        return {"rows": [], "total": 0}

    raw = [(level, int(count or 0), (int(count or 0) * 1000) / total)
           for level, count in items]
    floors = [(level, count, int(value // 10), value % 10)
              for level, count, value in raw]
    shortfall = 100 - sum(row[2] for row in floors)
    order = sorted(range(len(floors)), key=lambda i: floors[i][3], reverse=True)
    pcts = [row[2] for row in floors]
    for i in order[:shortfall]:
        pcts[i] += 1

    return {
        "rows": [
            {"level": level, "count": count, "pct": pct, "width": pct}
            for (level, count, _floor, _rem), pct in zip(floors, pcts)
        ],
        "total": total,
    }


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
