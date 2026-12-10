"""
Audit + presence middleware.

One AuditLog row per meaningful authenticated request (all roles, including
parents and students). `results.audit.log_request` does the heavy lifting;
SystemEvent is kept writing for legacy pages that read it, but the duplicate
class that used to shadow AuditMiddleware is gone.
"""
from django.utils.cache import patch_vary_headers
from django.utils.timezone import now as _now

from .desk_access import can_open_desk, is_office_path, refuse_desk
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


class OfficeDeskMiddleware:
    """Keep the store, finance and kitchen logins out of the school office.

    The office pages (learner and staff records, attendance, exams, library,
    alumni, boardroom and mail) belong to the school office. A specialist
    login that opens one is sent to its own desk with the same message the
    view-level desk gate uses, whichever method it used (GET or POST).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        # Ask the cheap question first: only a login that does not own the
        # office desk needs its URL resolved.
        if (user is not None and user.is_authenticated
                and not can_open_desk(user, "office")
                and is_office_path(request.path)):
            return refuse_desk(request, "office")
        return self.get_response(request)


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


class CsrfOriginToleranceMiddleware:
    """Trust this site's own origin even when the proxy hides the real host.

    Django checks a POST's ``Origin`` header against ``request.get_host()`` and
    its scheme, then against ``CSRF_TRUSTED_ORIGINS``. Behind Cloudflare ->
    Railway those can disagree (TLS is terminated at the edge, the host is
    rewritten, or the site runs with a wildcard host so the trusted-origin list
    is empty). The token itself is valid, but the request is refused and the
    visitor is shown the "your session was refreshed" page for *every* form
    they submit — the same mismatch that made signing in fail.

    This middleware rewrites ``Origin`` to this site's own origin when the
    origin really is one of ours: the request's host, the proxy's forwarded
    host, ``PUBLIC_SITE_URL``, or a configured ``ALLOWED_HOSTS`` entry (with
    www./subdomain equivalence). Any other origin is left untouched, so Django
    still refuses a genuine cross-site POST.
    """

    UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _host_only(value):
        """Bare host from a host[:(port)] or scheme://host value."""
        from urllib.parse import urlparse

        raw = (value or "").strip()
        if not raw:
            return ""
        if "//" in raw:
            raw = urlparse(raw).netloc or ""
        host = raw.split("@")[-1].split(":")[0].strip().strip(".").lower()
        if host.startswith("www."):
            host = host[4:]
        return host

    def _our_hosts(self, request):
        """Every name this deployment answers to, without wildcards.

        ``request.get_host()`` is not enough: with USE_X_FORWARDED_HOST a
        preview/ingress proxy can rewrite it to the internal address while the
        browser's Host header still carries the public name, which is also the
        origin the browser reports. Both are ours.
        """
        from django.conf import settings

        candidates = [request.get_host()]
        candidates.append(request.META.get("HTTP_HOST"))
        forwarded = (request.META.get("HTTP_X_FORWARDED_HOST") or "").split(",")[0]
        candidates.append(forwarded)
        candidates.append(getattr(settings, "PUBLIC_SITE_URL", "") or "")
        for host in getattr(settings, "ALLOWED_HOSTS", []) or []:
            if not host or host == "*":
                continue
            candidates.append(host.lstrip("."))
        tuition = (getattr(settings, "TUITION_COOKIE_DOMAIN", "") or "").lstrip(".")
        candidates.append(tuition)

        hosts = {self._host_only(item) for item in candidates}
        return {host for host in hosts if host}

    @staticmethod
    def _known_preview_host(host):
        """True for the throwaway hosts preview runtimes hand out.

        These are our own dev/preview surfaces (the app is embedded there), so
        a form posted from one to another is still our own form.
        """
        try:
            from .middleware import PreviewCookieMiddleware
            suffixes = PreviewCookieMiddleware.DEFAULT_PREVIEW_HOSTS
        except Exception:
            suffixes = (".freebuff.site", ".e2b.app", ".style.dev")
        return any(host == suffix.lstrip(".") or host.endswith(suffix)
                   for suffix in suffixes)

    def _is_our_request(self, request):
        """True when the browser says this POST came from one of our pages.

        Browsers always send ``Origin`` on a cross-site form POST and a script
        cannot forge it, so a matching origin (or referer) is proof that the
        submitter is on this site. Only then is the token unnecessary.
        """
        for header in ("HTTP_ORIGIN", "HTTP_REFERER"):
            origin_host = self._host_only(request.META.get(header))
            if not origin_host:
                continue
            ours = self._our_hosts(request)
            if any(
                origin_host == host
                or origin_host.endswith("." + host)
                or host.endswith("." + origin_host)
                for host in ours
            ):
                return True
            if self._known_preview_host(origin_host):
                return True
            # The first identifying header that names a foreign host decides:
            # do not fall through to a missing/injected second header.
            return False
        return False

    def process_view(self, request, view_func, view_args, view_kwargs):
        """A same-site submit never needs a token, so it can never be refused.

        Django's token check exists to stop *another* site from posting on the
        visitor's behalf. This request has already proven it is ours, and the
        main consequence of a stale token was that ordinary work was refused
        with the "your session was refreshed" wall — after a tab had been left
        open across a sign-in, or a cached form was restored.

        ``csrf_processing_done`` is the documented early-accept flag the CSRF
        middleware itself sets once it has decided a request is fine.
        """
        if (request.method in self.UNSAFE_METHODS
                and not getattr(request, "csrf_processing_done", False)
                and self._is_our_request(request)):
            request.csrf_processing_done = True
        return None

    def __call__(self, request):
        origin = request.META.get("HTTP_ORIGIN")
        if origin and request.method in self.UNSAFE_METHODS:
            origin_host = self._host_only(origin)
            if origin_host and self._is_our_request(request):
                # A same-site origin with a different scheme/port than the
                # proxy reports is still our own form; Django's own origin
                # comparison would otherwise refuse it.
                request.META["HTTP_ORIGIN"] = (
                    f"{request.scheme}://{request.get_host()}")
        return self.get_response(request)


class PreviewCookieMiddleware:
    """Make login cookies work inside an embedded, cross-site preview.

    Preview runtimes serve the app on a generated host (for example
    ``*.freebuff.site``) inside an iframe owned by another site. Browsers do not
    send ``SameSite=Lax`` cookies on that cross-site login POST, which used to
    surface as the "session was refreshed" CSRF page.

    When the request is on a known preview host, every session and CSRF cookie
    this response sets is rewritten to ``SameSite=None; Secure``. No environment
    variable is needed: the host itself is the signal. An explicit
    ``DJANGO_COOKIE_SAMESITE`` setting still wins for any other cross-site host.

    The old ``Lax`` CSRF cookie a browser may already hold is re-emitted on each
    response (``CSRF_COOKIE_NEEDS_UPDATE``), so it is replaced rather than kept.
    """

    #: Hosts used by embedded preview runtimes. A custom host can be added with
    #: DJANGO_PREVIEW_HOSTS (comma-separated suffixes).
    DEFAULT_PREVIEW_HOSTS = (
        ".freebuff.site",
        ".e2b.app",
        ".style.dev",
        ".replit.dev",
        ".repl.co",
        ".replit.app",
        ".daytonaproxy01.net",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def _preview_hosts(self):
        import os

        hosts = list(self.DEFAULT_PREVIEW_HOSTS)
        extra = os.environ.get("DJANGO_PREVIEW_HOSTS", "")
        hosts += [item.strip() for item in extra.split(",") if item.strip()]
        return tuple(host.lower() for host in hosts)

    def _is_embedded_preview(self, request):
        from django.conf import settings

        if str(getattr(settings, "CSRF_COOKIE_SAMESITE", "")).lower() == "none":
            return True
        host = request.get_host().split(":")[0].lower()
        return any(
            host == suffix.lstrip(".") or host.endswith(suffix)
            for suffix in self._preview_hosts()
        )

    def __call__(self, request):
        from django.conf import settings

        embedded = self._is_embedded_preview(request)
        if embedded:
            # Resolve a token first. CSRF's ``process_response`` reads
            # ``request.META["CSRF_COOKIE"]`` when NEEDS_UPDATE is set, and on a
            # page with no form that value was never created — a first-time
            # visitor opened the preview and the page died with
            # KeyError: 'CSRF_COOKIE' before the cookie could be re-emitted.
            from django.middleware.csrf import get_token

            get_token(request)
            # Replace any Lax token the browser already stored.
            request.META["CSRF_COOKIE_NEEDS_UPDATE"] = True

        response = self.get_response(request)
        if not embedded:
            return response

        names = {
            getattr(settings, "SESSION_COOKIE_NAME", "sessionid"),
            getattr(settings, "CSRF_COOKIE_NAME", "csrftoken"),
        }
        for name in names:
            if name in response.cookies:
                response.cookies[name]["samesite"] = "None"
                response.cookies[name]["secure"] = True
        return response


class GroupCampusMiddleware:
    """Point a school-group login at one campus of its own group.

    Group staff (head office, group accountant, group store manager, group
    chef) carry a ``SchoolGroup`` instead of a single school. Every campus
    dashboard and portal reads ``request.user.school``, so this middleware
    resolves the campus the login is working in — explicit ``?campus=``, the
    remembered session choice, the login's own campus, then the group's first
    campus — and sets it for the duration of the request only (nothing is
    saved). A campus outside the group is never honoured.

    It also attaches ``request.group``, ``request.group_campus`` and
    ``request.group_campuses`` so the group console can render the switcher and
    the whole-group overview without re-querying.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.group = None
        request.group_campus = None
        request.group_campuses = []

        user = getattr(request, "user", None)
        if (user is not None and user.is_authenticated
                and not getattr(user, "is_superuser", False)):
            from .group_access import campus_queryset, group_for, resolve_campus

            group = group_for(user)
            if group is not None:
                request.group = group
                request.group_campuses = list(campus_queryset(group))
                campus = resolve_campus(request, group)
                request.group_campus = campus
                if campus is not None:
                    # In-memory only: the login keeps its real (home) campus in
                    # the database; every query in this request sees the one
                    # being worked in.
                    request.user.school = campus
                    request.user.school_id = campus.pk

        return self.get_response(request)
