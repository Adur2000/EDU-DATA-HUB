from django.urls import path

from . import views

app_name = "module_example"

urlpatterns = [
    path("", views.example_home, name="home"),
]
