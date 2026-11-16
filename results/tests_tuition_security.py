"""Tuition Management — security, entitlement, isolation & workflow tests.

Covers the acceptance criteria of the Professional Tuition Management spec:

* A — permissions (anonymous, no-permission teacher, tutor feature flags,
      unauthorized POST/export, parent/student role gates)
* B — tenant isolation across School A, School B and tuition-only Centre C
      (direct object URLs AND crafted form submissions)
* C — entitlements (module flag, suspended, expired, trial, re-enable,
      tuition-only without a platform subscription)
* D — existing workflows (sessions + conflicts, enrolment, attendance,
      assessment + score validation, payments + Decimal balances, SSO
      replay protection, reminders, sidebar navigation, Control Tower)
"""

import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import tuition_auth
from .management.commands.send_tuition_reminders import generate_reminders
from .models import (
    School,
    SchoolFeatureAccess,
    SchoolSubscription,
    Teacher,
    TeacherPermission,
    TuitionAttendanceRecord,
    TuitionEntitlement,
    TuitionLiveClass,
    TuitionRoomAssessment,
    TuitionRoomFeeStructure,
    TuitionRoomPayment,
    TuitionRoomQuestion,
    TuitionRoomSession,
    TuitionRoomStudent,
    TuitionRoomSubject,
    TuitionRoomTeacher,
    TuitionTeacherAccess,
    TuitionTutorPayment,
    Student,
    TuitionStudentResult,
    TuitionStudentUserLink,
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


class TuitionBase(TestCase):
    """Three tenants: School A (full-school), School B (full-school),
    Centre C (tuition-only, no platform subscription)."""

    def setUp(self):
        self.school_a = School.objects.create(name="Tuition School A", code="TSA")
        self.school_b = School.objects.create(name="Tuition School B", code="TSB")
        self.centre_c = School.objects.create(
            name="Standalone Centre C", code="TCC", tenant_mode="tuition_only")
        SchoolFeatureAccess.objects.create(school=self.school_a)
        SchoolFeatureAccess.objects.create(school=self.school_b)
        SchoolFeatureAccess.objects.create(school=self.centre_c)

        # ── School A people ────────────────────────────────────────────
        self.admin_a = User.objects.create_user(
            username="tut_admin_a", email="a@tsa.test", password="x", role="admin")
        self.admin_a.school = self.school_a
        self.admin_a.save()
        _fix_schooladmin(self.admin_a, self.school_a)

        self.teacher_a = User.objects.create_user(
            username="tut_teacher_a", email="tea@tsa.test", password="x",
            role="teacher")
        self.teacher_a.school = self.school_a
        self.teacher_a.save()
        teacher_rec = Teacher.objects.create(
            school=self.school_a, full_name="Plain Teacher",
            email="tea@tsa.test", user=self.teacher_a)

        # Tutor WITH can_manage_tuition, linked to a TuitionRoomTeacher whose
        # access row grants attendance only (finance off).
        self.tutor_user = User.objects.create_user(
            username="tut_tutor_a", email="tutor@tsa.test", password="x",
            role="teacher")
        self.tutor_user.school = self.school_a
        self.tutor_user.save()
        tutor_rec = Teacher.objects.create(
            school=self.school_a, full_name="Room Tutor",
            email="tutor@tsa.test", user=self.tutor_user)
        perm, _ = TeacherPermission.objects.get_or_create(teacher=tutor_rec)
        perm.can_manage_tuition = True
        perm.save(update_fields=["can_manage_tuition"])
        self.tutor = TuitionRoomTeacher.objects.create(
            school=self.school_a, name="Room Tutor", email="tutor@tsa.test",
            user=self.tutor_user)
        self.tutor_access = TuitionTeacherAccess.objects.create(
            teacher=self.tutor, can_attendance=True)

        # ── School B people ────────────────────────────────────────────
        self.admin_b = User.objects.create_user(
            username="tut_admin_b", email="b@tsb.test", password="x", role="admin")
        self.admin_b.school = self.school_b
        self.admin_b.save()
        _fix_schooladmin(self.admin_b, self.school_b)

        # ── Centre C admin ─────────────────────────────────────────────
        self.admin_c = User.objects.create_user(
            username="tut_admin_c", email="c@tcc.test", password="x", role="admin")
        self.admin_c.school = self.centre_c
        self.admin_c.save()
        _fix_schooladmin(self.admin_c, self.centre_c)

        # ── Portal users (School A) ────────────────────────────────────
        self.parent_a = User.objects.create_user(
            username="tut_parent_a", email="pa@tsa.test", password="x",
            role="parent")
        self.parent_a.school = self.school_a
        self.parent_a.save()
        self.student_user_a = User.objects.create_user(
            username="tut_stu_a", email="sa@tsa.test", password="x",
            role="student")
        self.student_user_a.school = self.school_a
        self.student_user_a.save()

        self.ceo = User.objects.create_superuser(
            username="tut_ceo", email="ceo@t.test", password="x")

        # ── School A tuition data ──────────────────────────────────────
        self.subject = TuitionRoomSubject.objects.create(
            school=self.school_a, name="Algebra")
        self.session = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="mid_morning",
            subject=self.subject, teacher=self.tutor, date=TODAY + timedelta(days=1))
        self.student = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Learner A", date_registered=TODAY)
        self.student.sessions.add(self.session)
        self.fee = TuitionRoomFeeStructure.objects.create(
            session=self.session, item_name="Term fee", amount=Decimal("5000"))
        self.assessment = TuitionRoomAssessment.objects.create(
            school=self.school_a, name="Algebra Quiz", subject=self.subject,
            date=TODAY + timedelta(days=2))
        self.assessment.assigned_students.add(self.student)
        self.live = TuitionLiveClass.objects.create(
            school=self.school_a, title="Live Algebra", date=TODAY,
            start_time="10:00", room_name="tuition-algebra-xyz")
        self.child = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Linked Child", date_registered=TODAY)
        TuitionStudentUserLink.objects.create(
            tuition_student=self.child, parent=self.parent_a)
        self.student_user_record = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Portal Pupil", date_registered=TODAY)
        TuitionStudentUserLink.objects.create(
            tuition_student=self.student_user_record,
            student_user=self.student_user_a)

        # ── School B tuition data (the isolation target) ───────────────
        self.subject_b = TuitionRoomSubject.objects.create(
            school=self.school_b, name="Physics")
        self.assessment_b = TuitionRoomAssessment.objects.create(
            school=self.school_b, name="Physics Quiz", date=TODAY)
        self.student_b = TuitionRoomStudent.objects.create(
            school=self.school_b, name="B Learner", date_registered=TODAY)


class PermissionTests(TuitionBase):
    def test_anonymous_redirected_to_login(self):
        for name in ("tuition_dashboard", "tuition_finance",
                     "tuition_students", "tuition_attendance"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 302, name)
            self.assertIn("login", resp["Location"], name)

    def test_teacher_without_permission_is_denied_everywhere(self):
        self.client.force_login(self.teacher_a)
        for name in ("tuition_dashboard", "tuition_finance",
                     "tuition_students", "tuition_admin_room",
                     "tuition_analytics", "tuition_import"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 302, name)
            self.assertFalse(
                resp["Location"].startswith("/tuition/"),
                f"{name} must not land inside the tuition room: "
                f"{resp['Location']}")

    def test_admin_with_entitlement_can_use_the_room(self):
        self.client.force_login(self.admin_a)
        for name in ("tuition_dashboard", "tuition_finance",
                     "tuition_students", "tuition_attendance"):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 200, name)

    def test_tutor_feature_flags_enforced_server_side(self):
        """Linked tutor: attendance ON, finance OFF — URL typing must fail."""
        self.client.force_login(self.tutor_user)
        self.assertEqual(
            self.client.get(reverse("tuition_attendance")).status_code, 200)
        denied = self.client.get(reverse("tuition_finance"))
        self.assertEqual(denied.status_code, 302)
        self.assertEqual(denied["Location"], reverse("tuition_dashboard"))
        # crafted payment POST must not write money
        self.client.post(reverse("tuition_finance"), {
            "action": "add_payment", "session_id": self.session.pk,
            "student_id": self.student.pk, "amount": "999"})
        self.assertFalse(
            TuitionRoomPayment.objects.filter(school=self.school_a).exists())
        # export is denied too
        self.assertEqual(
            self.client.get(reverse("tuition_finance_excel")).status_code, 302)
        # assessment stays denied (attendance does not imply assessment)
        self.assertEqual(
            self.client.get(reverse("tuition_assessment")).status_code, 302)

    def test_unauthorized_post_cannot_mark_attendance(self):
        # A portal student (or any non-management role) POSTing to the
        # attendance endpoint is bounced before any record is written.
        self.client.force_login(self.student_user_a)
        resp = self.client.post(reverse("tuition_mark_attendance"), json.dumps({
            "session_id": self.session.pk, "date": str(TODAY),
            "records": [{"student_id": self.student.pk, "status": "Present"}],
        }), content_type="application/json")
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(TuitionAttendanceRecord.objects.exists())

    def test_parent_cannot_reach_administration(self):
        self.client.force_login(self.parent_a)
        for name in ("tuition_finance", "tuition_students",
                     "tuition_parent_admin", "tuition_admin_room"):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 302, name)
        # the parent portal itself is fine
        self.assertEqual(
            self.client.get(reverse("tuition_parent_portal")).status_code, 200)

    def test_wrong_role_on_portals_404s(self):
        self.client.force_login(self.parent_a)
        self.assertEqual(
            self.client.get(reverse("tuition_student_portal")).status_code, 404)
        self.client.force_login(self.student_user_a)
        self.assertEqual(
            self.client.get(reverse("tuition_parent_portal")).status_code, 404)


class TenantIsolationTests(TuitionBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin_b)

    def test_direct_object_urls_404_across_tenants(self):
        for name, args in (
            ("tuition_assessment_detail", [self.assessment.pk]),
            ("tuition_live_detail", [self.live.pk]),
        ):
            resp = self.client.get(reverse(name, args=args))
            self.assertEqual(resp.status_code, 404, name)

    def test_crafted_attendance_post_cannot_cross_tenants(self):
        resp = self.client.post(reverse("tuition_mark_attendance"), json.dumps({
            "session_id": self.session.pk,  # School A session
            "date": str(TODAY),
            "records": [{"student_id": self.student.pk, "status": "Present"}],
        }), content_type="application/json")
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(TuitionAttendanceRecord.objects.exists())

    def test_crafted_fee_delete_cannot_cross_tenants(self):
        self.client.post(reverse("tuition_finance"), {
            "action": "del_fee", "fee_id": self.fee.pk})
        self.assertTrue(
            TuitionRoomFeeStructure.objects.filter(pk=self.fee.pk).exists())

    def test_list_pages_do_not_leak_other_tenants_records(self):
        page = self.client.get(reverse("tuition_students"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Learner A")
        self.assertContains(page, "B Learner")
        finance = self.client.get(reverse("tuition_finance"))
        self.assertNotContains(finance, "Learner A")

    def test_parent_can_only_switch_between_own_children(self):
        other_parent = User.objects.create_user(
            username="tut_parent_other", email="po@tsa.test", password="x",
            role="parent")
        other_parent.school = self.school_a
        other_parent.save()
        other_child = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Other Family Child",
            date_registered=TODAY)
        TuitionStudentUserLink.objects.create(
            tuition_student=other_child, parent=other_parent)

        self.client.force_login(self.parent_a)
        resp = self.client.get(
            reverse("tuition_parent_portal") + f"?child={other_child.pk}")
        self.assertEqual(resp.status_code, 200)
        # the foreign child id is ignored — own linked child renders instead
        self.assertContains(resp, "Linked Child")
        self.assertNotContains(resp, "Other Family Child")


class EntitlementTests(TuitionBase):
    def test_module_flag_off_denies_access(self):
        access = SchoolFeatureAccess.objects.get(school=self.school_a)
        access.tuition = False
        access.save(update_fields=["tuition"])
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("tuition_access_denied"))

    def test_suspended_entitlement_blocks_pages_and_posts(self):
        TuitionEntitlement.objects.create(
            school=self.school_a, status="suspended")
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("tuition_finance"))
        self.assertEqual(resp["Location"], reverse("tuition_access_denied"))
        self.client.post(reverse("tuition_finance"), {
            "action": "add_payment", "session_id": self.session.pk,
            "student_id": self.student.pk, "amount": "1000"})
        self.assertFalse(TuitionRoomPayment.objects.exists())

    def test_expired_entitlement_follows_expiry_policy(self):
        # no grace period: end_date yesterday → denied even though status=active
        TuitionEntitlement.objects.create(
            school=self.school_a, status="active",
            end_date=TODAY - timedelta(days=1))
        state = tuition_auth.entitlement_for(self.school_a)
        self.assertEqual(state["status"], "expired")
        self.assertFalse(state["allowed"])
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard"))["Location"],
            reverse("tuition_access_denied"))

    def test_trial_entitlement_allows_access(self):
        TuitionEntitlement.objects.create(
            school=self.school_a, status="trial",
            end_date=TODAY + timedelta(days=10))
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard")).status_code, 200)

    def test_tuition_only_customer_needs_no_platform_subscription(self):
        # 1. The tuition entitlement layer never requires a platform
        #    subscription for a tuition-only tenant — even a dead one.
        SchoolSubscription.objects.filter(school=self.centre_c).update(
            plan_type="expired", is_active=False)
        state = tuition_auth.entitlement_for(self.centre_c)
        self.assertTrue(state["allowed"])
        # 2. The customer operates the room (the auto-created platform
        #    subscription is a per-school signal default, never a purchase).
        SchoolSubscription.objects.filter(school=self.centre_c).update(
            plan_type="trial", is_active=True)
        self.client.force_login(self.admin_c)
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("tuition_subjects")).status_code, 200)

    def test_tuition_only_tenant_cannot_open_school_admin_dashboard(self):
        self.client.force_login(self.admin_c)
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp["Location"], reverse("tuition_dashboard"))

    def test_paid_platform_subscription_alone_does_not_grant_when_module_off(self):
        SchoolSubscription.objects.filter(school=self.school_b).update(
            plan_type="paid", is_active=True,
            end_date=TODAY + timedelta(days=365))
        access = SchoolFeatureAccess.objects.get(school=self.school_b)
        access.tuition = False
        access.save(update_fields=["tuition"])
        state = tuition_auth.entitlement_for(self.school_b)
        self.assertFalse(state["allowed"])
        self.client.force_login(self.admin_b)
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard"))["Location"],
            reverse("tuition_access_denied"))

    def test_reenabling_restores_access_without_duplicate_rows(self):
        TuitionEntitlement.objects.create(
            school=self.school_a, status="suspended")
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard"))["Location"],
            reverse("tuition_access_denied"))
        ent = TuitionEntitlement.objects.get(school=self.school_a)
        ent.status = "active"
        ent.save(update_fields=["status"])
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard")).status_code, 200)
        self.assertEqual(
            TuitionEntitlement.objects.filter(school=self.school_a).count(), 1)


class ControlTowerTests(TuitionBase):
    def test_school_admin_cannot_open_ct_tuition(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("ct_tuition"))
        self.assertEqual(resp.status_code, 302)
        self.assertNotEqual(resp["Location"], reverse("ct_tuition"))

    def test_ceo_sees_real_customers_and_metrics(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ct_tuition"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Tuition School A")
        self.assertContains(resp, "Standalone Centre C")
        # metrics come from the live DB (3 customers: A, B has data too, C)
        self.assertGreaterEqual(resp.context["metrics"]["total_customers"], 3)
        self.assertGreaterEqual(resp.context["metrics"]["tuition_only"], 1)

    def test_entitlement_actions_require_post_and_reason(self):
        self.client.force_login(self.ceo)
        # GET never changes state
        self.client.get(
            reverse("ct_tuition_entitlement", args=[self.school_a.pk]))
        self.assertFalse(TuitionEntitlement.objects.filter(
            school=self.school_a).exists())
        # suspend without a reason is refused
        self.client.post(
            reverse("ct_tuition_entitlement", args=[self.school_a.pk]),
            {"status": "suspended", "reason": ""})
        self.assertFalse(TuitionEntitlement.objects.filter(
            school=self.school_a).exists())
        # suspend with a reason succeeds and is audited with before/after
        self.client.post(
            reverse("ct_tuition_entitlement", args=[self.school_a.pk]),
            {"status": "suspended", "reason": "non-payment",
             "plan": "standard"})
        ent = TuitionEntitlement.objects.get(school=self.school_a)
        self.assertEqual(ent.status, "suspended")
        self.assertEqual(ent.updated_by, self.ceo)
        from .models import AuditLog
        row = AuditLog.objects.filter(
            model_name="TuitionEntitlement", school=self.school_a,
            action__contains="Suspended").order_by("-timestamp").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.user, self.ceo)
        self.assertEqual(row.before["status"], "disabled")
        self.assertEqual(row.after["status"], "suspended")

    def test_ct_activation_activates_and_suspension_blocks_the_school(self):
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("ct_tuition_entitlement", args=[self.school_a.pk]),
            {"status": "active", "plan": "premium", "reason": "paid invoice"})
        state = tuition_auth.entitlement_for(self.school_a)
        self.assertTrue(state["allowed"])
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard")).status_code, 200)
        # now suspend from CT → school loses access end-to-end
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("ct_tuition_entitlement", args=[self.school_a.pk]),
            {"status": "suspended", "reason": "payment failed"})
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.get(reverse("tuition_dashboard"))["Location"],
            reverse("tuition_access_denied"))

    def test_recent_activity_card_collapses_and_pages_15_at_a_time(self):
        """The overview's activity card is expandable and paginated (15/page)
        so it stops eating the whole page."""
        from .models import AuditLog
        for i in range(17):
            AuditLog.objects.create(
                user=self.ceo, school=self.school_a,
                action=f"tuition event {i}", action_type="update",
                module="tuition", model_name="School")
        self.client.force_login(self.ceo)

        first = self.client.get(reverse("ct_tuition"))
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.context["activity"].paginator.count, 17)
        self.assertEqual(len(first.context["activity"].object_list), 15)
        self.assertFalse(first.context["activity_open"])  # collapsed by default
        body = first.content.decode()
        self.assertIn('id="actBody"', body)
        self.assertIn('aria-expanded="false"', body)
        # The toggle script must come after the panel markup, otherwise it
        # runs before the elements exist and never binds the click handler.
        self.assertLess(body.index('id="actBody"'), body.index("actHead'"))

        page2 = self.client.get(reverse("ct_tuition") + "?act_page=2")
        self.assertEqual(page2.context["activity"].number, 2)
        self.assertEqual(len(page2.context["activity"].object_list), 2)
        # paging opens the card again and keeps the customer filters alive
        self.assertTrue(page2.context["activity_open"])
        self.assertNotIn("page=", page2.context["activity_qs"])

    def test_ct_feature_toggle_roundtrip(self):
        self.client.force_login(self.ceo)
        self.client.post(
            reverse("ct_tuition_feature", args=[self.school_b.pk]),
            {"tuition": "on"})  # already on — idempotent
        self.assertTrue(SchoolFeatureAccess.objects.get(
            school=self.school_b).tuition)


class WorkflowTests(TuitionBase):
    def test_session_creation_with_teacher_conflict_detection(self):
        self.client.force_login(self.admin_a)
        # a free day for the tutor → booking succeeds
        self.client.post(reverse("tuition_sessions"), {
            "session_type": "mid_morning", "subject": self.subject.pk,
            "teacher": self.tutor.pk, "date": str(TODAY + timedelta(days=2)),
        })
        before = TuitionRoomSession.objects.filter(school=self.school_a).count()
        self.assertEqual(before, 2)  # setUp session + the new one
        # conflict: same tutor + same slot + same day → refused
        self.client.post(reverse("tuition_sessions"), {
            "session_type": "mid_morning", "subject": self.subject.pk,
            "teacher": self.tutor.pk, "date": str(TODAY + timedelta(days=2)),
        })
        self.assertEqual(
            TuitionRoomSession.objects.filter(school=self.school_a).count(),
            before)

    def test_duplicate_student_and_double_booking_guards(self):
        self.client.force_login(self.admin_a)
        # a second session in the SAME fixed slot on the SAME day as the
        # setUp session → the student would be double-booked
        slot2 = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="mid_morning",
            date=self.session.date)
        # two sessions in the same slot → refused
        self.client.post(reverse("tuition_students"), {
            "name": "Clash Kid", "date_registered": str(TODAY),
            "sessions": [self.session.pk, slot2.pk],
        })
        self.assertFalse(TuitionRoomStudent.objects.filter(
            school=self.school_a, name="Clash Kid").exists())
        # same name twice → refused, then allowed with override
        self.client.post(reverse("tuition_students"), {
            "name": "Learner A", "date_registered": str(TODAY)})
        self.assertEqual(
            TuitionRoomStudent.objects.filter(
                school=self.school_a, name="Learner A").count(), 1)
        self.client.post(reverse("tuition_students"), {
            "name": "Learner A", "date_registered": str(TODAY),
            "allow_duplicate": "on"})
        self.assertEqual(
            TuitionRoomStudent.objects.filter(
                school=self.school_a, name="Learner A").count(), 2)

    def test_attendance_recording_is_idempotent_and_scoped(self):
        self.client.force_login(self.admin_a)
        payload = json.dumps({
            "session_id": self.session.pk, "date": str(TODAY),
            "records": [
                {"student_id": self.student.pk, "status": "Present"},
                # foreign id must be silently skipped
                {"student_id": self.student_b.pk, "status": "Absent"},
            ],
        })
        self.client.post(reverse("tuition_mark_attendance"), payload,
                         content_type="application/json")
        self.client.post(reverse("tuition_mark_attendance"), payload,
                         content_type="application/json")
        # update_or_create on (student, session, date) → exactly one row
        self.assertEqual(
            TuitionAttendanceRecord.objects.filter(
                student=self.student).count(), 1)
        # cross-tenant student id never produced a row
        self.assertFalse(TuitionAttendanceRecord.objects.filter(
            student=self.student_b).exists())

    def test_assessment_result_recording_validates_score(self):
        self.client.force_login(self.admin_a)
        TuitionRoomQuestion.objects.create(
            assessment=self.assessment, question_text="1+1?",
            question_type="mcq", marks=10)
        # over the total → refused
        self.client.post(
            reverse("tuition_assessment_detail", args=[self.assessment.pk]),
            {"action": "record_result", "student_id": self.student.pk,
             "score": "11"})
        self.assertFalse(TuitionStudentResult.objects.exists())
        # valid → upsert on (assessment, student)
        self.client.post(
            reverse("tuition_assessment_detail", args=[self.assessment.pk]),
            {"action": "record_result", "student_id": self.student.pk,
             "score": "7.5"})
        self.client.post(
            reverse("tuition_assessment_detail", args=[self.assessment.pk]),
            {"action": "record_result", "student_id": self.student.pk,
             "score": "8"})
        self.assertEqual(TuitionStudentResult.objects.count(), 1)
        self.assertEqual(
            TuitionStudentResult.objects.get().score, Decimal("8"))

    def test_payments_reject_invalid_amounts_and_balances_stay_decimal(self):
        self.client.force_login(self.admin_a)
        # negative / zero / garbage are refused
        for bad in ("-5", "0", "abc"):
            self.client.post(reverse("tuition_finance"), {
                "action": "add_payment", "session_id": self.session.pk,
                "student_id": self.student.pk, "amount": bad})
        self.assertFalse(TuitionRoomPayment.objects.exists())
        # a valid partial payment lands
        self.client.post(reverse("tuition_finance"), {
            "action": "add_payment", "session_id": self.session.pk,
            "student_id": self.student.pk, "amount": "2000"})
        pay = TuitionRoomPayment.objects.get()
        self.assertEqual(pay.amount, Decimal("2000"))
        # directory balance = 5000 charged − 2000 paid (exact Decimal)
        page = self.client.get(reverse("tuition_students"))
        row = next(r for r in page.context["rows"]
                   if r["student"].pk == self.student.pk)
        self.assertEqual(row["balance"], Decimal("3000"))

    def test_sso_token_replay_is_rejected(self):
        from .tuition_runtime import make_sso_token, read_sso_token
        token = make_sso_token(self.admin_a)
        self.assertEqual(read_sso_token(token), self.admin_a.pk)
        self.assertIsNone(read_sso_token("garbage-token"))

        entry = reverse("tuition_sso_entry")
        self.client.force_login(self.admin_a)
        first = self.client.get(f"{entry}?t={token}")
        self.assertEqual(first.status_code, 302)
        self.assertEqual(first["Location"], reverse("tuition_dashboard"))
        # replay of the same token is rejected
        replay = self.client.get(f"{entry}?t={token}")
        self.assertEqual(replay.status_code, 302)
        self.assertEqual(replay["Location"], reverse("login"))

    def test_reminders_stop_for_suspended_entitlement(self):
        from .management.commands.send_tuition_reminders import \
            session_start_dt

        # our session is tomorrow at a known slot — sit inside the 1h window
        now = session_start_dt(self.session) - timedelta(minutes=30)
        TuitionEntitlement.objects.create(
            school=self.school_a, status="suspended")
        summary = generate_reminders(now=now)
        self.assertEqual(summary["created"], 0)
        self.assertGreaterEqual(summary["blocked_entitlement"], 1)
        # re-enable → reminders flow again (same run, no duplicate rows).
        # The session's enrolled student needs a portal/parent recipient.
        TuitionEntitlement.objects.filter(
            school=self.school_a).update(status="active")
        TuitionStudentUserLink.objects.get_or_create(
            tuition_student=self.student, parent=self.parent_a)
        s2 = generate_reminders(now=now)
        s3 = generate_reminders(now=now)
        self.assertGreaterEqual(s2["created"], 1)
        self.assertEqual(s3["created"], 0)  # dedup still intact

    def test_sidebar_shows_tuition_button_only_when_entitled(self):
        self.client.force_login(self.admin_a)
        page = self.client.get(reverse("school_admin_dashboard"))
        self.assertContains(page, "Tuition Management")
        self.assertContains(page, reverse("tuition_dashboard"))
        # module off → locked entry pointing at the explanation page
        access = SchoolFeatureAccess.objects.get(school=self.school_a)
        access.tuition = False
        access.save(update_fields=["tuition"])
        page = self.client.get(reverse("school_admin_dashboard"))
        self.assertContains(page, reverse("tuition_access_denied"))
        self.assertNotContains(page, f'href="{reverse("tuition_dashboard")}"')

    def test_tuition_only_tenant_is_isolated_from_school_tenant_data(self):
        self.client.force_login(self.admin_c)
        page = self.client.get(reverse("tuition_students"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Learner A")
        self.assertNotContains(page, "B Learner")
        # and its own writes stay in its own school
        self.client.post(reverse("tuition_students"), {
            "name": "Centre C Kid", "date_registered": str(TODAY)})
        kid = TuitionRoomStudent.objects.get(name="Centre C Kid")
        self.assertEqual(kid.school, self.centre_c)


class ImportFromSchoolSecretTests(TuitionBase):
    '''"Import from School" must (a) actually list the school's people
    after a lookup and (b) require the system-generated secret key that is
    shown next to the school code in the School Admin sidebar.'''

    def setUp(self):
        super().setUp()
        self.core_teacher = Teacher.objects.create(
            school=self.school_a, full_name="Admission Teacher",
            email="adm-teacher@tsa.test")
        self.core_student = Student.objects.create(
            school=self.school_a, student_id="ADM-001",
            name="Admission Pupil", gender="Female",
            parent_name="Guardian A", parent_phone="0700000000")

    def _lookup(self, code, secret):
        self.client.force_login(self.admin_a)
        return self.client.post(reverse("tuition_import"), {
            "action": "lookup", "school_code": code, "secret_key": secret})

    def test_every_school_is_generated_a_secret_key(self):
        for school in (self.school_a, self.school_b, self.centre_c):
            self.assertTrue(school.import_secret, school.code)
        # a brand-new school mints one on save too
        fresh = School.objects.create(name="Fresh School")
        self.assertTrue(fresh.import_secret)
        # they never collide (unique column)
        keys = list(School.objects.values_list("import_secret", flat=True))
        self.assertEqual(len(keys), len(set(keys)))

    def test_lookup_with_code_and_key_returns_real_records(self):
        resp = self._lookup(self.school_a.code, self.school_a.import_secret)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Secret key verified")
        self.assertContains(resp, "Admission Teacher")
        self.assertContains(resp, "Admission Pupil")
        # admission details, not just a name
        self.assertContains(resp, "ADM-001")
        self.assertContains(resp, "Guardian A")
        self.assertNotContains(resp, "No teachers found")
        self.assertNotContains(resp, "No students found")

    def test_lookup_without_a_key_reveals_no_people(self):
        for secret in ("", "NOT-THE-KEY"):
            resp = self._lookup(self.school_a.code, secret)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "The secret key does not match")
            self.assertNotContains(resp, "Admission Teacher")
            self.assertNotContains(resp, "ADM-001")
            self.assertNotContains(resp, "Secret key verified")

    def test_lookup_of_another_tenants_code_is_refused(self):
        resp = self._lookup(self.school_b.code, self.school_b.import_secret)
        self.assertContains(resp, "belongs to a different school")
        self.assertNotContains(resp, "Secret key verified")

    def test_lookup_of_an_unknown_code_is_refused(self):
        resp = self._lookup("SCH9999", "WHATEVER")
        self.assertContains(resp, "No school found with that code")
        self.assertNotContains(resp, "Secret key verified")

    def test_import_copies_teachers_and_students(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("tuition_import"), {
            "action": "import",
            "school_code": self.school_a.code,
            "secret_key": self.school_a.import_secret,
            "teacher_ids": [str(self.core_teacher.pk)],
            "student_ids": [str(self.core_student.pk)],
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(TuitionRoomTeacher.objects.filter(
            school=self.school_a, name="Admission Teacher").exists())
        self.assertTrue(TuitionRoomStudent.objects.filter(
            school=self.school_a, name="Admission Pupil").exists())
        # re-running never duplicates
        self.client.post(reverse("tuition_import"), {
            "action": "import",
            "school_code": self.school_a.code,
            "secret_key": self.school_a.import_secret,
            "teacher_ids": [str(self.core_teacher.pk)],
            "student_ids": [str(self.core_student.pk)],
        })
        self.assertEqual(TuitionRoomTeacher.objects.filter(
            school=self.school_a, name="Admission Teacher").count(), 1)
        self.assertEqual(TuitionRoomStudent.objects.filter(
            school=self.school_a, name="Admission Pupil").count(), 1)

    def test_import_without_the_key_writes_nothing(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("tuition_import"), {
            "action": "import",
            "school_code": self.school_a.code,
            "secret_key": "WRONG",
            "teacher_ids": [str(self.core_teacher.pk)],
            "student_ids": [str(self.core_student.pk)],
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "The secret key does not match")
        self.assertFalse(TuitionRoomTeacher.objects.filter(
            school=self.school_a, name="Admission Teacher").exists())
        self.assertFalse(TuitionRoomStudent.objects.filter(
            school=self.school_a, name="Admission Pupil").exists())

    def test_empty_selection_post_does_not_crash(self):
        """The forms post empty companion fields — they must be ignored."""
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("tuition_import"), {
            "action": "import",
            "school_code": self.school_a.code,
            "secret_key": self.school_a.import_secret,
            "teacher_ids": [str(self.core_teacher.pk)],
            "student_ids": [""],
        })
        self.assertEqual(resp.status_code, 302)
        # the empty companion field is ignored — no bogus student row
        self.assertFalse(TuitionRoomStudent.objects.filter(
            name="Admission Pupil").exists())
        self.assertTrue(TuitionRoomTeacher.objects.filter(
            school=self.school_a, name="Admission Teacher").exists())


class TutorPaymentTests(TuitionBase):
    """Finance Room → Tutor Payment.

    The admin sets what a tutor is owed per session; the amount only becomes
    visible on that tutor's own dashboard once the same admin marks the
    session as taught. Server-side throughout: crafted pks, invalid money and
    cross-tenant posts must all be no-ops.
    """

    NOTE = "PW-NOTE-1"

    def _set(self, amount="1500", note=NOTE, session=None, teacher=None):
        self.client.force_login(self.admin_a)
        return self.client.post(reverse("tuition_finance"), {
            "action": "add_tutor_pay",
            "session_id": (session or self.session).pk,
            "teacher_id": (teacher or self.tutor).pk,
            "amount": amount,
            "note": note,
        })

    def test_admin_can_set_a_payment_per_session(self):
        resp = self._set()
        self.assertEqual(resp.status_code, 302)
        row = TuitionTutorPayment.objects.get(
            school=self.school_a, session=self.session, teacher=self.tutor)
        self.assertEqual(row.amount, Decimal("1500"))
        self.assertEqual(row.note, self.NOTE)
        self.assertFalse(row.is_taught)
        self.assertEqual(row.status, "pending")

    def test_invalid_money_is_rejected_server_side(self):
        for bad in ("abc", "-5", "0", "10.999"):
            self.assertEqual(self._set(amount=bad).status_code, 302)
        self.assertEqual(TuitionTutorPayment.objects.count(), 0)

    def test_setting_it_again_updates_instead_of_duplicating(self):
        self._set(amount="1000")
        self._set(amount="2500")
        self.assertEqual(
            TuitionTutorPayment.objects.filter(session=self.session).count(), 1)
        self.assertEqual(
            TuitionTutorPayment.objects.get(session=self.session).amount,
            Decimal("2500"))

    def test_finance_room_renders_the_new_tab(self):
        self.client.force_login(self.admin_a)
        html = self.client.get(reverse("tuition_finance")).content.decode()
        self.assertIn('href="#tab-tutorpay"', html)
        self.assertIn("Tutor Payment", html)
        self.assertIn("Set payment per session", html)

    def test_tutor_sees_nothing_before_it_is_marked_taught(self):
        self._set()
        self.client.force_login(self.tutor_user)
        html = self.client.get(reverse("tuition_dashboard")).content.decode()
        # the card exists, but no amount and no note yet
        self.assertIn("My Earnings", html)
        self.assertNotIn(self.NOTE, html)
        self.assertIn("No earnings yet", html)

    def test_amount_appears_live_once_marked_taught(self):
        self._set()
        row = TuitionTutorPayment.objects.get(session=self.session)

        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_finance"), {
            "action": "tutor_pay_taught", "pay_id": row.pk, "value": "1"})
        row.refresh_from_db()
        self.assertTrue(row.is_taught)
        self.assertIsNotNone(row.taught_at)

        self.client.force_login(self.tutor_user)
        html = self.client.get(reverse("tuition_dashboard")).content.decode()
        self.assertIn(self.NOTE, html)
        self.assertIn("1500", html)
        self.assertIn("Due", html)

    def test_another_tutors_payment_is_not_reachable(self):
        other = TuitionRoomTeacher.objects.create(
            school=self.school_a, name="Other Tutor", email="other2@tsa.test")
        other_session = TuitionRoomSession.objects.create(
            school=self.school_a, session_type="mid_morning",
            subject=self.subject, teacher=other, date=TODAY)
        TuitionTutorPayment.objects.create(
            school=self.school_a, teacher=other, session=other_session,
            amount=Decimal("9999"), note="SECRET-OTHER", is_taught=True)

        # ours, also taught — so both rows qualify for display and only the
        # scoping keeps them apart
        self._set(note="MINE-NOTE")
        mine = TuitionTutorPayment.objects.get(session=self.session)
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_finance"), {
            "action": "tutor_pay_taught", "pay_id": mine.pk, "value": "1"})

        self.client.force_login(self.tutor_user)
        html = self.client.get(reverse("tuition_dashboard")).content.decode()
        self.assertIn("MINE-NOTE", html)
        self.assertNotIn("SECRET-OTHER", html)

    def test_admin_can_mark_it_paid(self):
        self._set()
        row = TuitionTutorPayment.objects.get(session=self.session)
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_finance"), {
            "action": "tutor_pay_paid", "pay_id": row.pk, "value": "1"})
        row.refresh_from_db()
        self.assertTrue(row.is_paid)
        self.assertIsNotNone(row.paid_at)

    def test_tutor_still_cannot_open_the_finance_room(self):
        """Their own earnings are self-service; the tenant's books are not."""
        self._set()
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_finance"))
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(resp["Location"].startswith("/tuition/finance"))

    def test_cross_tenant_mark_taught_is_a_no_op(self):
        self._set()
        row = TuitionTutorPayment.objects.get(session=self.session)
        self.client.force_login(self.admin_b)
        self.client.post(reverse("tuition_finance"), {
            "action": "tutor_pay_taught", "pay_id": row.pk, "value": "1"})
        row.refresh_from_db()
        self.assertFalse(row.is_taught)
        self.assertIsNone(row.taught_at)


class RecordEditTests(TuitionBase):
    """Admins can edit a student's and a tutor's details — inside their tenant.

    The list pages open the edit dialog with ``?edit=<pk>``; the save routes
    are ordinary guarded views, so a foreign pk is a 404 and the create-flow
    guards (duplicate name, clashing session slot) apply here too.
    """

    def _student_url(self, student):
        return reverse("tuition_student_edit", args=[student.pk])

    def _teacher_url(self, teacher):
        return reverse("tuition_teacher_edit", args=[teacher.pk])

    # ── students ─────────────────────────────────────────────────────────
    def test_admin_can_edit_a_students_details(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(self._student_url(self.student), {
            "name": "Learner A Renamed", "gender": "Female",
            "grade_level": "Form 3", "date_registered": "2026-01-15",
            "teacher": self.tutor.pk, "sessions": [self.session.pk],
        })
        self.assertRedirects(resp, reverse("tuition_students"))

        student = TuitionRoomStudent.objects.get(pk=self.student.pk)
        self.assertEqual(student.name, "Learner A Renamed")
        self.assertEqual(student.gender, "Female")
        self.assertEqual(student.grade_level, "Form 3")
        self.assertEqual(str(student.date_registered), "2026-01-15")
        self.assertEqual(student.teacher_id, self.tutor.pk)
        self.assertEqual(list(student.sessions.values_list("pk", flat=True)),
                         [self.session.pk])

    def test_student_edit_dialog_opens_prefilled_from_the_list(self):
        self.client.force_login(self.admin_a)
        html = self.client.get(reverse("tuition_students"),
                               {"edit": self.student.pk}).content.decode()
        self.assertIn("Edit Learner A", html)
        self.assertIn('value="Learner A"', html)

        # a foreign tenant's student never opens a dialog here
        html = self.client.get(reverse("tuition_students"),
                               {"edit": self.student_b.pk}).content.decode()
        self.assertNotIn("editStudentModal", html)

    def test_editing_another_tenants_student_is_a_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(self._student_url(self.student_b), {
            "name": "Hijacked", "date_registered": "2026-01-15"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(
            TuitionRoomStudent.objects.get(pk=self.student_b.pk).name, "B Learner")

    def test_duplicate_name_on_edit_needs_an_explicit_override(self):
        TuitionRoomStudent.objects.create(
            school=self.school_a, name="Twin Learner", date_registered=TODAY)
        self.client.force_login(self.admin_a)

        blocked = self.client.post(self._student_url(self.student), {
            "name": "Twin Learner", "date_registered": "2026-01-15"})
        self.assertRedirects(blocked, reverse("tuition_students"))
        self.student.refresh_from_db()
        self.assertEqual(self.student.name, "Learner A")

        allowed = self.client.post(self._student_url(self.student), {
            "name": "Twin Learner", "date_registered": "2026-01-15",
            "allow_duplicate": "on"})
        self.assertRedirects(allowed, reverse("tuition_students"))
        self.student.refresh_from_db()
        self.assertEqual(self.student.name, "Twin Learner")

    def test_edit_refuses_two_sessions_in_the_same_slot(self):
        twin_slot = TuitionRoomSession.objects.create(
            school=self.school_a, session_type=self.session.session_type,
            subject=self.subject, teacher=self.tutor, date=self.session.date)
        self.student.sessions.add(self.session)

        self.client.force_login(self.admin_a)
        resp = self.client.post(self._student_url(self.student), {
            "name": "Learner A", "date_registered": "2026-01-15",
            "sessions": [self.session.pk, twin_slot.pk]})
        self.assertRedirects(resp, reverse("tuition_students"))
        self.assertEqual(list(self.student.sessions.values_list("pk", flat=True)),
                         [self.session.pk])

    def test_tutor_cannot_edit_students(self):
        self.client.force_login(self.tutor_user)
        resp = self.client.post(self._student_url(self.student), {
            "name": "Hijacked", "date_registered": "2026-01-15"})
        self.assertEqual(resp.status_code, 302)
        # turned away before the view runs — never left on the students page
        self.assertFalse(resp["Location"].startswith("/tuition/students"))
        self.assertEqual(
            TuitionRoomStudent.objects.get(pk=self.student.pk).name, "Learner A")

    # ── tutors ───────────────────────────────────────────────────────────
    def test_admin_can_edit_a_tutors_details(self):
        geometry = TuitionRoomSubject.objects.create(
            school=self.school_a, name="Geometry")
        self.client.force_login(self.admin_a)
        resp = self.client.post(self._teacher_url(self.tutor), {
            "name": "Tutor Renamed", "phone": "+254700000000",
            "email": "renamed@tsa.test", "days_available": "4",
            "subject_ids": [geometry.pk],
        })
        self.assertRedirects(resp, reverse("tuition_teachers"))

        tutor = TuitionRoomTeacher.objects.get(pk=self.tutor.pk)
        self.assertEqual(tutor.name, "Tutor Renamed")
        self.assertEqual(tutor.phone, "+254700000000")
        self.assertEqual(tutor.email, "renamed@tsa.test")
        self.assertEqual(tutor.days_available, 4)
        self.assertEqual(list(tutor.subjects.values_list("name", flat=True)),
                         ["Geometry"])

    def test_tutor_edit_dialog_opens_prefilled_from_the_list(self):
        self.client.force_login(self.admin_a)
        html = self.client.get(reverse("tuition_teachers"),
                               {"edit": self.tutor.pk}).content.decode()
        self.assertIn(f"Edit {self.tutor.name}", html)
        self.assertIn(f'action="{self._teacher_url(self.tutor)}"', html)

    def test_admin_can_link_a_teacher_login_and_the_tutor_portal_opens(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("tuition_teachers"), {
            "name": "Linked Tutor", "login_user": self.teacher_a.pk,
            "days_available": "5",
        })
        self.assertRedirects(resp, reverse("tuition_teachers"))

        tutor = TuitionRoomTeacher.objects.get(
            school=self.school_a, name="Linked Tutor")
        self.assertEqual(tutor.user_id, self.teacher_a.pk)
        access = tutor.access
        self.assertTrue(access.can_attendance)
        self.assertTrue(access.can_students)
        self.assertFalse(access.can_finance)
        self.assertFalse(access.can_admin)

        # The previous warning is gone: this teacher now reaches the Tutor
        # Portal dashboard instead of being bounced to teacher_dashboard.
        self.client.force_login(self.teacher_a)
        resp = self.client.get(reverse("tuition_dashboard"))
        self.assertEqual(resp.status_code, 200)

    def test_editing_another_tenants_tutor_is_a_404(self):
        foreign = TuitionRoomTeacher.objects.create(
            school=self.school_b, name="B Tutor")
        self.client.force_login(self.admin_a)
        resp = self.client.post(self._teacher_url(foreign), {
            "name": "Hijacked", "days_available": "1"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(
            TuitionRoomTeacher.objects.get(pk=foreign.pk).name, "B Tutor")

    def test_teacher_edit_requires_a_name(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(self._teacher_url(self.tutor), {
            "name": "   ", "days_available": "2"})
        self.assertRedirects(resp, reverse("tuition_teachers"))
        self.tutor.refresh_from_db()
        self.assertNotEqual(self.tutor.name, "")
