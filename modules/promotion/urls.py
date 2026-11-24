from django.urls import path

from . import views

app_name = "module_promotion"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("periods/", views.periods, name="periods"),
    path("batches/new/", views.batch_new, name="batch_new"),
    path("batches/<int:pk>/", views.batch_detail, name="batch_detail"),
    path("placements/", views.placements, name="placements"),
]
