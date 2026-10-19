"""Django admin for the website app (secondary to the Control Tower UI).

The Control Tower provides the primary management interface; admin is
registered so superusers can still recover content if needed.
"""
from django.contrib import admin

from .models import (
    ContentRevision,
    DemoActivity,
    DemoRequest,
    FAQ,
    MediaAsset,
    SiteSection,
    Testimonial,
)


@admin.register(DemoRequest)
class DemoRequestAdmin(admin.ModelAdmin):
    list_display = ("full_name", "school_name", "work_email", "status",
                    "assigned_to", "created_at")
    list_filter = ("status", "demo_format", "student_population")
    search_fields = ("full_name", "work_email", "school_name", "phone")
    readonly_fields = ("submitted_ip", "user_agent", "created_at", "updated_at")
    autocomplete_fields = ("assigned_to", "converted_school")


@admin.register(Testimonial)
class TestimonialAdmin(admin.ModelAdmin):
    list_display = ("author_name", "school_name", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("author_name", "school_name", "quote")


@admin.register(SiteSection)
class SiteSectionAdmin(admin.ModelAdmin):
    list_display = ("key", "status", "updated_at")
    list_filter = ("status",)
    search_fields = ("key", "title")


admin.site.register(FAQ)
admin.site.register(MediaAsset)
admin.site.register(DemoActivity)
admin.site.register(ContentRevision)
