"""Online assessment sitting — timing, sequencing, marking, pass mark, formulas.

Pins the behaviour the student portal promises:

* one question at a time, next unlocks only after the current is answered,
  and a crafted POST cannot answer ahead or reopen a locked question;
* a server-side deadline built from the tutor's duration + extra time, with
  submission refused (and the attempt closed) once it has passed;
* untimed papers simply never expire;
* automatic marking on submission, a pass/fail outcome against the tutor's
  pass mark, visible to the student straight away;
* maths/chemistry notation rendered safely.
"""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    TuitionAssessmentAttempt,
    TuitionAssessmentResponse,
    TuitionRoomAssessment,
    TuitionRoomQuestion,
    TuitionStudentResult,
)
from .templatetags.formula_tags import render_formula
from .tests_tuition_security import TuitionBase

TODAY = timezone.localdate()


class ExamSittingBase(TuitionBase):
    def setUp(self):
        super().setUp()
        self.exam = TuitionRoomAssessment.objects.create(
            school=self.school_a, name="CAT 3", subject=self.subject,
            examiner_name="Ms Examiner", date=TODAY,
            duration_minutes=20, extra_minutes=5, pass_mark=50)
        self.exam.assigned_students.add(self.student_user_record)
        self.q1 = TuitionRoomQuestion.objects.create(
            assessment=self.exam, question_text="Solve 2x + 3 = 11",
            question_type="mcq", marks=2, choice_a="2", choice_b="4",
            choice_c="5", choice_d="7", correct_answer="B")
        self.q2 = TuitionRoomQuestion.objects.create(
            assessment=self.exam, question_text="Write the formula of water",
            question_type="short", marks=2, correct_answer="H_2O")
        self.detail_url = reverse("tuition_student_assessment_detail",
                                  args=[self.exam.pk])
        self.start_url = reverse("tuition_student_assessment_start",
                                 args=[self.exam.pk])
        self.answer_url = reverse("tuition_student_assessment_answer",
                                  args=[self.exam.pk])
        self.submit_url = reverse("tuition_student_assessment_submit",
                                  args=[self.exam.pk])

    def _start(self):
        self.client.force_login(self.student_user_a)
        self.client.post(self.start_url)
        return TuitionAssessmentAttempt.objects.get(
            assessment=self.exam, student=self.student_user_record)

    def _answer(self, question, **data):
        payload = {"question_id": question.pk}
        payload.update(data)
        return self.client.post(self.answer_url, payload)


class SequencingTests(ExamSittingBase):
    def test_only_the_current_question_is_served(self):
        attempt = self._start()
        html = self.client.get(self.detail_url).content.decode()
        self.assertIn("Solve 2x + 3 = 11", html)
        self.assertIn("Question 1 of 2", html)
        self.assertNotIn("Write the formula of water", html)
        self.assertEqual(attempt.status, "in_progress")

    def test_answering_unlocks_the_next_and_locks_the_previous(self):
        self._start()
        self._answer(self.q1, choice="B")
        html = self.client.get(self.detail_url).content.decode()
        self.assertIn("Write the formula of water", html)
        self.assertIn("Question 2 of 2", html)
        self.assertNotIn("Solve 2x + 3 = 11", html)

    def test_crafted_post_cannot_answer_ahead(self):
        self._start()
        resp = self._answer(self.q2, answer_text="H_2O")
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(
            TuitionAssessmentResponse.objects.filter(question=self.q2).exists())
        # The open question is still the first one.
        self.assertIn("Solve 2x + 3 = 11",
                      self.client.get(self.detail_url).content.decode())

    def test_answer_requires_a_started_attempt(self):
        self.client.force_login(self.student_user_a)
        self._answer(self.q1, choice="B")
        self.assertFalse(TuitionAssessmentResponse.objects.exists())

    def test_answering_everything_offers_the_submit_button(self):
        self._start()
        self._answer(self.q1, choice="B")
        self._answer(self.q2, answer_text="H_2O")
        html = self.client.get(self.detail_url).content.decode()
        self.assertIn("All questions answered", html)
        self.assertIn("Submit assessment", html)

    def test_blank_answer_is_rejected(self):
        self._start()
        self._answer(self.q1, choice="")
        self.assertFalse(TuitionAssessmentResponse.objects.exists())
        self._answer(self.q1, choice="B")
        self._answer(self.q2, answer_text="   ")
        self.assertFalse(
            TuitionAssessmentResponse.objects.filter(question=self.q2).exists())


class MarkingTests(ExamSittingBase):
    def test_mcq_and_written_answers_are_marked_on_submission(self):
        self._start()
        self._answer(self.q1, choice="B")            # correct, 2 marks
        self._answer(self.q2, answer_text="h2o")     # normalised match, 2 marks
        self.client.post(self.submit_url)

        result = TuitionStudentResult.objects.get(
            assessment=self.exam, student=self.student_user_record)
        self.assertEqual(result.score, Decimal("4"))
        self.assertEqual(result.percent(), 100.0)
        self.assertTrue(result.passed())

        html = self.client.get(self.detail_url).content.decode()
        self.assertIn("Pass", html)
        self.assertIn("100.0%", html)

    def test_wrong_answers_fail_against_the_pass_mark(self):
        self.exam.pass_mark = 60
        self.exam.save(update_fields=["pass_mark"])
        self._start()
        self._answer(self.q1, choice="A")            # wrong
        self._answer(self.q2, answer_text="CO2")     # wrong
        self.client.post(self.submit_url)

        result = TuitionStudentResult.objects.get(
            assessment=self.exam, student=self.student_user_record)
        self.assertEqual(result.score, Decimal("0"))
        self.assertFalse(result.passed())
        html = self.client.get(self.detail_url).content.decode()
        self.assertIn("Fail", html)

    def test_result_reaches_my_results_page(self):
        self._start()
        self._answer(self.q1, choice="B")
        self.client.post(self.submit_url)
        html = self.client.get(reverse("tuition_student_results")).content.decode()
        self.assertIn("CAT 3", html)
        self.assertIn("50.0%", html)


class TimingTests(ExamSittingBase):
    def test_deadline_includes_the_extra_time(self):
        attempt = self._start()
        self.assertIsNotNone(attempt.expires_at)
        allowed = (attempt.expires_at - attempt.started_at).total_seconds() / 60
        self.assertAlmostEqual(allowed, 25, delta=1)

    def test_untimed_paper_never_expires(self):
        self.exam.duration_minutes = None
        self.exam.extra_minutes = 0
        self.exam.save(update_fields=["duration_minutes", "extra_minutes"])
        attempt = self._start()
        self.assertIsNone(attempt.expires_at)
        # Backdate the start by days — still fine.
        TuitionAssessmentAttempt.objects.filter(pk=attempt.pk).update(
            started_at=timezone.now() - timedelta(days=3))
        attempt.refresh_from_db()
        self._answer(self.q1, choice="B")
        self.assertTrue(TuitionAssessmentResponse.objects
                        .filter(attempt=attempt, question=self.q1).exists())

    def test_submission_after_time_is_refused(self):
        attempt = self._start()
        past = timezone.now() - timedelta(minutes=1)
        TuitionAssessmentAttempt.objects.filter(pk=attempt.pk).update(
            started_at=past - timedelta(minutes=25), expires_at=past)
        self._answer(self.q1, choice="B")
        resp = self.client.post(self.submit_url, follow=True)
        html = resp.content.decode()

        self.assertIn("Time is up", html)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "expired")
        self.assertFalse(TuitionStudentResult.objects
                         .filter(assessment=self.exam).exists())

    def test_answers_are_refused_after_time(self):
        attempt = self._start()
        past = timezone.now() - timedelta(minutes=1)
        TuitionAssessmentAttempt.objects.filter(pk=attempt.pk).update(
            started_at=past - timedelta(minutes=25), expires_at=past)
        self._answer(self.q1, choice="B")
        self.assertFalse(TuitionAssessmentResponse.objects
                         .filter(attempt=attempt).exists())

    def test_extra_time_keeps_the_paper_open_after_the_main_duration(self):
        attempt = self._start()
        started = timezone.now() - timedelta(minutes=22)   # past 20, inside 25
        TuitionAssessmentAttempt.objects.filter(pk=attempt.pk).update(
            started_at=started,
            expires_at=started + timedelta(minutes=25))
        self._answer(self.q1, choice="B")
        self.assertTrue(TuitionAssessmentResponse.objects
                        .filter(attempt=attempt, question=self.q1).exists())


class SetupTests(ExamSittingBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin_a)

    def test_creating_an_assessment_stores_extra_time_and_pass_mark(self):
        self.client.post(reverse("tuition_assessment"), {
            "name": "End of Term", "date": TODAY.isoformat(),
            "subject": self.subject.pk, "examiner_name": "Tutor",
            "duration_minutes": "30", "extra_minutes": "10", "pass_mark": "70",
        })
        created = TuitionRoomAssessment.objects.get(name="End of Term")
        self.assertEqual(created.duration_minutes, 30)
        self.assertEqual(created.extra_minutes, 10)
        self.assertEqual(created.pass_mark, 70)
        self.assertEqual(created.total_allowed_minutes, 40)
        self.assertTrue(created.is_timed)

    def test_untimed_checkbox_wins_over_a_duration(self):
        self.client.post(reverse("tuition_assessment"), {
            "name": "Open Book", "date": TODAY.isoformat(),
            "examiner_name": "Tutor", "duration_minutes": "45", "untimed": "on",
        })
        created = TuitionRoomAssessment.objects.get(name="Open Book")
        self.assertIsNone(created.duration_minutes)
        self.assertFalse(created.is_timed)

    def test_sitting_rules_can_be_edited_after_creation(self):
        self.client.post(reverse("tuition_assessment_detail", args=[self.exam.pk]), {
            "action": "update_settings", "duration_minutes": "45",
            "extra_minutes": "15", "pass_mark": "65",
        })
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.duration_minutes, 45)
        self.assertEqual(self.exam.extra_minutes, 15)
        self.assertEqual(self.exam.pass_mark, 65)

        self.client.post(reverse("tuition_assessment_detail", args=[self.exam.pk]), {
            "action": "update_settings", "untimed": "on", "pass_mark": "40",
        })
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.duration_minutes)
        self.assertEqual(self.exam.pass_mark, 40)


class LiveRulesTests(ExamSittingBase):
    """Rules are adjustable while the paper is being sat, not frozen at setup."""

    def _update(self, **rules):
        payload = {"action": "update_settings", "pass_mark": "50"}
        payload.update(rules)
        return self.client.post(
            reverse("tuition_assessment_detail", args=[self.exam.pk]), payload)

    def _expire(self, attempt):
        past = timezone.now() - timedelta(minutes=1)
        TuitionAssessmentAttempt.objects.filter(pk=attempt.pk).update(
            started_at=past - timedelta(minutes=25), expires_at=past)

    def test_an_admin_can_extend_a_sitting_already_in_progress(self):
        attempt = self._start()
        started = attempt.started_at
        self.client.force_login(self.admin_a)
        self._update(duration_minutes="60", extra_minutes="10")
        attempt.refresh_from_db()
        allowed = (attempt.expires_at - started).total_seconds() / 60
        self.assertAlmostEqual(allowed, 70, delta=1)

    def test_a_tutor_with_assessment_access_can_change_the_time(self):
        from .models import TuitionTeacherAccess
        TuitionTeacherAccess.objects.filter(
            pk=self.tutor_access.pk).update(can_assessment=True)
        self.client.force_login(self.tutor_user)
        resp = self._update(duration_minutes="90")
        self.assertEqual(resp.status_code, 302)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.duration_minutes, 90)

    def test_extra_time_reopens_a_paper_that_ran_out(self):
        attempt = self._start()
        self._expire(attempt)
        self._answer(self.q1, choice="B")          # refused, closes the attempt
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "expired")

        self.client.force_login(self.admin_a)
        self._update(duration_minutes="60")

        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "in_progress")
        self.client.force_login(self.student_user_a)
        self._answer(self.q1, choice="B")
        self.assertTrue(TuitionAssessmentResponse.objects
                        .filter(attempt=attempt, question=self.q1).exists())

    def test_shortening_time_closes_a_sitting_on_the_next_read(self):
        attempt = self._start()
        # Ten minutes into the paper the old 25-minute window is still open…
        TuitionAssessmentAttempt.objects.filter(pk=attempt.pk).update(
            started_at=timezone.now() - timedelta(minutes=10))
        attempt.refresh_from_db()
        self.client.force_login(self.student_user_a)
        self.client.get(self.detail_url)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "in_progress")

        # …until the tutor cuts the paper to one minute, measured from that
        # same start: the deadline is now nine minutes ago.
        self.client.force_login(self.admin_a)
        self._update(duration_minutes="1", extra_minutes="0")
        attempt.refresh_from_db()
        self.assertEqual(attempt.expires_at, attempt.started_at + timedelta(minutes=1))

        self.client.force_login(self.student_user_a)
        self.client.get(self.detail_url)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "expired")

    def test_marked_papers_and_their_results_are_not_touched(self):
        attempt = self._start()
        self._answer(self.q1, choice="B")
        self._answer(self.q2, answer_text="H2O")
        self.client.post(self.submit_url)
        result = TuitionStudentResult.objects.get(
            assessment=self.exam, student=self.student_user_record)
        score = result.score

        self.client.force_login(self.admin_a)
        self._update(duration_minutes="5", extra_minutes="0")

        attempt.refresh_from_db()
        result.refresh_from_db()
        self.assertEqual(attempt.status, "submitted")
        self.assertEqual(result.score, score)

    def test_switching_to_untimed_clears_every_open_deadline(self):
        attempt = self._start()
        self.client.force_login(self.admin_a)
        self._update(untimed="on")
        attempt.refresh_from_db()
        self.assertIsNone(attempt.expires_at)


class FormulaTests(TestCase):
    def test_subscripts_superscripts_and_arrows(self):
        html = str(render_formula("H_2O + x^2 -> Ca(OH)_{2}"))
        self.assertIn("H<sub>2</sub>O", html)
        self.assertIn("x<sup>2</sup>", html)
        self.assertIn("→", html)
        self.assertIn("(OH)<sub>2</sub>", html)

    def test_fractions_roots_and_markup_are_safe(self):
        html = str(render_formula(r"\frac{a}{b} + \sqrt{x} <script>alert(1)</script>"))
        self.assertIn("frm-frac", html)
        self.assertIn("√(x)", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_plain_words_are_left_alone(self):
        html = str(render_formula("student_name stays as written"))
        self.assertNotIn("<sub>", html)
