from django.urls import path

from . import views

app_name = "module_boardroom"

urlpatterns = [
    path("", views.meetings, name="meetings"),
    path("new/", views.meeting_create, name="meeting_create"),
    path("<int:pk>/", views.meeting_detail, name="meeting_detail"),
    path("<int:pk>/room/", views.meeting_room, name="meeting_room"),
    path("<int:pk>/secretary/", views.meeting_set_secretary, name="meeting_set_secretary"),
    path("<int:pk>/minutes/add/", views.meeting_minutes_add, name="meeting_minutes_add"),
    path("<int:pk>/minutes/<int:item_pk>/status/", views.meeting_minutes_status,
         name="meeting_minutes_status"),
    path("<int:pk>/end/", views.meeting_end, name="meeting_end"),
    path("<int:pk>/cancel/", views.meeting_cancel, name="meeting_cancel"),
]
