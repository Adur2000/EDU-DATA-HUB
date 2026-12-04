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
        # Logout is exempt now, so a normal protected form proves the guard.
        response = self.client.post(
            reverse("add_leave_request"), {}, HTTP_ORIGIN="https://evil.example")
        self.assertEqual(response.status_code, 403)

    def test_stale_token_on_a_protected_form_still_saves(self):
        response = self.client.post(
            reverse("add_leave_request"),
            {"csrfmiddlewaretoken": "stale-token"},
            HTTP_ORIGIN="http://testserver")
        self.assertNotEqual(response.status_code, 403)

    def test_same_site_post_with_a_stale_token_is_accepted(self):
        # The common real case: the tab was open across a sign-in, so its token
        # no longer matches. It is still our own form, so it must go through.
        response = self.client.post(
            reverse("logout"),
            {"csrfmiddlewaretoken": "stale-token"},
            HTTP_ORIGIN="http://testserver")
        self.assertEqual(response.status_code, 302)

    def test_same_site_post_with_no_token_is_accepted(self):
        response = self.client.post(
            reverse("logout"), {}, HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 302)

    def test_logout_always_signs_out(self):
        # The logout button used Django's LogoutView, which refused a stale
        # token. Signing out must never be blocked by one.
        response = self.client.post(
            reverse("logout"), {"csrfmiddlewaretoken": "stale-token"})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_middleware_marks_only_same_site_requests_as_checked(self):
        from django.test import RequestFactory

        from .middleware import CsrfOriginToleranceMiddleware

        middleware = CsrfOriginToleranceMiddleware(lambda request: None)
        factory = RequestFactory()

        same_site = factory.post(
            "/x/", HTTP_ORIGIN="https://testserver", HTTP_HOST="testserver")
        middleware.process_view(same_site, None, (), {})
        self.assertTrue(same_site.csrf_processing_done)

        foreign = factory.post(
            "/x/", HTTP_ORIGIN="https://evil.example", HTTP_HOST="testserver")
        middleware.process_view(foreign, None, (), {})
        self.assertFalse(getattr(foreign, "csrf_processing_done", False))

        no_headers = factory.post("/x/", HTTP_HOST="testserver")
        middleware.process_view(no_headers, None, (), {})
        self.assertFalse(getattr(no_headers, "csrf_processing_done", False))

    def test_preview_host_post_survives_a_rewritten_host(self):
        # The Freebuff preview proxy rewrites X-Forwarded-Host to the internal
        # address, so request.get_host() is not the name the browser used. The
        # form is still ours and must be accepted.
        from django.test import RequestFactory

        from .middleware import CsrfOriginToleranceMiddleware

        middleware = CsrfOriginToleranceMiddleware(lambda request: None)
        request = RequestFactory().post(
            "/teachers-and-staff/",
            HTTP_HOST="pv-abc.freebuff.site",
            HTTP_X_FORWARDED_HOST="127.0.0.1:3000",
            HTTP_ORIGIN="https://pv-abc.freebuff.site")
        middleware.process_view(request, None, (), {})
        self.assertTrue(request.csrf_processing_done)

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

    @override_settings(ALLOWED_HOSTS=["pv-abc.freebuff.site", "testserver"])
    def test_preview_page_without_a_form_does_not_crash(self):
        """A first-time visitor has no csrftoken cookie yet.

        The homepage renders no form, so Django never resolves a token; the
        preview middleware still asked CSRF to rewrite the cookie and Django
        raised KeyError('CSRF_COOKIE'), turning every preview homepage into a
        500 for a visitor arriving without cookies.
        """
        client = Client(HTTP_HOST="pv-abc.freebuff.site")
        res = client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("csrftoken", res.cookies)
        self.assertEqual(res.cookies["csrftoken"]["samesite"], "None")
        self.assertTrue(res.cookies["csrftoken"]["secure"])
