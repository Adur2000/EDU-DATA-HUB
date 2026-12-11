"""The school Accountant owns the finance screens.

Covers: a statement is no longer refused with 403, invoices can be raised for
a whole class or the whole school in one step, the same term is never billed
twice, and a login with no finance right is still stopped.
"""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from results.models import (Invoice, Ledger, School, SchoolClass, StaffRecord,
                            Student, User)


class AccountantBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Ledger Academy")
        self.other_school = School.objects.create(name="Other Academy")
        self.accountant = User.objects.create_user(
            username="acc_rights", password="x", role="staff",
            school=self.school)
        StaffRecord.objects.create(
            school=self.school, user=self.accountant, name="Bursar",
            role="Accountant", email="bursar@ledger.test")
        self.klass = SchoolClass.objects.create(
            name="Form 1A", school=self.school)
        self.other_class = SchoolClass.objects.create(
            name="Form 1B", school=self.school)
        self.students = [
            Student.objects.create(
                school=self.school, name=f"Student {n}",
                student_id=f"LA-{n}", student_class=self.klass)
            for n in range(1, 4)
        ]
        self.outsider = Student.objects.create(
            school=self.other_school, name="Outsider",
            student_id="OA-1", student_class=self.other_class)
        self.client.force_login(self.accountant)


class AccountantStatementTests(AccountantBase):
    def test_the_accountant_opens_a_student_statement(self):
        response = self.client.get(
            reverse("student_statement", args=[self.students[0].pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Statement")

    def test_a_teacher_without_a_grant_is_still_refused(self):
        teacher = User.objects.create_user(
            username="acc_teacher", password="x", role="teacher",
            school=self.school)
        self.client.force_login(teacher)
        response = self.client.get(
            reverse("student_statement", args=[self.students[0].pk]))
        self.assertEqual(response.status_code, 403)


class InvoiceBatchTests(AccountantBase):
    def _post(self, **data):
        payload = {
            "term": "Term 1",
            "tuition": "1000",
            "transport": "0",
            "other_fees": "0",
        }
        payload.update(data)
        return self.client.post(reverse("generate_invoice"), payload)

    def test_one_student_still_works(self):
        self._post(scope="student", student=self.students[0].pk)
        invoice = Invoice.objects.get(student=self.students[0])
        self.assertEqual(invoice.grand_total, Decimal("1000.00"))
        self.assertEqual(
            Ledger.objects.filter(transaction_type="INVOICE").count(), 1)

    def test_a_whole_class_is_invoiced_in_one_step(self):
        self._post(scope="class", student_class=self.klass.pk)
        self.assertEqual(Invoice.objects.count(), 3)
        for student in self.students:
            self.assertTrue(Invoice.objects.filter(student=student).exists())
        self.assertFalse(Invoice.objects.filter(student=self.outsider).exists())
        self.assertEqual(
            Ledger.objects.filter(transaction_type="INVOICE").count(), 3)

    def test_the_whole_school_is_invoiced_in_one_step(self):
        self._post(scope="school")
        self.assertEqual(Invoice.objects.filter(school=self.school).count(), 3)

    def test_a_second_batch_does_not_bill_the_same_term_again(self):
        self._post(scope="school")
        response = self._post(scope="school")
        self.assertEqual(Invoice.objects.count(), 3)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Ledger.objects.filter(transaction_type="INVOICE").count(), 3)

    def test_a_zero_amount_is_refused(self):
        self._post(scope="school", tuition="0")
        self.assertFalse(Invoice.objects.exists())

    def test_a_batch_without_a_class_is_refused(self):
        self._post(scope="class", student_class="")
        self.assertFalse(Invoice.objects.exists())

    def test_the_page_offers_both_batch_scopes(self):
        page = self.client.get(reverse("generate_invoice"))
        self.assertContains(page, "A whole class")
        self.assertContains(page, "The whole school")
        self.assertContains(page, "Form 1A")
