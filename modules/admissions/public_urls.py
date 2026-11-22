"""Public (signed-out) admissions pages, mounted at /apply/."""

from django.urls import path

from . import views

app_name = "admissions_public"

urlpatterns = [
    path("<str:code>/", views.public_landing, name="landing"),
    path("<str:code>/apply/", views.public_apply, name="apply"),
    path("<str:code>/status/", views.public_status, name="status"),
]
