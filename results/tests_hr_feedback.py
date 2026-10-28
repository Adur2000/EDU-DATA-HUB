"""Suggestions & Feedback workflow + HR security regression tests.

Acceptance criteria from the HR upgrade spec:
  * one record + one reference per portal submission,
  * both portals write the same rows the HR inbox reads,
  * submitters see only their own rows and never HR internals,
  * assignment / reassignment validates the officer, records history and
    notifies without duplicating,
  * approved leave updates the balance and hands off to attendance while
    payroll figures are never rewritten,
  * the P0 payroll/HR permission holes stay closed.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import hr_feedback as fb
from . import hr_leave
from .models import (
    BiometricScan,
    Contract,
    FeedbackEvent,
    FeedbackNote,
    LeaveRequest,
    Notification,
    PayrollRecord,
    PayrollRun,
    School,
    SchoolSubscription,
    StaffDepartment,
    StaffRecord,
    Student,
    SuggestionFeedback,
    Teacher,
    TeacherAttendance,
    TeacherPermission,
)

User = get_user_model()

TODAY = timezone.localdate()


def _paid(school):
    SchoolSubscription.objects.update_or_create(
        school=school,
        defaults={"plan_type": "paid",
                  "end_date": date.today() + timedelta(days=30)},
    )


class FeedbackBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Feedback Academy", code="FA")
        _paid(self.school)

        self.admin = User.objects.create_user(
            username="fb_admin", email="a@fa.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()

        # Teacher WITH HR permission (an authorised officer)
        self.officer_user = User.objects.create_user(
            username="fb_officer", email="off@fa.test", password="x",
            role="teacher")
        self.officer_user.school = self.school
        self.officer_user.save()
        self.officer_teacher = Teacher.objects.create(
            school=self.school, full_name="HR Officer",
            email="off@fa.test", user=self.officer_user)
        perm, _created = TeacherPermission.objects.get_or_create(
            teacher=self.officer_teacher)
        perm.can_manage_hr = True
        perm.save(update_fields=["can_manage_hr"])

        # Plain teacher (NO HR permission) — used for the security tests
        self.teacher = User.objects.create_user(
            username="fb_teacher", email="tea@fa.test", password="x",
            role="teacher")
        self.teacher.school = self.school
        self.teacher.save()
        self.teacher_rec = Teacher.objects.create(
            school=self.school, full_name="Class Teacher",
            email="tea@fa.test", user=self.teacher)

        # Second plain teacher — the "other employee" in isolation tests
        self.other_teacher = User.objects.create_user(
            username="fb_other", email="oth@fa.test", password="x",
            role="teacher")
        self.other_teacher.school = self.school
        self.other_teacher.save()
        Teacher.objects.create(
            school=self.school, full_name="Other Teacher",
            email="oth@fa.test", user=self.other_teacher)

        # Staff registry row (payroll + contract target)
        self.staff = StaffRecord.objects.create(
            school=self.school, name="Salaried Staff", role="Accountant",
            email="ss@fa.test", phone="0700000001")
        self.staff_user = User.objects.create_user(
            username="fb_staff", email="ss@fa.test", password="x",
            role="staff")
        self.staff_user.school = self.school
        self.staff_user.save()
        self.staff.user = self.staff_user
        self.staff.save()
        Contract.objects.create(
            user=self.staff_user, school=self.school,
            contract_type="permanent", basic_salary=60000,
            start_date=date(2026, 1, 1))

        # Parent + linked child
        self.parent = User.objects.create_user(
            username="fb_parent", email="p@fa.test", password="x",
            role="parent")
        self.parent.school = self.school
        self.parent.save()
        self.child = Student.objects.create(
            school=self.school, student_id="FA-001", name="Learner One",
            parent_phone="0700000009")
        from modules.payments.models import StudentParentLink
        StudentParentLink.objects.create(student=self.child, parent=self.parent)

        # A second family (for the isolation tests)
        self.parent2 = User.objects.create_user(
            username="fb_parent2", email="p2@fa.test", password="x",
            role="parent")
        self.parent2.school = self.school
        self.parent2.save()
        self.child2 = Student.objects.create(
            school=self.school, student_id="FA-002", name="Learner Two",
            parent_phone="0700000008")
        StudentParentLink.objects.create(
            student=self.child2, parent=self.parent2)

    # helpers -------------------------------------------------------------
    def _teacher_submit(self, **extra):
        payload = {
            "title": "Shared planning hour",
            "description": "We should protect one hour a week for planning.",
            "category": "Workload and scheduling",
            "kind": "suggestion",
        }
        payload.update(extra)
        return self.client.post(reverse("teacher_hr_services"), payload)

    def _parent_submit(self, user=None, **extra):
        payload = {
            "title": "Clearer sports day comms",
            "description": "Please publish the sports day timetable earlier.",
            "category": "School–parent communication",
        }
        payload.update(extra)
        self.client.force_login(user or self.parent)
        return self.client.post(reverse("parent_feedback"), payload)


# ───────────────────────────────────────────────────────────────────────────
class TeacherPortalSubmissionTests(FeedbackBase):
    def test_submit_creates_exactly_one_record_with_reference(self):
        self.client.force_login(self.teacher)
        resp = self._teacher_submit()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SuggestionFeedback.objects.count(), 1)
        sub = SuggestionFeedback.objects.get()
        self.assertTrue(sub.reference.startswith("SUG-"))
        self.assertEqual(sub.source_portal, "teacher_portal")
        self.assertEqual(sub.submitted_by, self.teacher)
        self.assertEqual(sub.status, "new")
        # the confirmation message carries the reference
        rendered = self.client.get(reverse("teacher_hr_services"))
        self.assertContains(rendered, sub.reference)

    def test_same_record_appears_in_central_hr_inbox(self):
        self.client.force_login(self.teacher)
        self._teacher_submit()
        ref = SuggestionFeedback.objects.get().reference
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("hr_feedback_inbox"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, ref)

    def test_teacher_sees_own_status_and_history(self):
        self.client.force_login(self.teacher)
        self._teacher_submit()
        resp = self.client.get(reverse("teacher_hr_services"))
        self.assertContains(resp, "Shared planning hour")
        self.assertContains(resp, "New")

    def test_teacher_cannot_open_another_submitters_record(self):
        self.client.force_login(self.other_teacher)
        self._teacher_submit(title="Private to another teacher")
        sub = SuggestionFeedback.objects.get()
        # A teacher without can_manage_hr never reaches the HR inbox/detail.
        self.client.force_login(self.teacher)
        detail = self.client.get(reverse("hr_feedback_detail", args=[sub.pk]))
        self.assertEqual(detail.status_code, 302)
        inbox = self.client.get(reverse("hr_feedback_inbox"))
        self.assertEqual(inbox.status_code, 302)

    def test_invalid_attachment_is_rejected(self):
        self.client.force_login(self.teacher)
        bad = SimpleUploadedFile("payload.exe", b"MZ\x90\x00",
                                 content_type="application/octet-stream")
        resp = self._teacher_submit(attachment=bad)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SuggestionFeedback.objects.count(), 0)


# ───────────────────────────────────────────────────────────────────────────
class ParentPortalSubmissionTests(FeedbackBase):
    def test_parent_submission_reaches_the_hr_inbox(self):
        resp = self._parent_submit(child=str(self.child.pk))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SuggestionFeedback.objects.count(), 1)
        sub = SuggestionFeedback.objects.get()
        self.assertEqual(sub.source_portal, "parent_portal")
        self.assertEqual(sub.submitter_type, "parent")
        self.assertEqual(sub.related_child, self.child)
        self.assertEqual(sub.related_class, self.child.student_class)

        self.client.force_login(self.admin)
        inbox = self.client.get(reverse("hr_feedback_inbox"))
        self.assertContains(inbox, sub.reference)

    def test_parent_sees_only_their_own_submissions(self):
        self._parent_submit(user=self.parent,
                            title="Family One submission")
        self._parent_submit(user=self.parent2,
                            title="Family Two submission")

        self.client.force_login(self.parent)
        page = self.client.get(reverse("parent_feedback"))
        self.assertContains(page, "Family One submission")
        self.assertNotContains(page, "Family Two submission")

    def test_parent_cannot_reference_another_parents_child(self):
        resp = self._parent_submit(child=str(self.child2.pk),
                                   title="Cross family")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            SuggestionFeedback.objects.filter(
                related_child=self.child2).count(), 0)

    def test_parent_cannot_reach_hr_inbox_or_detail(self):
        self._parent_submit()
        sub = SuggestionFeedback.objects.get()
        self.client.force_login(self.parent)
        self.assertEqual(
            self.client.get(reverse("hr_dashboard")).status_code, 302)
        self.assertEqual(
            self.client.get(reverse("hr_feedback_inbox")).status_code, 302)
        detail = self.client.get(
            reverse("hr_feedback_detail", args=[sub.pk]))
        self.assertEqual(detail.status_code, 302)

    def test_internal_notes_never_reach_a_portal(self):
        self._parent_submit()
        sub = SuggestionFeedback.objects.get()
        fb.add_internal_note(sub, self.admin,
                             "CONFIDENTIAL-INVESTIGATION-NOTE")
        page = self.client.get(reverse("parent_feedback"))
        self.assertNotContains(page, "CONFIDENTIAL-INVESTIGATION-NOTE")

    def test_parent_cannot_read_a_payslip(self):
        record = PayrollRecord.objects.create(
            user=self.staff_user, school=self.school, month=10, year=2026,
            basic_salary=60000, net_salary=50000)
        self.client.force_login(self.parent)
        resp = self.client.get(reverse("payslip_view", args=[record.pk]))
        self.assertNotEqual(resp.status_code, 200)


# ───────────────────────────────────────────────────────────────────────────
class HRWorkflowTests(FeedbackBase):
    def _submission(self, user=None, title="Workflow item"):
        self.client.force_login(user or self.teacher)
        self._teacher_submit(title=title)
        self.client.force_login(self.admin)
        return SuggestionFeedback.objects.get()

    def test_assign_updates_records_event_and_notifies(self):
        sub = self._submission()
        resp = self.client.post(
            reverse("hr_feedback_update", args=[sub.pk]),
            {"action": "assign", "officer_id": self.officer_user.pk,
             "reason": ""})
        self.assertEqual(resp.status_code, 302)
        sub.refresh_from_db()
        self.assertEqual(sub.assigned_to, self.officer_user)
        self.assertEqual(sub.status, "in_review")
        self.assertTrue(
            sub.events.filter(action="assigned").exists())
        self.assertTrue(
            Notification.objects.filter(
                school=self.school,
                message__contains=f"{sub.reference} assigned").exists())
        # audit trail written too
        from .models import AuditLog
        self.assertTrue(
            AuditLog.objects.filter(
                school=self.school,
                action__contains=sub.reference).exists())

    def test_unauthorised_user_cannot_reassign(self):
        sub = self._submission()
        self.client.force_login(self.teacher)  # no can_manage_hr
        resp = self.client.post(
            reverse("hr_feedback_update", args=[sub.pk]),
            {"action": "assign", "officer_id": self.officer_user.pk,
             "reason": "because"})
        self.assertEqual(resp.status_code, 302)
        sub.refresh_from_db()
        self.assertIsNone(sub.assigned_to)
        self.assertEqual(sub.events.count(), 1)  # creation only

    def test_reassignment_requires_a_reason(self):
        sub = self._submission()
        self.client.post(
            reverse("hr_feedback_update", args=[sub.pk]),
            {"action": "assign", "officer_id": self.officer_user.pk,
             "reason": ""})
        sub.refresh_from_db()
        self.assertEqual(sub.assigned_to, self.officer_user)

        # now reassign with no reason → refused
        resp = self.client.post(
            reverse("hr_feedback_update", args=[sub.pk]),
            {"action": "assign", "officer_id": self.admin.pk, "reason": ""})
        sub.refresh_from_db()
        self.assertEqual(sub.assigned_to, self.officer_user,
                         "reassignment without a reason must be refused")
        self.assertEqual(resp.status_code, 302)

    def test_reassignment_keeps_full_history(self):
        sub = self._submission()
        self.client.post(
            reverse("hr_feedback_update", args=[sub.pk]),
            {"action": "assign", "officer_id": self.officer_user.pk,
             "reason": "first pass"})
        self.client.post(
            reverse("hr_feedback_update", args=[sub.pk]),
            {"action": "assign", "officer_id": self.admin.pk,
             "reason": "welfare case moved to HR lead"})
        sub.refresh_from_db()
        self.assertEqual(sub.assigned_to, self.admin)
        reassigned = sub.events.filter(action="reassigned").first()
        self.assertIsNotNone(reassigned)
        self.assertEqual(reassigned.from_value, "fb_officer")
        self.assertIn("welfare case moved", reassigned.reason)
        # original creation + assignment events survive
        self.assertTrue(sub.events.filter(action="created").exists())
        self.assertTrue(sub.events.filter(action="assigned").exists())

    def test_assignee_must_belong_to_the_school(self):
        outsider = User.objects.create_user(
            username="fb_outsider", email="out@other.test", password="x",
            role="admin")
        School.objects.create(name="Other School", code="OS")
        outsider.school = School.objects.get(code="OS")
        outsider.save()
        sub = self._submission()
        resp = self.client.post(
            reverse("hr_feedback_update", args=[sub.pk]),
            {"action": "assign", "officer_id": outsider.pk,
             "reason": "nope"})
        sub.refresh_from_db()
        self.assertIsNone(sub.assigned_to)
        self.assertEqual(resp.status_code, 302)

    def test_notifications_are_not_duplicated_on_retry(self):
        sub = self._submission()
        post = {"action": "respond", "text": "We have reviewed this.",
                "visibility": "full"}
        self.client.post(reverse("hr_feedback_update", args=[sub.pk]), post)
        self.client.post(reverse("hr_feedback_update", args=[sub.pk]), post)
        messages = list(
            Notification.objects.filter(
                school=self.school,
                message__contains=f"{sub.reference} has an HR response"
            ).values_list("message", flat=True))
        self.assertEqual(len(messages), 1, messages)

    def test_confidential_submissions_hidden_from_non_admin_officer(self):
        sub = self._submission(title="Confidential concern")
        sub.sensitivity = "confidential"
        sub.save(update_fields=["sensitivity"])

        self.client.force_login(self.officer_user)  # HR officer, not admin
        resp = self.client.get(reverse("hr_feedback_inbox"))
        # nothing confidential is in this officer's queryset
        self.assertEqual(resp.context["stats"]["total"], 0)
        detail = self.client.get(reverse("hr_feedback_detail", args=[sub.pk]))
        self.assertEqual(detail.status_code, 404)

        self.client.force_login(self.admin)
        resp = self.client.get(reverse("hr_feedback_inbox"))
        self.assertContains(resp, sub.reference)

    def test_category_filter_and_stats_come_from_records(self):
        self._submission(title="One")
        self.client.force_login(self.teacher)
        self._teacher_submit(title="Two")
        self.client.force_login(self.admin)
        resp = self.client.get(
            reverse("hr_feedback_inbox"),
            {"status": "new", "source": "teacher_portal"})
        self.assertContains(resp, "One")
        self.assertContains(resp, "Two")


# ───────────────────────────────────────────────────────────────────────────
class LeaveApprovalIntegrationTests(FeedbackBase):
    def setUp(self):
        super().setUp()
        self.leave = LeaveRequest.objects.create(
            user=self.teacher, school=self.school, leave_type="annual",
            start_date=TODAY, end_date=TODAY, days_count=1,
            reason="Family matter", status="pending")
        self.absent_row = TeacherAttendance.objects.create(
            teacher=self.teacher, date=TODAY, status="Absent")
        self.present_row = TeacherAttendance.objects.create(
            teacher=self.teacher, date=TODAY, status="Present")

    def test_submission_alone_changes_nothing(self):
        # Nothing happens until the request is approved.
        self.absent_row.refresh_from_db()
        self.assertEqual(self.absent_row.status, "Absent")
        self.assertEqual(self.leave.status, "pending")

    def test_approval_updates_attendance_and_balance_only(self):
        PayrollRecord.objects.create(
            user=self.teacher, school=self.school, month=TODAY.month,
            year=TODAY.year, basic_salary=50000, net_salary=45000,
            gross_salary=50000)

        self.client.force_login(self.admin)
        resp = self.client.post(reverse("approve_leave", args=[self.leave.pk]))
        self.assertEqual(resp.status_code, 302)

        self.leave.refresh_from_db()
        self.assertEqual(self.leave.status, "approved")
        self.assertEqual(self.leave.approved_by, self.admin)

        # attendance hand-off: Absent → OffDuty, Present untouched
        self.absent_row.refresh_from_db()
        self.assertEqual(self.absent_row.status, "OffDuty")
        self.present_row.refresh_from_db()
        self.assertEqual(self.present_row.status, "Present")

        # balance derived from the approved record
        rows = {r["leave_type"]: r for r in hr_leave.balances(self.teacher)}
        self.assertEqual(rows["annual"]["taken"], 1)
        self.assertEqual(rows["annual"]["remaining"],
                         rows["annual"]["entitled"] - 1)

        # payroll untouched by an approval
        record = PayrollRecord.objects.get(user=self.teacher)
        self.assertEqual(record.net_salary, Decimal("45000"))

    def test_unpaid_leave_deduction_is_advisory(self):
        LeaveRequest.objects.create(
            user=self.staff_user, school=self.school, leave_type="unpaid",
            start_date=TODAY - timedelta(days=2), end_date=TODAY,
            days_count=3, reason="Personal", status="approved")
        deduction = hr_leave.unpaid_leave_deduction(
            self.staff_user, TODAY - timedelta(days=2), TODAY)
        self.assertEqual(deduction, Decimal("6000.00"))  # 60000/30 × 3 days

        rows = hr_leave.payroll_leave_summary(
            self.school, TODAY, TODAY)
        self.assertTrue(any(r["user"] == self.staff_user for r in rows))

    def test_affected_lessons_are_reported_not_changed(self):
        from .models import SchoolClass, Stream, Subject, TimeSlot
        klass = SchoolClass.objects.create(school=self.school, name="Grade 1")
        stream = Stream.objects.create(school=self.school, name="A")
        subject = Subject.objects.create(school=self.school, name="Math")
        slot = TimeSlot.objects.create(
            school=self.school, day=TODAY.strftime("%A"),
            start_time="08:00", end_time="09:00")
        from .models import Timetable
        Timetable.objects.create(
            school=self.school, class_obj=klass, stream=stream,
            subject=subject, teacher=self.teacher_rec, timeslot=slot)

        lessons = hr_leave.affected_lessons(
            self.teacher, TODAY, TODAY)
        # NB: only weekdays produce lessons; a weekend date yields none.
        if TODAY.strftime("%A") in ("Monday", "Tuesday", "Wednesday",
                                    "Thursday", "Friday"):
            self.assertEqual(len(lessons), 1)
        else:
            self.assertEqual(len(lessons), 0)


# ───────────────────────────────────────────────────────────────────────────
class PayrollSecurityRegressionTests(FeedbackBase):
    """The P0 holes found in the HR audit must stay closed."""

    def test_teacher_cannot_write_payroll(self):
        self.client.force_login(self.teacher)
        resp = self.client.post(reverse("generate_payroll"), {
            "staff_id": self.staff.pk, "month": "3", "year": "2026",
            "basic_salary": "123456",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(PayrollRecord.objects.filter(month=3).exists())

    def test_teacher_cannot_create_a_contract(self):
        self.client.force_login(self.teacher)
        before = Contract.objects.count()
        self.client.post(reverse("add_contract"), {
            "staff_id": self.staff.pk, "contract_type": "permanent",
            "start_date": "2026-01-01", "basic_salary": "99999",
        })
        self.assertEqual(Contract.objects.count(), before)

    def test_teacher_cannot_mark_payroll_paid(self):
        record = PayrollRecord.objects.create(
            user=self.staff_user, school=self.school, month=4, year=2026,
            basic_salary=60000, net_salary=50000)
        self.client.force_login(self.teacher)
        self.client.post(reverse("mark_payroll_paid", args=[record.pk]))
        record.refresh_from_db()
        self.assertFalse(record.is_paid)

    def test_employee_can_read_only_their_own_payslip(self):
        record = PayrollRecord.objects.create(
            user=self.staff_user, school=self.school, month=5, year=2026,
            basic_salary=60000, net_salary=50000)
        # the owner
        self.client.force_login(self.staff_user)
        self.assertEqual(
            self.client.get(reverse("payslip_view", args=[record.pk]))
            .status_code, 200)
        # anyone else without HR permission
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse("payslip_view", args=[record.pk]))
        self.assertNotEqual(resp.status_code, 200)
        # the HR officer
        self.client.force_login(self.officer_user)
        self.assertEqual(
            self.client.get(reverse("payslip_view", args=[record.pk]))
            .status_code, 200)

    def test_closed_run_cannot_be_edited_via_generate_payroll(self):
        run = PayrollRun.objects.create(
            school=self.school, name="2026 Closed",
            start_date=date(2026, 6, 1), end_date=date(2026, 6, 30),
            is_closed=True)
        record = PayrollRecord.objects.create(
            user=self.staff_user, school=self.school, month=6, year=2026,
            basic_salary=60000, net_salary=50000, payroll_run=run)
        self.client.force_login(self.admin)
        self.client.post(reverse("generate_payroll"), {
            "staff_id": self.staff.pk, "month": "6", "year": "2026",
            "basic_salary": "777777",
        })
        record.refresh_from_db()
        self.assertEqual(record.basic_salary, Decimal("60000"))

    def test_closed_run_cannot_be_paid_through_the_alternate_endpoint(self):
        run = PayrollRun.objects.create(
            school=self.school, name="2026 Closed 2",
            start_date=date(2026, 7, 1), end_date=date(2026, 7, 31),
            is_closed=True)
        record = PayrollRecord.objects.create(
            user=self.staff_user, school=self.school, month=7, year=2026,
            basic_salary=60000, payroll_run=run)
        self.client.force_login(self.admin)
        self.client.post(reverse("mark_payroll_paid", args=[record.pk]))
        record.refresh_from_db()
        self.assertFalse(record.is_paid)

    def test_biometric_import_cannot_cross_schools(self):
        other_school = School.objects.create(name="Rival School", code="RS")
        foreign = User.objects.create_user(
            username="fb_foreign", email="foreign@rs.test", password="x",
            role="teacher")
        foreign.school = other_school
        foreign.save()

        csv = SimpleUploadedFile(
            "scans.csv",
            b"staff_email,direction,scanned_at,device_id\n"
            b"foreign@rs.test,in,2026-09-18T07:55:00,D1\n",
            content_type="text/csv")
        self.client.force_login(self.admin)
        self.client.post(reverse("biometric_import"), {"csv_file": csv})
        self.assertEqual(BiometricScan.objects.count(), 0)

    def test_department_head_must_belong_to_the_school(self):
        other_school = School.objects.create(name="Rival School 2", code="R2")
        foreign = User.objects.create_user(
            username="fb_foreign2", email="foreign2@rs.test", password="x",
            role="teacher")
        foreign.school = other_school
        foreign.save()

        self.client.force_login(self.admin)
        self.client.post(reverse("department_add"),
                         {"name": "Science", "head_id": foreign.pk})
        self.assertEqual(StaffDepartment.objects.count(), 0)

    def test_teacher_without_hr_permission_is_locked_out(self):
        self.client.force_login(self.teacher)
        for name in ("hr_dashboard", "payroll_runs", "hr_feedback_inbox",
                     "hr_feedback_settings"):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 302, name)


# ───────────────────────────────────────────────────────────────────────────
class FeedbackSettingsTests(FeedbackBase):
    def test_admin_can_configure_categories_and_routing(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("hr_feedback_settings"), {
            "teacher_categories": "Staff welfare\nTeaching resources",
            "parent_categories": "Transport\nStudent welfare",
            "response_days": "3",
            "escalation_days": "10",
            "parent_see_response": "on",
            "parent_see_progress": "on",
            f"route_Teaching resources": str(self.officer_user.pk),
        })
        self.assertEqual(resp.status_code, 302)
        cfg = fb.settings_for(self.school)
        self.assertEqual(cfg.response_days, 3)
        self.assertEqual(cfg.teacher_category_list,
                         ["Staff welfare", "Teaching resources"])
        self.assertEqual(
            cfg.officer_for("Teaching resources"), self.officer_user.pk)

    def test_off_cannot_configure_workflow(self):
        self.client.force_login(self.officer_user)
        resp = self.client.post(reverse("hr_feedback_settings"), {
            "teacher_categories": "Anything", "parent_categories": "Anything",
            "response_days": "1", "escalation_days": "2",
        })
        self.assertEqual(resp.status_code, 302)
        cfg = fb.settings_for(self.school)
        self.assertNotEqual(cfg.teacher_category_list, ["Anything"])

    def test_category_outside_the_configured_list_is_rejected(self):
        cfg = fb.settings_for(self.school)
        cfg.teacher_categories = ["Staff welfare"]
        cfg.save()
        self.client.force_login(self.teacher)
        self._teacher_submit(category="Not offered")
        self.assertEqual(SuggestionFeedback.objects.count(), 0)

    def test_auto_routing_assigns_on_create(self):
        cfg = fb.settings_for(self.school)
        cfg.routing_rules = {"Workload and scheduling": self.officer_user.pk}
        cfg.save()
        self.client.force_login(self.teacher)
        self._teacher_submit()
        sub = SuggestionFeedback.objects.get()
        self.assertEqual(sub.assigned_to, self.officer_user)