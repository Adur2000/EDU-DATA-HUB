from django.urls import path
from . import views, revision_views

app_name = "module_library"

urlpatterns = [
    # Hub & catalog
    path("", views.dashboard, name="dashboard"),
    path("catalog/", views.catalog, name="catalog"),
    path("book/<int:book_id>/", views.book_detail, name="book_detail"),

    # Catalog management (existing flows)
    path("book/add/", views.add_book, name="add_book"),
    path("book/<int:book_id>/copy/add/", views.add_copy, name="add_copy"),
    path("book/<int:book_id>/review/", views.add_review, name="add_review"),
    path("google-books/", views.google_books_lookup, name="google_books_lookup"),

    # Circulation
    path("checkout/", views.checkout, name="checkout"),
    path("returns/", views.returns, name="returns"),
    path("copy/<int:copy_id>/issue/", views.issue_copy, name="issue_copy"),
    path("loan/<int:loan_id>/return/", views.return_loan, name="return_loan"),
    path("loan/<int:loan_id>/renew/", views.renew_loan, name="renew_loan"),
    path("loan/<int:loan_id>/lost/", views.mark_lost, name="mark_lost"),
    path("loans/", views.loans, name="loans"),

    # Reservations & fines
    path("book/<int:book_id>/reserve/", views.reserve_book, name="reserve_book"),
    path("reservations/", views.reservations, name="reservations"),
    path("reservation/<int:reservation_id>/cancel/", views.cancel_reservation, name="cancel_reservation"),
    path("reservation/<int:reservation_id>/fulfill/", views.fulfill_reservation, name="fulfill_reservation"),
    path("fines/", views.fines, name="fines"),
    path("fine/<int:fine_id>/pay/", views.pay_fine, name="pay_fine"),
    path("fine/<int:fine_id>/waive/", views.waive_fine, name="waive_fine"),

    # Digital library
    path("digital/", views.digital_library, name="digital_library"),
    path("digital/upload/", views.upload_ebook, name="upload_ebook"),
    path("digital/<int:ebook_id>/read/", views.read_ebook, name="read_ebook"),
    path("digital/<int:ebook_id>/download/", views.download_ebook, name="download_ebook"),

    # Kiosk
    path("kiosk/", views.kiosk, name="kiosk"),

    # Analytics & reports
    path("analytics/", views.analytics, name="analytics"),
    path("reports/", views.reports, name="reports"),
    path("reports/borrowings.xlsx", views.borrowings_excel, name="borrowings_excel"),
    path("reports/overdue.pdf", views.overdue_pdf, name="overdue_pdf"),
    path("reports/annual.pdf", views.annual_pdf, name="annual_pdf"),

    # Resources & academic integration
    path("resources/", views.resources, name="resources"),
    path("resource/<int:resource_id>/toggle/", views.toggle_resource, name="toggle_resource"),
    path("reserves/add/", views.add_classroom_reserve, name="add_classroom_reserve"),
    path("academic/", views.academic, name="academic"),

    # Settings
    path("settings/", views.settings_view, name="settings"),

    # QR / barcode & lookups
    path("copy/<int:copy_id>/qr/", views.copy_qr, name="copy_qr"),
    path("student/<int:student_id>/qr/", views.student_qr, name="student_qr"),
    path("lookup/student/", views.student_lookup, name="student_lookup"),
    path("lookup/copy/", views.copy_lookup, name="copy_lookup"),

    # Revision Centre (school-facing; published materials only)
    path("revision/upload/", revision_views.revision_upload,
         name="revision_upload"),
    path("revision/", revision_views.revision_centre, name="revision_centre"),
    path("revision/<int:material_id>/", revision_views.revision_detail,
         name="revision_detail"),
    path("revision/<int:material_id>/preview/", revision_views.revision_preview,
         name="revision_preview"),
    path("revision/<int:material_id>/download/", revision_views.revision_download,
         name="revision_download"),

    # Control Tower — Revision Materials (central publishing authority)
    path("control-tower/revision-materials/", revision_views.ct_revision_materials,
         name="ct_revision_materials"),
    path("control-tower/revision-materials/upload/", revision_views.ct_revision_upload,
         name="ct_revision_upload"),
    path("control-tower/revision-materials/<int:material_id>/edit/",
         revision_views.ct_revision_edit, name="ct_revision_edit"),
    path("control-tower/revision-materials/<int:material_id>/action/",
         revision_views.ct_revision_action, name="ct_revision_action"),
]
