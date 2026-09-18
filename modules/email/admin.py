from django.contrib import admin

from .models import (
    EmailAttachment, EmailConsent, EmailLog, EmailOutbox, EmailSettings,
    EmailSuppression, EmailTemplate, EmailUnsubscribe, EmailUsage,
    SchoolEmailSettings,
)


@admin.register(EmailSettings)
class EmailSettingsAdmin(admin.ModelAdmin):
    list_display = ("provider", "channel_enabled", "payment_receipts_enabled", "updated_at")


@admin.register(SchoolEmailSettings)
class SchoolEmailSettingsAdmin(admin.ModelAdmin):
    list_display = ("school", "email_enabled", "use_own_credentials", "from_email")


@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = ("to_email", "subject", "status", "school", "source", "created_at")
    list_filter = ("status", "source", "school")
    search_fields = ("to_email", "subject")
    readonly_fields = ("idempotency_key",)


@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "school", "is_default")


@admin.register(EmailSuppression)
class EmailSuppressionAdmin(admin.ModelAdmin):
    list_display = ("email", "reason", "created_at")


@admin.register(EmailUnsubscribe)
class EmailUnsubscribeAdmin(admin.ModelAdmin):
    list_display = ("email", "channel", "school", "created_at")


@admin.register(EmailConsent)
class EmailConsentAdmin(admin.ModelAdmin):
    list_display = ("email", "consented", "source", "created_at")


admin.site.register(EmailOutbox)
admin.site.register(EmailAttachment)
admin.site.register(EmailUsage)
