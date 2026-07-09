from django.urls import path
from . import tuition_views
from results.tuition_views import tuition_dashboard

urlpatterns = [
    path("", tuition_dashboard, name="tuition_dashboard"),
    path("teacher-dashboard/", tuition_views.teacher_tuition_dashboard, name="teacher_tuition_dashboard"),
    path("add-assignment/", tuition_views.add_tuition_assignment, name="add_tuition_assignment"),
]
