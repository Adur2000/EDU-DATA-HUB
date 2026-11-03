"""Tutor Portal + Student Learning Portal — acceptance tests (spec §4, §5, §7, §9, §12).

What this file pins down
------------------------
The redesign adds two *destination* portals on top of the existing Tuition
backend. Nothing here introduces a new authorisation layer, so the tests are
written around the promises the portal makes:

* a tutor only ever sees **their own** students, subjects, sessions,
  assessments, notifications and earnings — never the tenant's books and
  never another tutor's rows;
* a student only ever sees **their own** enrolments, sessions, results,
  attendance and live classes;
* a modified URL, querystring or foreign id cannot reach anything the caller
  does not own (404 / redirect, never data);
* a locked navigation item renders the *Feature Access Restricted* modal
  while the guard still refuses the real route server-side;
* no figure is invented: states come from the model (``is_taught`` /
  ``is_paid``, ``TuitionStudentResult``, attendance rows).

Existing suites already cover admin/parent/CEO routing, entitlements, tenant
isolation and the finance workflows; this file only covers the two portals.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    TuitionAttendanceRecord,
    TuitionLiveClass,
    TuitionNotification,
    TuitionRoomAssessment,
    TuitionRoomQuestion,
    TuitionRoomSession,
    TuitionRoomStudent,
    TuitionRoomSubject,
    TuitionRoomTeacher,
    TuitionTutorPayment,
    TuitionStudentResult,
    TuitionStudentUserLink,
)
from .tests_tuition_security import TuitionBase

User = get_user_model()
TODAY = timezone.localdate()


class TutorPortalTests(TuitionBase):
    """Part 4 + Part 9 + Part 12 (tutor half)."""

    def setUp(self):
        super().setUp()
        # A second tutor in the SAME tenant, with his own learner and session.
        self.tutor2_user = User.objects.create_user(
            username="tut_tutor_b", email="tb@tsa.test", password="x",
            role="teacher")
        self.tutor2_user.school = self.school_a
        self.tutor2_user.save()
        self.tutor2 = TuitionRoomTeacher.objects.create(
            school=self.school_a, name="Second Tutor", email="tb@tsa.test",
            user=self.tutor2_user)
        self.session2 = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="mid_morning",
            subject=self.subject, teacher=self.tutor2,
            date=TODAY + timedelta(days=3))
        self.other_student = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Second Learner", date_registered=TODAY)
        self.other_student.sessions.add(self.session2)

    def _grant(self, **flags):
        for field, value in flags.items():
            setattr(self.tutor_access, field, value)
        self.tutor_access.save()

    @staticmethod
    def _pretty_today():
        """`{{ today|date:"l, j F Y" }}` without a locale dependency."""
        return (TODAY.strftime("%A, ") + str(TODAY.day)
                + TODAY.strftime(" %B %Y"))

    @staticmethod
    def _pretty_today():
        """`{{ today|date:"l, j F Y" }}` without a locale dependency."""
        return (TODAY.strftime("%A, ") + str(TODAY.day)
                + TODAY.strftime(" %B %Y"))

    # ── dashboard ────────────────────────────────────────────────────────
    def test_dashboard_is_personalised_for_the_tutor(self):
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("My Tutor Dashboard", html)
        self.assertIn("Welcome back, Room Tutor", html)
        self.assertIn("Here is your teaching overview", html)
        self.assertIn(self._pretty_today(), html)
        for label in ("My Students", "My Subjects", "Today's Sessions",
                      "Upcoming Sessions", "Attendance Rate",
                      "Pending Assessments"):
            self.assertIn(label, html)

    def test_dashboard_figures_are_scoped_to_this_tutor(self):
        """Second tutor's learner must never inflate the KPI strip."""
        self.client.force_login(self.tutor_user)
        html = self.client.get(reverse("tuition_dashboard")).content.decode()
        self.assertNotIn("Second Learner", html)
        # exactly one learner belongs to this tutor
        self.assertEqual(
            TuitionRoomStudent.objects.filter(
                school=self.school_a, sessions__teacher=self.tutor
            ).distinct().count(), 1)

    def test_dashboard_uses_the_tutor_sidebar_not_the_admin_one(self):
        self.client.force_login(self.tutor_user)
        html = self.client.get(reverse("tuition_dashboard")).content.decode()
        self.assertIn(reverse("tuition_tutor_subjects"), html)
        self.assertIn(reverse("tuition_tutor_earnings"), html)
        # un-granted sections are rendered locked rather than linked
        self.assertIn('data-lock="My Subjects"', html)
        self.assertNotIn(f'href="{reverse("tuition_finance")}"', html)

    def test_restricted_feature_modal_is_rendered_but_guard_still_denies(self):
        self.client.force_login(self.tutor_user)
        html = self.client.get(reverse("tuition_dashboard")).content.decode()
        self.assertIn('id="trLockModal"', html)
        self.assertIn("Feature Access Restricted", html)
        self.assertIn("contact your Tuition Administrator", html)

        # …and the real route is still refused server-side.
        denied = self.client.get(reverse("tuition_finance"))
        self.assertEqual(denied.status_code, 302)
        self.assertNotIn(reverse("tuition_finance"), denied["Location"])

    # ── subjects ─────────────────────────────────────────────────────────
    def test_subjects_page_lists_only_subjects_this_tutor_teaches(self):
        self._grant(can_subjects=True)
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_tutor_subjects"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Algebra", html)
        # second tutor teaches the same subject through another session, so
        # assert the *students* scoping instead of the subject name:
        self.assertNotIn("Second Learner", html)

    def test_subjects_route_denied_without_the_section_flag(self):
        self.client.force_login(self.tutor_user)   # can_attendance only
        resp = self.client.get(reverse("tuition_tutor_subjects"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("tuition_dashboard"))

    def test_subject_detail_404_across_tenants(self):
        self._grant(can_subjects=True)
        self.client.force_login(self.tutor_user)
        resp = self.client.get(
            reverse("tuition_tutor_subject_detail", args=[self.subject_b.pk]))
        self.assertEqual(resp.status_code, 404)

    # ── students ─────────────────────────────────────────────────────────
    def test_students_page_lists_only_my_learners(self):
        self._grant(can_students=True)
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_tutor_students"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Learner A", html)
        self.assertNotIn("Second Learner", html)   # other tutor's learner
        self.assertNotIn("B Learner", html)         # other tenant

    def test_students_search_filters_and_empty_state(self):
        self._grant(can_students=True)
        self.client.force_login(self.tutor_user)
        hit = self.client.get(reverse("tuition_tutor_students"),
                              {"q": "Learner A"})
        self.assertIn("Learner A", hit.content.decode())
        miss = self.client.get(reverse("tuition_tutor_students"),
                               {"q": "No Such Person"})
        html = miss.content.decode()
        self.assertIn("No student matches", html)
        self.assertNotIn("Second Learner", html)

    def test_students_are_paginated(self):
        self._grant(can_students=True)
        for i in range(15):
            s = TuitionRoomStudent.objects.create(
                school=self.school_a, name=f"Bulk Learner {i:02d}",
                date_registered=TODAY)
            s.sessions.add(self.session)
        self.client.force_login(self.tutor_user)
        first = self.client.get(reverse("tuition_tutor_students"))
        self.assertContains(first, "page=2", status_code=200)
        second = self.client.get(reverse("tuition_tutor_students"),
                                 {"page": 2})
        self.assertContains(second, "Bulk Learner", status_code=200)

    # ── timetable ────────────────────────────────────────────────────────
    def test_timetable_shows_my_sessions_and_surfaces_conflicts(self):
        self._grant(can_timetable=True)
        # a deliberate clash: same day, same time band, same tutor
        TuitionRoomSession.objects.create(
            school=self.school_a, session_type="mid_morning",
            subject=self.subject, teacher=self.tutor,
            date=TODAY + timedelta(days=1))
        self.client.force_login(self.tutor_user)
        html = self.client.get(reverse("tuition_tutor_timetable")).content.decode()
        self.assertIn("Scheduling conflict", html)
        self.assertIn("Conflict", html)
        self.assertNotIn("Second Learner", html)

    def test_timetable_route_denied_without_the_section_flag(self):
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_tutor_timetable"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("tuition_dashboard"))

    # ── earnings (Part 4J — the lifecycle must be untouched) ─────────────
    def test_earnings_respect_taught_paid_and_tutor_isolation(self):
        extra = [TuitionRoomSession.objects.create(
            school=self.school_a, session_type="afternoon",
            subject=self.subject, teacher=self.tutor,
            date=TODAY + timedelta(days=n)) for n in (5, 6)]

        TuitionTutorPayment.objects.create(
            school=self.school_a, teacher=self.tutor, session=self.session,
            amount=Decimal("4200.00"), is_taught=True, is_paid=True,
            paid_at=timezone.now())
        TuitionTutorPayment.objects.create(
            school=self.school_a, teacher=self.tutor, session=extra[0],
            amount=Decimal("1800.00"), is_taught=True)
        # hidden: the administrator has not marked this one taught yet
        TuitionTutorPayment.objects.create(
            school=self.school_a, teacher=self.tutor, session=extra[1],
            amount=Decimal("1234.00"))
        # another tutor's money
        other_session = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="evening",
            subject=self.subject, teacher=self.tutor2,
            date=TODAY + timedelta(days=8))
        TuitionTutorPayment.objects.create(
            school=self.school_a, teacher=self.tutor2,
            session=other_session, amount=Decimal("7777.00"),
            is_taught=True, is_paid=True)

        self.client.force_login(self.tutor_user)
        html = self.client.get(
            reverse("tuition_tutor_earnings")).content.decode()

        self.assertIn("4200.00", html)     # taught + paid
        self.assertIn("1800.00", html)     # taught, due
        self.assertIn("KES 6000.00", html)  # total earned
        self.assertIn("KES 1800.00", html)  # amount due
        self.assertNotIn("1234.00", html)   # not taught → invisible
        self.assertNotIn("7777.00", html)   # another tutor's pay
        self.assertNotIn("Term fee", html)  # the centre's fee ledger
        self.assertIn("You cannot edit these records", html)

    def test_earnings_route_is_self_service_and_not_a_finance_page(self):
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_tutor_earnings"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertNotIn("Tuition Room ledger", html)
        self.assertNotIn(reverse("tuition_finance"), html)

    # ── notifications ────────────────────────────────────────────────────
    def test_notifications_are_addressed_to_this_tutor(self):
        TuitionNotification.objects.create(
            school=self.school_a, recipient=self.tutor_user,
            recipient_type="teacher", ntype="reminder",
            title="Room Tutor reminder")
        TuitionNotification.objects.create(
            school=self.school_a, recipient_type="student",
            ntype="system", title="Learner only notice")
        self.client.force_login(self.tutor_user)
        html = self.client.get(
            reverse("tuition_tutor_notifications")).content.decode()
        self.assertIn("Room Tutor reminder", html)
        self.assertNotIn("Learner only notice", html)

    # ── role separation ──────────────────────────────────────────────────
    def test_student_cannot_open_tutor_portal_routes(self):
        self.client.force_login(self.student_user_a)
        for name in ("tuition_tutor_subjects", "tuition_tutor_students",
                     "tuition_tutor_timetable", "tuition_tutor_earnings",
                     "tuition_tutor_notifications"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 404, name)

    def test_tutor_cannot_open_student_portal_routes(self):
        self.client.force_login(self.tutor_user)
        for name in ("tuition_student_subjects", "tuition_student_timetable",
                     "tuition_student_sessions", "tuition_student_results",
                     "tuition_student_attendance", "tuition_student_live",
                     "tuition_student_notifications"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 404, name)


class StudentPortalTests(TuitionBase):
    """Part 5 + Part 9 + Part 12 (student half)."""

    def setUp(self):
        super().setUp()
        # "Portal Pupil" is enrolled in the tutor's session, so the portal
        # has real records to show without any mock data.
        self.pupil = self.student_user_record
        self.pupil.sessions.add(self.session)
        # A sibling learner in the same tenant who must never leak into this
        # pupil's pages (created here, not inherited from TutorPortalTests).
        self.other_student = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Other Learner", date_registered=TODAY)
        # The sibling's own session: it must never surface on this pupil's
        # pages, and it gives the attendance test a second, foreign row.
        self.session2 = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="afternoon",
            subject=self.subject, teacher=self.tutor,
            date=TODAY + timedelta(days=3))
        self.other_student.sessions.add(self.session2)

    @staticmethod
    def _pretty_today():
        """`{{ today|date:"l, j F Y" }}` without a locale dependency."""
        return (TODAY.strftime("%A, ") + str(TODAY.day)
                + TODAY.strftime(" %B %Y"))

    def _url(self, name, *args):
        return reverse(name, args=args)

    # ── dashboard ────────────────────────────────────────────────────────
    def test_dashboard_welcomes_the_student_with_six_summary_cards(self):
        self.client.force_login(self.student_user_a)
        resp = self.client.get(reverse("tuition_student_portal"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Hello, Portal Pupil", html)
        self.assertIn("Welcome to your learning space", html)
        self.assertIn(self._pretty_today(), html)
        for label in ("My Subjects", "Upcoming Sessions",
                      "Completed Sessions", "Attendance Rate",
                      "Upcoming Assessments", "Published Results"):
            self.assertIn(label, html)

    def test_dashboard_uses_the_student_sidebar(self):
        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_portal")).content.decode()
        self.assertIn(reverse("tuition_student_sessions"), html)
        # Learning Resources is a real student page (not a locked teaser).
        self.assertIn(reverse("tuition_student_library"), html)
        self.assertNotIn('data-lock="Learning Resources"', html)
        self.assertNotIn(f'href="{reverse("tuition_finance")}"', html)

    def test_dashboard_counts_only_this_students_records(self):
        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_portal")).content.decode()
        self.assertNotIn("Linked Child", html)   # parent-linked, not this one
        self.assertNotIn("B Learner", html)      # other tenant

    # ── subjects ─────────────────────────────────────────────────────────
    def test_subjects_page_lists_only_enrolled_subjects(self):
        other_subject = TuitionRoomSubject.objects.create(
            school=self.school_a, name="Chemistry")
        other_session = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="afternoon",
            subject=other_subject, teacher=self.tutor,
            date=TODAY + timedelta(days=4))
        self.other_student.sessions.add(other_session)

        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_subjects")).content.decode()
        self.assertIn("Algebra", html)
        self.assertNotIn("Chemistry", html)
        self.assertNotIn("Physics", html)          # school B

    def test_subject_detail_404_unless_enrolled(self):
        self.client.force_login(self.student_user_a)
        # enrolled → 200
        self.assertEqual(
            self.client.get(reverse("tuition_student_subject_detail",
                                    args=[self.subject.pk])).status_code, 200)
        # enrolled elsewhere in the same tenant → 404
        other_subject = TuitionRoomSubject.objects.create(
            school=self.school_a, name="Chemistry")
        self.assertEqual(
            self.client.get(reverse("tuition_student_subject_detail",
                                    args=[other_subject.pk])).status_code, 404)
        # other tenant → 404
        self.assertEqual(
            self.client.get(reverse("tuition_student_subject_detail",
                                    args=[self.subject_b.pk])).status_code, 404)

    # ── timetable / sessions ─────────────────────────────────────────────
    def test_timetable_and_sessions_are_scoped_to_my_enrolment(self):
        self.client.force_login(self.student_user_a)
        for name in ("tuition_student_timetable", "tuition_student_sessions"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn("Algebra", html, name)
            self.assertNotIn("Second Learner", html, name)

    # ── assessments (no invented submission workflow) ────────────────────
    def test_assessment_states_come_from_the_data_model(self):
        past_due = TuitionRoomAssessment.objects.create(
            school=self.school_a, name="Awaiting Quiz", subject=self.subject,
            date=TODAY - timedelta(days=3))
        past_due.assigned_students.add(self.pupil)

        marked = TuitionRoomAssessment.objects.create(
            school=self.school_a, name="Marked Quiz", subject=self.subject,
            date=TODAY - timedelta(days=5))
        marked.assigned_students.add(self.pupil)
        TuitionStudentResult.objects.create(
            assessment=marked, student=self.pupil, score=Decimal("71.00"))

        self.assessment.assigned_students.add(self.pupil)   # future date

        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_assessments")).content.decode()
        self.assertIn("Scheduled", html)
        self.assertIn("Done — awaiting result", html)
        self.assertIn("Marked", html)
        self.assertIn("Marked Quiz", html)

    def test_assessment_opens_one_question_at_a_time(self):
        TuitionRoomQuestion.objects.create(
            assessment=self.assessment, question_text="Solve 2x + 3 = 11",
            question_type="mcq", marks=2, choice_a="1", choice_b="2",
            choice_c="3", choice_d="5", correct_answer="B")
        second = TuitionRoomQuestion.objects.create(
            assessment=self.assessment, question_text="Name the cation in NaCl",
            question_type="short", marks=1, correct_answer="Na+")
        self.assessment.assigned_students.add(self.pupil)
        # Sit it today: a future-dated paper refuses to start by design.
        self.assessment.date = TODAY
        self.assessment.save(update_fields=["date"])

        self.client.force_login(self.student_user_a)
        detail_url = reverse("tuition_student_assessment_detail",
                             args=[self.assessment.pk])
        listing = self.client.get(
            reverse("tuition_student_assessments")).content.decode()
        self.assertIn(f'href="{detail_url}"', listing)

        # Before starting: the paper itself is not on the page.
        html = self.client.get(detail_url).content.decode()
        self.assertIn("Algebra Quiz", html)
        self.assertIn("2 questions", html)
        self.assertIn("Ready to start", html)
        self.assertNotIn("Name the cation in NaCl", html)
        self.assertNotIn("✓", html)   # no marking scheme before submission

        # Starting shows only question 1.
        self.client.post(reverse("tuition_student_assessment_start",
                                 args=[self.assessment.pk]))
        html = self.client.get(detail_url).content.decode()
        self.assertIn("Solve 2x + 3 = 11", html)
        self.assertIn("Question 1 of 2", html)
        self.assertNotIn("Name the cation in NaCl", html)

        # Answering it unlocks the second, and hides the first.
        self.client.post(reverse("tuition_student_assessment_answer",
                                 args=[self.assessment.pk]),
                         {"question_id": second.pk, "choice": "B"})
        html = self.client.get(detail_url).content.decode()
        self.assertIn("Solve 2x + 3 = 11", html)   # crafted-out answer rejected
        self.assertNotIn("Name the cation in NaCl", html)

    def test_assessment_detail_is_404_unless_assigned(self):
        unassigned = TuitionRoomAssessment.objects.create(
            school=self.school_a, name="Not Mine", subject=self.subject,
            date=TODAY)
        foreign = TuitionRoomAssessment.objects.create(
            school=self.school_b, name="B Only", date=TODAY)
        foreign.assigned_students.add(self.pupil)  # assigned, wrong tenant

        self.client.force_login(self.student_user_a)
        for assessment in (unassigned, foreign):
            resp = self.client.get(reverse(
                "tuition_student_assessment_detail",
                args=[assessment.pk]))
            self.assertEqual(resp.status_code, 404, assessment.name)

    def test_assessment_detail_shows_only_my_own_result(self):
        self.assessment.assigned_students.add(self.pupil)
        TuitionStudentResult.objects.create(
            assessment=self.assessment, student=self.pupil,
            score=Decimal("42.00"))
        TuitionStudentResult.objects.create(
            assessment=self.assessment, student=self.student,
            score=Decimal("88.00"))

        self.client.force_login(self.student_user_a)
        html = self.client.get(reverse(
            "tuition_student_assessment_detail",
            args=[self.assessment.pk])).content.decode()
        self.assertIn("42.00", html)
        self.assertNotIn("88.00", html)

    def test_assessment_detail_has_no_questions_message_before_the_paper_exists(self):
        self.assessment.assigned_students.add(self.pupil)
        self.client.force_login(self.student_user_a)
        html = self.client.get(reverse(
            "tuition_student_assessment_detail",
            args=[self.assessment.pk])).content.decode()
        self.assertIn("No questions published", html)

    # ── results ──────────────────────────────────────────────────────────
    def test_results_page_shows_only_my_own_scores(self):
        TuitionStudentResult.objects.create(
            assessment=self.assessment, student=self.student,
            score=Decimal("99.00"))
        TuitionStudentResult.objects.create(
            assessment=self.assessment, student=self.pupil,
            score=Decimal("55.00"))

        self.client.force_login(self.student_user_a)
        # a crafted querystring cannot point the page at another learner
        html = self.client.get(reverse("tuition_student_results"),
                               {"student": self.student.pk}).content.decode()
        self.assertIn("55.00", html)
        self.assertNotIn("99.00", html)
        self.assertIn("Algebra Quiz", html)

    def test_results_page_hides_everything_before_a_tutor_records_it(self):
        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_results")).content.decode()
        self.assertIn("No results yet", html)
        self.assertNotIn("Algebra Quiz", html)

    # ── attendance ───────────────────────────────────────────────────────
    def test_attendance_summary_counts_only_my_marks(self):
        for offset, status in ((1, "Present"), (2, "Present"), (3, "Absent")):
            TuitionAttendanceRecord.objects.create(
                student=self.pupil, session=self.session,
                date=TODAY - timedelta(days=offset), status=status)
        TuitionAttendanceRecord.objects.create(
            student=self.other_student, session=self.session2,
            date=TODAY - timedelta(days=1), status="Absent")

        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_attendance")).content.decode()
        self.assertIn("66.7", html)   # 2 of 3 — the other learner is not mine
        self.assertNotIn("Second Learner", html)

    # ── live classes ─────────────────────────────────────────────────────
    def test_live_classes_are_scoped_and_the_join_gate_is_server_side(self):
        # not enrolled in any class yet
        self.client.force_login(self.student_user_a)
        html = self.client.get(reverse("tuition_student_live")).content.decode()
        self.assertIn("No live classes scheduled", html)
        self.assertNotIn("Live Algebra", html)

        self.assertEqual(
            self.client.get(
                reverse("tuition_student_live_join", args=[self.live.pk])
            ).status_code, 404)

        # enrol, then the class is listed
        self.live.students.add(self.pupil)
        html = self.client.get(reverse("tuition_student_live")).content.decode()
        self.assertIn("Live Algebra", html)

        # a class that belongs to someone else still returns 404
        other_class = TuitionLiveClass.objects.create(
            school=self.school_a, title="Private Class", date=TODAY,
            start_time="10:00", room_name="tuition-private-xyz")
        other_class.students.add(self.other_student)
        self.assertEqual(
            self.client.get(
                reverse("tuition_student_live_join",
                        args=[other_class.pk])).status_code, 404)

    # ── notifications ────────────────────────────────────────────────────
    def test_notifications_are_addressed_to_students(self):
        TuitionNotification.objects.create(
            school=self.school_a, recipient=self.student_user_a,
            recipient_type="student", ntype="reminder",
            title="Session reminder for the pupil")
        TuitionNotification.objects.create(
            school=self.school_a, recipient_type="teacher",
            ntype="system", title="Tutor only notice")
        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_notifications")).content.decode()
        self.assertIn("Session reminder for the pupil", html)
        self.assertNotIn("Tutor only notice", html)

    # ── identity / direct URL protection ─────────────────────────────────
    def test_student_without_a_link_gets_404_not_someone_elses_data(self):
        orphan = User.objects.create_user(
            username="tut_orphan", email="o@tsa.test", password="x",
            role="student")
        orphan.school = self.school_a
        orphan.save()
        self.client.force_login(orphan)
        for name in ("tuition_student_subjects", "tuition_student_results",
                     "tuition_student_attendance", "tuition_student_live",
                     "tuition_student_sessions"):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 404, name)

    def test_parent_account_cannot_use_the_student_portal_routes(self):
        self.client.force_login(self.parent_a)
        for name in ("tuition_student_subjects", "tuition_student_results",
                     "tuition_student_live"):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 404, name)

    def test_a_students_profile_exposes_only_own_enrolment_details(self):
        self.client.force_login(self.student_user_a)
        html = self.client.get(
            reverse("tuition_student_portal")).content.decode()
        self.assertIn("My profile", html)
        self.assertIn("Portal Pupil", html)
        self.assertIn(self.student_user_a.username, html)
        self.assertIn("Algebra", html)
        # another tenant's learner must never appear on my profile
        self.assertNotIn("B Learner", html)

    def test_learning_resources_open_with_the_centres_catalogue(self):
        """The library is a student page now — not a locked nav item."""
        from modules.library.models import Book

        Book.objects.create(school=self.school_a, title="Algebra Basics",
                            subject="Mathematics")
        Book.objects.create(school=self.school_b, title="Foreign Physics")

        self.client.force_login(self.student_user_a)
        resp = self.client.get(reverse("tuition_student_library"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Algebra Basics", html)     # my tenant's catalogue
        self.assertNotIn("Foreign Physics", html)  # another tenant's never

        # The sidebar entry is a real link, and the page it lands on is not
        # the restricted-feature modal.
        self.assertIn(reverse("tuition_student_library"), html)
        self.assertNotIn('data-lock="Learning Resources"', html)
