"""Group head office Custom analytics: hide cards/columns and saved views."""
from django.test import TestCase
from django.urls import reverse

from . import groups as group_engine
from .models import (
    Exam, GroupAnalyticsView, Result, School, SchoolGroup, Student, Subject,
    SubscriptionPlan, User,
)
from .plans import seed_default_plans


class GroupAnalyticsCustomTests(TestCase):
    def setUp(self):
        seed_default_plans()
        self.group = SchoolGroup.objects.create(name="Analytics Group", group_type="chain")
        plan = SubscriptionPlan.objects.get(plan_type="group_starter")
        group_engine.apply_plan_to_group(plan, self.group)
        self.school_a = School.objects.create(name="Alpha Campus", code="AL")
        self.school_b = School.objects.create(name="Beta Campus", code="BE")
        for school in (self.school_a, self.school_b):
            group_engine.attach_school(self.group, school)
        self.head = User.objects.create_user(
            username="anahead", password="pass", role="group_admin",
            school_group=self.group,
        )
        self.head2 = User.objects.create_user(
            username="anahead2", password="pass", role="group_admin",
            school_group=self.group,
        )
        subject = Subject.objects.create(school=self.school_a, name="Mathematics")
        exam = Exam.objects.create(name="Term 1 Exam", year=2026, school=self.school_a)
        learner = Student.objects.create(
            school=self.school_a, student_id="AL-1", name="Alpha Learner",
        )
        Result.objects.create(
            school=self.school_a, student=learner, subject=subject,
            exam=exam, marks=82,
        )
        self.client.force_login(self.head)

    def test_custom_tab_shows_cards_and_preview(self):
        response = self.client.get(reverse("group_analytics"), {"tab": "modify"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Custom analytics")
        self.assertContains(response, "Group default")
        self.assertContains(response, "Campus comparison")
        self.assertContains(response, "Subject standings")
        self.assertContains(response, "Save changes")
        self.assertContains(response, "Mathematics")
        preview = self.client.get(
            reverse("group_analytics_preview"), {"card": "ac_subjects"})
        self.assertEqual(preview.status_code, 200)
        data = preview.json()
        self.assertIn("Mathematics", data["html"])

    def test_chart_preview_renders_chart_data_table_and_options(self):
        response = self.client.get(reverse("group_analytics"), {"tab": "modify"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="gaOptChart"')
        self.assertContains(response, 'id="gaOptTotals"')
        self.assertContains(response, 'id="gaOptCompact"')
        self.assertContains(response, "data-ga-chart=")
        self.assertNotContains(response, "ga-preview-chartnote")

        from . import views as result_views
        cards = result_views._group_analytics_custom_cards(
            self.group, None, None, None)
        subject_card = next(c for c in cards if c["key"] == "ac_subjects_chart")
        self.assertEqual(subject_card["chart"]["type"], "bar")
        self.assertIn("Mathematics", subject_card["chart"]["labels"])
        self.assertEqual(subject_card["headers"], ["Subject", "Average marks"])
        self.assertIn("Mathematics", subject_card["rows"][0])

        preview = self.client.get(
            reverse("group_analytics_preview"), {"card": "ac_subjects_chart"})
        self.assertEqual(preview.status_code, 200)
        html = preview.json()["html"]
        self.assertIn("data-ga-chart=", html)
        self.assertIn("Subject", html)
        self.assertIn("Mathematics", html)
        self.assertIn("data-col-orig", html)
        self.assertIn("Total (1 row)", html)

        # Series that only the main board used to build must be in custom cards.
        for key in ("ov_campus_chart", "ac_campus_chart", "at_campus_chart",
                    "fi_campus_chart", "ca_radar_chart", "ac_levels_chart"):
            card = next(c for c in cards if c["key"] == key)
            self.assertTrue(card.get("chart"), key)
            self.assertTrue(card.get("rows"), key)

    def test_save_group_default_hides_card_and_column(self):
        response = self.client.post(
            reverse("group_analytics_preferences"), {
                "view": "group",
                "show_section": ["ov_attention", "ov_top", "ov_weak", "ac_subjects"],
                "col_ac_subjects": ["0", "1"],
            })
        self.assertEqual(response.status_code, 302)
        self.group.refresh_from_db()
        self.assertIn("ov_campus_compare", self.group.analytics_hidden_sections)
        self.assertEqual(
            self.group.analytics_hidden_columns.get("ac_subjects"), [2])

        board = self.client.get(reverse("group_analytics"))
        self.assertEqual(board.status_code, 200)
        self.assertNotContains(board, "<h2>Campus comparison</h2>")
        academics = self.client.get(reverse("group_analytics"), {"tab": "academics"})
        self.assertContains(academics, "<th>Subject</th>")
        self.assertContains(academics, "<th>Entries</th>")
        self.assertNotContains(academics, "<th>Average</th>")

        # Untick every column of one card: it keeps the first column.
        self.client.post(reverse("group_analytics_preferences"), {
            "view": "group",
            "show_section": ["ac_subjects"],
        })
        self.group.refresh_from_db()
        self.assertEqual(
            self.group.analytics_hidden_columns.get("ac_subjects"), [1, 2])

    def test_my_view_and_named_shared_view_lifecycle(self):
        self.client.post(reverse("group_analytics_preferences"), {
            "view": "my", "show_section": ["ov_attention"],
        })
        mine = GroupAnalyticsView.objects.get(
            group=self.group, owner=self.head, name="My view")
        self.assertIn("ov_campus_compare", mine.config["hidden_sections"])

        response = self.client.post(
            reverse("group_analytics_view_create"),
            {"name": "Board pack", "source": "my"})
        self.assertEqual(response.status_code, 302)
        view = GroupAnalyticsView.objects.get(
            group=self.group, owner=self.head, name="Board pack")
        self.assertFalse(view.is_shared)
        self.assertEqual(view.config["hidden_sections"],
                         mine.config["hidden_sections"])

        # Private named view is not visible to another head office user.
        self.client.force_login(self.head2)
        other = self.client.get(reverse("group_analytics"), {"tab": "modify"})
        self.assertNotIn("Board pack", [v["label"] for v in other.context["views"]])

        # Share it, then the second user sees it.
        self.client.force_login(self.head)
        self.client.post(reverse("group_analytics_view_share"), {"view": view.pk})
        view.refresh_from_db()
        self.assertTrue(view.is_shared)
        self.client.force_login(self.head2)
        shared = self.client.get(reverse("group_analytics"), {"tab": "modify"})
        self.assertIn("Board pack", [v["label"] for v in shared.context["views"]])
        opened = self.client.get(
            reverse("group_analytics"), {"tab": "modify", "view": view.pk})
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.context["view_name"], "Board pack")

        # Another user cannot edit or delete it.
        edit = self.client.post(reverse("group_analytics_preferences"), {
            "view": str(view.pk), "show_section": ["ov_attention"]})
        self.assertEqual(edit.status_code, 403)
        delete = self.client.post(
            reverse("group_analytics_view_delete"), {"view": view.pk})
        self.assertEqual(delete.status_code, 403)

        # Owner can delete it; group default stays.
        self.client.force_login(self.head)
        self.client.post(reverse("group_analytics_view_delete"), {"view": view.pk})
        self.assertFalse(GroupAnalyticsView.objects.filter(pk=view.pk).exists())

    def test_group_isolation_for_views(self):
        self.client.post(reverse("group_analytics_view_create"),
                         {"name": "Secret pack", "source": "group"})
        view = GroupAnalyticsView.objects.get(name="Secret pack")
        other_group = SchoolGroup.objects.create(name="Other Group", group_type="chain")
        other_head = User.objects.create_user(
            username="otherana", password="pass", role="group_admin",
            school_group=other_group,
        )
        self.client.force_login(other_head)
        response = self.client.post(
            reverse("group_analytics_view_delete"), {"view": view.pk})
        self.assertEqual(response.status_code, 404)
        page = self.client.get(reverse("group_analytics"), {"tab": "modify"})
        self.assertNotIn("Secret pack", [v["label"] for v in page.context["views"]])
