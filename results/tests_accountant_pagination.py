"""Accountant dashboard lists are paged 10 at a time.

The dashboard renders every tab on one page; without paging, a school with
hundreds of students/receipts made the cards (and the whole page) grow without
limit. These tests lock the server-side pager contract: ten rows per page,
working page links that keep the tab and term filters, and a stable last page.
"""

import re
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from results.models import Fee, Invoice, School, SchoolClass, Student, User


class AccountantPaginationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Paged Academy", code="PA")
        self.admin = User.objects.create_user(
            username="pa_admin", email="pa@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)
        self.cls = SchoolClass.objects.create(name="Form 1", school=self.school)

        for index in range(25):
            student = Student.objects.create(
                school=self.school, student_id=f"PA/{index:03d}",
                name=f"Paged Learner {index:02d}", student_class=self.cls)
            Fee.objects.create(
                school=self.school, student=student,
                amount=Decimal("1000.00"), term="Term 1", category="Fee",
                payment_method="Cash", received_by=self.admin)
            invoice = Invoice.objects.create(
                school=self.school, student=student,
                invoice_number=f"PA-INV-{index:03d}", term="Term 1",
                status="Partially Paid")
            Invoice.objects.filter(pk=invoice.pk).update(
                grand_total=Decimal("2000.00"),
                paid_amount=Decimal("1000.00"),
                balance=Decimal("1000.00"))

    def _tab_html(self, tab, params=None):
        data = {"tab": tab}
        data.update(params or {})
        body = self.client.get(reverse("accountant_dashboard"), data).content.decode()
        match = re.search(
            r'id="tab-%s".*?(?=id="tab-|\Z)' % re.escape(tab), body, re.S)
        self.assertIsNotNone(match, f"tab {tab} missing")
        return match.group(0)

    @staticmethod
    def _data_rows(segment):
        """Body rows with real cells (ignores header and colspan empty states)."""
        tbody = re.search(r"<tbody>(.*?)</tbody>", segment, re.S)
        rows = re.findall(r"<tr>(?:(?!</tr>).)*?</tr>", tbody.group(1), re.S) \
            if tbody else []
        return len([row for row in rows if '<td colspan="' not in row])

    def test_students_tab_shows_ten_rows_and_a_pager(self):
        segment = self._tab_html("students")
        self.assertEqual(self._data_rows(segment), 10)
        self.assertIn("ac-pager", segment)
        self.assertIn("Showing 1–10 of 25", segment)
        self.assertIn("p_students=2", segment)
        # The link must return to *this* tab even though every tab renders.
        self.assertIn("tab=students", segment)

    def test_page_two_and_last_page(self):
        page2 = self._tab_html("students", {"p_students": 2})
        self.assertEqual(self._data_rows(page2), 10)
        self.assertIn("Showing 11–20 of 25", page2)

        page3 = self._tab_html("students", {"p_students": 3})
        self.assertEqual(self._data_rows(page3), 5)
        self.assertIn("Showing 21–25 of 25", page3)
        self.assertNotIn("p_students=4", page3)

    def test_page_links_keep_tab_and_term_filter(self):
        segment = self._tab_html("receipt_history", {"term": "Term 1"})
        self.assertIn("p_receipt_history=2", segment)
        self.assertIn("tab=receipt_history", segment)
        self.assertIn("term=Term+1", segment)

    def test_activity_is_paged_ten_at_a_time(self):
        body = self.client.get(reverse("accountant_dashboard")).content.decode()
        overview = re.search(r'id="tab-overview".*?(?=id="tab-|\Z)', body, re.S).group(0)
        self.assertLessEqual(overview.count('<div class="act">'), 10)
        self.assertIn("p_activity=2", overview)
        self.assertIn("tab=overview", overview)
        self.assertIn("Showing 1–10 of 25", overview)  # 25 fee payments

    def test_small_table_has_no_pager(self):
        # Expenses has no rows at all in this fixture.
        segment = self._tab_html("expenses")
        self.assertNotIn("ac-pager", segment)

    def test_pagination_tag_handles_bad_page_numbers(self):
        segment = self._tab_html("students", {"p_students": "not-a-number"})
        self.assertEqual(self._data_rows(segment), 10)
        self.assertIn("Showing 1–10 of 25", segment)
