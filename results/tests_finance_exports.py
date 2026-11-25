"""Accountant dashboard report exports must be report-only and tenant-scoped.

These tests guard the contract the dashboard's Reports tab and per-tab
download buttons rely on: every registered report renders as a real PDF or
Excel file, never a copy of the dashboard page, and only the caller's school
data is included.
"""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from results.finance_exports import REPORTS
from results.models import (
    Expense,
    Fee,
    Invoice,
    School,
    SchoolClass,
    Student,
    User,
)


class FinanceReportExportTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Export Academy", code="EA")
        self.admin = User.objects.create_user(
            username="ea_admin", email="ea@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

        self.cls = SchoolClass.objects.create(name="Form 1", school=self.school)
        self.student = Student.objects.create(
            school=self.school, student_id="EA/001", name="Export Learner",
            student_class=self.cls)
        invoice = Invoice.objects.create(
            school=self.school, student=self.student, invoice_number="INV-1",
            term="Term 1", status="Partially Paid")
        # The receipt is linked to the invoice, so its amount is already part
        # of the invoice's paid_amount (not a second, direct receipt).
        Fee.objects.create(
            school=self.school, student=self.student, invoice=invoice,
            amount=Decimal("12000.00"), term="Term 1", category="Fee",
            payment_method="Cash", received_by=self.admin)
        # Invoice.save() recomputes its money columns from line items, so set
        # the billed/paid position directly for this fixture.
        Invoice.objects.filter(pk=invoice.pk).update(
            grand_total=Decimal("15000.00"),
            paid_amount=Decimal("12000.00"), balance=Decimal("3000.00"))
        Expense.objects.create(
            school=self.school, category="utilities",
            amount=Decimal("2500.00"), description="Electricity",
            payment_method="bank_transfer", date="2026-01-15")

    def test_every_registered_report_downloads_pdf_and_excel(self):
        for key in REPORTS:
            for fmt, signature, content_type in (
                ("pdf", b"%PDF", "application/pdf"),
                ("excel", b"PK",
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ):
                with self.subTest(report=key, fmt=fmt):
                    response = self.client.get(
                        reverse("finance_report_export", args=[key, fmt]))
                    self.assertEqual(response.status_code, 200)
                    self.assertTrue(response.content.startswith(signature))
                    self.assertEqual(response["Content-Type"], content_type)
                    self.assertIn("attachment;", response["Content-Disposition"])

    def test_reports_are_tenant_scoped(self):
        other = School.objects.create(name="Other School", code="OS")
        outsider = Student.objects.create(
            school=other, student_id="OS/001", name="Outside Learner")
        Fee.objects.create(
            school=other, student=outsider, amount=Decimal("999999.00"),
            term="Term 1", category="Fee", payment_method="Cash")

        from results.finance_exports import _collect_collections
        _title, _headers, rows, _subtitle = _collect_collections(self.school, "", 0)
        names = [row[1] for row in rows]
        self.assertIn("Export Learner", names)
        self.assertNotIn("Outside Learner", names)
        self.assertNotIn("999999.00", [cell for row in rows for cell in row])

    def test_term_filter_scopes_reports(self):
        from results.finance_exports import _collect_collections
        _t, _h, term1_rows, subtitle = _collect_collections(self.school, "Term 1", 0)
        _t, _h, term2_rows, _ = _collect_collections(self.school, "Term 2", 0)
        self.assertEqual(len(term1_rows), 1)
        self.assertEqual(term2_rows, [])
        self.assertIn("Term 1", subtitle)
        self.assertIn("Total KES 12,000.00", subtitle)

    def test_defaulters_report_excludes_cleared_students(self):
        cleared = Student.objects.create(
            school=self.school, student_id="EA/002", name="Cleared Learner",
            student_class=self.cls)
        paid_invoice = Invoice.objects.create(
            school=self.school, student=cleared, invoice_number="INV-2",
            term="Term 1", status="Paid")
        Invoice.objects.filter(pk=paid_invoice.pk).update(
            grand_total=Decimal("5000.00"),
            paid_amount=Decimal("5000.00"), balance=Decimal("0.00"))
        from results.finance_exports import _collect_defaulters
        _t, _h, rows, _s = _collect_defaulters(self.school, "Term 1", 0)
        names = [row[1] for row in rows]
        self.assertIn("Export Learner", names)
        self.assertNotIn("Cleared Learner", names)

    def test_export_denied_without_finance_permission(self):
        outsider = User.objects.create_user(
            username="ea_teacher", email="teacher@s.test", password="x",
            role="teacher")
        outsider.school = self.school
        outsider.save()
        self.client.force_login(outsider)
        response = self.client.get(
            reverse("finance_report_export", args=["collections", "pdf"]))
        self.assertEqual(response.status_code, 403)

    def test_dashboard_links_report_exports_not_browser_print(self):
        body = self.client.get(reverse("accountant_dashboard")).content.decode()
        self.assertIn(reverse("finance_report_export", args=["invoices", "pdf"]), body)
        self.assertIn(reverse("finance_report_export", args=["defaulters", "excel"]), body)
        self.assertIn("rep-card", body)
        self.assertNotIn("window.print()", body)
