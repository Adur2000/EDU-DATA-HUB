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

    def test_signed_out_stale_token_returns_to_a_fresh_login(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            "/login/",
            {"username": "csrf_login", "password": "pw-test-2026"},
            HTTP_REFERER="http://testserver/login/",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/login/")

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
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        response = client.post("/login/", {"username": "csrf_login"})
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Your session was refreshed", status_code=403)
