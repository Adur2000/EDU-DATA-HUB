from django.contrib import admin

from .models import (
    DocumentationArticle, DocumentationFeedback, DocumentationVersion,
    DocumentationView, SchoolBranding, SubscriptionPayment,
    SubscriptionRenewalSettings,
)


class DocumentationVersionInline(admin.TabularInline):
    model = DocumentationVersion
    extra = 0


@admin.register(DocumentationArticle)
class DocumentationArticleAdmin(admin.ModelAdmin):
    list_display = ("title", "module", "status", "version", "visible_to_schools", "updated_at")
    list_filter = ("status", "module", "visible_to_schools")
    search_fields = ("title", "content")
    inlines = [DocumentationVersionInline]


admin.site.register([
    DocumentationVersion, DocumentationView, DocumentationFeedback,
    SchoolBranding, SubscriptionRenewalSettings, SubscriptionPayment,
])
