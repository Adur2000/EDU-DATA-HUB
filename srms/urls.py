from django.contrib import admin
from django.urls import path, include, re_path
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.http import HttpResponse
from django.views.static import serve as static_serve
from django.views.generic import RedirectView
from results import views as results_views
from results.health import healthz
from website import views as website_views

# Uploaded files can contain sensitive records (national IDs, student & staff
# photos, learning materials, message attachments). Media is served only via
# ``protected_media`` below:
#   * revision-material files are NEVER served directly (only the permission-
#     checked module_library:revision_preview / revision_download views),
#   * a small allow-list stays public (marketing/branding images, school
#     logos used on public pages & generated PDFs, outbound-email branding,
#     bus QR codes scanned without a session),
#   * everything else requires a signed-in session; anything else 404s so
#     the existence of a file is never revealed.
PUBLIC_MEDIA_PREFIXES = (
    "website_media/",    # public marketing images
    "branding/",         # site logo / favicon
    "school_logos/",     # school identity on public pages and PDFs
    "email_branding/",   # logos fetched anonymously by mail clients
    "transport/qr/",     # bus QR codes scanned by parents (no session)
)


#: Never served from /media/, not even to a signed-in user: these files are
#: issued only by their permission-checked views (library preview/download,
#: onboarding signed-copy download), which enforce the capability and tenant.
NEVER_SERVED_PREFIXES = (
    "revision_materials/",
    "onboarding/",
    # Admission documents are private: only the permission-checked
    # module_admissions:document_download view may read them.
    "admissions/",
)


def protected_media(request, path):
    if path.startswith(NEVER_SERVED_PREFIXES):
        return HttpResponse(status=404)
    if not (settings.DEBUG or settings.SERVE_MEDIA_FILES):
        return HttpResponse(status=404)
    if not path.startswith(PUBLIC_MEDIA_PREFIXES):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return HttpResponse(status=404)
        # A session alone is not enough for identity documents, payslips and
        # photographs: the file must belong to the caller's school. Paths
        # carry no tenant segment, so ownership is resolved from the database
        # row that references the file (deny when no row owns it).
        from results.media_access import user_may_read_media

        if not user_may_read_media(user, path):
            return HttpResponse(status=404)
    response = static_serve(request, path, document_root=settings.MEDIA_ROOT)
    # Uploads keep a long browser cache: a new upload gets a new filename, so
    # the URL changes. Public branding can be cached by shared proxies; private
    # photos and documents stay browser-private.
    if path.startswith(PUBLIC_MEDIA_PREFIXES):
        response["Cache-Control"] = "public, max-age=604800"
    else:
        response["Cache-Control"] = "private, max-age=86400"
    return response


urlpatterns = [
    # Public marketing website served at the root: visitors land on the
    # EduData Hub site first, then use "Proceed to Your Account" to reach
    # the existing login flow. School routes are untouched.
    path("", include("website.urls")),

    # Platform health check (Railway / Cloudflare monitors). The body reports
    # database, cache and mailer readiness; it always answers 200 so a
    # misconfigured mailer can never make a monitor restart a healthy worker.
    path("healthz", healthz, name="healthz"),

    # EduSport — the multi-tenant sports platform layer. Mounted before the
    # core app so the tenant workspace owns its own namespace.
    path("edusport/", include("modules.edusport.urls")),

    # Admin
    path("admin/", admin.site.urls),
   

    # Auth (project login view: role-based redirects + SaaS trial creation)
    path("login/", results_views.login_view, name="login"),
    # Signing out must always work: our view is CSRF-exempt and accepts GET or
    # POST, where Django's LogoutView refused a stale token with the
    # "session was refreshed" page.
    path("logout/", results_views.logout_view, name="logout"),

    # Back-compat: /home/ used to render the marketing homepage at a second
    # URL (duplicate content). 301 it to the canonical "/" so search engines
    # index only one address; the URL name is kept for reverse() callers.
    path("home/", RedirectView.as_view(pattern_name="website:home", permanent=True),
         name="home_redirect"),

    # App routes (ALL views handled inside results/urls.py)
    #
    # All media goes through protected_media (defined above). This rule MUST
    # stay before the results include so results/urls.py's legacy static()
    # append can never match a media path again.
    re_path(r"^media/(?P<path>.*)$", protected_media),
    # Public admissions pages (school-branded, signed out)
    path("apply/", include("modules.admissions.public_urls")),

    path("", include("results.urls")),

    # Feature modules (each module owns its own urls.py)
    # FunZone: staff recreation, mounted on its own clean path.
    path("funzone/", include("modules.funzone.urls")),

    # Issue reports: the school survey page and the Control Tower tracker.
    path("issues/", include("modules.issues.urls")),

    path("modules/example/", include("modules.example.urls")),
    path("modules/transport/", include("modules.transport.urls")),
    path("modules/health/", include("modules.health.urls")),
    path("modules/communication/", include("modules.communication.urls")),
    path("modules/boardroom/", include("modules.boardroom.urls")),
    path("modules/erp/", include("modules.erp.urls")),    path("modules/library/", include("modules.library.urls")),
    path("modules/sports/", include("modules.sports.urls")),
    path("modules/alumni/", include("modules.alumni.urls")),
    path("modules/curriculum/", include("modules.curriculum.urls")),
    path("modules/accommodation/", include("modules.accommodation.urls")),
    path("modules/discipline/", include("modules.discipline.urls")),
    # Admissions & Enrolment Management Centre (lifecycle + Google Forms)
    path("admissions/", include("modules.admissions.urls")),
    # Student Promotion & Class Transition (additive to Admissions)
    path("promotion/", include("modules.promotion.urls")),
    path("modules/payments/", include("modules.payments.urls")),
    path("modules/billing/", include("modules.billing.urls")),
    path("modules/sms/", include("modules.sms.urls")),
    path("modules/email/", include("modules.email.urls")),
    path("documentation/", include("modules.documentation.urls")),
    # Client Onboarding — digital contracts inside the Control Tower
    path("onboarding/", include("modules.onboarding.urls")),
    
]
# Media serving moved UP into urlpatterns (protected_media) so the access
# rules apply in every mode — debug, preview and production alike.