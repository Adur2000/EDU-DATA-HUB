"""
Audit + presence middleware.

One AuditLog row per meaningful authenticated request (all roles, including
parents and students). `results.audit.log_request` does the heavy lifting;
SystemEvent is kept writing for legacy pages that read it, but the duplicate
class that used to shadow AuditMiddleware is gone.
"""
from django.utils.cache import patch_vary_headers
from django.utils.timezone import now as _now

from .models import SystemEvent
from .models import ActiveSession
from . import audit
from . import feature_access


class FeatureAccessCacheMiddleware:
    """Read a school's feature/plan row once per request, not once per call.

    The sidebar, the module locks, the Elections entry and the tuition
    entitlement all need the same row; the teacher dashboard used to fetch it
    nine times in one page load. The cache is reset at the end of the request,
    so CEO edits apply on the next page load.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = feature_access.start_cache()
        try:
            return self.get_response(request)
        finally:
            feature_access.reset_cache(token)


class NoStoreHTMLMiddleware:
    """Never let a browser or CDN reuse an authenticated HTML page.

    A restored/edge-cached page carries the CSRF token from the moment it was
    generated. After a login (or another tab's login) that token no longer
    matches the cookie, which produces "CSRF token from POST incorrect" on
    mobile browsers that keep pages in their back-forward cache. Static files
    keep their long cache; only HTML is marked no-store.
    """

    LOGIN_PATHS = ('/login', '/portal/login', '/tuition/login')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            is_html = response.get('Content-Type', '').split(';')[0].strip() == 'text/html'
            user = getattr(request, 'user', None)
            needs_fresh = (user is not None and user.is_authenticated) or \
                (request.path or '').startswith(self.LOGIN_PATHS)
            if is_html and needs_fresh:
                # Preserve a stricter header already set by the view.
                if 'no-store' not in response.get('Cache-Control', ''):
                    response['Cache-Control'] = 'no-store, max-age=0'
                patch_vary_headers(response, ('Cookie',))
        except Exception:
            pass
        return response


class AuditMiddleware:
    """Unified audit: who did what, per school, across every sidebar module."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            audit.log_request(request, response)
        except Exception:
            pass  # auditing must never break a request
        return response


class SystemEventMiddleware:
    """Legacy POST/PUT/DELETE stream (kept for historical continuity)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False) \
                and request.method in ("POST", "PUT", "DELETE") \
                and not request.path.startswith(audit._SKIP_PATH_PREFIXES):
            try:
                SystemEvent.objects.create(
                    school=getattr(user, "school", None),
                    user=user,
                    event_type=request.method,
                    model_name="HTTP_ACTION",
                    description=request.path,
                    ip_address=request.META.get("REMOTE_ADDR"),
                )
            except Exception:
                pass
        return response


class ActiveUserMiddleware:
    """Record the live presence heartbeat for every signed-in session."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            session_key = request.session.session_key
            if session_key:
                try:
                    path = request.path or ""
                    if path in ("/account-management/live/",
                                "/activity-log/live/"):
                        # Presence polls keep the heartbeat fresh but must not
                        # overwrite the page the person is actually viewing.
                        ActiveSession.objects.filter(
                            user=user, session_key=session_key,
                        ).update(last_activity=_now(), is_online=True)
                        return response
                    module = audit.module_for_request(request) or ""
                    # UPDATE first, CREATE only for the first hit of a new
                    # session: update_or_create() costs a SELECT + UPDATE on
                    # every single authenticated page load.
                    fields = {
                        "last_activity": _now(),
                        "is_online": True,
                        "module": module[:40],
                        "path": path[:255],
                        "ip_address": request.META.get("REMOTE_ADDR"),
                    }
                    if not ActiveSession.objects.filter(
                        user=user, session_key=session_key,
                    ).update(**fields):
                        ActiveSession.objects.create(
                            user=user, session_key=session_key, **fields,
                        )
                except Exception:
                    pass
        return response


class PreviewCookieMiddleware:
    """Rewrite the CSRF cookie on every response in an embedded preview.

    A browser may already hold a ``SameSite=Lax`` csrftoken from an earlier
    visit. Django only re-sets the cookie when the token changes, so that old
    cookie would keep being rejected by the cross-site preview iframe. Marking
    the cookie for update makes every response emit it with the configured
    (``SameSite=None; Secure``) attributes, without changing its name.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings

        if str(getattr(settings, "CSRF_COOKIE_SAMESITE", "")).lower() == "none":
            request.META["CSRF_COOKIE_NEEDS_UPDATE"] = True
        return self.get_response(request)
