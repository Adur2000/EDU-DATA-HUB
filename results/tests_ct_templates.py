"""/control-tower/templates/ — Control Tower Excel template library.

The page lists every onboarding template (IMPORT_FORMATS) with its columns
and links to the existing ``data_import_template`` download endpoint, which
generates the .xlsx on the fly — nothing is stored. CEO / Super Admin only
(same ``control_tower_required`` guard as the Executive Report).
"""
import io

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.importers import IMPORT_FORMATS
from results.models import School

User = get_user_model()


class CTTemplatesPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ceo = User.objects.create_user(
            username="tpl_ceo", password="x", role="ceo")
        cls.school = School.objects.create(name="Tpl Academy", code="TPL1")
        cls.admin = User.objects.create_user(
            username="tpl_admin", password="x", role="admin",
            school=cls.school)
        # Some Control Tower pages (dashboard, schools, add_user) also gate
        # on superuser / an attached school — the sidebar sweep needs an
        # identity that renders every page.
        cls.root = User.objects.create_superuser(
            username="tpl_root", password="x")

    def test_ceo_sees_every_template_with_its_variables(self):
        self.client.force_login(self.ceo)
        res = self.client.get(reverse("ct_templates"))
        self.assertEqual(res.status_code, 200)
        body = res.content.decode()
        for key, fmt in IMPORT_FORMATS.items():
            # Card for the format …
            self.assertIn(fmt["label"], body, key)
            # … every column/variable shown …
            for c in fmt["columns"]:
                self.assertIn(c["name"], body, f"{key}: {c['name']}")
            # … and a download link to the live generator.
            self.assertIn(reverse("data_import_template", args=[key]), body)

    def test_sidebar_button_sits_below_executive_report(self):
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("ceo_pdf_report")).content.decode()
        i_exec = body.index("Executive Report")
        i_tpl = body.index(reverse("ct_templates"))
        self.assertGreater(i_tpl, i_exec,
                           "Templates must appear below Executive Report")

    def test_every_control_tower_sidebar_has_templates_button(self):
        """Most Control Tower pages carry their own inline copy of the
        sidebar instead of the shared partial — the Templates button must
        exist below Executive Report on each of them too, otherwise it is
        invisible on the pages users actually land on (the dashboard)."""
        self.client.force_login(self.root)
        for name in ("ceo_dashboard", "schools", "finance", "reports",
                     "ceo_school_control", "settings", "activity_log",
                     "add_school", "add_user"):
            with self.subTest(page=name):
                body = self.client.get(reverse(name)).content.decode()
                i_exec = body.index("Executive Report")
                i_tpl = body.index(reverse("ct_templates"))
                self.assertGreater(
                    i_tpl, i_exec,
                    f"{name}: Templates must sit below Executive Report")

    def test_anonymous_redirected_to_login(self):
        res = self.client.get(reverse("ct_templates"))
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login/", res["Location"])

    def test_school_admin_bounced_to_dashboard(self):
        self.client.force_login(self.admin)
        res = self.client.get(reverse("ct_templates"))
        self.assertEqual(res.status_code, 302)
        self.assertNotIn("templates", res["Location"])

    def test_school_admin_templates_page_and_sidebar_link(self):
        self.client.force_login(self.admin)
        res = self.client.get(reverse("school_admin_templates"))
        self.assertEqual(res.status_code, 200)
        body = res.content.decode()
        for key, fmt in IMPORT_FORMATS.items():
            self.assertIn(fmt["label"], body, key)
            self.assertIn(reverse("data_import_template", args=[key]), body)
        dashboard = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn(reverse("school_admin_templates"), dashboard)
        self.assertIn("Upload Templates", dashboard)

    def test_download_streams_generated_xlsx_matching_importer(self):
        """Downloads are generated on demand and carry exactly the headers
        ``import_workbook`` validates against — no stored binary files."""
        self.client.force_login(self.ceo)
        res = self.client.get(
            reverse("data_import_template", args=["students"]))
        self.assertEqual(res.status_code, 200)
        self.assertIn("spreadsheetml", res["Content-Type"])
        self.assertTrue(res.content.startswith(b"PK"))  # valid xlsx/zip
        self.assertIn("template_students.xlsx", res["Content-Disposition"])
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(res.content))
        headers = [c.value for c in wb.active[1]]
        self.assertEqual(
            headers,
            [c["name"] for c in IMPORT_FORMATS["students"]["columns"]])

    def test_unknown_template_404(self):
        self.client.force_login(self.ceo)
        res = self.client.get(
            reverse("data_import_template", args=["nope"]))
        self.assertEqual(res.status_code, 404)

    def test_every_template_downloads_with_valid_sheet_title(self):
        r"""Excel forbids / \ ? * [ ] : in sheet titles — labels like
        "Fees / Payments" and "Results / Marks" used to raise ValueError
        at /import/template/fees/. Every format must download cleanly."""
        self.client.force_login(self.ceo)
        from openpyxl import load_workbook
        for key in IMPORT_FORMATS:
            res = self.client.get(reverse("data_import_template", args=[key]))
            self.assertEqual(res.status_code, 200, key)
            wb = load_workbook(io.BytesIO(res.content))
            title = wb.active.title
            self.assertFalse(
                set(title) & set(":\\/?*[]"),
                f"{key}: invalid sheet title {title!r}")
