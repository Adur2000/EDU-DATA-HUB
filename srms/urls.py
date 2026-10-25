from django.contrib import admin
from django.urls import path, include, re_path
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.conf.urls.static import static
from django.http import HttpResponse
from django.views.static import serve as static_serve
from django.views.generic import RedirectView
from results import views as results_views
from website import views as website_views

urlpatterns = [
    # Public marketing website served at the root: visitors land on the
    # EduData Hub site first, then use "Proceed to Your Account" to reach
    # the existing login flow. School routes are untouched.
    path("", include("website.urls")),

    # Platform health check (Railway / Cloudflare monitors)
    path("healthz", lambda request: HttpResponse("ok"), name="healthz"),

    # Admin
    path("admin/", admin.site.urls),
   

    # Auth (project login view: role-based redirects + SaaS trial creation)
    path("login/", results_views.login_view, name="login"),
    path("logout/", auth_views.LogoutView.as_view(next_page="login"), name="logout"),

    # Back-compat: /home/ used to render the marketing homepage at a second
    # URL (duplicate content). 301 it to the canonical "/" so search engines
    # index only one address; the URL name is kept for reverse() callers.
    path("home/", RedirectView.as_view(pattern_name="website:home", permanent=True),
         name="home_redirect"),

    # App routes (ALL views handled inside results/urls.py)
    #
    # Revision-material files are served ONLY through the permission-checked
    # views (module_library:revision_preview / revision_download). Block the
    # direct /media/ path first so a draft or unpublished file can never be
    # fetched by URL guessing. Every other media URL keeps working exactly as
    # before (DEBUG static() and the SERVE_MEDIA_FILES pattern below).
    re_path(
        r"^media/revision_materials/",
        lambda request, path="": HttpResponse(status=404),
    ),
    path("", include("results.urls")),

    # Feature modules (each module owns its own urls.py)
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
    path("modules/payments/", include("modules.payments.urls")),
    path("modules/billing/", include("modules.billing.urls")),
    path("modules/sms/", include("modules.sms.urls")),
    path("modules/email/", include("modules.email.urls")),
    path("documentation/", include("modules.documentation.urls")),
    
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif settings.SERVE_MEDIA_FILES:
    # Uploaded files live on the local filesystem (a Railway volume) until the
    # project moves to object storage, so Django has to serve /media/ itself.
    urlpatterns += [
        re_path(
            r"^media/(?P<path>.*)$",
            static_serve,
            {"document_root": settings.MEDIA_ROOT},
        ),
    ]