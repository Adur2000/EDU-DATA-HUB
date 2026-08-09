import json
from datetime import timedelta
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from results.decorators import subscription_required
from results.models import School, Student
from results.utils.school import get_school

from .models import Book, BookCopy, BookLoan, BookReview, LibraryAuthor, LibraryCategory, LibraryPublisher


def school_for(request):
    return get_school(request.user)


def scoped(queryset, school):
    return queryset if school is None else queryset.filter(school=school)


@login_required
@subscription_required
def dashboard(request):
    school = school_for(request)
    books = scoped(Book.objects.select_related("author", "publisher"), school)
    query = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    if query:
        books = books.filter(
            Q(title__icontains=query)
            | Q(isbn__icontains=query)
            | Q(subject__icontains=query)
            | Q(language__icontains=query)
            | Q(author__name__icontains=query)
            | Q(publisher__name__icontains=query)
        )
    if category:
        books = books.filter(category=category)
    books = books.annotate(
        copy_count=Count("copies", distinct=True),
        available_count=Count("copies", filter=Q(copies__status="available"), distinct=True),
        average_rating=Avg("reviews__rating"),
    )

    loans = BookLoan.objects.filter(status="borrowed").select_related("copy__book", "student")
    loans = scoped(loans, school)
    all_books = scoped(Book.objects.all(), school)
    all_copies = BookCopy.objects.filter(book__in=all_books)
    recent_books = all_books.order_by("-created_at")[:6]
    popular_ids = BookLoan.objects.filter(status="returned").values("copy__book")
    if school:
        popular_ids = popular_ids.filter(school=school)
    # The compact recommendation panel is based on the most borrowed titles.
    popular_books = all_books.filter(id__in=popular_ids).annotate(
        borrow_count=Count("copies__loans", filter=Q(copies__loans__status="returned"))
    ).order_by("-borrow_count", "title")[:5]

    context = {
        "books": books[:100],
        "categories": LibraryCategory.objects.filter(school=school) if school else LibraryCategory.objects.all(),
        "authors": LibraryAuthor.objects.filter(school=school) if school else LibraryAuthor.objects.all(),
        "publishers": LibraryPublisher.objects.filter(school=school) if school else LibraryPublisher.objects.all(),
        "students": Student.objects.filter(school=school).order_by("name") if school else Student.objects.all().order_by("name"),
        "loans": loans[:20],
        "recent_books": recent_books,
        "popular_books": popular_books,
        "query": query,
        "selected_category": category,
        "category_choices": Book.CATEGORY_CHOICES,
        "total_titles": all_books.count(),
        "total_copies": all_copies.count(),
        "available_copies": all_copies.filter(status="available").count(),
        "borrowed_copies": all_copies.filter(status="borrowed").count(),
        "overdue_loans": loans.filter(due_date__lt=timezone.now().date()).count(),
        "today": timezone.now().date(),
    }
    return render(request, "library/dashboard.html", context)


def school_or_404(request):
    school = school_for(request)
    if school:
        return school
    if request.user.is_superuser:
        return get_object_or_404(School, pk=request.POST.get("school_id"))
    return None


@login_required
@subscription_required
def add_book(request):
    if request.method != "POST":
        return redirect("module_library:dashboard")
    school = school_for(request)
    if not school:
        messages.error(request, "A school must be selected before adding a library book.")
        return redirect("module_library:dashboard")
    title = request.POST.get("title", "").strip()
    if not title:
        messages.error(request, "Book title is required.")
        return redirect("module_library:dashboard")
    author_name = request.POST.get("author", "").strip()
    publisher_name = request.POST.get("publisher", "").strip()
    category_name = request.POST.get("category", "non_fiction")
    author, _ = LibraryAuthor.objects.get_or_create(school=school, name=author_name) if author_name else (None, False)
    publisher, _ = LibraryPublisher.objects.get_or_create(school=school, name=publisher_name) if publisher_name else (None, False)
    Book.objects.create(
        school=school,
        title=title,
        isbn=request.POST.get("isbn", "").strip(),
        author=author,
        publisher=publisher,
        publication_year=request.POST.get("publication_year") or None,
        category=category_name,
        subject=request.POST.get("subject", "").strip(),
        language=request.POST.get("language", "English").strip() or "English",
        description=request.POST.get("description", "").strip(),
        cover_url=request.POST.get("cover_url", "").strip(),
        preview_url=request.POST.get("preview_url", "").strip(),
        google_books_id=request.POST.get("google_books_id", "").strip(),
    )
    messages.success(request, f'"{title}" was added to the catalog.')
    return redirect("module_library:dashboard")


@login_required
@subscription_required
def add_copy(request, book_id):
    school = school_for(request)
    book = get_object_or_404(Book, pk=book_id) if school is None else get_object_or_404(Book, pk=book_id, school=school)
    if request.method == "POST":
        barcode = request.POST.get("barcode", "").strip()
        if not barcode:
            messages.error(request, "A unique barcode is required.")
        elif BookCopy.objects.filter(barcode=barcode).exists():
            messages.error(request, "That barcode is already in use.")
        else:
            BookCopy.objects.create(
                book=book,
                barcode=barcode,
                section=request.POST.get("section", "").strip(),
                shelf=request.POST.get("shelf", "").strip(),
                acquired_on=request.POST.get("acquired_on") or None,
            )
            messages.success(request, f"Copy added for {book.title}.")
    return redirect("module_library:dashboard")


@login_required
@subscription_required
def issue_copy(request, copy_id):
    school = school_for(request)
    copy = get_object_or_404(BookCopy, pk=copy_id) if school is None else get_object_or_404(BookCopy, pk=copy_id, book__school=school)
    student_id = request.POST.get("student_id")
    student = get_object_or_404(Student, pk=student_id) if school is None else get_object_or_404(Student, pk=student_id, school=school)
    if request.method == "POST" and copy.status == "available":
        BookLoan.objects.create(
            school=student.school,
            copy=copy,
            student=student,
            issued_by=request.user,
            due_date=request.POST.get("due_date") or None,
            notes=request.POST.get("notes", "").strip(),
        )
        copy.status = "borrowed"
        copy.save(update_fields=["status"])
        messages.success(request, f"{copy.book.title} issued to {student.name}.")
    else:
        messages.error(request, "This copy is no longer available.")
    return redirect("module_library:dashboard")


@login_required
@subscription_required
def return_loan(request, loan_id):
    school = school_for(request)
    loan = get_object_or_404(BookLoan, pk=loan_id) if school is None else get_object_or_404(BookLoan, pk=loan_id, school=school)
    if request.method == "POST" and loan.status == "borrowed":
        loan.status = "returned"
        loan.returned_at = timezone.now()
        loan.save(update_fields=["status", "returned_at"])
        loan.copy.status = "available"
        loan.copy.save(update_fields=["status"])
        messages.success(request, f"{loan.copy.book.title} has been returned.")
    return redirect("module_library:dashboard")


@login_required
@subscription_required
def add_review(request, book_id):
    school = school_for(request)
    book = get_object_or_404(Book, pk=book_id) if school is None else get_object_or_404(Book, pk=book_id, school=school)
    student = get_object_or_404(Student, pk=request.POST.get("student_id"))
    if request.method == "POST":
        BookReview.objects.update_or_create(
            book=book,
            student=student,
            defaults={"rating": max(1, min(5, int(request.POST.get("rating", 5)))), "review": request.POST.get("review", "").strip()},
        )
        messages.success(request, "The review was saved.")
    return redirect("module_library:dashboard")


@login_required
def google_books_lookup(request):
    isbn = request.GET.get("isbn", "").strip()
    if not isbn:
        return JsonResponse({"error": "Enter an ISBN first."}, status=400)
    try:
        request_obj = Request(
            f"https://www.googleapis.com/books/v1/volumes?q=isbn:{quote_plus(isbn)}&maxResults=1",
            headers={"User-Agent": "EduDataHub-Library/1.0"},
        )
        with urlopen(request_obj, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
        item = (payload.get("items") or [None])[0]
        if not item:
            return JsonResponse({"error": "No Google Books match found."}, status=404)
        info = item.get("volumeInfo", {})
        return JsonResponse({
            "id": item.get("id", ""),
            "title": info.get("title", ""),
            "author": ", ".join(info.get("authors", [])),
            "publisher": info.get("publisher", ""),
            "publication_year": (info.get("publishedDate") or "")[:4],
            "subject": ", ".join(info.get("categories", [])),
            "language": info.get("language", "en"),
            "description": info.get("description", ""),
            "cover_url": (info.get("imageLinks") or {}).get("thumbnail", ""),
            "preview_url": info.get("previewLink", ""),
        })
    except Exception:
        return JsonResponse({"error": "Google Books could not be reached. You can still enter the book manually."}, status=502)