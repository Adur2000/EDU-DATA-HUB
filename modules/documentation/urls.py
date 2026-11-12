from django.urls import path

from . import payments_views, views

app_name = "module_documentation"

urlpatterns = [
    # Control Tower — Documentation Manager
    path("manager/", views.manager_home, name="manager_home"),
    path("manager/drafts/", views.manager_drafts, name="manager_drafts"),
    path("manager/published/", views.manager_published, name="manager_published"),
    path("manager/archived/", views.manager_archived, name="manager_archived"),
    path("manager/new/", views.article_create, name="article_create"),
    path("manager/article/<int:pk>/edit/", views.article_edit, name="article_edit"),
    path("manager/publish-all/", views.manager_publish_all, name="manager_publish_all"),
    path("manager/article/<int:pk>/status/", views.article_status, name="article_status"),
    path("manager/article/<int:pk>/restore/<int:version_pk>/", views.version_restore, name="version_restore"),

    # School side — Help & Documentation
    path("", views.help_home, name="help_home"),
    path("search/", views.help_search, name="help_search"),
    path("module/<str:module>/", views.help_module, name="help_module"),
    path("article/<str:slug>/pdf/", views.help_article_pdf, name="help_article_pdf"),
    path("article/<str:slug>/feedback/", views.help_feedback, name="help_feedback"),
    path("article/<str:slug>/", views.help_article, name="help_article"),
    path("contextual/<str:module>/", views.contextual_help, name="contextual_help"),

    # Settings — Branding
    path("branding/", views.branding_settings, name="branding_settings"),
    # Settings — Payment Settings (subscription + STK renewal)
    path("payment-settings/", payments_views.payment_settings, name="payment_settings"),
]
