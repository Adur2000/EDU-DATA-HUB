"""Browser test for the Daily Word input.

The play page polls its panel every 2.5 seconds. That refresh once replaced
the panel while a member was typing a guess, and the letters vanished. This
test drives a real headless browser at a 390 px phone width, types a full
word one letter at a time across a poll, and checks that every letter is
still there.

It is skipped when Playwright or its Chromium is not installed, so the
normal suite still runs on a machine without a browser.
"""
import importlib.util
import unittest

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse

from results.models import School, User

HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None
PHONE = {"width": 390, "height": 844}
PASSWORD = "Browser#12345"


@unittest.skipUnless(HAS_PLAYWRIGHT, "playwright is not installed")
class DailyWordTypingTests(StaticLiveServerTestCase):
    """Typing a guess keeps every letter, even while the panel polls."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from playwright.sync_api import sync_playwright

        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch()
        except Exception as error:  # no browser binary or missing libraries
            cls.playwright.stop()
            raise unittest.SkipTest(f"chromium cannot start: {error}")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def setUp(self):
        self.school = School.objects.create(name="Browser School")
        self.teacher = User.objects.create_user(
            username="browser_teacher", password=PASSWORD, role="teacher",
            school=self.school)
        self.context = self.browser.new_context(viewport=PHONE)
        self.page = self.context.new_page()

    def tearDown(self):
        self.context.close()

    def _sign_in(self):
        self.page.goto(self.live_server_url + reverse("login"))
        self.page.fill("#id_username", "browser_teacher")
        self.page.fill("#id_password", PASSWORD)
        with self.page.expect_navigation():
            self.page.click("button[type=submit], input[type=submit]")

    def test_a_typed_guess_survives_the_live_refresh(self):
        self._sign_in()
        self.page.goto(self.live_server_url + reverse("funzone:daily_word"))
        self.page.wait_for_selector("#fz-guess", state="visible")

        # One letter every 650 ms: a full word takes longer than one poll.
        for letter in "apple":
            self.page.type("#fz-guess", letter)
            self.page.wait_for_timeout(650)
        self.assertEqual(self.page.input_value("#fz-guess"), "apple")

        # One more poll must not touch the letters or the focus.
        self.page.wait_for_timeout(3000)
        self.assertEqual(self.page.input_value("#fz-guess"), "apple")
        self.assertEqual(
            self.page.evaluate("document.activeElement && document.activeElement.id"),
            "fz-guess")

    def test_the_guess_reaches_the_server(self):
        self._sign_in()
        self.page.goto(self.live_server_url + reverse("funzone:daily_word"))
        self.page.wait_for_selector("#fz-guess", state="visible")
        self.page.fill("#fz-guess", "apple")
        with self.page.expect_navigation():
            self.page.click(".fz-word-form button[type=submit]")
        self.assertEqual(self.page.input_value("#fz-guess"), "")
        self.assertTrue(self.page.locator(".fz-tile").first.is_visible())
