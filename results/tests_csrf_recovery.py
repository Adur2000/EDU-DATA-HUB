"""Login must recover from a stale CSRF token instead of dead-ending."""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from results.models import School

User = get_user_model()


class CsrfRecoveryTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="CSRF Test School")
        self.user = User.objects.create_user(
            username="csrf_login", password="pw-test-2026", role="admin",
            school=self.school,
        )

    def test_signed_out_stale_token_on_another_form_returns_to_a_fresh_login(self):
        """A cached form on any other page still recovers via the login page."""
        client = Client(enforce_csrf_checks=True)
        response = client.post("/bulk-update-staff-permissions/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/login/")

    def test_stale_token_does_not_block_a_correct_password(self):
        """Sign-in is deliberately token-free: the password is the guard.

        A cached or rotated token used to dead-end the login form. The view
        now checks the password and the brute-force throttle instead, so a
        correct password always signs in.
        """
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            "/login/",
            {"username": "csrf_login", "password": "pw-test-2026"},
            HTTP_REFERER="http://testserver/login/",
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(response["Location"], "/login/")
        self.assertIn("sessionid", client.cookies)

    def test_fresh_token_logs_in(self):
        client = Client(enforce_csrf_checks=True)
        page = client.get("/login/")
        token = page.cookies["csrftoken"].value
        response = client.post(
            "/login/",
            {"username": "csrf_login", "password": "pw-test-2026",
             "csrfmiddlewaretoken": token},
            HTTP_REFERER="http://testserver/login/",
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(response["Location"], "/login/")
        self.assertIn("sessionid", client.cookies)

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_preview_host_gets_cross_site_cookies_automatically(self):
        client = Client(enforce_csrf_checks=True)
        page = client.get("/login/", HTTP_HOST="demo-123.freebuff.site")
        csrf = page.cookies["csrftoken"]
        self.assertEqual(csrf["samesite"], "None")
        self.assertTrue(csrf["secure"])

        response = client.post(
            "/login/",
            {"username": "csrf_login", "password": "pw-test-2026",
             "csrfmiddlewaretoken": csrf.value},
            HTTP_HOST="demo-123.freebuff.site",
        )
        self.assertEqual(response.status_code, 302)
        session = response.cookies["sessionid"]
        self.assertEqual(session["samesite"], "None")
        self.assertTrue(session["secure"])

    def test_signed_in_stale_token_gets_a_recoverable_page(self):
        """Every form except sign-in still refuses a stale token, with a way back."""
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        # Sign-in and sign-out are token-free on purpose; every other form
        # keeps its token, so a stale one lands on the friendly page.
        response = client.post("/bulk-update-staff-permissions/")
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Your session was refreshed", status_code=403)
