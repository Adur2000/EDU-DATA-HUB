from django.contrib import admin
from django.urls import path, include
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView

urlpatterns = [
    # Root redirect
    path("", RedirectView.as_view(url="/login/"), name="root"),

    # Admin
    path("admin/", admin.site.urls),
   

    # Auth
    path("login/", auth_views.LoginView.as_view(template_name="results/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(next_page="login"), name="logout"),

    # App routes (ALL views handled inside results/urls.py)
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
    
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)