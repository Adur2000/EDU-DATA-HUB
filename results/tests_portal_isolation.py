"""Parent and student portal tenant isolation.

A portal login belongs to one school and one family. It must never read a
learner from another school — not from its dashboard, a fee statement, a
typed child id, a conversation id, or the parent-phone fallback.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from modules.communication.models import Conversation
from modules.payments.models import StudentParentLink

from .models import Fee, Invoice, School, Student

User = get_user_model()


class PortalTenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Portal School A", code="PSA")
        self.school_b = School.objects.create(name="Portal School B", code="PSB")

        self.student_a = Student.objects.create(
            school=self.school_a, student_id="PSA/1", name="Alice Own",
            parent_phone="0712 345 678",
        )
        self.student_b = Student.objects.create(
            school=self.school_b, student_id="PSB/1", name="Bob Foreign",
            parent_phone="0712 345 678",
        )
        Invoice.objects.create(
            school=self.school_a, student=self.student_a,
            invoice_number="INV-PSA-1", grand_total=1000)
        Invoice.objects.create(
            school=self.school_b, student=self.student_b,
            invoice_number="INV-PSB-1", grand_total=2000)
        Fee.objects.create(school=self.school_a, student=self.student_a, amount=500)
        Fee.objects.create(school=self.school_b, student=self.student_b, amount=700)

        self.parent_a = self._parent("psa_parent", self.school_a)
        StudentParentLink.objects.create(
            student=self.student_a, parent=self.parent_a)
        self.parent_b = self._parent("psb_parent", self.school_b)
        StudentParentLink.objects.create(
            student=self.student_b, parent=self.parent_b)

        self.student_user_a = self._student_user("psa_student", self.student_a)
        self.student_user_b = self._student_user("psb_student", self.student_b)

    def _parent(self, username, school):
        return User.objects.create_user(
            username=username, email=f"{username}@portal.test", password="x",
            role="parent", school=school,
        )

    def _student_user(self, username, student):
        user = User.objects.create_user(
            username=username, email=f"{username}@portal.test", password="x",
            role="student", school=student.school,
        )
        student.user = user
        student.save(update_fields=["user"])
        return user

    # ── Parent portal ────────────────────────────────────────────────────

    def test_parent_dashboard_shows_only_the_linked_child(self):
        self.client.force_login(self.parent_a)
        page = self.client.get(reverse("parent_dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Alice Own")
        self.assertNotContains(page, "Bob Foreign")

    def test_parent_fee_statement_ignores_a_foreign_child_id(self):
        self.client.force_login(self.parent_a)
        page = self.client.get(
            reverse("parent_fee_statement") + f"?child={self.student_b.pk}")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Alice Own")
        self.assertNotContains(page, "Bob Foreign")
        self.assertContains(page, "INV-PSA-1")
        self.assertNotContains(page, "INV-PSB-1")

    def test_parent_phone_fallback_never_crosses_schools(self):
        """A parent with no link row must not be matched to another school's
        learner that happens to share the same phone number."""
        phone_parent = User.objects.create_user(
            username="254712345678", password="x", role="parent",
            school=self.school_b,
        )
        self.client.force_login(phone_parent)
        page = self.client.get(reverse("parent_dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Alice Own")

    def test_parent_results_never_show_another_family(self):
        self.client.force_login(self.parent_a)
        page = self.client.get(reverse("parent_results"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Bob Foreign")

    def test_parent_cannot_open_another_schools_conversation(self):
        conversation = Conversation.objects.create(
            school=self.school_b, title="Foreign thread",
            conversation_type="direct", created_by=self.parent_b,
        )
        self.client.force_login(self.parent_a)
        page = self.client.get(
            reverse("portal_conversation", args=[conversation.pk]))
        self.assertEqual(page.status_code, 404)

    # ── Student portal ───────────────────────────────────────────────────

    def test_student_dashboard_shows_only_own_records(self):
        self.client.force_login(self.student_user_b)
        page = self.client.get(reverse("student_dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Bob Foreign")
        self.assertNotContains(page, "Alice Own")

    def test_student_fees_show_only_own_invoices(self):
        self.client.force_login(self.student_user_b)
        page = self.client.get(reverse("student_fees"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "INV-PSB-1")
        self.assertNotContains(page, "INV-PSA-1")
        self.assertNotContains(page, "Alice Own")

    def test_student_results_ignore_a_foreign_exam_id(self):
        self.client.force_login(self.student_user_b)
        page = self.client.get(reverse("student_results") + "?exam=999999")
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Alice Own")
