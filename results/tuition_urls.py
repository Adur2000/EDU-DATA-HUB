from django.urls import path
from results.tuition_views import tuition_dashboard

urlpatterns = [
    path("", tuition_dashboard, name="tuition_dashboard"),
]
