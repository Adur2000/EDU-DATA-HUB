import json
from datetime import timedelta
from functools import wraps
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from results.views import require_perm
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Q, Sum
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from xhtml2pdf import pisa
from django.template.loader import render_to_string

from results.decorators import subscription_required
from results.models import School, SchoolClass, Student, Teacher
from results.utils.school import get_school

from .models import (
    Book, BookCopy, BookFine, BookLoan, BookReservation, BookReview,
    ClassroomReserve, EBook, LibraryAuthor, LibraryCategory, LibraryPublisher,
    LibraryResource, LibrarySettings, ReadingAssignment, ReadingHistory,
    TeacherRecommendation,
)
from .services import (
    compute_due_date, copy_qr_payload, create_lost_fine, eligibility_problems,
    fine_for_late_return, library_settings_for, make_qr_png, notify,
    resolve_copy_barcode, resolve_student_identifier, student_qr_payload,
)

# =========================================================
# HELPERS
# =========================================================
def _standalone_tuition_tenant(request):
    """True for a tenant that bought Tuition Management (and its shared
    library) as its only product — it holds no platform subscription."""
    school = getattr(request.user, "school", None)
    return (school is not None
            and getattr(school, "tenant_mode", "full_school") == "tuition_only")


def library_gate(view_func):
    """Combined @login_required + @subscription_required.

    Standalone tuition tenants skip the *platform* subscription check only —
    they never had one (their Tuition Room entitlement is the purchase) and
    would otherwise be bounced into the school payment flow from inside the
    tuition library. Records stay scoped to their own tenant either way.
    """
    gated = subscription_required(view_func)

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if request.user.is_authenticated and _standalone_tuition_tenant(request):
            return view_func(request, *args, **kwargs)
        return gated(request, *args, **kwargs)

    return login_required(wrapper)


def school_for(request):
    return get_school(request.user)


def scoped(queryset, school):
    return queryset if school is None else queryset.filter(school=school)


def school_or_404(request):
    """The caller's school, or a validated explicit id for Control Tower only.

    A school-linked account is pinned to its own school before this fallback
    is reached, so the explicit id can never cross a tenant boundary.
    """
    school = school_for(request)
    if school:
        return school
    from results.tenant import is_control_tower, resolve_request_school

    if is_control_tower(request.user):
        try:
            return resolve_request_school(
                request, request.POST.get("school_id"))
        except Exception:
            return None
    return None


def _annotated_books(queryset):
    return queryset.select_related("author", "publisher").annotate(
        copy_count=Count("copies", distinct=True),
        available_count=Count("copies", filter=Q(copies__status="available"), distinct=True),
        borrowed_count=Count("copies__loans", filter=Q(copies__loans__status="borrowed"), distinct=True),
        total_loans=Count("copies__loans", distinct=True),
        average_rating=Avg("reviews__rating"),
    )


def _issue_copy(copy, student, request, settings, loan_type="student", due_date=None, notes=""):
    """Create a loan for copy + student/user, updating copy status. Returns (loan, error)."""
    if loan_type == "staff":
        borrower_user = request.user
        due = due_date or compute_due_date("staff", settings)
        loan = BookLoan.objects.create(
            school=copy.book.school, copy=copy, borrower_user=borrower_user,
            loan_type="staff", issued_by=request.user, due_date=due, notes=notes,
        )
        notify(request.user, copy.book.school,
               f"Library: {copy.book.title} ({copy.barcode}) issued to {borrower_user.get_full_name() or borrower_user.username} — due {due}.",
               recipient=borrower_user)
    else:
        problems = eligibility_problems(student, settings)
        if problems:
            return None, "; ".join(problems)
        due = due_date or compute_due_date("student", settings)
        loan = BookLoan.objects.create(
            school=copy.book.school, copy=copy, student=student,
            loan_type="student", issued_by=request.user, due_date=due, notes=notes,
        )
        notify(request.user, copy.book.school,
               f"Library: {copy.book.title} ({copy.barcode}) issued to {student.name} — due {due}.",
               to_email=settings.reminder_email or None)
        # Fulfil any active reservation for this book/student.
        BookReservation.objects.filter(
            book=copy.book, student=student, status__in=["waiting", "ready"]
        ).update(status="fulfilled", fulfilled_at=timezone.now())
    copy.status = "borrowed"
    copy.save(update_fields=["status"])
    return loan, None


def _complete_return(loan, request, settings, days_overdue=None):
    # Capture lateness while the loan is still marked borrowed.
    days = days_overdue if days_overdue is not None else loan.days_overdue
    loan.status = "returned"
    loan.returned_at = timezone.now()
    loan.save(update_fields=["status", "returned_at"])
    loan.copy.status = "available"
    loan.copy.save(update_fields=["status"])
    fine = fine_for_late_return(loan, settings, days_overdue=days)
    notify(request.user, loan.school,
           f"Library: {loan.copy.book.title} ({loan.copy.barcode}) returned by {loan.borrower_display()}."
           + (f" Late fine {settings.currency} {fine.amount:.2f} recorded." if fine else ""),
           to_email=settings.reminder_email or None)
    # Promote the earliest waiting reservation for this book.
    reservation = BookReservation.objects.filter(
        book=loan.copy.book, status="waiting"
    ).order_by("created_at").first()
    if reservation:
        reservation.status = "ready"
        reservation.save(update_fields=["status"])
        notify(request.user, loan.school,
               f"Library: '{reservation.book.title}' is ready for pickup by {reservation.student.name}.")
    return fine


# =========================================================
# DASHBOARD (HUB)
# =========================================================
@require_perm("can_access_library")
@library_gate
def dashboard(request):
    # Teachers get the teacher-facing Academic hub (recommendations,
    # reading assignments, classroom reservations) — not the librarian desk.
    if (getattr(request.user, "role", None) == "teacher"
            and not request.user.is_superuser):
        return redirect("module_library:academic")
    school = school_for(request)
    today = timezone.localdate()
    settings = library_settings_for(school)

    all_books = scoped(Book.objects.all(), school)
    all_copies = BookCopy.objects.filter(book__in=all_books)
    active_loans = scoped(BookLoan.objects.filter(status="borrowed"), school)
    overdue = active_loans.filter(due_date__lt=today)
    unpaid_fines = scoped(BookFine.objects.filter(status="unpaid"), school)
    total_fines = unpaid_fines.aggregate(total=Sum("amount"))["total"] or 0
    reservations_waiting = scoped(BookReservation.objects.filter(status__in=["waiting", "ready"]), school).count()

    popular_ids = active_loans.values("copy__book").distinct()[:6]
    popular_books = all_books.filter(id__in=popular_ids).annotate(
        borrow_count=Count("copies__loans")
    ).order_by("-borrow_count", "title")[:6]

    recent_books = all_books.order_by("-created_at")[:6]
    recent_loans = active_loans.select_related("copy__book", "student", "borrower_user").order_by("-borrowed_at")[:12]

    context = {
        "today": today,
        "settings": settings,
        "total_titles": all_books.count(),
        "total_copies": all_copies.count(),
        "available_copies": all_copies.filter(status="available").count(),
        "borrowed_copies": all_copies.filter(status="borrowed").count(),
        "lost_copies": all_copies.filter(status="lost").count(),
        "overdue_count": overdue.count(),
        "active_loans_count": active_loans.count(),
        "total_fines": total_fines,
        "unpaid_fines_count": unpaid_fines.count(),
        "reservations_waiting": reservations_waiting,
        "popular_books": popular_books,
        "recent_books": recent_books,
        "recent_loans": recent_loans,
        "ebook_count": scoped(EBook.objects.all(), school).count(),
        "students": scoped(Student.objects.all(), school).order_by("name"),
    }
    return render(request, "library/dashboard.html", context)


# =========================================================
# CATALOG (OPAC)
# =========================================================
@library_gate
def catalog(request):
    school = school_for(request)
    books = scoped(Book.objects.all(), school)
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    status = request.GET.get("status", "").strip()
    sort = request.GET.get("sort", "newest")

    if q:
        books = books.filter(
            Q(title__icontains=q) | Q(isbn__icontains=q) | Q(subject__icontains=q)
            | Q(language__icontains=q) | Q(description__icontains=q)
            | Q(author__name__icontains=q) | Q(publisher__name__icontains=q)
        )
    if category:
        books = books.filter(category=category)
    if status == "available":
        books = books.filter(copies__status="available").distinct()
    elif status == "borrowed":
        books = books.filter(copies__status="borrowed").distinct()
    elif status == "new":
        books = books.filter(created_at__gte=timezone.now() - timedelta(days=30))

    books = _annotated_books(books)
    if sort == "title":
        books = books.order_by("title")
    elif sort == "popular":
        books = books.order_by("-total_loans", "title")
    elif sort == "rating":
        books = books.order_by("-average_rating", "title")
    else:
        books = books.order_by("-created_at", "title")

    paginator = Paginator(books, 24)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "page_obj": page_obj,
        "books": page_obj.object_list,
        "categories": scoped(LibraryCategory.objects.all(), school),
        "query": q,
        "selected_category": category,
        "selected_status": status,
        "selected_sort": sort,
        "category_choices": Book.CATEGORY_CHOICES,
        "today": timezone.localdate(),
        "students": scoped(Student.objects.all(), school).order_by("name"),
    }
    return render(request, "library/catalog.html", context)


@library_gate
def book_detail(request, book_id):
    school = school_for(request)
    book = get_object_or_404(Book, pk=book_id) if school is None else get_object_or_404(Book, pk=book_id, school=school)
    copies = book.copies.all()
    reviews = book.reviews.select_related("student").order_by("-created_at")[:20]

    # "Students who borrowed this also borrowed…"
    related_ids = BookLoan.objects.filter(
        copy__book=book, status="returned"
    ).exclude(student__isnull=True).values_list("student", flat=True).distinct()[:50]
    also_borrowed = (BookLoan.objects.filter(
        student_id__in=list(related_ids), copy__book__school=book.school
    ).exclude(copy__book=book).values_list("copy__book", flat=True).distinct()[:5])

    recommendations = book.teacher_recommendations.select_related("teacher", "student_class")

    context = {
        "book": book,
        "copies": copies,
        "reviews": reviews,
        "also_borrowed": Book.objects.filter(id__in=list(also_borrowed)),
        "recommendations": recommendations,
        "students": scoped(Student.objects.all(), school).order_by("name"),
        "today": timezone.localdate(),
    }
    return render(request, "library/book_detail.html", context)


# =========================================================
# ADD BOOK / COPY / REVIEW / GOOGLE BOOKS (existing flows)
# =========================================================
@library_gate
def add_book(request):
    if request.method != "POST":
        return redirect("module_library:dashboard")
    if getattr(request.user, "role", None) == "teacher" and not (
            request.user.is_superuser):
        messages.error(request, "Library desk operations are handled by the school admin / librarian.")
        return redirect("module_library:academic")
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
    return redirect("module_library:catalog")


@library_gate
def add_copy(request, book_id):
    if getattr(request.user, "role", None) == "teacher" and not (
            request.user.is_superuser):
        messages.error(request, "Library desk operations are handled by the school admin / librarian.")
        return redirect("module_library:academic")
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
    return redirect("module_library:book_detail", book_id=book.id)


@library_gate
@require_POST
def add_review(request, book_id):
    school = school_for(request)
    book = get_object_or_404(Book, pk=book_id) if school is None else get_object_or_404(Book, pk=book_id, school=school)
    student = (get_object_or_404(Student, pk=request.POST.get("student_id"))
               if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school))
    BookReview.objects.update_or_create(
        book=book,
        student=student,
        defaults={
            "rating": max(1, min(5, int(request.POST.get("rating", 5)))),
            "review": request.POST.get("review", "").strip(),
        },
    )
    messages.success(request, "The review was saved.")
    return redirect("module_library:book_detail", book_id=book.id)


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


# =========================================================
# QR / BARCODES
# =========================================================
@library_gate
def copy_qr(request, copy_id):
    school = school_for(request)
    copy = get_object_or_404(BookCopy, pk=copy_id) if school is None else get_object_or_404(BookCopy, pk=copy_id, book__school=school)
    buffer = make_qr_png(copy_qr_payload(copy.barcode))
    return HttpResponse(buffer.getvalue(), content_type="image/png")


@library_gate
def student_qr(request, student_id):
    school = school_for(request)
    student = get_object_or_404(Student, pk=student_id) if school is None else get_object_or_404(Student, pk=student_id, school=school)
    buffer = make_qr_png(student_qr_payload(student.student_id))
    return HttpResponse(buffer.getvalue(), content_type="image/png")


@library_gate
def student_lookup(request):
    student = resolve_student_identifier(request.GET.get("q", ""), school_for(request))
    if not student:
        return JsonResponse({"error": "No student found."}, status=404)
    return JsonResponse({"id": student.id, "name": student.name, "student_id": student.student_id,
                         "school": student.school.name if student.school else ""})


@library_gate
def copy_lookup(request):
    copy = resolve_copy_barcode(request.GET.get("q", ""))
    if not copy:
        return JsonResponse({"error": "No copy found for that barcode."}, status=404)
    return JsonResponse({"id": copy.id, "barcode": copy.barcode, "book": copy.book.title,
                         "status": copy.get_status_display()})


# =========================================================
# CHECKOUT / RETURNS (SCAN FLOW)
# =========================================================
@library_gate
def checkout(request):
    school = school_for(request)
    settings = library_settings_for(school)
    if request.method == "POST":
        if getattr(request.user, "role", None) == "teacher" and not (
                request.user.is_superuser):
            messages.error(request, "Library desk operations are handled by the school admin / librarian.")
            return redirect("module_library:academic")
        student = resolve_student_identifier(request.POST.get("student"), school)
        copy = resolve_copy_barcode(request.POST.get("barcode"))
        loan_type = request.POST.get("loan_type", "student")
        if not student and loan_type != "staff":
            messages.error(request, "Student not found. Check the ID / QR code.")
        elif not copy:
            messages.error(request, "Copy not found. Check the barcode / QR code.")
        elif copy.status != "available":
            messages.error(request, f"This copy is not available (status: {copy.get_status_display()}).")
        else:
            loan, error = _issue_copy(
                copy, student, request, settings,
                loan_type=loan_type,
                due_date=request.POST.get("due_date") or None,
                notes=request.POST.get("notes", "").strip(),
            )
            if error:
                messages.error(request, f"Cannot issue: {error}")
            else:
                messages.success(request, f"Issued {copy.book.title} ({copy.barcode}) to {loan.borrower_display()} — due {loan.due_date}.")
                return redirect("module_library:loans")
    context = {
        "students": scoped(Student.objects.all(), school).order_by("name"),
        "settings": settings,
        "today": timezone.localdate(),
    }
    return render(request, "library/checkout.html", context)


@library_gate
def returns(request):
    school = school_for(request)
    settings = library_settings_for(school)
    if request.method == "POST":
        copy = resolve_copy_barcode(request.POST.get("barcode"))
        if not copy:
            messages.error(request, "Copy not found. Check the barcode / QR code.")
        else:
            loan = copy.loans.filter(status="borrowed").first()
            if not loan:
                messages.error(request, f"No active loan for {copy.barcode}.")
            else:
                fine = _complete_return(loan, request, settings)
                msg = f"Returned {copy.book.title} ({copy.barcode})."
                if fine:
                    msg += f" Late by {fine.days_overdue} day(s) — fine {settings.currency} {fine.amount:.2f}."
                messages.success(request, msg)
                return redirect("module_library:loans")
    context = {"settings": settings, "today": timezone.localdate()}
    return render(request, "library/returns.html", context)


@library_gate
@require_POST
def issue_copy(request, copy_id):
    """Existing direct-issue route (from catalog buttons)."""
    if getattr(request.user, "role", None) == "teacher" and not (
            request.user.is_superuser):
        messages.error(request, "Library desk operations are handled by the school admin / librarian.")
        return redirect("module_library:academic")
    school = school_for(request)
    copy = get_object_or_404(BookCopy, pk=copy_id) if school is None else get_object_or_404(BookCopy, pk=copy_id, book__school=school)
    settings = library_settings_for(school)
    student_id = request.POST.get("student_id")
    student = get_object_or_404(Student, pk=student_id) if school is None else get_object_or_404(Student, pk=student_id, school=school)
    if copy.status != "available":
        messages.error(request, "This copy is no longer available.")
    else:
        loan, error = _issue_copy(
            copy, student, request, settings,
            loan_type=request.POST.get("loan_type", "student"),
            due_date=request.POST.get("due_date") or None,
            notes=request.POST.get("notes", "").strip(),
        )
        if error:
            messages.error(request, f"Cannot issue: {error}")
        else:
            messages.success(request, f"{copy.book.title} issued to {loan.borrower_display()} — due {loan.due_date}.")
    return redirect("module_library:book_detail", copy.book.id)


@library_gate
@require_POST
def return_loan(request, loan_id):
    if getattr(request.user, "role", None) == "teacher" and not (
            request.user.is_superuser):
        messages.error(request, "Library desk operations are handled by the school admin / librarian.")
        return redirect("module_library:academic")
    school = school_for(request)
    loan = get_object_or_404(BookLoan, pk=loan_id) if school is None else get_object_or_404(BookLoan, pk=loan_id, school=school)
    if loan.status != "borrowed":
        messages.error(request, "This loan is already closed.")
    else:
        fine = _complete_return(loan, request, library_settings_for(school))
        msg = f"{loan.copy.book.title} has been returned."
        if fine:
            msg += f" Late fine {fine.amount:.2f} recorded."
        messages.success(request, msg)
    return redirect("module_library:loans")


@library_gate
@require_POST
def renew_loan(request, loan_id):
    if getattr(request.user, "role", None) == "teacher" and not (
            request.user.is_superuser):
        messages.error(request, "Library desk operations are handled by the school admin / librarian.")
        return redirect("module_library:academic")
    school = school_for(request)
    loan = get_object_or_404(BookLoan, pk=loan_id) if school is None else get_object_or_404(BookLoan, pk=loan_id, school=school)
    settings = library_settings_for(school)
    if loan.status != "borrowed":
        messages.error(request, "Only active loans can be renewed.")
    elif loan.renewal_count >= settings.max_renewals:
        messages.error(request, f"Maximum renewals ({settings.max_renewals}) reached.")
    elif loan.is_overdue:
        messages.error(request, "Overdue books cannot be renewed — please return them first.")
    elif BookReservation.objects.filter(book=loan.copy.book, status="waiting").exists():
        messages.error(request, "Another reader has reserved this book, so it cannot be renewed.")
    else:
        days = settings.due_days_for(loan.loan_type)
        old_due = loan.due_date
        new_due = (timezone.localdate() if not old_due or old_due < timezone.localdate() else old_due) + timedelta(days=days)
        loan.due_date = new_due
        loan.renewal_count += 1
        loan.save(update_fields=["due_date", "renewal_count"])
        messages.success(request, f"Renewed until {new_due} (renewal {loan.renewal_count}/{settings.max_renewals}).")
    return redirect("module_library:loans")


@library_gate
@require_POST
def mark_lost(request, loan_id):
    if getattr(request.user, "role", None) == "teacher" and not (
            request.user.is_superuser):
        messages.error(request, "Library desk operations are handled by the school admin / librarian.")
        return redirect("module_library:academic")
    school = school_for(request)
    loan = get_object_or_404(BookLoan, pk=loan_id) if school is None else get_object_or_404(BookLoan, pk=loan_id, school=school)
    if loan.status != "borrowed":
        messages.error(request, "Only active loans can be marked lost.")
    else:
        loan.status = "lost"
        loan.save(update_fields=["status"])
        loan.copy.status = "lost"
        loan.copy.save(update_fields=["status"])
        settings = library_settings_for(school)
        replace_cost = request.POST.get("replacement_cost") or None
        amount = 0
        if replace_cost:
            try:
                amount = float(replace_cost)
            except (TypeError, ValueError):
                amount = 0
        fine = BookFine.objects.create(
            school=loan.school, loan=loan, student=loan.student, borrower_user=loan.borrower_user,
            reason="lost", days_overdue=loan.days_overdue,
            amount=amount if amount > 0 else settings.fine_rate_per_day * 30,
            notes="Lost book — replacement charge",
        )
        messages.success(request, f"Marked as lost. Fine {settings.currency} {fine.amount:.2f} recorded.")
    return redirect("module_library:loans")


# =========================================================
# LOANS
# =========================================================
@library_gate
def loans(request):
    school = school_for(request)
    tab = request.GET.get("tab", "active")
    qs = scoped(BookLoan.objects.select_related("copy__book", "student", "borrower_user"), school)
    if tab == "active":
        qs = qs.filter(status="borrowed")
    elif tab == "overdue":
        qs = qs.filter(status="borrowed", due_date__lt=timezone.localdate())
    elif tab == "history":
        qs = qs.exclude(status="borrowed")
    else:
        qs = qs.all()
    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    context = {
        "page_obj": page_obj,
        "loans": page_obj.object_list,
        "tab": tab,
        "today": timezone.localdate(),
        "settings": library_settings_for(school),
        "max_renewals": library_settings_for(school).max_renewals,
    }
    return render(request, "library/loans.html", context)


# =========================================================
# RESERVATIONS
# =========================================================
@library_gate
@require_POST
def reserve_book(request, book_id):
    school = school_for(request)
    book = get_object_or_404(Book, pk=book_id) if school is None else get_object_or_404(Book, pk=book_id, school=school)
    student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
    BookReservation.objects.get_or_create(school=book.school, book=book, student=student, status="waiting")
    messages.success(request, f"'{book.title}' reserved for {student.name}.")
    return redirect("module_library:book_detail", book.id)


@library_gate
def reservations(request):
    school = school_for(request)
    qs = scoped(BookReservation.objects.select_related("book", "student"), school)
    waiting = qs.filter(status="waiting")
    ready = qs.filter(status="ready")
    fulfilled = qs.filter(status__in=["fulfilled", "cancelled"])[:20]
    context = {
        "waiting": waiting,
        "ready": ready,
        "fulfilled": fulfilled,
        "students": scoped(Student.objects.all(), school).order_by("name"),
        "today": timezone.localdate(),
    }
    return render(request, "library/reservations.html", context)


@library_gate
@require_POST
def cancel_reservation(request, reservation_id):
    school = school_for(request)
    reservation = get_object_or_404(BookReservation, pk=reservation_id) if school is None else get_object_or_404(BookReservation, pk=reservation_id, school=school)
    reservation.status = "cancelled"
    reservation.save(update_fields=["status"])
    messages.success(request, "Reservation cancelled.")
    return redirect("module_library:reservations")


@library_gate
@require_POST
def fulfill_reservation(request, reservation_id):
    school = school_for(request)
    reservation = get_object_or_404(BookReservation, pk=reservation_id) if school is None else get_object_or_404(BookReservation, pk=reservation_id, school=school)
    copy_id = request.POST.get("copy_id")
    copy = get_object_or_404(BookCopy, pk=copy_id) if school is None else get_object_or_404(BookCopy, pk=copy_id, book__school=school)
    if copy.book_id != reservation.book_id:
        messages.error(request, "That copy belongs to a different book.")
    elif copy.status != "available":
        messages.error(request, "That copy is not available.")
    else:
        loan, error = _issue_copy(copy, reservation.student, request, library_settings_for(school),
                                  loan_type="student", notes="Reservation pickup")
        if error:
            messages.error(request, f"Cannot issue: {error}")
        else:
            messages.success(request, f"Issued to {reservation.student.name} — due {loan.due_date}.")
    return redirect("module_library:reservations")


# =========================================================
# FINES
# =========================================================
@library_gate
def fines(request):
    school = school_for(request)
    qs = scoped(BookFine.objects.select_related("loan__copy__book", "student"), school)
    tab = request.GET.get("tab", "unpaid")
    if tab == "paid":
        qs = qs.filter(status__in=["paid", "waived"])
    else:
        qs = qs.filter(status="unpaid")
    totals = scoped(BookFine.objects.all(), school).aggregate(
        total=Sum("amount"), unpaid=Sum("amount", filter=Q(status="unpaid"))
    )
    context = {
        "fines": qs[:200],
        "tab": tab,
        "total_amount": totals["total"] or 0,
        "unpaid_amount": totals["unpaid"] or 0,
        "settings": library_settings_for(school),
        "students": scoped(Student.objects.all(), school).order_by("name"),
    }
    return render(request, "library/fines.html", context)


@library_gate
@require_POST
def pay_fine(request, fine_id):
    school = school_for(request)
    fine = get_object_or_404(BookFine, pk=fine_id) if school is None else get_object_or_404(BookFine, pk=fine_id, school=school)
    if fine.status == "unpaid":
        fine.status = "paid"
        fine.payment_method = request.POST.get("payment_method", "").strip()
        fine.paid_at = timezone.now()
        fine.save(update_fields=["status", "payment_method", "paid_at"])
        messages.success(request, f"Fine of {fine.amount} recorded as paid.")
    return redirect("module_library:fines")


@library_gate
@require_POST
def waive_fine(request, fine_id):
    school = school_for(request)
    fine = get_object_or_404(BookFine, pk=fine_id) if school is None else get_object_or_404(BookFine, pk=fine_id, school=school)
    if fine.status == "unpaid":
        fine.status = "waived"
        fine.notes = (fine.notes + " | Waived").strip(" |")
        fine.save(update_fields=["status", "notes"])
        messages.success(request, "Fine waived.")
    return redirect("module_library:fines")


# =========================================================
# DIGITAL LIBRARY
# =========================================================
def _ebook_allowed(request, ebook):
    """Enrolled students & staff of the same school (superusers bypass)."""
    if request.user.is_superuser:
        return True
    if ebook.access == "public":
        return True
    school = school_for(request)
    return school is not None and ebook.school_id == school.id


@library_gate
def digital_library(request):
    school = school_for(request)
    ebooks = scoped(EBook.objects.select_related("uploader"), school)
    context = {
        "ebooks": ebooks[:200],
        "total_downloads": ebooks.aggregate(total=Sum("download_count"))["total"] or 0,
    }
    return render(request, "library/digital.html", context)


@library_gate
@require_POST
def upload_ebook(request):
    school = school_for(request)
    if not school and request.user.is_superuser:
        school = School.objects.first()
    if not school:
        messages.error(request, "A school must be selected before uploading resources.")
        return redirect("module_library:digital_library")
    title = request.POST.get("title", "").strip()
    file = request.FILES.get("file")
    if not title or not file:
        messages.error(request, "Title and file are required.")
    else:
        EBook.objects.create(
            school=school,
            title=title,
            resource_type=request.POST.get("resource_type", "ebook"),
            subject=request.POST.get("subject", "").strip(),
            description=request.POST.get("description", "").strip(),
            file=file,
            access=request.POST.get("access", "enrolled"),
            uploader=request.user,
        )
        messages.success(request, f"'{title}' uploaded to the digital library.")
    return redirect("module_library:digital_library")


@library_gate
def read_ebook(request, ebook_id):
    school = school_for(request)
    ebook = get_object_or_404(EBook, pk=ebook_id) if school is None else get_object_or_404(EBook, pk=ebook_id, school=school)
    if not _ebook_allowed(request, ebook):
        messages.error(request, "You do not have access to this resource.")
        return redirect("module_library:digital_library")
    ReadingHistory.objects.create(school=ebook.school, user=request.user, ebook=ebook, action="view")
    return render(request, "library/read_ebook.html", {"ebook": ebook})


@library_gate
def download_ebook(request, ebook_id):
    school = school_for(request)
    ebook = get_object_or_404(EBook, pk=ebook_id) if school is None else get_object_or_404(EBook, pk=ebook_id, school=school)
    if not _ebook_allowed(request, ebook):
        messages.error(request, "You do not have access to this resource.")
        return redirect("module_library:digital_library")
    ReadingHistory.objects.create(school=ebook.school, user=request.user, ebook=ebook, action="download")
    EBook.objects.filter(pk=ebook.pk).update(download_count=ebook.download_count + 1)
    import os
    filename = os.path.basename(ebook.file.name)
    return FileResponse(ebook.file.open("rb"), as_attachment=True, filename=filename)


# =========================================================
# SELF-SERVICE KIOSK
# =========================================================
@library_gate
def kiosk(request):
    school = school_for(request)
    student = resolve_student_identifier(request.GET.get("student", ""), school)
    context = {
        "student": student,
        "today": timezone.localdate(),
        "settings": library_settings_for(school),
        "search": request.GET.get("student", ""),
        "students": scoped(Student.objects.all(), school).order_by("name"),
    }
    if student:
        context["loans"] = student.library_loans.filter(status="borrowed").select_related("copy__book")
        context["fines"] = student.library_fines.filter(status="unpaid")
        context["reservations"] = student.library_reservations.filter(status__in=["waiting", "ready"])
        context["total_fines"] = student.library_fines.filter(status="unpaid").aggregate(t=Sum("amount"))["t"] or 0
    return render(request, "library/kiosk.html", context)


# =========================================================
# ANALYTICS
# =========================================================
@library_gate
def analytics(request):
    school = school_for(request)
    today = timezone.localdate()
    all_loans = scoped(BookLoan.objects.all(), school)
    active_loans = all_loans.filter(status="borrowed")
    returned_loans = all_loans.filter(status="returned")
    all_copies = BookCopy.objects.filter(book__school=school) if school else BookCopy.objects.all()

    most_borrowed = Book.objects.filter(copies__loans__in=returned_loans).annotate(
        n=Count("copies__loans")
    ).order_by("-n", "title")[:10]

    by_category = returned_loans.values("copy__book__category").annotate(n=Count("id")).order_by("-n")

    month_labels, month_counts = [], []
    for i in range(5, -1, -1):
        month_start = today.replace(day=1) - timedelta(days=30 * i)
        month_end = (month_start + timedelta(days=31)).replace(day=1)
        month_labels.append(month_start.strftime("%b %Y"))
        month_counts.append(all_loans.filter(borrowed_at__gte=month_start, borrowed_at__lt=month_end).count())

    active_borrowers = Student.objects.filter(library_loans__status="borrowed").distinct().count()
    all_students = Student.objects.filter(school=school) if school else Student.objects.all()
    returned_student_ids = returned_loans.exclude(student__isnull=True).values_list("student_id", flat=True).distinct()
    low_usage = all_students.exclude(id__in=returned_student_ids).count()

    subject_demand = Book.objects.filter(copies__loans__in=returned_loans).exclude(subject="").values("subject").annotate(
        n=Count("copies__loans"), titles=Count("id", distinct=True)
    ).order_by("-n")[:10]

    purchase_suggestions = Book.objects.filter(
        Q(reservations__status__in=["waiting", "ready"])
    ).annotate(reservation_count=Count("reservations", filter=Q(reservations__status__in=["waiting", "ready"])),
               copies_n=Count("copies", distinct=True)).order_by("-reservation_count")[:10]

    overdue_loans = active_loans.filter(due_date__lt=today)

    context = {
        "today": today,
        "total_loans": all_loans.count(),
        "active_loans": active_loans.count(),
        "overdue_loans": overdue_loans.count(),
        "active_borrowers": active_borrowers,
        "low_usage": low_usage,
        "total_fines": scoped(BookFine.objects.filter(status="unpaid"), school).aggregate(t=Sum("amount"))["t"] or 0,
        "most_borrowed": most_borrowed,
        "by_category": by_category,
        "subject_demand": subject_demand,
        "purchase_suggestions": purchase_suggestions,
        "category_labels_json": json.dumps([Book.CATEGORY_CHOICES[i][1] for i in range(len(Book.CATEGORY_CHOICES))]),
        "month_labels_json": json.dumps(month_labels),
        "month_counts_json": json.dumps(month_counts),
        "category_counts_json": json.dumps([returned_loans.filter(copy__book__category=c[0]).count() for c in Book.CATEGORY_CHOICES]),
        "top_titles_json": json.dumps([b.title for b in most_borrowed]),
        "top_counts_json": json.dumps([b.n for b in most_borrowed]),
        "all_copies": all_copies.count(),
        "borrowed_copies": all_copies.filter(status="borrowed").count(),
    }
    return render(request, "library/analytics.html", context)


# =========================================================
# REPORTS (EXCEL / PDF)
# =========================================================
@library_gate
def reports(request):
    school = school_for(request)
    from_date = request.GET.get("from") or ""
    to_date = request.GET.get("to") or ""
    qs = scoped(BookLoan.objects.select_related("copy__book", "student", "borrower_user"), school)
    if from_date:
        qs = qs.filter(borrowed_at__date__gte=from_date)
    if to_date:
        qs = qs.filter(borrowed_at__date__lte=to_date)
    context = {
        "loans": qs.order_by("-borrowed_at")[:300],
        "from_date": from_date,
        "to_date": to_date,
        "today": timezone.localdate(),
        "school": school,
        "summary": {
            "total": qs.count(),
            "active": qs.filter(status="borrowed").count(),
            "returned": qs.filter(status="returned").count(),
            "lost": qs.filter(status="lost").count(),
            "fines": scoped(BookFine.objects.all(), school).aggregate(t=Sum("amount"))["t"] or 0,
        },
    }
    return render(request, "library/reports.html", context)


@library_gate
def borrowings_excel(request):
    school = school_for(request)
    from_date = request.GET.get("from") or ""
    to_date = request.GET.get("to") or ""
    qs = scoped(BookLoan.objects.select_related("copy__book", "student", "borrower_user"), school)
    if from_date:
        qs = qs.filter(borrowed_at__date__gte=from_date)
    if to_date:
        qs = qs.filter(borrowed_at__date__lte=to_date)

    wb = Workbook()
    ws = wb.active
    ws.title = "Borrowings"
    header_fill = PatternFill("solid", fgColor="163A5F")
    header_font = Font(color="FFFFFF", bold=True)
    headers = ["Book", "Barcode", "Borrower", "Type", "Borrowed", "Due", "Returned", "Status", "Renewals"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")
    for row, loan in enumerate(qs.order_by("-borrowed_at"), 2):
        values = [loan.copy.book.title, loan.copy.barcode, loan.borrower_display(),
                  loan.get_loan_type_display(),
                  loan.borrowed_at.strftime("%Y-%m-%d %H:%M"),
                  loan.due_date.isoformat() if loan.due_date else "",
                  loan.returned_at.strftime("%Y-%m-%d %H:%M") if loan.returned_at else "",
                  loan.get_status_display(), loan.renewal_count]
        for col, v in enumerate(values, 1):
            ws.cell(row=row, column=col, value=v)
    ws.auto_filter.ref = ws.dimensions
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 26
    for col in "DEFGH":
        ws.column_dimensions[col].width = 16

    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="library_borrowings.xlsx"'
    wb.save(response)
    return response


def _export_brand(school, title, subtitle=""):
    """Client masthead for library report exports: logo, client name and the
    report title. No dashboard KPI cards travel to a printed report."""
    logo = ""
    if school is not None:
        try:
            logo = school.logo.path if getattr(school, "logo", None) else ""
        except Exception:  # pragma: no cover - branding is best effort
            logo = ""
    return {
        "name": school.name if school is not None else "EduData Hub",
        "logo": logo,
        "title": title,
        "subtitle": subtitle,
        "generated": timezone.now().strftime("%d %b %Y"),
    }


def _report_chart(title, headers, rows):
    """The report's own data as a chart, ready to embed in a PDF template."""
    try:
        import base64
        from results.analytics import _chart_png
        png = _chart_png({
            "title": title, "headers": headers,
            "rows": [list(r) for r in rows[:40]],
        })
        if png:
            return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    except Exception:  # pragma: no cover - chart is best effort
        pass
    return ""


def _pdf_response(request, template, context, filename):
    html = render_to_string(template, context, request=request)
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    pisa.CreatePDF(html, dest=response)
    return response


@library_gate
def overdue_pdf(request):
    school = school_for(request)
    today = timezone.localdate()
    overdue = scoped(BookLoan.objects.filter(status="borrowed", due_date__lt=today).select_related("copy__book", "student", "borrower_user"), school)
    context = {
        "overdue": overdue,
        "today": today,
        "school": school,
        "currency": library_settings_for(school).currency,
        "brand": _export_brand(school, "Overdue Borrowings Report"),
        "chart_png": _report_chart(
            "Overdue days by loan",
            ["Loan", "Days overdue"],
            [[f"{loan.copy.book.title}"[:24],
              max((today - loan.due_date).days, 0)]
             for loan in overdue[:40]],
        ),
    }
    return _pdf_response(request, "library/pdf/overdue.html", context, "library_overdue_report.pdf")


@library_gate
def annual_pdf(request):
    school = school_for(request)
    today = timezone.localdate()
    all_loans = scoped(BookLoan.objects.all(), school)
    year = today.year
    year_loans = all_loans.filter(borrowed_at__year=year)
    context = {
        "school": school,
        "today": today,
        "year": year,
        "total_borrowed": year_loans.count(),
        "returned": year_loans.filter(status="returned").count(),
        "active": year_loans.filter(status="borrowed").count(),
        "new_books": scoped(Book.objects.filter(created_at__year=year), school).count(),
        "total_titles": scoped(Book.objects.all(), school).count(),
        "total_copies": BookCopy.objects.filter(book__school=school).count() if school else BookCopy.objects.count(),
        "fines": scoped(BookFine.objects.filter(created_at__year=year), school).aggregate(t=Sum("amount"))["t"] or 0,
        "popular": Book.objects.filter(copies__loans__borrowed_at__year=year).annotate(n=Count("copies__loans")).order_by("-n", "title")[:10],
        "brand": _export_brand(school, "Annual Library Report", str(year)),
    }
    context["chart_png"] = _report_chart(
        f"Most borrowed books in {year}",
        ["Book", "Borrowings"],
        [[book.title[:24], book.n] for book in context["popular"]],
    )
    return _pdf_response(request, "library/pdf/annual.html", context, "library_annual_report.pdf")


# =========================================================
# RESOURCES (PERIODICALS / AV / EQUIPMENT) + CLASSROOM RESERVES
# =========================================================
@library_gate
def resources(request):
    school = school_for(request)
    if request.method == "POST":
        title = request.POST.get("title", "").strip()
        if title:
            LibraryResource.objects.create(
                school=school,
                resource_type=request.POST.get("resource_type", "periodical"),
                title=title,
                details=request.POST.get("details", "").strip(),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Resource added.")
        else:
            messages.error(request, "Title is required.")
        return redirect("module_library:resources")
    context = {
        "resources": scoped(LibraryResource.objects.all(), school),
        "reserves": scoped(ClassroomReserve.objects.select_related("book", "student_class"), school),
        "books": scoped(Book.objects.all(), school).order_by("title"),
        "classes": SchoolClass.objects.filter(school=school).order_by("name") if school else SchoolClass.objects.all(),
        "today": timezone.localdate(),
    }
    return render(request, "library/resources.html", context)


@library_gate
@require_POST
def toggle_resource(request, resource_id):
    school = school_for(request)
    resource = get_object_or_404(LibraryResource, pk=resource_id) if school is None else get_object_or_404(LibraryResource, pk=resource_id, school=school)
    if resource.status == "available":
        resource.status = "borrowed"
        resource.borrowed_to = request.POST.get("borrowed_to", "").strip()
        resource.borrowed_on = timezone.localdate()
        resource.expected_return = request.POST.get("expected_return") or None
        messages.success(request, f"'{resource.title}' marked as borrowed.")
    else:
        resource.status = "available"
        resource.borrowed_to = ""
        resource.borrowed_on = None
        resource.expected_return = None
        messages.success(request, f"'{resource.title}' returned.")
    resource.save()
    return redirect("module_library:resources")


@library_gate
@require_POST
def add_classroom_reserve(request):
    school = school_for(request)
    if not school:
        messages.error(request, "A school must be selected.")
        return redirect("module_library:resources")
    book = get_object_or_404(Book, pk=request.POST.get("book_id"), school=school)
    student_class = get_object_or_404(SchoolClass, pk=request.POST.get("class_id"), school=school)
    ClassroomReserve.objects.create(
        school=school, book=book, student_class=student_class,
        reserved_from=request.POST.get("reserved_from") or timezone.localdate(),
        reserved_to=request.POST.get("reserved_to") or None,
        notes=request.POST.get("notes", "").strip(),
        created_by=request.user,
    )
    messages.success(request, f"'{book.title}' reserved for {student_class.name}.")
    return redirect("module_library:resources")


# =========================================================
# ACADEMIC INTEGRATION (RECOMMENDATIONS & ASSIGNMENTS)
# =========================================================
@library_gate
def academic(request):
    school = school_for(request)
    if request.method == "POST":
        book = get_object_or_404(Book, pk=request.POST.get("book_id"), school=school) if school else get_object_or_404(Book, pk=request.POST.get("book_id"))
        kind = request.POST.get("kind")
        teacher = None
        teacher_id = request.POST.get("teacher_id")
        if teacher_id:
            # Never attach another school's teacher to this school's record.
            teacher = (
                Teacher.objects.filter(pk=teacher_id, school=school).first()
                if school is not None
                else Teacher.objects.filter(pk=teacher_id).first()
            )
        student_class = None
        class_id = request.POST.get("class_id")
        if class_id:
            student_class = (SchoolClass.objects.filter(pk=class_id).first()
                             if school is None else SchoolClass.objects.filter(pk=class_id, school=school).first())
        if kind == "recommendation":
            TeacherRecommendation.objects.create(
                school=book.school, book=book, teacher=teacher, student_class=student_class,
                message=request.POST.get("message", "").strip(),
            )
            messages.success(request, "Recommendation recorded.")
        else:
            ReadingAssignment.objects.create(
                school=book.school, book=book, teacher=teacher, student_class=student_class,
                instructions=request.POST.get("message", "").strip(),
                due_date=request.POST.get("due_date") or None,
            )
            messages.success(request, "Reading assignment created.")
        return redirect("module_library:academic")
    context = {
        "recommendations": scoped(TeacherRecommendation.objects.select_related("book", "teacher", "student_class"), school),
        "assignments": scoped(ReadingAssignment.objects.select_related("book", "teacher", "student_class"), school),
        "books": scoped(Book.objects.all(), school).order_by("title"),
        "teachers": Teacher.objects.filter(school=school).order_by("full_name") if school else Teacher.objects.all(),
        "classes": SchoolClass.objects.filter(school=school).order_by("name") if school else SchoolClass.objects.all(),
        "today": timezone.localdate(),
    }
    return render(request, "library/academic.html", context)


# =========================================================
# SETTINGS
# =========================================================
@library_gate
def settings_view(request):
    if (getattr(request.user, "role", None) == "teacher"
            and not request.user.is_superuser):
        messages.error(request, "Library settings are managed by the school admin.")
        return redirect("module_library:academic")
    school = school_for(request)
    if not school and request.user.is_superuser:
        school = School.objects.first()
    if not school:
        messages.error(request, "A school must be selected.")
        return redirect("module_library:dashboard")
    obj = LibrarySettings.for_school(school)
    if request.method == "POST":
        try:
            obj.fine_rate_per_day = request.POST.get("fine_rate_per_day") or obj.fine_rate_per_day
            obj.currency = request.POST.get("currency", "KES").strip() or "KES"
            obj.student_loan_days = int(request.POST.get("student_loan_days") or 14)
            obj.staff_loan_days = int(request.POST.get("staff_loan_days") or 30)
            obj.max_renewals = int(request.POST.get("max_renewals") or 2)
            obj.max_active_loans = int(request.POST.get("max_active_loans") or 5)
            obj.lost_book_replacement = request.POST.get("lost_book_replacement") == "on"
            obj.reminder_email = request.POST.get("reminder_email", "").strip()
            obj.save()
            messages.success(request, "Library settings saved.")
        except (TypeError, ValueError):
            messages.error(request, "Please check the values entered.")
        return redirect("module_library:settings")
    return render(request, "library/settings.html", {"settings": obj, "school": school})
