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

    def test_publish_makes_visible_and_edit_can_hide(self):
        self.client.force_login(self.ceo)
        article = DocumentationArticle.objects.create(
            title="Attendance Guide", slug="attendance-guide",
            module="attendance", content="# Attendance\n\nHow to mark registers.",
        )
        # Publishing from the list exposes the article to schools.
        self.client.post(
            reverse("module_documentation:article_status", args=[article.pk]),
            {"action": "publish"},
        )
        article.refresh_from_db()
        self.assertEqual(article.status, "published")
        self.assertTrue(article.visible_to_schools)

        self.client.force_login(self.teacher)
        response = self.client.get(reverse("module_documentation:help_home"))
        # The home page surfaces the module card containing the new article.
        self.assertContains(response, "Attendance")
        response = self.client.get(reverse("module_documentation:help_article", args=[article.slug]))
        self.assertEqual(response.status_code, 200)

        # Explicitly unchecking visibility in the editor hides it again.
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("module_documentation:article_edit", args=[article.pk]),
            {"title": article.title, "module": article.module,
             "content": article.content, "order": "1",
             "status": "published"},
        )
        article.refresh_from_db()
        self.assertFalse(article.visible_to_schools)
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("module_documentation:help_article", args=[article.slug]))
        self.assertEqual(response.status_code, 404)

        # Re-publishing with the box ticked makes it visible again.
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

    def test_publish_all_releases_every_guide_to_schools(self):
        from results.models import Notification

        draft = DocumentationArticle.objects.create(
            title="New Sports Guide", slug="new-sports-guide", module="sports",
            content="# Sports\n\nThe workspace.", status="draft",
        )
        hidden = DocumentationArticle.objects.create(
            title="Hidden Alumni Guide", slug="hidden-alumni-guide", module="alumni",
            content="# Alumni\n\nReunions.", status="published", visible_to_schools=False,
        )
        archived = DocumentationArticle.objects.create(
            title="Old Guide", slug="old-guide", module="settings",
            content="# Old", status="archived",
        )

        # Only the Control Tower may publish.
        self.client.force_login(self.admin)
        self.client.post(reverse("module_documentation:manager_publish_all"))
        draft.refresh_from_db()
        self.assertEqual(draft.status, "draft")

        self.client.force_login(self.ceo)
        response = self.client.post(reverse("module_documentation:manager_publish_all"))
        self.assertEqual(response.status_code, 302)

        for article in (draft, hidden):
            article.refresh_from_db()
            self.assertEqual(article.status, "published")
            self.assertTrue(article.visible_to_schools)
            self.assertIsNotNone(article.published_at)
        archived.refresh_from_db()
        self.assertEqual(archived.status, "archived")
        self.assertFalse(archived.visible_to_schools)

        # Every school admin is told once, on their own school row.
        self.assertTrue(Notification.objects.filter(school=self.school).exists())
        self.assertTrue(Notification.objects.filter(school=self.other_admin.school).exists())

        # The school side can read the newly published guide immediately.
        self.client.force_login(self.teacher)
        self.assertEqual(
            self.client.get(reverse("module_documentation:help_article",
                                   args=[draft.slug])).status_code,
            200,
        )

    def test_article_edit_shows_the_real_view_count(self):
        article = DocumentationArticle.objects.create(
            title="View Count Guide", slug="view-count-guide", module="finance",
            content="# Views", status="published", visible_to_schools=True,
        )
        DocumentationView.objects.create(
            article=article, school=self.school, viewed_by=self.teacher)
        DocumentationView.objects.create(
            article=article, school=self.school, viewed_by=self.admin)

        self.client.force_login(self.ceo)
        response = self.client.get(
            reverse("module_documentation:article_edit", args=[article.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["view_count"], 2)
        self.assertContains(response, "👁 2 views")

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

    def test_migration_repairs_published_but_hidden_articles(self):
        """Data migration 0002 flips previously published articles to visible
        (regression for the bug where publish never set visible_to_schools)."""
        DocumentationArticle.objects.create(
            title="Legacy Doc", slug="legacy-doc", module="finance",
            content="# Legacy", status="published", visible_to_schools=False,
        )
        DocumentationArticle.objects.create(
            title="Still Draft", slug="still-draft", module="finance",
            content="# Draft", status="draft", visible_to_schools=False,
        )
        import importlib
        mod = importlib.import_module(
            "modules.documentation.migrations.0002_fix_published_visibility"
        )

        class _Apps:
            @staticmethod
            def get_model(app_label, model_name):
                return DocumentationArticle

        mod.fix_published_visibility(_Apps(), None)

        repaired = DocumentationArticle.objects.get(slug="legacy-doc")
        self.assertTrue(repaired.visible_to_schools)
        self.assertEqual(repaired.status, "published")
        # Drafts are left alone — only published rows are repaired.
        self.assertFalse(DocumentationArticle.objects.get(slug="still-draft").visible_to_schools)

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

    def test_client_payment_methods_save_for_own_school(self):
        from modules.payments.models import SchoolPaymentSettings

        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        url = reverse("module_documentation:payment_settings")

        self.client.force_login(self.admin)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Client Payment Methods")

        response = self.client.post(url, {
            "action": "save_client_payments",
            "provider": "mpesa_daraja",
            "payments_enabled": "on",
            "paybill_number": "174379",
            "business_short_code": "174379",
            "account_reference_format": "ADM-{student_id}",
            "default_payment_description": "School fees payment",
            "receipt_prefix": "DTS",
        })
        self.assertEqual(response.status_code, 302)

        row = SchoolPaymentSettings.objects.get(school=self.school)
        self.assertTrue(row.payments_enabled)
        self.assertEqual(row.paybill_number, "174379")
        self.assertEqual(row.account_reference_format, "ADM-{student_id}")
        self.assertEqual(row.receipt_prefix, "DTS")
        self.assertEqual(row.updated_by, self.admin)

        # A second tenant saving its own details never touches the first row.
        self.client.force_login(self.other_admin)
        self.client.post(url, {
            "action": "save_client_payments", "provider": "mpesa_daraja",
            "paybill_number": "999999",
        })
        self.assertEqual(
            SchoolPaymentSettings.objects.get(school=self.school).paybill_number,
            "174379")
        self.assertEqual(
            SchoolPaymentSettings.objects.get(
                school=self.other_admin.school).paybill_number, "999999")


class SubscriptionRailPickerTests(TestCase):
    """Payment Settings always offers both subscription methods.

    The picker used to drop a rail when its credentials looked incomplete or
    could not be read, which left the school with no way to pay at all.
    """

    def setUp(self):
        self.school = School.objects.create(name="Rails School")
        self.admin = User.objects.create_user(
            username="rails-admin", password="test-password", role="admin",
            school=self.school,
        )
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"is_active": True, "end_date": date.today() + timedelta(days=30)},
        )
        self.url = reverse("module_documentation:payment_settings")

    def test_picker_lists_both_methods_when_no_rail_is_ready(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="mpesa_stk"')
        self.assertContains(response, 'value="kcb_stk"')
        self.assertContains(response, "not ready")

    def test_picker_marks_both_rails_ready_when_configured(self):
        from modules.billing.models import KcbBuniSettings
        from modules.payments.models import PlatformPaymentConfiguration

        kcb_row = KcbBuniSettings.objects.create(enabled=True, merchant_code="MCH-1")
        kcb_row.set_api_key("kcb-key")
        kcb_row.save()

        config = PlatformPaymentConfiguration.objects.create(
            provider="mpesa_daraja", environment="sandbox",
            callback_url="https://example.test/modules/payments/callback/mpesa/",
        )
        config.set_consumer_key("ck")
        config.set_consumer_secret("cs")
        config.set_passkey("pk")
        config.save()

        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="mpesa_stk"')
        self.assertContains(response, 'value="kcb_stk"')
        self.assertNotContains(response, "— not ready")
