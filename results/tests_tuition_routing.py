"""Post-login destination resolution for tuition identities (spec §5 / §10).

What this file pins down
------------------------
Destination decisions used to be duplicated:

* ``results.views.login_view`` held its own inline ladder (defined twice in
  that module), and
* ``results.portal_views._home_for_role`` held a second, different ladder.

``_home_for_role`` is what the shared shell's ``home_url``, ``portal_login``
and the news redirect all use — and it had **no tuition awareness at all**.
A login created through Tuition Management therefore reached the ordinary
school Teacher Dashboard the moment anything other than the login POST was
used to resolve its home. The second defect was the opposite direction: a
tuition student with no school ``Student`` record was sent to
``student_dashboard``, which immediately bounces to ``login``.

These tests assert the intended behaviour (the fix makes them pass).
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    School,
    SchoolFeatureAccess,
    TuitionRoomSession,
    TuitionRoomStudent,
    TuitionRoomTeacher,
    TuitionStudentUserLink,
    TuitionTeacherAccess,
)
from .portal_views import _home_for_role
from .tests_tuition_security import TuitionBase, _fix_schooladmin
from .tuition_auth import tuition_home_for

User = get_user_model()


def _centre_user(school, username, role):
    user = User.objects.create_user(
        username=username, password="x", role=role)
    user.school = school
    user.save()
    if role == "admin":
        _fix_schooladmin(user, school)
    return user


class TuitionDestinationTests(TuitionBase):
    """The acceptance criterion: tuition identity decides the destination."""

    def _login_location(self, username, password="x"):
        self.client.logout()
        resp = self.client.post(reverse("login"), {
            "username": username, "password": password})
        self.assertEqual(resp.status_code, 302, username)
        return resp["Location"]

    # ── tutors ─────────────────────────────────────────────────────────
    def test_tutor_created_in_admin_room_never_lands_on_school_dashboard(self):
        """Acceptance criterion: role='teacher' alone must not decide."""
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_admin_room"), {
            "action": "create_login", "tutor_name": "New Tutor",
            "tutor_email": "newtutor@tsa.test", "username": "tut_new",
            "password": "secret123"})
        tutor = TuitionRoomTeacher.objects.get(user__username="tut_new")
        TuitionTeacherAccess.objects.filter(teacher=tutor).update(
            can_attendance=True)

        location = self._login_location("tut_new", "secret123")
        self.assertEqual(location, reverse("tuition_dashboard"))
        self.assertNotIn(reverse("teacher_dashboard"), location)
        self.assertNotIn(reverse("school_admin_dashboard"), location)

        # …and the landing page is the Tutor Dashboard, not the school one.
        tutor_user = User.objects.get(username="tut_new")
        tutor_user.must_change_password = False
        tutor_user.save(update_fields=["must_change_password"])
        resp = self.client.get(location)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "My Tutor Dashboard")

    def test_shared_home_resolver_agrees_with_login_for_tutors(self):
        """``_home_for_role`` drives sidebar home, portal_login and news
        redirects — it must not send a tuition tutor to the school."""
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_admin_room"), {
            "action": "create_login", "tutor_name": "New Tutor",
            "tutor_email": "newtutor@tsa.test", "username": "tut_new",
            "password": "secret123"})
        tutor_user = User.objects.get(username="tut_new")
        TuitionTeacherAccess.objects.filter(
            teacher__user=tutor_user).update(can_attendance=True)

        self.assertEqual(_home_for_role(tutor_user), "tuition_dashboard")
        # same destination, once reversed — the resolver returns a URL name,
        # the login returns a path.
        self.assertEqual(reverse(_home_for_role(tutor_user)),
                         self._login_location("tut_new", "secret123"))

    def test_school_teacher_who_also_tutors_keeps_school_landing(self):
        """Multi-role (spec §3F): the existing school account is preserved."""
        self.assertIn(_home_for_role(self.tutor_user),
                      ("teacher_dashboard",))
        self.assertEqual(
            self._login_location("tut_tutor_a"),
            reverse("teacher_dashboard"))

    # ── administrators ─────────────────────────────────────────────────
    def test_standalone_admin_resolves_into_the_tuition_room_everywhere(self):
        self.assertEqual(_home_for_role(self.admin_c), "tuition_dashboard")
        self.assertEqual(self._login_location("tut_admin_c"),
                         reverse("tuition_dashboard"))

    def test_full_school_admin_keeps_the_school_dashboard(self):
        self.assertEqual(_home_for_role(self.admin_a), "school_admin_dashboard")
        self.assertEqual(self._login_location("tut_admin_a"),
                         reverse("school_admin_dashboard"))

    # ── students / parents ─────────────────────────────────────────────
    def test_tuition_only_student_lands_on_the_learning_portal(self):
        """Regression: school ``student_dashboard`` bounced these accounts
        straight back to ``login`` because they hold no school Student row."""
        _centre_user(self.centre_c, "c_stu", "student")
        self.assertEqual(_home_for_role(User.objects.get(username="c_stu")),
                         "tuition_student_portal")
        self.assertEqual(self._login_location("c_stu"),
                         reverse("tuition_student_portal"))
        # …and the destination actually renders rather than bouncing back.
        self.assertEqual(
            self.client.get(reverse("tuition_student_portal")).status_code, 200)

    def test_tuition_only_parent_lands_on_the_parent_portal(self):
        _centre_user(self.centre_c, "c_par", "parent")
        self.assertEqual(_home_for_role(User.objects.get(username="c_par")),
                         "tuition_parent_portal")
        self.assertEqual(self._login_location("c_par"),
                         reverse("tuition_parent_portal"))
        self.assertEqual(
            self.client.get(reverse("tuition_parent_portal")).status_code, 200)

    def test_full_school_logins_that_exist_only_for_tuition_use_the_portal(self):
        """``tuition_student_provision`` creates exactly this shape: a
        tuition link and no school Student row. The school student dashboard
        is a dead end for those accounts, so they must not be sent there."""
        self.assertEqual(_home_for_role(self.student_user_a),
                         "tuition_student_portal")
        self.assertEqual(_home_for_role(self.parent_a),
                         "tuition_parent_portal")

    def test_ordinary_full_school_portal_users_keep_their_school_portals(self):
        plain_student = _centre_user(self.school_a, "a_stu_plain", "student")
        plain_parent = _centre_user(self.school_a, "a_par_plain", "parent")
        self.assertEqual(_home_for_role(plain_student), "student_dashboard")
        self.assertEqual(_home_for_role(plain_parent), "parent_dashboard")

    # ── unchanged school behaviour (spec §3E, §5 table) ────────────────
    def test_ordinary_school_roles_are_unchanged(self):
        self.assertEqual(_home_for_role(self.teacher_a), "teacher_dashboard")
        self.assertEqual(_home_for_role(self.admin_a), "school_admin_dashboard")
        self.assertEqual(_home_for_role(self.ceo), "ceo_dashboard")
        self.assertEqual(self._login_location("tut_teacher_a"),
                         reverse("teacher_dashboard"))

    def test_user_without_a_school_is_never_sent_into_the_tuition_room(self):
        orphan = User.objects.create_user(
            username="no_school", password="x", role="teacher")
        self.assertIsNone(orphan.school)
        self.assertIsNone(tuition_home_for(orphan))
        self.assertTrue("tuition" not in _home_for_role(orphan))

    # ── open-redirect hardening (spec §5) ──────────────────────────────
    def test_login_ignores_hostile_next_parameter(self):
        resp = self.client.post(
            reverse("login") + "?next=https://evil.example/steal",
            {"username": "tut_teacher_a", "password": "x"})
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("evil.example", resp["Location"])


class TutorDashboardScopeTests(TuitionBase):
    """A tutor's landing page shows the tutor's own work, not the tenant's
    money — and never another tutor's sessions."""

    def setUp(self):
        super().setUp()
        # A second tutor in the same tenant with their own session, so the
        # dashboard has something that must NOT appear for our tutor.
        self.other = TuitionRoomTeacher.objects.create(
            school=self.school_a, name="Other Tutor", email="other@tsa.test")
        self.other_session = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="mid_morning",
            subject=self.subject, teacher=self.other,
            date=self.session.date)
        self.client.force_login(self.tutor_user)

    def test_dashboard_shows_only_the_tutors_own_sessions(self):
        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertContains(resp, self.session.subject.name)
        self.assertTrue("Other Tutor" not in html,
                        "another tutor's session rendered on this tutor's home")

    def test_dashboard_hides_tenant_money_without_the_finance_flag(self):
        """The tutor fixture holds attendance only — tenant-wide billing
        figures must not be rendered on a page their flags do not cover."""
        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        # assertTrue (not assertNotIn) so a failure reports the label that
        # leaked instead of dumping the whole rendered page.
        self.assertTrue("Outstanding" not in html,
                        "tenant-wide 'Outstanding' balance leaked to a tutor")
        self.assertTrue("Collected (this month)" not in html,
                        "tenant-wide monthly collections leaked to a tutor")

    def test_finance_section_still_denied_by_the_guard(self):
        resp = self.client.get(reverse("tuition_finance"))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(reverse("tuition_finance"), resp["Location"])
