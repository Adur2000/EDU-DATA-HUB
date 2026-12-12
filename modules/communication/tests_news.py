"""Education News Centre — permissions, workflow, safety and wiring tests.

Covers the four things that must never regress:

* unpublished stories can not leak to readers (URL guessing, search, preview),
* only Control Tower staff / granted editors may publish,
* pasted markup and source URLs are sanitised server-side,
* the News Centre is actually reachable from the School Admin and Teacher
  sidebars, and scheduled stories publish themselves when their time comes.
"""
import os
import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (
    NewsArticle,
    NewsCategory,
    NewsEditor,
    NewsRead,
    NewsBookmark,
    Notification,
)
from .news_views import finalize_due_stories

User = get_user_model()
NOW = timezone.now()


def _live(**kwargs):
    """A published, in-window story with sensible defaults."""
    defaults = dict(
        headline="KNEC releases the 2026 examination timetable",
        summary="Schools have three weeks to confirm candidate entries.",
        body="<p>The council published the timetable today.</p>",
        status="published",
        published_at=NOW - timedelta(hours=1),
        content_type="original",
    )
    defaults.update(kwargs)
    return NewsArticle.objects.create(**defaults)


class NewsCentreBase(TestCase):
    """School A admin + teacher, plus a Control Tower editor."""

    def setUp(self):
        from results.models import School
        self.school_a = School.objects.create(name="Rachar Comprehensive School")
        self.school_b = School.objects.create(name="Other Trust School")

        self.ct = User.objects.create_user(
            username="news_ct", email="ct@hub.test", password="x", role="ceo")
        self.admin = User.objects.create_user(
            username="news_admin", email="admin@rachar.test", password="x", role="admin")
        self.admin.school = self.school_a
        self.admin.save()

        self.teacher = User.objects.create_user(
            username="news_teacher", email="teach@rachar.test", password="x", role="teacher")
        self.teacher.school = self.school_a
        self.teacher.save()

        self.teacher_b = User.objects.create_user(
            username="news_teacher_b", email="teach@other.test", password="x", role="teacher")
        self.teacher_b.school = self.school_b
        self.teacher_b.save()

        self.student = User.objects.create_user(
            username="news_student", email="kid@rachar.test", password="x", role="student")
        self.student.school = self.school_a
        self.student.save()

        self.category = NewsCategory.objects.filter(is_active=True).first() \
            or NewsCategory.objects.create(name="General Education News")

    # helpers -----------------------------------------------------------
    def login(self, user):
        self.client.force_login(user)

    def reader_urls(self):
        return reverse("module_communication:news_home"), reverse(
            "module_communication:news_bookmarks")


class NewsCoverTests(NewsCentreBase):
    """A story's picture is served by the News Centre, not by /media/."""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        folder = os.path.join(self.media, "news_images")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "cover.jpg"), "wb") as handle:
            handle.write(b"\xff\xd8\xff\xdb" + b"0" * 32 + b"\xff\xd9")
        self.article = _live(featured_image="news_images/cover.jpg")
        self.url = reverse("module_communication:news_cover",
                           args=[self.article.pk])

    def test_a_reader_gets_the_picture_bytes(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("image/jpeg"))
        self.assertEqual(self.client.get(self.url).content[:2], b"\xff\xd8")

    def test_a_signed_out_visitor_can_not_read_the_picture(self):
        self.assertNotEqual(self.client.get(self.url).status_code, 200)

    def test_a_reader_from_another_school_can_not_read_the_picture(self):
        other = _live(featured_image="news_images/cover.jpg",
                      audience_scope="selected_schools")
        other.schools.set([self.school_b])
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("module_communication:news_cover", args=[other.pk]))
        self.assertEqual(response.status_code, 404)

    def test_a_draft_picture_is_for_the_editor_only(self):
        draft = _live(status="draft", published_at=None,
                      featured_image="news_images/cover.jpg")
        url = reverse("module_communication:news_cover", args=[draft.pk])
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.ct)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_a_story_whose_file_is_gone_shows_no_picture(self):
        gone = _live(headline="Lost picture story",
                     featured_image="news_images/missing.jpg")
        url = reverse("module_communication:news_cover", args=[gone.pk])
        self.client.force_login(self.admin)
        page = self.client.get(reverse("module_communication:news_home"))
        self.assertNotContains(page, url)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_the_cover_url_carries_the_file_time(self):
        from results.templatetags.custom_tags import news_cover_url

        url = news_cover_url(self.article)
        self.assertTrue(url.startswith(self.url + "?v="))

    def test_the_card_points_at_the_news_cover_not_the_media_route(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("module_communication:news_home"))
        self.assertContains(page, self.url)
        self.assertNotContains(page, "/media/news_images/cover.jpg")


class PermissionTests(NewsCentreBase):
    def test_anonymous_readers_are_sent_to_login(self):
        home, bookmarks = self.reader_urls()
        for url in (home, bookmarks, reverse("module_communication:news_admin")):
            self.assertEqual(self.client.get(url).status_code, 302, url)
            self.assertIn("login", self.client.get(url)["Location"])

    def test_students_cannot_open_the_news_centre(self):
        self.login(self.student)
        home, bookmarks = self.reader_urls()
        for url in (home, bookmarks):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertNotIn(reverse("module_communication:news_home"), resp["Location"])

    def test_teacher_and_admin_can_read(self):
        for user in (self.teacher, self.admin):
            self.login(user)
            self.assertEqual(
                self.client.get(reverse("module_communication:news_home")).status_code, 200)

    def test_teacher_cannot_reach_the_publishing_dashboard(self):
        self.login(self.teacher)
        resp = self.client.get(reverse("module_communication:news_admin"))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("/news/", resp["Location"])

    def test_granted_editor_can_publish_but_school_users_cannot(self):
        # a school admin with an explicit editorial grant may work the desk
        NewsEditor.objects.create(user=self.admin, granted_by=self.ct)
        self.login(self.admin)
        self.assertEqual(
            self.client.get(reverse("module_communication:news_admin")).status_code, 200)

        # another school admin without a grant may not
        self.login(self.teacher_b)
        resp = self.client.get(reverse("module_communication:news_compose"))
        self.assertEqual(resp.status_code, 302)

    def test_control_tower_can_manage(self):
        self.login(self.ct)
        for name in ("news_admin", "news_compose", "news_categories"):
            self.assertEqual(
                self.client.get(reverse(f"module_communication:{name}")).status_code, 200, name)


class PublishingWorkflowTests(NewsCentreBase):
    def setUp(self):
        super().setUp()
        self.login(self.ct)

    def test_draft_is_invisible_to_every_reader(self):
        draft = NewsArticle.objects.create(
            headline="Unpublished embargo story", body="<p>secret</p>",
            status="draft", category=self.category)
        for user in (self.teacher, self.admin, self.ct):
            self.login(user)
            home = reverse("module_communication:news_home")
            resp = self.client.get(home)
            self.assertEqual(resp.status_code, 200)
            self.assertNotContains(resp, "Unpublished embargo story")
            # direct URL guessing 404s too
            detail = reverse("module_communication:news_detail",
                             kwargs={"slug": draft.slug})
            self.assertEqual(self.client.get(detail).status_code, 404)

    def test_editor_preview_shows_an_unpublished_story_only_to_editors(self):
        draft = NewsArticle.objects.create(
            headline="Preview me", body="<p>hi</p>", status="draft")
        self.login(self.ct)
        url = reverse("module_communication:news_preview", kwargs={"pk": draft.pk})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Preview me")

        self.login(self.teacher)
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_publish_archive_restore_cycle(self):
        draft = NewsArticle.objects.create(
            headline="Cycle story", body="<p>body</p>", status="draft")
        publish = reverse("module_communication:news_action",
                          kwargs={"pk": draft.pk, "action": "publish"})
        archive = reverse("module_communication:news_action",
                          kwargs={"pk": draft.pk, "action": "archive"})
        restore = reverse("module_communication:news_action",
                          kwargs={"pk": draft.pk, "action": "restore"})

        self.login(self.ct)
        self.client.post(publish)
        draft.refresh_from_db()
        self.assertEqual(draft.status, "published")
        self.assertIsNotNone(draft.published_at)

        self.login(self.teacher)
        self.assertEqual(
            self.client.get(reverse("module_communication:news_detail",
                                    kwargs={"slug": draft.slug})).status_code, 200)

        self.login(self.ct)
        self.client.post(archive)
        draft.refresh_from_db()
        self.assertEqual(draft.status, "archived")

        self.login(self.teacher)
        self.assertEqual(
            self.client.get(reverse("module_communication:news_detail",
                                    kwargs={"slug": draft.slug})).status_code, 404)

        self.login(self.ct)
        self.client.post(restore)
        draft.refresh_from_db()
        self.assertEqual(draft.status, "draft")  # never auto-republished

    def test_published_stories_are_archived_not_deleted(self):
        story = _live(headline="Keep the history")
        self.login(self.ct)
        resp = self.client.post(reverse(
            "module_communication:news_action",
            kwargs={"pk": story.pk, "action": "delete"}))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(NewsArticle.objects.filter(pk=story.pk).exists())

    def test_drafts_can_be_deleted(self):
        draft = NewsArticle.objects.create(headline="Scrappy draft", status="draft")
        self.login(self.ct)
        self.client.post(reverse(
            "module_communication:news_action",
            kwargs={"pk": draft.pk, "action": "delete"}))
        self.assertFalse(NewsArticle.objects.filter(pk=draft.pk).exists())

    def test_composer_rejects_missing_headline_and_sanitises_body(self):
        self.login(self.ct)
        resp = self.client.post(reverse("module_communication:news_compose"), {
            "headline": "", "content_type": "original", "status": "draft",
            "body": "<p>ok</p><script>alert(1)</script>",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "A headline is required.")

    def test_composer_stores_sanitised_body(self):
        self.login(self.ct)
        self.client.post(reverse("module_communication:news_compose"), {
            "headline": "Sanitised story",
            "content_type": "original",
            "status": "published",
            "body": '<p>Hello <a href="https://kenya-news.test/a">link</a></p>'
                    '<script>alert("xss")</script>'
                    '<p onclick="steal()">click</p>',
        })
        story = NewsArticle.objects.get(headline="Sanitised story")
        self.assertIn("<p>Hello", story.body)
        self.assertIn('rel="noopener noreferrer"', story.body)
        self.assertNotIn("script", story.body)
        self.assertNotIn("onclick", story.body)


class SanitizerTests(NewsCentreBase):
    def test_unsafe_markup_is_stripped(self):
        from .news_sanitizer import sanitize_html
        dirty = (
            '<h2>Title</h2><p>Text with <a href="javascript:alert(1)">bad</a> '
            'and <a href="https://ok.test/x">good</a>.</p>'
            '<iframe src="https://evil.test"></iframe>'
            '<style>body{display:none}</style><ul><li>one</li></ul>'
        )
        clean = sanitize_html(dirty)
        self.assertIn("<h2>Title</h2>", clean)
        self.assertIn("<li>one</li>", clean)
        self.assertIn('href="https://ok.test/x"', clean)
        self.assertNotIn("javascript:", clean)
        self.assertNotIn("<iframe", clean)
        self.assertNotIn("<script", clean)
        self.assertNotIn("display:none", clean)

    def test_source_urls_must_be_http(self):
        from .news_sanitizer import safe_source_url
        self.assertEqual(safe_source_url("https://www.knec.test/report"), "https://www.knec.test/report")
        self.assertEqual(safe_source_url("javascript:alert(1)"), "")
        self.assertEqual(safe_source_url("data:text/html,<script>x</script>"), "")
        self.assertEqual(safe_source_url("https://ok.test/\n<script>"), "")

    def test_external_link_requires_source_url_and_summary(self):
        from .news_sanitizer import plain_text
        self.assertEqual(plain_text("<b>Kenya</b>  News"), "Kenya News")
        self.login(self.ct)
        resp = self.client.post(reverse("module_communication:news_compose"), {
            "headline": "External story",
            "content_type": "external",
            "status": "draft",
            "summary": "", "source_name": "", "source_url": "not-a-url",
        })
        self.assertContains(resp, "The source URL must start with http:// or https://.")
        self.assertContains(resp, "An external story needs the original article URL.")
        self.assertFalse(NewsArticle.objects.filter(headline="External story").exists())


class AudienceTests(NewsCentreBase):
    def test_admin_only_story_is_hidden_from_teachers(self):
        _live(headline="Admin briefing", audience_role="admins")
        self.login(self.teacher)
        self.assertNotContains(
            self.client.get(reverse("module_communication:news_home")), "Admin briefing")
        self.login(self.admin)
        self.assertContains(
            self.client.get(reverse("module_communication:news_home")), "Admin briefing")

    def test_school_specific_story_stays_in_its_tenant(self):
        _live(headline="Only for Rachar", audience_scope="selected_schools").schools.add(
            self.school_a)
        self.login(self.teacher)
        self.assertContains(
            self.client.get(reverse("module_communication:news_home")), "Only for Rachar")

        self.login(self.teacher_b)
        resp = self.client.get(reverse("module_communication:news_home"))
        self.assertNotContains(resp, "Only for Rachar")
        # and a guessed URL is a 404, not a soft leak
        other = NewsArticle.objects.get(headline="Only for Rachar")
        self.assertEqual(self.client.get(reverse(
            "module_communication:news_detail",
            kwargs={"slug": other.slug})).status_code, 404)

    def test_search_never_returns_unpublished_or_foreign_stories(self):
        _live(headline="Kenya school feeding programme")
        _live(headline="Hidden feeding plan", status="draft", published_at=None)
        _live(headline="Feeding elsewhere", audience_scope="selected_schools").schools.add(
            self.school_b)
        self.login(self.teacher)
        resp = self.client.get(reverse("module_communication:news_home"), {"q": "feeding"})
        self.assertContains(resp, "Kenya school feeding programme")
        self.assertNotContains(resp, "Hidden feeding plan")
        self.assertNotContains(resp, "Feeding elsewhere")

    def test_a_composer_cannot_target_a_school_that_does_not_exist(self):
        self.login(self.ct)
        self.client.post(reverse("module_communication:news_compose"), {
            "headline": "Ghost targeting", "content_type": "original", "status": "draft",
            "audience_role": "all", "audience_scope": "selected_schools",
            "schools": ["999999"],
        })
        # server-side validation refuses an empty/invalid school selection
        self.assertFalse(NewsArticle.objects.filter(headline="Ghost targeting").exists())


class SchedulingTests(NewsCentreBase):
    def test_scheduled_story_is_hidden_then_appears_and_notifies_once(self):
        story = NewsArticle.objects.create(
            headline="Circular for tomorrow", body="<p>due</p>",
            status="scheduled", scheduled_at=NOW + timedelta(hours=2),
            notify_audience=True, category=self.category)
        self.login(self.teacher)
        home = reverse("module_communication:news_home")
        self.assertNotContains(self.client.get(home), "Circular for tomorrow")

        # time passes: readers see it immediately, without any cron job
        NewsArticle.objects.filter(pk=story.pk).update(scheduled_at=NOW - timedelta(minutes=5))
        self.assertContains(self.client.get(home), "Circular for tomorrow")

        # the landing page materialises it: status flips once, notify once
        story.refresh_from_db()
        self.assertEqual(story.status, "published")
        self.assertIsNotNone(story.notified_at)
        n_first = Notification.objects.filter(title="Circular for tomorrow").count()
        self.assertGreater(n_first, 0)

        # running the explicit job again is a no-op — never double-publishes
        again = finalize_due_stories()
        self.assertEqual(again["published"], 0)
        self.assertEqual(Notification.objects.filter(title="Circular for tomorrow").count(), n_first)

    def test_management_command_reports_due_work(self):
        NewsArticle.objects.create(
            headline="Due now", body="<p>x</p>", status="scheduled",
            scheduled_at=NOW - timedelta(minutes=1))
        from io import StringIO
        out = StringIO()
        call_command("publish_scheduled_news", "--dry-run", stdout=out)
        self.assertIn("Due now", out.getvalue())
        call_command("publish_scheduled_news", stdout=out)
        self.assertEqual(
            NewsArticle.objects.get(headline="Due now").status, "published")

    def test_scheduling_requires_a_future_time(self):
        self.login(self.ct)
        resp = self.client.post(reverse("module_communication:news_compose"), {
            "headline": "Past schedule", "content_type": "original",
            "status": "scheduled",
            "scheduled_at": (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
        })
        self.assertContains(resp, "The scheduled time must be in the future.")
        self.assertFalse(NewsArticle.objects.filter(headline="Past schedule").exists())


class EngagementTests(NewsCentreBase):
    def test_read_history_is_idempotent(self):
        story = _live()
        self.login(self.teacher)
        detail = reverse("module_communication:news_detail", kwargs={"slug": story.slug})
        self.client.get(detail)
        self.client.get(detail)
        self.client.get(detail)
        self.assertEqual(
            NewsRead.objects.filter(user=self.teacher, article=story).count(), 1)

    def test_bookmark_toggles_once(self):
        story = _live()
        url = reverse("module_communication:news_toggle_bookmark", kwargs={"pk": story.pk})
        self.login(self.teacher)
        self.client.post(url)
        self.assertEqual(NewsBookmark.objects.filter(user=self.teacher).count(), 1)
        self.client.post(url)
        self.assertEqual(NewsBookmark.objects.filter(user=self.teacher).count(), 0)
        # saved stories are listed on the bookmarks page
        self.client.post(url)
        resp = self.client.get(reverse("module_communication:news_bookmarks"))
        self.assertContains(resp, story.headline)

    def test_notifications_are_sent_once_per_article(self):
        story = _live(headline="Notify all staff", notify_audience=True)
        self.login(self.ct)
        publish = reverse("module_communication:news_action",
                          kwargs={"pk": story.pk, "action": "publish"})
        self.client.post(publish)          # already published → no re-notify
        story.refresh_from_db()
        # publishing an already-live story does not duplicate the alert
        before = Notification.objects.filter(title="Notify all staff").count()
        self.client.post(publish)
        self.assertEqual(
            Notification.objects.filter(title="Notify all staff").count(), before)

    def test_editorial_flags_do_not_leak_to_readers_automatically(self):
        # nothing is featured/important unless an editor sets the flag
        plain = _live(headline="Ordinary story")
        self.assertFalse(plain.is_featured)
        self.assertFalse(plain.is_important)


class CategoryTests(NewsCentreBase):
    def test_default_education_categories_are_seeded(self):
        names = set(NewsCategory.objects.values_list("name", flat=True))
        for expected in ("Ministry of Education", "KNEC and National Examinations",
                         "TSC and Teachers' Affairs", "CBC and Curriculum",
                         "Scholarships, Bursaries and Funding"):
            self.assertIn(expected, names)
        self.assertGreaterEqual(len(names), 14)

    def test_categories_can_be_added_and_are_filterable(self):
        self.login(self.ct)
        self.client.post(reverse("module_communication:news_category_manage"), {
            "action": "add", "name": "Early Childhood Education",
        })
        cat = NewsCategory.objects.get(name="Early Childhood Education")
        self.assertTrue(cat.slug)
        _live(headline="ECE push in counties", category=cat)
        self.login(self.teacher)
        resp = self.client.get(reverse("module_communication:news_home"),
                               {"category": cat.slug})
        self.assertContains(resp, "ECE push in counties")

    def test_category_with_stories_cannot_be_deleted(self):
        cat = NewsCategory.objects.create(name="Temporary Beat")
        _live(headline="Beat story", category=cat)
        self.login(self.ct)
        self.client.post(reverse("module_communication:news_category_manage"), {
            "action": "delete", "category_id": cat.pk,
        })
        self.assertTrue(NewsCategory.objects.filter(pk=cat.pk).exists())


class NavigationWiringTests(NewsCentreBase):
    def test_control_tower_sidebar_links_to_the_news_centre(self):
        self.login(self.ct)
        resp = self.client.get(reverse("module_communication:news_admin"))
        self.assertEqual(resp.status_code, 200)
        # the shared Control Tower sidebar carries the News Centre entry
        self.assertContains(resp, f'href="{reverse("module_communication:news_admin")}"')

    def test_school_admin_dashboard_links_to_the_news_centre(self):
        self.login(self.admin)
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse("module_communication:news_home"))

    def test_teacher_portal_nav_carries_news_centre(self):
        from results.portal import portal_nav
        labels = [i["label"] for i in portal_nav("teacher", self.teacher) if i]
        self.assertIn("News Centre", labels)

    def test_school_users_cannot_hit_control_tower_news_routes(self):
        for user in (self.admin, self.teacher):
            self.login(user)
            for name, kwargs in (
                ("news_admin", {}),
                ("news_compose", {}),
                ("news_categories", {}),
            ):
                resp = self.client.get(reverse(f"module_communication:{name}", kwargs=kwargs))
                self.assertEqual(resp.status_code, 302, name)
                self.assertNotIn("/news/", resp["Location"])
