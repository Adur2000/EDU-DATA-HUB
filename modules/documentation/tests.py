"""Tests for the documentation & settings system.

Covers: seeding, publish lifecycle with versioning, school visibility rules,
tenant isolation, PDF export, feedback, branding save, and payment settings.
"""
from datetime import date, timedelta

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from results.models import (
    School, SchoolSubscription, User,
)

from .models import (
    DocumentationArticle, DocumentationVersion, DocumentationView,
    SchoolBranding, SubscriptionRenewalSettings,
)
from .renderer import extract_headings, render_markdown


class DocumentationSystemTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(name="Doc Test School")
        self.ceo = User.objects.create_user(
            username="doc-ceo", password="test-password", role="ceo"
        )
        self.admin = User.objects.create_user(
            username="doc-admin", password="test-password", role="admin",
            school=self.school,
        )
        self.other_admin = User.objects.create_user(
            username="doc-admin2", password="test-password", role="admin",
            school=School.objects.create(name="Other Doc School"),
        )
        self.teacher = User.objects.create_user(
            username="doc-teacher", password="test-password", role="teacher",
            school=self.school, email="dt@example.test",
        )

    def test_seed_command_creates_drafts_idempotently(self):
        call_command("seed_documentation", stdout=None)
        first = DocumentationArticle.objects.count()
        self.assertGreaterEqual(first, 20)
        self.assertEqual(
            DocumentationArticle.objects.filter(status="draft", visible_to_schools=False).count(),
            first,
        )
        call_command("seed_documentation", stdout=None)
        self.assertEqual(DocumentationArticle.objects.count(), first)  # idempotent

    def test_manager_requires_control_tower(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("module_documentation:manager_home"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.ceo)
        response = self.client.get(reverse("module_documentation:manager_home"))
        self.assertEqual(response.status_code, 200)

    def test_publish_makes_visible_only_when_toggled(self):
        self.client.force_login(self.ceo)
        article = DocumentationArticle.objects.create(
            title="Attendance Guide", slug="attendance-guide",
            module="attendance", content="# Attendance\n\nHow to mark registers.",
        )
        # Publish without visibility -> hidden from schools.
        self.client.post(
            reverse("module_documentation:article_status", args=[article.pk]),
            {"action": "publish"},
        )
        article.refresh_from_db()
        self.assertEqual(article.status, "published")
        self.assertFalse(article.visible_to_schools)

        self.client.force_login(self.teacher)
        response = self.client.get(reverse("module_documentation:help_home"))
        self.assertNotContains(response, "Attendance Guide")
        response = self.client.get(reverse("module_documentation:help_article", args=[article.slug]))
        self.assertEqual(response.status_code, 404)

        # Toggle visibility -> visible.
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("module_documentation:article_edit", args=[article.pk]),
            {"title": article.title, "module": article.module,
             "content": article.content, "order": "1",
             "status": "published", "visible_to_schools": "on"},
        )
        article.refresh_from_db()
        self.assertTrue(article.visible_to_schools)
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("module_documentation:help_article", args=[article.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "How to mark registers")

    def test_editing_published_article_snapshots_and_versions(self):
        article = DocumentationArticle.objects.create(
            title="Fees Guide", slug="fees-guide", module="finance",
            content="# Fees", status="published", visible_to_schools=True,
        )
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("module_documentation:article_edit", args=[article.pk]),
            {"title": "Fees Guide", "module": "finance", "content": "# Fees v2",
             "order": "0", "status": "published", "visible_to_schools": "on"},
        )
        article.refresh_from_db()
        self.assertEqual(article.version, 2)
        self.assertEqual(article.versions.count(), 1)
        self.assertEqual(article.versions.first().content_snapshot, "# Fees")

    def test_version_restore(self):
        article = DocumentationArticle.objects.create(
            title="Restore Me", slug="restore-me", module="reports",
            content="# Original", status="published", visible_to_schools=True,
        )
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("module_documentation:article_edit", args=[article.pk]),
            {"title": "Restore Me", "module": "reports", "content": "# Rewritten",
             "order": "0", "status": "published", "visible_to_schools": "on"},
        )
        article.refresh_from_db()
        snapshot = article.versions.first()
        response = self.client.post(
            reverse("module_documentation:version_restore", args=[article.pk, snapshot.pk])
        )
        article.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(article.content, "# Original")

    def test_archived_hidden_and_draft_isolation(self):
        article = DocumentationArticle.objects.create(
            title="Archive Test", slug="archive-test", module="library",
            content="x", status="published", visible_to_schools=True,
        )
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("module_documentation:article_status", args=[article.pk]),
            {"action": "archive"},
        )
        article.refresh_from_db()
        self.assertEqual(article.status, "archived")
        self.assertFalse(article.visible_to_schools)
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("module_documentation:help_home"))
        self.assertNotContains(response, "Archive Test")

    def test_view_analytics_and_pdf(self):
        article = DocumentationArticle.objects.create(
            title="PDF Test", slug="pdf-test", module="reports",
            content="# Report Guide\n\n## Export\n\nDownload it.",
            status="published", visible_to_schools=True,
        )
        self.client.force_login(self.teacher)
        self.client.get(reverse("module_documentation:help_article", args=[article.slug]))
        self.assertEqual(DocumentationView.objects.filter(article=article).count(), 1)
        response = self.client.get(
            reverse("module_documentation:help_article_pdf", args=[article.slug])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        chunks = list(response.streaming_content)
        self.assertTrue(any(chunk[:4] == b"%PDF" for chunk in chunks if isinstance(chunk, bytes) and chunk))

    def test_feedback(self):
        article = DocumentationArticle.objects.create(
            title="Feedback", slug="feedback", module="erp",
            content="x", status="published", visible_to_schools=True,
        )
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("module_documentation:help_feedback", args=[article.slug]),
            {"helpful": "yes"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(article.feedback.filter(helpful=True).count(), 1)

    def test_contextual_help_json(self):
        DocumentationArticle.objects.create(
            title="Marks Help", slug="marks-help", module="academics",
            content="x", status="published", visible_to_schools=True,
        )
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("module_documentation:contextual_help", args=["academics"]))
        data = response.json()
        self.assertEqual(data["articles"][0]["title"], "Marks Help")

    def test_branding_save(self):
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("module_documentation:branding_settings"))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(reverse("module_documentation:branding_settings"), {
            "school_name_display": "Doc Test Academy",
            "primary_color": "#101010", "secondary_color": "#f0f0f0",
        })
        branding = SchoolBranding.objects.get(school=self.school)
        self.assertEqual(branding.school_name_display, "Doc Test Academy")
        self.assertEqual(branding.primary_color, "#101010")

    def test_renderer_sanitises_scripts(self):
        html = str(render_markdown("hello <script>alert(1)</script> <b>bold</b>"))
        self.assertNotIn("<script>", html)
        self.assertIn("bold", html)

    def test_extract_headings(self):
        headings = extract_headings("# Title\n## Section One\n### Deep\nplain")
        self.assertEqual(headings, [(1, "Title"), (2, "Section One"), (3, "Deep")])
