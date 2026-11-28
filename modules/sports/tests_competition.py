"""Competition engine tests: draws, progression, approval and standings."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from results.models import School

from .competition import (
    CompetitionError, advance_group_stage, approve_result, bracket_rounds,
    generate_draw, group_tables, record_result, standings,
)
from .models import Tournament, TournamentEntry, TournamentMatch

User = get_user_model()


class CompetitionTestCase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Rachar High", code="RCH")
        self.other_school = School.objects.create(name="Mombasa High", code="MMB")
        self.admin = User.objects.create_user(
            username="sportsadmin", password="pass-1234", school=self.school, role="admin",
        )

    def competition(self, **overrides):
        defaults = {
            "school": self.school, "name": "County League", "sport": "football",
            "format": "league", "start_date": timezone.localdate(),
            "points_win": 3, "points_draw": 1, "points_loss": 0,
        }
        defaults.update(overrides)
        return Tournament.objects.create(**defaults)

    def enter(self, competition, *names, school_name=""):
        return [
            TournamentEntry.objects.create(
                tournament=competition, name=name, school_name=school_name or name,
                seed=index + 1,
            )
            for index, name in enumerate(names)
        ]


class RoundRobinTests(CompetitionTestCase):
    def test_single_round_robin_creates_every_pairing_once(self):
        competition = self.competition()
        self.enter(competition, "Alpha", "Bravo", "Charlie", "Delta")
        created = generate_draw(competition)
        self.assertEqual(created, 6)
        pairs = {
            frozenset((tie.home_label, tie.away_label))
            for tie in TournamentMatch.objects.filter(tournament=competition)
        }
        self.assertEqual(len(pairs), 6)
        self.assertNotIn(frozenset(("Alpha",)), pairs)
        competition.refresh_from_db()
        self.assertEqual(competition.status, "active")

    def test_double_round_robin_doubles_the_fixtures(self):
        competition = self.competition(format="league_double")
        self.enter(competition, "Alpha", "Bravo", "Charlie")
        self.assertEqual(generate_draw(competition), 6)

    def test_draw_cannot_be_generated_twice(self):
        competition = self.competition()
        self.enter(competition, "Alpha", "Bravo")
        generate_draw(competition)
        with self.assertRaises(CompetitionError):
            generate_draw(competition)

    def test_draw_needs_two_participants(self):
        competition = self.competition()
        self.enter(competition, "Alpha")
        with self.assertRaises(CompetitionError):
            generate_draw(competition)


class StandingsAndApprovalTests(CompetitionTestCase):
    def setUp(self):
        super().setUp()
        self.competition = self.competition()
        self.alpha, self.bravo = self.enter(self.competition, "Alpha", "Bravo")
        generate_draw(self.competition)
        self.tie = TournamentMatch.objects.get(tournament=self.competition)

    def test_approved_result_moves_the_table(self):
        record_result(self.tie, 2, 1, self.admin)
        self.tie.refresh_from_db()
        self.assertEqual(self.tie.status, "submitted")
        # Unapproved results never reach the official table.
        rows = {row["name"]: row for row in standings(self.competition)}
        self.assertEqual(rows["Alpha"]["played"], 0)
        approve_result(self.tie, self.admin)
        rows = {row["name"]: row for row in standings(self.competition)}
        self.assertEqual(rows["Alpha"]["played"], 1)
        self.assertEqual(rows["Alpha"]["points"], 3)
        self.assertEqual(rows["Bravo"]["points"], 0)
        self.assertEqual(rows["Alpha"]["position"], 1)

    def test_competition_points_rules_are_respected(self):
        self.competition.points_win = 2
        self.competition.points_draw = 5
        self.competition.save(update_fields=["points_win", "points_draw"])
        record_result(self.tie, 1, 1, self.admin)
        approve_result(self.tie, self.admin)
        rows = {row["name"]: row for row in standings(self.competition)}
        self.assertEqual(rows["Alpha"]["points"], 5)
        self.assertEqual(rows["Bravo"]["points"], 5)
        self.assertEqual(rows["Alpha"]["form"], ["D"])

    def test_live_preview_sees_unapproved_results_official_does_not(self):
        record_result(self.tie, 0, 3, self.admin)
        live = {row["name"]: row for row in standings(self.competition, official=False)}
        official = {row["name"]: row for row in standings(self.competition)}
        self.assertEqual(live["Bravo"]["points"], 3)
        self.assertEqual(official["Bravo"]["points"], 0)

    def test_approved_result_cannot_be_overwritten(self):
        record_result(self.tie, 1, 0, self.admin)
        approve_result(self.tie, self.admin)
        with self.assertRaises(CompetitionError):
            record_result(self.tie, 4, 0, self.admin)


class KnockoutTests(CompetitionTestCase):
    def test_byes_advance_and_winner_reaches_final(self):
        competition = self.competition(format="knockout")
        self.enter(competition, "Alpha", "Bravo", "Charlie", "Delta", "Echo")
        generate_draw(competition)
        first_round = TournamentMatch.objects.filter(tournament=competition, round=1)
        # Five entries in an eight-slot bracket => three byes and one real tie.
        self.assertEqual(first_round.count(), 4)
        playable = first_round.exclude(home_label="").exclude(away_label="")
        self.assertEqual(playable.count(), 1)
        self.assertEqual(
            first_round.filter(status="approved").count(), 3,
            "byes should advance automatically",
        )
        # Play every round except the final; winners must flow forward.
        last_round = max(
            TournamentMatch.objects.filter(tournament=competition)
            .values_list("round", flat=True)
        )
        for round_no in range(1, last_round):
            pending = TournamentMatch.objects.filter(
                tournament=competition, round=round_no, status="scheduled",
            ).exclude(home_label="").exclude(away_label="")
            for tie in pending:
                record_result(tie, 2, 0, self.admin)
                approve_result(tie, self.admin)
        rounds = bracket_rounds(competition)
        self.assertEqual(rounds[-1]["label"], "Final")
        final = rounds[-1]["matches"][0]
        self.assertTrue(final.home_label and final.away_label)

    def test_knockout_ties_must_be_decisive(self):
        competition = self.competition(format="knockout")
        self.enter(competition, "Alpha", "Bravo")
        generate_draw(competition)
        tie = TournamentMatch.objects.get(tournament=competition)
        with self.assertRaises(CompetitionError):
            record_result(tie, 1, 1, self.admin)

    def test_all_approved_knockout_completes_the_competition(self):
        competition = self.competition(format="knockout")
        self.enter(competition, "Alpha", "Bravo", "Charlie", "Delta")
        generate_draw(competition)
        for round_no in (1, 2):
            for tie in TournamentMatch.objects.filter(tournament=competition, round=round_no):
                if not tie.home_label or not tie.away_label:
                    continue
                record_result(tie, 3, 1, self.admin)
                approve_result(tie, self.admin)
        competition.refresh_from_db()
        self.assertEqual(competition.status, "completed")


class GroupStageTests(CompetitionTestCase):
    def test_groups_split_and_qualifiers_advance(self):
        competition = self.competition(format="groups_knockout", group_count=2,
                                       qualify_per_group=1)
        self.enter(competition, "Alpha", "Bravo", "Charlie", "Delta")
        generate_draw(competition)
        tables = group_tables(competition)
        self.assertEqual(len(tables), 2)
        self.assertEqual(sum(len(table["rows"]) for table in tables), 4)

        for tie in TournamentMatch.objects.filter(tournament=competition, stage="group"):
            record_result(tie, 2, 0, self.admin)
            approve_result(tie, self.admin)
        advance_group_stage(competition, self.admin)
        knockout = TournamentMatch.objects.filter(tournament=competition, stage="knockout")
        self.assertEqual(knockout.count(), 1)
        final = knockout.get()
        self.assertTrue(final.home_label and final.away_label)

    def test_advancing_before_approval_is_refused(self):
        competition = self.competition(format="groups_knockout", group_count=2)
        self.enter(competition, "Alpha", "Bravo", "Charlie", "Delta")
        generate_draw(competition)
        tie = TournamentMatch.objects.filter(tournament=competition, stage="group").first()
        record_result(tie, 1, 0, self.admin)
        with self.assertRaises(CompetitionError):
            advance_group_stage(competition, self.admin)

    def test_group_tables_mark_qualification(self):
        competition = self.competition(format="groups", group_count=1, qualify_per_group=1)
        self.enter(competition, "Alpha", "Bravo")
        generate_draw(competition)
        tie = TournamentMatch.objects.get(tournament=competition)
        record_result(tie, 4, 0, self.admin)
        approve_result(tie, self.admin)
        rows = group_tables(competition)[0]["rows"]
        self.assertEqual(rows[0]["name"], tie.winner_label)
        self.assertTrue(rows[0]["qualifies"])
        self.assertFalse(rows[1]["qualifies"])
