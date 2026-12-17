"""Every role must land on its OWN dashboard after signing in.

The sign-in form posts straight to ``/login/`` and the view redirects to
``_home_for_role``. These tests drive the real POST (not ``force_login``) for
the accounts that were reported as bouncing back to the sign-in page — a
school admin and the CEO — and pin the destination of every other role, so a
new ladder change cannot silently send a role to the wrong place.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .models import School, SchoolSubscription, StaffPermission, StaffRecord

User = get_user_model()


def _subscription(school):
    SchoolSubscription.objects.update_or_create(
        school=school,
        defaults={
            "plan_type": "trial",
            "start_date": date.today() - timedelta(days=1),
            "end_date": date.today() + timedelta(days=30),
            "is_active": True,
        },
    )


class LoginLandingTests(TestCase):
    def setUp(self):
        # The landing destination is cached for 60 s under (pk, role, school).
        # SQLite reuses a rolled-back test's ids, so without this a later test
        # would be answered with an earlier test user's destination.
        cache.clear()
        self.school = School.objects.create(name="Landing Academy")
        _subscription(self.school)

    def _user(self, username, role, school=True, password="Landing@2026", **extra):
        user = User.objects.create_user(
            username=username, email=f"{username}@landing.test",
            password=password, role=role, **extra)
        if school:
            user.school = self.school
        user.save()
        return user

    def _sign_in(self, username, password="Landing@2026"):
        return self.client.post(
            reverse("login"), {"username": username, "password": password},
            follow=True)

    def _assert_lands(self, username, url_name):
        response = self._sign_in(username)
        self.assertEqual(response.redirect_chain[-1][0], reverse(url_name),
                         f"{username} should land on {url_name}")
        self.assertEqual(response.status_code, 200)

    def test_school_admin_signs_in_to_the_school_admin_dashboard(self):
        self._user("admin_landing", "admin")
        self._assert_lands("admin_landing", "school_admin_dashboard")

    def test_ceo_signs_in_to_the_control_tower_dashboard(self):
        self._user("ceo_landing", "ceo", school=False, is_superuser=True,
                   is_staff=True)
        self._assert_lands("ceo_landing", "ceo_dashboard")

    def test_store_manager_signs_in_to_the_store_desk(self):
        user = self._user("store_landing", "staff")
        record = StaffRecord.objects.create(
            school=self.school, user=user, name="Store Landing",
            role="Store Manager")
        perm, _ = StaffPermission.objects.get_or_create(staff=record)
        perm.can_access_erp = True
        perm.save()
        self._assert_lands("store_landing", "module_erp:store_dashboard")

    def test_accountant_signs_in_to_the_finance_workspace(self):
        user = self._user("acct_landing", "staff")
        record = StaffRecord.objects.create(
            school=self.school, user=user, name="Accountant Landing",
            role="Accountant")
        perm, _ = StaffPermission.objects.get_or_create(staff=record)
        perm.can_manage_accountant = True
        perm.can_manage_fees = True
        perm.save()
        self._assert_lands("acct_landing", "accountant_dashboard")

    def test_teacher_signs_in_to_the_teacher_dashboard(self):
        self._user("teacher_landing", "teacher")
        self._assert_lands("teacher_landing", "teacher_dashboard")

    def test_school_admin_can_sign_in_with_any_case_or_their_email(self):
        # People type their name as they write it, or paste their email.
        # Both must reach the same account when the password is right.
        self._user("Cynthia", "admin")
        for identifier in ("cynthia", "CYNTHIA", "  Cynthia  ",
                           "cynthia@landing.test"):
            with self.subTest(identifier=identifier):
                cache.clear()
                self._assert_lands(identifier, "school_admin_dashboard")

    def test_cached_logins_stay_valid_with_every_backend_path(self):
        """A session remembers the backend that signed it in, so the older
        paths must stay listed after SessionUserBackend was added."""
        admin = self._user("cached_backend", "admin")
        for path in (
            "results.auth_backends.SessionUserBackend",
            "django.contrib.auth.backends.ModelBackend",
            "results.portal.PortalBackend",
            "results.auth_backends.TolerantUsernameBackend",
        ):
            with self.subTest(backend=path):
                self.client.force_login(admin)
                session = self.client.session
                session["_auth_user_backend"] = path
                session.save()
                response = self.client.get(reverse("student_list"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.wsgi_request.user.pk, admin.pk)

    def test_wrong_password_stays_on_the_sign_in_page_with_an_error(self):
        self._user("wrong_pass", "admin")
        response = self._sign_in("wrong_pass", password="not-it")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "results/login.html")
        self.assertContains(response, "Invalid username or password")
        self.assertNotIn("/school-admin/dashboard/", response.redirect_chain[-1][0]
                         if response.redirect_chain else "")
