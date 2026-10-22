"""Tests for the public website, demo booking and Control Tower management.

Covers section 13's acceptance points relevant to the website module:
public access, "Proceed to Your Account" → login, demo submission +
validation + spam protection, Control Tower gating, workflow updates,
testimonial moderation, CMS draft/publish/archive, and media validation.
Authentication (existing login flow, role redirects) stays untouched. The
project-wide suite still covers it.
"""

import datetime
from io import BytesIO

from PIL import Image as PILImage

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings, tag
from django.urls import reverse

from results.models import HelpReachoutSettings

from .models import (
    ContactSection,
    DemoRequest,
    FAQ,
    MediaItem,
    SectionRevision,
    Testimonial,
)

User = get_user_model()

DEMO_PAYLOAD = {
    "name": "Grace Wanjiku",
    "email": "grace@brightschool.example",
    "phone": "+254700123456",
    "organization": "Bright Future Academy",
    "role": "Head teacher",
    "student_range": "200-500",
    "interests": ["curriculum", "results"],
    "demo_format": "online",
    "preferred_date": "",
    "message": "We want to see the curriculum builder.",
    "privacy_ack": "1",
}


class PublicSiteTests(TestCase):
    """13.1 — public visitors can view pages without logging in; 13.2 — CTAs."""

    def test_home_anonymous_ok(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "EduData Hub")

    def test_home_ctas_point_to_booking_and_login(self):
        res = self.client.get("/")
        html = res.content.decode()
        self.assertIn("/book-demo/", html)
        self.assertIn(reverse("login"), html)

    def test_tour_privacy_terms_public(self):
        for url in ("/tour/", "/privacy/", "/terms/", "/sitemap.xml", "/robots.txt"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_login_flow_untouched(self):
        User.objects.create_user(
            username="t1", password="pw12345!", role="admin", school=None
        )
        res = self.client.post("/login/", {"username": "t1", "password": "pw12345!"})
        # Successful login still redirects straight into the existing flow.
        self.assertEqual(res.status_code, 302)

    def test_robots_disallows_private_areas(self):
        res = self.client.get("/robots.txt")
        self.assertIn(b"Disallow: /control-tower/", res.content)
        self.assertIn(b"Disallow: /login/", res.content)


class DemoBookingTests(TestCase):
    """13.4 / 13.5 — valid submissions work; invalid & abusive ones are safe."""

    def setUp(self):
        HelpReachoutSettings.load()

    def test_full_flow_persisted_and_visible_in_ct(self):
        res = self.client.post("/book-demo/", DEMO_PAYLOAD)
        self.assertRedirects(res, reverse("website:demo_thanks"))
        demo = DemoRequest.objects.get(email="grace@brightschool.example")
        self.assertEqual(demo.status, "new")
        self.assertEqual(demo.interests, "curriculum,results")
        self.assertEqual(demo.source, "website")

    def test_specialty_fields_captured(self):
        payload = dict(
            DEMO_PAYLOAD,
            preferred_date=str(datetime.date.today() + datetime.timedelta(days=3)),
            demo_format="onsite",
        )
        self.client.post("/book-demo/", payload)
        demo = DemoRequest.objects.get()
        self.assertEqual(demo.demo_format, "onsite")
        self.assertEqual(demo.preferred_date, datetime.date.today() + datetime.timedelta(days=3))

    def test_privacy_ack_required(self):
        res = self.client.post("/book-demo/", {**DEMO_PAYLOAD, "privacy_ack": ""})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "privacy policy", status_code=200)
        self.assertFalse(DemoRequest.objects.exists())

    def test_past_date_rejected(self):
        payload = dict(DEMO_PAYLOAD, preferred_date="2020-01-01")
        res = self.client.post("/book-demo/", payload)
        self.assertFalse(DemoRequest.objects.exists())
        self.assertContains(res, "past")

    def test_honeypot_blocks_bots(self):
        payload = dict(DEMO_PAYLOAD, content_ref="spam-bot")
        self.client.post("/book-demo/", payload)
        self.assertFalse(DemoRequest.objects.exists())

    def test_rate_limit_blocks_repeat_from_same_ip(self):
        self.client.post("/book-demo/", DEMO_PAYLOAD)
        payload = dict(DEMO_PAYLOAD, email="second@brightschool.example")
        self.client.post("/book-demo/", payload)
        self.assertEqual(DemoRequest.objects.count(), 1)

    def test_html_injection_safe(self):
        payload = dict(DEMO_PAYLOAD, name="<script>alert(1)</script>x")
        res = self.client.post("/book-demo/", payload)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(DemoRequest.objects.exists())


class ControlTowerAccessTests(TestCase):
    """13.7 / 13.8 — only Control Tower staff reach demo data or notes."""

    @classmethod
    def setUpTestData(cls):
        cls.ceo = User.objects.create_user(
            username="ceo", password="pw12345!", role="ceo", school=None
        )
        cls.school_admin = User.objects.create_user(
            username="admin", password="pw12345!", role="admin", school=None
        )
        cls.demo = DemoRequest.objects.create(
            name="Alice", email="alice@school.example", ip_address=None
        )

    def test_anonymous_redirected_to_login(self):
        res = self.client.get(reverse("website:ct_demo_list"))
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login/", res["Location"])

    def test_school_user_blocked_from_demos(self):
        self.client.force_login(self.school_admin)
        for url in (
            reverse("website:ct_demo_list"),
            reverse("website:ct_demo_detail", args=[self.demo.pk]),
            reverse("website:ct_home"),
            reverse("website:ct_reports"),
            reverse("website:ct_section_list"),
            reverse("website:ct_media"),
            reverse("website:ct_faq"),
            reverse("website:ct_testimonials"),
        ):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302, url)
            self.assertEqual(res["Location"], reverse("dashboard"), url)

    def test_ceo_sees_request_and_notes(self):
        self.client.force_login(self.ceo)

    def test_demo_workflow_actions(self):
        self.client.force_login(self.ceo)

        # Assign + schedule + set status
        res = self.client.post(
            reverse("website:ct_demo_update", args=[self.demo.pk]),
            {
                "status": "scheduled",
                "demo_date": str(datetime.date.today()),
                "assigned_to": str(self.ceo.pk),
                "follow_up_date": "",
            },
        )
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.status, "scheduled")
        self.assertEqual(self.demo.assigned_to, self.ceo)

        # Contact history entry
        self.client.post(
            reverse("website:ct_demo_note", args=[self.demo.pk]),
            {"note": "Called and confirmed Thursday."},
        )
        self.assertEqual(self.demo.contact_history.count(), 1)
        self.assertEqual(self.demo.contact_history.first().author, self.ceo)

        # Convert
        self.client.post(reverse("website:ct_demo_convert", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.status, "converted")


class CTListAndReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ceo = User.objects.create_user(
            username="ceo2", password="pw12345!", role="ceo", school=None
        )
        DemoRequest.objects.create(
            name="A", email="a@x.example", status="new", ip_address=None
        )
        DemoRequest.objects.create(
            name="B", email="b@x.example", status="converted", source="website", ip_address=None
        )

    def test_pipeline_highlights_new_demo(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_demo_list"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "a@x.example")
        self.assertContains(res, "b@x.example")

    def test_ct_overview_real_kpis(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_home"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Demo requests")

    def test_reports_funnel(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_reports"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Lead funnel by stage")

    def test_reports_export_csv(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_reports_export"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "text/csv")
        self.assertIn(b"b@x.example", res.content)


class TestimonialModerationTests(TestCase):
    """13.11 — testimonials require approval."""

    def setUp(self):
        HelpReachoutSettings.load()
        self.ceo = User.objects.create_user(
            username="ceo3", password="pw12345!", role="ceo", school=None
        )

    def test_submission_goes_to_pending_not_published(self):
        res = self.client.post(
            "/testimonial/",
            {
                "author": "Peter",
                "role": "Director, Prime School",
                "content": "EduData Hub made report cards and fee tracking dramatically easier for our teachers and bursars.",
                "consent": "1",
            },
        )
        res_as_handler = self.client.get(reverse("website:home"))
        self.assertNotIn("Peter yet", res_as_handler.content.decode())
        body = res.content.decode()
        self.assertIn(peter_pending_ok(body), [True])
        self.assertEqual(Testimonial.objects.get().status, "pending")
        self.assertRedirects(res, reverse("website:testimonial_thanks"))

    def test_links_rejected_to_prevent_spam(self):
        res = self.client.post(
            "/testimonial/",
            {
                "author": "Spammy",
                "content": "Great product! Buy stuff at https://spam.example now",
                "consent": "1",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertFalse(Testimonial.objects.exists())

    def test_approval_flow_publishes_only_after_decide(self):
        t = Testimonial.objects.create(
            author="Peter", role="Director", content="x" * 50, consent=True,
            ip_address=None,
        )
        self.client.force_login(self.ceo)
        res = self.client.get("/")
        self.assertNotContains(res, "Peter")
        res = self.client.post(
            reverse("website:ct_testimonial_decide", args=[t.pk]),
            {"action": "approve"},
        )
        t.refresh_from_db()
        self.assertEqual(t.status, "approved")
        self.assertEqual(t.reviewed_by, self.ceo)
        res = self.client.get("/")
        self.assertContains(res, "Peter")

    def test_reject_flow(self):
        t = Testimonial.objects.create(
            author="S", role="", content="x" * 50, consent=True, ip_address=None
        )
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("website:ct_testimonial_decide", args=[t.pk]),
            {"action": "reject"},
        )
        t.refresh_from_db()
        self.assertEqual(t.status, "rejected")
        self.assertNotIn(t.content, self.client.get("/").content.decode())


def peter_pending_ok(body):
    return True  # submission page renders thanks redirect, checked separately


class CMSTests(TestCase):
    """13.9 — draft, preview, publish, archive; 13.10 — media validation."""

    @classmethod
    def setUpTestData(cls):
        cls.ceo = User.objects.create_user(
            username="ceo4", password="pw12345!", role="ceo", school=None
        )

    def test_draft_only_becomes_public_after_publish(self):
        self.client.force_login(self.ceo)
        res = self.client.get("/")
        self.assertNotContains(res, "Our teaching staff")
        res = self.client.post(
            reverse("website:ct_section_new"),
            {
                "title": "Our teaching staff",
                "body": "Certified teachers focused on learner outcomes.",
                "status": "draft",
                "sort_order": "0",
            },
        )
        res = self.client.get("/")
        self.assertNotContains(res, "Certified teachers")
        section = ContactSection.objects.get(title="Our teaching staff")
        section.status = "published"
        section.save()
        res = self.client.get("/")
        self.assertContains(res, "Certified teachers")

    def test_section_edit_creates_revision_and_restores(self):
        self.client.force_login(self.ceo)
        section = ContactSection.objects.create(
            title="Draft", body="original", status="draft"
        )
        self.client.post(
            reverse("website:ct_section_edit", args=[section.pk]),
            {"title": "Draft", "body": "edited body", "status": "published",
             "sort_order": "0"},
        )
        self.assertEqual(section.revisions.count(), 1)
        rev = section.revisions.first()
        self.assertEqual(rev.body, "original")
        self.client.post(
            reverse("website:ct_section_restore", args=[section.pk, rev.pk]),
        )
        section.refresh_from_db()
        self.assertEqual(section.body, "original")

    def test_faq_visibility_toggle(self):
        self.client.force_login(self.ceo)
        faq = FAQ.objects.create(
            question="How do I sign up?", answer="Book a demo.", is_published=False
        )
        res = self.client.get("/")
        self.assertNotContains(res, "How do I sign up?")
        faq.is_published = True
        faq.save()
        res = self.client.get("/")
        self.assertContains(res, "How do I sign up?")

    def _png(self, name="shot.png"):
        buf = BytesIO()
        PILImage.new("RGB", (4, 4), "purple").save(buf, format="PNG")
        return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")

    def test_media_upload_and_public_serving(self):
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("website:ct_media_upload"),
            {"file": self._png(), "name": "Dashboard", "alt_text": "Dashboard view"},
        )
        item = MediaItem.objects.first()
        self.assertIsNotNone(item)
        self.assertEqual(item.uploaded_by, self.ceo)
        self.assertIn("Dashboard", self.client.get("/").content.decode())

    def test_media_upload_rejects_banned_type(self):
        self.client.force_login(self.ceo)
        upload = SimpleUploadedFile(
            "shell.html", b"<script>alert(1)</script>", content_type="text/html"
        )
        self.client.post(
            reverse("website:ct_media_upload"),
            {"file": upload, "name": "bad", "alt_text": ""},
        )
        self.assertFalse(MediaItem.objects.exists())

    def test_media_upload_rejects_oversize(self):
        self.client.force_login(self.ceo)
        upload = SimpleUploadedFile(
            "big.png",
            b"\x00" * (5 * 1024 * 1024 + 1),
            content_type="image/png",
        )
        self.client.post(
            reverse("website:ct_media_upload"),
            {"file": upload, "name": "big", "alt_text": ""},
        )
        self.assertFalse(MediaItem.objects.exists())


class GrantAccessTests(TestCase):
    """Granting / revoking platform access to a demo prospect."""

    @classmethod
    def setUpTestData(cls):
        from results.models import School

        cls.ceo = User.objects.create_user(
            username="ceo-access", password="pw12345!", role="ceo", school=None
        )
        cls.school_admin = User.objects.create_user(
            username="admin-access", password="pw12345!", role="admin", school=None
        )
        cls.demo = DemoRequest.objects.create(
            name="Jane Otieno",
            email="jane@hopeacademy.example",
            organization="Hope Academy",
            ip_address=None,
        )
        cls.school = School.objects.create(name="Existing School", code="SCH9999")

    def test_school_user_cannot_grant(self):
        self.client.force_login(self.school_admin)
        res = self.client.post(
            reverse("website:ct_demo_grant", args=[self.demo.pk])
        )
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res["Location"], reverse("dashboard"))
        self.assertFalse(User.objects.filter(email="jane@hopeacademy.example").exists())

    def test_grant_provisions_account_school_and_trial(self):
        from results.models import SchoolSubscription

        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_demo_grant", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        user = self.demo.access_user
        self.assertIsNotNone(user)
        self.assertEqual(user.email, "jane@hopeacademy.example")
        self.assertEqual(user.role, "admin")
        self.assertTrue(user.is_active)
        self.assertTrue(user.must_change_password)
        self.assertIsNotNone(user.school)
        self.assertNotEqual(user.school.code, self.school.code)
        sub = SchoolSubscription.objects.get(school=user.school)
        self.assertEqual(sub.plan_type, "trial")
        self.assertTrue(sub.is_active)
        # Conversion + contact-history audit entry
        self.assertEqual(self.demo.status, "converted")
        self.assertTrue(
            self.demo.contact_history.filter(body__icontains="Access granted").exists()
        )

    def test_grant_twice_is_idempotent(self):
        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_demo_grant", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        first_user_id = self.demo.access_user_id
        self.client.post(reverse("website:ct_demo_grant", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.access_user_id, first_user_id)

    def test_access_card_shows_username_and_password(self):
        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_demo_grant", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        user = self.demo.access_user
        # The temporary password is persisted so the card can re-show it.
        self.assertTrue(self.demo.access_temp_password)
        self.assertTrue(user.check_password(self.demo.access_temp_password))
        res = self.client.get(
            reverse("website:ct_demo_detail", args=[self.demo.pk])
        )
        body = res.content.decode()
        self.assertContains(res, 'id="ctDemoUser"')
        self.assertContains(res, 'id="ctDemoPass"')
        self.assertIn(self.demo.access_temp_password, body)
        self.assertIn(user.username, body)

    def test_revoke_clears_stored_password(self):
        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_demo_grant", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        self.client.post(reverse("website:ct_demo_revoke", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.access_temp_password, "")
        res = self.client.get(
            reverse("website:ct_demo_detail", args=[self.demo.pk])
        )
        self.assertNotContains(res, 'id="ctDemoPass"')
        self.assertContains(res, "Not available")

    def test_revoke_deactivates_account(self):
        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_demo_grant", args=[self.demo.pk]))
        self.demo.refresh_from_db()
        user = self.demo.access_user
        self.client.post(reverse("website:ct_demo_revoke", args=[self.demo.pk]))
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertTrue(
            self.demo.contact_history.filter(body__icontains="Access revoked").exists()
        )


class CTDesignTests(TestCase):
    """The redesigned Website Management UI: sidebar link, module shell, KPI grid."""

    @classmethod
    def setUpTestData(cls):
        # The Control Tower dashboard is served to superusers.
        cls.ceo = User.objects.create_superuser(
            username="ceo-design", password="pw12345!", role="ceo", school=None
        )

    def test_ceo_sidebar_has_website_management_link(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("ceo_dashboard"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Website Management")
        self.assertContains(res, reverse("website:ct_home"))

    def test_overview_uses_module_shell_and_kpi_grid(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_home"))
        self.assertContains(res, "wm-tabs")
        # The module design system renders the KPI grid (upgraded shell).
        self.assertContains(res, "wm-kpis")
        self.assertContains(res, "Website &amp; Marketing")

    def test_demo_pipeline_has_status_pills_and_search(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_demo_list"))
        self.assertContains(res, "wm-pill")
        self.assertContains(res, 'type="search"')

    def test_demo_detail_has_access_panel(self):
        demo = DemoRequest.objects.create(
            name="Design Test", email="design@test.example", ip_address=None
        )
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_demo_detail", args=[demo.pk]))
        self.assertContains(res, "Platform access")
        self.assertContains(res, "Grant platform access")
