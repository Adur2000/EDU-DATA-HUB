"""ID card generation — every kind of holder, front and back, tenant-scoped."""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import (
    School, SchoolClass, StaffRecord, Stream, Student, Teacher, TuitionRoomTeacher,
)

User = get_user_model()


def make_school(code="IDC01", name="Rachar Comprehensive School"):
    return School.objects.create(name=name, code=code)


def make_admin(school, username="idcadmin"):
    return User.objects.create_user(
        username=username, password="pass12345", role="admin", school=school)


class IdCardGenerationTests(TestCase):

    def setUp(self):
        self.school = make_school()
        self.stream = Stream.objects.create(school=self.school, name="East")
        self.klass = SchoolClass.objects.create(
            school=self.school, name="Grade 9", stream=self.stream)
        self.student = Student.objects.create(
            school=self.school, name="Caleb Ochieng", student_id="STU0001",
            gender="Male", date_of_birth=date(2010, 4, 1),
            student_class=self.klass, student_type="Boarding",
            parent_name="Michael Adur", parent_phone="0715 100 027",
        )
        self.teacher = Teacher.objects.create(
            school=self.school, full_name="Grace Wanjiru",
            email="grace@test.ac.ke", tsc_number="TSC123")
        StaffRecord.objects.create(
            school=self.school, name="Mary Clerk", role="Secretary",
            phone="0700 000 000", payroll_number="PAY-1")
        TuitionRoomTeacher.objects.create(
            school=self.school, name="Peter Tutor", phone="0711 111 111",
            email="peter@test.ac.ke")

        self.client = Client()
        self.client.force_login(make_admin(self.school))

    def test_student_card_carries_that_students_details(self):
        resp = self.client.get(reverse("id_cards", args=["student"]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()

        self.assertIn("Caleb Ochieng", body)
        self.assertIn("STU0001", body)
        self.assertIn("Grade 9 East", body)
        self.assertIn("Boarder", body)  # the student-type label, as printed
        self.assertIn("01 Apr 2010", body)
        # The back: guardian, emergency phone and a QR to scan.
        self.assertIn("Michael Adur", body)
        self.assertIn("0715 100 027", body)
        self.assertIn("SCAN TO VERIFY", body)
        self.assertIn("data:image/png;base64,", body)
        # A front card and a back card for the one student.
        self.assertEqual(body.count('class="idc"'), 2)

    def test_teacher_and_staff_cards_use_their_own_records(self):
        teacher_body = self.client.get(
            reverse("id_cards", args=["teacher"])).content.decode()
        self.assertIn("TEACHER IDENTITY CARD", teacher_body)
        self.assertIn("Grace Wanjiru", teacher_body)
        self.assertIn("TSC123", teacher_body)

        staff_body = self.client.get(
            reverse("id_cards", args=["staff"])).content.decode()
        self.assertIn("STAFF IDENTITY CARD", staff_body)
        self.assertIn("Mary Clerk", staff_body)
        self.assertIn("Secretary", staff_body)
        # Teacher records have their own tab; they are not staff-card duplicates.
        self.assertNotIn("Grace Wanjiru", staff_body)

    def test_student_cards_are_filtered_by_class(self):
        other = SchoolClass.objects.create(school=self.school, name="Grade 10")
        Student.objects.create(
            school=self.school, name="Kevin Ochieng", student_id="STU0002",
            student_class=other)
        body = self.client.get(reverse("id_cards", args=["student"]), {
            "class": str(other.pk)}).content.decode()
        self.assertIn("Kevin Ochieng", body)
        self.assertNotIn("Caleb Ochieng", body)

    def test_tutor_cards_are_generated_inside_tuition_management(self):
        body = self.client.get(reverse("tuition_id_cards")).content.decode()
        self.assertIn("TUTOR IDENTITY CARD", body)
        self.assertIn("Peter Tutor", body)
        self.assertIn("0711 111 111", body)

    def test_cards_stay_inside_the_school(self):
        stranger_school = make_school(code="IDC02", name="Other School")
        Student.objects.create(
            school=stranger_school, name="Foreign Learner", student_id="X-1")
        body = self.client.get(
            reverse("id_cards", args=["student"])).content.decode()
        self.assertNotIn("Foreign Learner", body)

    def test_teachers_cannot_open_the_generator(self):
        teacher_user = User.objects.create_user(
            username="idcteacher", password="pass12345",
            role="teacher", school=self.school)
        c = Client()
        c.force_login(teacher_user)
        resp = c.get(reverse("id_cards", args=["student"]))
        self.assertEqual(resp.status_code, 302)
