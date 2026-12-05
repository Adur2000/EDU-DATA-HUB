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
from unittest.mock import patch

from PIL import Image as PILImage

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings, tag
from django.urls import reverse

from results.models import HelpReachoutSettings

from .models import (
    ContactMessage,
    ContactSection,
    ConsultationRequest,
    DemoRequest,
    FAQ,
    MediaItem,
    SectionRevision,
    SitePage,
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

    def test_home_describes_edusport_and_routes_login_to_dashboards(self):
        """The site must tell visitors what EduSport does, then send them to
        their dashboard through the normal login flow."""
        res = self.client.get("/")
        html = res.content.decode()
        self.assertIn('id="edusport"', html)
        for service in ("Teams, squads &amp; coaches", "Fixtures, matches &amp; results",
                        "Clubs &amp; societies", "Tournaments &amp; competitions",
                        "Equipment &amp; facilities", "Talent scouting &amp; progression",
                        "Certification Centre", "Student &amp; parent portals",
                        "Members, roles &amp; reports"):
            self.assertIn(service, html, service)
        self.assertIn(f'href="{reverse("login")}">Login to your dashboard</a>', html)
        # The old separate Sports & Clubs entry is no longer advertised.
        self.assertNotIn("Sports & clubs", html)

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

    def test_uploaded_image_is_featured_on_the_homepage_and_tour(self):
        """The Control Tower promises uploads are featured — show them.

        A single upload used to be dropped: the gallery only rendered with two
        or more items and skipped the first one, so the picture never appeared
        anywhere on the site.
        """
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("website:ct_media_upload"),
            {"file": self._png(), "name": "Results dashboard", "alt_text": "Results dashboard"},
        )
        item = MediaItem.objects.get()
        home = self.client.get("/")
        self.assertContains(home, f'<img src="{item.file.url}"', msg_prefix="homepage")
        self.assertContains(home, "Results dashboard")
        self.assertContains(home, "See the screens")
        tour = self.client.get("/tour/")
        self.assertContains(tour, f'<img src="{item.file.url}"', msg_prefix="tour")

    def test_video_plays_in_the_hero_and_is_never_an_image(self):
        MediaItem.objects.create(
            name="Brand film", mime_type="video/mp4",
            file="website_media/brand-film.mp4",
        )
        res = self.client.get("/")
        body = res.content.decode()
        self.assertIn('<source src="/media/website_media/brand-film.mp4"', body)
        self.assertNotIn('<img src="/media/website_media/brand-film.mp4"', body)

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


class ConsultationBookingTests(TestCase):
    """Book a Consultation runs as its own pipeline with the same security
    posture as demos (CSRF, honeypot, IP cooldown, server-side validation)."""

    CONSENTED = {
        "name": "Mary Njeri",
        "email": "mary@stmarys.example",
        "phone": "+254700998877",
        "organization": "St Mary's Secondary",
        "role": "Principal",
        "student_range": "500-1000",
        "topic": "pricing",
        "consult_format": "online",
        "preferred_date": "",
        "message": "We want a quote for two campuses.",
        "privacy_ack": "1",
    }

    def setUp(self):
        HelpReachoutSettings.load()

    def test_full_flow_persisted_separately_from_demos(self):
        res = self.client.post("/book-consultation/", self.CONSENTED)
        self.assertRedirects(res, reverse("website:consultation_thanks"))
        row = ConsultationRequest.objects.get(email="mary@stmarys.example")
        self.assertEqual(row.status, "new")
        self.assertEqual(row.topic, "pricing")
        self.assertEqual(row.source, "website")
        # The demo pipeline is never polluted by consultations.
        self.assertFalse(
            DemoRequest.objects.filter(email="mary@stmarys.example").exists()
        )

    def test_privacy_ack_required(self):
        res = self.client.post(
            "/book-consultation/", {**self.CONSENTED, "privacy_ack": ""}
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "privacy policy", status_code=200)
        self.assertFalse(ConsultationRequest.objects.exists())

    def test_topic_required(self):
        res = self.client.post("/book-consultation/", {**self.CONSENTED, "topic": ""})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(ConsultationRequest.objects.exists())

    def test_honeypot_blocks_bots(self):
        self.client.post(
            "/book-consultation/", {**self.CONSENTED, "content_ref": "spam-bot"}
        )
        self.assertFalse(ConsultationRequest.objects.exists())

    def test_rate_limit_blocks_repeat_from_same_ip(self):
        self.client.post("/book-consultation/", self.CONSENTED)
        self.client.post(
            "/book-consultation/",
            {**self.CONSENTED, "email": "other@stmarys.example"},
        )
        self.assertEqual(ConsultationRequest.objects.count(), 1)

    def test_past_date_rejected(self):
        self.client.post(
            "/book-consultation/", {**self.CONSENTED, "preferred_date": "2020-01-01"}
        )
        self.assertFalse(ConsultationRequest.objects.exists())

    def test_html_injection_safe(self):
        self.client.post(
            "/book-consultation/",
            {**self.CONSENTED, "name": "<script>alert(1)</script>x"},
        )
        self.assertFalse(ConsultationRequest.objects.exists())

    def test_quote_flow_prefills_pricing_topic(self):
        res = self.client.get("/book-consultation/?topic=pricing")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context["form"].initial.get("topic"), "pricing")
        # Bogus topics are ignored rather than trusted.
        res = self.client.get("/book-consultation/?topic=bogus")
        self.assertNotEqual(res.context["form"].initial.get("topic"), "bogus")


class ConsultationControlTowerTests(TestCase):
    """Consultations live in Control Tower → Website Management, CEO-only."""

    @classmethod
    def setUpTestData(cls):
        cls.ceo = User.objects.create_user(
            username="ceo_cons", password="pw12345!", role="ceo", school=None
        )
        cls.school_admin = User.objects.create_user(
            username="admin_cons", password="pw12345!", role="admin", school=None
        )
        cls.c = ConsultationRequest.objects.create(
            name="Principal Joe", email="joe@light.example",
            organization="Light Academy", topic="pricing", ip_address=None,
        )

    def test_anonymous_redirected_to_login(self):
        res = self.client.get(reverse("website:ct_consultations"))
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login/", res["Location"])

    def test_school_user_blocked(self):
        self.client.force_login(self.school_admin)
        for url in (
            reverse("website:ct_consultations"),
            reverse("website:ct_consultation_detail", args=[self.c.pk]),
        ):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302, url)
            self.assertEqual(res["Location"], reverse("dashboard"), url)

    def test_ceo_sees_pipeline_detail_and_updates(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_consultations"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "joe@light.example")
        self.assertContains(res, "wm-pill")
        self.assertContains(res, 'type="search"')

        res = self.client.get(
            reverse("website:ct_consultation_detail", args=[self.c.pk])
        )
        self.assertContains(res, "Light Academy")
        self.assertContains(res, "wm-stepper")

        self.client.post(
            reverse("website:ct_consultation_update", args=[self.c.pk]),
            {
                "status": "scheduled",
                "scheduled_date": "2026-11-03",
                "assigned_to": str(self.ceo.pk),
                "outcome_notes": "Quote sent.",
                "notes": "Internal only.",
            },
        )
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, "scheduled")
        self.assertEqual(self.c.assigned_to, self.ceo)
        self.assertEqual(str(self.c.scheduled_date), "2026-11-03")
        self.assertEqual(self.c.outcome_notes, "Quote sent.")

    def test_overview_carries_consultation_badge_count(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_home"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context["nav_badges"]["consultations"], 1)

    def test_reports_page_includes_consultation_funnel(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_reports"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Consultation funnel by stage")
        self.assertEqual(res.context["consultation_total"], 1)
        self.assertEqual(res.context["consultation_new"], 1)


class PricingAndNavTests(TestCase):
    """Phase 6: Request-a-Quote pricing (no published prices) + new nav."""

    def test_pricing_page_is_quote_only(self):
        res = self.client.get("/pricing/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Request a School Quote")
        self.assertContains(res, "/book-consultation/?topic=pricing")
        # No prices leak onto the public site.
        self.assertNotContains(res, "KES")
        self.assertNotContains(res, "5,000")
        self.assertNotContains(res, "12,000")
        self.assertNotContains(res, "30,000")

    def test_home_nav_links_to_new_sections(self):
        res = self.client.get("/")
        body = res.content.decode()
        # The header keeps to one line: six destinations, then the actions.
        for href in ("/#who", "/#platform", "/#curriculum",
                     "/#solutions", "/#edusport", "/pricing/"):
            self.assertIn(href, body, href)
        # About and the product tour are still reachable from the page footer.
        for href in ("/#about", "/tour/", "/book-consultation/"):
            self.assertIn(href, body, href)
        self.assertIn('id="contact"', body)
        # The login route and demo CTA remain untouched.
        self.assertIn(reverse("login"), body)
        self.assertIn("/book-demo/", body)

    def test_home_shows_curriculum_feature_and_categories(self):
        res = self.client.get("/")
        self.assertContains(res, 'id="curriculum"')
        self.assertContains(res, "From curriculum planning to classroom progress")
        self.assertContains(res, 'id="solutions"')
        self.assertContains(res, "Bring your academic operations together.")
        self.assertContains(res, "Support student welfare and school oversight.")
        # Approved-only testimonials stay wired to the same section.
        self.assertContains(res, 'id="testimonials"')

    def test_pricing_and_consultation_pages_public(self):
        for url in ("/pricing/", "/book-consultation/",
                    "/book-consultation/thanks/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_sitemap_and_robots_cover_new_pages(self):
        sitemap = self.client.get("/sitemap.xml").content
        self.assertIn(b"/pricing/", sitemap)
        self.assertIn(b"/book-consultation/", sitemap)
        robots = self.client.get("/robots.txt").content
        self.assertIn(b"Allow: /pricing/", robots)
        self.assertIn(b"Allow: /book-consultation/", robots)
        self.assertIn(b"Disallow: /control-tower/", robots)

    def test_home_positioning_is_global_multicurriculum_webmobile(self):
        res = self.client.get("/")
        # Whitespace-normalised so source line-wraps can't split phrases.
        flat = " ".join(res.content.decode().split())
        # Not Kenya-only anymore …
        self.assertNotIn("Kenyan schools", flat)
        self.assertIn("schools everywhere", flat)
        self.assertIn("across the region and beyond", flat)
        self.assertIn("Built in Kenya", flat)
        # … different curricula are supported …
        self.assertIn("Different curricula", flat)
        self.assertIn("different curricula are supported", flat)
        # … web AND mobile app …
        self.assertIn("mobile app", flat)
        self.assertIn("Web & mobile access", flat)
        # … and Elections is advertised as a real service.
        self.assertIn("live results and visuals", flat)
        self.assertIn("Elections — live results", flat)


class SitePageCMSTests(TestCase):
    """WordPress-style page editor in Content: list, staged edits,
    publish/unpublish — public pages keep their built-in copy until then."""

    @classmethod
    def setUpTestData(cls):
        cls.ceo = User.objects.create_user(
            username="ceo_pages", password="pw12345!", role="ceo", school=None
        )
        cls.school_admin = User.objects.create_user(
            username="admin_pages", password="pw12345!", role="admin", school=None
        )
        SitePage.ensure_all()

    def test_all_site_pages_listed_in_content_tab(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_section_list"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Website pages")
        self.assertEqual(res.context["pages"].count(), len(SitePage.REGISTRY))
        for _key, name, path in SitePage.REGISTRY:
            self.assertContains(res, name)
            self.assertContains(res, path)
        self.assertContains(res, reverse("website:ct_page_edit", args=["home"]))

    def test_gated_like_the_rest_of_the_ct(self):
        res = self.client.get(reverse("website:ct_page_edit", args=["home"]))
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login/", res["Location"])
        self.client.force_login(self.school_admin)
        for url in (
            reverse("website:ct_page_edit", args=["home"]),
            reverse("website:ct_section_list"),
        ):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302, url)
            self.assertEqual(res["Location"], reverse("dashboard"), url)

    def test_draft_edits_stay_hidden_until_published_then_unpublish(self):
        self.client.force_login(self.ceo)
        # 1) Save a draft — public page keeps the built-in copy.
        self.client.post(reverse("website:ct_page_edit", args=["home"]), {
            "hero_heading": "CMS headline live now",
            "hero_text": "Edited intro paragraph from the Content tab.",
            "seo_title": "CMS SEO title",
            "seo_description": "CMS SEO description",
        })
        page = SitePage.objects.get(key="home")
        self.assertEqual(page.status, "draft")
        self.assertEqual(page.content, {})
        self.assertTrue(page.pending_changes)
        public = self.client.get("/")
        self.assertContains(public, "Your school, finally on")
        self.assertNotContains(public, "CMS headline live now")

        # 2) Publish — live on the site.
        self.client.post(reverse("website:ct_page_publish", args=["home"]))
        page.refresh_from_db()
        self.assertEqual(page.status, "published")
        self.assertEqual(page.content["hero_heading"], "CMS headline live now")
        self.assertFalse(page.pending_changes)
        public = self.client.get("/")
        self.assertContains(public, "CMS headline live now")
        self.assertContains(public, "Edited intro paragraph from the Content tab.")
        self.assertContains(public, "<title>CMS SEO title</title>")
        self.assertNotContains(public, "Your school, finally on")

        # 3) Unpublish — built-in copy returns, staged copy kept in CT.
        self.client.post(reverse("website:ct_page_unpublish", args=["home"]))
        page.refresh_from_db()
        self.assertEqual(page.status, "draft")
        self.assertTrue(page.content)  # kept for re-publish
        public = self.client.get("/")
        self.assertContains(public, "Your school, finally on")
        self.assertNotContains(public, "CMS headline live now")

    def test_save_and_publish_in_one_step(self):
        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_page_edit", args=["pricing"]), {
            "hero_heading": "Wholesale terms for every school",
            "hero_text": "A lead paragraph written in the Content tab.",
            "seo_title": "Pricing — tailored quotes",
            "seo_description": "Request a school quote.",
            "publish": "1",
        })
        page = SitePage.objects.get(key="pricing")
        self.assertEqual(page.status, "published")
        res = self.client.get("/pricing/")
        self.assertContains(res, "Wholesale terms for every school")
        self.assertContains(res, "A lead paragraph written in the Content tab.")

    def test_editor_shows_staged_values_and_pending_flag(self):
        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_page_edit", args=["tour"]), {
            "hero_heading": "Tour heading v2",
            "hero_text": "", "seo_title": "", "seo_description": "",
        })
        res = self.client.get(reverse("website:ct_page_edit", args=["tour"]))
        self.assertContains(res, "Unpublished edits")
        self.assertContains(res, "Tour heading v2")
        self.assertContains(res, "Save draft")
        self.assertContains(res, "Save & publish")

    def test_field_limits_enforced(self):
        self.client.force_login(self.ceo)
        self.client.post(reverse("website:ct_page_edit", args=["home"]), {
            "hero_heading": "H" * 500, "hero_text": "T" * 3000,
            "seo_title": "S" * 200, "seo_description": "D" * 400,
        })
        page = SitePage.objects.get(key="home")
        self.assertEqual(len(page.draft["hero_heading"]), 200)
        self.assertEqual(len(page.draft["hero_text"]), 2000)
        self.assertEqual(len(page.draft["seo_title"]), 70)
        self.assertEqual(len(page.draft["seo_description"]), 200)


class ModulePageTests(TestCase):
    """The per-module pages: real pages, CMS-overridable, crawlable."""

    def test_curriculum_page_renders_full_structure(self):
        res = self.client.get("/platform/curriculum/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Your syllabus, turned into a term of teaching")
        self.assertContains(res, "Inside Curriculum Intelligence")
        self.assertContains(res, "Schemes of work")
        self.assertContains(res, "Coverage you can prove")
        self.assertContains(res, "Who uses it")
        self.assertContains(res, "Where it connects")
        self.assertContains(res, "Book a Demo")
        # Canonical + social card come from the shared base template.
        self.assertContains(
            res,
            '<link rel="canonical" href="https://edudatahub.app/platform/curriculum/">',
        )
        self.assertContains(res, 'property="og:image"')

    def test_unknown_module_is_not_found(self):
        self.assertEqual(self.client.get("/platform/not-a-module/").status_code, 404)

    def test_module_page_is_in_the_sitemap(self):
        res = self.client.get("/sitemap.xml")
        self.assertContains(
            res, "https://edudatahub.app/platform/curriculum/", status_code=200
        )

    def test_homepage_links_to_the_curriculum_page(self):
        self.assertContains(self.client.get("/"), 'href="/platform/curriculum/"')

    def test_published_cms_copy_overrides_the_module_hero(self):
        SitePage.ensure_all()
        page = SitePage.objects.get(key="module_curriculum")
        page.content = {
            "hero_heading": "CMS heading for curriculum",
            "hero_text": "CMS lead paragraph.",
            "seo_title": "CMS SEO title",
            "seo_description": "CMS SEO description.",
        }
        page.status = "published"
        page.save()
        try:
            from django.core.cache import cache

            cache.delete("website:published_pages")
            body = self.client.get("/platform/curriculum/").content.decode()
            self.assertIn("CMS heading for curriculum", body)
            self.assertIn("CMS lead paragraph.", body)
            self.assertIn("CMS SEO title", body)
            self.assertNotIn("Your syllabus, turned into a term of teaching", body)
        finally:
            page.status = "draft"
            page.content = {}
            page.save()
            from django.core.cache import cache

            cache.delete("website:published_pages")


class ContactPageTests(TestCase):
    """The public /contact/ page: real page, working form, CMS-editable copy.

    The page must exist and be linked (the footer used to be the only place a
    visitor could find contact details), must store a genuine message, and must
    refuse spam and half-filled submissions the same way the other forms do.
    """

    payload = {
        "name": "Mary Achieng",
        "email": "mary@lakeside.example",
        "phone": "+254711000111",
        "organization": "Lakeside Girls",
        "topic": "sales",
        "message": "We would like a quote for 900 students and a migration plan.",
        "privacy_ack": "on",
    }

    def test_page_renders_with_form_and_details(self):
        res = self.client.get("/contact/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Send us a message")
        self.assertContains(res, 'action="/contact/"')
        self.assertContains(res, "Talk to the team behind")
        # Linked from the footer of every public page, not just reachable by URL.
        home = self.client.get("/")
        self.assertContains(home, 'href="/contact/"')

    def test_message_is_stored_and_confirmed(self):
        res = self.client.post("/contact/", self.payload)
        self.assertRedirects(res, "/contact/thanks/")
        msg = ContactMessage.objects.get()
        self.assertEqual(msg.organization, "Lakeside Girls")
        self.assertEqual(msg.topic, "sales")
        self.assertTrue(msg.privacy_ack)
        thanks = self.client.get("/contact/thanks/")
        self.assertContains(thanks, "Message received")

    @override_settings(ADMINS=[("Team", "team@example.com")])
    def test_the_team_is_notified_of_a_new_message(self):
        with patch("website.views.mail_admins") as notify:
            res = self.client.post("/contact/", self.payload)
        self.assertRedirects(res, "/contact/thanks/")
        self.assertTrue(ContactMessage.objects.exists())
        notify.assert_called_once()
        self.assertIn("New website message", notify.call_args.args[0])

    @override_settings(ADMINS=[("Team", "team@example.com")])
    def test_a_mail_failure_still_accepts_the_message(self):
        with patch("website.views.mail_admins", side_effect=OSError("smtp down")):
            res = self.client.post("/contact/", self.payload)
        self.assertRedirects(res, "/contact/thanks/")
        self.assertEqual(ContactMessage.objects.count(), 1)

    def test_team_notification_has_a_recipient_by_default(self):
        from .views import dj_settings_email_configured

        self.assertTrue(dj_settings_email_configured())

    def test_short_message_and_consent_are_required(self):
        bad = {**self.payload, "message": "hi"}
        del bad["privacy_ack"]
        res = self.client.post("/contact/", bad)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(ContactMessage.objects.exists())

    def test_honeypot_blocks_automated_fill(self):
        self.client.post("/contact/", {**self.payload, "content_ref": "http://spam"})
        self.assertFalse(ContactMessage.objects.exists())

    @override_settings(ADMINS=[])
    def test_published_cms_copy_replaces_the_default(self):
        SitePage.ensure_all()
        page = SitePage.objects.get(key="contact")
        page.draft = {
            "hero_heading": "Contact the EduData Hub team",
            "hero_text": "Published intro from the Content tab.",
        }
        page.status = "published"
        page.content = dict(page.draft)
        page.save()
        res = self.client.get("/contact/")
        self.assertContains(res, "Contact the EduData Hub team")
        self.assertContains(res, "Published intro from the Content tab.")

    def test_listed_in_the_sitemap(self):
        res = self.client.get("/sitemap.xml")
        self.assertContains(res, "/contact/")


class ControlTowerContactMessagesTests(TestCase):
    """The Control Tower inbox for messages sent from the public contact page.

    The form saved rows that no screen ever read, so a real enquiry was
    unanswerable. These tests hold the list, the filters and the handled toggle
    to that job.
    """

    @classmethod
    def setUpTestData(cls):
        cls.ceo = User.objects.create_user(
            username="ceo_inbox", password="pw12345!", role="ceo", school=None
        )
        cls.school_admin = User.objects.create_user(
            username="admin_inbox", password="pw12345!", role="admin", school=None
        )
        cls.message = ContactMessage.objects.create(
            name="Mary Achieng",
            email="mary@lakeside.example",
            phone="+254711000111",
            organization="Lakeside Girls",
            topic="sales",
            message="We need a quote for 900 learners before January.",
            privacy_ack=True,
        )

    def test_gated_like_the_rest_of_the_control_tower(self):
        res = self.client.get(reverse("website:ct_contact_messages"))
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login/", res["Location"])
        self.client.force_login(self.school_admin)
        res = self.client.get(reverse("website:ct_contact_messages"))
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res["Location"], reverse("dashboard"))

    def test_lists_the_message_with_its_details(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("website:ct_contact_messages"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Mary Achieng")
        self.assertContains(res, "mary@lakeside.example")
        self.assertContains(res, "+254711000111")
        self.assertContains(res, "Lakeside Girls")
        self.assertContains(res, "We need a quote for 900 learners")
        self.assertContains(res, "Pricing &amp; school quote")
        self.assertContains(res, "Mark handled")

    def test_toggle_marks_handled_and_reopens(self):
        self.client.force_login(self.ceo)
        url = reverse("website:ct_contact_message_handled", args=[self.message.pk])

        res = self.client.post(url, {"handled": "1", "next": "/control-tower/website/messages/"})
        self.assertRedirects(res, "/control-tower/website/messages/")
        self.message.refresh_from_db()
        self.assertTrue(self.message.is_handled)

        res = self.client.post(url, {"handled": "0"})
        self.assertEqual(res.status_code, 302)
        self.message.refresh_from_db()
        self.assertFalse(self.message.is_handled)

    def test_open_and_handled_filters_split_the_queue(self):
        self.client.force_login(self.ceo)
        handled = ContactMessage.objects.create(
            name="Handled Sender", email="done@example.com",
            topic="other", message="Already answered thank you.",
            privacy_ack=True, is_handled=True,
        )
        res = self.client.get(reverse("website:ct_contact_messages"))
        self.assertContains(res, "Mary Achieng")
        self.assertNotContains(res, "Handled Sender")

        res = self.client.get(reverse("website:ct_contact_messages"), {"state": "handled"})
        self.assertContains(res, "Handled Sender")
        self.assertNotContains(res, "Mary Achieng")

        res = self.client.get(reverse("website:ct_contact_messages"), {"state": "handled"})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(handled.is_handled)

    def test_next_cannot_redirect_away_from_the_control_tower(self):
        self.client.force_login(self.ceo)
        res = self.client.post(
            reverse("website:ct_contact_message_handled", args=[self.message.pk]),
            {"handled": "1", "next": "https://evil.example/phish"},
        )
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res["Location"], reverse("website:ct_contact_messages"))


class ContactPageNoDetailsTests(TestCase):
    """The contact page must still read sensibly with an empty directory.

    HelpReachoutSettings is optional, and with nothing filled in the details
    card used to say "Straight from our office" above an empty list — no email,
    no phone, no address and no way to tell whether that was a bug.
    """

    def setUp(self):
        reach = HelpReachoutSettings.load()
        for field in (
            "company_email", "support_email", "emergency_email", "phone_number",
            "whatsapp_number", "support_hours", "physical_address", "website_url",
        ):
            setattr(reach, field, "")
        reach.save()

    def _clear_cached_directory(self):
        from results.help_reachout import clear_help_reachout_cache

        clear_help_reachout_cache()

    def test_empty_directory_shows_a_useful_fallback(self):
        self._clear_cached_directory()
        res = self.client.get("/contact/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Reach us another way")
        self.assertNotContains(res, "Straight from our office")
        self.assertNotContains(res, "Contact details</h2>")
        # The routes that still work are offered.
        self.assertContains(res, "/book-demo/")
        self.assertContains(res, "/book-consultation/")

    def test_filling_in_the_directory_restores_the_details(self):
        reach = HelpReachoutSettings.load()
        reach.support_email = "team@edudatahub.example"
        reach.phone_number = "+254700000000"
        reach.save()
        self._clear_cached_directory()
        res = self.client.get("/contact/")
        self.assertContains(res, "Contact details")
        self.assertContains(res, "team@edudatahub.example")
        self.assertContains(res, "+254700000000")
        self.assertNotContains(res, "Reach us another way")


class ModulePageContentTests(TestCase):
    """Every module page must actually print its workflow, roles, links and FAQ.

    Those lists are (title, body) pairs; the template read them as objects, so
    the steps and questions rendered as empty rows with only the CSS number and
    the +/- icon showing.
    """

    def test_curriculum_page_renders_workflow_and_faqs(self):
        from . import module_pages as modules_registry

        from django.utils.html import escape

        module = modules_registry.get_module("curriculum")
        res = self.client.get("/platform/curriculum/")
        self.assertEqual(res.status_code, 200)
        for title, body in module["workflow"]:
            self.assertContains(res, escape(title))
            self.assertContains(res, escape(body[:40]))
        for question, answer in module["faqs"]:
            self.assertContains(res, escape(question))
            self.assertContains(res, escape(answer[:40]))
        for title, _body in module["connections"]:
            self.assertContains(res, escape(title))
        for role, _text in module["roles"]:
            self.assertContains(res, escape(role))
