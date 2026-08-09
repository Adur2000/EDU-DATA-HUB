"""Shared business logic for the library module."""
import io
from datetime import timedelta
from decimal import Decimal

import qrcode
from django.core.mail import send_mail
from django.db.models import Q, Sum
from django.utils import timezone

from results.models import Notification

from .models import BookCopy, BookFine, BookLoan, LibrarySettings

STUDENT_QR_PREFIX = "EDU:STU:"
COPY_QR_PREFIX = "EDU:CPY:"


def library_settings_for(school):
    return LibrarySettings.for_school(school)


# =========================================================
# ELIGIBILITY
# =========================================================
def eligibility_problems(student, settings, loan_type="student"):
    """Return a list of human-readable reasons a borrower cannot borrow."""
    problems = []
    today = timezone.localdate()

    overdue = BookLoan.objects.filter(
        student=student, status="borrowed", due_date__lt=today
    ) if loan_type == "student" else BookLoan.objects.none()
    if overdue.exists():
        problems.append(f"{overdue.count()} overdue book(s) must be returned first")

    unpaid = BookFine.objects.filter(
        Q(student=student) & ~Q(status="paid"),
        status__in=["unpaid"],
    ) if loan_type == "student" else BookFine.objects.none()
    total_fine = unpaid.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    if total_fine > 0:
        problems.append(f"outstanding fine of {settings.currency} {total_fine:.2f}")

    active = BookLoan.objects.filter(student=student, status="borrowed")
    if active.count() >= settings.max_active_loans:
        problems.append(f"maximum of {settings.max_active_loans} active loans reached")

    return problems


def compute_due_date(loan_type, settings):
    return timezone.localdate() + timedelta(days=settings.due_days_for(loan_type))


# =========================================================
# FINES
# =========================================================
def fine_for_late_return(loan, settings, days_overdue=None):
    """Create (or return the existing) late fine for an overdue loan return."""
    if loan.fines.filter(reason="late").exists():
        return loan.fines.filter(reason="late").first()
    days = days_overdue if days_overdue is not None else loan.days_overdue
    if days <= 0:
        return None
    amount = Decimal(days) * settings.fine_rate_per_day
    fine = BookFine.objects.create(
        school=loan.school,
        loan=loan,
        student=loan.student,
        borrower_user=loan.borrower_user,
        reason="late",
        days_overdue=days,
        amount=amount.quantize(Decimal("0.01")),
        notes=f"{days} day(s) late at {settings.currency} {settings.fine_rate_per_day}/day",
    )
    return fine


def create_lost_fine(loan, settings):
    amount = settings.fine_rate_per_day * Decimal(30)  # fallback replacement charge
    return BookFine.objects.create(
        school=loan.school,
        loan=loan,
        student=loan.student,
        borrower_user=loan.borrower_user,
        reason="lost",
        days_overdue=loan.days_overdue,
        amount=amount.quantize(Decimal("0.01")),
        notes="Lost book — replacement charge",
    )


# =========================================================
# NOTIFICATIONS
# =========================================================
def notify(request_user, school, message, recipient=None, to_email=None):
    """In-app notification (results.Notification) + best-effort email.

    recipient may be a User (uses their email) or to_email may be a plain
    address (e.g. the school's library reminder email).
    """
    try:
        Notification.objects.create(
            actor=request_user if request_user and request_user.is_authenticated else None,
            school=school,
            message=message,
        )
    except Exception:
        pass
    email = to_email or (recipient.email if recipient and getattr(recipient, "email", "") else None)
    if email:
        try:
            send_mail("EduData Hub — Library", message, None, [email], fail_silently=True)
        except Exception:
            pass


def send_library_email(subject, body, to_email):
    if not to_email:
        return
    try:
        send_mail(subject, body, None, [to_email], fail_silently=True)
    except Exception:
        pass


# =========================================================
# QR / BARCODE
# =========================================================
def make_qr_png(payload, box_size=8):
    img = qrcode.make(payload, box_size=box_size, border=2)
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer


def student_qr_payload(student_id):
    return f"{STUDENT_QR_PREFIX}{student_id}"


def copy_qr_payload(barcode):
    return f"{COPY_QR_PREFIX}{barcode}"


def resolve_student_identifier(raw, school):
    """Accept a student ID, QR payload, or numeric pk; return a Student or None."""
    from results.models import Student

    raw = (raw or "").strip()
    if not raw:
        return None
    lookup = raw
    if raw.startswith(STUDENT_QR_PREFIX):
        lookup = raw[len(STUDENT_QR_PREFIX):]
    qs = Student.objects.filter(school=school) if school else Student.objects.all()
    return qs.filter(student_id=lookup).first() or (qs.filter(pk=lookup).first() if lookup.isdigit() else None)


def resolve_copy_barcode(raw):
    """Accept a barcode or a copy QR payload; return a BookCopy or None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.startswith(COPY_QR_PREFIX):
        raw = raw[len(COPY_QR_PREFIX):]
    return BookCopy.objects.filter(barcode=raw).first()
