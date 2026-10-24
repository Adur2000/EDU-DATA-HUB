"""/reports/academic/ — TemplateDoesNotExist regression + access control.

The view used to render the bare template name ``academic_reports.html``
while the file lives at ``results/templates/results/academic_reports.html``,
so every request (anonymous and authorised alike) ended in a 500. Part of
the academic-reports fix change set, kept separate from the SEO/security
work so each can be reviewed independently.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.models import School

User = get_user_model()


class AcademicReportsPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="AR Academy", code="AR1")
        cls.admin = User.objects.create_user(
            username="ar_admin", password="x", role="admin",
            school=cls.school,
        )

    def test_anonymous_redirected_to_login(self):
        res = self.client.get("/reports/academic/")
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login/", res["Location"])

    def test_authorized_user_gets_page_without_template_error(self):
        """The page renders 200 with the corrected template path — no
        TemplateDoesNotExist."""
        self.client.force_login(self.admin)
        res = self.client.get("/reports/academic/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Academic Reports")

    def test_url_still_resolves(self):
        self.assertEqual(
            reverse("academic_reports"), "/reports/academic/")
