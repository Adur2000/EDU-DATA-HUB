"""Issue reports: the school survey page and the Control Tower tracker."""
from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from results.models import School, User

from .models import Issue, IssueEvent

MAIL = {"EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
        "ADMINS": [("Support", "support@example.com")]}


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


@override_settings(**MAIL)
class IssueEmailTests(TestCase):
    """A report emails the reporter and the admins; a late reply is reminded."""

    def setUp(self):
        self.school = School.objects.create(name="Mail Academy", code="MAI1")
        self.admin = User.objects.create_user(
            username="mai_admin", email="reporter@mai.test", password="x",
            role="admin", school=self.school)
        self.ceo = User.objects.create_user(
            username="mai_ceo", password="x", role="ceo")

    def _report(self, severity="high"):
        self.client.force_login(self.admin)
        return self.client.post(reverse("issues:report"), {
            "title": "Reports page is blank",
            "trying": "Open the reports page.",
            "happened": "The page shows no data.",
            "severity": severity,
        })

    def _issue(self, severity="medium", age_hours=0):
        issue = Issue.objects.create(
            school=self.school, reporter=self.admin, title="Login loop",
            trying="Reset a password.", happened="The new password is refused.",
            severity=severity)
        Issue.objects.filter(pk=issue.pk).update(
            created_at=timezone.now() - timedelta(hours=age_hours))
        issue.refresh_from_db()
        return issue

    def test_a_report_emails_the_reporter_and_the_admins(self):
        self._report()
        issue = Issue.objects.get()
        self.assertEqual(len(mail.outbox), 2)
        recipients = {address for email in mail.outbox
                      for address in email.to}
        self.assertEqual(recipients,
                         {"reporter@mai.test", "support@example.com"})
        reporter_mail = mail.outbox[0]
        self.assertIn(issue.reference, reporter_mail.subject)
        self.assertIn(issue.reference, reporter_mail.body)
        self.assertIn(issue.reference, mail.outbox[1].subject)
        self.assertIn("Reports page is blank", mail.outbox[1].body)

    def test_a_reporter_without_email_does_not_block_the_admin_alert(self):
        self.admin.email = ""
        self.admin.save(update_fields=["email"])
        self._report()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["support@example.com"])

    def test_no_admins_configured_still_emails_the_reporter(self):
        with override_settings(ADMINS=[]):
            self._report()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["reporter@mai.test"])

    def test_reminder_goes_out_once_after_the_reply_target(self):
        issue = self._issue(severity="high", age_hours=5)
        call_command("issue_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["support@example.com"])
        self.assertIn("Reply overdue", mail.outbox[0].subject)
        self.assertIn(issue.reference, mail.outbox[0].subject)
        issue.refresh_from_db()
        self.assertIsNotNone(issue.reminder_sent_at)
        call_command("issue_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_no_reminder_inside_the_target(self):
        self._issue(severity="high", age_hours=2)
        call_command("issue_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)

    def test_no_reminder_after_a_reply_or_when_closed(self):
        replied = self._issue(severity="critical", age_hours=3)
        replied.first_response_at = timezone.now()
        replied.save(update_fields=["first_response_at"])
        closed = self._issue(severity="critical", age_hours=3)
        closed.status = "resolved"
        closed.save(update_fields=["status"])
        call_command("issue_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)

    def test_dry_run_sends_nothing(self):
        self._issue(severity="low", age_hours=50)
        call_command("issue_reminders", "--dry-run", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)
        self.assertIsNone(Issue.objects.get().reminder_sent_at)
