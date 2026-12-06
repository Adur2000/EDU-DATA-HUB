"""Privacy and loading regression tests for the final system audit.

These pin the four things the anonymous/cross-tenant sweep checks:

* no staff screen is reachable signed out (every one redirects to sign-in),
* a detail URL cannot read another school's record (404, not a page),
* demo sign-in is refused outside demo mode, including the published
  ``demo`` credentials,
* ``/media/`` ownership follows the tenant resolver, and the payslip
  verification redirect answers instead of raising a 500.
"""
import os
from unittest import mock

from django.test import TestCase, override_settings

from results import media_access
from results.models import SchoolAdmin, Student, Teacher
from results.tests_tenant import make_school, make_user

#: Signed-out requests to these must never render school data.
STAFF_PAGES = (
    "/school-admin/students/",
    "/school-admin/dashboard/",
    "/school-admin/results/",
    "/staff/",
    "/hr/",
    "/hr/payroll/reports/",
    "/ledger/",
    "/fees/report/",
    "/audit/",
    "/account-management/",
)

PUBLIC_PAGES = ("/", "/login/", "/pricing/", "/privacy/", "/healthz")


class AnonymousAccessTests(TestCase):
    def test_staff_pages_redirect_signed_out_visitors_to_sign_in(self):
        for path in STAFF_PAGES:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(response.status_code, (301, 302),
                              f"{path} answered {response.status_code} signed out")
                self.assertIn("/login", response.get("Location", ""),
                              f"{path} did not send the visitor to sign in")

    def test_public_pages_still_load(self):
        for path in PUBLIC_PAGES:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200, path)


class TenantBoundaryTests(TestCase):
    """A school's admin cannot open another school's records by id."""

    def setUp(self):
        self.school_a = make_school("Alpha")
        self.school_b = make_school("Beta")
        self.admin = make_user("alpha-admin", school=self.school_a, role="admin")
        self.foreign_student = Student.objects.create(
            school=self.school_b, student_id="B/001", name="Foreign Pupil")
        self.foreign_teacher = Teacher.objects.create(
            school=self.school_b, full_name="Foreign Teacher",
            email="foreign@example.com")
        self.client.force_login(self.admin)

    def test_foreign_student_pages_are_not_readable(self):
        paths = (
            f"/students/{self.foreign_student.pk}/",
            f"/school-admin/students/{self.foreign_student.pk}/edit/",
            f"/student-statement/{self.foreign_student.pk}/",
        )
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 404, path)
                self.assertNotIn(b"Foreign Pupil", response.content, path)

    def test_foreign_teacher_page_is_not_readable(self):
        response = self.client.get(f"/teacher/{self.foreign_teacher.pk}/detail/")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(b"Foreign Teacher", response.content)

    def test_own_student_is_still_readable(self):
        own = Student.objects.create(
            school=self.school_a, student_id="A/001", name="Own Pupil")
        response = self.client.get(f"/students/{own.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Own Pupil", response.content)


@override_settings(DEBUG=False)
class DemoModeTests(TestCase):
    """The published demo credentials only work where demo mode is enabled."""

    def setUp(self):
        self.school = make_school("Demo School")
        self.demo = make_user("demo", school=self.school, role="admin")

    def test_demo_route_is_not_mounted_for_visitors(self):
        with mock.patch.dict(os.environ, {"DJANGO_ENABLE_DEMO_LOGIN": ""}):
            response = self.client.get("/demo-login/")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_published_demo_password_is_refused(self):
        with mock.patch.dict(os.environ, {"DJANGO_ENABLE_DEMO_LOGIN": ""}):
            self.client.post("/login/", {"username": "demo",
                                         "password": "test-pass-123"})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_page_hides_the_demo_link(self):
        with mock.patch.dict(os.environ, {"DJANGO_ENABLE_DEMO_LOGIN": ""}):
            response = self.client.get("/login/")
        self.assertNotContains(response, 'href="/demo-login/"')

    def test_portal_login_also_refuses_the_demo_password(self):
        """The published demo credentials must not work on /portal-login/."""
        with mock.patch.dict(os.environ, {"DJANGO_ENABLE_DEMO_LOGIN": ""}):
            self.client.post("/portal-login/", {"username": "demo",
                                                "password": "test-pass-123"})
        self.assertNotIn("_auth_user_id", self.client.session)


class MediaOwnershipTests(TestCase):
    """Sensitive uploads follow the tenant resolver, not the raw user FK."""

    def setUp(self):
        self.school_a = make_school("Alpha")
        self.school_b = make_school("Beta")
        self.path = "student_photos/foreign.jpg"
        self.student = Student.objects.create(
            school=self.school_b, student_id="B/002", name="Photo Pupil",
            photo=self.path)
        self.outsider = make_user("outsider", school=self.school_a, role="admin")
        # A school admin whose school lives only on their profile row.
        self.profile_admin = make_user("profile-admin", role="admin")
        SchoolAdmin.objects.create(user=self.profile_admin, school=self.school_b)

    def test_owning_school_reads_its_files(self):
        self.assertTrue(media_access.user_may_read_media(self.profile_admin, self.path))

    def test_other_school_is_refused(self):
        self.assertFalse(media_access.user_may_read_media(self.outsider, self.path))

    def test_anonymous_is_refused(self):
        self.assertFalse(media_access.user_may_read_media(None, self.path))


class RecipientScopeTests(TestCase):
    """Staff pickers may only offer this school's accounts."""

    def setUp(self):
        self.school_a = make_school("Alpha")
        self.school_b = make_school("Beta")
        self.admin = make_user("picker-admin", school=self.school_a, role="admin")
        self.colleague = make_user("colleague", school=self.school_a, role="teacher")
        self.foreign = make_user("0700000000", school=self.school_b, role="parent")
        Student.objects.create(school=self.school_a, student_id="A/1", name="Own Pupil")
        Student.objects.create(school=self.school_b, student_id="B/1", name="Foreign Pupil")

    def test_message_form_offers_only_the_actor_school(self):
        from results.forms import MessageForm

        form = MessageForm(school=self.school_a)
        recipients = set(form.fields["recipient"].queryset)
        self.assertIn(self.colleague, recipients)
        self.assertNotIn(self.foreign, recipients)

    def test_message_form_without_a_school_offers_nobody(self):
        from results.forms import MessageForm

        self.assertEqual(MessageForm().fields["recipient"].queryset.count(), 0)

    def test_intervention_form_assignee_is_school_scoped(self):
        from modules.discipline.forms import InterventionPlanForm

        form = InterventionPlanForm(school=self.school_a)
        assignees = set(form.fields["assigned_to"].queryset)
        self.assertIn(self.colleague, assignees)
        self.assertNotIn(self.foreign, assignees)

    def test_pickers_include_accounts_linked_only_by_profile(self):
        """A teacher whose school lives on Teacher, not User.school, is offered."""
        from modules.discipline.forms import InterventionPlanForm
        from results.forms import MessageForm

        account = make_user("profile-teacher", role="teacher")
        Teacher.objects.create(
            school=self.school_a, full_name="Profile Teacher", user=account)

        self.assertIn(account, set(MessageForm(
            school=self.school_a).fields["recipient"].queryset))
        self.assertIn(account, set(InterventionPlanForm(
            school=self.school_a).fields["assigned_to"].queryset))

    def test_intervention_form_offers_everyone_to_control_tower(self):
        from modules.discipline.forms import InterventionPlanForm

        inactive = make_user("retired", school=self.school_a, role="teacher")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        form = InterventionPlanForm(school=None, allow_all=True)
        assignees = set(form.fields["assigned_to"].queryset)
        self.assertIn(self.colleague, assignees)
        self.assertIn(self.foreign, assignees)
        self.assertNotIn(inactive, assignees)

    def test_resolved_school_beats_control_tower_allow_all(self):
        """Both pickers prefer the school, so a CT home school never widens."""
        from modules.discipline.forms import InterventionPlanForm
        from results.forms import MessageForm

        assignees = InterventionPlanForm(
            school=self.school_a, allow_all=True
        ).fields["assigned_to"].queryset
        recipients = MessageForm(
            school=self.school_a, allow_all=True
        ).fields["recipient"].queryset
        for queryset in (assignees, recipients):
            self.assertIn(self.colleague, queryset)
            self.assertNotIn(self.foreign, queryset)

    def test_intervention_form_without_a_school_offers_nobody(self):
        from modules.discipline.forms import InterventionPlanForm

        self.assertEqual(
            InterventionPlanForm(school=None)
            .fields["assigned_to"].queryset.count(),
            0,
        )

    def test_intervention_form_student_is_school_scoped(self):
        """The student picker follows the assignee rule, not the model default."""
        from modules.discipline.forms import InterventionPlanForm

        own = Student.objects.get(school=self.school_a, name="Own Pupil")
        foreign = Student.objects.create(
            school=self.school_b, student_id="B/2", name="Foreign Pupil")
        students = InterventionPlanForm(
            school=self.school_a).fields["student"].queryset
        self.assertIn(own, students)
        self.assertNotIn(foreign, students)

    def test_intervention_form_without_a_school_offers_no_students(self):
        from modules.discipline.forms import InterventionPlanForm

        self.assertEqual(
            InterventionPlanForm(school=None).fields["student"].queryset.count(),
            0,
        )

    def test_intervention_form_students_open_up_only_to_control_tower(self):
        from modules.discipline.forms import InterventionPlanForm

        own = Student.objects.get(school=self.school_a, name="Own Pupil")
        foreign = Student.objects.create(
            school=self.school_b, student_id="B/3", name="Wider Pupil")
        students = InterventionPlanForm(
            school=None, allow_all=True).fields["student"].queryset
        self.assertIn(own, students)
        self.assertIn(foreign, students)

    def test_compose_page_does_not_render_another_schools_people(self):
        self.client.force_login(self.admin)
        response = self.client.get("/communication/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.foreign.username)


class PayslipVerifyRouteTests(TestCase):
    def test_missing_code_answers_instead_of_raising(self):
        school = make_school("Alpha")
        self.client.force_login(make_user("hr-user", school=school, role="admin"))
        response = self.client.get("/hr/payslip/verify/")
        self.assertEqual(response.status_code, 400)

    def test_signed_out_visitor_is_sent_to_sign_in(self):
        response = self.client.get("/hr/payslip/verify/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])
