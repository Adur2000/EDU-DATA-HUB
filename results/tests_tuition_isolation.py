"""Tuition Management tenant isolation.

School B must never see School A's tuition learners, fees, assessments or
live classes — on a list page, by a typed URL, or through a crafted POST.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    School,
    SchoolFeatureAccess,
    TuitionAttendanceRecord,
    TuitionLiveClass,
    TuitionRoomAssessment,
    TuitionRoomFeeStructure,
    TuitionRoomSession,
    TuitionRoomStudent,
    TuitionRoomSubject,
)

User = get_user_model()
TODAY = timezone.localdate()


def _fix_schooladmin(user, school):
    """The legacy post_save signal back-fills SchoolAdmin with the FIRST
    school in the DB; tests with two tenants must pin the real one."""
    profile = getattr(user, "schooladmin", None)
    if profile is not None and profile.school_id != school.pk:
        profile.school = school
        profile.save(update_fields=["school"])


class TuitionTenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Tuition Tenant A", code="TIA")
        self.school_b = School.objects.create(name="Tuition Tenant B", code="TIB")
        for school in (self.school_a, self.school_b):
            SchoolFeatureAccess.objects.get_or_create(school=school)

        self.admin_a = self._admin("tia_admin", self.school_a)
        self.admin_b = self._admin("tib_admin", self.school_b)

        # School A records.
        self.subject_a = TuitionRoomSubject.objects.create(
            school=self.school_a, name="Algebra A")
        self.session_a = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="mid_morning",
            subject=self.subject_a, date=TODAY + timedelta(days=1))
        self.student_a = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Learner A", date_registered=TODAY)
        self.student_a.sessions.add(self.session_a)
        self.fee_a = TuitionRoomFeeStructure.objects.create(
            session=self.session_a, item_name="Term fee", amount=Decimal("5000"))
        self.assessment_a = TuitionRoomAssessment.objects.create(
            school=self.school_a, name="Algebra Quiz A", subject=self.subject_a,
            date=TODAY + timedelta(days=2))
        self.assessment_a.assigned_students.add(self.student_a)
        self.live_a = TuitionLiveClass.objects.create(
            school=self.school_a, title="Live Algebra A", date=TODAY,
            start_time="10:00", room_name="tuition-algebra-a")

        # School B records (the caller's own tenant).
        self.student_b = TuitionRoomStudent.objects.create(
            school=self.school_b, name="Learner B", date_registered=TODAY)

        self.client.force_login(self.admin_b)

    def _admin(self, username, school):
        user = User.objects.create_user(
            username=username, email=f"{username}@tuition.test", password="x",
            role="admin", school=school,
        )
        _fix_schooladmin(user, school)
        return user

    def test_students_page_lists_only_this_school(self):
        page = self.client.get(reverse("tuition_students"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Learner B")
        self.assertNotContains(page, "Learner A")

    def test_other_schools_assessment_is_not_reachable(self):
        page = self.client.get(
            reverse("tuition_assessment_detail", args=[self.assessment_a.pk]))
        self.assertEqual(page.status_code, 404)

    def test_other_schools_live_class_is_not_reachable(self):
        page = self.client.get(
            reverse("tuition_live_detail", args=[self.live_a.pk]))
        self.assertEqual(page.status_code, 404)

    def test_other_schools_student_cannot_be_edited(self):
        response = self.client.post(
            reverse("tuition_student_edit", args=[self.student_a.pk]),
            {"name": "Renamed By Tenant B", "date_registered": str(TODAY)},
        )
        self.assertEqual(response.status_code, 404)
        self.student_a.refresh_from_db()
        self.assertEqual(self.student_a.name, "Learner A")

    def test_other_schools_fee_cannot_be_deleted(self):
        self.client.post(reverse("tuition_finance"), {
            "action": "del_fee", "fee_id": self.fee_a.pk})
        self.assertTrue(
            TuitionRoomFeeStructure.objects.filter(pk=self.fee_a.pk).exists())

    def test_crafted_attendance_post_cannot_cross_schools(self):
        response = self.client.post(reverse("tuition_mark_attendance"), {
            "session_id": self.session_a.pk, "date": str(TODAY),
            "records": [{"student_id": self.student_a.pk, "status": "Present"}],
        }, content_type="application/json")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            TuitionAttendanceRecord.objects.filter(
                student=self.student_a).exists())

    def test_other_schools_session_cannot_be_deleted(self):
        self.client.post(
            reverse("tuition_delete_session", args=[self.session_a.pk]))
        self.assertTrue(
            TuitionRoomSession.objects.filter(pk=self.session_a.pk).exists())
