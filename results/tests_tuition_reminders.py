"""Tests for the Tuition Room session reminder command (Phase 1)."""
from datetime import date, datetime, timedelta

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from results.management.commands.send_tuition_reminders import (
    generate_reminders,
    reminder_dedup_key,
    reminder_window,
    session_start_dt,
)
from results.models import (
    School,
    TuitionNotification,
    TuitionRoomSession,
    TuitionRoomStudent,
    TuitionRoomSubject,
    TuitionStudentUserLink,
)
from results.models import User


class ReminderWindowTests(TestCase):
    def test_session_start_is_aware_and_matches_type_data(self):
        school = School.objects.create(name="S")
        session = TuitionRoomSession.objects.create(
            school=school, session_type="mid_morning", date=date(2026, 10, 1))
        start = session_start_dt(session)
        self.assertEqual(start.hour, 9)
        self.assertIsNotNone(start.tzinfo)

    def test_window_bounds(self):
        school = School.objects.create(name="S")
        session = TuitionRoomSession.objects.create(
            school=school, session_type="mid_morning", date=date(2026, 10, 1))
        lo, hi = reminder_window(session, 24)
        self.assertEqual((hi - lo).total_seconds(), 3600)


class GenerateRemindersTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Remind Academy")
        self.student_user = User.objects.create_user(
            username="stu_remind", password="pass12345", role="student", school=self.school)
        self.parent_user = User.objects.create_user(
            username="parent_remind", password="pass12345", role="parent", school=self.school)
        self.student = TuitionRoomStudent.objects.create(
            school=self.school, name="Reminded Kid",
            date_registered=timezone.now().date())
        TuitionStudentUserLink.objects.create(
            tuition_student=self.student, parent=self.parent_user,
            student_user=self.student_user)
        self.subject = TuitionRoomSubject.objects.create(school=self.school, name="Maths")
        # Session starts tomorrow 09:00 local -> both leads can be hit by
        # shifting `now` in tests.
        self.session = TuitionRoomSession.objects.create(
            school=self.school, session_type="mid_morning",
            date=timezone.localtime().date() + timedelta(days=1))
        self.session.enrolled_students.add(self.student)

    def _now_at(self, hours_before_start):
        start = session_start_dt(self.session)
        return start - timedelta(hours=hours_before_start)

    def test_24h_and_1h_reminders_created_for_student_and_parent(self):
        # Inside the 24h window (T-24 .. T-23)
        now = self._now_at(23.5)
        summary = generate_reminders(now=now)
        # 1 recipient pair x 2 (student + parent) = 2 rows
        self.assertEqual(summary["created"], 2, summary)
        # 1h lead not due yet
        self.assertNotIn("1h", summary["leads"])

        # Advance into the 1h window (T-1 .. T0) on the session day
        now2 = self._now_at(0.5)
        summary2 = generate_reminders(now=now2)
        self.assertEqual(summary2["created"], 2, summary2)
        self.assertEqual(summary2["leads"].get("1h"), 2)

        self.assertEqual(TuitionNotification.objects.count(), 4)
        self.assertEqual(
            TuitionNotification.objects.filter(ntype="reminder").count(), 4)
        types = set(TuitionNotification.objects.values_list("recipient_type", flat=True))
        self.assertEqual(types, {"student", "parent"})

    def test_reruns_are_idempotent(self):
        now = self._now_at(23.5)
        generate_reminders(now=now)
        summary2 = generate_reminders(now=now)
        self.assertEqual(summary2["created"], 0)
        self.assertEqual(summary2["skipped_existing"], 2)
        self.assertEqual(TuitionNotification.objects.count(), 2)

    def test_no_recipients_is_counted_not_crashed(self):
        self.student.user_links.all().delete()
        now = self._now_at(23.5)
        summary = generate_reminders(now=now)
        self.assertEqual(summary["created"], 0)
        self.assertEqual(summary["no_recipients"], 1)

    def test_dry_run_writes_nothing(self):
        now = self._now_at(23.5)
        summary = generate_reminders(now=now, dry_run=True)
        self.assertEqual(summary["created"], 2)
        self.assertEqual(TuitionNotification.objects.count(), 0)

    def test_management_command_runs(self):
        now = self._now_at(23.5)
        with timezone.override(None):
            # Command uses localtime(); window maths is done inside
            # generate_reminders, so run it directly with a pinned clock.
            generate_reminders(now=now)
        self.assertEqual(TuitionNotification.objects.count(), 2)
        call_command("send_tuition_reminders", "--dry-run")

    def test_dedup_key_shape(self):
        key = reminder_dedup_key(
            self.session, self.student.pk, "24h", self.student_user.pk
        )
        self.assertTrue(key.startswith(
            f"tuition-reminder:24h:{self.session.pk}:{self.student.pk}:"))
        self.assertIn(str(self.student_user.pk), key)
        self.assertIn(self.session.date.isoformat(), key)

    def test_dedup_key_differs_per_recipient(self):
        """Student + parent rows coexist (dedup_key UNIQUE is per-row)."""
        k1 = reminder_dedup_key(
            self.session, self.student.pk, "24h", self.student_user.pk
        )
        k2 = reminder_dedup_key(
            self.session, self.student.pk, "24h", self.parent_user.pk
        )
        self.assertNotEqual(k1, k2)
