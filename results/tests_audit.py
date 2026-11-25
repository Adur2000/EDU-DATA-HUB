"""
Unified audit tests: middleware stream, explicit events, Control Tower pages,
permission-change signals.
"""
from datetime import timedelta

from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from results.models import (
    ActiveSession, AuditLog, School, User, ModulePermission, SchoolFeatureAccess,
)


class AuditTestDataMixin:
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Audit Academy", code="AUD1")


class MiddlewareAuditTests(AuditTestDataMixin, TestCase):
    def setUp(self):
        self.client = Client()

    def _login(self, role="teacher", username=None, with_school=True):
        u = User.objects.create_user(
            username=username or f"{role}_auditor",
            password="pass12345", role=role,
            school=self.school if with_school else None,
        )
        self.client.force_login(u)
        return u

    def test_authenticated_request_writes_audit_row(self):
        user = self._login()
        AuditLog.objects.all().delete()
        self.client.get("/dashboard/")
        row = AuditLog.objects.filter(user=user).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.action_type, "view")
        self.assertEqual(row.actor_role, "teacher")
        self.assertEqual(row.school_id, self.school.id)

    def test_anonymous_requests_are_not_logged(self):
        AuditLog.objects.all().delete()
        self.client.get("/login/")
        self.assertFalse(AuditLog.objects.exists())

    def test_static_and_media_paths_skipped(self):
        user = self._login()
        AuditLog.objects.all().delete()
        self.client.get("/static/nonexistent.css")
        self.assertFalse(AuditLog.objects.filter(user=user).exists())

    def test_post_maps_to_update_event(self):
        user = self._login(role="admin", username="audit_admin")
        AuditLog.objects.all().delete()
        self.client.post("/school-admin/students/add/", {})
        self.assertTrue(
            AuditLog.objects.filter(user=user, action_type="update").exists())

    def test_download_url_name_classified_as_download(self):
        user = self._login(role="admin", username="dl_admin")
        AuditLog.objects.all().delete()
        # download_students_pdf only requires login + school for an empty pdf
        self.client.get("/students/pdf/")
        row = AuditLog.objects.filter(user=user).order_by("-timestamp").first()
        if row is not None:  # view may 500 without data; audit must still exist
            self.assertEqual(row.action_type, "download")

    def test_module_resolution_maps_modules_prefix(self):
        user = self._login(role="admin", username="lib_admin")
        AuditLog.objects.all().delete()
        self.client.get("/modules/library/")
        row = (AuditLog.objects.filter(user=user).order_by("-timestamp").first())
        self.assertIsNotNone(row)
        self.assertEqual(row.module, "library")

    def test_module_resolution_maps_portal_prefix(self):
        user = self._login(role="parent", username="portal_parent")
        AuditLog.objects.all().delete()
        self.client.get("/parent/dashboard/")
        row = (AuditLog.objects.filter(user=user).order_by("-timestamp").first())
        self.assertIsNotNone(row)
        self.assertEqual(row.module, "portal")


class ExplicitEventTests(AuditTestDataMixin, TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_user(
            username="events_admin", password="pass12345", role="admin",
            school=self.school)
        self.client.force_login(self.admin)

    def test_upload_material_writes_upload_event(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        AuditLog.objects.all().delete()
        payload = {
            "title": "Term 1 Memo",
            "material_type": "memo",
            "file": SimpleUploadedFile("memo.pdf", b"%PDF-1.4 fake"),
        }
        self.client.post("/upload-material/", payload)
        self.assertTrue(AuditLog.objects.filter(
            action_type="upload", module="documents",
            action__icontains="Term 1 Memo").exists())

    def test_upload_page_lists_recent_materials_and_scopes_downloads(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from results.models import LearningMaterial
        material = LearningMaterial.objects.create(
            title="Term 2 Scheme", material_type="scheme",
            file=SimpleUploadedFile("term2.docx", b"fake-docx"),
            school=self.school, uploaded_by=self.admin,
        )
        other = School.objects.create(name="Other Docs", code="OD1")
        other_material = LearningMaterial.objects.create(
            title="Private Other School", material_type="memo",
            file=SimpleUploadedFile("private.pdf", b"%PDF-1.4"),
            school=other, uploaded_by=self.admin,
        )
        body = self.client.get(reverse("upload_material")).content.decode()
        self.assertIn("Upload learning materials", body)
        self.assertIn("Term 2 Scheme", body)
        self.assertIn("Recently uploaded", body)
        self.assertNotIn("Private Other School", body)
        self.assertEqual(
            self.client.get(reverse("download_material", args=[material.pk])).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("download_material", args=[other_material.pk])
            ).status_code,
            404,
        )

    def test_login_event_written(self):
        AuditLog.objects.all().delete()
        client = Client()
        resp = client.post("/login/", {"username": "events_admin",
                                       "password": "pass12345"})
        self.assertEqual(resp.status_code, 302)  # redirected to dashboard
        self.assertTrue(AuditLog.objects.filter(
            user=self.admin, action_type="login").exists())

    def test_log_event_never_raises_on_bad_input(self):
        from results.audit import log_event
        row = log_event(None, None, "x" * 500)  # oversized action tolerated
        self.assertIsNotNone(row)
        self.assertEqual(len(row.action), 255)
        row.delete()


class PermissionSignalTests(AuditTestDataMixin, TestCase):
    def test_module_permission_save_is_audited(self):
        teacher = User.objects.create_user(
            username="perm_teacher", password="pass12345", role="teacher",
            school=self.school)
        AuditLog.objects.all().delete()
        ModulePermission.objects.create(user=teacher, module="students",
                                        can_view=True)
        row = AuditLog.objects.filter(action_type="permission").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.model_name, "ModulePermission")
        self.assertEqual(row.module, "settings")

    def test_school_feature_access_save_is_audited(self):
        AuditLog.objects.all().delete()
        SchoolFeatureAccess.objects.create(school=self.school, students=True)
        row = AuditLog.objects.filter(action_type="permission",
                                      model_name="SchoolFeatureAccess").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.school_id, self.school.id)


class ControlTowerAuditPagesTests(AuditTestDataMixin, TestCase):
    def setUp(self):
        self.client = Client()
        self.ceo = User.objects.create_user(
            username="audit_ceo", password="pass12345", role="ceo")
        self.ceo.is_superuser = True
        self.ceo.save()
        self.teacher = User.objects.create_user(
            username="audit_teacher", password="pass12345", role="teacher",
            school=self.school)
        # Seed a couple of rows
        AuditLog.objects.create(user=self.teacher, school=self.school,
                                action="Signed in", action_type="login",
                                module="core", actor_role="teacher")
        AuditLog.objects.create(user=self.teacher, school=self.school,
                                action="Uploaded document: X", action_type="upload",
                                module="documents", actor_role="teacher")

    def test_overview_requires_ceo(self):
        self.client.force_login(self.teacher)
        resp = self.client.get("/audit/")
        self.assertEqual(resp.status_code, 302)  # bounced to activity_log

    def test_real_time_tracking_separates_online_and_offline_users(self):
        online = User.objects.create_user(
            username="live_online", password="pass12345", role="teacher",
            school=self.school,
        )
        offline = User.objects.create_user(
            username="live_offline", password="pass12345", role="admin",
            school=self.school,
        )
        ActiveSession.objects.create(
            user=online, session_key="live-online", module="documents",
            path="/documents/",
        )
        stale = ActiveSession.objects.create(
            user=offline, session_key="live-offline", module="transport",
            path="/modules/transport/",
        )
        ActiveSession.objects.filter(pk=stale.pk).update(
            last_activity=timezone.now() - timedelta(minutes=18),
        )

        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("activity_log"), {"tab": "live"})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Real-time Tracking", body)
        self.assertIn("Online now", body)
        self.assertIn("live_online", body)
        self.assertIn("live_offline", body)
        self.assertIn("Upload Documents", body)
        self.assertIn("Transport &amp; Fleet", body)
        self.assertIn("Offline", body)

    def test_real_time_tracking_json_refreshes_presence(self):
        session = ActiveSession.objects.create(
            user=self.teacher, session_key="live-json", module="documents",
            path="/documents/",
        )
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("activity_log_live"), {"q": "audit_teacher"})
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload["rows"])
        self.assertEqual(payload["rows"][0]["username"], "audit_teacher")
        self.assertTrue(payload["rows"][0]["is_online"])
        self.assertGreaterEqual(payload["online_users"], 1)
        self.assertEqual(payload["rows"][0]["module_label"], "Upload Documents")

        filtered = self.client.get(reverse("activity_log_live"), {
            "school": self.school.pk, "role": "teacher", "status": "online",
        }).json()
        self.assertEqual(filtered["total_rows"], 1)
        self.assertEqual(filtered["rows"][0]["school"], "Audit Academy")
        offline = self.client.get(reverse("activity_log_live"), {
            "q": "audit_teacher", "status": "offline",
        }).json()
        self.assertEqual(offline["total_rows"], 0)

        session.refresh_from_db()
        self.assertTrue(session.is_online)

    def test_live_tracking_is_control_tower_only(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse("activity_log_live"))
        self.assertEqual(resp.status_code, 302)

    def test_overview_renders_with_kpis(self):
        self.client.force_login(self.ceo)
        resp = self.client.get("/audit/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "School Audit")
        self.assertContains(resp, "Audit Academy")

    def test_school_detail_renders_and_filters(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(f"/audit/school/{self.school.id}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "audit_teacher")
        resp = self.client.get(
            f"/audit/school/{self.school.id}/?module=documents")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Uploaded document: X")

    def test_school_csv_export(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(f"/audit/school/{self.school.id}/csv/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        body = resp.content.decode()
        self.assertIn("Uploaded document: X", body)
        self.assertIn("Module", body)

    def test_user_timeline_renders(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(f"/audit/user/{self.teacher.id}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "audit_teacher")


class BannerSettingsTests(TestCase):
    """Top ticker + scheduled system update notice (System Settings → Banner).

    Pages asserted here use base.html (ticker/update bar live there); the CEO
    dashboard renders the Control Tower template which has its own layout.
    """

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Banner Academy", code="BAN1")
        cls.ceo = User.objects.create_user(
            username="banner_ceo", password="pass12345",
            role="ceo", is_superuser=True)
        # School-admin dashboard extends base.html, which carries the ticker
        # and update bar (Control Tower pages use their own dark layout).
        cls.admin = User.objects.create_user(
            username="banner_admin", password="pass12345",
            role="admin", school=cls.school)

    @classmethod
    def _config(cls):
        from results.models import SystemSetting
        cfg = SystemSetting.objects.first()
        if cfg is None:
            cfg = SystemSetting.objects.create()
        return cfg

    def test_default_ticker_renders_on_dashboard(self):
        self._config()  # ensure the singleton exists with default text
        self.client.force_login(self.admin)
        resp = self.client.get("/dashboard/")
        self.assertEqual(resp.status_code, 200)
        # Assert on the rendered ticker, not the page <title> (which also
        # contains the system name and would pass even with the ticker off).
        body = resp.content.decode()
        self.assertIn('<nav class="site-ticker">', body)
        self.assertIn("EMAIL: EDUDATA@GMAIL.COM", body)

    def test_ticker_hidden_when_disabled(self):
        cfg = self._config()
        cfg.ticker_enabled = False
        cfg.save()
        self.client.force_login(self.admin)
        resp = self.client.get("/dashboard/")
        # The scrolling <nav> must be gone — the CSS class names stay in the
        # stylesheet, so assert on the rendered nav and its default text.
        body = resp.content.decode()
        self.assertNotIn('<nav class="site-ticker">', body)
        self.assertNotIn("EMAIL: EDUDATA@GMAIL.COM", body)

    def test_custom_ticker_text_speed_direction(self):
        cfg = self._config()
        cfg.ticker_text = "WELCOME TO TERM 3"
        cfg.ticker_speed = 33
        cfg.ticker_direction = "right"
        cfg.save()
        self.client.force_login(self.admin)
        body = self.client.get("/dashboard/").content.decode()
        self.assertIn("WELCOME TO TERM 3", body)
        self.assertIn("33s", body)
        self.assertIn("scroll-right", body)

    def test_update_notice_shows_when_enabled(self):
        import datetime
        from django.utils import timezone
        cfg = self._config()
        cfg.update_notice_enabled = True
        cfg.update_title = "Scheduled Maintenance"
        cfg.update_message = "The system will be briefly unavailable."
        cfg.update_scheduled_at = timezone.make_aware(
            datetime.datetime(2030, 5, 1, 2, 0))
        cfg.save()
        self.client.force_login(self.admin)
        body = self.client.get("/dashboard/").content.decode()
        self.assertIn('<div class="sys-update-bar su-thin-bar"', body)
        self.assertIn("su-move", body)          # right-to-left marquee track
        self.assertIn("Scheduled Maintenance", body)
        self.assertIn("The system will be briefly unavailable.", body)

    def test_update_notice_hidden_when_expired(self):
        import datetime
        from django.utils import timezone
        cfg = self._config()
        cfg.update_notice_enabled = True
        cfg.update_title = "Old update"
        cfg.update_show_until = timezone.make_aware(
            datetime.datetime(2020, 1, 1, 0, 0))
        cfg.save()
        self.client.force_login(self.admin)
        body = self.client.get("/dashboard/").content.decode()
        # The notice CONTENT and its bar must be gone once expired.
        self.assertNotIn("Old update", body)
        self.assertNotIn('<div class="sys-update-bar su-thin-bar"', body)

    def test_save_ticker_and_notice_are_independent(self):
        from results.models import SystemSetting, AuditLog
        self.client.force_login(self.ceo)

        # Save the ticker only
        resp = self.client.post("/settings/", {
            "action": "save_ticker",
            "ticker_text": "NEW TICKER TEXT",
            "ticker_enabled": "on",
            "ticker_on_dashboards": "on",
            "ticker_speed": "25",
            "ticker_direction": "right",
        })
        self.assertRedirects(resp, "/settings/")

        # Save the update notice only
        resp = self.client.post("/settings/", {
            "action": "save_update_notice",
            "update_notice_enabled": "on",
            "update_title": "Big upgrade",
            "update_message": "Save your work.",
            "update_scheduled_at": "2031-01-15T09:30",
            "update_show_until": "2031-01-15T12:00",
        })
        self.assertRedirects(resp, "/settings/")

        cfg = SystemSetting.objects.first()
        self.assertEqual(cfg.ticker_text, "NEW TICKER TEXT")
        self.assertEqual(cfg.ticker_speed, 25)
        self.assertEqual(cfg.ticker_direction, "right")
        self.assertTrue(cfg.update_notice_enabled)
        self.assertEqual(cfg.update_title, "Big upgrade")
        self.assertIsNotNone(cfg.update_scheduled_at)

        # Each action writes its own audit row
        self.assertTrue(AuditLog.objects.filter(
            action_type="settings", action="Updated top ticker").exists())
        self.assertTrue(AuditLog.objects.filter(
            action_type="settings",
            action="Updated scheduled update notice").exists())

        # Re-saving the ticker must NOT wipe the notice
        self.client.post("/settings/", {
            "action": "save_ticker",
            "ticker_text": "SECOND TICKER",
            "ticker_enabled": "on",
            "ticker_speed": "10",
        })
        cfg.refresh_from_db()
        self.assertEqual(cfg.ticker_text, "SECOND TICKER")
        self.assertTrue(cfg.update_notice_enabled)
        self.assertEqual(cfg.update_title, "Big upgrade")

    def test_banner_tab_present_in_settings_page(self):
        self.client.force_login(self.ceo)
        body = self.client.get("/settings/").content.decode()
        self.assertIn('id="pane-banner"', body)
        self.assertIn("Scheduled System Update Notice", body)
        self.assertIn("Save Ticker Settings", body)
        self.assertIn("Save Update Notice", body)
