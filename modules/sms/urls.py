from django.urls import path

from . import views

app_name = "module_sms"

urlpatterns = [
    path("settings/", views.sms_settings, name="settings"),
    path("compose/", views.compose, name="compose"),
    path("send-bulk/", views.send_bulk, name="send_bulk"),
    path("recipients-preview/", views.recipients_preview, name="recipients_preview"),
    path("payment/<int:fee_id>/send/", views.send_payment_sms, name="send_payment_sms"),
    path("chat/<int:conversation_id>/send/", views.send_chat_sms, name="send_chat_sms"),
    path("process-outbox/", views.process_outbox_view, name="process_outbox"),
]
