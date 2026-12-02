"""A valid form post must not be refused because a proxy hid the real host.

Django compares the browser's ``Origin`` with ``request.get_host()`` and its
scheme. Behind Cloudflare -> Railway those disagree (TLS ends at the edge, the
host is rewritten, or the site runs with a wildcard host), so every form came
back with the "your session was refreshed" page even though the token was
valid. The middleware rewrites only same-site origins; anything else is still
refused.
"""
import re
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import School, SchoolSubscription

User = get_user_model()


class CsrfOriginToleranceTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Origin Academy")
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
            username="origin_user", email="origin@academy.test",
            password="Origin@2026", role="admin")
        self.user.school = self.school
        self.user.save()

        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)
        # A real token from a rendered page, exactly as a browser would send it.
        page = self.client.get(reverse("dashboard")).content.decode()
        match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
        self.assertTrue(match, "no CSRF token on the dashboard")
        self.token = match.group(1)

    def _post(self, **extra):
        return self.client.post(
            reverse("logout"), {"csrfmiddlewaretoken": self.token}, **extra)

    def test_scheme_mismatch_from_a_proxy_is_accepted(self):
        # Django sees http://testserver while the browser says https.
        response = self._post(HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 302)

    def test_same_origin_is_accepted(self):
        self.assertEqual(self._post(HTTP_ORIGIN="http://testserver").status_code, 302)

    def test_foreign_origin_is_still_refused(self):
        response = self._post(HTTP_ORIGIN="https://evil.example")
        self.assertEqual(response.status_code, 403)

    @override_settings(ALLOWED_HOSTS=["internal.svc", "edudatahub.app"])
    def test_proxy_rewritten_host_is_accepted(self):
        client = Client(enforce_csrf_checks=True, HTTP_HOST="internal.svc")
        client.force_login(self.user)
        page = client.get(reverse("dashboard")).content.decode()
        token = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
        response = client.post(
            reverse("logout"), {"csrfmiddlewaretoken": token},
            HTTP_ORIGIN="https://edudatahub.app",
            HTTP_X_FORWARDED_HOST="edudatahub.app")
        self.assertEqual(response.status_code, 302)
