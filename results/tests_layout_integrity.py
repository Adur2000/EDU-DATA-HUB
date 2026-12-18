"""Layout & navigation integrity for the two redesigned modules.

Guards the root cause found in the HR & Payroll screenshots: the shared
sub-sidebar must be styled on EVERY page that includes it (a page missing
`.hr-sub-nav` renders inline anchors that run horizontally into one another),
and the Tuition Room sidebar must keep its grouped navigation with every
entry pointing at a real route.

Rendered HTML is inspected — not just template source (unescaped, so
labels may be written the way they appear on screen).
"""
import html
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import School
from .tests_tuition_security import TuitionBase, _fix_schooladmin

User = get_user_model()

# Every HR/payroll page that includes the shared sub-sidebar.
HR_PAGES = (
    "hr_dashboard",
    "payroll_runs",
    "payroll_reports",
    "hr_feedback_inbox",
    "hr_feedback_settings",
    "hr_biometric",
)


class AppShellThemeTests(TestCase):
    """School administration and module pages must load the same executive
    shell theme, and the Custom Analytics preview must fill its column."""

    def setUp(self):
        self.school = School.objects.create(name="Theme Academy", code="THM")
        self.admin = User.objects.create_user(
            username="theme_admin", email="t@thm.test", password="x",
            role="admin")
        self.admin.school = self.school
        self.admin.save()
        _fix_schooladmin(self.admin, self.school)
        self.client.force_login(self.admin)

    def test_shell_pages_load_the_shared_theme(self):
        for name in ("school_admin_dashboard", "analytics_dashboard",
                     "module_transport:dashboard", "module_library:dashboard"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, name)
            body = resp.content.decode()
            self.assertIn("css/app_shell_theme.css?v=20261211", body, name)
            # The shell may carry extra classes (e.g. the shared school theme),
            # so match the base class rather than the whole attribute.
            self.assertIn('class="app-shell', body, name)

    def test_analytics_preview_stretches_to_fill_the_builder(self):
        css = (Path(settings.BASE_DIR) / "results" / "static" / "css"
               / "app_shell_theme.css").read_text()
        self.assertIn("body.app-shell .ana-builder { align-items: stretch", css)
        self.assertIn("grid-template-rows: minmax(0, 1fr) auto auto", css)


class HrShellIntegrityTests(TestCase):
    """The shared HR stylesheet must load on every HR page."""

    def setUp(self):
        self.school = School.objects.create(name="Shell Academy", code="SHA")
        self.admin = User.objects.create_user(
            username="shell_admin", email="s@sha.test", password="x",
            role="admin")
        self.admin.school = self.school
        self.admin.save()
        _fix_schooladmin(self.admin, self.school)
        self.client.force_login(self.admin)

    def test_every_hr_page_loads_the_shared_shell_stylesheet(self):
        for name in HR_PAGES:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, name)
            body = resp.content.decode()
            self.assertIn('css/hr_shell.css', body,
                          f"{name}: shared HR shell CSS missing → the "
                          "sub-sidebar falls back to inline links")
            self.assertIn('class="hr-sub-sidebar"', body, name)

    def test_sidebar_groups_and_rows_render(self):
        body = html.unescape(
            self.client.get(reverse("hr_dashboard")).content.decode())
        for label in ("Payroll", "HR & Staff", "Attendance",
                      "Data Management", "HR Dashboard",
                      "Suggestions & Feedback", "Biometric Attendance",
                      "Imports / Exports"):
            self.assertIn(label, body, f"sidebar label missing: {label}")

    def test_school_code_lives_in_payment_settings(self):
        """School identity and subscription moved out of the sidebar and into
        Payment Settings, keeping the navigation rail focused on navigation."""
        dashboard = self.client.get(
            reverse("school_admin_dashboard")).content.decode()
        self.assertNotIn('id="sideCreds"', dashboard)
        self.assertNotIn('id="subChip"', dashboard)
        # Settings is a direct link, not a submenu toggle that swallows the
        # first click and only then opens Payment Settings.
        self.assertIn(
            f'href="{reverse('module_documentation:payment_settings')}"',
            dashboard,
        )
        self.assertNotIn("toggleSettingsSubmenu", dashboard)

        body = self.client.get(
            reverse("module_documentation:payment_settings")).content.decode()
        self.assertIn("School code", body)
        self.assertIn("Secret key", body)
        self.assertIn("SHA", body)
        self.assertIn('id="subChip"', body)
        self.assertIn('id="sideCreds"', body)

    def test_tuition_shell_has_logout_and_editable_profile(self):
        """The Tuition Room shell carries its own Logout button and a
        click-to-open profile menu that links to the School Admin's
        edit/upload page."""
        centre = School.objects.create(
            name="Session Centre", code="SEC", tenant_mode="tuition_only")
        admin = User.objects.create_user(
            username="session_admin", email="a@sec.test", password="x",
            role="admin")
        admin.school = centre
        admin.save()
        _fix_schooladmin(admin, centre)
        self.client.force_login(admin)

        body = self.client.get(reverse("tuition_dashboard")).content.decode()
        # sidebar logout (POST + CSRF) and the profile-menu logout
        self.assertEqual(body.count(f'action="{reverse("logout")}"'), 2)
        self.assertIn("csrfmiddlewaretoken", body)  # forms are CSRF-protected
        # profile → edit page (name, email and photo upload)
        self.assertIn(f'href="{reverse("edit_profile")}"', body)
        self.assertIn("Edit profile &amp; upload photo", body)
        self.assertIn('id="trUserMenu"', body)
        # compact card scale (KPIs and cards no longer eat the viewport)
        self.assertIn("min-height:74px", body)
        self.assertIn("font-size:1.4rem", body)

    def test_tuition_pages_keep_grouped_navigation(self):
        centre = School.objects.create(
            name="Nav Centre", code="NVC", tenant_mode="tuition_only")
        tutor_user = User.objects.create_user(
            username="nav_admin", email="n@nvc.test", password="x",
            role="admin")
        tutor_user.school = centre
        tutor_user.save()
        _fix_schooladmin(tutor_user, centre)
        self.client.force_login(tutor_user)

        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = html.unescape(resp.content.decode())
        for label in ("Overview", "Academic Operations", "People",
                      "Teaching & Learning", "Finance", "Communication",
                      "Resources", "Administration"):
            self.assertIn(f"tr-nav-label\">{label}", body, label)
        # every sidebar entry is a real route (no invented pages)
        for name in ("tuition_subjects", "tuition_sessions",
                     "tuition_timetable", "tuition_live", "tuition_students",
                     "tuition_teachers", "tuition_attendance",
                     "tuition_assessment", "tuition_finance",
                     "tuition_notifications_log", "tuition_library",
                     "tuition_admin_room", "tuition_analytics"):
            self.assertIn(f'href="{reverse(name)}"', body, name)


class CtuitionCompactKpiTests(TuitionBase):
    """Control Tower Tuition page uses the shared compact metric layout."""

    def test_compact_kpis_and_groups_render(self):
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("ct_tuition")).content.decode()
        self.assertIn("tuition-kpis", body)
        self.assertIn("Customers & entitlements", body)
        self.assertIn("Scale & renewals", body)
        self.assertIn('class="ct-kpi-grid"', body)
        self.assertIn('class="ct-kpi', body)


class DjangoCommentSyntaxTests(TestCase):
    """``{# ... #}`` comments must never span lines.

    Django's comment lexer matches ``{#...#}`` without ``DOTALL``, so a
    comment split across lines is not recognised at all and is emitted
    verbatim. Rendered just after ``</title>`` it ends up as text at the top
    of ``<body>``; because the shell sets ``body{display:flex}``, that stray
    text becomes an anonymous flex item and shoves the whole tuition shell
    sideways — the sidebar survives but the main content area goes blank and
    the raw ``{#`` is printed on screen.
    """

    def test_no_template_splits_a_comment_across_lines(self):
        root = Path(settings.BASE_DIR)
        offenders = []
        for path in sorted(root.rglob("*.html")):
            if {".venv", "node_modules", ".git"} & set(path.parts):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(text.splitlines(), 1):
                start = line.find("{#")
                if start == -1:
                    continue
                if "#}" not in line[start + 2:]:
                    offenders.append(f"{path.relative_to(root)}:{lineno}")
        self.assertEqual(
            offenders, [],
            "Django {# #} comments are single-line only; a multi-line one is "
            "rendered as literal text and breaks the page:\n  "
            + "\n  ".join(offenders))

    def test_tuition_shell_renders_no_raw_comment_markers(self):
        centre = School.objects.create(
            name="Comment Centre", code="CMT", tenant_mode="tuition_only")
        user = User.objects.create_user(
            username="cmt_admin", password="x", role="admin")
        user.school = centre
        user.save()
        _fix_schooladmin(user, centre)
        self.client.force_login(user)

        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertNotIn("{#", body,
                         "a Django comment leaked into the rendered page")
        # nothing but whitespace between <body> and the shell — a leaked
        # comment there becomes an anonymous flex item and shoves the whole
        # layout sideways
        body_open = re.search(r"<body[^>]*>", body)
        self.assertIsNotNone(body_open)
        between = body[body_open.end():].split("<aside", 1)[0]
        cleaned = re.sub(r"<!--.*?-->", "", between, flags=re.S)
        self.assertEqual(
            cleaned.strip(), "",
            f"stray content at the top of <body>: {cleaned.strip()[:120]!r}")
        # …and the main content area actually carries the dashboard
        self.assertIn("Today's sessions", body)
        self.assertIn("Quick Actions", body)
        self.assertIn("Finance summary", body)


class TemplateCommentIntegrityTests(TestCase):
    """No template may carry a `{# ... #}` comment across two lines.

    Django only recognises the comment when it opens and closes on one line;
    a wrapped one is emitted as literal text. That is how an internal note
    ended up printed in the group head-office top bar, so scan every template
    rather than only the pages with a test.
    """

    def test_template_comments_close_on_the_same_line(self):
        base = Path(settings.BASE_DIR)
        skip = {".venv", "staticfiles", "node_modules", "site-packages"}
        offenders = []
        for path in base.rglob("*.html"):
            if skip.intersection(path.parts):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for number, line in enumerate(text.splitlines(), 1):
                start = line.find("{#")
                while start != -1:
                    if "#}" not in line[start + 2:]:
                        offenders.append(
                            f"{path.relative_to(base)}:{number}: "
                            f"{line.strip()[:90]}")
                        break
                    start = line.find("{#", start + 2)
        self.assertEqual(
            offenders, [],
            "multi-line Django comments render to users as plain text:\n"
            + "\n".join(offenders))