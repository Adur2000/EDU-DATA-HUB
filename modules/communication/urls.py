from django.urls import path
from . import views
from . import news_views

app_name = "module_communication"

urlpatterns = [
    # Main tabbed dashboard
    path("", views.dashboard, name="dashboard"),
    # Control Tower (CEO) executive inbox
    path("ceo/", views.ceo_dashboard, name="ceo_dashboard"),
    # Control Tower: per-school messaging report (SMS / Email / In-App)
    path("report/", views.communication_report, name="communication_report"),
    path("report/export/<str:fmt>/", views.communication_report_export, name="communication_report_export"),


    # ── Conversations ─────────────────────────────────────────────────────
    path("conversation/new/direct/", views.conversation_new_direct, name="conversation_new_direct"),
    path("conversation/new/group/", views.conversation_new_group, name="conversation_new_group"),
    path("conversation/new/broadcast/", views.conversation_new_broadcast, name="conversation_new_broadcast"),
    path("conversation/<int:pk>/", views.conversation_detail, name="conversation_detail"),
    path("conversation/<int:pk>/send/", views.message_send, name="message_send"),
    path("conversation/<int:pk>/messages/", views.messages_poll, name="messages_poll"),
    path("conversation/<int:pk>/pin/<int:msg_pk>/", views.message_pin, name="message_pin"),
    path("conversation/<int:pk>/delete/<int:msg_pk>/", views.message_delete, name="message_delete"),
    path("conversation/<int:pk>/archive/", views.conversation_archive, name="conversation_archive"),

    # ── Alert Triggers ────────────────────────────────────────────────────
    path("alerts/trigger/add/", views.trigger_add, name="trigger_add"),
    path("alerts/trigger/<int:pk>/edit/", views.trigger_edit, name="trigger_edit"),
    path("alerts/trigger/<int:pk>/toggle/", views.trigger_toggle, name="trigger_toggle"),
    path("alerts/trigger/<int:pk>/delete/", views.trigger_delete, name="trigger_delete"),
    path("alerts/send/", views.alert_send_manual, name="alert_send_manual"),

    # ── WhatsApp intake (portal → school admin → Control Tower) ──────────
    path("whatsapp/school-settings/", views.wa_school_settings, name="wa_school_settings"),
    path("whatsapp/customer-care/", views.wa_customer_care_settings, name="wa_customer_care_settings"),
    path("whatsapp/compose/", views.wa_tower_compose, name="wa_tower_compose"),
    path("whatsapp/send/", views.wa_send, name="wa_send"),
    path("whatsapp/inbox/", views.wa_inbox, name="wa_inbox"),
    path("whatsapp/tower/", views.wa_tower_inbox, name="wa_tower_inbox"),
    path("whatsapp/reply/<int:pk>/", views.wa_reply, name="wa_reply"),
    path("whatsapp/read/", views.wa_mark_read, name="wa_mark_read"),
    path("whatsapp/webhook/", views.wa_webhook, name="wa_webhook"),
    path("whatsapp/webhook/verify/", views.wa_webhook_verify, name="wa_webhook_verify"),

    # ── Notifications ─────────────────────────────────────────────────────
    path("notifications/mark-read/", views.notifications_mark_read, name="notifications_mark_read"),
    path("notifications/mark-all-read/", views.notifications_mark_all_read, name="notifications_mark_all_read"),
    path("notifications/preferences/", views.notification_preferences, name="notification_preferences"),
    path("notifications/count/", views.notifications_count, name="notifications_count"),

    # ── Education News Centre ─────────────────────────────────────────────
    # Editorial administration (Control Tower + granted editors)
    path("news/", news_views.news_admin, name="news_admin"),
    path("news/new/", news_views.news_compose, name="news_compose"),
    path("news/categories/", news_views.news_categories, name="news_categories"),
    path("news/category/manage/", news_views.news_category_manage, name="news_category_manage"),
    path("news/editors/", news_views.news_editor_grant, name="news_editor_grant"),
    path("news/preview-body/", news_views.news_preview_body, name="news_preview_body"),
    path("news/<int:pk>/edit/", news_views.news_edit, name="news_edit"),
    path("news/<int:pk>/preview/", news_views.news_preview, name="news_preview"),
    path("news/<int:pk>/action/<str:action>/", news_views.news_action, name="news_action"),

    # Reader experience (school admins, teachers, Control Tower)
    path("news/read/", news_views.news_home, name="news_home"),
    path("news/read/bookmarks/", news_views.news_bookmarks, name="news_bookmarks"),
    path("news/read/<slug:slug>/", news_views.news_detail, name="news_detail"),
    path("news/<int:pk>/cover/", news_views.news_cover, name="news_cover"),
    path("news/read/<int:pk>/bookmark/", news_views.news_toggle_bookmark, name="news_toggle_bookmark"),
]
