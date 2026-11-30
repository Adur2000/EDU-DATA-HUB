"""EduSport Pro services: athletes, finance, live scoring, training, transport."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from modules.edusport.models import SportsOrganisationSchoolLink
from results.models import School

from . import pro
from .models import (
    Athlete,
    LiveMatch,
    MatchAppointment,
    MpesaMessage,
    Official,
    ScoreEvent,
    SportsTransaction,
    Tournament,
    TournamentMatch,
    TransportTrip,
)


class ProTestCase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Pro Sports Academy")
        self.school.refresh_from_db()
        self.org = SportsOrganisationSchoolLink.objects.select_related(
            "organisation").get(school=self.school).organisation


class AthleteRegistryTests(ProTestCase):
    def test_register_issues_membership_number_and_flags_minors(self):
        athlete = pro.register_athlete(
            self.org, first_name="Amina", last_name="Otieno", sport="athletics",
            date_of_birth=timezone.localdate() - timedelta(days=365 * 14),
        )
        self.assertTrue(athlete.membership_number)
        self.assertTrue(athlete.is_minor)
        self.assertEqual(athlete.status, "active")
        self.assertEqual(athlete.organisation_id, self.org.pk)
        # A registration is recorded as an inbound movement.
        self.assertEqual(athlete.transfers.filter(direction="in").count(), 1)

    def test_membership_numbers_are_unique_per_organisation(self):
        first = pro.register_athlete(
            self.org, first_name="A", last_name="One", sport="football")
        second = pro.register_athlete(
            self.org, first_name="B", last_name="Two", sport="football")
        self.assertNotEqual(first.membership_number, second.membership_number)

    def test_transfer_out_marks_athlete_transferred(self):
        athlete = pro.register_athlete(
            self.org, first_name="Kevo", last_name="Mwangi", sport="rugby")
        pro.transfer_athlete(athlete, direction="out", counterpart="County RFC")
        athlete.refresh_from_db()
        self.assertEqual(athlete.status, "transferred")

    def test_stats_count_active_and_missing_consent(self):
        pro.register_athlete(self.org, first_name="A", last_name="One")
        pro.register_athlete(self.org, first_name="B", last_name="Two")
        stats = pro.athlete_stats(self.org)
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["active"], 2)
        self.assertEqual(stats["without_consent"], 2)


class SportsFinanceTests(ProTestCase):
    def test_transaction_updates_balance(self):
        pro.record_transaction(
            self.org, direction="income", category="gate", amount="1500",
            method="cash")
        pro.record_transaction(
            self.org, direction="expense", category="transport", amount="500",
            method="cash")
        summary = pro.finance_summary(self.org)
        self.assertEqual(summary["income"], Decimal("1500"))
        self.assertEqual(summary["expense"], Decimal("500"))
        self.assertEqual(summary["balance"], Decimal("1000"))

    def test_mpesa_import_and_reconciliation(self):
        text = (
            "QK12ABC345 Confirmed. Ksh1,500.00 sent to JOHN DOE 0712345678 "
            "on 1/12/26 at 9:12 AM"
        )
        result = pro.import_mpesa_lines(self.org, text)
        self.assertEqual(result["created"], 1)
        message = MpesaMessage.objects.get(organisation=self.org)
        self.assertEqual(message.code, "QK12ABC345")
        self.assertEqual(message.amount, Decimal("1500"))

        transaction = pro.record_transaction(
            self.org, direction="income", category="registration",
            amount="1500", method="mpesa", reference="QK12ABC345")
        self.assertEqual(pro.auto_reconcile(self.org), 1)
        transaction.refresh_from_db()
        message.refresh_from_db()
        self.assertTrue(transaction.reconciled)
        self.assertEqual(message.transaction_id, transaction.pk)

    def test_repeated_import_skips_duplicates(self):
        line = ("AB12CD3456 Confirmed. Ksh200.00 sent to JANE 0711111111 "
                "on 1/12/26 at 9:12 AM")
        pro.import_mpesa_lines(self.org, line)
        again = pro.import_mpesa_lines(self.org, line)
        self.assertEqual(again["created"], 0)
        self.assertEqual(again["skipped"], 1)


class LiveScoringTests(ProTestCase):
    def _live(self, sport="football"):
        return pro.create_live(
            self.org, sport=sport, home_name="Riverside FC",
            away_name="Lakeside FC",
        )

    def test_points_accumulate_and_duplicate_client_event_is_ignored(self):
        live = self._live()
        pro.record_score_event(live, side="home", value=1, client_event_id="ev-1")
        pro.record_score_event(live, side="home", value=1, client_event_id="ev-1")
        pro.record_score_event(live, side="away", value=2, client_event_id="ev-2")
        live.refresh_from_db()
        self.assertEqual(live.home_score, 1)
        self.assertEqual(live.away_score, 2)
        self.assertEqual(ScoreEvent.objects.filter(live=live).count(), 2)

    def test_undo_recomputes_from_the_event_log(self):
        live = self._live()
        pro.record_score_event(live, side="home", value=1, client_event_id="a")
        pro.record_score_event(live, side="home", value=1, client_event_id="b")
        pro.undo_last_event(live)
        live.refresh_from_db()
        self.assertEqual(live.home_score, 1)

    def test_set_sport_tracks_sets_and_points(self):
        live = self._live(sport="volleyball")
        self.assertEqual(live.scoring, "sets")
        for index in range(25):
            pro.record_score_event(
                live, side="home", value=1, client_event_id=f"h{index}")
        live.refresh_from_db()
        self.assertEqual(live.home_sets, 1)
        self.assertEqual(live.period, 2)

    def test_finishing_a_linked_tie_submits_for_approval(self):
        live = self._live()
        tournament = Tournament.objects.create(
            organisation=self.org, school=self.school, name="Pro League",
            sport="football", format="league", published=True,
        )
        tie = TournamentMatch.objects.create(
            tournament=tournament, stage="group", round=1, position=1,
            home_label="Riverside FC", away_label="Lakeside FC",
            status="scheduled",
        )
        live.tournament_match = tie
        live.save(update_fields=["tournament_match"])
        pro.record_score_event(live, side="home", value=3, client_event_id="g1")
        pro.record_score_event(live, side="away", value=1, client_event_id="g2")
        pro.finish_live(live)
        tie.refresh_from_db()
        self.assertEqual(tie.status, "submitted")
        self.assertEqual((tie.home_score, tie.away_score), (3, 1))
        self.assertEqual(tie.winner_label, "Riverside FC")


class TrainingAndWelfareTests(ProTestCase):
    def test_planned_load_and_attendance(self):
        athlete = pro.register_athlete(
            self.org, first_name="Neema", last_name="Achieng")
        from .models import TrainingAttendance, TrainingSession

        session = TrainingSession.objects.create(
            organisation=self.org, school=self.school, date=timezone.localdate(),
            duration_minutes=90, intensity=7, focus="Speed",
        )
        self.assertEqual(session.planned_load, 630)
        TrainingAttendance.objects.create(session=session, athlete=athlete, present=True)
        self.assertEqual(session.attendance_rate, 100)
        summary = pro.training_summary(self.org)
        self.assertEqual(summary["sessions"], 1)
        self.assertEqual(summary["attendance"], 100)

    def test_open_welfare_cases_are_counted(self):
        athlete = pro.register_athlete(
            self.org, first_name="Timo", last_name="Wekesa")
        from .models import WelfareRecord

        WelfareRecord.objects.create(
            organisation=self.org, school=self.school, athlete=athlete,
            kind="injury", title="Ankle sprain", occurred_on=date.today(),
        )
        summary = pro.welfare_summary(self.org)
        self.assertEqual(summary["open"], 1)
        self.assertEqual(summary["injuries"], 1)


class OfficialsAndTransportTests(ProTestCase):
    def test_appointment_and_fees(self):
        official = Official.objects.create(
            organisation=self.org, school=self.school, name="Ref One",
            sport="football", grade="county",
        )
        tournament = Tournament.objects.create(
            organisation=self.org, school=self.school, name="Cup",
            sport="football", format="knockout",
        )
        tie = TournamentMatch.objects.create(
            tournament=tournament, stage="knockout", round=1, position=1,
            home_label="A", away_label="B",
        )
        MatchAppointment.objects.create(
            tournament_match=tie, official=official, role="referee",
            fee=Decimal("1200"),
        )
        stats = pro.official_stats(self.org)
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["fees"], Decimal("1200"))
        self.assertEqual(stats["awaiting"], 1)

    def test_transport_summary_counts_upcoming_and_cost(self):
        TransportTrip.objects.create(
            organisation=self.org, school=self.school,
            departure_at=timezone.now() + timedelta(days=2),
            destination="Machakos", seats=40, cost=Decimal("8000"),
        )
        summary = pro.transport_summary(self.org)
        self.assertEqual(summary["total"], 1)
        self.assertEqual(summary["upcoming"], 1)
        self.assertEqual(summary["cost"], Decimal("8000"))


class AdvisoryInsightsTests(ProTestCase):
    def test_unreconciled_payments_produce_an_advisory(self):
        pro.record_transaction(
            self.org, direction="income", category="gate", amount="500",
            method="mpesa")
        titles = [row["title"] for row in pro.advisory_insights(self.org)]
        self.assertTrue(any("M-Pesa" in title for title in titles))

    def test_analytics_reports_active_athletes_and_competitions(self):
        pro.register_athlete(self.org, first_name="A", last_name="One")
        Tournament.objects.create(
            organisation=self.org, school=self.school, name="Analytics Cup",
            sport="football", format="league", published=True,
        )
        analytics = pro.organisation_analytics(self.org)
        self.assertEqual(analytics["active_athletes"], 1)
        self.assertEqual(analytics["competitions"], 1)
        self.assertEqual(analytics["published"], 1)
        self.assertEqual(analytics["competitions_rows"][0]["name"], "Analytics Cup")
