from django.contrib import admin

from .models import (
    AdmissionApplication,
    AdmissionApplicationEvent,
    AdmissionAssessment,
    AdmissionDocument,
    AdmissionFieldMapping,
    AdmissionFormConnection,
    AdmissionIntake,
    AdmissionOffer,
    AdmissionRequirement,
    AdmissionSettings,
    AdmissionSubmission,
)


@admin.register(AdmissionApplication)
class AdmissionApplicationAdmin(admin.ModelAdmin):
    list_display = ("reference", "full_name", "school", "status", "source",
                    "target_class", "created_at")
    list_filter = ("status", "source", "school")
    search_fields = ("reference", "full_name", "parent_name", "parent_email",
                     "parent_phone")


@admin.register(AdmissionFormConnection)
class AdmissionFormConnectionAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "status", "form_id", "last_success_at")
    list_filter = ("status", "school")
    exclude = ("secret_token",)


@admin.register(AdmissionSubmission)
class AdmissionSubmissionAdmin(admin.ModelAdmin):
    list_display = ("connection", "status", "google_response_id", "received_at")
    list_filter = ("status",)


for model in (AdmissionApplicationEvent, AdmissionAssessment, AdmissionDocument,
              AdmissionFieldMapping, AdmissionIntake, AdmissionOffer,
              AdmissionRequirement, AdmissionSettings):
    admin.site.register(model)
