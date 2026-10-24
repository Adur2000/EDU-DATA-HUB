"""Public footer (#contact) contact directory.

Social media links, company info and contact channels render from the
Control Tower singleton (System Settings > Global System Rules > Help
Reachout Settings). Blank fields must stay hidden, and a Control Tower
save must be visible on the public site immediately.
"""
from django.test import TestCase
from django.urls import reverse

from results.help_reachout import clear_help_reachout_cache
from results.models import HelpReachoutSettings


class PublicFooterReachoutTests(TestCase):
    def setUp(self):
        clear_help_reachout_cache()
        cfg = HelpReachoutSettings.load()
        cfg.company_name = "EduData Hub Ltd"
        cfg.company_email = "hello@edudatahub.test"
        cfg.support_email = "support@edudatahub.test"
        cfg.emergency_email = "urgent@edudatahub.test"
        cfg.phone_number = "+254700111222"
        cfg.whatsapp_number = "+254711222333"
        cfg.support_hours = "Mon-Fri, 8 AM to 6 PM EAT"
        cfg.physical_address = "Westlands, Nairobi"
        cfg.website_url = "https://edudatahub.test"
        cfg.facebook_url = "https://facebook.com/edudatahub"
        cfg.twitter_url = "https://twitter.com/edudatahub"
        cfg.instagram_url = "https://instagram.com/edudatahub"
        cfg.linkedin_url = "https://linkedin.com/company/edudatahub"
        cfg.youtube_url = "https://youtube.com/@edudatahub"
        cfg.save()
        clear_help_reachout_cache()

    def tearDown(self):
        # The singleton is memoised per process — reset so later test
        # classes start from a clean, empty directory again.
        clear_help_reachout_cache()

    def test_footer_shows_company_info_channels_and_socials(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        body = res.content.decode()

        # Company info
        self.assertIn("EduData Hub Ltd", body)
        self.assertIn("Westlands, Nairobi", body)
        self.assertIn("Mon-Fri, 8 AM to 6 PM EAT", body)

        # Contact channels — labelled the same way the Control Tower shows them
        self.assertIn("Support email:", body)
        self.assertIn("Company email:", body)
        self.assertIn("Emergency email:", body)
        self.assertIn("mailto:support@edudatahub.test", body)
        self.assertIn("mailto:hello@edudatahub.test", body)
        self.assertIn("mailto:urgent@edudatahub.test", body)
        self.assertIn("tel:+254700111222", body)
        # wa.me deep link with digits only
        self.assertIn("https://wa.me/254711222333", body)

        # Hours and address belong to the brand column ONLY — no duplicates
        # under "Get in touch".
        self.assertEqual(body.count("Westlands, Nairobi"), 1)
        self.assertEqual(body.count("Mon-Fri, 8 AM to 6 PM EAT"), 1)

        # Socials
        for url in ("https://facebook.com/edudatahub",
                    "https://twitter.com/edudatahub",
                    "https://instagram.com/edudatahub",
                    "https://linkedin.com/company/edudatahub",
                    "https://youtube.com/@edudatahub"):
            self.assertIn(url, body, url)
        self.assertIn('aria-label="Facebook"', body)
        self.assertIn('aria-label="YouTube"', body)

    def test_footer_hides_channels_that_were_not_configured(self):
        # Reset to the bare singleton: everything blank except defaults.
        cfg = HelpReachoutSettings.load()
        for field in ("company_email", "support_email", "emergency_email",
                      "phone_number", "whatsapp_number", "support_hours",
                      "physical_address", "website_url", "facebook_url",
                      "twitter_url", "instagram_url", "linkedin_url",
                      "youtube_url"):
            setattr(cfg, field, "")
        cfg.company_name = "EduData Hub"
        cfg.save()
        clear_help_reachout_cache()

        body = self.client.get("/").content.decode()
        self.assertNotIn('<div class="foot-social"', body)  # no empty social row
        self.assertNotIn('aria-label="Facebook"', body)      # no social icons
        # No wa.me link for the cleared number (the care widget may still
        # show the platform's default care line, which is unrelated).
        self.assertNotIn("wa.me/254711222333", body)
        self.assertNotIn("mailto:", body)                    # no empty email links

    def test_control_tower_save_appears_on_public_footer(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        ceo = User.objects.create_user(
            username="foot_ct_ceo", password="x", role="ceo")
        self.client.force_login(ceo)
        self.client.post(reverse("save_help_reachout"), {
            "company_name": "Updated Via Control Tower",
            "company_email": "new@edudatahub.test",
            "support_email": "help@edudatahub.test",
            "emergency_email": "",
            "phone_number": "+254722000111",
            "whatsapp_number": "+254722000222",
            "support_hours": "Sat, 9 AM to 1 PM",
            "physical_address": "Kilimani, Nairobi",
            "website_url": "",
            "facebook_url": "https://facebook.com/updated",
            "twitter_url": "",
            "instagram_url": "",
            "linkedin_url": "",
            "youtube_url": "",
        })
        self.client.logout()

        body = self.client.get("/").content.decode()
        self.assertIn("Updated Via Control Tower", body)
        self.assertIn("https://facebook.com/updated", body)
        self.assertIn("https://wa.me/254722000222", body)
        # Cleared channels disappear from the footer too
        self.assertNotIn("https://youtube.com/@edudatahub", body)
        self.assertNotIn("urgent@edudatahub.test", body)
