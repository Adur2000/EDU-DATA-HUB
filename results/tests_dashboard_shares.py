"""Performance Level Distribution percentages (dashboard).

The bands must be shares of the TOTAL number of results, not of the student
count, and the rounded shares must add up to exactly 100%.
"""
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .models import School, User
from .templatetags.custom_tags import level_shares


class LevelSharesTests(SimpleTestCase):

    def test_shares_are_of_results_and_add_to_100(self):
        # 8 + 19 + 6 + 10 = 43 results (the reported bug divided by students
        # and printed 100%, 238%, 75%, 125%).
        shares = level_shares(
            [("Excellent", 8), ("Good", 19), ("Average", 6), ("Weak", 10)]
        )
        self.assertEqual(shares["total"], 43)
        self.assertEqual([r["pct"] for r in shares["rows"]], [19, 44, 14, 23])
        self.assertEqual(sum(r["pct"] for r in shares["rows"]), 100)

    def test_rounding_never_loses_a_point(self):
        shares = level_shares([("A", 1), ("B", 1), ("C", 1)])
        self.assertEqual(sum(r["pct"] for r in shares["rows"]), 100)
        self.assertEqual(sorted(r["pct"] for r in shares["rows"]), [33, 33, 34])

    def test_zero_results_has_no_bands(self):
        shares = level_shares(
            [("Excellent", 0), ("Good", 0), ("Average", 0), ("Weak", 0)]
        )
        self.assertEqual(shares, {"rows": [], "total": 0})

    def test_single_band_takes_the_whole_bar(self):
        shares = level_shares([("Excellent", 7)])
        self.assertEqual(shares["rows"][0]["pct"], 100)
        self.assertEqual(shares["rows"][0]["width"], 100)


class DashboardEmptyStateTests(TestCase):
    """A school with no results sees the empty state, never a division by zero."""

    def test_empty_distribution_does_not_render_percentages(self):
        school = School.objects.create(name="Empty Academy", code="EMP")
        admin = User.objects.create_user(
            username="empty_admin", email="e@emp.test", password="x", role="admin")
        admin.school = school
        admin.save()
        self.client.force_login(admin)

        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("No performance data yet", body)
        self.assertNotIn("Out of", body)
        self.assertNotIn("NaN%", body)
        self.assertNotIn("None%", body)
