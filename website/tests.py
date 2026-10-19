"""Tests for the public marketing website + Control Tower website tools.

Covered risk areas:

* the anonymous site (homepage/tour/legal pages, robots/sitemap) must work
  with zero CMS content published;
* the public write paths (demo booking, testimonial) — validation, honeypot,
  rate limiting, duplicate suppression, and the "never auto-publish" rule;
* Control Tower access control — only platform operators see demo leads,
  internal notes and unpublished content;
* the CMS workflows — draft → publish → archive, revision restore, FAQ
  management, testimonial moderation, media upload validation;
* the existing login flow still works after the public site took over "/",
  (login page renders, role-based redirects unchanged).
"""
import io
import shutil
import tempfile
from datetime import timedelta

from PIL import Image

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import School

from .models import (
    ContentRevision,
    DemoActivity,
    DemoRequest,
    FAQ,
    MediaAsset,
    SiteSection,
    Testimonial,
)

User = get_user_model()

# Media uploads must never land in the repo's real media/ directory.
_TMP_MEDIA = None


def setUpModule():
    global _TMP_MEDIA
    _TMP_MEDIA = tempfile.mkdtemp(prefix="website-test-media-")
    from django.test import override_settings
    global _MEDIA_OVERRIDE
    _MEDIA_OVERRIDE = override_settings(MEDIA_ROOT=_TMP_MEDIA)
    _MEDIA_OVERRIDE.enable()


def tearDownModule():
    _MEDIA_OVERRIDE.disable()
    shutil.rmtree(_TMP_MEDIA, ignore_errors=True)


def png_bytes(width=4, height=3):
    """A real PNG (Pillow writes it, Pillow reads it back on upload)."""
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (12, 60, 140)).save(buf, format="PNG")
    return buf.getvalue()


def demo_payload(**overrides):
    data = {
        "full_name": "Jane Wanjiru",
        "work_email": "jane@sunrise.ac.ke",
        "phone": "+254712345678",
        "school_name": "Sunrise Academy",
        "professional_role": "Principal",
        "student_population": "300_600",
        "demo_format": "online",
        "interests": ["results", "fees"],
        "contact_to_arrange": "on",
        "message": "Please show results and fees.",
        "marketing_consent": "on",
        "privacy_ack": "on",
    }
    data.update(overrides)
    return data


def make_operator(username="ct-operator", **kwargs):
    return User.objects.create_superuser(username=username, password="ct-pass-123")


class PublicSiteTests(TestCase):
    """Anonymous pages — must render with a completely empty CMS."""

    def test_homepage_renders_without_any_cms_content(self):
        resp = self.client.get(reverse("website:home"))
        self.assertEqual(resp.status_code, 200)
        # Built-in fallback hero copy (no SiteSection rows exist yet).
        self.assertContains(resp, "Run your whole school from one clear dashboard.")

    def test_tour_privacy_terms_render(self):
        for name in ("website:tour", "website:privacy", "website:terms"):
            with self.subTest(page=name):
                resp = self.client.get(reverse(name))
                self.assertEqual(resp.status_code, 200)

    def test_demo_and_testimonial_forms_render(self):
        for name in ("website:book_demo", "website:submit_testimonial"):
            with self.subTest(page=name):
                resp = self.client.get(reverse(name))
                self.assertEqual(resp.status_code, 200)

    def test_robots_txt_blocks_private_areas(self):
        resp = self.client.get(reverse("website:robots_txt"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Disallow: /control-tower/", resp.content.decode())
        self.assertIn("Disallow: /login/", resp.content.decode())
        self.assertIn("Sitemap:", resp.content.decode())

    def test_sitemap_xml_lists_public_pages(self):
        resp = self.client.get(reverse("website:sitemap_xml"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("<urlset", body)
        self.assertIn("/tour/", body)
        self.assertIn("/book-demo/", body)

    def test_published_section_content_reaches_homepage(self):
        SiteSection.objects.create(
            key="home-hero",
            title="One hub for the whole school year",
            body="Published hero body copy.",
            status="published",
            published_at=timezone.now(),
        )
        FAQ.objects.create(question="Is training included?", answer="Yes, always.",
                           is_published=True)
        Testimonial.objects.create(
            quote="Report cards went from days to minutes.",
            author_name="Amina Hussein", author_role="Principal",
            school_name="Bright Academy", consent_given=True,
            status="approved", published_at=timezone.now(),
        )
        resp = self.client.get(reverse("website:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "One hub for the whole school year")
        self.assertContains(resp, "Is training included?")
        self.assertContains(resp, "Report cards went from days to minutes.")

    def test_unpublished_content_never_reaches_homepage(self):
        SiteSection.objects.create(key="home-hero", title="SECRET DRAFT",
                                   status="draft")
        FAQ.objects.create(question="SECRET FAQ", answer="x", is_published=False)
        Testimonial.objects.create(quote="SECRET QUOTE", author_name="Someone",
                                   consent_given=True, status="pending")
        resp = self.client.get(reverse("website:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "SECRET DRAFT")
        self.assertNotContains(resp, "SECRET FAQ")
        self.assertNotContains(resp, "SECRET QUOTE")


class DemoBookingTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_valid_submission_creates_request_and_redirects(self):
        resp = self.client.post(reverse("website:book_demo"), demo_payload())
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("website:demo_thanks"))
        obj = DemoRequest.objects.get()
        self.assertEqual(obj.status, "new")
        self.assertEqual(obj.interest_list(), ["results", "fees"])
        self.assertTrue(obj.get_absolute_url())

    def test_required_field_missing_shows_errors(self):
        data = demo_payload(work_email="")
        resp = self.client.post(reverse("website:book_demo"), data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("work_email", resp.context["form"].errors)
        self.assertEqual(DemoRequest.objects.count(), 0)

    def test_privacy_acknowledgement_is_enforced_server_side(self):
        data = demo_payload()
        data.pop("privacy_ack")
        resp = self.client.post(reverse("website:book_demo"), data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("privacy_ack", resp.context["form"].errors)
        self.assertEqual(DemoRequest.objects.count(), 0)

    def test_needs_preferred_time_or_contact_request(self):
        data = demo_payload()
        data.pop("contact_to_arrange")
        resp = self.client.post(reverse("website:book_demo"), data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("preferred_at", resp.context["form"].errors)
        self.assertEqual(DemoRequest.objects.count(), 0)

    def test_markup_in_free_text_is_rejected(self):
        data = demo_payload(full_name="Jane Wanjiru",
                            message="<script>alert(1)</script>")
        resp = self.client.post(reverse("website:book_demo"), data)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(DemoRequest.objects.count(), 0)

    def test_honeypot_drops_the_submission(self):
        data = demo_payload(website_url="http://spam.example")
        resp = self.client.post(reverse("website:book_demo"), data)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(DemoRequest.objects.count(), 0)

    def test_too_fast_submission_is_dropped(self):
        # GET starts the timer; an immediate POST trips the time trap.
        self.client.get(reverse("website:book_demo"))
        resp = self.client.post(reverse("website:book_demo"), demo_payload())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(DemoRequest.objects.count(), 0)

    def test_duplicate_within_24h_is_suppressed(self):
        self.client.post(reverse("website:book_demo"), demo_payload())
        resp = self.client.post(reverse("website:book_demo"), demo_payload())
        self.assertEqual(DemoRequest.objects.count(), 1)
        messages = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("already received" in m for m in messages))

    def test_lead_source_is_captured(self):
        url = (reverse("website:book_demo")
               + "?utm_source=facebook&utm_medium=social&utm_campaign=open-day")
        resp = self.client.post(url, demo_payload(),
                                HTTP_REFERER="https://www.facebook.com/somepage")
        self.assertEqual(resp.status_code, 302)
        obj = DemoRequest.objects.get()
        self.assertEqual(obj.utm_source, "facebook")
        self.assertEqual(obj.utm_medium, "social")
        self.assertEqual(obj.utm_campaign, "open-day")
        self.assertIn("facebook.com", obj.referrer)
        self.assertEqual(obj.source_label(), "facebook / social / open-day")

    def test_source_falls_back_to_direct(self):
        self.client.post(reverse("website:book_demo"), demo_payload())
        obj = DemoRequest.objects.get()
        self.assertEqual(obj.source_label(), "Direct")
        self.assertEqual(obj.utm_source, "")


class TestimonialSubmissionTests(TestCase):
    def setUp(self):
        cache.clear()

    def _payload(self, **overrides):
        data = {
            "quote": "EduData Hub transformed our results workflow.",
            "author_name": "Peter Mwangi",
            "author_role": "Deputy Head",
            "school_name": "Hillside School",
            "email": "peter@hillside.ac.ke",
            "consent_given": "on",
        }
        data.update(overrides)
        return data

    def test_submission_lands_as_pending_never_published(self):
        resp = self.client.post(reverse("website:submit_testimonial"),
                                self._payload())
        self.assertEqual(resp.status_code, 302)
        obj = Testimonial.objects.get()
        self.assertEqual(obj.status, "pending")
        self.assertIsNone(obj.published_at)

    def test_consent_is_required(self):
        data = self._payload()
        data.pop("consent_given")
        resp = self.client.post(reverse("website:submit_testimonial"), data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("consent_given", resp.context["form"].errors)
        self.assertEqual(Testimonial.objects.count(), 0)


class RateLimitTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_demo_rate_limit_blocks_burst(self):
        for i in range(5):
            resp = self.client.post(
                reverse("website:book_demo"),
                demo_payload(work_email=f"loop{i}@school.ac.ke",
                             school_name=f"School {i}"),
            )
            self.assertEqual(resp.status_code, 302, f"POST {i} should pass")
        resp = self.client.post(
            reverse("website:book_demo"),
            demo_payload(work_email="loop5@school.ac.ke", school_name="School 5"),
        )
        self.assertEqual(resp.status_code, 200)   # blocked before redirect
        self.assertEqual(DemoRequest.objects.count(), 5)
        messages = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("Too many requests" in m for m in messages))

    def test_testimonial_rate_limit_blocks_burst(self):
        for i in range(3):
            self.client.post(reverse("website:submit_testimonial"),
                             {"quote": f"Great tool number {i}.",
                              "author_name": f"Author {i}",
                              "consent_given": "on"})
        self.client.post(reverse("website:submit_testimonial"),
                         {"quote": "Fourth one", "author_name": "Sneaky",
                          "consent_given": "on"})
        self.assertEqual(Testimonial.objects.count(), 3)


class ControlTowerAccessTests(TestCase):
    """Demo leads, notes and unpublished content are operator-only."""

    def setUp(self):
        self.demo = DemoRequest.objects.create(
            full_name="Jane Wanjiru", work_email="jane@sunrise.ac.ke",
            phone="+254712345678", school_name="Sunrise Academy",
            professional_role="Principal", student_population="300_600",
            demo_format="online",
        )

    def test_anonymous_is_sent_to_login(self):
        path = reverse("website:ct_demo_list")
        resp = self.client.get(path)
        self.assertRedirects(resp, f"/login/?next={path}")

    def test_ordinary_user_gets_403(self):
        teacher = User.objects.create_user(username="plain-teacher",
                                           password="x-pass-1234",
                                           role="teacher")
        self.client.force_login(teacher)
        for name, args in (("website:ct_demo_list", []),
                           ("website:ct_demo_detail", [self.demo.pk]),
                           ("website:ct_marketing", []),
                           ("website:ct_media", [])):
            with self.subTest(page=name):
                resp = self.client.get(reverse(name, args=args))
                self.assertEqual(resp.status_code, 403)

    def test_teacher_cannot_post_workflow_changes(self):
        teacher = User.objects.create_user(username="sneaky-teacher",
                                           password="x-pass-1234",
                                           role="teacher")
        self.client.force_login(teacher)
        resp = self.client.post(
            reverse("website:ct_demo_update", args=[self.demo.pk]),
            {"status": "closed"},
        )
        self.assertEqual(resp.status_code, 403)
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.status, "new")

    def test_ceo_role_is_allowed_without_superuser(self):
        ceo = User.objects.create_user(username="platform-ceo",
                                       password="x-pass-1234", role="ceo")
        self.client.force_login(ceo)
        resp = self.client.get(reverse("website:ct_demo_list"))
        self.assertEqual(resp.status_code, 200)


class ControlTowerPageTests(TestCase):
    """Every Control Tower template must render for an operator."""

    def setUp(self):
        self.operator = make_operator()
        self.client.force_login(self.operator)
        self.section = SiteSection.objects.create(
            key="home-hero", title="Hero", body="Body", status="draft")
        self.rev = ContentRevision.objects.create(
            section=self.section, action="create",
            snapshot={"title": "Old hero", "body": "Old body"},
            actor=self.operator)
        self.faq = FAQ.objects.create(question="Q1?", answer="A1",
                                      is_published=True)
        self.demo = DemoRequest.objects.create(
            full_name="Jane Wanjiru", work_email="jane@sunrise.ac.ke",
            phone="+254712345678", school_name="Sunrise Academy",
            professional_role="Principal", student_population="300_600",
            demo_format="online",
        )
        self.testimonial = Testimonial.objects.create(
            quote="A truly useful platform for our school.",
            author_name="Grace Otieno", author_role="Head Teacher",
            school_name="Acacia School", consent_given=True, status="pending")

    def test_demo_list_renders_with_metrics(self):
        resp = self.client.get(reverse("website:ct_demo_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Jane Wanjiru")
        self.assertEqual(resp.context["metrics"]["total"], 1)
        self.assertEqual(resp.context["nav_section"], "demos")

    def test_demo_detail_renders(self):
        resp = self.client.get(reverse("website:ct_demo_detail",
                                       args=[self.demo.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "jane@sunrise.ac.ke")

    def test_website_management_hub_renders(self):
        resp = self.client.get(reverse("website:ct_home"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["nav_section"], "overview")
        self.assertContains(resp, "Website Management")
        self.assertContains(resp, "Jane Wanjiru")   # latest leads on the hub
        # Backwards-compatible alias keeps older links working.
        self.assertEqual(
            self.client.get(reverse("website:ct_marketing")).status_code, 200)

    def test_main_ct_sidebar_links_to_website_management(self):
        resp = self.client.get(reverse("ceo_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse("website:ct_home"))

    def test_section_list_and_editor_render(self):
        resp = self.client.get(reverse("website:ct_section_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "home-hero")

        resp = self.client.get(reverse("website:ct_section_new"))
        self.assertEqual(resp.status_code, 200)

        resp = self.client.get(reverse("website:ct_section_edit",
                                       args=[self.section.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Old body")   # revision history visible

    def test_faq_manager_renders_for_new_and_existing(self):
        for name, args in (("website:ct_faq_new", []),
                           ("website:ct_faq_edit", [self.faq.pk])):
            with self.subTest(page=name):
                resp = self.client.get(reverse(name, args=args))
                self.assertEqual(resp.status_code, 200)
        resp = self.client.get(reverse("website:ct_faq"))
        self.assertContains(resp, "Q1?")

    def test_testimonial_queue_renders_with_tabs(self):
        resp = self.client.get(reverse("website:ct_testimonials"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "A truly useful platform")
        resp = self.client.get(reverse("website:ct_testimonials")
                               + "?status=approved")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["active_status"], "approved")

    def test_media_library_renders(self):
        resp = self.client.get(reverse("website:ct_media"))
        self.assertEqual(resp.status_code, 200)


class ContentWorkflowTests(TestCase):
    def setUp(self):
        self.operator = make_operator()
        self.client.force_login(self.operator)

    def test_publish_section_sets_status_and_timestamp(self):
        resp = self.client.post(reverse("website:ct_section_new"), {
            "key": "home-hero", "title": "Fresh hero", "body": "New body",
            "seo_title": "EduData Hub — schools", "seo_description": "All in one",
            "status": "draft", "sort_order": "0", "action": "publish",
        })
        self.assertEqual(resp.status_code, 302)
        obj = SiteSection.objects.get(key="home-hero")
        self.assertEqual(obj.status, "published")
        self.assertIsNotNone(obj.published_at)
        self.assertEqual(obj.updated_by, self.operator)
        # ...and the copy is now visible on the live homepage.
        self.client.logout()
        home = self.client.get(reverse("website:home"))
        self.assertContains(home, "Fresh hero")

    def test_archiving_removes_content_from_homepage(self):
        obj = SiteSection.objects.create(key="home-hero", title="Live hero",
                                         status="published",
                                         published_at=timezone.now())
        self.assertContains(self.client.get(reverse("website:home")), "Live hero")
        self.client.post(reverse("website:ct_section_edit", args=[obj.pk]),
                         {"key": obj.key, "title": obj.title, "status": "published",
                          "sort_order": "0", "action": "archive"})
        obj.refresh_from_db()
        self.assertEqual(obj.status, "archived")
        resp = self.client.get(reverse("website:home"))
        self.assertNotContains(resp, "Live hero")

    def test_revision_restore_brings_back_old_copy(self):
        obj = SiteSection.objects.create(
            key="home-hero", title="New title", body="New body",
            status="published", published_at=timezone.now())
        ContentRevision.objects.create(
            section=obj, action="update",
            snapshot={"title": "Old title", "body": "Old body"},
            actor=self.operator)
        rev = obj.revisions.first()
        self.client.post(
            reverse("website:ct_section_restore", args=[obj.pk, rev.pk]))
        obj.refresh_from_db()
        self.assertEqual(obj.title, "Old title")
        self.assertEqual(obj.body, "Old body")
        self.assertTrue(obj.revisions.filter(action="restore").exists())

    def test_faq_create_update_delete(self):
        resp = self.client.post(reverse("website:ct_faq_new"), {
            "question": "Do you support CBC?", "answer": "Yes, fully.",
            "sort_order": "1", "is_published": "on", "action": "save",
        })
        self.assertEqual(resp.status_code, 302)
        faq = FAQ.objects.get()
        self.assertTrue(faq.is_published)

        self.client.post(reverse("website:ct_faq_edit", args=[faq.pk]), {
            "question": "Do you support 8-4-4?", "answer": "Yes.",
            "sort_order": "1", "action": "save",
        })
        faq.refresh_from_db()
        self.assertEqual(faq.question, "Do you support 8-4-4?")
        self.assertFalse(faq.is_published)   # checkbox absent = unpublished

        self.client.post(reverse("website:ct_faq_edit", args=[faq.pk]),
                         {"action": "delete"})
        self.assertEqual(FAQ.objects.count(), 0)

    def test_testimonial_approval_publishes_and_records_reviewer(self):
        t = Testimonial.objects.create(
            quote="Our parents love the new reports.",
            author_name="Mary Achieng", consent_given=True, status="pending")
        resp = self.client.post(
            reverse("website:ct_testimonial_decide", args=[t.pk]),
            {"status": "approved", "review_note": "Verified with school.",
             "next": reverse("website:ct_testimonials")},
        )
        self.assertEqual(resp.status_code, 302)
        t.refresh_from_db()
        self.assertEqual(t.status, "approved")
        self.assertIsNotNone(t.published_at)
        self.assertEqual(t.reviewed_by, self.operator)

    def test_testimonial_rejection_keeps_it_off_site(self):
        t = Testimonial.objects.create(quote="Unverified claim.",
                                       author_name="Anon", consent_given=True,
                                       status="pending")
        self.client.post(
            reverse("website:ct_testimonial_decide", args=[t.pk]),
            {"status": "rejected", "review_note": "Could not verify author.",
             "next": reverse("website:ct_testimonials")},
        )
        t.refresh_from_db()
        self.assertEqual(t.status, "rejected")
        self.assertIsNone(t.published_at)
        home = self.client.get(reverse("website:home"))
        self.assertNotContains(home, "Unverified claim.")

    def test_markup_rejected_in_section_body(self):
        resp = self.client.post(reverse("website:ct_section_new"), {
            "key": "announcement", "title": "News", "body": "<script>x</script>",
            "status": "draft", "sort_order": "0", "action": "save",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn("body", resp.context["form"].errors)
        self.assertEqual(SiteSection.objects.count(), 0)


class MediaLibraryTests(TestCase):
    def setUp(self):
        self.operator = make_operator()
        self.client.force_login(self.operator)

    def test_valid_png_upload_records_dimensions(self):
        upload = SimpleUploadedFile("screenshot.png", png_bytes(4, 3),
                                    content_type="image/png")
        resp = self.client.post(reverse("website:ct_media"), {
            "title": "Dashboard screenshot", "kind": "screenshot",
            "alt_text": "Results dashboard with term averages",
            "caption": "", "is_public": "on", "file": upload,
        }, follow=False)
        self.assertEqual(resp.status_code, 302)
        asset = MediaAsset.objects.get()
        self.assertEqual((asset.width, asset.height), (4, 3))
        self.assertTrue(asset.file.name.startswith("website/"))
        self.assertEqual(asset.uploaded_by, self.operator)

    def test_disallowed_extension_is_rejected(self):
        upload = SimpleUploadedFile("evil.svg",
                                    b"<svg onload=alert(1)></svg>",
                                    content_type="image/svg+xml")
        resp = self.client.post(reverse("website:ct_media"), {
            "title": "Evil", "kind": "image", "alt_text": "x",
            "caption": "", "file": upload,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(MediaAsset.objects.count(), 0)

    def test_fake_image_content_is_rejected(self):
        upload = SimpleUploadedFile("fake.png", b"not an image at all")
        resp = self.client.post(reverse("website:ct_media"), {
            "title": "Fake", "kind": "image", "alt_text": "x",
            "caption": "", "file": upload,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(MediaAsset.objects.count(), 0)

    def test_alt_text_is_mandatory(self):
        upload = SimpleUploadedFile("shot.png", png_bytes(),
                                    content_type="image/png")
        resp = self.client.post(reverse("website:ct_media"), {
            "title": "No alt", "kind": "screenshot", "alt_text": "",
            "caption": "", "file": upload,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn("alt_text", resp.context["form"].errors)

    def test_delete_removes_asset(self):
        upload = SimpleUploadedFile("shot.png", png_bytes(),
                                    content_type="image/png")
        self.client.post(reverse("website:ct_media"), {
            "title": "Temp", "kind": "image", "alt_text": "x",
            "caption": "", "file": upload,
        })
        asset = MediaAsset.objects.get()
        self.client.post(reverse("website:ct_media_delete", args=[asset.pk]))
        self.assertEqual(MediaAsset.objects.count(), 0)


class DemoWorkflowTests(TestCase):
    def setUp(self):
        self.operator = make_operator()
        self.client.force_login(self.operator)
        self.demo = DemoRequest.objects.create(
            full_name="Jane Wanjiru", work_email="jane@sunrise.ac.ke",
            phone="+254712345678", school_name="Sunrise Academy",
            professional_role="Principal", student_population="300_600",
            demo_format="online",
        )

    def test_status_change_is_audited(self):
        resp = self.client.post(
            reverse("website:ct_demo_update", args=[self.demo.pk]),
            {"status": "scheduled", "scheduled_at": "2026-12-01T10:00"},
        )
        self.assertEqual(resp.status_code, 302)
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.status, "scheduled")
        self.assertIsNotNone(self.demo.scheduled_at)
        self.assertTrue(
            self.demo.activities.filter(kind__in=("status", "schedule")).exists())

    def test_scheduled_status_requires_a_time(self):
        resp = self.client.post(
            reverse("website:ct_demo_update", args=[self.demo.pk]),
            {"status": "scheduled"},
        )
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.status, "new")   # form invalid → unchanged

    def test_note_is_recorded_with_actor(self):
        self.client.post(reverse("website:ct_demo_note", args=[self.demo.pk]),
                         {"kind": "call", "body": "Spoke to the principal."})
        note = DemoActivity.objects.get(kind="call")
        self.assertEqual(note.actor, self.operator)
        self.assertIn("principal", note.body)

    def test_conversion_links_existing_school(self):
        school = School.objects.create(name="Sunrise Academy")
        resp = self.client.post(
            reverse("website:ct_demo_convert", args=[self.demo.pk]),
            {"school": school.pk},
        )
        self.assertEqual(resp.status_code, 302)
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.converted_school, school)
        self.assertEqual(self.demo.status, "closed")
        self.assertIsNotNone(self.demo.converted_at)


class WebsiteReportsTests(TestCase):
    """Reports & funnels for the demo pipeline."""

    def setUp(self):
        self.operator = make_operator()
        self.client.force_login(self.operator)
        self.school = School.objects.create(name="Sunrise Academy")
        self.converted = DemoRequest.objects.create(
            full_name="Jane Wanjiru", work_email="jane@sunrise.ac.ke",
            phone="+254712345678", school_name="Sunrise Academy",
            professional_role="Principal", student_population="300_600",
            demo_format="online", interests="results,fees", status="closed",
            converted_school=self.school, converted_at=timezone.now(),
            utm_source="google", utm_medium="cpc", utm_campaign="term-opener",
            referrer="https://www.google.com/",
        )
        self.scheduled = DemoRequest.objects.create(
            full_name="Peter Otieno", work_email="peter@hillside.ac.ke",
            phone="+254712345600", school_name="Hillside School",
            professional_role="Deputy Head", student_population="100_300",
            demo_format="phone", interests="curriculum", status="scheduled",
            scheduled_at=timezone.now() + timedelta(days=2),
        )
        self.fresh = DemoRequest.objects.create(
            full_name="Mary Achieng", work_email="mary@acacia.ac.ke",
            phone="+254712345111", school_name="Acacia School",
            professional_role="Bursar", student_population="over_1000",
            demo_format="in_person", interests="fees,attendance", status="new",
        )

    def test_reports_metrics_funnel_and_breakdowns(self):
        resp = self.client.get(reverse("website:ct_reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["nav_section"], "reports")
        self.assertContains(resp, "Website Reports")

        m = resp.context["metrics"]
        self.assertEqual(m["total"], 3)
        self.assertEqual(m["converted"], 1)
        self.assertAlmostEqual(m["conversion_rate"], 33.3, places=1)
        self.assertEqual(m["scheduled"], 1)

        funnel = dict(resp.context["funnel"])
        self.assertEqual(funnel["New"], 1)
        self.assertEqual(funnel["Scheduled"], 1)
        self.assertEqual(funnel["→ Converted to a school"], 1)

        # top_interests carries display labels (what the chart shows).
        interests = dict(resp.context["top_interests"])
        self.assertEqual(interests["Fees & accounting"], 2)
        self.assertEqual(interests["Academic results & report cards"], 1)
        self.assertEqual(
            [label for label, _ in resp.context["top_interests"][:1]],
            ["Fees & accounting"],   # most in demand comes first
        )

        sources = dict(resp.context["top_sources"])
        self.assertEqual(sources["google / cpc / term-opener"], 1)
        self.assertIn("Direct", sources)   # leads without UTM tags

        self.assertEqual(
            {r["label"] for r in resp.context["by_format"]},
            {"Online meeting", "Phone call", "In person"},
        )

    def test_reports_date_filter_narrows_results(self):
        old = DemoRequest.objects.create(
            full_name="Old Lead", work_email="old@past.ac.ke",
            phone="+254700000001", school_name="Past School",
            professional_role="Principal", student_population="under_100",
            demo_format="online", status="new",
        )
        DemoRequest.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=400))

        resp = self.client.get(reverse("website:ct_reports"),
                               {"from": "2000-01-01"})
        self.assertEqual(resp.context["metrics"]["total"], 4)

        recent_from = (timezone.now() - timedelta(days=30)).strftime("%Y-%m-%d")
        resp = self.client.get(reverse("website:ct_reports"),
                               {"from": recent_from})
        self.assertEqual(resp.context["metrics"]["total"], 3)

    def test_csv_export_lists_every_lead_with_source(self):
        resp = self.client.get(reverse("website:ct_reports_export"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv")
        self.assertIn("demo-requests.csv", resp["Content-Disposition"])
        body = resp.content.decode()
        self.assertIn("Work email", body)
        self.assertIn("jane@sunrise.ac.ke", body)
        self.assertIn("google / cpc / term-opener", body)
        self.assertIn("peter@hillside.ac.ke", body)
        self.assertIn("mary@acacia.ac.ke", body)
        self.assertEqual(len(body.strip().splitlines()), 4)  # header + 3 leads

    def test_reports_respect_date_filter_in_export(self):
        resp = self.client.get(reverse("website:ct_reports_export"),
                               {"from": "2999-01-01"})
        body = resp.content.decode()
        self.assertEqual(len(body.strip().splitlines()), 1)  # header only

    def test_reports_restricted_to_operators(self):
        self.client.logout()
        path = reverse("website:ct_reports")
        resp = self.client.get(path)
        self.assertRedirects(resp, f"/login/?next={path}")

        ceo = User.objects.create_user(username="report-ceo",
                                       password="x-pass-1234", role="ceo")
        self.client.force_login(ceo)
        self.assertEqual(self.client.get(path).status_code, 200)


class LoginFlowTests(TestCase):
    """The public homepage took over "/", so re-verify the login journey."""

    def test_login_page_renders(self):
        resp = self.client.get(reverse("login"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "LOGIN")

    def test_homepage_is_public_and_login_still_reachable(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse("login"))

    def test_superuser_login_redirects_to_control_tower(self):
        User.objects.create_superuser(username="root", password="root-pass-123")
        resp = self.client.post(reverse("login"),
                                {"username": "root", "password": "root-pass-123"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("ceo_dashboard"))

    def test_teacher_login_redirects_to_teacher_dashboard(self):
        User.objects.create_user(username="t1", password="teach-pass-123",
                                 role="teacher")
        resp = self.client.post(reverse("login"),
                                {"username": "t1", "password": "teach-pass-123"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("teacher_dashboard"))

    def test_wrong_password_stays_on_login_page(self):
        User.objects.create_superuser(username="root", password="root-pass-123")
        resp = self.client.post(reverse("login"),
                                {"username": "root", "password": "wrong"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Invalid username or password")
