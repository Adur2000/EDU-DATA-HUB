"""Customer Care WhatsApp widget — number resolution, Control Tower editing,
and the floating widgets on the public website and the system.

The customer-care number is a single ``HelpReachoutSettings`` singleton:
the Control Tower edits it (System Settings → Help Reachout, or the
Communication dashboard card) and every surface — public site widget,
system widget, help page — reads the same row, falling back to the
platform default (+254745300566) when it has never been set.
"""
import hashlib
import hmac

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from results.help_reachout import (
    DEFAULT_CUSTOMER_CARE_WHATSAPP,
    clear_help_reachout_cache,
    customer_care_wa_link,
    customer_care_whatsapp,
)
from results.models import HelpReachoutSettings, School

User = get_user_model()


class CustomerCareNumberTests(TestCase):
    """The effective number: CT setting when set, platform default otherwise."""

    def setUp(self):
        cache.clear()
        clear_help_reachout_cache()
        HelpReachoutSettings.load()

    def tearDown(self):
        clear_help_reachout_cache()

    def test_default_number_is_the_platform_care_line(self):
        self.assertEqual(DEFAULT_CUSTOMER_CARE_WHATSAPP, "+254745300566")
        self.assertEqual(customer_care_whatsapp(), "+254745300566")

    def test_configured_number_wins_over_default(self):
        cfg = HelpReachoutSettings.load()
        cfg.whatsapp_number = "+254711000222"
        cfg.save()
        clear_help_reachout_cache()
        self.assertEqual(customer_care_whatsapp(), "+254711000222")

    def test_wa_link_strips_formatting(self):
        cfg = HelpReachoutSettings.load()
        cfg.whatsapp_number = "+254 700 111 222"
        cfg.save()
        clear_help_reachout_cache()
        self.assertEqual(customer_care_wa_link(), "https://wa.me/254700111222")

    def test_wa_link_for_default_number(self):
        self.assertEqual(
            customer_care_wa_link(), "https://wa.me/254745300566"
        )


class CustomerCareSettingsEndpointTests(TestCase):
    """Control Tower Communication dashboard can change the care number."""

    def setUp(self):
        cache.clear()
        clear_help_reachout_cache()
        self.school = School.objects.create(name="Care Academy", code="CWA")
        self.ceo = User.objects.create_superuser(
            username="cc_ceo", email="cc@ceo.test", password="x", role="ceo"
        )
        self.admin = User.objects.create_user(
            username="cc_admin", email="cc@admin.test", password="x", role="admin"
        )
        self.admin.school = self.school
        self.admin.save()
        HelpReachoutSettings.load()

    def tearDown(self):
        clear_help_reachout_cache()

    def test_ceo_can_set_the_number(self):
        self.client.force_login(self.ceo)
        resp = self.client.post(
            reverse("module_communication:wa_customer_care_settings"),
            {"whatsapp_number": "0745300566"},
        )
        self.assertRedirects(resp, reverse("module_communication:ceo_dashboard"))
        # Local-format input is normalised to international E.164 display form
        self.assertEqual(
            HelpReachoutSettings.load().whatsapp_number, "+254745300566"
        )
        self.assertEqual(customer_care_whatsapp(), "+254745300566")

    def test_ceo_can_clear_the_number_back_to_default(self):
        cfg = HelpReachoutSettings.load()
        cfg.whatsapp_number = "+254711000222"
        cfg.save()
        clear_help_reachout_cache()

        self.client.force_login(self.ceo)
        self.client.post(
            reverse("module_communication:wa_customer_care_settings"),
            {"whatsapp_number": ""},
        )
        self.assertEqual(HelpReachoutSettings.load().whatsapp_number, "")
        self.assertEqual(customer_care_whatsapp(), DEFAULT_CUSTOMER_CARE_WHATSAPP)

    def test_school_admin_cannot_change_it(self):
        cfg = HelpReachoutSettings.load()
        cfg.whatsapp_number = "+254711000222"
        cfg.save()
        clear_help_reachout_cache()

        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("module_communication:wa_customer_care_settings"),
            {"whatsapp_number": "0000000000"},
        )
        # Redirected away, value untouched
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            HelpReachoutSettings.load().whatsapp_number, "+254711000222"
        )

    def test_anonymous_redirected_to_login(self):
        resp = self.client.post(
            reverse("module_communication:wa_customer_care_settings"),
            {"whatsapp_number": "0745300566"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])
        self.assertEqual(HelpReachoutSettings.load().whatsapp_number, "")

    def test_school_less_ceo_is_not_offered_bulk_sms(self):
        """Compose SMS needs a school; the link only bounced the CEO back."""
        self.client.force_login(self.ceo)
        body = self.client.get(
            reverse("module_communication:ceo_dashboard")
        ).content.decode()
        self.assertNotIn(reverse("module_sms:compose"), body)

    def test_school_admin_still_sees_bulk_sms(self):
        self.client.force_login(self.admin)
        body = self.client.get(
            reverse("module_communication:dashboard")
        ).content.decode()
        self.assertIn(reverse("module_sms:compose"), body)

    def test_ceo_dashboard_renders_the_editor(self):
        self.client.force_login(self.ceo)
        body = self.client.get(
            reverse("module_communication:ceo_dashboard")
        ).content.decode()
        self.assertIn(
            reverse("module_communication:wa_customer_care_settings"), body
        )
        self.assertIn("Customer Care WhatsApp", body)
        self.assertIn('name="whatsapp_number"', body)


class CustomerCareWidgetSurfacesTests(TestCase):
    """The wa.me deep link shows on the public site and the system widget."""

    def setUp(self):
        cache.clear()
        clear_help_reachout_cache()
        self.school = School.objects.create(name="Widget Academy", code="WGA")
        HelpReachoutSettings.load()

    def tearDown(self):
        clear_help_reachout_cache()

    def test_public_site_opens_wa_me_chat_with_default_number(self):
        body = self.client.get("/").content.decode()
        self.assertIn("https://wa.me/254745300566", body)
        self.assertIn("Customer Care", body)
        # Template documentation must never leak as rendered page text
        # (Django {# #} comments cannot span lines — {% comment %} is required).
        self.assertNotIn("Floating Customer Care widget", body)
        self.assertNotIn("{% comment %}", body)
        self.assertNotIn("{#", body)

    def test_public_site_uses_configured_number(self):
        cfg = HelpReachoutSettings.load()
        cfg.whatsapp_number = "+254711999888"
        cfg.save()
        clear_help_reachout_cache()
        body = self.client.get("/").content.decode()
        self.assertIn("https://wa.me/254711999888", body)
        self.assertNotIn("https://wa.me/254745300566", body)

    def test_system_widget_offers_whatsapp_chat_to_signed_in_users(self):
        teacher = User.objects.create_user(
            username="cc_teacher", email="cc@t.test", password="x", role="teacher"
        )
        teacher.school = self.school
        teacher.save()
        self.client.force_login(teacher)
        body = self.client.get(reverse("help_support")).content.decode()
        # The floating widget renders a direct WhatsApp chat card
        self.assertIn("waWidget", body)
        self.assertIn("WhatsApp Chat", body)
        self.assertIn("https://wa.me/254745300566", body)

    def test_school_admin_sees_the_number_on_their_widget(self):
        cfg = HelpReachoutSettings.load()
        cfg.whatsapp_number = "+254733222111"
        cfg.save()
        clear_help_reachout_cache()

        admin = User.objects.create_user(
            username="cc_wadmin", email="cc@wa.test", password="x", role="admin"
        )
        admin.school = self.school
        admin.save()
        self.client.force_login(admin)
        body = self.client.get(reverse("help_support")).content.decode()
        self.assertIn("https://wa.me/254733222111", body)


class VisitWebsiteButtonTests(TestCase):
    """A tiny 'Visit Website' shortcut back to the public site, rendered as a
    transparent floating chip right next to the WhatsApp customer-care FAB on
    every logged-in dashboard shell (portal_base for teacher/parent/student,
    base.html user-bar pages for admin/CEO)."""

    def setUp(self):
        cache.clear()
        clear_help_reachout_cache()
        self.school = School.objects.create(name="Visit Academy", code="VWA")

    def tearDown(self):
        clear_help_reachout_cache()

    def _role_user(self, username, role):
        user = User.objects.create_user(
            username=username, email=f"{username}@t.test", password="x", role=role
        )
        user.school = self.school
        user.save()
        return user

    def test_portal_roles_get_visit_website_button(self):
        from results.models import SchoolClass, Student, Stream

        # The student portal redirects away unless a Student profile is linked.
        stream = Stream.objects.create(school=self.school, name="Blue")
        klass = SchoolClass.objects.create(name="Grade 7", stream=stream,
                                           school=self.school)

        cases = [
            ("teacher", "teacher_dashboard"),
            ("parent", "parent_dashboard"),
            ("student", "student_dashboard"),
        ]
        for role, url in cases:
            user = self._role_user(f"vw_{role}", role)
            if role == "student":
                Student.objects.create(school=self.school, student_id="VWA/S1",
                                       name="Visit Student", student_class=klass,
                                       user=user)
            self.client.force_login(user)
            resp = self.client.get(reverse(url))
            self.assertEqual(resp.status_code, 200,
                             f"{role} dashboard did not render")
            body = resp.content.decode()
            self.assertIn("Visit Website", body, f"{role} dashboard missing the button")
            self.assertIn('id="waVisitSite"', body, role)
            # Moved out of the header into the floating widget stack.
            self.assertNotIn('class="p-navbtn p-visit"', body, role)

    def test_admin_pages_get_visit_website_button(self):
        self._role_user("vw_admin", "admin")
        self.client.force_login(User.objects.get(username="vw_admin"))
        body = self.client.get(reverse("help_support")).content.decode()
        self.assertIn("Visit Website", body)
        self.assertIn('id="waVisitSite"', body)
        # No more header button at the top-right of base.html.
        self.assertNotIn('class="visit-web-btn"', body)

    def test_button_opens_the_public_site_in_a_new_tab(self):
        self._role_user("vw_admin2", "admin")
        self.client.force_login(User.objects.get(username="vw_admin2"))
        body = self.client.get(reverse("help_support")).content.decode()
        # School-facing roles go to the public homepage in a new tab.
        self.assertIn('id="waVisitSite" href="/" target="_blank" rel="noopener"', body)

    def test_ceo_chip_links_to_control_tower(self):
        self._role_user("vw_ceo", "ceo")
        self.client.force_login(User.objects.get(username="vw_ceo"))
        body = self.client.get(reverse("help_support")).content.decode()
        self.assertIn('id="waVisitSite" href="/ct/" target="_blank" rel="noopener"', body)


class WaWebhookSignatureTests(TestCase):
    """Meta signs every webhook POST with the app secret
    (X-Hub-Signature-256 = HMAC-SHA256 of the raw body). With
    WHATSAPP_APP_SECRET configured, unsigned/forged payloads are rejected;
    without it the legacy open behaviour is preserved so the integration
    never breaks before the key is set."""

    def setUp(self):
        self.url = reverse("module_communication:wa_webhook")
        self.body = b'{"entry": []}'

    @staticmethod
    def _sign(body, secret):
        digest = hmac.new(secret.encode("utf-8"), body,
                          hashlib.sha256).hexdigest()
        return f"sha256={digest}"

    def _post(self, body=None, signature=None):
        body = self.body if body is None else body
        headers = {"HTTP_X_HUB_SIGNATURE_256": signature} if signature else {}
        return self.client.post(self.url, body,
                                content_type="application/json", **headers)

    def test_unsigned_accepted_when_secret_is_not_configured(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True})

    @override_settings(WHATSAPP_APP_SECRET="meta-app-secret")
    def test_missing_signature_rejected_when_secret_configured(self):
        self.assertEqual(self._post().status_code, 403)

    @override_settings(WHATSAPP_APP_SECRET="meta-app-secret")
    def test_wrong_signature_rejected(self):
        self.assertEqual(
            self._post(signature="sha256=" + "0" * 64).status_code, 403)

    @override_settings(WHATSAPP_APP_SECRET="meta-app-secret")
    def test_valid_signature_accepted(self):
        resp = self._post(signature=self._sign(self.body, "meta-app-secret"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True})
