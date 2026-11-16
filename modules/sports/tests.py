from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import School, Student, Teacher

from .models import (
    Certificate, Club, ClubActivity, ClubAttendance, ClubBudget, ClubMeeting, ClubMember,
    CoCurricularEvent, EquipmentCheckout, EquipmentItem, EventRSVP, Facility, FacilityBooking,
    Match, MatchEvent, MatchLineup, ScoutReport, SportTeam, TeamMember, Tournament,
    TournamentAchievement, TournamentMatch,
)
from .services import build_knockout_bracket, generate_bracket_matches, standings

User = get_user_model()


class SportsModuleTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Test Academy")
        self.user = User.objects.create_superuser(username="sports_admin", email="a@s.test", password="x")
        self.student = Student.objects.create(school=self.school, name="Achieng", student_id="S001")
        self.student2 = Student.objects.create(school=self.school, name="Otieno", student_id="S002")
        self.teacher = Teacher.objects.create(school=self.school, full_name="Coach Wanjiru")
        self.client.force_login(self.user)

    def _team(self, name="U16 Football A"):
        return SportTeam.objects.create(school=self.school, name=name, sport="football",
                                        age_group="U16", gender="boys", coach=self.teacher)

    def _member(self, team, student=None, captain=False):
        return TeamMember.objects.create(team=team, student=student or self.student,
                                         position="forward", jersey_number=9, is_captain=captain)

    # ---------------- Dashboard / pages render ----------------
    def test_all_pages_render(self):
        team = self._team()
        self._member(team)
        for name in ["module_sports:dashboard", "module_sports:teams", "module_sports:matches",
                     "module_sports:clubs", "module_sports:events", "module_sports:tournaments",
                     "module_sports:equipment", "module_sports:facilities", "module_sports:scouting",
                     "module_sports:student_view", "module_sports:parent_view", "module_sports:reports"]:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, f"{name} -> {resp.status_code}")
        self.assertEqual(self.client.get(reverse("module_sports:team_detail", args=[team.id])).status_code, 200)

    # ---------------- Teams ----------------
    def test_create_team(self):
        resp = self.client.post(reverse("module_sports:teams"), {"name": "Basketball B", "sport": "basketball",
                                                                 "age_group": "U19", "gender": "girls", "coach_id": self.teacher.id})
        self.assertRedirects(resp, reverse("module_sports:teams"))
        self.assertTrue(SportTeam.objects.filter(name="Basketball B").exists())

    def test_add_member_and_stats(self):
        team = self._team()
        self.client.post(reverse("module_sports:team_detail", args=[team.id]),
                         {"action": "add_member", "student_id": self.student2.id, "position": "midfielder",
                          "jersey_number": "7", "is_captain": "on"})
        member = TeamMember.objects.get(team=team, student=self.student2)
        self.assertTrue(member.is_captain)
        # Record match events -> stats appear
        match = Match.objects.create(school=self.school, team=team, opponent="Rivals", date=timezone.localdate())
        MatchEvent.objects.create(match=match, member=member, event_type="goal", minute=12)
        MatchLineup.objects.create(match=match, member=member, minutes_played=90)
        resp = self.client.get(reverse("module_sports:team_detail", args=[team.id]))
        self.assertContains(resp, "1")  # goals column

    # ---------------- Matches ----------------
    def test_match_result_and_draws(self):
        team = self._team()
        m1 = Match.objects.create(school=self.school, team=team, opponent="A", date=timezone.localdate(), home_score=2, away_score=1, status="completed")
        m2 = Match.objects.create(school=self.school, team=team, opponent="B", date=timezone.localdate(), home_score=1, away_score=1, status="completed")
        self.assertEqual(team.wins, 1)
        self.assertEqual(team.draws, 1)
        self.assertEqual(team.points, 4)
        rows = standings([team])
        self.assertEqual(rows[0]["points"], 4)

    def test_record_result_and_events(self):
        team = self._team()
        match = Match.objects.create(school=self.school, team=team, opponent="Stars", date=timezone.localdate())
        member = self._member(team)
        self.client.post(reverse("module_sports:match_detail", args=[match.id]),
                         {"action": "result", "home_score": "3", "away_score": "1", "mom_id": str(member.id)})
        match.refresh_from_db()
        self.assertEqual(match.status, "completed")
        self.assertEqual(match.home_score, 3)
        self.client.post(reverse("module_sports:match_detail", args=[match.id]),
                         {"action": "event", "member_id": str(member.id), "event_type": "goal", "minute": "20"})
        self.assertEqual(MatchEvent.objects.filter(match=match, event_type="goal").count(), 1)

    # ---------------- Clubs ----------------
    def test_club_capacity_waitlist(self):
        club = Club.objects.create(school=self.school, name="Debate", club_type="academic", capacity=1)
        self.client.post(reverse("module_sports:club_detail", args=[club.id]),
                         {"action": "add_member", "student_id": self.student.id})
        self.client.post(reverse("module_sports:club_detail", args=[club.id]),
                         {"action": "add_member", "student_id": self.student2.id})
        self.assertEqual(ClubMember.objects.get(student=self.student).status, "active")
        self.assertEqual(ClubMember.objects.get(student=self.student2).status, "waiting")

    def test_meeting_attendance_and_budget(self):
        club = Club.objects.create(school=self.school, name="Music", club_type="arts")
        ClubMember.objects.create(club=club, student=self.student)
        ClubMember.objects.create(club=club, student=self.student2)
        self.client.post(reverse("module_sports:club_detail", args=[club.id]),
                         {"action": "meeting", "date": "2026-03-10", "agenda": "Rehearsal plan"})
        meeting = ClubMeeting.objects.get(club=club)
        self.assertEqual(meeting.attendance.filter(present=True).count(), 2)
        # Mark only student2 present
        self.client.post(reverse("module_sports:club_detail", args=[club.id]),
                         {"action": "attendance", "meeting_id": str(meeting.id), "present": [str(self.student2.id)]})
        self.assertEqual(meeting.attendance.filter(present=True).count(), 1)
        self.client.post(reverse("module_sports:club_detail", args=[club.id]),
                         {"action": "budget", "category": "allocation", "amount": "5000", "description": "T-shirts"})
        self.assertEqual(club.budget_balance, 5000)

    # ---------------- Events ----------------
    def test_event_rsvp(self):
        event = CoCurricularEvent.objects.create(school=self.school, title="Sports Day",
                                                 start_date=timezone.localdate() + timedelta(days=5), category="sports")
        self.client.post(reverse("module_sports:event_detail", args=[event.id]),
                         {"action": "rsvp", "student_id": self.student.id, "attending": "on"})
        self.assertTrue(EventRSVP.objects.get(event=event, student=self.student).attending)
        self.assertEqual(event.rsvp_count, 1)

    # ---------------- Tournaments ----------------
    def test_knockout_bracket_generation(self):
        team1, team2 = self._team("T1"), self._team("T2")
        team3, team4 = self._team("T3"), self._team("T4")
        tournament = Tournament.objects.create(school=self.school, name="House Cup", sport="football", format="knockout")
        tournament.teams.set([team1, team2, team3, team4])
        created = generate_bracket_matches(tournament)
        self.assertEqual(created, 2)  # 4 teams -> 2 first-round matches
        self.assertEqual(TournamentMatch.objects.filter(tournament=tournament, round=1).count(), 2)
        rounds = build_knockout_bracket(tournament)
        self.assertEqual(rounds[0][0], "Round 1")

    def test_tournament_achievement_and_certificate(self):
        team = self._team()
        tournament = Tournament.objects.create(school=self.school, name="Cup", sport="football", format="knockout")
        tournament.teams.set([team])
        self.client.post(reverse("module_sports:tournament_detail", args=[tournament.id]),
                         {"action": "achievement", "team_id": str(team.id), "student_id": str(self.student.id),
                          "placement": "champion", "award": "Gold"})
        self.assertTrue(TournamentAchievement.objects.filter(tournament=tournament).exists())
        self.client.post(reverse("module_sports:tournament_detail", args=[tournament.id]),
                         {"action": "certificate", "student_id": str(self.student.id),
                          "certificate_type": "participation", "detail": "Champion"})
        cert = Certificate.objects.get(student=self.student)
        self.assertEqual(cert.title, "Cup")
        # PDF renders
        resp = self.client.get(reverse("module_sports:certificate_pdf", args=[cert.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")

    # ---------------- Equipment & facilities ----------------
    def test_equipment_checkout_return(self):
        item = EquipmentItem.objects.create(school=self.school, name="Footballs", category="ball", quantity=10)
        self.client.post(reverse("module_sports:equipment"),
                         {"action": "checkout", "item_id": str(item.id), "student_id": str(self.student.id), "quantity": "2"})
        self.assertEqual(EquipmentCheckout.objects.get(item=item).status, "out")
        self.assertEqual(item.out_count, 2)
        checkout = EquipmentCheckout.objects.get(item=item)
        self.client.post(reverse("module_sports:equipment"),
                         {"action": "return", "checkout_id": str(checkout.id)})
        checkout.refresh_from_db()
        self.assertEqual(checkout.status, "returned")

    def test_facility_booking(self):
        facility = Facility.objects.create(school=self.school, name="Main Pitch", facility_type="field")
        self.client.post(reverse("module_sports:facilities"),
                         {"action": "book", "facility_id": str(facility.id), "date": "2026-03-15", "purpose": "Training"})
        self.assertEqual(FacilityBooking.objects.filter(facility=facility).count(), 1)

    # ---------------- Scouting ----------------
    def test_scout_report(self):
        self.client.post(reverse("module_sports:scouting"),
                         {"student_id": str(self.student.id), "sport": "football", "potential": "high",
                          "strengths": "Pace and finishing", "consent_given": "on"})
        report = ScoutReport.objects.get(student=self.student)
        self.assertTrue(report.consent_given)
        self.assertEqual(report.potential, "high")

    # ---------------- Parent feedback ----------------
    def test_parent_feedback(self):
        self.client.post(reverse("module_sports:parent_view") + f"?student_id={self.student.id}",
                         {"action": "feedback", "student_id": str(self.student.id),
                          "sender_name": "Mrs. Achieng", "message": "So proud of you!", "is_encouraging": "on"})
        self.assertEqual(self.student.parent_feedback.count(), 1)

    # ---------------- Reports ----------------
    def test_participation_excel(self):
        team = self._team()
        self._member(team)
        resp = self.client.get(reverse("module_sports:participation_excel"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])

    # ---------------- Regression: school-scoped user sees dashboard -------------
    def test_dashboard_renders_for_school_admin(self):
        """A user assigned to a school must get 200 on the dashboard (regression
        for the TournamentAchievement school-scoping FieldError)."""
        from datetime import timedelta as _td
        from results.models import SchoolSubscription
        SchoolSubscription.objects.get_or_create(school=self.school, defaults={
            "plan_type": "paid", "end_date": timezone.localdate() + _td(days=30)})
        admin = User.objects.create_user(username="schooladmin", password="x", role="admin", school=self.school)
        self.client.force_login(admin)
        tournament = Tournament.objects.create(school=self.school, name="Reg Cup", sport="football", format="knockout")
        TournamentAchievement.objects.create(tournament=tournament, student=self.student, placement="champion")
        resp = self.client.get(reverse("module_sports:dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Reg Cup")
        # Reports page has the same scoping path
        self.assertEqual(self.client.get(reverse("module_sports:reports")).status_code, 200)

    # ---------------- School events calendar -------------
    def test_calendar_shows_events_only(self):
        """The School Events Calendar shows only calendar events (incl. holidays).
        Sports matches, club meetings, teams etc. stay in the Sports & Clubs
        module and must NOT appear on the calendar grid."""
        team = self._team()
        Match.objects.create(school=self.school, team=team, opponent="Rivals",
                             date=timezone.localdate())
        club = Club.objects.create(school=self.school, name="Debate", club_type="academic")
        ClubMeeting.objects.create(club=club, date=timezone.localdate(), venue="Hall B")
        CoCurricularEvent.objects.create(school=self.school, title="Founders Day",
                                         category="holiday", start_date=timezone.localdate())
        resp = self.client.get(reverse("module_sports:events"))
        self.assertEqual(resp.status_code, 200)
        # Calendar events (incl. holidays) are shown…
        self.assertContains(resp, "Founders Day")
        # …but matches and club meetings are only in the Sports & Clubs module
        self.assertNotContains(resp, "Rivals")
        self.assertNotContains(resp, "Debate meeting")
        # Category filter still narrows the grid
        resp = self.client.get(reverse("module_sports:events") + "?category=holiday")
        self.assertContains(resp, "Founders Day")
        self.assertNotContains(resp, "Rivals")

    def test_school_calendar_renders_school_events(self):
        resp = self.client.get("/calendar/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "School Calendar")

    def test_admin_sidebar_links_to_school_calendar(self):
        from datetime import timedelta as _td
        from results.models import SchoolSubscription
        SchoolSubscription.objects.get_or_create(school=self.school, defaults={
            "plan_type": "paid", "end_date": timezone.localdate() + _td(days=30)})
        admin = User.objects.create_user(username="caladmin", password="x", role="admin", school=self.school)
        self.client.force_login(admin)
        resp = self.client.get(reverse("dashboard"))
        body = resp.content.decode()
        self.assertContains(resp, "Calendar")
        # The school-admin Calendar opens the school's own events calendar, not
        # the Sports & Clubs page or the EduSport panel.
        self.assertIn(f'href="{reverse("school_calendar")}"', body)
        self.assertNotIn('href="/modules/sports/events/"', body)
        self.assertNotIn("panel=calendar", body)

    # ---------------- Regression: student IDs unique per school -------------
    def test_student_id_unique_per_school(self):
        school_b = School.objects.create(name="Second Academy")
        # Same ID in two different schools is allowed (multi-tenant numbering)
        Student.objects.create(school=school_b, name="Ben", student_id="S001")
        Student.objects.create(school=self.school, name="Ann", student_id="ADM-2026-042")
        # Same ID twice within one school is rejected
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            Student.objects.create(school=school_b, name="Carol", student_id="S001")


class CalendarStandaloneTests(TestCase):
    """The school-admin sidebar Calendar opens a standalone calendar page:
    no module tab bar there, but every other sports page keeps its tabs."""

    def setUp(self):
        self.school = School.objects.create(name="Cal Academy")
        self.user = User.objects.create_superuser(username="cal_admin", email="cal@s.test", password="x")
        self.client.force_login(self.user)

    def test_calendar_page_has_no_tab_bar(self):
        r = self.client.get(reverse("module_sports:events"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, '<nav class="sport-nav">')
        self.assertContains(r, "Add event")
        self.assertContains(r, "School events calendar")

    def test_other_sports_pages_keep_tab_bar(self):
        r = self.client.get(reverse("module_sports:dashboard"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '<nav class="sport-nav">')
