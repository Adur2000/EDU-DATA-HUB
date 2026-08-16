from django.contrib import admin
from .models import Book, BookCopy, BookLoan, BookReview, LibraryAuthor, LibraryCategory, LibraryPublisher


admin.site.register([Book, BookCopy, BookLoan, BookReview, LibraryAuthor, LibraryCategory, LibraryPublisher])