from django.contrib import admin

from .models import (
    ClientOnboarding,
    ContractChangeRequest,
    ContractRenewal,
    DataProcessingActivity,
    DataReturnCertificate,
    DocumentSignature,
    DocumentTemplate,
    ImplementationProject,
    ImplementationTask,
    OnboardingApproval,
    OnboardingAuditEvent,
    OnboardingDocument,
    OnboardingEmailTemplate,
    OnboardingSettings,
    OnboardingTeamMember,
    Subprocessor,
)


@admin.register(ClientOnboarding)
class ClientOnboardingAdmin(admin.ModelAdmin):
    list_display = ("reference", "legal_name", "country", "status", "school", "updated_at")
    list_filter = ("status", "country", "customer_type")
    search_fields = ("reference", "legal_name", "contact_email", "registration_number")
    readonly_fields = ("reference", "created_at", "updated_at", "executed_at", "activated_at")


@admin.register(OnboardingDocument)
class OnboardingDocumentAdmin(admin.ModelAdmin):
    list_display = ("reference", "title", "case", "version", "status", "generated_at")
    list_filter = ("doc_type", "status", "jurisdiction")
    search_fields = ("reference", "title", "case__legal_name")
    readonly_fields = ("content_hash", "generated_at")


admin.site.register([
    DocumentTemplate, DocumentSignature, Subprocessor, DataProcessingActivity,
    ImplementationProject, ImplementationTask, OnboardingApproval,
    ContractRenewal, ContractChangeRequest, DataReturnCertificate,
    OnboardingAuditEvent, OnboardingSettings, OnboardingEmailTemplate,
    OnboardingTeamMember,
])
