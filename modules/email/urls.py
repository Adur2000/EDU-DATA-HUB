from django.urls import path
from . import views

app_name = "module_email"

urlpatterns = [
    path("compose/", views.compose, name="compose"),
    path("preview/", views.recipients_preview_view, name="recipients_preview"),
    path("send-bulk/", views.send_bulk, name="send_bulk"),
    path("payment/<int:fee_id>/send/", views.send_payment_receipt, name="send_payment_receipt"),
    path("chat/<int:conversation_id>/send/", views.send_chat_email, name="send_chat_email"),
    path("webhooks/provider/", views.provider_webhook, name="provider_webhook"),
    path("unsubscribe/<str:token>/", views.unsubscribe, name="unsubscribe"),
    path("unsubscribe/<str:token>/update/", views.unsubscribe_update, name="unsubscribe_update"),
]
