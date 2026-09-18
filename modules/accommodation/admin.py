from django.contrib import admin

from .models import Bed, BedAllocation, BedType, Dormitory, Room


class RoomInline(admin.TabularInline):
    model = Room
    extra = 0


class BedInline(admin.TabularInline):
    model = Bed
    extra = 0


@admin.register(Dormitory)
class DormitoryAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "gender", "warden", "capacity", "is_active")
    list_filter = ("school", "gender", "is_active")
    search_fields = ("name",)
    inlines = [RoomInline]


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("room_number", "dormitory", "capacity", "is_under_maintenance")
    list_filter = ("dormitory__school", "dormitory", "is_under_maintenance")
    search_fields = ("room_number",)
    inlines = [BedInline]


@admin.register(BedType)
class BedTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "school")
    list_filter = ("school",)
    search_fields = ("name",)


@admin.register(Bed)
class BedAdmin(admin.ModelAdmin):
    list_display = ("bed_number", "room", "bed_type", "status")
    list_filter = ("room__dormitory__school", "room__dormitory", "bed_type")
    search_fields = ("bed_number", "room__room_number")


@admin.register(BedAllocation)
class BedAllocationAdmin(admin.ModelAdmin):
    list_display = (
        "student", "bed", "school", "allocated_date", "vacated_date",
        "is_active", "allocated_by",
    )
    list_filter = ("school", "is_active")
    search_fields = ("student__name", "student__student_id")
