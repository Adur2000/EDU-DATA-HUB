"""End-to-end competition centre workflow through the workspace."""
from django.urls import reverse

from modules.sports.models import SportTeam, Tournament, TournamentMatch

from .tests import EduSportTestCase


class CompetitionCentreWorkflowTests(EduSportTestCase):
    def setUp(self):
        super().setUp()
        # The trial plan seeds a narrow feature set; this suite exercises the
        # competition engine, so grant it explicitly on the tenant.
        self.org.feature_overrides = {"competitions": True}
        self.org.save(update_fields=["feature_overrides"])
        self.client.force_login(self.admin)
        self._activate()
        self.team_a = SportTeam.objects.create(
            school=self.school, name="Riverside FC", sport="football",
        )
        self.team_b = SportTeam.objects.create(
            school=self.school, name="Riverside United", sport="football",
        )

    def _post(self, **payload):
        payload.setdefault("panel", "tournaments")
        return self.client.post(reverse("edusport:workspace"), payload)

    def _create_competition(self, name="County League"):
        response = self._post(
            action="create_competition", name=name, sport="football",
            format="league", season="2026", age_group="U16", gender="boys",
            group_count="2", qualify_per_group="2",
        )
        tournament = Tournament.objects.get(name=name)
        self.assertEqual(response.status_code, 302)
        return tournament

    def _add_entry(self, tournament, team=None, name=None):
        payload = {
            "action": "add_competition_entry", "competition": tournament.pk,
        }
        if team is not None:
            payload["team"] = team.pk
        else:
            payload["name"] = name
            payload["school_name"] = name
        return self._post(**payload)

    def test_full_league_workflow(self):
        tournament = self._create_competition()
        self.assertEqual(tournament.format, "league")
        self.assertEqual(tournament.organisation_id, self.org.pk)

        self._add_entry(tournament, team=self.team_a)
        self._add_entry(tournament, name="Mombasa High")
        self.assertEqual(tournament.entries.count(), 2)

        self._post(action="generate_competition_draw", competition=tournament.pk)
        tie = TournamentMatch.objects.get(tournament=tournament)
        self.assertEqual({tie.home_label, tie.away_label},
                         {"Riverside FC", "Mombasa High"})

        page = self.client.get(
            reverse("edusport:workspace"),
            {"panel": "competition", "competition": tournament.pk},
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "League table")
        self.assertContains(page, "Mombasa High")

        home_side = tie.home_label
        self._post(action="record_competition_result", competition=tournament.pk,
                   tie=tie.pk, home_score="3", away_score="1")
        tie.refresh_from_db()
        self.assertEqual(tie.status, "submitted")

        self._post(action="approve_competition_result", competition=tournament.pk,
                   tie=tie.pk)
        tie.refresh_from_db()
        self.assertEqual(tie.status, "approved")

        page = self.client.get(
            reverse("edusport:workspace"),
            {"panel": "competition", "competition": tournament.pk},
        )
        self.assertContains(page, "Approved")
        table = page.context["panel"]["league_table"]
        self.assertEqual(table[0]["name"], home_side)
        self.assertEqual(table[0]["points"], 3)

    def test_knockout_draw_and_result_approval_advance_the_winner(self):
        tournament = self._create_competition(name="Cup 2026")
        tournament.format = "knockout"
        tournament.save(update_fields=["format"])
        self._add_entry(tournament, team=self.team_a)
        self._add_entry(tournament, name="Lakeside XI")
        self._post(action="generate_competition_draw", competition=tournament.pk)
        tie = TournamentMatch.objects.get(tournament=tournament)
        away_side = tie.away_label
        self._post(action="record_competition_result", competition=tournament.pk,
                   tie=tie.pk, home_score="0", away_score="2")
        self._post(action="approve_competition_result", competition=tournament.pk,
                   tie=tie.pk)
        tie.refresh_from_db()
        self.assertEqual(tie.winner_label, away_side)
        tournament.refresh_from_db()
        self.assertEqual(tournament.status, "completed")

    def test_another_school_cannot_open_the_competition(self):
        tournament = self._create_competition()
        _, other_link, other_admin = self._second_school()
        other_link.organisation.feature_overrides = {"competitions": True}
        other_link.organisation.save(update_fields=["feature_overrides"])
        self.client.force_login(other_admin)
        self.client.post(reverse("edusport:activate"), {
            "school_code": other_admin.school.code,
            "entry_code": other_admin.school.ensure_import_secret(),
        })
        response = self.client.get(
            reverse("edusport:workspace"),
            {"panel": "competition", "competition": tournament.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Competition not found")

    def test_publish_toggles_visibility(self):
        tournament = self._create_competition()
        self.assertFalse(tournament.published)
        self._post(action="publish_competition", competition=tournament.pk)
        tournament.refresh_from_db()
        self.assertTrue(tournament.published)
        self._post(action="publish_competition", competition=tournament.pk)
        tournament.refresh_from_db()
        self.assertFalse(tournament.published)
