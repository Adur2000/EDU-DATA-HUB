"""EduSport Pro panels, live-event sync and the public portal."""
from django.urls import reverse
from django.utils import timezone

from modules.sports.models import (
    LiveMatch,
    MpesaMessage,
    ScoreEvent,
    Tournament,
    TournamentMatch,
)

from .tests import EduSportTestCase

PRO_FEATURES = ("athletes", "officials", "finance", "matches", "reports",
                "public_portal", "competitions", "teams")


class ProWorkspaceTestCase(EduSportTestCase):
    def setUp(self):
        super().setUp()
        self.org.feature_overrides = {name: True for name in PRO_FEATURES}
        self.org.save(update_fields=["feature_overrides"])
        self.client.force_login(self.admin)
        self._activate()

    def _post(self, panel, action, **payload):
        payload.update({"panel": panel, "action": action})
        return self.client.post(reverse("edusport:workspace"), payload)

    def _get(self, panel, **params):
        params["panel"] = panel
        return self.client.get(reverse("edusport:workspace"), params)


class ProPanelRenderTests(ProWorkspaceTestCase):
    def test_every_pro_panel_renders(self):
        for panel in ("registry", "officials", "training", "sports_finance",
                      "transport", "live", "insights", "portal"):
            with self.subTest(panel=panel):
                response = self._get(panel)
                self.assertEqual(response.status_code, 200)

    def test_registry_form_creates_an_athlete(self):
        response = self._post(
            "registry", "create_athlete", first_name="Amina", last_name="Otieno",
            sport="athletics", date_of_birth="2011-05-04",
        )
        self.assertEqual(response.status_code, 302)
        page = self._get("registry")
        self.assertContains(page, "Amina Otieno")
        self.assertContains(page, "minor")

    def test_mpesa_import_shows_in_the_inbox(self):
        self._post(
            "sports_finance", "import_mpesa",
            lines="QK12ABC345 Confirmed. Ksh1,500.00 sent to JOHN DOE "
                  "0712345678 on 1/12/26 at 9:12 AM",
        )
        self.assertEqual(MpesaMessage.objects.filter(organisation=self.org).count(), 1)
        page = self._get("sports_finance")
        self.assertContains(page, "QK12ABC345")

    def test_training_session_and_attendance(self):
        self._post("registry", "create_athlete", first_name="Neema",
                   last_name="Achieng", sport="football")
        self._post("training", "create_training", date="2026-11-30",
                   duration="90", intensity="7", focus="Pressing")
        from modules.sports.models import Athlete, TrainingSession

        session = TrainingSession.objects.get(organisation=self.org)
        athlete = Athlete.objects.get(organisation=self.org)
        self._post("training", "mark_attendance", session=session.pk,
                   present=[athlete.pk])
        self.assertEqual(session.attendance.filter(present=True).count(), 1)

    def test_transport_trip_can_be_confirmed(self):
        self._post("transport", "create_trip", destination="Machakos",
                   departure_at="2026-12-04T08:00", seats="40", cost="8000")
        from modules.sports.models import TransportTrip

        trip = TransportTrip.objects.get(organisation=self.org)
        self._post("transport", "trip_status", trip=trip.pk, status="confirmed")
        trip.refresh_from_db()
        self.assertEqual(trip.status, "confirmed")


class LiveEventSyncTests(ProWorkspaceTestCase):
    def _start_live(self):
        self._post("live", "create_live", sport="football",
                   home_name="Riverside FC", away_name="Lakeside FC")
        return LiveMatch.objects.get(organisation=self.org)

    def test_event_endpoint_is_idempotent(self):
        live = self._start_live()
        payload = {
            "panel": "live", "action": "live_event", "live": live.pk,
            "kind": "point", "side": "home", "value": 1,
            "client_event_id": "offline-001",
        }
        first = self.client.post(
            reverse("edusport:workspace"), payload, HTTP_X_LIVE_EVENT="1")
        second = self.client.post(
            reverse("edusport:workspace"), payload, HTTP_X_LIVE_EVENT="1")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["home_score"], 1)
        self.assertEqual(second.json()["home_score"], 1)
        self.assertEqual(ScoreEvent.objects.filter(live=live).count(), 1)

    def test_finish_submits_the_linked_fixture(self):
        live = self._start_live()
        tournament = Tournament.objects.create(
            organisation=self.org, school=self.school, name="Pro Cup",
            sport="football", format="league", published=True,
        )
        tie = TournamentMatch.objects.create(
            tournament=tournament, stage="group", round=1, position=1,
            home_label="Riverside FC", away_label="Lakeside FC",
            status="scheduled",
        )
        live.tournament_match = tie
        live.save(update_fields=["tournament_match"])
        for side, value, key in (("home", 2, "h1"), ("away", 1, "a1")):
            self.client.post(reverse("edusport:workspace"), {
                "panel": "live", "action": "live_event", "live": live.pk,
                "kind": "point", "side": side, "value": value,
                "client_event_id": key,
            }, HTTP_X_LIVE_EVENT="1")
        self.client.post(reverse("edusport:workspace"), {
            "panel": "live", "action": "live_event", "live": live.pk,
            "kind": "finish",
        }, HTTP_X_LIVE_EVENT="1")
        tie.refresh_from_db()
        self.assertEqual(tie.status, "submitted")
        self.assertEqual((tie.home_score, tie.away_score), (2, 1))


class PublicPortalTests(ProWorkspaceTestCase):
    def _competition(self, published=False):
        return Tournament.objects.create(
            organisation=self.org, school=self.school, name="County Finals",
            sport="football", format="league", season="2026",
            published=published,
        )

    def test_unpublished_competition_is_not_public(self):
        tournament = self._competition(published=False)
        response = self.client.get(reverse(
            "edusport:public_home", args=[self.org.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "County Finals")
        detail = self.client.get(reverse(
            "edusport:public_competition", args=[self.org.slug, tournament.pk]))
        self.assertEqual(detail.status_code, 404)

    def test_published_competition_is_visible_without_login(self):
        tournament = self._competition(published=True)
        self.client.logout()
        detail = self.client.get(reverse(
            "edusport:public_competition", args=[self.org.slug, tournament.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "County Finals")
        self.assertContains(detail, "League table")

    def test_portal_panel_links_to_the_public_page(self):
        tournament = self._competition(published=True)
        page = self._get("portal")
        self.assertContains(page, "Public competition portal")
        self.assertContains(page, reverse(
            "edusport:public_competition", args=[self.org.slug, tournament.pk]))
