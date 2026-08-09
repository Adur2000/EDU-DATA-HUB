from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from results.models import School, Student
from .models import Book, BookCopy, BookFine, BookLoan, BookReservation, EBook, LibrarySettings


class LibraryFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Smoke School", code="SMOKE")
        cls.user = get_user_model().objects.create_superuser(
            username="librarian", email="lib@test.local", password="x"
        )
        cls.student = Student.objects.create(school=cls.school, student_id="STU-0001", name="Test Student")

    def setUp(self):
        self.client.force_login(self.user)
        self.book = Book.objects.create(school=self.school, title="Test Book", isbn="9780000000001")
        self.copy = BookCopy.objects.create(book=self.book, barcode="SMOKE-0001")

    def test_pages_render(self):
        for url in [
            "/modules/library/", "/modules/library/catalog/", "/modules/library/checkout/",
            "/modules/library/returns/", "/modules/library/loans/", "/modules/library/reservations/",
            "/modules/library/fines/", "/modules/library/digital/", "/modules/library/kiosk/",
            "/modules/library/analytics/", "/modules/library/reports/", "/modules/library/resources/",
            "/modules/library/academic/", "/modules/library/settings/",
        ]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_book_detail_and_qr(self):
        response = self.client.get(f"/modules/library/book/{self.book.id}/")
        self.assertEqual(response.status_code, 200)
        qr = self.client.get(f"/modules/library/copy/{self.copy.id}/qr/")
        self.assertEqual(qr.status_code, 200)
        self.assertEqual(qr["Content-Type"], "image/png")
        stu_qr = self.client.get(f"/modules/library/student/{self.student.id}/qr/")
        self.assertEqual(stu_qr.status_code, 200)

    def test_checkout_renew_return_flow(self):
        # checkout via scan identifiers
        response = self.client.post("/modules/library/checkout/", {
            "student": self.student.student_id, "barcode": "SMOKE-0001", "loan_type": "student",
        })
        self.assertRedirects(response, "/modules/library/loans/")
        loan = BookLoan.objects.get(copy=self.copy)
        self.assertEqual(loan.due_date, timezone.localdate() + timedelta(days=14))
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.status, "borrowed")

        # renew
        response = self.client.post(f"/modules/library/loan/{loan.id}/renew/")
        self.assertEqual(response.status_code, 302)
        loan.refresh_from_db()
        self.assertEqual(loan.renewal_count, 1)

        # return
        response = self.client.post("/modules/library/returns/", {"barcode": "SMOKE-0001"})
        self.assertEqual(response.status_code, 302)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "returned")
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.status, "available")

    def test_overdue_fine_and_payment(self):
        copy2 = BookCopy.objects.create(book=self.book, barcode="SMOKE-0009")
        loan = BookLoan.objects.create(
            school=self.school, copy=copy2, student=self.student, loan_type="student",
            due_date=timezone.localdate() - timedelta(days=3),
        )
        copy2.status = "borrowed"
        copy2.save(update_fields=["status"])
        response = self.client.post("/modules/library/returns/", {"barcode": "SMOKE-0009"})
        self.assertEqual(response.status_code, 302)
        fine = BookFine.objects.get(loan=loan)
        self.assertEqual(fine.days_overdue, 3)
        self.assertEqual(fine.amount, 30)  # Ksh 10/day default

        response = self.client.post(f"/modules/library/fine/{fine.id}/pay/", {"payment_method": "M-Pesa"})
        self.assertEqual(response.status_code, 302)
        fine.refresh_from_db()
        self.assertEqual(fine.status, "paid")

    def test_reservation_cancel(self):
        response = self.client.post(
            f"/modules/library/book/{self.book.id}/reserve/", {"student_id": self.student.id}
        )
        self.assertEqual(response.status_code, 302)
        reservation = BookReservation.objects.get(book=self.book, student=self.student)
        self.assertEqual(reservation.status, "waiting")
        response = self.client.post(f"/modules/library/reservation/{reservation.id}/cancel/")
        self.assertEqual(response.status_code, 302)

    def test_mark_lost(self):
        loan = BookLoan.objects.create(school=self.school, copy=self.copy, student=self.student, loan_type="student")
        self.copy.status = "borrowed"
        self.copy.save(update_fields=["status"])
        response = self.client.post(f"/modules/library/loan/{loan.id}/lost/", {"replacement_cost": "1500"})
        self.assertEqual(response.status_code, 302)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "lost")
        self.assertEqual(BookFine.objects.get(loan=loan, reason="lost").amount, 1500)

    def test_digital_library_upload_and_access(self):
        response = self.client.post("/modules/library/digital/upload/", {
            "title": "Digital Book",
            "resource_type": "ebook",
            "access": "enrolled",
            "file": SimpleUploadedFile("book.pdf", b"%PDF-1.4 test", content_type="application/pdf"),
        })
        self.assertEqual(response.status_code, 302)
        ebook = EBook.objects.get(title="Digital Book")
        self.assertEqual(self.client.get(f"/modules/library/digital/{ebook.id}/read/").status_code, 200)
        self.assertEqual(self.client.get(f"/modules/library/digital/{ebook.id}/download/").status_code, 200)

    def test_reports_exports(self):
        response = self.client.get("/modules/library/reports/borrowings.xlsx")
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])
        self.assertEqual(self.client.get("/modules/library/reports/overdue.pdf").status_code, 200)
        self.assertEqual(self.client.get("/modules/library/reports/annual.pdf").status_code, 200)

    def test_settings_update(self):
        response = self.client.post("/modules/library/settings/", {
            "fine_rate_per_day": "12", "currency": "KES", "student_loan_days": "14",
            "staff_loan_days": "30", "max_renewals": "3", "max_active_loans": "5",
        })
        self.assertEqual(response.status_code, 302)
        settings = LibrarySettings.for_school(self.school)
        self.assertEqual(settings.fine_rate_per_day, 12)
        self.assertEqual(settings.max_renewals, 3)

    def test_staff_loan_period(self):
        staff = get_user_model().objects.create_user(username="staff1", password="x", email="staff1@test.local")
        staff.school = self.school
        staff.save()
        response = self.client.post("/modules/library/checkout/", {
            "barcode": "SMOKE-0001", "loan_type": "staff",
        })
        self.assertEqual(response.status_code, 302)
        loan = BookLoan.objects.get(copy=self.copy)
        self.assertEqual(loan.loan_type, "staff")
        self.assertEqual(loan.due_date, timezone.localdate() + timedelta(days=30))
