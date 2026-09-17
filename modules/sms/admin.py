from django.contrib import admin

from .models import SmsLog, SmsOutbox, SmsSettings


@admin.register(SmsSettings)
class SmsSettingsAdmin(admin.ModelAdmin):
    list_display = ("is_active", "payments_enabled", "updated_at")
    readonly_fields = ("partner_id_encrypted", "api_key_encrypted",
                       "shortcode_encrypted", "created_at", "updated_at")


@admin.register(SmsLog)
class SmsLogAdmin(admin.ModelAdmin):
    list_display = ("phone", "recipient_name", "source", "status",
                    "provider_message_id", "queued_at")
    list_filter = ("status", "source", "school")
    search_fields = ("phone", "recipient_name", "message")
    readonly_fields = ("queued_at", "sent_at")


@admin.register(SmsOutbox)
class SmsOutboxAdmin(admin.ModelAdmin):
    list_display = ("log",)
