from django.contrib import admin

from .models import (
    BehaviorAuditLog,
    BehaviorCategory,
    BehaviorRecord,
    EscalationRule,
    EscalationRun,
    InterventionPlan,
    ProbationRecord,
)


@admin.register(BehaviorCategory)
class BehaviorCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "type", "default_points", "is_serious", "is_active")
    list_filter = ("school", "type", "is_active")
    search_fields = ("name",)


@admin.register(BehaviorRecord)
class BehaviorRecordAdmin(admin.ModelAdmin):
    list_display = ("student", "category", "points", "status", "timestamp", "recorded_by")
    list_filter = ("school", "status", "category__type")
    search_fields = ("student__name", "student__student_id", "description")


@admin.register(BehaviorAuditLog)
class BehaviorAuditLogAdmin(admin.ModelAdmin):
    list_display = ("record", "action", "acted_by", "timestamp")
    list_filter = ("school", "action")


@admin.register(EscalationRule)
class EscalationRuleAdmin(admin.ModelAdmin):
    list_display = ("school", "threshold_points", "action", "notify_parent", "is_active")
    list_filter = ("school", "action")


@admin.register(EscalationRun)
class EscalationRunAdmin(admin.ModelAdmin):
    list_display = ("student", "school", "action", "threshold_points", "total_points", "created_at", "completed")
    list_filter = ("school", "action", "completed")


@admin.register(InterventionPlan)
class InterventionPlanAdmin(admin.ModelAdmin):
    list_display = ("student", "school", "type", "status", "start_date", "end_date", "assigned_to")
    list_filter = ("school", "type", "status")


@admin.register(ProbationRecord)
class ProbationRecordAdmin(admin.ModelAdmin):
    list_display = ("student", "school", "status", "start_date", "end_date")
    list_filter = ("school", "status")
