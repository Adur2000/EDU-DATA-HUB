"""Tests for the Help Reachout + two-tab Help & Documentation + Back buttons
+ UI-compression change, plus regression coverage for the school-scoped
directories and the removed report-card filter strip."""
from datetime import date

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from .models import (School, SchoolClass, Stream, Student, Teacher, User)

User = get_user_model()


class HelpReachoutSettingsTests(TestCase):
    """Help Reachout Settings (Control Tower) + two-tab Help & Documentation.

    One singleton contact directory is maintained by the Control Tower inside
    System Settings → Global Settings; every school sees it as contact cards on
    the Help tab of the school-side Help & Documentation page. Saving is
    Control-Tower-only, and school admins can never POST to it.
    """

    def setUp(self):
        # Both the locmem cache and the module's process-local memo survive
        # between test cases; reset both so each test sees a fresh singleton.
        cache.clear()
        from .help_reachout import clear_help_reachout_cache
        clear_help_reachout_cache()
        self.school = School.objects.create(name="Help Academy", code="HLA")
        self.admin = User.objects.create_user(username="help_admin", email="h@a.test",
                                              password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.ceo = User.objects.create_superuser(username="help_ceo", email="ceo@x.test",
                                                 password="x")

    # ------------------------------------------------------- model behaviour
    def test_singleton_load_returns_same_row(self):
        from results.models import HelpReachoutSettings
        first = HelpReachoutSettings.load()
        second = HelpReachoutSettings.load()
        self.assertEqual(first.pk, second.pk)

    def test_whatsapp_link_and_has_any_contact(self):
        from results.models import HelpReachoutSettings
        cfg = HelpReachoutSettings.load()
        self.assertFalse(cfg.has_any_contact)
        cfg.whatsapp_number = "+254 700 000 000"
        cfg.save()
        self.assertEqual(cfg.whatsapp_link, "https://wa.me/254700000000")
        self.assertTrue(cfg.has_any_contact)

    # ------------------------------------------------------- settings page
    def test_control_tower_sees_help_reachout_section(self):
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("settings")).content.decode()
        self.assertIn("Help Reachout Settings", body)
        self.assertIn(reverse("save_help_reachout"), body)
        for field in ("company_name", "support_email", "whatsapp_number",
                      "facebook_url", "website_url"):
            self.assertIn(f'name="{field}"', body)

    def test_save_requires_control_tower(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("save_help_reachout"), {"company_name": "Hacked Ltd"})
        self.assertEqual(resp.status_code, 403)
        from results.models import HelpReachoutSettings
        self.assertNotEqual(HelpReachoutSettings.load().company_name, "Hacked Ltd")

    def test_ceo_can_save_and_values_reach_the_help_page(self):
        self.client.force_login(self.ceo)
        resp = self.client.post(reverse("save_help_reachout"), {
            "company_name": "EdudataHub Ltd",
            "company_email": "hello@edudatahub.com",
            "support_email": "support@edudatahub.com",
            "phone_number": "+254 700 000 000",
            "whatsapp_number": "+254700000000",
            "support_hours": "Mon–Fri, 8 AM – 6 PM EAT",
            "website_url": "https://edudatahub.com",
        })
        self.assertRedirects(resp, reverse("settings"))

        self.client.force_login(self.admin)
        body = self.client.get(reverse("module_documentation:help_home")).content.decode()
        # Only the configured channels appear as cards
        self.assertIn("https://wa.me/254700000000", body)
        self.assertIn("mailto:support@edudatahub.com", body)
        self.assertIn("tel:254700000000", body)
        self.assertIn("Mon–Fri, 8 AM – 6 PM EAT", body)
        # Blank fields stay hidden (emergency + socials were not set)
        self.assertNotIn("mailto:", body.replace("mailto:hello@edudatahub.com", "")
                         .replace("mailto:support@edudatahub.com", ""))
        self.assertNotIn("facebook.com", body)

    # ------------------------------------------------------- two-tab layout
    def test_help_page_is_two_in_page_tabs_with_documentation(self):
        from modules.documentation.models import DocumentationArticle
        DocumentationArticle.objects.create(
            title="Taking attendance", slug="taking-attendance",
            module="attendance", content="Open attendance and mark students.",
            status="published", visible_to_schools=True)

        self.client.force_login(self.admin)
        body = self.client.get(reverse("module_documentation:help_home")).content.decode()
        # Both tabs live on one URL; documentation content is the second tab
        self.assertIn('id="tab-btn-help"', body)
        self.assertIn('id="tab-btn-docs"', body)
        self.assertIn('id="pane-help"', body)
        self.assertIn('id="pane-docs"', body)
        self.assertIn("localStorage", body)
        # Module cards carry the label and the published article count
        self.assertIn("Attendance", body)
        self.assertIn("1 article", body)

    def test_empty_directory_shows_guidance_not_cards(self):
        self.client.force_login(self.admin)
        body = self.client.get(reverse("module_documentation:help_home")).content.decode()
        self.assertIn("has not published reachout details", body)


class BackButtonPresenceTests(TestCase):
    """← Back appears next to Home on ordinary pages and in Control Tower
    toolbars — but never on the dashboards or login, which have no breadcrumb."""

    def setUp(self):
        self.school = School.objects.create(name="Back Academy", code="BAA")
        self.admin = User.objects.create_user(username="back_admin", email="b@a.test",
                                              password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.ceo = User.objects.create_superuser(username="back_ceo", email="c@x.test",
                                                 password="x")

    def test_back_button_on_regular_base_pages(self):
        self.client.force_login(self.admin)
        body = self.client.get(reverse("help_support")).content.decode()
        self.assertIn("← Back", body)
        self.assertIn("🏠 Home", body)

    def test_no_back_button_on_dashboards(self):
        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        self.assertNotIn("edu-back", body)

    def test_control_tower_pages_have_back_buttons(self):
        self.client.force_login(self.ceo)
        for name in ("settings", "schools", "finance", "reports", "activity_log"):
            body = self.client.get(reverse(name)).content.decode()
            self.assertIn("← Back", body, f"{name} is missing the Back button")

    def test_control_tower_dashboard_has_no_back_button(self):
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("ceo_dashboard")).content.decode()
        self.assertNotIn("edu-back", body)


class SchoolScopedDirectoryTests(TestCase):
    """The /students/, /teachers/ and /academics/ directories used to list
    every school's rows to any logged-in user. School users must be pinned to
    their own school no matter what ?school= says."""

    def setUp(self):
        self.school_a = School.objects.create(name="Alpha Academy", code="ALP")
        self.school_b = School.objects.create(name="Beta Academy", code="BET")
        self.stream = Stream.objects.create(school=self.school_a, name="East")
        self.cls = SchoolClass.objects.create(name="Grade 9", stream=self.stream,
                                              school=self.school_a)
        self.student_a = Student.objects.create(school=self.school_a,
                                                student_id="ALP/001", name="Alpha Student",
                                                student_class=self.cls)
        self.student_b = Student.objects.create(school=self.school_b,
                                                student_id="BET/001", name="Beta Student")
        self.teacher_b = Teacher.objects.create(school=self.school_b,
                                                full_name="Beta Teacher")
        self.admin = User.objects.create_user(username="alpha_admin", email="a@a.test",
                                              password="x", role="admin")
        self.admin.school = self.school_a
        self.admin.save()
        self.client.force_login(self.admin)

    def test_students_page_is_pinned_to_own_school(self):
        body = self.client.get(reverse("students")).content.decode()
        self.assertIn("Alpha Student", body)
        self.assertNotIn("Beta Student", body)
        # A forged ?school= cannot cross tenants either
        body = self.client.get(reverse("students"), {"school": self.school_b.id}).content.decode()
        self.assertNotIn("Beta Student", body)

    def test_teachers_page_is_pinned_to_own_school(self):
        body = self.client.get(reverse("teachers")).content.decode()
        self.assertNotIn("Beta Teacher", body)
        body = self.client.get(reverse("teachers"), {"school": self.school_b.id}).content.decode()
        self.assertNotIn("Beta Teacher", body)

    def test_academics_page_is_pinned_to_own_school(self):
        body = self.client.get(reverse("academics")).content.decode()
        self.assertIn("Alpha Academy", body)
        self.assertNotIn("Beta Academy", body)

    def test_anonymous_users_are_redirected_to_login(self):
        self.client.logout()
        for name in ("students", "teachers", "academics"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 302, name)


class SchoolAdminDashboardFilterRemovalTests(TestCase):
    """The report-card filter strip below the KPI cards is gone — report cards
    are generated in the Academic Hub now."""

    def setUp(self):
        self.school = School.objects.create(name="Filter Academy", code="FLA")
        self.admin = User.objects.create_user(username="filter_admin", email="f@a.test",
                                              password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def test_no_report_card_filter_below_kpis(self):
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        self.assertNotIn("analytics_class_id", body)
        self.assertNotIn("Report Cards</a>", body)
        # The page's own charts remain
        self.assertIn("subjectChart", body)
