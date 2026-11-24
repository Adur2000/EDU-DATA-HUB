"""Register <-> Admissions Centre bridge tests."""

from datetime import date

from django.urls import reverse

from results.models import Result, Student, Subject, Exam

from . import bridge, services
from .models import AdmissionApplication
from .tests import AdmissionsTestBase


class BridgeTestBase(AdmissionsTestBase):
    def setUp(self):
        super().setUp()
        self.form_two = self.form_one.__class__.objects.create(
            school=self.school, name="Form 2")
        self.learner = Student.objects.create(
            school=self.school, name="Register Learner", student_id="REG-001",
            gender="Female", student_class=self.form_one,
            parent_name="Register Parent", parent_phone="0700000002",
            date_of_birth=date(2012, 5, 4), student_type="Day Scholar",
        )


class BackfillTests(BridgeTestBase):
    def test_existing_learners_appear_as_continuing_learners(self):
        result = bridge.reconcile_school(self.school, actor=self.user)
        self.assertEqual(result["created"], 1)

        application = AdmissionApplication.objects.get(
            school=self.school, student=self.learner)
        self.assertEqual(application.status, "enrolled")
        self.assertEqual(application.source, "student_register")
        self.assertEqual(application.full_name, "Register Learner")
        self.assertEqual(application.target_class, self.form_one)
        self.assertEqual(application.academic_year, self.year)
        self.assertEqual(application.parent_name, "Register Parent")
        self.assertEqual(application.reference, "REG-REG-001")

    def test_backfill_is_idempotent(self):
        bridge.reconcile_school(self.school)
        again = bridge.reconcile_school(self.school)
        self.assertEqual(again["created"], 0)
        self.assertEqual(
            AdmissionApplication.objects.filter(
                school=self.school, student=self.learner).count(), 1)

    def test_backfill_is_scoped_to_the_school(self):
        bridge.reconcile_school(self.other_school)
        self.assertFalse(AdmissionApplication.objects.filter(
            school=self.other_school, student=self.learner).exists())
        self.assertEqual(
            AdmissionApplication.objects.filter(school=self.school).count(), 0)

    def test_overview_backfills_and_lists_the_learner(self):
        response = self.client.get(reverse("module_admissions:overview"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(AdmissionApplication.objects.filter(
            school=self.school, student=self.learner, status="enrolled").exists())
        body = response.content.decode()
        self.assertIn("Register Learner", body)
        self.assertIn("Student register", body)
        self.assertIn("Showing latest", body)
        self.assertIn('class="ov-scroll"', body)

    def test_manual_sync_button_reports_the_result(self):
        bridge.reconcile_school(self.school)
        response = self.client.post(
            reverse("module_admissions:sync_register"), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already")

    def test_continuing_learner_reaches_the_re_enrolment_queue(self):
        response = self.client.get(reverse("module_admissions:reenrolment"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Register Learner")

    def test_backfill_does_not_create_duplicate_students(self):
        bridge.reconcile_school(self.school)
        self.assertEqual(
            Student.objects.filter(school=self.school).count(), 1)


class RegisterToCentreTests(BridgeTestBase):
    def test_editing_the_register_updates_the_application(self):
        application = bridge.ensure_application_for_student(
            self.learner, actor=self.user)
        response = self.client.post(
            reverse("edit_student", args=[self.learner.pk]),
            {"name": "Renamed Learner", "gender": "Female",
             "student_type": "Boarding",
             "student_class": self.form_two.pk,
             "parent_name": "New Parent", "parent_phone": "0711222333",
             "enrolment_state": "withdrawn"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)

        application.refresh_from_db()
        self.assertEqual(application.full_name, "Renamed Learner")
        self.assertEqual(application.target_class, self.form_two)
        self.assertEqual(application.parent_name, "New Parent")
        self.assertEqual(application.status, "withdrawn")

    def test_a_brand_new_register_learner_gets_a_centre_record(self):
        newcomer = Student.objects.create(
            school=self.school, name="Newcomer", student_id="REG-002",
            student_class=self.form_one)
        application = bridge.ensure_application_for_student(
            newcomer, actor=self.user)
        self.assertEqual(application.student, newcomer)
        self.assertEqual(application.status, "enrolled")
        self.assertEqual(application.source, "student_register")

    def test_pipeline_application_is_not_auto_enrolled_by_a_register_edit(self):
        application = AdmissionApplication.objects.create(
            school=self.school, reference="APP-2027-0900",
            full_name="Register Learner", status="submitted", source="native",
            target_class=self.form_one, student=self.learner)
        bridge.sync_application_from_student(self.learner, actor=self.user)
        application.refresh_from_db()
        self.assertEqual(application.status, "submitted")


class CentreToRegisterTests(BridgeTestBase):
    def test_class_placement_in_the_centre_moves_the_register_learner(self):
        application = bridge.ensure_application_for_student(
            self.learner, actor=self.user)
        response = self.client.post(
            reverse("module_admissions:application_detail", args=[application.pk]),
            {"action": "set_placement",
             "target_class": self.form_two.pk,
             "target_stream": ""})
        self.assertEqual(response.status_code, 302)
        self.learner.refresh_from_db()
        application.refresh_from_db()
        self.assertEqual(application.target_class, self.form_two)
        self.assertEqual(self.learner.student_class, self.form_two)

    def test_withdrawal_in_the_centre_updates_the_register_state(self):
        application = bridge.ensure_application_for_student(
            self.learner, actor=self.user)
        response = self.client.post(
            reverse("module_admissions:application_detail", args=[application.pk]),
            {"action": "withdraw", "note": "Family relocated."})
        self.assertEqual(response.status_code, 302)
        self.learner.refresh_from_db()
        self.assertEqual(self.learner.enrolment_state, "withdrawn")
        self.assertIsNotNone(self.learner.enrolment_state_changed_at)

    def test_enrolment_uses_the_existing_student_instead_of_duplicating(self):
        application = bridge.ensure_application_for_student(
            self.learner, actor=self.user)
        student, created = services.enrol_application(application, self.user)
        self.assertFalse(created)
        self.assertEqual(student.pk, self.learner.pk)
        self.assertEqual(
            Student.objects.filter(school=self.school).count(), 1)

    def test_reenrolment_keeps_the_learner_active(self):
        application = bridge.ensure_application_for_student(
            self.learner, actor=self.user)
        services.set_student_state(self.learner, "withdrawn", actor=self.user)
        response = self.client.post(
            reverse("module_admissions:application_detail", args=[application.pk]),
            {"action": "reenrol", "academic_year": self.year.pk})
        self.assertEqual(response.status_code, 302)
        self.learner.refresh_from_db()
        application.refresh_from_db()
        self.assertEqual(self.learner.enrolment_state, "active")
        self.assertIsNotNone(application.reenrolled_at)


class BridgeSafetyTests(BridgeTestBase):
    def test_bridging_never_changes_academic_results(self):
        subject = Subject.objects.create(school=self.school, name="Maths")
        exam = Exam.objects.create(name="Term One", year=2026, school=self.school)
        result = Result.objects.create(
            student=self.learner, subject=subject, exam=exam, marks=77,
            school=self.school)
        bridge.reconcile_school(self.school, actor=self.user)
        result.refresh_from_db()
        self.assertEqual(result.marks, 77)
        self.assertEqual(Result.objects.filter(student=self.learner).count(), 1)

    def test_reference_stays_unique_when_student_ids_look_alike(self):
        second = Student.objects.create(
            school=self.school, name="Second Learner", student_id="REG-001X",
            student_class=self.form_one)
        bridge.reconcile_school(self.school)
        references = list(AdmissionApplication.objects.filter(
            school=self.school, student__in=[self.learner, second])
            .values_list("reference", flat=True))
        self.assertEqual(len(references), len(set(references)), references)
