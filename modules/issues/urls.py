from django.urls import path

from . import views

app_name = "issues"

urlpatterns = [
    path("report/", views.report, name="report"),
    path("mine/", views.my_issues, name="my_issues"),
    path("control/", views.ct_dashboard, name="ct_dashboard"),
    path("control/export.csv", views.ct_export, name="ct_export"),
    path("control/<int:pk>/", views.ct_detail, name="ct_detail"),
    path("control/<int:pk>/<str:action>/", views.ct_action, name="ct_action"),
]
