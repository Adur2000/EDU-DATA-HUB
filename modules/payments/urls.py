from django.urls import path

from . import views

app_name = "module_payments"

urlpatterns = [
    # Parent portal
    path("parent/", views.parent_payment_home, name="parent_payment_home"),
    path("parent/status/<str:reference>/", views.parent_payment_status, name="parent_payment_status"),
    path("parent/receipt/<str:reference>/", views.parent_receipt_pdf, name="parent_receipt_pdf"),
    path("initiate/", views.initiate_payment, name="initiate_payment"),

    # Accountant real-time feed
    path("feed/", views.accountant_feed, name="accountant_feed"),

    # Safaricom Daraja callback (provider calls this; keep stable)
    path("callback/mpesa/", views.daraja_callback, name="daraja_callback"),

    # KCB Buni callback (provider calls this; keep stable)
    path("callback/kcb/", views.kcb_callback, name="kcb_callback"),

    # Control Tower
    path("platform-config/", views.platform_config, name="platform_config"),
    path("platform-config/test/", views.test_platform_connection, name="test_platform_connection"),
    path("school/<int:school_id>/settings/", views.school_payment_settings, name="school_payment_settings"),
]
