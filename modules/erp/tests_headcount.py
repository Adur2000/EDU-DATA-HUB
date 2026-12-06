"""The kitchen forecast must see boarders, day scholars and every staff group.

Regression: the forecast read boarders and staff from the menu's typed fields,
so once attendance was marked only day scholars appeared while boarders and
teachers stayed at zero.
"""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from results.models import (
    Attendance,
    School,
    StaffRecord,
    StoreItem,
    Student,
    Teacher,
    TeacherAttendance,
    User,
)

from . import kitchen as kt
from .headcount import dining_headcount
from .models import (
    KitchenMenu,
    KitchenRecipe,
    KitchenRecipeIngredient,
)


class HeadcountBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Headcount Academy")
        self.day = timezone.localdate()

        for index in range(3):
            Student.objects.create(
                school=self.school, student_id=f"B{index}", name=f"Boarder {index}",
                student_type="Boarding")
        for index in range(4):
            Student.objects.create(
                school=self.school, student_id=f"D{index}", name=f"Day {index}",
                student_type="Day Scholar")

        self.teacher_users = [
            User.objects.create_user(
                username=f"t{index}", password="pass", role="teacher",
                school=self.school)
            for index in range(2)
        ]
        for index, user in enumerate(self.teacher_users):
            # The teacher signal creates the matching StaffRecord (role
            # "Teacher"); the headcount must not count those twice.
            Teacher.objects.create(
                school=self.school, full_name=f"Teacher {index}", user=user)
        StaffRecord.objects.create(
            school=self.school, name="Cook", role="School Chef")
        StaffRecord.objects.create(
            school=self.school, name="Bursar", role="Accountant")

    def mark(self, student, status="Present"):
        Attendance.objects.create(
            student=student, date=self.day, status=status)

    def mark_teacher(self, user, status="Present"):
        row = TeacherAttendance.objects.create(teacher=user, status=status)
        TeacherAttendance.objects.filter(pk=row.pk).update(date=self.day)
        return row

    def boarders(self):
        return Student.objects.filter(
            school=self.school, student_type="Boarding")

    def day_students(self):
        return Student.objects.filter(
            school=self.school, student_type="Day Scholar")


class DiningHeadcountTests(HeadcountBase):
    def test_before_any_register_the_enrolled_numbers_are_used(self):
        counts = dining_headcount(self.school, self.day)
        self.assertEqual(counts["boarders"], 3)
        self.assertEqual(counts["day_scholars"], 4)
        self.assertEqual(counts["teachers"], 2)
        self.assertEqual(counts["support_staff"], 2)  # chef + bursar, not teachers
        self.assertEqual(counts["staff"], 4)
        self.assertEqual(counts["total"], 11)

    def test_marked_registers_count_present_students_in_both_groups(self):
        self.mark(self.boarders().first())            # 1 of 3 boarders
        self.mark(self.day_students().first())
        self.mark(self.day_students().last(), status="Absent")

        counts = dining_headcount(self.school, self.day)
        self.assertEqual(counts["boarders"], 1)
        self.assertTrue(counts["boarders_from_register"])
        self.assertEqual(counts["day_scholars"], 1)
        self.assertTrue(counts["day_scholars_from_register"])

    def test_teacher_attendance_makes_teachers_on_duty(self):
        self.mark_teacher(self.teacher_users[0], "Present")
        self.mark_teacher(self.teacher_users[1], "Absent")

        counts = dining_headcount(self.school, self.day)
        self.assertEqual(counts["teachers"], 1)
        self.assertTrue(counts["teachers_from_register"])

    def test_a_marked_lunch_forecast_never_shows_zero_boarders_or_staff(self):
        self.mark(self.boarders().first())
        self.mark_teacher(self.teacher_users[0])

        forecast = kt.tomorrow_forecast(self.school, self.day)
        self.assertGreater(forecast["boarders"], 0)
        self.assertGreater(forecast["teachers"], 0)
        self.assertGreater(forecast["support_staff"], 0)
        self.assertEqual(
            forecast["portions"],
            forecast["boarders"] + forecast["day_scholars"]
            + forecast["teachers"] + forecast["support_staff"])

    def test_plan_menu_defaults_blank_counts_to_the_live_headcount(self):
        entry = kt.plan_menu(
            school=self.school, date=self.day, meal="lunch",
            dish="Rice and beans", students="", staff="", boarders="")
        self.assertEqual(entry.boarders, 3)
        self.assertEqual(entry.expected_students, 4)
        self.assertEqual(entry.expected_staff, 4)

    def test_expected_portions_adds_every_group(self):
        entry = KitchenMenu(
            school=self.school, date=self.day, meal="lunch", dish="Ugali",
            expected_students=10, expected_staff=2, boarders=30)
        self.assertEqual(entry.expected_portions, 42)

    def test_requisition_without_typed_counts_scales_to_the_headcount(self):
        item = StoreItem.objects.create(
            school=self.school, name="Maize flour", category="kitchen",
            unit="kg", unit_value=Decimal("60"))
        recipe = KitchenRecipe.objects.create(
            school=self.school, name="Ugali", meal_type="lunch", base_portions=100)
        KitchenRecipeIngredient.objects.create(
            recipe=recipe, item=item, quantity=Decimal("10"))
        menu = KitchenMenu.objects.create(
            school=self.school, date=self.day, meal="lunch", dish="Ugali",
            recipe=recipe)

        requisition = kt.create_requisition(
            school=self.school, user=self.teacher_users[0], date=self.day,
            meal="lunch", menu=menu)
        # 11 diners on a 100-portion recipe → 10 × 0.11 = 1.1 kg of maize.
        self.assertEqual(
            requisition.lines.get(item=item).requested_qty, Decimal("1.10"))
        self.assertEqual(menu.expected_portions, 0)

    def test_tomorrow_forecast_ignores_another_school(self):
        other = School.objects.create(name="Other Academy")
        Student.objects.create(
            school=other, student_id="X1", name="Other boarder",
            student_type="Boarding")
        counts = dining_headcount(self.school, self.day)
        self.assertEqual(counts["boarders"], 3)
