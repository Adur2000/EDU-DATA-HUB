"""Release 2 tests — snapshots, presets, members, approvals, transparency.

Covers spec §7 (snapshots, sum invariant, query budget) and §8 (role presets
and grant rules, member management, group HR/finance, two-person approvals,
school transparency, quarterly access review, audit filters).
"""
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import connection, reset_queries
from django.test import TestCase
from django.utils import timezone

from results import approvals, snapshots, tenant
from results.models import (
    AccessReview,
    AccessReviewItem,
    ApprovalRequest,
    AuditLog,
    Invoice,
    Organisation,
    OrganisationMembership,
    OrganisationPolicy,
    PayrollRecord,
    School,
    SchoolAdmin,
    SchoolKpiSnapshot,
    Student,
    User,
)
from results.tests_tenant import make_org, make_school, make_user


def make_membership(org, user, role="member", scope="all"):
    return OrganisationMembership.objects.create(
        organisation=org, user=user, role=role, status="active",
        school_scope=scope)


def link_schools(org, *schools):
    for school in schools:
        school.organisation = org
        school.save(update_fields=["organisation"])


def make_invoice(school, billed, paid):
    student = Student.objects.filter(school=school).first()
    if student is None:
        student = Student.objects.create(
            school=school, student_id=f"INV-{school.pk}", name="Learner")
    invoice = Invoice.objects.create(
        school=school, student=student, term="Term 1",
        invoice_number=f"NO-{school.pk}-{Invoice.objects.count()}",
        tuition=Decimal(str(billed)), grand_total=Decimal(str(billed)),
        paid_amount=Decimal(str(paid)),
        balance=Decimal(str(billed)) - Decimal(str(paid)))
    return invoice


class SnapshotTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.a = make_school("Alpha")
        self.b = make_school("Beta")
        link_schools(self.org, self.a, self.b)
        Student.objects.create(school=self.a, student_id="A1", name="A one")
        Student.objects.create(school=self.a, student_id="A2", name="A two")
        Student.objects.create(school=self.b, student_id="B1", name="B one")
        make_invoice(self.a, 1000, 0)
        make_invoice(self.b, 500, 0)

    def test_snapshot_totals_equal_the_sum_of_schools(self):
        snapshots.write_snapshots(date.today(), [self.a, self.b])
        rows = snapshots.snapshot_rows([self.a, self.b])
        totals = snapshots.totals_for(rows)

        from django.db.models import Sum

        self.assertEqual(totals["students"], 3)
        self.assertEqual(totals["fees_billed"], Decimal("1500.00"))
        invoiced = Invoice.objects.aggregate(
            p=Sum("paid_amount"), o=Sum("balance"))
        self.assertEqual(
            totals["fees_collected"],
            (invoiced["p"] or Decimal("0")).quantize(Decimal("0.01")))
        self.assertEqual(
            totals["fees_outstanding"],
            (invoiced["o"] or Decimal("0")).quantize(Decimal("0.01")))
        # The invariant: total == sum of the row values.
        self.assertEqual(
            totals["fees_billed"],
            sum((Decimal(str(row["fees_billed"])) for row in rows),
                Decimal("0")))
        self.assertEqual(
            totals["students"],
            sum(row["students"] for row in rows))

    def test_snapshot_stores_provenance_and_date(self):
        snapshots.write_snapshots(date.today(), [self.a])
        snap = SchoolKpiSnapshot.objects.get(school=self.a, date=date.today())
        self.assertEqual(snap.source_version, snapshots.SOURCE_VERSION)
        self.assertEqual(snap.metrics["students"], 2)
        self.assertEqual(snap.metrics["snapshot_date"], date.today().isoformat())

    def test_stored_snapshot_is_not_recomputed_by_the_page(self):
        snapshots.write_snapshots(date.today(), [self.a])
        Student.objects.create(school=self.a, student_id="A3", name="Later")
        rows = snapshots.snapshot_rows([self.a])
        self.assertEqual(rows[0]["students"], 2)  # still the snapshot value

    def test_live_metrics_match_a_fresh_snapshot(self):
        live = snapshots.compute_school_metrics(self.a)
        snapshots.write_snapshots(date.today(), [self.a])
        stored = SchoolKpiSnapshot.objects.get(
            school=self.a, date=date.today()).metrics
        for key in snapshots.METRIC_KEYS:
            self.assertEqual(live[key], stored[key], key)

    def test_group_overview_is_query_bounded(self):
        snapshots.write_snapshots(date.today(), [self.a, self.b])
        director = make_user("director", role="staff")
        make_membership(self.org, director, "director")
        self.client.force_login(director)

        reset_queries()
        response = self.client.get("/group/")
        self.assertEqual(response.status_code, 200)
        # Schools, memberships, one snapshot query, session/auth: a small
        # constant, never one query per school.
        self.assertLessEqual(len(connection.queries), 40)

    def test_pages_paginate_school_rows(self):
        extra = [make_school(f"School {i:02d}") for i in range(25)]
        link_schools(self.org, *extra)
        director = make_user("director2", role="staff")
        make_membership(self.org, director, "director")
        self.client.force_login(director)
        response = self.client.get("/group/finance/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.num_pages, 2)


class PresetTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link_schools(self.org, self.school)

    def test_presets_match_the_capability_matrix(self):
        self.assertEqual(
            tenant.ROLE_CAPABILITIES["director"], frozenset(tenant.ALL_CAPABILITIES))
        self.assertIn(tenant.CAP_MANAGE_FINANCE,
                      tenant.ROLE_CAPABILITIES["finance"])
        self.assertNotIn(tenant.CAP_WRITE_SCHOOL,
                         tenant.ROLE_CAPABILITIES["finance"])
        self.assertIn(tenant.CAP_MANAGE_HR, tenant.ROLE_CAPABILITIES["hr"])
        self.assertNotIn(tenant.CAP_MANAGE_FINANCE,
                         tenant.ROLE_CAPABILITIES["hr"])
        self.assertNotIn(tenant.CAP_WRITE_SCHOOL,
                         tenant.ROLE_CAPABILITIES["registrar"])
        self.assertNotIn(tenant.CAP_MANAGE_MEMBERS,
                         tenant.ROLE_CAPABILITIES["school_admin"])

    def test_custom_bundle_is_validated_against_the_known_set(self):
        user = make_user("custom-user", role="staff")
        membership = make_membership(self.org, user, "custom")
        membership.custom_capabilities = [tenant.CAP_VIEW_HR, "root_everything"]
        membership.save(update_fields=["custom_capabilities"])
        caps = tenant.capabilities_for(membership)
        self.assertIn(tenant.CAP_VIEW_HR, caps)
        self.assertNotIn("root_everything", caps)

    def test_director_is_appointed_only_by_the_ceo(self):
        director = make_user("director", role="staff")
        membership = make_membership(self.org, director, "director")
        self.assertFalse(tenant.can_assign_role(membership, "director"))
        self.assertTrue(
            tenant.can_assign_role(membership, "director", is_ceo=True))
        self.assertNotIn("director", tenant.assignable_roles(membership))

    def test_nobody_can_grant_more_than_they_hold(self):
        hr = make_user("hr", role="staff")
        membership = make_membership(self.org, hr, "hr")
        # Only roles whose bundle is a subset of HR's own are grantable.
        self.assertIn("member", tenant.assignable_roles(membership))
        self.assertIn("registrar", tenant.assignable_roles(membership))
        self.assertNotIn("finance", tenant.assignable_roles(membership))
        self.assertNotIn("school_admin", tenant.assignable_roles(membership))
        self.assertNotIn("director", tenant.assignable_roles(membership))

    def test_cannot_change_your_own_membership(self):
        director = make_user("director", role="staff")
        membership = make_membership(self.org, director, "director")
        self.assertFalse(tenant.can_manage_membership(membership, membership))

    def test_director_cannot_edit_another_director(self):
        first = make_membership(self.org, make_user("dir1", role="staff"),
                                "director")
        second = make_membership(self.org, make_user("dir2", role="staff"),
                                 "director")
        self.assertFalse(tenant.can_manage_membership(first, second))

    def test_group_write_gate_blocks_unprivileged_module_writes(self):
        member = make_user("member", role="staff")
        make_membership(self.org, member, "member")
        self.client.force_login(member)
        self.client.post(f"/group/switch/{self.school.pk}/")
        # A write to an HR endpoint is refused by the middleware.
        response = self.client.post("/hr/payroll/generate/", {})
        self.assertEqual(response.status_code, 403)

    def test_hr_role_reaches_hr_but_not_finance_writes(self):
        hr = make_user("hr2", role="staff")
        make_membership(self.org, hr, "hr")
        self.client.force_login(hr)
        self.client.post(f"/group/switch/{self.school.pk}/")
        # HR path: allowed through the middleware (view may redirect for the
        # missing form, but it is not a 403).
        hr_response = self.client.post("/hr/payroll/generate/", {})
        self.assertNotEqual(hr_response.status_code, 403)
        # Finance path: still refused.
        finance_response = self.client.post("/accountant/", {})
        self.assertEqual(finance_response.status_code, 403)


class MemberManagementTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link_schools(self.org, self.school)
        self.director_user = make_user("director", role="staff")
        self.director = make_membership(
            self.org, self.director_user, "director")
        self.client.force_login(self.director_user)

    def test_director_adds_a_member_through_the_screen(self):
        target = make_user("finance-user", role="staff")
        response = self.client.post(
            f"/control-tower/organisations/{self.org.pk}/members/add/",
            {"username": target.username, "role": "finance",
             "school_scope": "all"})
        self.assertEqual(response.status_code, 302)
        membership = OrganisationMembership.objects.get(
            organisation=self.org, user=target)
        self.assertEqual(membership.role, "finance")

    def test_director_cannot_grant_the_director_role(self):
        target = make_user("wannabe", role="staff")
        membership = make_membership(self.org, target, "member")
        response = self.client.post(
            f"/control-tower/organisations/{self.org.pk}/members/"
            f"{membership.pk}/update/",
            {"action": "update", "role": "director"})
        self.assertEqual(response.status_code, 403)
        membership.refresh_from_db()
        self.assertEqual(membership.role, "member")

    def test_revoke_keeps_school_records_and_other_memberships(self):
        target = make_user("staffer", school=self.school, role="admin")
        SchoolAdmin.objects.create(user=target, school=self.school)
        membership = make_membership(self.org, target, "hr")
        self.client.post(
            f"/control-tower/organisations/{self.org.pk}/members/"
            f"{membership.pk}/update/", {"action": "revoke"})
        membership.refresh_from_db()
        self.assertEqual(membership.status, "revoked")
        self.assertTrue(
            SchoolAdmin.objects.filter(user=target, school=self.school).exists())

    def test_activity_page_lists_the_members_actions(self):
        target = make_user("tracked", role="staff")
        membership = make_membership(self.org, target, "finance")
        AuditLog.objects.create(
            user=target, school=self.school, organisation=self.org,
            action="Viewed ledger", module="finance")
        response = self.client.get(
            f"/control-tower/organisations/{self.org.pk}/members/"
            f"{membership.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Viewed ledger")


class ApprovalTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link_schools(self.org, self.school)
        self.hr_user = make_user("payroll-hr", role="staff")
        make_membership(self.org, self.hr_user, "hr")
        self.director_user = make_user("approver", role="staff")
        make_membership(self.org, self.director_user, "director")
        self.staff = make_user("payslip-owner", role="teacher")
        self.record = PayrollRecord.objects.create(
            user=self.staff, school=self.school, month=5, year=2026,
            basic_salary=Decimal("1000"), net_salary=Decimal("1000"))

    def _switch(self, user):
        self.client.force_login(user)
        self.client.post(f"/group/switch/{self.school.pk}/")

    def test_default_policy_protects_every_listed_action(self):
        policy = approvals.policy_for(self.org)
        self.assertEqual(
            policy.enabled_two_person_actions(),
            set(approvals.DEFAULT_TWO_PERSON_ACTIONS))

    def test_standalone_school_is_never_gated(self):
        standalone = make_school("Standalone")
        request = self.client.get("/login/").wsgi_request
        request.user = self.hr_user
        self.assertIsNone(approvals.gate(
            request, "payroll_mark_paid", school=standalone,
            obj=self.record))

    def test_mark_paid_needs_a_second_person_and_then_executes(self):
        self._switch(self.hr_user)
        response = self.client.post(
            f"/hr/payroll/{self.record.pk}/mark-paid/")
        self.assertEqual(response.status_code, 302)
        self.record.refresh_from_db()
        self.assertFalse(self.record.is_paid)
        approval = ApprovalRequest.objects.get(
            organisation=self.org, action="payroll_mark_paid")
        self.assertEqual(approval.status, "pending")

        # Requester cannot approve their own request.
        self.client.post(f"/group/approvals/{approval.pk}/decide/",
                         {"decision": "approve"})
        approval.refresh_from_db()
        self.assertEqual(approval.status, "pending")

        # A different person with approval capability can.
        self._switch(self.director_user)
        self.client.post(f"/group/approvals/{approval.pk}/decide/",
                         {"decision": "approve"})
        approval.refresh_from_db()
        self.assertEqual(approval.status, "approved")
        self.assertEqual(approval.decided_by, self.director_user)

        # The requester retries: the gate consumes the approval and the
        # action finally happens.
        self._switch(self.hr_user)
        self.client.post(f"/hr/payroll/{self.record.pk}/mark-paid/")
        self.record.refresh_from_db()
        self.assertTrue(self.record.is_paid)
        approval.refresh_from_db()
        self.assertEqual(approval.status, "executed")

    def test_rejected_request_never_executes(self):
        self._switch(self.hr_user)
        self.client.post(f"/hr/payroll/{self.record.pk}/mark-paid/")
        approval = ApprovalRequest.objects.get(organisation=self.org)
        self._switch(self.director_user)
        self.client.post(f"/group/approvals/{approval.pk}/decide/",
                         {"decision": "reject"})
        approval.refresh_from_db()
        self.assertEqual(approval.status, "rejected")
        self.record.refresh_from_db()
        self.assertFalse(self.record.is_paid)

    def test_kill_switch_stops_the_approvals_inbox(self):
        self.org.group_features_enabled = False
        self.org.save(update_fields=["group_features_enabled"])
        self._switch(self.director_user)
        self.assertEqual(
            self.client.get("/group/approvals/").status_code, 403)


class TransparencyTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link_schools(self.org, self.school)
        self.admin = make_user("school-admin", school=self.school, role="admin")
        SchoolAdmin.objects.create(user=self.admin, school=self.school)

    def test_school_admin_sees_group_access(self):
        member = make_user("group-member", role="staff")
        make_membership(self.org, member, "finance")
        AuditLog.objects.create(
            user=member, school=self.school, organisation=self.org,
            action="Opened consolidated ledger", actor_role="finance")
        self.client.force_login(self.admin)
        response = self.client.get("/school/group-access/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Opened consolidated ledger")

    def test_school_staff_without_admin_rights_cannot_read_it(self):
        other = make_school("Beta")
        outsider = make_user("other-staff", school=other, role="staff")
        self.client.force_login(outsider)
        self.assertEqual(
            self.client.get("/school/group-access/").status_code, 403)


class AccessReviewTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link_schools(self.org, self.school)
        self.director_user = make_user("director", role="staff")
        make_membership(self.org, self.director_user, "director")
        self.member_user = make_user("member", role="staff")
        make_membership(self.org, self.member_user, "hr")

    def test_review_creates_items_and_completes(self):
        self.client.force_login(self.director_user)
        response = self.client.get("/group/access-review/")
        self.assertEqual(response.status_code, 200)
        review = AccessReview.objects.get(organisation=self.org)
        item = AccessReviewItem.objects.get(
            review=review, membership__user=self.member_user)
        self.assertEqual(item.decision, "")

        for decision_item in review.items.all():
            self.client.post(
                f"/group/access-review/{review.pk}/{decision_item.pk}/decide/",
                {"decision": "keep"})
        review.refresh_from_db()
        self.assertEqual(review.status, "completed")
        item.refresh_from_db()
        self.assertEqual(item.decision, "keep")

    def test_revoke_removes_group_access_only(self):
        self.client.force_login(self.director_user)
        self.client.get("/group/access-review/")
        review = AccessReview.objects.get(organisation=self.org)
        item = AccessReviewItem.objects.get(
            review=review, membership__user=self.member_user)
        self.client.post(
            f"/group/access-review/{review.pk}/{item.pk}/decide/",
            {"decision": "revoke"})
        membership = OrganisationMembership.objects.get(user=self.member_user)
        self.assertEqual(membership.status, "revoked")
        self.assertTrue(User.objects.filter(pk=self.member_user.pk).exists())


class AuditIsolationTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.other_org = make_org(name="Other", reference="OTH-1")
        self.school = make_school("Alpha")
        link_schools(self.org, self.school)
        self.director_user = make_user("director", role="staff")
        make_membership(self.org, self.director_user, "director")
        AuditLog.objects.create(
            user=self.director_user, school=self.school, organisation=self.org,
            action="inside-org-event", module="group", actor_role="director")
        AuditLog.objects.create(
            user=self.director_user, school=self.school,
            organisation=self.other_org, action="outside-org-event")

    def test_director_sees_only_their_organisation(self):
        self.client.force_login(self.director_user)
        response = self.client.get("/group/audit/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "inside-org-event")
        self.assertNotContains(response, "outside-org-event")

    def test_outcome_filter(self):
        AuditLog.objects.create(
            user=self.director_user, school=self.school, organisation=self.org,
            action="denied-attempt", outcome="denied")
        self.client.force_login(self.director_user)
        response = self.client.get("/group/audit/?outcome=denied")
        self.assertContains(response, "denied-attempt")
        self.assertNotContains(response, "inside-org-event")

    def test_audit_rows_are_append_only(self):
        log = AuditLog.objects.filter(action="inside-org-event").first()
        with self.assertRaises(PermissionDenied):
            log.delete()
