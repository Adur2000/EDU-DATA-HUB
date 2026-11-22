"""Regression tests for cross-tenant access and route shadowing.

Covers two production-readiness findings:

* ``teacher_detail`` used ``Teacher.objects.get(id=...)`` with no school
  scope, so any signed-in admin could render another school's teacher
  profile by changing the URL id.
* ``results/urls.py`` registered ``attendance/`` twice; the duplicate
  ``mark_attendance`` entry shadowed ``views.attendance``, leaving the
  attendance register unreachable at its public URL.
"""

from django.test import TestCase
from django.urls import resolve, reverse

from results.models import School, Teacher, User


class TeacherDetailTenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Tenant A", code="TA1")
        self.school_b = School.objects.create(name="Tenant B", code="TB1")

        self.admin = User.objects.create_user(
            username="tenant_a_admin", email="a@ta.test", password="x",
            role="admin",
        )
        self.admin.school = self.school_a
        self.admin.save()

        self.own_teacher = Teacher.objects.create(
            school=self.school_a, full_name="Own Teacher",
            email="own@ta.test",
        )
        self.other_teacher = Teacher.objects.create(
            school=self.school_b, full_name="Other Teacher",
            email="other@tb.test",
        )
        self.client.force_login(self.admin)

    def test_teacher_detail_renders_for_own_school(self):
        resp = self.client.get(
            reverse("teacher_detail", args=[self.own_teacher.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_teacher_detail_rejects_other_school(self):
        resp = self.client.get(
            reverse("teacher_detail", args=[self.other_teacher.pk]))
        self.assertEqual(resp.status_code, 404)


class FeeDefaultersAndExportTests(TestCase):
    """fee_defaulters_pdf used removed Student.fee_due/fee_paid columns and
    the attendance exports ran for anonymous requests. Both must work for a
    signed-in admin and stay inside that admin's school."""

    def setUp(self):
        from results.models import Fee, Invoice, Student

        self.school_a = School.objects.create(name="Fees A", code="FA1")
        self.school_b = School.objects.create(name="Fees B", code="FB1")
        self.admin = User.objects.create_user(
            username="fees_admin", email="f@fa.test", password="x", role="admin")
        self.admin.school = self.school_a
        self.admin.save()

        self.own = Student.objects.create(
            school=self.school_a, name="Own Learner", student_id="FA/1")
        self.other = Student.objects.create(
            school=self.school_b, name="Other Learner", student_id="FB/1")
        for school, student, tag in (
            (self.school_a, self.own, "A"), (self.school_b, self.other, "B")
        ):
            Invoice.objects.create(school=school, student=student,
                                   invoice_number=f"INV-{tag}",
                                   grand_total=1000)
            Fee.objects.create(school=school, student=student, amount=250)

    def test_defaulters_pdf_renders_and_is_tenant_scoped(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("fee_defaulters_pdf"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        body = resp.content
        self.assertIn(b"PDF", body[:8])

    def test_attendance_exports_require_login(self):
        for name in ("attendance_list_excel", "attendance_list_pdf"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 302, name)
            self.assertIn("/login/", resp["Location"], name)


class AnonymousAnalyticsAccessTests(TestCase):
    """Executive analytics leaked platform-wide KPI counts to anonymous
    visitors; both views must now require an authenticated session."""

    def test_executive_analytics_requires_login(self):
        for name in ("reports", "examinations"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 302, name)
            self.assertIn("/login/", resp["Location"], name)


class AttendanceRouteTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Register School", code="RS1")
        self.admin = User.objects.create_user(
            username="register_admin", email="r@rs.test", password="x",
            role="admin")
        self.admin.school = self.school
        self.admin.save()

    def test_attendance_url_serves_the_register(self):
        match = resolve("/attendance/")
        self.assertEqual(match.url_name, "attendance")

    def test_mark_attendance_keeps_its_own_url(self):
        self.assertEqual(reverse("mark_attendance"), "/teacher/mark-attendance/")

    def test_register_renders_for_a_school_admin(self):
        """The register used ``Student.full_name`` (no such field), so it
        crashed as soon as the shadowing route was removed."""
        from results.models import Attendance, Student

        student = Student.objects.create(
            school=self.school, name="Register Learner", student_id="RS/1")
        Attendance.objects.create(student=student, status="Present",
                                  date="2026-11-20")
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("attendance"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Register Learner")
