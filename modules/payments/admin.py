from django.contrib import admin

from .models import (
    PaymentEvent, PaymentTransaction, PlatformPaymentConfiguration,
    SchoolPaymentSettings, StudentParentLink,
)


@admin.register(PlatformPaymentConfiguration)
class PlatformPaymentConfigurationAdmin(admin.ModelAdmin):
    list_display = ("provider", "environment", "is_active", "updated_at")
    list_filter = ("provider", "environment", "is_active")
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by",
                       "consumer_key_encrypted", "consumer_secret_encrypted",
                       "passkey_encrypted")
    exclude = ()  # secrets only settable via the Control Tower form / shell

    def has_change_permission(self, request, obj=None):
        # Django admins are Super Admins by definition; keep control here.
        return request.user.is_superuser


@admin.register(SchoolPaymentSettings)
class SchoolPaymentSettingsAdmin(admin.ModelAdmin):
    list_display = ("school", "provider", "payments_enabled", "paybill_number", "is_active")
    list_filter = ("provider", "payments_enabled", "is_active")
    search_fields = ("school__name", "paybill_number")
    readonly_fields = ("created_at", "updated_at")


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ("reference", "student", "amount", "currency", "status",
                    "mpesa_receipt_number", "initiated_at")
    list_filter = ("status", "provider", "school")
    search_fields = ("reference", "student__name", "mpesa_receipt_number",
                     "checkout_request_id")
    readonly_fields = ("reference", "callback_payload", "initiated_at",
                       "completed_at", "updated_at")


@admin.register(PaymentEvent)
class PaymentEventAdmin(admin.ModelAdmin):
    list_display = ("id", "event_type", "transaction", "school", "created_at")
    list_filter = ("event_type", "school")


@admin.register(StudentParentLink)
class StudentParentLinkAdmin(admin.ModelAdmin):
    list_display = ("student", "parent", "created_at")
    search_fields = ("student__name", "parent__username")
