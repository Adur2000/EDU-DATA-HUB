"""Admissions Centre tests: lifecycle, Google Forms security, tenancy, enrolment."""

import hashlib
import hmac
import json
import urllib.error
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from results.models import (
    AcademicYear,
    School,
    SchoolClass,
    SchoolSubscription,
    Student,
    Stream,
    User,
)

from . import services, sync
from .models import (
    AdmissionApplication,
    AdmissionFieldMapping,
    AdmissionFormConnection,
    AdmissionIntake,
    AdmissionSubmission,
)


class AdmissionsTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Admissions Academy", code="ADM1")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid", "end_date": date.today() + timedelta(days=60)},
        )
        self.user = User.objects.create_user(
            username="adm_admin", email="adm@test.local", password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

        self.year = AcademicYear.objects.create(school=self.school, name="2027")
        self.form_one = SchoolClass.objects.create(school=self.school, name="Form 1")
        self.stream = Stream.objects.create(school=self.school, name="North")

        self.other_school = School.objects.create(name="Other Academy", code="OTH1")
        SchoolSubscription.objects.update_or_create(
            school=self.other_school,
            defaults={"plan_type": "paid", "end_date": date.today() + timedelta(days=60)},
        )
        self.other = AdmissionApplication.objects.create(
            school=self.other_school, reference="APP-2027-0001",
            full_name="Other Learner", status="submitted", source="native")

    def make_connection(self, **kwargs):
        defaults = dict(
            school=self.school, name="Form 1 applications",
            form_url="https://docs.google.com/forms/d/e/1FAIpQLSdEXAMPLE/viewform",
            form_id="1FAIpQLSdEXAMPLE", category="Form 1 intake",
            academic_year=self.year, target_class=self.form_one,
            status="active",
        )
        defaults.update(kwargs)
        connection = AdmissionFormConnection.objects.create(**defaults)
        self.secret = services.rotate_secret(connection)
        return connection

    def map_full_name(self, connection):
        return AdmissionFieldMapping.objects.create(
            connection=connection, question_title="Child's full name",
            target_field="full_name", is_required=True)

    def signed_post(self, connection, payload, secret=None, timestamp=None,
                    signature=None):
        body = json.dumps(payload).encode()
        secret = secret or services.connection_secret(connection)
        ts = timestamp or str(int(timezone.now().timestamp()))
        sig = signature or hmac.new(secret.encode(), f"{ts}.{body.decode()}".encode(),
                                    hashlib.sha256).hexdigest()
        url = reverse("module_admissions:google_forms_endpoint", args=[connection.pk])
        return self.client.post(
            url, data=body, content_type="application/json",
            HTTP_X_EDUDATA_TIMESTAMP=ts, HTTP_X_EDUDATA_SIGNATURE=sig)


class AdmissionsDashboardTests(AdmissionsTestBase):
    def test_overview_renders_in_school_theme(self):
        response = self.client.get(reverse("module_admissions:overview"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("school-theme", body)
        self.assertIn("Admissions Centre", body)
        self.assertIn("Google Forms", body)

    def test_overview_copies_the_real_google_form_link(self):
        connection = self.make_connection(
            form_url="https://forms.gle/XyZ123AbC")
        response = self.client.get(reverse("module_admissions:overview"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'data-copy-url="{connection.form_url}"')
        self.assertContains(response, "Copy form link")
        self.assertNotContains(response, "Download form links")

    def test_copy_link_drops_the_google_editor_parameter(self):
        self.make_connection(
            form_url="https://docs.google.com/forms/d/e/1FAIpQLSdEXAMPLE/viewform?usp=header")
        response = self.client.get(reverse("module_admissions:overview"))
        self.assertContains(
            response,
            'data-copy-url="https://docs.google.com/forms/d/e/1FAIpQLSdEXAMPLE/viewform"')
        self.assertNotContains(response, "usp=header")

    def test_overview_offers_a_copy_button_for_each_connected_form(self):
        for name, url, form_id in (
                ("Form 1", "https://forms.gle/ONE", "FORM-ONE"),
                ("Form 2", "https://forms.gle/TWO", "FORM-TWO")):
            AdmissionFormConnection.objects.create(
                school=self.school, name=name, form_url=url,
                form_id=form_id, status="active")
        response = self.client.get(reverse("module_admissions:overview"))
        self.assertContains(response, 'data-copy-url="https://forms.gle/ONE"')
        self.assertContains(response, 'data-copy-url="https://forms.gle/TWO"')
        self.assertContains(response, "Copy a form link")

    def test_overview_shows_no_copy_button_without_a_form(self):
        response = self.client.get(reverse("module_admissions:overview"))
        # The copy script is always on the page; no button markup is.
        self.assertNotContains(response, "adm-btn ghost js-copy-form")
        self.assertNotContains(response, 'data-copy-url="')
        self.assertContains(response, "Connect a Google Form")

    def test_sidebar_keeps_one_admissions_entry(self):
        """The Centre is a tab inside Admissions, not a second sidebar item."""
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        self.assertIn(reverse("student_list"), body)
        self.assertNotIn(reverse("module_admissions:overview"), body)
        self.assertNotIn("Admissions Centre", body)

    def test_register_page_hosts_the_centre_as_a_tab(self):
        response = self.client.get(reverse("student_list"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(reverse("module_admissions:overview"), body)
        self.assertIn("adm-surface", body)
        self.assertIn("Admissions Centre", body)
        self.assertIn("Admissions Centre pipeline", body)
        self.assertIn(reverse("module_admissions:enrolment"), body)

    def test_centre_links_back_to_the_register(self):
        response = self.client.get(reverse("module_admissions:overview"))
        body = response.content.decode()
        self.assertIn(reverse("student_list"), body)
        self.assertIn("Student register", body)

    def test_all_sections_render(self):
        for name in ("enquiries", "applications", "review", "documents",
                     "assessments", "decisions", "offers", "registration",
                     "payments", "enrolment", "onboarding", "reenrolment",
                     "transfers", "graduates", "reports", "settings",
                     "connections"):
            response = self.client.get(reverse(f"module_admissions:{name}"))
            self.assertEqual(response.status_code, 200, name)

    def test_other_tenants_application_is_not_reachable(self):
        response = self.client.get(reverse(
            "module_admissions:application_detail", args=[self.other.pk]))
        self.assertEqual(response.status_code, 404)

    def test_csv_report_only_contains_this_school(self):
        AdmissionApplication.objects.create(
            school=self.school, reference="APP-2027-0002",
            full_name="Own Learner", status="submitted", source="native")
        response = self.client.get(reverse("module_admissions:reports") + "?export=csv")
        body = response.content.decode()
        self.assertIn("Own Learner", body)
        self.assertNotIn("Other Learner", body)


class PublicApplicationTests(AdmissionsTestBase):
    def test_landing_page_is_public_and_branded(self):
        response = self.client.get(reverse(
            "admissions_public:landing", args=[self.school.code]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Admissions Academy", response.content.decode())

    def test_native_public_application_creates_application(self):
        response = self.client.post(
            reverse("admissions_public:apply", args=[self.school.code]),
            {"full_name": "Amina Wanjiru", "parent_name": "Grace Wanjiru",
             "parent_phone": "0700000001", "gender": "Female",
             "date_of_birth": "2014-03-09", "target_class": str(self.form_one.pk)})
        self.assertEqual(response.status_code, 200)
        application = AdmissionApplication.objects.get(full_name="Amina Wanjiru")
        self.assertEqual(application.school, self.school)
        self.assertEqual(application.status, "submitted")
        self.assertTrue(application.reference.startswith("APP-"))
        self.assertContains(response, application.reference)

    def test_public_status_requires_matching_contact(self):
        application = AdmissionApplication.objects.create(
            school=self.school, reference="APP-2027-0100", full_name="Status Child",
            parent_email="parent@example.com", status="under_review", source="native")
        url = reverse("admissions_public:status", args=[self.school.code])
        wrong = self.client.post(url, {"reference": application.reference,
                                       "contact": "stranger@example.com"})
        self.assertNotContains(wrong, "Under review")
        right = self.client.post(url, {"reference": application.reference,
                                       "contact": "parent@example.com"})
        self.assertContains(right, "Under review")


class GoogleFormsSecurityTests(AdmissionsTestBase):
    def setUp(self):
        super().setUp()
        self.connection = self.make_connection()
        self.map_full_name(self.connection)
        self.payload = {
            "form_id": self.connection.form_id,
            "response_id": "resp-001",
            "answers": {
                "Child's full name": "Brian Otieno",
                "Applying for class": "Form 1",
                "Parent email": "parent@example.com",
            },
        }

    def test_rejects_missing_signature(self):
        url = reverse("module_admissions:google_forms_endpoint",
                      args=[self.connection.pk])
        response = self.client.post(url, data=json.dumps(self.payload),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 401)
        self.assertFalse(AdmissionApplication.objects.filter(
            full_name="Brian Otieno").exists())

    def test_rejects_wrong_secret(self):
        response = self.signed_post(self.connection, self.payload,
                                    secret="not-the-secret")
        self.assertEqual(response.status_code, 401)

    def test_rejects_replayed_old_timestamp(self):
        old = str(int((timezone.now() - timedelta(minutes=30)).timestamp()))
        response = self.signed_post(self.connection, self.payload, timestamp=old)
        self.assertEqual(response.status_code, 401)

    def test_rejects_paused_connection(self):
        self.connection.status = "paused"
        self.connection.save(update_fields=["status"])
        response = self.signed_post(self.connection, self.payload)
        self.assertEqual(response.status_code, 403)

    def test_rejects_oversized_payload(self):
        huge = {"answers": {"Child's full name": "x" * (300 * 1024)}}
        response = self.signed_post(self.connection, huge)
        self.assertEqual(response.status_code, 413)

    def test_accepts_valid_submission_and_creates_application(self):
        response = self.signed_post(self.connection, self.payload)
        self.assertEqual(response.status_code, 200, response.content)
        application = AdmissionApplication.objects.get(full_name="Brian Otieno")
        self.assertEqual(application.school, self.school)
        self.assertEqual(application.source, "google_forms")
        self.assertEqual(application.target_class, self.form_one)
        self.assertEqual(application.status, "submitted")
        self.assertEqual(application.external_response_id, "resp-001")

    def test_duplicate_response_id_does_not_create_another_application(self):
        self.signed_post(self.connection, self.payload)
        response = self.signed_post(self.connection, self.payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["state"], "duplicate")
        self.assertEqual(AdmissionApplication.objects.filter(
            full_name="Brian Otieno").count(), 1)

    def test_identical_payload_with_new_id_never_creates_a_second_application(self):
        self.signed_post(self.connection, self.payload)
        repeat = dict(self.payload, response_id="resp-002")
        response = self.signed_post(self.connection, repeat)
        # The repeat is reconciled with the existing application (or rejected
        # as a duplicate) — never turned into a second application.
        self.assertIn(json.loads(response.content)["state"],
                      {"duplicate", "reconciled"})
        self.assertEqual(AdmissionApplication.objects.filter(
            full_name="Brian Otieno").count(), 1)

    def test_missing_required_field_fails_and_shows_error(self):
        payload = {"form_id": self.connection.form_id, "response_id": "resp-003",
                   "answers": {"Parent email": "parent@example.com"}}
        response = self.signed_post(self.connection, payload)
        self.assertEqual(response.status_code, 422)
        self.connection.refresh_from_db()
        self.assertEqual(self.connection.status, "error")
        self.assertIn("full name", self.connection.last_error.lower())

    def test_failed_submission_can_be_retried(self):
        payload = {"form_id": self.connection.form_id, "response_id": "resp-004",
                   "answers": {"Parent email": "parent@example.com"}}
        self.signed_post(self.connection, payload)
        submission = AdmissionSubmission.objects.get(google_response_id="resp-004")
        self.assertEqual(submission.status, "failed")
        AdmissionFieldMapping.objects.create(
            connection=self.connection, question_title="Parent email",
            target_field="parent_email")
        # A failed delivery flags the connection so staff can see it; the
        # school re-activates it from the dashboard before more traffic.
        self.client.post(reverse("module_admissions:connection_detail",
                                 args=[self.connection.pk]), {"action": "activate"})
        payload = {"form_id": self.connection.form_id, "response_id": "resp-005",
                   "answers": {"Child's full name": "Retry Learner",
                               "Parent email": "retry@example.com"}}
        self.signed_post(self.connection, payload)
        application = AdmissionApplication.objects.get(full_name="Retry Learner")
        self.assertEqual(application.parent_email, "retry@example.com")

    def test_medical_answer_is_restricted_and_not_a_student_field(self):
        AdmissionFieldMapping.objects.create(
            connection=self.connection, question_title="Allergies",
            target_field="medical_notes")
        payload = {"form_id": self.connection.form_id, "response_id": "resp-006",
                   "answers": {"Child's full name": "Medical Learner",
                               "Allergies": "Peanuts"}}
        self.signed_post(self.connection, payload)
        application = AdmissionApplication.objects.get(full_name="Medical Learner")
        self.assertEqual(application.medical_notes, "Peanuts")
        self.assertIn("Child's full name", application.submitted_answers)

    def test_other_school_form_cannot_write_into_this_school(self):
        other_connection = AdmissionFormConnection.objects.create(
            school=self.other_school, name="Other form",
            form_url="https://docs.google.com/forms/d/e/1FAIpQLSdOTHER/viewform",
            form_id="1FAIpQLSdOTHER", status="active")
        services.rotate_secret(other_connection)
        AdmissionFieldMapping.objects.create(
            connection=other_connection, question_title="Child's full name",
            target_field="full_name", is_required=True)
        payload = {"form_id": "1FAIpQLSdOTHER", "response_id": "other-1",
                   "answers": {"Child's full name": "Other Applicant"}}
        response = self.signed_post(other_connection, payload)
        self.assertEqual(response.status_code, 200)
        application = AdmissionApplication.objects.get(full_name="Other Applicant")
        self.assertEqual(application.school, self.other_school)
        # And this school's admin still cannot open it.
        self.assertEqual(self.client.get(reverse(
            "module_admissions:application_detail", args=[application.pk])).status_code, 404)


class ConnectionManagementTests(AdmissionsTestBase):
    def test_form_url_is_parsed_and_status_stays_draft(self):
        response = self.client.post(reverse("module_admissions:connection_new"), {
            "name": "New form",
            "form_url": "https://docs.google.com/forms/d/e/1FAIpQLSdNEW/viewform",
            "category": "Form 1 intake",
        })
        self.assertEqual(response.status_code, 302)
        connection = AdmissionFormConnection.objects.get(name="New form")
        self.assertEqual(connection.form_id, "1FAIpQLSdNEW")
        self.assertEqual(connection.status, "draft")
        self.assertTrue(connection.secret_token)
        self.assertEqual(services.connection_secret(connection)[:4], "edu_")

    def test_script_installs_its_trigger_on_the_response_sheet(self):
        """FormApp.openById(publishedFormId) fails in Apps Script with
        "No item with the given ID could be found", so the generated script
        must install a spreadsheet trigger and never open the form."""
        connection = self.make_connection()
        body = self.client.get(
            reverse("module_admissions:connection_detail",
                    args=[connection.pk])).content.decode()
        self.assertIn("forSpreadsheet", body)
        self.assertIn("sendExistingResponses", body)
        self.assertNotIn("FormApp.openById", body)

    def test_activation_requires_a_mapping(self):
        connection = self.make_connection(status="draft")
        self.client.post(reverse("module_admissions:connection_detail",
                                 args=[connection.pk]), {"action": "activate"})
        connection.refresh_from_db()
        self.assertEqual(connection.status, "draft")
        self.map_full_name(connection)
        self.client.post(reverse("module_admissions:connection_detail",
                                 args=[connection.pk]), {"action": "activate"})
        connection.refresh_from_db()
        self.assertEqual(connection.status, "active")

    def test_connection_self_test_runs_before_activation(self):
        """The page says test, then activate — so the self-test must work on a
        draft connection. It used to raise the delivery-only gate and 500."""
        connection = self.make_connection(status="draft")
        self.map_full_name(connection)
        response = self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "test"})
        self.assertEqual(response.status_code, 302)
        connection.refresh_from_db()
        self.assertEqual(connection.test_status, "ok")
        self.assertIsNotNone(connection.tested_at)
        self.assertEqual(connection.status, "draft")

    def test_rejected_self_test_is_shown_not_raised(self):
        connection = self.make_connection(status="draft")
        self.map_full_name(connection)
        with patch.object(services, "verify_webhook",
                          side_effect=services.IntegrationError(
                              "Invalid signature.", 401)):
            response = self.client.post(
                reverse("module_admissions:connection_detail", args=[connection.pk]),
                {"action": "test"}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid signature.")

    def test_rotate_revokes_old_secret(self):
        connection = self.make_connection()
        old = services.connection_secret(connection)
        self.client.post(reverse("module_admissions:connection_detail",
                                 args=[connection.pk]), {"action": "rotate"})
        connection.refresh_from_db()
        self.assertNotEqual(services.connection_secret(connection), old)
        self.assertEqual(connection.status, "draft")

    def test_non_admin_staff_cannot_manage_connections(self):
        staff = User.objects.create_user(username="adm_teacher",
                                         email="t@test.local", password="x",
                                         role="teacher")
        staff.school = self.school
        staff.save()
        self.client.force_login(staff)
        response = self.client.get(reverse("module_admissions:connections"))
        self.assertEqual(response.status_code, 302)

    def test_secret_never_appears_in_the_connection_list(self):
        connection = self.make_connection()
        secret = services.connection_secret(connection)
        body = self.client.get(reverse("module_admissions:connections")).content.decode()
        self.assertNotIn(secret, body)


class SkipStageTests(AdmissionsTestBase):
    """Staff can jump forward over stages and land in the class register."""

    def application(self, **kwargs):
        defaults = dict(
            school=self.school, reference="APP-2027-0600",
            full_name="Skip Learner", gender="Female",
            date_of_birth=date(2013, 5, 4), target_class=self.form_one,
            target_stream=self.stream, academic_year=self.year,
            parent_name="Parent Name", parent_phone="0712345678",
            status="submitted", source="native", submitted_at=timezone.now())
        defaults.update(kwargs)
        return AdmissionApplication.objects.create(**defaults)

    def post_status(self, application, status, **extra):
        data = {"action": "status", "status": status}
        data.update(extra)
        return self.client.post(
            reverse("module_admissions:application_detail",
                    args=[application.pk]), data, follow=True)

    def test_staff_can_jump_from_submitted_to_approved(self):
        application = self.application()
        response = self.post_status(application, "approved",
                                    note="Walk-in, checked at the desk.")
        application.refresh_from_db()
        self.assertEqual(application.status, "approved")
        self.assertContains(response, "Status set to Approved")

    def test_jump_to_enrolled_fills_the_class_register(self):
        application = self.application()
        self.post_status(application, "enrolled")
        application.refresh_from_db()
        self.assertEqual(application.status, "enrolled")
        student = application.student
        self.assertIsNotNone(student)
        self.assertEqual(student.student_class, self.form_one)
        self.assertEqual(student.name, "Skip Learner")
        self.assertEqual(student.gender, "Female")
        self.assertEqual(student.date_of_birth, date(2013, 5, 4))
        self.assertEqual(student.parent_name, "Parent Name")
        self.assertEqual(student.parent_phone, "0712345678")
        self.assertEqual(student.enrolment_state, "active")
        register = self.client.get(reverse("student_list"),
                                   {"class": self.form_one.pk})
        self.assertContains(register, "Skip Learner")
        self.assertContains(register, student.student_id)

    def test_jump_to_enrolled_needs_a_class_first(self):
        application = self.application(target_class=None)
        response = self.post_status(application, "enrolled")
        application.refresh_from_db()
        self.assertNotEqual(application.status, "enrolled")
        self.assertIsNone(application.student_id)
        self.assertContains(response, "Choose the class")
        self.assertFalse(Student.objects.filter(
            school=self.school, name="Skip Learner").exists())

    def test_a_backward_move_is_still_refused(self):
        application = self.application(status="under_review")
        response = self.post_status(application, "submitted")
        application.refresh_from_db()
        self.assertEqual(application.status, "under_review")
        self.assertContains(response, "Cannot move an application")


class EnrolmentTests(AdmissionsTestBase):
    def application(self, **kwargs):
        defaults = dict(
            school=self.school, reference="APP-2027-0500", full_name="Enrol Me",
            gender="Female", date_of_birth=date(2013, 5, 4),
            target_class=self.form_one, academic_year=self.year,
            parent_name="Parent Name", parent_phone="0712345678",
            status="approved", source="native", submitted_at=timezone.now())
        defaults.update(kwargs)
        return AdmissionApplication.objects.create(**defaults)

    def test_enrol_creates_one_student_and_reuses_registration(self):
        application = self.application()
        student, created = services.enrol_application(application, self.user)
        self.assertTrue(created)
        self.assertEqual(student.school, self.school)
        self.assertEqual(student.student_class, self.form_one)
        self.assertTrue(student.student_id)
        application.refresh_from_db()
        self.assertEqual(application.status, "enrolled")
        self.assertEqual(application.student_id, student.pk)
        # Re-running never creates a duplicate student.
        again, created_again = services.enrol_application(application, self.user)
        self.assertFalse(created_again)
        self.assertEqual(again.pk, student.pk)
        self.assertEqual(Student.objects.filter(
            school=self.school, name="Enrol Me").count(), 1)

    def test_payment_rule_blocks_enrolment_until_verified(self):
        settings_obj = services.settings_for(self.school)
        settings_obj.requires_payment_before_enrolment = True
        settings_obj.save()
        application = self.application(registration_fee=Decimal("2500.00"),
                                       status="registration_pending")
        with self.assertRaises(services.LifecycleError):
            services.enrol_application(application, self.user)
        application.payment_status = "verified"
        application.save(update_fields=["payment_status"])
        student, created = services.enrol_application(application, self.user)
        self.assertTrue(created)
        self.assertTrue(student.student_id)

    def test_offer_acceptance_required_when_configured(self):
        application = self.application(status="offer_issued")
        services.issue_offer(application, self.user)
        with self.assertRaises(services.LifecycleError):
            services.enrol_application(application, self.user)
        offer = application.offer_record
        services.respond_to_offer(offer, "accept", actor=self.user)
        application.refresh_from_db()
        self.assertEqual(application.status, "offer_accepted")

    def test_offer_issue_and_letter(self):
        application = self.application(status="approved")
        services.issue_offer(application, self.user, days=10)
        application.refresh_from_db()
        self.assertEqual(application.status, "offer_issued")
        letter = self.client.get(reverse("module_admissions:offer_letter",
                                         args=[application.pk]))
        self.assertEqual(letter.status_code, 200)
        self.assertContains(letter, "ADMISSION OFFER")

    def test_withdrawal_keeps_the_student_record(self):
        application = self.application()
        student, _ = services.enrol_application(application, self.user)
        self.client.post(reverse("module_admissions:application_detail",
                                 args=[application.pk]),
                         {"action": "withdraw", "note": "Family relocated"})
        application.refresh_from_db()
        self.assertEqual(application.status, "withdrawn")
        self.assertTrue(Student.objects.filter(pk=student.pk).exists())

    def test_existing_student_registration_still_works(self):
        response = self.client.get(reverse("student_list"))
        self.assertEqual(response.status_code, 200)


class RegisterLifecycleTests(AdmissionsTestBase):
    """Centre actions (enrol, re-enrol, transfer, graduate) reach the register."""

    def enrolled_application(self):
        application = AdmissionApplication.objects.create(
            school=self.school, reference="APP-2027-0777",
            full_name="Lifecycle Learner", gender="Male",
            date_of_birth=date(2012, 3, 1), target_class=self.form_one,
            academic_year=self.year, parent_name="Parent",
            parent_phone="0700000000", status="approved", source="native",
            submitted_at=timezone.now())
        student, _ = services.enrol_application(application, self.user)
        application.refresh_from_db()
        return application, student

    def test_enrolment_marks_the_register_active(self):
        _, student = self.enrolled_application()
        student.refresh_from_db()
        self.assertEqual(student.enrolment_state, "active")
        body = self.client.get(reverse("student_list")).content.decode()
        self.assertIn("Lifecycle Learner", body)
        self.assertIn("st-active", body)

    def test_transfer_action_is_visible_in_the_register(self):
        application, student = self.enrolled_application()
        self.client.post(
            reverse("module_admissions:application_detail", args=[application.pk]),
            {"action": "transfer", "transfer_school": "Rival High"})
        student.refresh_from_db()
        self.assertEqual(student.enrolment_state, "transferred")
        self.assertEqual(student.enrolment_state_note, "Transferred to Rival High.")
        body = self.client.get(reverse("student_list")).content.decode()
        self.assertIn("?state=transferred", body)
        self.assertIn("st-transferred", body)

    def test_completion_marks_the_learner_graduated(self):
        application, student = self.enrolled_application()
        self.client.post(
            reverse("module_admissions:application_detail", args=[application.pk]),
            {"action": "complete", "note": "Sat final exams."})
        student.refresh_from_db()
        self.assertEqual(student.enrolment_state, "graduated")
        body = self.client.get(
            reverse("student_list") + "?state=graduated").content.decode()
        self.assertIn("Lifecycle Learner", body)
        self.assertIn("st-graduated", body)

    def test_reenrolment_returns_a_graduate_to_active(self):
        application, student = self.enrolled_application()
        detail = reverse("module_admissions:application_detail", args=[application.pk])
        self.client.post(detail, {"action": "complete"})
        student.refresh_from_db()
        self.assertEqual(student.enrolment_state, "graduated")
        application.refresh_from_db()
        application.status = "enrolled"
        application.save(update_fields=["status"])
        self.client.post(detail, {"action": "reenrol",
                                  "academic_year": str(self.year.pk)})
        student.refresh_from_db()
        self.assertEqual(student.enrolment_state, "active")
        body = self.client.get(reverse("student_list") + "?state=active").content.decode()
        self.assertIn("Lifecycle Learner", body)

    def test_withdrawal_is_visible_in_the_register(self):
        application, student = self.enrolled_application()
        self.client.post(
            reverse("module_admissions:application_detail", args=[application.pk]),
            {"action": "withdraw", "note": "Family relocated."})
        student.refresh_from_db()
        self.assertEqual(student.enrolment_state, "withdrawn")
        body = self.client.get(
            reverse("student_list") + "?state=withdrawn").content.decode()
        self.assertIn("Lifecycle Learner", body)

    def test_register_status_filter_hides_other_states(self):
        _, student = self.enrolled_application()
        services.set_student_state(student, "graduated", actor=self.user,
                                   note="Completed final year.")
        active = self.client.get(
            reverse("student_list") + "?state=active").content.decode()
        self.assertNotIn("Lifecycle Learner", active)
        graduated = self.client.get(
            reverse("student_list") + "?state=graduated").content.decode()
        self.assertIn("Lifecycle Learner", graduated)


class FieldMappingTests(AdmissionsTestBase):
    def test_date_and_gender_and_class_are_coerced(self):
        connection = self.make_connection()
        AdmissionFieldMapping.objects.create(
            connection=connection, question_title="Child's full name",
            target_field="full_name", is_required=True)
        AdmissionFieldMapping.objects.create(
            connection=connection, question_title="Date of birth",
            target_field="date_of_birth")
        AdmissionFieldMapping.objects.create(
            connection=connection, question_title="Sex", target_field="gender")
        AdmissionFieldMapping.objects.create(
            connection=connection, question_title="Class applying for",
            target_field="requested_class")
        data, errors = services.apply_answers(connection, {
            "Child's full name": "Coerced Learner",
            "Date of birth": "09/03/2014",
            "Sex": "F",
            "Class applying for": "form 1",
        })
        self.assertEqual(errors, [])
        self.assertEqual(data["date_of_birth"], date(2014, 3, 9))
        self.assertEqual(data["gender"], "Female")
        self.assertEqual(data["requested_class"], self.form_one)

    def test_unmatched_class_reports_an_error(self):
        connection = self.make_connection()
        AdmissionFieldMapping.objects.create(
            connection=connection, question_title="Child's full name",
            target_field="full_name", is_required=True)
        AdmissionFieldMapping.objects.create(
            connection=connection, question_title="Class applying for",
            target_field="requested_class", is_required=True)
        data, errors = services.apply_answers(connection, {
            "Child's full name": "No Class", "Class applying for": "Form 9"})
        self.assertTrue(any("does not match" in error for error in errors))


class DocumentAccessTests(AdmissionsTestBase):
    def test_document_download_is_tenant_scoped(self):
        from django.core.files.base import ContentFile
        from .models import AdmissionDocument

        application = AdmissionApplication.objects.create(
            school=self.school, reference="APP-2027-0700", full_name="Doc Learner",
            status="submitted", source="native")
        document = AdmissionDocument.objects.create(
            application=application, kind="Birth certificate",
            original_name="birth.pdf", mime_type="application/pdf")
        document.file.save("birth.pdf", ContentFile(b"%PDF-1.4 test"))
        ok = self.client.get(reverse("module_admissions:document_download",
                                     args=[application.pk, document.pk]))
        self.assertEqual(ok.status_code, 200)
        # Another tenant's admin cannot fetch it through the endpoint.
        other_admin = User.objects.create_user(
            username="other_admin", email="oa@test.local", password="x", role="admin")
        other_admin.school = self.other_school
        other_admin.save()
        self.client.force_login(other_admin)
        denied = self.client.get(reverse("module_admissions:document_download",
                                         args=[application.pk, document.pk]))
        self.assertEqual(denied.status_code, 404)


class RegisterEditingTests(AdmissionsTestBase):
    """View/Edit actions and the register's rank column."""

    def setUp(self):
        super().setUp()
        self.student = Student.objects.create(
            school=self.school, name="Edit Me", student_id="STU-EDIT-1",
            gender="Male", student_class=self.form_one,
            parent_name="Old Parent", parent_phone="0700000001")

    def test_edit_returns_every_changed_field_for_the_register_row(self):
        response = self.client.post(
            reverse("edit_student", args=[self.student.pk]),
            {"name": "Edited Learner", "gender": "Female",
             "student_type": "Boarding", "date_of_birth": "2012-04-03",
             "student_class": self.form_one.pk,
             "parent_name": "New Parent", "parent_phone": "0711111111",
             "enrolment_state": "graduated"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        data = payload["student"]
        for key in ("gender", "class_name", "stream_name", "type_label",
                    "dob_display", "parent_name", "parent_phone", "prefect",
                    "enrolment_state", "enrolment_state_label"):
            self.assertIn(key, data)
        self.assertEqual(data["gender"], "Female")
        self.assertEqual(data["type_label"], "Boarder")
        self.assertEqual(data["parent_name"], "New Parent")
        self.assertEqual(data["dob_display"], "Apr 03, 2012")
        self.assertEqual(data["enrolment_state"], "graduated")
        self.student.refresh_from_db()
        self.assertEqual(self.student.enrolment_state, "graduated")
        body = self.client.get(reverse("student_list")).content.decode()
        self.assertIn("st-graduated", body)

    def test_register_status_edit_uses_the_audited_lifecycle_service(self):
        """Editing the register status must go through set_student_state.

        Saving the form directly changes the badge but skips the lifecycle
        timestamp, the acting user and the lifecycle audit entry.
        """
        from results.models import AuditLog

        self.assertFalse(self.student.enrolment_state_changed_at)
        response = self.client.post(
            reverse("edit_student", args=[self.student.pk]),
            {"name": self.student.name, "gender": "Male",
             "student_type": "Day Scholar", "student_class": self.form_one.pk,
             "parent_name": self.student.parent_name,
             "parent_phone": self.student.parent_phone,
             "enrolment_state": "withdrawn"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)

        self.student.refresh_from_db()
        self.assertEqual(self.student.enrolment_state, "withdrawn")
        self.assertIsNotNone(self.student.enrolment_state_changed_at)
        self.assertEqual(self.student.modified_by_id, self.user.pk)
        entry = AuditLog.objects.filter(
            model_name="Student", object_id=str(self.student.pk),
            action=f"Student marked "
                   f"{self.student.get_enrolment_state_display().lower()}").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.school_id, self.school.pk)
        self.assertEqual(entry.before, {"enrolment_state": "active"})
        self.assertEqual(entry.after, {"enrolment_state": "withdrawn"})

    def test_rank_falls_back_to_the_latest_exam_the_learner_sat(self):
        from results.models import Exam, Result, Subject
        from results.views import _latest_exam_rank_map

        subject = Subject.objects.create(school=self.school, name="Maths")
        older = Exam.objects.create(name="Term One Exam", year=2026,
                                    school=self.school)
        newer = Exam.objects.create(name="Term Two Exam", year=2026,
                                    school=self.school)
        peer = Student.objects.create(
            school=self.school, name="Peer Learner", student_id="STU-EDIT-2",
            student_class=self.form_one)
        for marks, exam in ((80, older), (60, newer)):
            Result.objects.create(student=peer, subject=subject, exam=exam,
                                  marks=marks, school=self.school)
        # The learner only has marks for the earlier exam.
        Result.objects.create(student=self.student, subject=subject, exam=older,
                              marks=70, school=self.school)

        ranks = _latest_exam_rank_map(self.school, [self.student, peer])
        self.assertIn(self.student.pk, ranks)
        self.assertEqual(ranks[self.student.pk]["exam"], "Term One Exam")
        # Ranked against the class cohort that sat that same exam.
        self.assertEqual(ranks[self.student.pk]["rank"], 2)
        self.assertEqual(ranks[self.student.pk]["of"], 2)
        self.assertIn(peer.pk, ranks)
        self.assertEqual(ranks[peer.pk]["exam"], "Term Two Exam")


class FormResponsesInboxTests(AdmissionsTestBase):
    """Staff see every delivered answer in the app, not only in Google Sheets."""

    def setUp(self):
        super().setUp()
        self.connection = self.make_connection()
        self.map_full_name(self.connection)
        self.payload = {
            "form_id": self.connection.form_id,
            "response_id": "resp-inbox-1",
            "answers": {
                "Child's full name": "Brian Otieno",
                "Parent phone": "0700111222",
                "Medical notes": "Asthmatic",
            },
        }

    def test_inbox_lists_every_answer_and_the_filed_application(self):
        self.signed_post(self.connection, self.payload)
        response = self.client.get(
            reverse("module_admissions:form_responses"))

        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Brian Otieno", body)
        self.assertIn("0700111222", body)
        self.assertIn("Medical notes", body)
        self.assertIn("Asthmatic", body)
        application = AdmissionApplication.objects.get(full_name="Brian Otieno")
        self.assertIn(application.reference, body)

    def test_inbox_is_scoped_to_the_signed_in_school(self):
        other_connection = AdmissionFormConnection.objects.create(
            school=self.other_school, name="Other form",
            form_url="https://docs.google.com/forms/d/e/1FAIpQLSdOTHER/viewform",
            form_id="1FAIpQLSdOTHER", status="active")
        AdmissionSubmission.objects.create(
            connection=other_connection, school=self.other_school,
            google_response_id="foreign-1",
            payload={"answers": {"Child's full name": "Foreign Learner"}},
            status="received")

        body = self.client.get(
            reverse("module_admissions:form_responses")).content.decode()
        self.assertNotIn("Foreign Learner", body)

    def test_empty_inbox_explains_the_delivery_checks(self):
        response = self.client.get(
            reverse("module_admissions:form_responses"))
        self.assertContains(response, "No response has reached EduData Hub yet")
        self.assertContains(response, "installTrigger()")
        self.assertContains(response, "sendExistingResponses()")

    def test_manual_import_files_a_response_google_could_not_deliver(self):
        response = self.client.post(
            reverse("module_admissions:form_responses"),
            {"connection": self.connection.pk,
             "answers": "Child's full name = Manual Learner\n"
                        "Parent phone: 0700999888"},
            follow=True)

        self.assertEqual(response.status_code, 200)
        application = AdmissionApplication.objects.get(full_name="Manual Learner")
        self.assertEqual(application.school, self.school)
        self.assertEqual(application.source, "google_forms")
        submission = AdmissionSubmission.objects.get(application=application)
        self.assertEqual(submission.status, "processed")
        self.assertTrue(submission.google_response_id.startswith("manual-"))
        self.assertContains(response, application.reference)

    def test_manual_import_refuses_another_schools_connection(self):
        other_connection = AdmissionFormConnection.objects.create(
            school=self.other_school, name="Other form",
            form_url="https://docs.google.com/forms/d/e/1FAIpQLSdOTHER/viewform",
            form_id="1FAQsdOTHER", status="active")
        response = self.client.post(
            reverse("module_admissions:form_responses"),
            {"connection": other_connection.pk,
             "answers": "Child's full name = Intruder"})
        self.assertEqual(response.status_code, 404)
        self.assertFalse(AdmissionApplication.objects.filter(
            school=self.other_school, full_name="Intruder").exists())


class _FakeFormResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FormQuestionImportTests(AdmissionsTestBase):
    """The mapping screen fills itself from the form, not from traffic alone."""

    def form_page(self, items, title="End Year Exam"):
        data = [None, [None, items, None, None, None, None, None, None, title]]
        return ("<html><script>var FB_PUBLIC_LOAD_DATA_ = " + json.dumps(data)
                + ";</script></html>").encode()

    @patch("modules.admissions.services.urllib.request.urlopen")
    def test_loading_questions_lists_them_before_any_submission(self, mock_open):
        mock_open.return_value = _FakeFormResponse(self.form_page([
            ["q1", "Child's full name", None, 0],
            ["q2", "Section break", None, 8],
            ["q3", "Applying for class", None, 2],
        ]))
        connection = self.make_connection(status="draft")
        self.assertFalse(connection.submissions.exists())
        response = self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "fetch_questions"}, follow=True)

        connection.refresh_from_db()
        self.assertEqual(connection.question_titles,
                         ["Child's full name", "Applying for class"])
        body = response.content.decode()
        self.assertIn("Child&#x27;s full name", body)
        self.assertIn("Applying for class", body)
        self.assertNotIn("Section break", body)

    @patch("modules.admissions.services.urllib.request.urlopen")
    def test_private_form_explains_failure_and_keeps_paste_fallback(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("blocked")
        connection = self.make_connection(status="draft")
        response = self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "fetch_questions"}, follow=True)

        connection.refresh_from_db()
        self.assertEqual(connection.question_titles, [])
        self.assertContains(response, "Paste the question titles instead")

    def test_pasted_question_titles_fill_the_mapping_table(self):
        connection = self.make_connection(status="draft")
        self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "save_questions",
             "question_titles": "Full Name\n\n  Class  \nFull Name"})

        connection.refresh_from_db()
        self.assertEqual(connection.question_titles, ["Full Name", "Class"])
        body = self.client.get(reverse(
            "module_admissions:connection_detail", args=[connection.pk])).content.decode()
        self.assertIn("Full Name", body)
        self.assertIn("save mappings", body.lower())

    def test_setting_a_question_to_ignore_removes_its_mapping(self):
        connection = self.make_connection()
        mapping = self.map_full_name(connection)
        self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "add_mapping",
             "question_title": ["Child's full name"], "target_field": [""]})

        self.assertFalse(AdmissionFieldMapping.objects.filter(pk=mapping.pk).exists())

    @patch("modules.admissions.services.urllib.request.urlopen")
    def test_form_without_questions_is_reported_not_guessed(self, mock_open):
        mock_open.return_value = _FakeFormResponse(self.form_page([
            ["q1", "Untitled Question", None, 6],
        ], title=""))
        titles, form_title, error = services.fetch_form_questions("1FAIpQLSdEMPTY")
        self.assertEqual(titles, [])
        self.assertIn("no questions", error.lower())


class ResponseSheetPullTests(AdmissionsTestBase):
    """A private preview cannot be pushed to, so responses are pulled from the
    response sheet instead."""

    SHEET_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    SHEET = ("https://docs.google.com/spreadsheets/d/" + SHEET_ID
             + "/edit#gid=42")

    def test_sheet_link_and_tab_are_parsed(self):
        self.assertEqual(services.parse_sheet_id(self.SHEET), self.SHEET_ID)
        self.assertEqual(services.parse_sheet_gid(self.SHEET), "42")
        self.assertEqual(services.parse_sheet_id("not a link"), "")
        self.assertEqual(services.parse_sheet_gid("no tab here"), "")

    @patch("modules.admissions.services.urllib.request.urlopen")
    def test_sheet_rows_are_read_as_csv(self, mock_open):
        mock_open.return_value = _FakeFormResponse(
            b'Timestamp,"Child\'s full name"\r\n'
            b"11/23/2026 11:33:00,Amina Wanjiru\r\n"
            b"11/23/2026 11:35:00,\r\n")
        connection = self.make_connection(spreadsheet_url=self.SHEET)

        headers, rows, error = services.fetch_sheet_rows(connection)

        self.assertEqual(error, "")
        self.assertEqual(headers, ["Timestamp", "Child's full name"])
        self.assertEqual(rows, [
            ["11/23/2026 11:33:00", "Amina Wanjiru"],
            ["11/23/2026 11:35:00", ""],
        ])

    @patch("modules.admissions.services.urllib.request.urlopen")
    def test_private_sheet_asks_for_link_sharing(self, mock_open):
        """Google refusing the sheet is the common case: the sheet is private."""
        mock_open.side_effect = urllib.error.HTTPError(
            "https://docs.google.com", 403, "Forbidden", {}, None)
        connection = self.make_connection(spreadsheet_url=self.SHEET)

        headers, rows, error = services.fetch_sheet_rows(connection)

        self.assertEqual((headers, rows), ([], []))
        self.assertIn("Anyone with the link", error)

    def test_saving_a_bad_sheet_link_is_rejected(self):
        connection = self.make_connection()
        response = self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "save_sheet", "spreadsheet_url": "https://example.com/nope"},
            follow=True)

        connection.refresh_from_db()
        self.assertEqual(connection.spreadsheet_url, "")
        self.assertContains(response, "spreadsheets/d")

    def test_saved_sheet_link_enables_the_pull_button(self):
        connection = self.make_connection()
        self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "save_sheet", "spreadsheet_url": self.SHEET})

        connection.refresh_from_db()
        self.assertEqual(connection.spreadsheet_id, self.SHEET_ID)
        body = self.client.get(reverse(
            "module_admissions:connection_detail",
            args=[connection.pk])).content.decode()
        self.assertIn("Pull responses now", body)

    @patch("modules.admissions.services.fetch_sheet_rows")
    def test_pulling_files_rows_and_skips_repeats(self, mock_rows):
        mock_rows.return_value = (
            ["Timestamp", "Child's full name"],
            [["23/11/2026 11:33", "Amina Wanjiru"],
             ["23/11/2026 11:35", "Brian Otieno"]],
            "")
        connection = self.make_connection(spreadsheet_url=self.SHEET)
        self.map_full_name(connection)
        url = reverse("module_admissions:connection_detail", args=[connection.pk])

        response = self.client.post(url, {"action": "sync_sheet"}, follow=True)

        self.assertContains(response, "2 response(s) pulled")
        self.assertEqual(
            connection.submissions.filter(status="processed").count(), 2)
        self.assertEqual(
            AdmissionApplication.objects.filter(
                school=self.school, source="google_forms").count(), 2)

        # Pulling the same sheet again must not create second applications.
        self.client.post(url, {"action": "sync_sheet"}, follow=True)

        self.assertEqual(
            AdmissionApplication.objects.filter(school=self.school).count(), 2)
        # The same rows are recognised, not filed again.
        self.assertEqual(connection.submissions.count(), 2)
        self.assertEqual(
            connection.submissions.filter(attempts=2).count(), 2)


class ApplicationWindowTests(AdmissionsTestBase):
    """A school closes its one form instead of rebuilding connections; the
    system must refuse responses while closed and accept them once reopened."""

    def close(self, connection):
        return self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "close_applications"})

    def open(self, connection):
        return self.client.post(
            reverse("module_admissions:connection_detail", args=[connection.pk]),
            {"action": "open_applications"})

    def test_closing_refuses_new_responses_and_opening_accepts_again(self):
        connection = self.make_connection()
        self.map_full_name(connection)

        self.assertEqual(self.close(connection).status_code, 302)
        connection.refresh_from_db()
        self.assertFalse(connection.applications_open)
        self.assertFalse(connection.is_accepting_applications)

        payload = {"form_id": connection.form_id, "response_id": "resp-closed-1",
                   "answers": {"Child's full name": "Closed Learner"}}
        submission, state = services.ingest_submission(connection, payload)
        self.assertEqual(state, "ignored")
        self.assertEqual(submission.status, "ignored")
        self.assertIn("closed", submission.error.lower())
        self.assertFalse(AdmissionApplication.objects.filter(
            school=self.school, full_name="Closed Learner").exists())

        self.assertEqual(self.open(connection).status_code, 302)
        connection.refresh_from_db()
        self.assertTrue(connection.is_accepting_applications)

        payload["response_id"] = "resp-open-1"
        payload["answers"] = {"Child's full name": "Open Learner"}
        submission, state = services.ingest_submission(connection, payload)
        self.assertIn(state, ("processed", "reconciled"))
        self.assertTrue(AdmissionApplication.objects.filter(
            school=self.school, full_name="Open Learner").exists())

    def test_rows_seen_while_closed_are_never_filed_after_reopening(self):
        connection = self.make_connection(
            spreadsheet_url="https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit",
            spreadsheet_id="1AbCd", applications_open=False)
        self.map_full_name(connection)

        def rows(connection, timeout=20):
            return (["Timestamp", "Child's full name"],
                    [["23/11/2026 11:33", "Late Learner"]], "")

        with patch.object(services, "fetch_sheet_rows", side_effect=rows):
            result = services.sync_connection_from_sheet(connection)
            self.assertEqual(result["closed"], 1)
            self.assertEqual(result["sent"], 0)

            connection.applications_open = True
            connection.save(update_fields=["applications_open"])
            result = services.sync_connection_from_sheet(connection)

        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertFalse(AdmissionApplication.objects.filter(
            school=self.school, full_name="Late Learner").exists())

    def test_intake_dates_also_close_the_window(self):
        intake = AdmissionIntake.objects.create(
            school=self.school, name="Closed intake",
            closes_on=timezone.localdate() - timedelta(days=1))
        connection = self.make_connection(intake=intake)
        self.assertFalse(connection.is_accepting_applications)
        self.assertIn("closed on", connection.applications_window_note)

    def test_connection_page_shows_the_window_and_both_actions(self):
        connection = self.make_connection()
        body = self.client.get(reverse(
            "module_admissions:connection_detail",
            args=[connection.pk])).content.decode()
        self.assertIn("Close applications", body)

        connection.applications_open = False
        connection.save(update_fields=["applications_open"])
        body = self.client.get(reverse(
            "module_admissions:connection_detail",
            args=[connection.pk])).content.decode()
        self.assertIn("Open applications", body)
        self.assertIn("Closed", body)

    def test_dashboard_pipeline_is_numbers_only(self):
        response = self.client.get(reverse("module_admissions:overview"))
        self.assertEqual(response.status_code, 200)
        for stage in response.context["pipeline_board"]:
            self.assertEqual(set(stage), {"label", "count", "url"})
        self.assertContains(response, "View all →", count=6)


class AutomaticSheetPullTests(AdmissionsTestBase):
    """Staff should never have to click pull: every form's sheet is checked
    on a timer, and one broken spreadsheet must not stop the rest."""

    SHEET = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit"

    def sheet_connection(self, name, **kwargs):
        connection = self.make_connection(
            name=name, spreadsheet_url=self.SHEET, spreadsheet_id="1AbCd", **kwargs)
        self.map_full_name(connection)
        return connection

    def test_every_form_with_a_sheet_is_pulled(self):
        self.sheet_connection("Form A")
        self.sheet_connection("Form B")

        def rows(connection, timeout=20):
            return (["Timestamp", "Child's full name"],
                    [["23/11/2026 11:33", f"Learner {connection.name}"]], "")

        with patch.object(services, "fetch_sheet_rows", side_effect=rows):
            summary = sync.sync_all_sheets()

        self.assertEqual(summary["connections"], 2)
        self.assertEqual(summary["sent"], 2)
        self.assertEqual(
            AdmissionApplication.objects.filter(
                school=self.school, source="google_forms").count(), 2)

    def test_paused_and_unlinked_connections_are_left_alone(self):
        self.sheet_connection("Paused form", status="paused")
        self.sheet_connection("Disconnected form", status="disconnected")
        self.make_connection(name="No sheet link")

        with patch.object(services, "fetch_sheet_rows") as fetch:
            summary = sync.sync_all_sheets()

        self.assertEqual(summary["connections"], 0)
        fetch.assert_not_called()

    def test_one_broken_sheet_does_not_stop_the_others(self):
        self.sheet_connection("Broken form")
        self.sheet_connection("Working form")

        def rows(connection, timeout=20):
            if connection.name == "Broken form":
                return [], [], "Google refused to share the sheet."
            return (["Timestamp", "Child's full name"],
                    [["23/11/2026 11:33", "Amina Wanjiru"]], "")

        with patch.object(services, "fetch_sheet_rows", side_effect=rows):
            summary = sync.sync_all_sheets()

        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["sent"], 1)
        self.assertTrue(any("Broken form" in error for error in summary["errors"]))
        self.assertTrue(AdmissionApplication.objects.filter(
            school=self.school, full_name="Amina Wanjiru").exists())

    def test_pull_interval_defaults_to_three_minutes(self):
        self.assertEqual(sync.interval_seconds(), 180)
        with override_settings(ADMISSIONS_SHEET_SYNC_SECONDS="5"):
            self.assertEqual(sync.interval_seconds(), 60)

    @override_settings(ADMISSIONS_AUTO_SYNC_ENABLED=False)
    def test_scheduler_can_be_switched_off(self):
        self.assertFalse(sync.start_scheduler())

    def test_connection_page_states_the_pull_is_automatic(self):
        connection = self.sheet_connection("Form A")
        body = self.client.get(reverse(
            "module_admissions:connection_detail",
            args=[connection.pk])).content.decode()
        self.assertIn("pulled about every", body)
        self.assertIn("Pull responses now", body)


class ApplicationPageLayoutTests(AdmissionsTestBase):
    """The application page is a dense numbered card grid, not a page with a
    half-empty column, and every action stays on it."""

    def test_page_has_numbered_cards_and_readiness(self):
        application = AdmissionApplication.objects.create(
            school=self.school, reference="APP-TEST-0001", full_name="Dense Layout",
            target_class=self.form_one, academic_year=self.year, status="submitted",
            source="google_forms", parent_name="Parent", parent_phone="0700000000")
        response = self.client.get(reverse(
            "module_admissions:application_detail", args=[application.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for label in ("Applicant &amp; family", "Review &amp; decision", "Documents",
                      "Placement &amp; registration", "Assessments &amp; interviews",
                      "Admission offer", "Enrolment", "Registration payment",
                      "Lifecycle", "Notes &amp; history"):
            self.assertIn(label, body)
        self.assertEqual(body.count('class="app-row"'), 5)
        self.assertIn("Details complete", body)
        for decision in ("approve", "reject", "waitlist"):
            self.assertIn(f'name="decision" value="{decision}"', body)
        for action in ("enrol", "issue_offer", "schedule_assessment",
                       "upload_document", "set_placement", "payment", "note"):
            self.assertIn(f'name="action" value="{action}"', body)
