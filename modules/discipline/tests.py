"""Tests for the discipline module.

Covers: models & constraints, recording workflow (teacher Pending vs admin
auto-approve), approval queue, progressive-discipline escalation automation
(idempotent), notification failure isolation (SMS/email errors never break
recording), tenant isolation, permission gating, reports + PDF report card,
and the parent portal tab with appeals.
"""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.models import (
    AuditLog,
    School,
    SchoolClass,
    Student,
    Teacher,
    TeacherPermission,
)
from modules.payments.models import StudentParentLink
from .models import (
    BehaviorAuditLog,
    BehaviorCategory,
    BehaviorRecord,
    EscalationRule,
    EscalationRun,
    InterventionPlan,
    ProbationRecord,
)
from . import services

User = get_user_model()


class DisciplineTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Justice Academy")
        self.other_school = School.objects.create(name="Rival Academy")

        self.admin = User.objects.create_superuser(
            username="disc_admin", email="admin@justice.test", password="x"
        )
        self.admin.school = self.school
        self.admin.save()

        self.teacher_user = User.objects.create_user(
            username="disc_teacher", email="teacher@justice.test", password="x",
            role="teacher", school=self.school,
        )
        self.teacher = Teacher.objects.create(
            school=self.school, full_name="Jane Doe", email="teacher@justice.test",
        )
        self.teacher_perm = TeacherPermission.objects.get(teacher=self.teacher)
        self.teacher_perm.can_access_discipline = True
        self.teacher_perm.save()

        self.klass = SchoolClass.objects.create(name="Form 3", school=self.school)
        self.student = Student.objects.create(
            school=self.school, name="Njeri Kamau",
            student_id="STU-DISC1", student_class=self.klass,
        )
        self.other_student = Student.objects.create(
            school=self.other_school, name="Outsider", student_id="OTH-D1",
        )

        self.client.force_login(self.admin)


class ModelTests(DisciplineTestBase):
    def test_category_defaults_and_uniqueness(self):
        cat = BehaviorCategory.objects.create(
            school=self.school, name="Tardiness", type="Demerit", default_points=-2,
        )
        self.assertEqual(cat.default_points, -2)
        self.assertTrue(cat.is_active)
        from django.db import IntegrityError, transaction
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                BehaviorCategory.objects.create(
                    school=self.school, name="Tardiness", type="Merit",
                )

    def test_is_merit_property(self):
        cat = BehaviorCategory.objects.create(
            school=self.school, name="Good Deed", type="Merit", default_points=3,
        )
        rec = BehaviorRecord.objects.create(
            school=self.school, student=self.student, category=cat,
            points=3, description="Helped a classmate",
        )
        self.assertTrue(rec.is_merit)

    def test_audit_log_created_with_record(self):
        cat = BehaviorCategory.objects.create(
            school=self.school, name="Leadership", type="Merit", default_points=4,
        )
        rec = services.create_record(
            school=self.school, student=self.student, category=cat,
            recorded_by=self.admin, description="Led assembly",
        )
        self.assertEqual(rec[0].status, "Approved")  # admin -> auto-approved
        self.assertTrue(
            BehaviorAuditLog.objects.filter(record=rec[0], action="Created").exists()
        )


class SeedTests(DisciplineTestBase):
    def test_default_categories_seeded_once(self):
        created = services.default_categories(self.school)
        self.assertTrue(created)
        again = services.default_categories(self.school)
        self.assertEqual(again, [])  # idempotent

    def test_default_rules_seeded(self):
        services.ensure_default_rules(self.school)
        self.assertGreaterEqual(
            EscalationRule.objects.filter(school=self.school).count(), 4
        )


class WorkflowTests(DisciplineTestBase):
    def setUp(self):
        super().setUp()
        self.merit = BehaviorCategory.objects.create(
            school=self.school, name="Academic Excellence", type="Merit",
            default_points=5,
        )
        self.demerit = BehaviorCategory.objects.create(
            school=self.school, name="Disruptive", type="Demerit",
            default_points=-3,
        )

    def test_teacher_files_pending_admin_files_approved(self):
        rec_t, _ = services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.teacher_user, description="Shouting in class",
        )
        self.assertEqual(rec_t.status, "Pending")
        rec_a, _ = services.create_record(
            school=self.school, student=self.student, category=self.merit,
            recorded_by=self.admin, description="Top of class",
        )
        self.assertEqual(rec_a.status, "Approved")

    def test_points_default_to_category(self):
        rec, _ = services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="No description needed",
        )
        self.assertEqual(rec.points, -3)

    def test_approval_flow_via_view(self):
        rec, _ = services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.teacher_user, description="Late to school",
        )
        self.assertEqual(rec.status, "Pending")
        resp = self.client.post(
            reverse("module_discipline:approve_record", args=[rec.id])
        )
        self.assertEqual(resp.status_code, 302)
        rec.refresh_from_db()
        self.assertEqual(rec.status, "Approved")
        self.assertTrue(
            BehaviorAuditLog.objects.filter(record=rec, action__startswith="Approved").exists()
        )

    def test_reject_flow_via_view(self):
        rec, _ = services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.teacher_user, description="Reported in error",
        )
        resp = self.client.post(
            reverse("module_discipline:reject_record", args=[rec.id])
        )
        self.assertEqual(resp.status_code, 302)
        rec.refresh_from_db()
        self.assertEqual(rec.status, "Rejected")

    def test_non_admin_cannot_approve(self):
        rec, _ = services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.teacher_user, description="Late",
        )
        self.client.force_login(self.teacher_user)
        resp = self.client.post(
            reverse("module_discipline:approve_record", args=[rec.id])
        )
        self.assertEqual(resp.status_code, 302)
        rec.refresh_from_db()
        self.assertEqual(rec.status, "Pending")

    def test_quick_record_view_creates_record(self):
        resp = self.client.post(reverse("module_discipline:quick_record"), {
            "student": self.student.id,
            "category": self.merit.id,
            "points": "",
            "description": "Quick entry",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            BehaviorRecord.objects.filter(
                student=self.student, description="Quick entry"
            ).exists()
        )

    def test_student_points_and_rating(self):
        services.create_record(
            school=self.school, student=self.student, category=self.merit,
            recorded_by=self.admin, description="A",
        )
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="B",
        )
        self.assertEqual(services.student_points(self.student), 2)
        self.assertEqual(services.behavior_rating(2), "Satisfactory")
        self.assertEqual(services.behavior_rating(-4), "Needs Improvement")
        self.assertEqual(services.behavior_rating(25), "Excellent")


class EscalationTests(DisciplineTestBase):
    def setUp(self):
        super().setUp()
        services.ensure_default_rules(self.school)
        self.demerit = BehaviorCategory.objects.create(
            school=self.school, name="Serious", type="Demerit",
            default_points=-4,
        )

    def test_escalation_fires_at_threshold(self):
        # Two -4 demerits => -8 total, crossing -3 and -5 thresholds
        # (post_save signal fires escalations automatically).
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction 1",
        )
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction 2",
        )
        fired_actions = set(
            EscalationRun.objects.filter(student=self.student).values_list(
                "action", flat=True
            )
        )
        self.assertIn("Teacher-Parent Meeting", fired_actions)   # -3 threshold
        self.assertIn("Counseling Referral", fired_actions)      # -5 threshold
        self.assertTrue(
            InterventionPlan.objects.filter(
                student=self.student, type="Counseling", status="Active"
            ).exists()
        )

    def test_escalation_is_idempotent(self):
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction",
        )
        # Signal already fired; explicit re-runs must not duplicate anything.
        self.assertEqual(
            services.run_escalations(self.student, self.school, user=self.admin), []
        )
        self.assertEqual(
            services.run_escalations(self.student, self.school, user=self.admin), []
        )
        runs_for_threshold = EscalationRun.objects.filter(
            student=self.student, threshold_points=-3
        )
        self.assertEqual(runs_for_threshold.count(), 1)

    def test_signal_fires_escalation_and_does_not_duplicate(self):
        """Two records to -8: each threshold fires exactly once overall."""
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction 1",
        )
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction 2",
        )
        self.assertEqual(
            EscalationRun.objects.filter(
                student=self.student, threshold_points=-3
            ).count(),
            1,
        )
        self.assertEqual(
            EscalationRun.objects.filter(
                student=self.student, threshold_points=-5
            ).count(),
            1,
        )

    def test_suspension_creates_probation(self):
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction 1",
        )
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction 2",
        )
        services.create_record(
            school=self.school, student=self.student, category=self.demerit,
            recorded_by=self.admin, description="Infraction 3",
        )
        # total -12 crosses every default threshold incl. -10 suspension
        self.assertTrue(
            ProbationRecord.objects.filter(student=self.student, status="Active").exists()
        )

    def test_positive_points_never_escalate(self):
        merit = BehaviorCategory.objects.create(
            school=self.school, name="Great", type="Merit", default_points=10,
        )
        services.create_record(
            school=self.school, student=self.student, category=merit,
            recorded_by=self.admin, description="Excellent",
        )
        self.assertEqual(
            services.run_escalations(self.student, self.school, user=self.admin), []
        )


class NotificationIsolationTests(DisciplineTestBase):
    """SMS/email provider failures must never break the recording workflow."""

    def setUp(self):
        super().setUp()
        self.demerit = BehaviorCategory.objects.create(
            school=self.school, name="Bullying", type="Demerit",
            default_points=-8, is_serious=True,
        )
        self.student.parent_phone = "0711222333"
        self.student.father_email = "dad@example.com"
        self.student.save()

    def test_demerit_notification_failure_is_swallowed(self):
        with mock.patch(
            "modules.sms.services.enqueue_sms", side_effect=RuntimeError("provider down")
        ), mock.patch(
            "modules.email.services.enqueue_email", side_effect=RuntimeError("smtp down")
        ):
            rec, _ = services.create_record(
                school=self.school, student=self.student, category=self.demerit,
                recorded_by=self.admin, description="Serious incident",
            )
        self.assertEqual(rec.points, -8)
        self.assertTrue(BehaviorRecord.objects.filter(pk=rec.pk).exists())

    def test_escalation_parent_notify_failure_is_swallowed(self):
        services.ensure_default_rules(self.school)
        with mock.patch(
            "modules.sms.services.enqueue_sms", side_effect=RuntimeError("down")
        ):
            services.create_record(
                school=self.school, student=self.student, category=self.demerit,
                recorded_by=self.admin, description="Infraction",
            )
        # Escalation completed (signal ran) despite the notify failure.
        self.assertTrue(EscalationRun.objects.filter(student=self.student).exists())
        self.assertTrue(
            InterventionPlan.objects.filter(student=self.student).exists()
        )

    def test_demerit_notifies_parent_via_channels(self):
        """With an active SMS config, a demerit notifies via SMS + email."""
        from modules.sms.models import SmsSettings
        sms_settings = SmsSettings.get_solo()
        sms_settings.is_active = True
        sms_settings.set_partner_id("P1")
        sms_settings.set_api_key("K1")
        sms_settings.set_shortcode("S1")
        sms_settings.save()
        with mock.patch(
            "modules.sms.services.enqueue_sms", return_value=None
        ) as sms_mock, mock.patch(
            "modules.email.services.enqueue_email", return_value=(None, True)
        ) as email_mock:
            rec, _ = services.create_record(
                school=self.school, student=self.student, category=self.demerit,
                recorded_by=self.admin, description="Incident",
            )
        self.assertEqual(sms_mock.call_count, 1)
        self.assertGreaterEqual(email_mock.call_count, 1)


class TenantIsolationTests(DisciplineTestBase):
    def setUp(self):
        super().setUp()
        self.cat = BehaviorCategory.objects.create(
            school=self.school, name="Conduct", type="Demerit", default_points=-2,
        )
        self.rec = BehaviorRecord.objects.create(
            school=self.school, student=self.student, category=self.cat,
            points=-2, description="Mine", recorded_by=self.admin,
        )
        self.other_admin = User.objects.create_superuser(
            username="rival_admin", email="rival@rival.test", password="x"
        )
        self.other_admin.school = self.other_school
        self.other_admin.save()

    def test_other_school_admin_gets_404(self):
        self.client.force_login(self.other_admin)
        resp = self.client.get(
            reverse("module_discipline:record_detail", args=[self.rec.id])
        )
        self.assertEqual(resp.status_code, 404)

    def test_other_school_admin_cannot_approve(self):
        self.client.force_login(self.other_admin)
        resp = self.client.post(
            reverse("module_discipline:approve_record", args=[self.rec.id])
        )
        self.assertEqual(resp.status_code, 404)
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.status, "Pending")

    def test_log_scoped_to_school(self):
        BehaviorRecord.objects.create(
            school=self.other_school, student=self.other_student,
            category=BehaviorCategory.objects.create(
                school=self.other_school, name="Other", type="Merit", default_points=1
            ),
            points=1, description="Theirs",
        )
        resp = self.client.get(reverse("module_discipline:log"))
        self.assertContains(resp, "Mine")
        self.assertNotContains(resp, "Theirs")

    def test_dashboard_counts_scoped_to_school(self):
        resp = self.client.get(reverse("module_discipline:dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Discipline")


class PermissionTests(DisciplineTestBase):
    def test_login_required(self):
        self.client.logout()
        resp = self.client.get(reverse("module_discipline:dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)

    def test_staff_without_permission_redirected(self):
        from results.models import StaffPermission, StaffRecord
        staff_user = User.objects.create_user(
            username="disc_staff", email="staff@justice.test", password="x"
        )
        record = StaffRecord.objects.create(
            school=self.school, name="Clerk", email="staff@justice.test",
            phone="254700000001",
        )
        perm = StaffPermission.objects.get(staff=record)
        perm.can_access_discipline = False
        perm.save()
        self.client.force_login(staff_user)
        resp = self.client.get(reverse("module_discipline:dashboard"))
        self.assertEqual(resp.status_code, 302)

    def test_teacher_with_permission_can_access(self):
        self.client.force_login(self.teacher_user)
        resp = self.client.get(reverse("module_discipline:dashboard"))
        self.assertEqual(resp.status_code, 200)

    def test_teacher_without_permission_redirected(self):
        self.teacher_perm.can_access_discipline = False
        self.teacher_perm.save()
        self.client.force_login(self.teacher_user)
        resp = self.client.get(reverse("module_discipline:dashboard"))
        self.assertEqual(resp.status_code, 302)


class ReportTests(DisciplineTestBase):
    def setUp(self):
        super().setUp()
        self.merit = BehaviorCategory.objects.create(
            school=self.school, name="Excellence", type="Merit", default_points=5,
        )
        services.create_record(
            school=self.school, student=self.student, category=self.merit,
            recorded_by=self.admin, description="Great work",
        )

    def test_reports_page_lists_student(self):
        resp = self.client.get(reverse("module_discipline:reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.student.name)
        self.assertContains(resp, "+5")

    def test_report_card_html(self):
        resp = self.client.get(
            reverse("module_discipline:report_card", args=[self.student.id])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Behavior Report Card")
        self.assertContains(resp, self.student.name)

    def test_report_card_pdf(self):
        resp = self.client.post(
            reverse("module_discipline:report_card", args=[self.student.id]),
            {"format": "pdf", "comments": "Keep up the good work."},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_report_card_pdf_failure_returns_500(self):
        from results.models import School as S  # noqa: F401
        with mock.patch("modules.discipline.views.pisa.CreatePDF") as pisa_mock:
            status = mock.Mock()
            status.err = 1
            pisa_mock.return_value = status
            resp = self.client.post(
                reverse("module_discipline:report_card", args=[self.student.id]),
                {"format": "pdf", "comments": "x"},
            )
        self.assertEqual(resp.status_code, 500)

    def test_audit_trail_on_pdf_generation(self):
        self.client.post(
            reverse("module_discipline:report_card", args=[self.student.id]),
            {"format": "pdf", "comments": "x"},
        )
        self.assertTrue(
            AuditLog.objects.filter(
                school=self.school, action="Generated behavior report card"
            ).exists()
        )


class ParentPortalTests(DisciplineTestBase):
    def setUp(self):
        super().setUp()
        self.parent = User.objects.create_user(
            username="0711999888", email="parent@example.com", password="x",
            role="parent",
        )
        StudentParentLink.objects.create(parent=self.parent, student=self.student)
        self.demerit = BehaviorCategory.objects.create(
            school=self.school, name="Lateness", type="Demerit", default_points=-2,
        )
        self.approved = BehaviorRecord.objects.create(
            school=self.school, student=self.student, category=self.demerit,
            points=-2, description="Late three times", status="Approved",
            recorded_by=self.admin,
        )

    def test_parent_sees_own_child_only(self):
        self.client.force_login(self.parent)
        resp = self.client.get(reverse("module_discipline:parent_behavior"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.student.name)
        self.assertContains(resp, "Late three times")

    def test_parent_appeals_approved_demerit(self):
        self.client.force_login(self.parent)
        resp = self.client.post(
            reverse("module_discipline:appeal_record", args=[self.approved.id]),
            {"appeal_note": "The bus was late."},
        )
        self.assertEqual(resp.status_code, 302)
        self.approved.refresh_from_db()
        self.assertEqual(self.approved.status, "Under Appeal")
        self.assertEqual(self.approved.appeal_note, "The bus was late.")

    def test_parent_cannot_appeal_merit_or_twice(self):
        merit = BehaviorCategory.objects.create(
            school=self.school, name="Kindness", type="Merit", default_points=2,
        )
        m = BehaviorRecord.objects.create(
            school=self.school, student=self.student, category=merit,
            points=2, description="Helped", status="Approved",
        )
        self.client.force_login(self.parent)
        # Appealing a merit is silently ignored.
        self.client.post(
            reverse("module_discipline:appeal_record", args=[m.id]),
            {"appeal_note": "no"},
        )
        m.refresh_from_db()
        self.assertEqual(m.status, "Approved")
        self.assertEqual(m.appeal_note, "")

    def test_second_appeal_note_ignored(self):
        """Once Under Appeal, further appeal POSTs change nothing."""
        self.approved.status = "Under Appeal"
        self.approved.appeal_note = "First note"
        self.approved.save()
        self.client.force_login(self.parent)
        self.client.post(
            reverse("module_discipline:appeal_record", args=[self.approved.id]),
            {"appeal_note": "second attempt"},
        )
        self.approved.refresh_from_db()
        self.assertEqual(self.approved.status, "Under Appeal")
        self.assertEqual(self.approved.appeal_note, "First note")

    def test_anonymous_redirected_to_login(self):
        self.client.logout()
        resp = self.client.get(reverse("module_discipline:parent_behavior"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)
