from django.urls import path

from . import matchday_views, views

app_name = "edusport"

urlpatterns = [
    path("", views.home, name="home"),
    path("activate/", views.activate, name="activate"),
    path("workspace/", views.workspace, name="workspace"),
    path("matchday/<int:match_id>/", matchday_views.matchday_centre, name="matchday"),
    path("switch/", views.switch_organisation, name="switch"),
    path("settings/", views.organisation_settings, name="settings"),
    path("members/", views.members, name="members"),
    path("invite/<str:token>/", views.accept_invite, name="accept_invite"),
    path("audit/", views.audit_log, name="audit"),
    # Public portal — no login, published competitions only.
    path("public/<slug:slug>/", views.public_home, name="public_home"),
    path("public/<slug:slug>/competition/<int:pk>/", views.public_competition,
         name="public_competition"),
    # Control Tower — platform administration of every tenant.
    path("platform/", views.platform_console, name="platform"),
    path("platform/create/", views.platform_create, name="platform_create"),
    path("platform/<int:org_id>/", views.platform_org, name="platform_org"),
]
