"""Signing in must work with a correct password, even with a stale token.

Users were told \"your sign-in page had expired, so the password was not
checked\" while typing the right credentials: the CSRF token did not match
(cached page, dropped cookie, proxy scheme) and the password was never tried.

The sign-in POST no longer depends on a token at all: the password, the
brute-force throttle and SameSite session cookies are the guard. These tests
pin that a correct password is accepted from any page/host the login form is
served from — the failure mode that locked everybody out was permanent.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import School, SchoolSubscription

User = get_user_model()


class LoginCsrfTests(TestCase):
    password = "Correct@2026"

    def setUp(self):
        self.school = School.objects.create(name="Sign-in Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={
                "plan_type": "trial",
                "start_date": date.today() - timedelta(days=1),
                "end_date": date.today() + timedelta(days=30),
                "is_active": True,
            },
        )
        self.user = User.objects.create_user(
            username="signin_user", email="signin@academy.test",
            password=self.password, role="admin")
        self.user.school = self.school
        self.user.save()
        self.client = Client(enforce_csrf_checks=True)

    def _post(self, **extra):
        payload = {"username": "signin_user", "password": self.password}
        return self.client.post(reverse("login"), payload, **extra)

    def _signed_in(self):
        return self.client.session.get("_auth_user_id") == str(self.user.pk)

    def test_correct_password_signs_in_without_a_csrf_token(self):
        # No token in the form and no csrftoken cookie — the old dead end.
        response = self._post()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self._signed_in())

    def test_correct_password_signs_in_with_a_stale_token(self):
        self.client.cookies["csrftoken"] = "stale-token-from-a-cached-page"
        response = self.client.post(reverse("login"), {
            "username": "signin_user",
            "password": self.password,
            "csrfmiddlewaretoken": "stale-token-from-a-cached-page",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self._signed_in())

    def test_wrong_password_still_fails(self):
        response = self.client.post(reverse("login"), {
            "username": "signin_user", "password": "nope"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self._signed_in())
        self.assertContains(response, "Invalid username or password")

    def test_sign_in_is_accepted_whatever_origin_the_form_came_from(self):
        # Behind a CDN/proxy the Origin can differ from the host Django sees
        # (custom domain, rewritten host, embedded preview). That must never
        # block a correct password again.
        for origin in ("http://testserver", "https://edudatahub.app",
                       "https://cdn.example.net"):
            self.client.logout()
            response = self._post(HTTP_ORIGIN=origin)
            self.assertEqual(response.status_code, 302, origin)
            self.assertTrue(self._signed_in(), origin)

    def test_sign_in_without_any_referer_is_accepted(self):
        response = self._post()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self._signed_in())

    def test_sign_in_page_is_never_cached(self):
        response = self.client.get(reverse("login"))
        cache_control = response["Cache-Control"]
        self.assertIn("no-store", cache_control)
        self.assertIn("private", cache_control)
