"""Issue reports: the school survey page and the Control Tower tracker."""
from django.test import TestCase
from django.urls import reverse

from results.models import School, User

from .models import Issue, IssueEvent


class IssueReportTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Issue Academy", code="ISS1")
        self.admin = User.objects.create_user(
            username="iss_admin", email="a@iss.test", password="x",
            role="admin", school=self.school)
        self.ceo = User.objects.create_user(
            username="iss_ceo", email="c@iss.test", password="x", role="ceo")
        self.client.force_login(self.admin)

    def _report(self, **extra):
        data = {
            "title": "Fee receipts do not print the logo",
            "trying": "Print a fee receipt for a parent.",
            "happened": "The logo area is blank.",
            "expected": "The school logo at the top.",
            "severity": "high",
        }
        data.update(extra)
        return self.client.post(reverse("issues:report"), data)

    def test_report_page_opens_for_a_school_admin(self):
        resp = self.client.get(reverse("issues:report"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "What happened?")

    def test_the_school_pages_use_tabs_and_no_side_rail(self):
        for name in ("issues:report", "issues:my_issues"):
            with self.subTest(name=name):
                resp = self.client.get(reverse(name))
                self.assertEqual(resp.status_code, 200)
                html = resp.content.decode()
                self.assertIn('class="iss-tabs"', html)
                self.assertNotIn("iss-rail", html)

    def test_report_creates_an_issue_with_a_reference(self):
        resp = self._report()
        self.assertRedirects(resp, reverse("issues:my_issues"))
        issue = Issue.objects.get()
        self.assertEqual(issue.school, self.school)
        self.assertEqual(issue.reporter, self.admin)
        self.assertEqual(issue.severity, "high")
        self.assertEqual(issue.status, "new")
        self.assertTrue(issue.reference.startswith("ISS-"))
        self.assertEqual(issue.events.count(), 1)

    def test_report_needs_the_three_answers(self):
        resp = self._report(title="")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Issue.objects.exists())

    def test_teacher_cannot_open_the_report_page(self):
        teacher = User.objects.create_user(
            username="iss_teacher", password="x", role="teacher",
            school=self.school)
        self.client.force_login(teacher)
        resp = self.client.get(reverse("issues:report"))
        self.assertRedirects(resp, reverse("dashboard"),
                             fetch_redirect_response=False)

    def test_my_reports_lists_only_this_school(self):
        other = School.objects.create(name="Other Academy", code="ISS2")
        Issue.objects.create(school=other, reporter=self.admin, title="Elsewhere",
                             trying="x", happened="y")
        self._report()
        body = self.client.get(reverse("issues:my_issues")).content.decode()
        self.assertIn("Fee receipts do not print the logo", body)
        self.assertNotIn("Elsewhere", body)


class ControlTowerIssueTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Track Academy", code="TRK1")
        self.admin = User.objects.create_user(
            username="trk_admin", password="x", role="admin", school=self.school)
        self.ceo = User.objects.create_user(
            username="trk_ceo", password="x", role="ceo")
        self.issue = Issue.objects.create(
            school=self.school, reporter=self.admin, title="Login loop",
            trying="Reset a password.", happened="The new password is refused.",
            severity="critical")

    def test_school_admin_cannot_open_the_tracker(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("issues:ct_dashboard"))
        self.assertRedirects(resp, reverse("dashboard"),
                             fetch_redirect_response=False)

    def test_tracker_lists_the_report(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("issues:ct_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Login loop")
        self.assertContains(resp, self.issue.reference)

    def test_reply_moves_the_issue_to_waiting_and_notifies(self):
        self.client.force_login(self.ceo)
        resp = self.client.post(
            reverse("issues:ct_action", args=[self.issue.pk, "reply"]),
            {"body": "We found the cause. Try again in 10 minutes."})
        self.assertRedirects(resp, reverse("issues:ct_detail", args=[self.issue.pk]))
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, "waiting")
        self.assertIsNotNone(self.issue.first_response_at)
        self.assertTrue(self.issue.events.filter(kind="reply").exists())

    def test_internal_note_stays_in_the_tower(self):
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("issues:ct_action", args=[self.issue.pk, "internal"]),
            {"body": "Cache not cleared on reset."})
        self.assertTrue(self.issue.events.filter(kind="internal").exists())
        self.client.force_login(self.admin)
        body = self.client.get(reverse("issues:my_issues")).content.decode()
        self.assertNotIn("Cache not cleared", body)

    def test_notify_button_tells_the_reporter(self):
        self.client.force_login(self.ceo)
        resp = self.client.post(
            reverse("issues:ct_action", args=[self.issue.pk, "notify"]),
            {"body": "We are on it."})
        self.assertRedirects(resp, reverse("issues:ct_detail", args=[self.issue.pk]))
        self.assertTrue(self.issue.events.filter(kind="notify").exists())

    def test_resolve_sets_the_resolved_time(self):
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("issues:ct_action", args=[self.issue.pk, "status"]),
            {"status": "resolved"})
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, "resolved")
        self.assertIsNotNone(self.issue.resolved_at)

    def test_control_tower_sidebar_has_the_issues_button(self):
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("issues:ct_dashboard")).content.decode()
        self.assertIn(reverse("issues:ct_dashboard"), body)
        self.assertIn("Issues", body)
