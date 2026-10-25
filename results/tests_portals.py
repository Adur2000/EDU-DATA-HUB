"""
Role portal tests: portal authentication (school-code logins), login
redirection by role, multi-tenant & family data isolation, and empty states.
"""
from __future__ import annotations

import datetime

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import (
    Attendance,
    Exam,
    Fee,
    FeeStructure,
    Result,
    School,
    SchoolClass,
    Stream,
    Student,
    Subject,
    Teacher,
    TimeSlot,
    Timetable,
    User,
)
from results.portal import (
    PortalBackend,
    provision_parent_account,
    provision_student_account,
    provision_teacher_account,
)


def _mk_school(code="GREENWD", name="Greenwood Academy"):
    return School.objects.create(name=name, code=code)


def _mk_class(school, name="Grade 9", stream_name="East"):
    stream = Stream.objects.create(school=school, name=stream_name)
    return SchoolClass.objects.create(school=school, name=name, stream=stream)


def _mk_student(school, cls, sid, name):
    return Student.objects.create(
        school=school, student_id=sid, name=name,
        student_class=cls, student_type="Day Scholar",
        parent_name="Parent of " + name, parent_phone="0712345678",
    )


def _mk_result(school, student, subject, exam, marks):
    return Result.objects.create(
        student=student, subject=subject, exam=exam, marks=marks, school=school,
    )


class PortalAuthTests(TestCase):
    def setUp(self):
        self.school = _mk_school()
        self.cls = _mk_class(self.school)
        self.student = _mk_student(self.school, self.cls, "S001", "Cynthia Tebian")
        self.student_user = provision_student_account(self.student)  # pw = S001
        self.parent_user = provision_parent_account(self.student)    # pw = phone

    def test_student_login_with_school_code(self):
        user = PortalBackend().authenticate(
            None, username="GREENWD:S001", password="S001")
        self.assertEqual(user, self.student_user)

    def test_student_login_case_insensitive(self):
        user = PortalBackend().authenticate(
            None, username="greenwd:s001", password="S001")
        self.assertEqual(user, self.student_user)

    def test_parent_login_with_school_code_and_phone(self):
        user = PortalBackend().authenticate(
            None, username="GREENWD:0712345678", password="0712345678")
        self.assertEqual(user, self.parent_user)

    def test_parent_login_normalized_phone(self):
        user = PortalBackend().authenticate(
            None, username="GREENWD:+254712345678", password="254712345678")
        self.assertEqual(user, self.parent_user)

    def test_wrong_password_rejected(self):
        self.assertIsNone(
            PortalBackend().authenticate(None, username="GREENWD:S001", password="nope"))

    def test_plain_username_still_works(self):
        admin = User.objects.create_user(username="boss", password="x1234567", role="admin")
        admin.school = self.school
        admin.save()
        self.client.login(username="boss", password="x1234567")
        self.assertEqual(int(self.client.session["_auth_user_id"]), admin.pk)

    def test_portal_login_page_renders(self):
        resp = self.client.get(reverse("portal_login"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "School code")


class LoginRedirectTests(TestCase):
    def setUp(self):
        self.school = _mk_school("REDIRD", "Redirect Academy")
        self.cls = _mk_class(self.school)

    def test_student_redirects_to_student_dashboard(self):
        s = _mk_student(self.school, self.cls, "S100", "Test Student")
        provision_student_account(s)
        resp = self.client.post("/login/", {"username": "REDIRD:S100", "password": "S100"})
        self.assertRedirects(resp, reverse("student_dashboard"), fetch_redirect_response=False)

    def test_parent_redirects_to_parent_dashboard(self):
        s = _mk_student(self.school, self.cls, "S101", "Test Child")
        provision_parent_account(s)
        resp = self.client.post("/login/", {"username": "REDIRD:0712345678", "password": "0712345678"})
        self.assertRedirects(resp, reverse("parent_dashboard"), fetch_redirect_response=False)

    def test_teacher_redirects_to_teacher_dashboard(self):
        t = Teacher.objects.create(school=self.school, full_name="Jane Doe", email="jane@redird.ac.ke")
        provision_teacher_account(t, "jdoe", "teachpass1")
        resp = self.client.post("/login/", {"username": "jdoe", "password": "teachpass1"})
        self.assertRedirects(resp, reverse("teacher_dashboard"), fetch_redirect_response=False)

    def test_admin_redirects_to_school_dashboard(self):
        a = User.objects.create_user(username="admin1", password="adminpass1", role="admin", school=self.school)
        self.assertIsNotNone(a)
        resp = self.client.post("/login/", {"username": "admin1", "password": "adminpass1"})
        self.assertRedirects(resp, reverse("school_admin_dashboard"), fetch_redirect_response=False)


class IsolationTests(TestCase):
    def setUp(self):
        self.school_a = _mk_school("ISOA", "Isolation A")
        self.school_b = _mk_school("ISOB", "Isolation B")
        self.cls_a = _mk_class(self.school_a)
        self.cls_b = _mk_class(self.school_b, stream_name="West")

        self.sA1 = _mk_student(self.school_a, self.cls_a, "A001", "Alice Own")
        self.sA2 = _mk_student(self.school_a, self.cls_a, "A002", "Alice Other")
        self.sB1 = _mk_student(self.school_b, self.cls_b, "B001", "Bob Foreign")

        self.sub = Subject.objects.create(school=self.school_a, name="Mathematics")
        self.sub_b = Subject.objects.create(school=self.school_b, name="Mathematics B")
        self.exam = Exam.objects.create(name="Opener", year=2026, school=self.school_a)
        self.exam_b = Exam.objects.create(name="Opener", year=2026, school=self.school_b)

        _mk_result(self.school_a, self.sA1, self.sub, self.exam, 88)
        _mk_result(self.school_a, self.sA2, self.sub, self.exam, 55)
        _mk_result(self.school_b, self.sB1, self.sub_b, self.exam_b, 40)

        FeeStructure.objects.create(
            school=self.school_a, student_class=self.cls_a,
            academic_year=2026, term="Term 1", tuition_day_scholar=50000)
        Fee.objects.create(school=self.school_a, student=self.sA1, amount=20000)

        provision_student_account(self.sA1)
        provision_student_account(self.sB1)

    def _finish_first_login(self):
        """Provisioned accounts are flagged for a forced first-login
        password change — complete it exactly like a real user before
        loading any dashboard (the flag itself is covered by
        ProvisionedPortalPasswordChangeTests)."""
        resp = self.client.post("/change-password/", {
            "new_password": "Iso-Pass-7742",
            "confirm_password": "Iso-Pass-7742",
        })
        self.assertIn(resp.status_code, (200, 302))

    def test_student_sees_only_own_results(self):
        self.client.login(username="ISOA:A001", password="A001")
        self._finish_first_login()
        resp = self.client.get(reverse("student_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Alice Own")
        self.assertNotContains(resp, "Alice Other")

    def test_student_cannot_open_foreign_dashboard_role(self):
        self.client.login(username="ISOA:A001", password="A001")
        self._finish_first_login()
        resp = self.client.get(reverse("parent_dashboard"))
        self.assertEqual(resp.status_code, 302)  # role guard bounces

    def test_parent_sees_only_linked_child(self):
        provision_parent_account(self.sA1)
        self.client.login(username="ISOA:0712345678", password="0712345678")
        self._finish_first_login()
        resp = self.client.get(reverse("parent_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Alice Own")
        self.assertNotContains(resp, "Alice Other")
        self.assertNotContains(resp, "Bob Foreign")

    def test_parent_without_links_gets_empty_state(self):
        orphan = User.objects.create_user(
            username="ISOA:0799000111", password="0799000111", role="parent", school=self.school_a)
        self.client.login(username="ISOA:0799000111", password="0799000111")
        resp = self.client.get(reverse("parent_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "No children linked")

    def test_cross_school_isolation(self):
        self.client.login(username="ISOB:B001", password="B001")
        self._finish_first_login()
        resp = self.client.get(reverse("student_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Bob Foreign")
        self.assertNotContains(resp, "Alice Own")


class TeacherDashboardTests(TestCase):
    def setUp(self):
        self.school = _mk_school("TEACH", "Teach High")
        self.cls = _mk_class(self.school)
        self.teacher = Teacher.objects.create(
            school=self.school, full_name="Mr Otieno", email="otieno@teach.ac")
        self.tuser = provision_teacher_account(self.teacher, "otieno", "teachpass1")

        self.s1 = _mk_student(self.school, self.cls, "T001", "Brian Otieno")
        self.s2 = _mk_student(self.school, self.cls, "T002", "Mary Achieng")

        subject = Subject.objects.create(school=self.school, name="Mathematics")
        exam = Exam.objects.create(name="Opener", year=2026, school=self.school)
        _mk_result(self.school, self.s1, subject, exam, 70)
        _mk_result(self.school, self.s2, subject, exam, 45)

        weekday = timezone.localdate().strftime("%A")
        ts = TimeSlot.objects.create(
            school=self.school, day=weekday,
            start_time=datetime.time(8, 0), end_time=datetime.time(8, 40))
        Timetable.objects.create(
            school=self.school, class_obj=self.cls, stream=self.cls.stream,
            subject=subject, teacher=self.teacher, timeslot=ts, room="Room 4")

        Attendance.objects.create(student=self.s1, status="Present",
                                  date=timezone.localdate())
        Attendance.objects.create(student=self.s2, status="Absent",
                                  date=timezone.localdate())

    def _finish_first_login(self):
        """Freshly provisioned teachers are held on the forced password-
        change page (ForcePasswordChangeMiddleware) — complete it exactly
        like a real teacher would before loading any portal page."""
        resp = self.client.post("/change-password/", {
            "new_password": "Zew9-Kipl-7742-Tam",
            "confirm_password": "Zew9-Kipl-7742-Tam",
        })
        self.assertIn(resp.status_code, (200, 302))

    def test_teacher_dashboard_renders_live_data(self):
        self.client.login(username="otieno", password="teachpass1")
        self._finish_first_login()
        resp = self.client.get(reverse("teacher_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mr Otieno")
        self.assertContains(resp, "Mathematics")
        self.assertContains(resp, "Room 4")
        # 1 of 2 present today -> 50%
        self.assertContains(resp, "50.0%")

    def test_non_teacher_blocked(self):
        s = _mk_student(self.school, self.cls, "T003", "Nope Kid")
        provision_student_account(s)
        self.client.login(username="TEACH:T003", password="T003")
        resp = self.client.get(reverse("teacher_dashboard"))
        self.assertEqual(resp.status_code, 302)

    def test_timetable_links_teacher_classes(self):
        self.client.login(username="otieno", password="teachpass1")
        self._finish_first_login()
        resp = self.client.get(reverse("teacher_dashboard"))
        self.assertContains(resp, "Grade 9 East")


class ProvisionedPortalPasswordChangeTests(TestCase):
    """Predictable default credentials (student ID / parent phone) must be
    replaced at first login: provisioning flags the account and
    ForcePasswordChangeMiddleware holds the user on /change-password/."""

    def test_student_default_password_is_forced_to_change(self):
        school = _mk_school(code="FORCE1", name="Force Change School 1")
        cls = _mk_class(school)
        student = _mk_student(school, cls, "F100", "Amani Noor")
        user = provision_student_account(student)
        self.assertTrue(user.must_change_password)

    def test_parent_default_password_is_forced_to_change(self):
        school = _mk_school(code="FORCE2", name="Force Change School 2")
        cls = _mk_class(school)
        student = _mk_student(school, cls, "F101", "Baraka Noor")
        user = provision_parent_account(student)
        self.assertTrue(user.must_change_password)

    def test_flagged_student_is_held_on_change_password_page(self):
        school = _mk_school(code="FORCE3", name="Force Change School 3")
        cls = _mk_class(school)
        student = _mk_student(school, cls, "F102", "Zuri Noor")
        user = provision_student_account(student)
        self.client.force_login(user)
        resp = self.client.get(reverse("student_dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith("/change-password/"))
