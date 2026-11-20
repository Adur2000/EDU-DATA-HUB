"""One read of a school's feature/plan row per request.

The portal sidebar, the module locks, the Elections entry and the Tuition
entitlement all ask the same row (``SchoolFeatureAccess``) about the signed-in
user's school. Without a cache the teacher dashboard alone read it nine times
and re-fetched the school itself twice, which is a large share of that page's
queries on a database over the network.

The cache is per request only: a contextvar started and reset by
``results.middleware.FeatureAccessCacheMiddleware``. A CEO edit therefore
applies on the very next page load, and a test that updates a flag can never
see a stale copy from an earlier test.
"""

from contextvars import ContextVar

_cache = ContextVar("school_feature_access_cache", default=None)


def start_cache():
    """Begin a fresh per-request cache; pass the token to ``reset_cache``."""
    return _cache.set({})


def reset_cache(token):
    try:
        _cache.reset(token)
    except (ValueError, LookupError):
        # Used outside the context that created it (e.g. a stray thread).
        _cache.set(None)


def _store():
    """The current request's dict, or None outside a request.

    Outside a request (management command, shell, tests calling functions
    directly) nothing is cached: there is no boundary that would ever clear
    it, and a stale plan row there would silently outlive the edit that
    changed it.
    """
    return _cache.get()


def access_row(school):
    """The ``SchoolFeatureAccess`` row for a school, or None when it has none.

    A missing row means every module is enabled, which every consumer already
    assumes via ``getattr(row, feature, True)``.
    """
    school_id = getattr(school, "pk", None)
    if not school_id:
        return None
    store = _store()
    if store is not None and school_id in store:
        return store[school_id]
    from .models import SchoolFeatureAccess

    row = SchoolFeatureAccess.objects.filter(school_id=school_id).first()
    if store is not None:
        store[school_id] = row
    return row


def feature_enabled(school, key, default=True):
    """``True`` unless the school's row explicitly switches ``key`` off."""
    row = access_row(school)
    if row is None:
        return default
    return bool(getattr(row, key, default))


def cached_entitlement(school, builder):
    """Memoise a per-school computation (e.g. tuition entitlement) per request."""
    school_id = getattr(school, "pk", None)
    if not school_id:
        return builder(school)
    store = _store()
    if store is None:
        return builder(school)
    key = ("entitlement", school_id)
    if key not in store:
        store[key] = builder(school)
    return store[key]
