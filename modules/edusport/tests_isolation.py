"""EduSport tenant isolation.

A second school that activates its own EduSport workspace must never see the
first school's teams, matches or audit trail — neither on a list page nor by
typing an id into a URL.
"""
from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from modules.sports.models import Match, SportTeam
from results.models import School, SchoolSubscription

from .models import SportsOrganisationAuditLog, SportsOrganisationSchoolLink

User = get_user_model()


def _paid(school):
    SchoolSubscription.objects.update_or_create(
        school=school,
        defaults={
            "plan_type": "paid",
            "is_active": True,
            "end_date": timezone.localdate() + timedelta(days=30),
        },
    )


def _fix_schooladmin(user, school):
    """The legacy post_save signal back-fills SchoolAdmin with the FIRST
    school in the DB; tests with two tenants must pin the real one."""
    profile = getattr(user, "schooladmin", None)
    if profile is not None and profile.school_id != school.pk:
        profile.school = school
        profile.save(update_fields=["school"])


class EduSportTenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Northgate High", code="NGA")
        self.school_b = School.objects.create(name="Southvale High", code="SVH")
        _paid(self.school_a)
        _paid(self.school_b)

        self.admin_a = self._admin("northgate_admin", self.school_a)
        self.admin_b = self._admin("southvale_admin", self.school_b)

        self.team_a = SportTeam.objects.create(
            school=self.school_a, name="Northgate Falcons", sport="football")
        self.team_b = SportTeam.objects.create(
            school=self.school_b, name="Southvale Sharks", sport="football")
        self.match_a = Match.objects.create(
            school=self.school_a, team=self.team_a, opponent="Riverside",
            date=timezone.localdate() + timedelta(days=3), time=time(15, 0),
        )

        self.link_a = SportsOrganisationSchoolLink.objects.get(
            school=self.school_a)
        SportsOrganisationAuditLog.objects.create(
            organisation=self.link_a.organisation, action="team.secret_change",
            detail={"note": "Northgate secret note"},
        )

        self.client.force_login(self.admin_b)
        self._activate(self.school_b)

    def _admin(self, username, school):
        user = User.objects.create_user(
            username=username, email=f"{username}@school.test", password="pw",
            role="admin", school=school,
        )
        _fix_schooladmin(user, school)
        return user

    def _activate(self, school):
        """Activate with the pair the sidebar shows: school code + secret key."""
        response = self.client.post(reverse("edusport:activate"), {
            "school_code": school.code,
            "entry_code": school.ensure_import_secret(),
        })
        self.assertEqual(response.status_code, 302)

    def test_team_panel_shows_only_this_schools_teams(self):
        page = self.client.get(reverse("edusport:workspace") + "?panel=teams")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Southvale Sharks")
        self.assertNotContains(page, "Northgate Falcons")

    def test_other_schools_match_is_not_reachable(self):
        url = reverse("edusport:matchday", args=[self.match_a.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.post(url, {"action": "publish"}).status_code, 404)

    def test_audit_panel_hides_the_other_schools_entries(self):
        page = self.client.get(reverse("edusport:workspace") + "?panel=audit")
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Northgate secret note")

    def test_workspace_counts_only_this_schools_teams(self):
        page = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Northgate High")
