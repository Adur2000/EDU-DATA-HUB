"""Student ID number formats.

Covers the per-school pattern (presets, blocks and rules), the generator used
at admission, hand-typed IDs, the school-admin editor, and the Control Tower
System Settings tab applying a format to one selected school only.
"""
import json

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import student_ids as sid
from .grading_tests import GradingTestBase
from .models import AuditLog, School, Student, StudentIdFormat, User


class StudentIdFormatBase(GradingTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.school.code = "RCS"
        cls.school.save(update_fields=["code"])
        cls.other_school.code = "OTH"
        cls.other_school.save(update_fields=["code"])
        cls.teacher = User.objects.create_user(
            username="sidteacher", password="x", role="teacher")
        cls.teacher.school = cls.school
        cls.teacher.save()

    def admit(self, **overrides):
        data = {
            "name": "New Learner",
            "gender": "Female",
            "student_type": "Day Scholar",
            "student_class": self.klass.pk,
            "date_of_birth": "2012-01-01",
            "parent_name": "Parent",
            "parent_phone": "0700000000",
        }
        data.update(overrides)
        return self.client.post(reverse("add_student"), data)


class GeneratorTests(StudentIdFormatBase):
    def test_default_format_is_school_code_and_number(self):
        self.assertEqual(sid.generate_student_id(self.school), "RCS-00001")
        self.assertEqual(sid.generate_student_id(self.school), "RCS-00002")

    def test_saved_pattern_drives_admission_numbers(self):
        sid.save_format(self.school, {
            "preset": "prefix_year_number",
            "blocks": [
                {"type": "text", "value": "SA"},
                {"type": "text", "value": "/"},
                {"type": "year", "format": "YYYY"},
                {"type": "text", "value": "/"},
                {"type": "number", "digits": 4},
            ],
        })
        year = timezone.localdate().year
        self.assertEqual(sid.preview_ids(self.school, 1)[0], f"SA/{year}/0001")
        self.assertEqual(sid.generate_student_id(self.school), f"SA/{year}/0001")
        self.assertEqual(sid.generate_student_id(self.school), f"SA/{year}/0002")

    def test_number_restarts_each_year(self):
        sid.save_format(self.school, {
            "blocks": [{"type": "year", "format": "YYYY"},
                       {"type": "text", "value": "-"},
                       {"type": "number", "digits": 3}],
            "restart": "year",
            "start_number": 1,
        })
        fmt = StudentIdFormat.objects.get(school=self.school)
        fmt.next_number = 87
        fmt.counter_year = timezone.localdate().year - 1
        fmt.save(update_fields=["next_number", "counter_year"])

        expected = f"{timezone.localdate().year}-001"
        self.assertEqual(sid.generate_student_id(self.school), expected)

    def test_check_digit_is_added_and_matches_preview(self):
        sid.save_format(self.school, {
            "blocks": [{"type": "school_code"},
                       {"type": "text", "value": "-"},
                       {"type": "number", "digits": 3}],
            "check_digit": True,
        })
        preview = sid.preview_ids(self.school, 1)[0]
        self.assertEqual(len(preview), len("RCS-001") + 1)
        self.assertEqual(sid.generate_student_id(self.school), preview)

    def test_check_digit_matches_the_random_part(self):
        sid.save_format(self.school, {
            "blocks": [{"type": "text", "value": "T"},
                       {"type": "random", "length": 6},
                       {"type": "check"}],
            "check_digit": True,
        })
        value = sid.generate_student_id(self.school)
        self.assertEqual(value[-1], sid.check_char(value[:-1]))

    def test_unique_value_skips_ids_already_in_the_register(self):
        Student.objects.create(
            school=self.school, name="Old Timer", student_id="RCS-00001")
        self.assertEqual(sid.generate_student_id(self.school), "RCS-00002")

    def test_config_cleaning_keeps_one_running_number(self):
        config = sid.clean_config({
            "blocks": [
                {"type": "number", "digits": 2},
                {"type": "number", "digits": 5},
                {"type": "text", "value": "A B!"},
            ],
            "start_number": -3,
            "letter_case": "sideways",
        })
        numbers = [b for b in config["blocks"] if b["type"] == "number"]
        self.assertEqual(len(numbers), 1)
        self.assertEqual(config["start_number"], 1)
        self.assertEqual(config["letter_case"], "upper")
        self.assertEqual(config["blocks"][-1]["value"], "AB")

    def test_existing_students_keep_their_ids(self):
        before = Student.objects.get(pk=self.student.pk).student_id
        sid.save_format(self.school, {
            "blocks": [{"type": "text", "value": "NEW"},
                       {"type": "number", "digits": 4}],
        })
        self.assertEqual(
            Student.objects.get(pk=self.student.pk).student_id, before)

    def test_other_schools_keep_their_own_pattern(self):
        sid.save_format(self.school, {
            "blocks": [{"type": "text", "value": "ONE"},
                       {"type": "number", "digits": 3}],
        })
        self.assertEqual(sid.generate_student_id(self.other_school), "OTH-00001")
        self.assertEqual(sid.generate_student_id(self.school), "ONE001")

    def test_too_long_pattern_is_refused(self):
        with self.assertRaises(sid.FormatError):
            sid.save_format(self.school, {
                "blocks": [
                    {"type": "school_code"},
                    {"type": "text", "value": "ABCDEFGHIJ"},
                    {"type": "text", "value": "ABCDEFGHIJ"},
                    {"type": "text", "value": "ABCDEFGHIJ"},
                    {"type": "number", "digits": 6},
                ],
            })


class AdmissionTests(StudentIdFormatBase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_admission_uses_the_format(self):
        response = self.admit()
        self.assertEqual(response.status_code, 302)
        student = Student.objects.get(name="New Learner")
        self.assertEqual(student.student_id, "RCS-00001")

    def test_hand_typed_id_is_kept(self):
        sid.save_format(self.school, {"allow_manual": True})
        response = self.admit(name="Transfer Kid", student_id="TR-0099")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Student.objects.get(name="Transfer Kid").student_id, "TR-0099")

    def test_duplicate_hand_typed_id_is_rejected(self):
        sid.save_format(self.school, {"allow_manual": True})
        Student.objects.create(
            school=self.school, name="Existing", student_id="TR-0099")
        response = self.admit(name="Transfer Kid", student_id="TR-0099")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already used")
        self.assertFalse(Student.objects.filter(name="Transfer Kid").exists())

    def test_typed_id_is_ignored_when_manual_is_off(self):
        sid.save_format(self.school, {"allow_manual": False})
        response = self.admit(name="Transfer Kid", student_id="HACK-1")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Student.objects.get(name="Transfer Kid").student_id, "RCS-00001")


class SchoolAdminEditorTests(StudentIdFormatBase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_page_renders_the_reference_editor(self):
        response = self.client.get(reverse("student_id_format"))
        self.assertEqual(response.status_code, 200)
        for marker in ("Student ID format", "Start from a preset",
                       "Build the pattern", "Live preview", "Checks",
                       "Number and rules", "Allow typing an ID by hand"):
            self.assertContains(response, marker)

    def test_save_endpoint_updates_the_school_format(self):
        payload = {
            "preset": "prefix_year_number",
            "blocks": [
                {"type": "text", "value": "RCS"},
                {"type": "text", "value": "/"},
                {"type": "year", "format": "YY"},
                {"type": "text", "value": "/"},
                {"type": "number", "digits": 3},
            ],
            "start_number": 7,
            "restart": "year",
            "letter_case": "upper",
            "check_digit": False,
            "allow_manual": True,
        }
        response = self.client.post(
            reverse("student_id_format"),
            {"payload": json.dumps(payload)},
            HTTP_X_REQUESTED_WITH="fetch",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        year = str(timezone.localdate().year)[-2:]
        self.assertEqual(body["config"]["start_number"], 7)
        self.assertEqual(body["preview"][0], f"RCS/{year}/007")
        self.assertEqual(body["nextNumber"], 7)
        self.assertTrue(AuditLog.objects.filter(
            action="Updated student ID format", school=self.school).exists())

    def test_teacher_cannot_open_the_editor(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("student_id_format"))
        self.assertNotEqual(response.status_code, 200)


class ControlTowerFormatTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school_a = School.objects.create(name="Alpha School", code="ALP")
        cls.school_b = School.objects.create(name="Beta School", code="BET")
        cls.ceo = User.objects.create_user(
            username="sidceo", password="x", role="ceo", is_superuser=True)

    def setUp(self):
        self.client.force_login(self.ceo)

    def test_tab_is_next_to_banner_and_renders_selected_school(self):
        response = self.client.get(
            reverse("settings"), {"tab": "idformat", "school": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Banner &amp; Updates")
        self.assertContains(response, "Student ID Format")
        self.assertContains(response, "Beta School")
        self.assertContains(response, "Build the pattern")

    def test_saving_from_the_tab_returns_json_for_the_editor(self):
        payload = {
            "blocks": [{"type": "text", "value": "ALP"},
                       {"type": "number", "digits": 3}],
            "start_number": 1,
            "restart": "year",
            "letter_case": "upper",
            "check_digit": False,
            "allow_manual": True,
        }
        response = self.client.post(reverse("settings"), {
            "action": "save_student_id_format",
            "school_id": self.school_a.pk,
            "payload": json.dumps(payload),
        }, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["school"]["id"], self.school_a.pk)
        self.assertEqual(body["preview"][0], "ALP001")
        self.assertEqual(body["config"]["blocks"][0]["value"], "ALP")

    def test_saving_applies_only_to_the_selected_school(self):
        payload = {
            "blocks": [
                {"type": "text", "value": "BET"},
                {"type": "text", "value": "-"},
                {"type": "year", "format": "YYYY"},
                {"type": "text", "value": "-"},
                {"type": "number", "digits": 4},
            ],
            "start_number": 1,
            "restart": "never",
            "letter_case": "upper",
            "check_digit": False,
            "allow_manual": True,
        }
        response = self.client.post(reverse("settings"), {
            "action": "save_student_id_format",
            "school_id": self.school_b.pk,
            "payload": json.dumps(payload),
        })
        self.assertEqual(response.status_code, 302)

        saved = StudentIdFormat.objects.get(school=self.school_b)
        self.assertEqual(saved.config["blocks"][0]["value"], "BET")
        # The other school keeps the default (school-code) pattern.
        self.assertFalse(
            StudentIdFormat.objects.filter(school=self.school_a).exists())
        self.assertEqual(
            sid.generate_student_id(self.school_b),
            f"BET-{timezone.localdate().year}-0001")
