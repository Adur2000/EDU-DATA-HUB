"""Security, certification and tournament tests for the upgraded module.

These complement ``tests.py`` (which covers the original functionality) — no
original assertions were weakened or removed.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import (
    School,
    SchoolFeatureAccess,
    SchoolSubscription,
    Student,
    Teacher,
    TeacherPermission,
)
from modules.payments.models import StudentParentLink

from .models import (
    Certificate,
    Match,
    SportTeam,
    TeamMember,
    Tournament,
    TournamentEntry,
)
from .services import generate_bracket_matches, standings, tournament_entries

User = get_user_model()


class SportsAccessBase(TestCase):
    """Two schools, an admin, an authorised and an unauthorised coach."""

    def setUp(self):
        today = timezone.localdate()
        self.school = School.objects.create(name="North Academy", code="NTH")
        self.other_school = School.objects.create(name="South Academy", code="STH")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": today + timedelta(days=30)},
        )
        SchoolSubscription.objects.update_or_create(
            school=self.other_school,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": today + timedelta(days=30)},
        )
        self.access, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        self.access.sports = True
        self.access.save()

        self.learner = Student.objects.create(school=self.school, name="Achieng Otieno", student_id="N-001")
        self.classmate = Student.objects.create(school=self.school, name="Brian Kimani", student_id="N-002")
        self.foreign_learner = Student.objects.create(
            school=self.other_school, name="Zawadi Mwangi", student_id="S-001")

        self.admin = User.objects.create_user(
            username="nth_admin", password="x", role="admin", school=self.school)

        self.coach = Teacher.objects.create(school=self.school, full_name="Coach Wanjiru")
        self.coach_user = User.objects.create_user(
            username="nth_coach", password="x", role="teacher", school=self.school)
        self.coach.user = self.coach_user
        self.coach.save()
        TeacherPermission.objects.update_or_create(
            teacher=self.coach, defaults={"can_access_sports": True, "can_view_events": True})

        self.denied_coach = Teacher.objects.create(school=self.school, full_name="Teacher Mwangi")
        self.denied_user = User.objects.create_user(
            username="nth_denied", password="x", role="teacher", school=self.school)
        self.denied_coach.user = self.denied_user
        self.denied_coach.save()
        TeacherPermission.objects.update_or_create(
            teacher=self.denied_coach,
            defaults={"can_access_sports": False, "can_view_events": True})

        self.foreign_coach = Teacher.objects.create(
            school=self.other_school, full_name="South Coach")
        self.foreign_team = SportTeam.objects.create(
            school=self.other_school, name="South FC", sport="football")

    def login(self, user):
        self.client.force_login(user)


class DirectUrlAccessTests(SportsAccessBase):
    """Every management URL is enforced server-side, not just hidden in the UI."""

    MANAGEMENT_URLS = (
        "module_sports:dashboard",
        "module_sports:teams",
        "module_sports:matches",
        "module_sports:clubs",
        "module_sports:tournaments",
        "module_sports:equipment",
        "module_sports:facilities",
        "module_sports:scouting",
        "module_sports:reports",
        "module_sports:participation_excel",
        "module_sports:certification_centre",
        "module_sports:student_view",
        "module_sports:parent_view",
    )

    def test_unauthorised_teacher_cannot_open_any_management_url(self):
        self.login(self.denied_user)
        for name in self.MANAGEMENT_URLS:
            with self.subTest(url=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 403)

    def test_authorised_teacher_can_open_management_urls(self):
        self.login(self.coach_user)
        for name in ("module_sports:dashboard", "module_sports:teams",
                     "module_sports:reports", "module_sports:certification_centre"):
            with self.subTest(url=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_events_permission_still_grants_the_calendar(self):
        """A teacher with the events permission keeps the calendar without sports rights."""
        self.login(self.denied_user)
        self.assertEqual(self.client.get(reverse("module_sports:events")).status_code, 200)
        self.assertEqual(self.client.get(reverse("module_sports:schedule")).status_code, 200)
        self.assertEqual(self.client.get(reverse("module_sports:teams")).status_code, 403)

    def test_denied_teacher_cannot_post_to_protected_endpoints(self):
        self.login(self.denied_user)
        response = self.client.post(reverse("module_sports:teams"), {"name": "Sneaky FC"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SportTeam.objects.filter(name="Sneaky FC").exists())

    def test_disabled_module_blocks_direct_urls_for_school_admin(self):
        self.access.sports = False
        self.access.save()
        self.login(self.admin)
        for name in ("module_sports:dashboard", "module_sports:teams", "module_sports:reports"):
            with self.subTest(url=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 403)
                self.assertContains(response, "Sports &amp; Clubs is not available", status_code=403)

    def test_disabled_module_still_allows_control_tower_superuser(self):
        self.access.sports = False
        self.access.save()
        tower = User.objects.create_superuser(username="tower", email="t@n.test", password="x")
        self.login(tower)
        self.assertEqual(self.client.get(reverse("module_sports:dashboard")).status_code, 200)

    def test_cross_school_objects_are_not_reachable(self):
        self.login(self.admin)
        self.assertEqual(
            self.client.get(reverse("module_sports:team_detail", args=[self.foreign_team.id])).status_code,
            404,
        )

    def test_cross_school_coach_assignment_is_rejected(self):
        self.login(self.admin)
        self.client.post(reverse("module_sports:teams"), {
            "name": "North FC", "sport": "football", "coach_id": self.foreign_coach.id,
        })
        team = SportTeam.objects.get(school=self.school, name="North FC")
        self.assertIsNone(team.coach)

    def test_cross_school_student_cannot_be_added_to_a_team(self):
        self.login(self.admin)
        team = SportTeam.objects.create(school=self.school, name="North United", sport="football")
        response = self.client.post(reverse("module_sports:team_detail", args=[team.id]), {
            "action": "add_member", "student_id": self.foreign_learner.id,
        })
        self.assertEqual(response.status_code, 404)
        self.assertFalse(TeamMember.objects.filter(team=team).exists())


class StudentAndParentIsolationTests(SportsAccessBase):
    """Portal accounts never see another learner's sports records."""

    def setUp(self):
        super().setUp()
        self.learner_user = User.objects.create_user(
            username="nth_learner", password="x", role="student", school=self.school)
        self.learner.user = self.learner_user
        self.learner.save()
        self.parent_user = User.objects.create_user(
            username="nth_parent", password="x", role="parent", school=self.school)
        StudentParentLink.objects.create(student=self.learner, parent=self.parent_user)

        self.team = SportTeam.objects.create(school=self.school, name="North FC", sport="football")
        TeamMember.objects.create(team=self.team, student=self.learner, position="forward")

    def test_student_sees_own_profile_only(self):
        self.login(self.learner_user)
        response = self.client.get(reverse("module_sports:student_view"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.learner.name)
        self.assertNotContains(response, self.classmate.name)

    def test_student_cannot_request_another_student(self):
        self.login(self.learner_user)
        response = self.client.get(
            reverse("module_sports:student_view") + f"?student_id={self.classmate.id}")
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, self.classmate.name, status_code=403)

    def test_student_cannot_open_the_management_workspace(self):
        self.login(self.learner_user)
        self.assertEqual(self.client.get(reverse("module_sports:teams")).status_code, 302)

    def test_parent_sees_only_linked_child(self):
        self.login(self.parent_user)
        response = self.client.get(reverse("module_sports:parent_view"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.learner.name)

    def test_parent_cannot_request_an_unrelated_child(self):
        self.login(self.parent_user)
        response = self.client.get(
            reverse("module_sports:parent_view") + f"?student_id={self.classmate.id}")
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, self.classmate.name, status_code=403)

    def test_parent_cannot_post_feedback_for_an_unrelated_child(self):
        self.login(self.parent_user)
        response = self.client.post(reverse("module_sports:parent_view"), {
            "action": "feedback", "student_id": self.classmate.id,
            "message": "Well played", "is_encouraging": "on",
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.classmate.parent_feedback.count(), 0)

    def test_parent_can_send_feedback_for_their_child(self):
        self.login(self.parent_user)
        response = self.client.post(reverse("module_sports:parent_view"), {
            "action": "feedback", "student_id": self.learner.id,
            "message": "So proud of you", "is_encouraging": "on",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.learner.parent_feedback.count(), 1)


class CertificateCentreTests(SportsAccessBase):
    def issue(self, user, students, **extra):
        self.login(user)
        payload = {
            "action": "issue", "category": "sports", "certificate_type": "participation",
            "title": "Inter-House Athletics 2026", "student_ids": [str(s.id) for s in students],
            "date": timezone.localdate().isoformat(),
        }
        payload.update(extra)
        return self.client.post(reverse("module_sports:certification_centre"), payload)

    def test_serial_is_generated_and_unique(self):
        self.issue(self.admin, [self.learner, self.classmate])
        certificates = list(Certificate.objects.order_by("id"))
        self.assertEqual(len(certificates), 2)
        serials = [c.serial for c in certificates]
        self.assertEqual(len(set(serials)), 2)
        for serial in serials:
            self.assertTrue(serial.startswith(f"EDH-SPT-{timezone.localdate().year}-"), serial)
        self.assertRegex(serials[0], r"^EDH-SPT-\d{4}-\d{6}$")

    def test_bulk_issue_never_duplicates(self):
        self.issue(self.admin, [self.learner, self.classmate])
        self.issue(self.admin, [self.learner, self.classmate])
        self.assertEqual(Certificate.objects.count(), 2)

    def test_certificates_are_school_scoped(self):
        self.issue(self.admin, [self.learner])
        self.login(self.admin)
        response = self.client.post(reverse("module_sports:certification_centre"), {
            "action": "issue", "category": "sports", "certificate_type": "achievement",
            "title": "Foreign Cup", "student_ids": [str(self.foreign_learner.id)],
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Certificate.objects.filter(title="Foreign Cup").exists())

    def test_unauthorised_teacher_cannot_issue(self):
        response = self.issue(self.denied_user, [self.learner])
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Certificate.objects.count(), 0)

    def test_public_verification_is_minimal_and_safe(self):
        self.issue(self.admin, [self.learner])
        certificate = Certificate.objects.get()
        response = self.client.get(
            reverse("module_sports:verify_certificate", args=[certificate.serial]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, certificate.serial)
        self.assertContains(response, self.learner.name)
        self.assertContains(response, self.school.name)
        self.assertNotContains(response, "N-002")

    def test_unknown_serial_returns_not_found(self):
        response = self.client.get(
            reverse("module_sports:verify_certificate", args=["EDH-SPT-2026-999999"]))
        self.assertEqual(response.status_code, 404)

    def test_student_can_download_own_certificate_only(self):
        self.issue(self.admin, [self.learner, self.classmate])
        own = Certificate.objects.get(student=self.learner)
        other = Certificate.objects.get(student=self.classmate)

        learner_user = User.objects.create_user(
            username="nth_learner_cert", password="x", role="student", school=self.school)
        self.learner.user = learner_user
        self.learner.save()

        self.login(learner_user)
        own_response = self.client.get(reverse("module_sports:certificate_pdf", args=[own.id]))
        self.assertEqual(own_response.status_code, 200)
        self.assertEqual(own_response["Content-Type"], "application/pdf")
        self.assertEqual(
            self.client.get(reverse("module_sports:certificate_pdf", args=[other.id])).status_code,
            403,
        )

    def test_both_designs_render_as_pdf(self):
        self.issue(self.admin, [self.learner])
        certificate = Certificate.objects.get()
        for template in ("institutional", "excellence"):
            certificate.template = template
            certificate.save(update_fields=["template"])
            response = self.client.get(reverse("module_sports:certificate_pdf", args=[certificate.id]))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "application/pdf")
            # The design carries embedded artwork (crest, seal, QR) — an empty
            # page would be a couple of kilobytes.
            self.assertGreater(len(response.content), 8000)

    def test_certificate_preview_uses_the_printed_design(self):
        self.issue(self.admin, [self.learner])
        certificate = Certificate.objects.get()
        self.login(self.admin)
        for template in ("institutional", "excellence"):
            certificate.template = template
            certificate.save(update_fields=["template"])
            response = self.client.get(
                reverse("module_sports:certificate_preview", args=[certificate.id]))
            self.assertEqual(response.status_code, 200)
            body = response.content.decode()
            self.assertIn(certificate.serial, body)
            self.assertIn(self.learner.name, body)
            self.assertIn("Verify this certificate", body)
            self.assertIn("data:image/png;base64,", body)  # seal / crest / QR
            self.assertIn(
                reverse("module_sports:verify_certificate", args=[certificate.serial]), body)


class TournamentSafetyTests(SportsAccessBase):
    def test_standings_use_completed_matches_only(self):
        alpha = SportTeam.objects.create(school=self.school, name="Alpha", sport="football")
        beta = SportTeam.objects.create(school=self.school, name="Beta", sport="football")
        gamma = SportTeam.objects.create(school=self.school, name="Gamma", sport="football")
        today = timezone.localdate()
        Match.objects.create(school=self.school, team=alpha, opponent="Beta", date=today,
                             status="completed", home_score=3, away_score=0)
        Match.objects.create(school=self.school, team=alpha, opponent="Gamma", date=today,
                             status="completed", home_score=1, away_score=1)
        Match.objects.create(school=self.school, team=beta, opponent="Gamma", date=today,
                             status="completed", home_score=2, away_score=1)
        Match.objects.create(school=self.school, team=gamma, opponent="Alpha", date=today,
                             status="scheduled", home_score=5, away_score=0)

        table = standings([alpha, beta, gamma])
        self.assertEqual([row["team"].name for row in table], ["Alpha", "Beta", "Gamma"])
        self.assertEqual(table[0]["points"], 4)
        self.assertEqual(table[0]["played"], 2)
        self.assertEqual(table[0]["gf"], 4)
        self.assertEqual(table[0]["ga"], 1)
        self.assertEqual(table[0]["gd"], 3)

    def test_bracket_generation_is_idempotent_and_preserves_results(self):
        teams = [SportTeam.objects.create(school=self.school, name=f"Team {i}", sport="football")
                 for i in range(4)]
        tournament = Tournament.objects.create(
            school=self.school, name="House Cup", sport="football", format="knockout")
        tournament.teams.set(teams)
        self.assertEqual(generate_bracket_matches(tournament), 2)

        first = tournament.tournament_matches.first().match
        first.status = "completed"
        first.home_score = 2
        first.away_score = 1
        first.save(update_fields=["status", "home_score", "away_score"])

        self.assertEqual(generate_bracket_matches(tournament), 0)
        first.refresh_from_db()
        self.assertEqual((first.status, first.home_score, first.away_score), ("completed", 2, 1))
        self.assertEqual(tournament.tournament_matches.count(), 2)


class InterSchoolTournamentTests(SportsAccessBase):
    """Tournaments must host visiting schools without leaking either side's data."""

    def setUp(self):
        super().setUp()
        self.tournament = Tournament.objects.create(
            school=self.school, name="Invitational Shield", sport="football", format="knockout")
        self.url = reverse("module_sports:tournament_detail", args=[self.tournament.id])

    def add_visitor(self, name="Riverside U-15", school_name="Riverside Academy"):
        self.login(self.admin)
        return self.client.post(self.url, {
            "action": "entry", "name": name, "school_name": school_name,
            "contact_name": "Mr. Otieno", "contact_phone": "0700 000 000",
        })

    def test_visiting_school_can_join_the_draw(self):
        self.assertEqual(self.add_visitor().status_code, 302)
        entry = self.tournament.entries.get()
        self.assertTrue(entry.is_external)
        self.assertEqual(entry.school_name, "Riverside Academy")
        self.login(self.admin)
        response = self.client.get(self.url)
        self.assertContains(response, "Riverside U-15")
        self.assertContains(response, "Riverside Academy")

    def test_duplicate_participant_is_not_added_twice(self):
        self.add_visitor()
        self.add_visitor()
        self.assertEqual(self.tournament.entries.count(), 1)

    def test_create_form_accepts_other_schools(self):
        self.login(self.admin)
        home = SportTeam.objects.create(school=self.school, name="North Seniors", sport="football")
        response = self.client.post(reverse("module_sports:tournaments"), {
            "name": "Regional Cup", "sport": "football", "format": "knockout",
            "team_ids": [str(home.id)],
            "external_entries": "Riverside Academy | Riverside U-15\nSt. Mary's | St. Mary's Senior",
        })
        self.assertEqual(response.status_code, 302)
        tournament = Tournament.objects.get(name="Regional Cup")
        self.assertEqual(tournament.entries.count(), 3)
        self.assertEqual(tournament.entries.filter(team__isnull=True).count(), 2)
        # 3 participants → one playable tie and one bye, both sides visiting.
        tie = tournament.tournament_matches.get()
        self.assertEqual(tie.round, 1)
        self.assertIsNone(tie.match_id)
        self.assertEqual({tie.home_label, tie.away_label},
                         {"Riverside U-15", "St. Mary's Senior"})

    def test_two_visiting_sides_play_without_a_host_match_row(self):
        self.login(self.admin)
        for name in ("Alpha", "Bravo", "Charlie", "Delta"):
            self.client.post(self.url, {"action": "entry", "name": name,
                                        "school_name": f"{name} School"})
        self.assertEqual(generate_bracket_matches(self.tournament), 2)
        self.assertFalse(Match.objects.filter(notes__startswith="Invitational Shield").exists())
        self.assertEqual(self.tournament.tournament_matches.filter(match__isnull=True).count(), 2)

    def test_inter_school_result_and_champion(self):
        self.login(self.admin)
        for name in ("Alpha", "Bravo", "Charlie", "Delta"):
            self.client.post(self.url, {"action": "entry", "name": name,
                                        "school_name": f"{name} School"})
        generate_bracket_matches(self.tournament)
        tie = self.tournament.tournament_matches.first()
        response = self.client.post(self.url, {
            "action": "tie_result", "tie_id": tie.id, "home_score": "3", "away_score": "2"})
        self.assertEqual(response.status_code, 302)
        tie.refresh_from_db()
        self.assertEqual((tie.home_score, tie.away_score), (3, 2))
        self.assertEqual(tie.winner_label, tie.home_name)
        self.assertEqual(tie.display_status, "Completed")

    def test_champion_label_names_a_visiting_winner(self):
        self.add_visitor("Riverside U-15", "Riverside Academy")
        self.add_visitor("St. Mary's Senior", "St. Mary's")
        generate_bracket_matches(self.tournament)
        tie = self.tournament.tournament_matches.get(round=1)
        tie.home_score, tie.away_score = 1, 4
        tie.winner_label = tie.away_name
        tie.save(update_fields=["home_score", "away_score", "winner_label"])
        self.assertEqual(self.tournament.champion_label, tie.away_name)

    def test_participant_cannot_be_removed_once_the_draw_exists(self):
        self.add_visitor()
        self.add_visitor("St. Mary's Senior", "St. Mary's")
        entry = self.tournament.entries.first()
        self.assertEqual(generate_bracket_matches(self.tournament), 1)
        self.login(self.admin)
        self.client.post(self.url, {"action": "delete_entry", "entry_id": entry.id})
        self.assertTrue(TournamentEntry.objects.filter(pk=entry.pk).exists())

    def test_host_teams_are_mirrored_as_entries(self):
        team = SportTeam.objects.create(school=self.school, name="North Seniors", sport="football")
        self.tournament.teams.set([team])
        entry = tournament_entries(self.tournament)[0]
        self.assertFalse(entry.is_external)
        self.assertEqual(entry.school_label, self.school.name)

    def test_other_school_cannot_touch_the_draw(self):
        self.add_visitor()
        access, _ = SchoolFeatureAccess.objects.get_or_create(school=self.other_school)
        access.sports = True
        access.save()
        outsider = User.objects.create_user(
            username="sth_admin_draw", password="x", role="admin", school=self.other_school)
        self.login(outsider)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(
            self.client.post(self.url, {"action": "entry", "name": "Intruder FC"}).status_code, 404)
        self.assertEqual(self.tournament.entries.count(), 1)


class NewPageRegressionTests(SportsAccessBase):
    def test_schedule_and_certification_pages_render(self):
        self.login(self.admin)
        for name in ("module_sports:schedule", "module_sports:certification_centre"):
            with self.subTest(url=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_certificate_sample_preview_renders(self):
        self.login(self.admin)
        response = self.client.get(reverse("module_sports:certificate_sample"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "EDH-SPT-")

    def test_facility_double_booking_is_rejected(self):
        facility = self.client_facility()
        self.login(self.admin)
        payload = {"action": "book", "facility_id": facility.id, "date": "2026-05-01",
                   "purpose": "Training", "start_time": "09:00", "end_time": "11:00"}
        self.client.post(reverse("module_sports:facilities"), payload)
        payload["purpose"] = "Clash"
        payload["start_time"] = "10:00"
        payload["end_time"] = "12:00"
        response = self.client.post(reverse("module_sports:facilities"), payload, follow=True)
        self.assertContains(response, "already booked")
        self.assertEqual(facility.bookings.count(), 1)

    def client_facility(self):
        from .models import Facility

        return Facility.objects.create(school=self.school, name="Main Pitch", facility_type="field")

    def test_platform_adoption_is_control_tower_only(self):
        self.login(self.admin)
        self.assertEqual(self.client.get(reverse("module_sports:platform_adoption")).status_code, 403)

        tower = User.objects.create_superuser(username="tower_sports", email="t@s.test", password="x")
        self.login(tower)
        response = self.client.get(reverse("module_sports:platform_adoption"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.school.name)
        self.assertContains(response, self.other_school.name)
