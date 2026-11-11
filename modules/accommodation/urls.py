from django.urls import path

from . import views

app_name = "module_accommodation"

urlpatterns = [
    # Dashboard
    path("", views.bed_allocations, name="bed_allocations"),
    path("allocate/", views.allocate_bed, name="allocate_bed"),
    path("allocations/<int:allocation_id>/move/", views.move_bed, name="move_bed"),
    path("allocations/<int:allocation_id>/vacate/", views.vacate_bed, name="vacate_bed"),
    path("allocations/<int:allocation_id>/delete/", views.allocation_delete, name="allocation_delete"),
    path("allocations/download/", views.allocations_download, name="allocations_download"),

    # Dorms
    path("dorms/", views.dorm_list, name="dorm_list"),
    path("dorms/add/", views.dorm_add, name="dorm_add"),
    path("dorms/<int:pk>/edit/", views.dorm_edit, name="dorm_edit"),
    path("dorms/<int:pk>/delete/", views.dorm_delete, name="dorm_delete"),

    # Rooms
    path("rooms/", views.room_list, name="room_list"),
    path("rooms/add/", views.room_add, name="room_add"),
    path("rooms/<int:pk>/edit/", views.room_edit, name="room_edit"),
    path("rooms/<int:pk>/delete/", views.room_delete, name="room_delete"),

    # Beds
    path("beds/", views.bed_list, name="bed_list"),
    path("beds/add/", views.bed_add, name="bed_add"),
    path("beds/<int:pk>/edit/", views.bed_edit, name="bed_edit"),
    path("beds/<int:pk>/delete/", views.bed_delete, name="bed_delete"),

    # Reports
    path("reports/", views.reports, name="reports"),

    # Bed Types
    path("bed-types/", views.bedtype_list, name="bedtype_list"),
    path("bed-types/add/", views.bedtype_add, name="bedtype_add"),
    path("bed-types/<int:pk>/edit/", views.bedtype_edit, name="bedtype_edit"),
    path("bed-types/<int:pk>/delete/", views.bedtype_delete, name="bedtype_delete"),
]
