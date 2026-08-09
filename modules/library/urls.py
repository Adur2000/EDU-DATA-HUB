from django.urls import path
from . import views

app_name = "module_library"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("book/add/", views.add_book, name="add_book"),
    path("book/<int:book_id>/copy/add/", views.add_copy, name="add_copy"),
    path("copy/<int:copy_id>/issue/", views.issue_copy, name="issue_copy"),
    path("loan/<int:loan_id>/return/", views.return_loan, name="return_loan"),
    path("book/<int:book_id>/review/", views.add_review, name="add_review"),
    path("google-books/", views.google_books_lookup, name="google_books_lookup"),
]