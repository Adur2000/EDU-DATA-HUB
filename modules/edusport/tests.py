"""EduSport tenancy tests — activation, isolation, entitlements, audit."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from modules.sports.models import SportTeam
from results.models import School, SchoolFeatureAccess, SchoolSubscription

from .entitlements import entitlements_for
from .models import (
    OrganisationPlan,
    SportsOrganisation,
    SportsOrganisationAuditLog,
    SportsOrganisationInvitation,
    SportsOrganisationMembership,
    SportsOrganisationSchoolLink,
)
from .services import (
    create_invitation,
    ensure_membership,
    issue_entry_code,
)

User = get_user_model()


class EduSportTestCase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Riverside Academy")
        self.school.refresh_from_db()
        self.link = SportsOrganisationSchoolLink.objects.select_related("organisation").get(
            school=self.school,
        )
        self.org = self.link.organisation
        # results.signals already created a 30-day trial on School.save().
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": timezone.localdate() + timedelta(days=30)},
        )
        self.admin = User.objects.create_user(
            username="riverside_admin", email="admin@riverside.test", password="pw",
            role="admin", school=self.school,
        )
        self.staff = User.objects.create_superuser(
            username="platform_ceo", email="ceo@edusport.test", password="pw",
        )

    # -- helpers -----------------------------------------------------------
    def _activate(self):
        code = issue_entry_code(self.link, actor=self.staff)
        return self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code,
            "entry_code": code,
        })

    def _second_school(self, name="Lakeside School"):
        school = School.objects.create(name=name)
        school.refresh_from_db()
        link = SportsOrganisationSchoolLink.objects.select_related("organisation").get(school=school)
        SchoolSubscription.objects.update_or_create(
            school=school,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": timezone.localdate() + timedelta(days=30)},
        )
        admin = User.objects.create_user(
            username=f"admin_{school.pk}", email=f"admin{school.pk}@lakeside.test",
            password="pw", role="admin", school=school,
        )
        return school, link, admin


class SchoolProvisioningTests(EduSportTestCase):
    def test_new_school_gets_tenant_code_and_trial(self):
        self.assertTrue(self.school.code.startswith("SCH"))
        self.assertEqual(self.link.organisation.org_type, "school")
        self.assertTrue(self.org.branding.display_name)
        self.assertIsNotNone(self.org.settings)
        subscription = self.org.subscription
        self.assertEqual(subscription.status, "trialing")
        self.assertEqual(subscription.plan.slug, "starter")
        self.assertTrue(subscription.is_valid)

    def test_existing_sports_rows_are_attached(self):
        team = SportTeam.objects.create(school=self.school, name="U16 A", sport="football")
        self.assertEqual(team.organisation_id, self.org.pk)

    def test_second_tenant_is_independent(self):
        school2, link2, _ = self._second_school()
        self.assertNotEqual(link2.organisation_id, self.org.pk)
        self.assertEqual(SportsOrganisation.objects.filter(org_type="school").count(), 2)


class ActivationTests(EduSportTestCase):
    def test_activation_links_school_and_creates_admin_membership(self):
        self.client.force_login(self.admin)
        response = self._activate()
        self.assertRedirects(response, reverse("edusport:workspace"))

        self.link.refresh_from_db()
        self.assertTrue(self.link.is_activated)
        self.assertEqual(self.link.entry_code_hash, "")
        self.assertEqual(self.link.failed_attempts, 0)
        membership = SportsOrganisationMembership.objects.get(
            organisation=self.org, user=self.admin,
        )
        self.assertEqual(membership.role, "org_admin")
        self.assertTrue(
            SportsOrganisationAuditLog.objects.filter(
                organisation=self.org, action="school.activated",
            ).exists()
        )

    def test_wrong_entry_code_is_rejected_and_counted(self):
        self.client.force_login(self.admin)
        issue_entry_code(self.link)
        response = self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": "ESP-WRNG-WRNG-WRNG",
        })
        self.assertRedirects(response, reverse("edusport:home"))
        self.link.refresh_from_db()
        self.assertFalse(self.link.is_activated)
        self.assertEqual(self.link.failed_attempts, 1)
        self.assertFalse(
            SportsOrganisationMembership.objects.filter(organisation=self.org).exists()
        )
        self.assertTrue(
            SportsOrganisationAuditLog.objects.filter(
                organisation=self.org, action="school.activation_failed",
            ).exists()
        )

    def test_lockout_blocks_even_the_correct_code(self):
        self.client.force_login(self.admin)
        good = issue_entry_code(self.link)
        self.link.failed_attempts = SportsOrganisationSchoolLink.MAX_FAILED_ATTEMPTS
        self.link.last_failed_at = timezone.now()
        self.link.save(update_fields=["failed_attempts", "last_failed_at"])

        response = self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": good,
        })
        self.assertRedirects(response, reverse("edusport:home"))
        self.link.refresh_from_db()
        self.assertFalse(self.link.is_activated)

    def test_code_is_single_use(self):
        self.client.force_login(self.admin)
        code = issue_entry_code(self.link)
        self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": code,
        })
        self.link.refresh_from_db()
        self.assertFalse(self.link.has_entry_code)

        # A second school cannot replay the consumed code.
        school2, link2, admin2 = self._second_school()
        self.client.force_login(admin2)
        self.client.post(reverse("edusport:activate"), {
            "school_code": school2.code, "entry_code": code,
        })
        link2.refresh_from_db()
        self.assertFalse(link2.is_activated)

    def test_admin_of_one_school_cannot_activate_another(self):
        school2, link2, _ = self._second_school()
        code2 = issue_entry_code(link2, actor=self.staff)
        self.client.force_login(self.admin)

        response = self.client.post(reverse("edusport:activate"), {
            "school_code": school2.code, "entry_code": code2,
        })
        self.assertRedirects(response, reverse("edusport:home"))
        link2.refresh_from_db()
        self.assertFalse(link2.is_activated)
        self.assertFalse(
            SportsOrganisationMembership.objects.filter(
                organisation=link2.organisation, user=self.admin,
            ).exists()
        )

    def test_unknown_school_code_returns_the_same_message_as_wrong_ownership(self):
        self.client.force_login(self.admin)
        issue_entry_code(self.link)
        response = self.client.post(reverse("edusport:activate"), {
            "school_code": "SCH-NOPE", "entry_code": "ESP-AAAA-AAAA-AAAA",
        }, follow=True)
        self.assertContains(response, "do not match")
        self.assertFalse(
            SportsOrganisationMembership.objects.filter(
                organisation=self.org, user=self.admin,
            ).exists()
        )

    def test_activation_is_idempotent(self):
        self.client.force_login(self.admin)
        self._activate()
        # A repeated activation attempt is harmless and creates nothing new.
        response = self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": "ESP-REPE-ATED-CODE",
        })
        self.assertRedirects(
            response, reverse("edusport:workspace"),
            target_status_code=200,
        )
        self.assertEqual(
            SportsOrganisationSchoolLink.objects.filter(school=self.school).count(), 1,
        )
        self.assertEqual(
            SportsOrganisationMembership.objects.filter(
                organisation=self.org, user=self.admin,
            ).count(), 1,
        )

    def test_revoked_link_cannot_be_activated(self):
        code = issue_entry_code(self.link, actor=self.staff)
        self.link.revoked_at = timezone.now()
        self.link.save(update_fields=["revoked_at"])
        self.client.force_login(self.admin)
        self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": code,
        })
        self.link.refresh_from_db()
        self.assertFalse(self.link.is_activated)
        self.assertFalse(
            SportsOrganisationMembership.objects.filter(
                organisation=self.org, user=self.admin,
            ).exists()
        )

    def test_non_admin_school_user_cannot_activate(self):
        teacher = User.objects.create_user(
            username="riverside_teacher", email="teacher@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        code = issue_entry_code(self.link, actor=self.staff)
        self.client.force_login(teacher)
        self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": code,
        })
        self.assertFalse(
            SportsOrganisationMembership.objects.filter(
                organisation=self.org, user=teacher,
            ).exists()
        )


class WorkspaceAccessTests(EduSportTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self._activate()

    def test_workspace_renders_real_counts_for_own_tenant_only(self):
        SportTeam.objects.create(school=self.school, name="First XI", sport="football")
        school2, link2, _ = self._second_school()
        SportTeam.objects.create(school=self.school, name="Second XI", sport="football")
        SportTeam.objects.create(school=school2, name="Lakeside XI", sport="football")

        response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["usage"]["teams"], 2)
        self.assertEqual(response.context["organisation"].pk, self.org.pk)

    def test_non_member_is_sent_back_to_the_entry_page(self):
        outsider = User.objects.create_user(
            username="outsider", email="outsider@elsewhere.test", password="pw",
            role="teacher", school=self.school,
        )
        self.client.force_login(outsider)
        response = self.client.get(reverse("edusport:workspace"))
        self.assertRedirects(response, reverse("edusport:home"))

    def test_suspended_organisation_blocks_the_workspace(self):
        self.org.status = "suspended"
        self.org.save(update_fields=["status"])
        response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 403)

    def test_disabled_sports_feature_redirects_to_upgrade(self):
        SchoolFeatureAccess.objects.create(school=self.school, sports=False)
        response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("module_locked", kwargs={"key": "sports"}), response["Location"])

    def test_expired_school_subscription_never_reaches_the_workspace(self):
        subscription = SchoolSubscription.objects.get(school=self.school)
        subscription.end_date = timezone.localdate() - timedelta(days=30)
        subscription.save(update_fields=["end_date"])
        response = self.client.get(reverse("edusport:workspace"))
        # The platform's plan-limit middleware sends lapsed schools to the
        # renewal page before the view (or our own school gate) can render.
        self.assertEqual(response.status_code, 302)
        self.assertIn("payment-settings", response["Location"])

    def test_cross_tenant_workspace_is_not_reachable_by_switching(self):
        school2, link2, _ = self._second_school()
        response = self.client.post(reverse("edusport:switch"), {
            "organisation_id": link2.organisation_id,
        })
        self.assertEqual(response.status_code, 403)

    def test_workspace_stays_within_its_query_budget(self):
        """Guards the tenant resolution/entitlement work against N+1 creep.

        One GET must not re-query memberships, branding, settings, subscription,
        plan or the school link — they all ride on the tenant join.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        SportTeam.objects.create(school=self.school, name="Budget XI", sport="football")
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(
            len(queries.captured_queries), 26,
            f"workspace used {len(queries.captured_queries)} queries",
        )

    def test_branding_update_is_saved_and_audited(self):
        response = self.client.post(reverse("edusport:settings"), {
            "action": "branding",
            "display_name": "Riverside Sports",
            "primary_color": "#0A2340",
            "secondary_color": "not-a-colour",
            "accent_color": "#0E9F6E",
        })
        self.assertRedirects(response, reverse("edusport:settings"))
        branding = self.org.branding
        branding.refresh_from_db()
        self.assertEqual(branding.display_name, "Riverside Sports")
        self.assertEqual(branding.secondary_color, "#1D5FD6")  # invalid value ignored
        self.assertTrue(
            SportsOrganisationAuditLog.objects.filter(
                organisation=self.org, action="branding.updated",
            ).exists()
        )

    def test_members_page_invites_and_suspends(self):
        response = self.client.post(reverse("edusport:members"), {
            "action": "invite", "email": "coach@riverside.test", "role": "coach",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.context["new_invitation"])
        invitation = SportsOrganisationInvitation.objects.get(
            organisation=self.org, email="coach@riverside.test",
        )
        self.assertEqual(invitation.status, "pending")
        # Only a password hash is stored — never the raw token.
        self.assertIn("$", invitation.token_hash)
        self.assertGreater(len(invitation.token_hash), 40)

    def test_own_membership_cannot_be_suspended(self):
        response = self.client.post(reverse("edusport:members"), {
            "action": "suspend",
            "membership_id": SportsOrganisationMembership.objects.get(
                organisation=self.org, user=self.admin).pk,
        })
        self.assertRedirects(response, reverse("edusport:members"))
        self.assertEqual(
            SportsOrganisationMembership.objects.filter(
                organisation=self.org, status="active", role="org_admin",
            ).count(),
            1,
        )


class InvitationTests(EduSportTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self._activate()

    def test_invited_user_joins_with_matching_email(self):
        invitation, token = create_invitation(
            organisation=self.org, email="coach@riverside.test", role="coach",
            invited_by=self.admin,
        )
        coach = User.objects.create_user(
            username="coach_portal", email="coach@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        self.client.force_login(coach)
        response = self.client.get(reverse("edusport:accept_invite", args=[token]))
        self.assertRedirects(response, reverse("edusport:workspace"),
                             target_status_code=200)

        invitation.refresh_from_db()
        self.assertEqual(invitation.status, "accepted")
        membership = SportsOrganisationMembership.objects.get(
            organisation=self.org, user=coach,
        )
        self.assertEqual(membership.role, "coach")

    def test_email_mismatch_is_refused(self):
        invitation, token = create_invitation(
            organisation=self.org, email="coach@riverside.test", role="coach",
            invited_by=self.admin,
        )
        other = User.objects.create_user(
            username="someone_else", email="other@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        self.client.force_login(other)
        self.client.get(reverse("edusport:accept_invite", args=[token]))
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, "pending")
        self.assertFalse(
            SportsOrganisationMembership.objects.filter(
                organisation=self.org, user=other,
            ).exists()
        )

    def test_expired_invitation_is_refused(self):
        invitation, token = create_invitation(
            organisation=self.org, email="coach@riverside.test", role="coach",
            invited_by=self.admin,
        )
        invitation.expires_at = timezone.now() - timedelta(hours=1)
        invitation.save(update_fields=["expires_at"])
        coach = User.objects.create_user(
            username="late_coach", email="coach@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        self.client.force_login(coach)
        self.client.get(reverse("edusport:accept_invite", args=[token]))
        self.assertFalse(
            SportsOrganisationMembership.objects.filter(
                organisation=self.org, user=coach,
            ).exists()
        )


class PlatformConsoleTests(EduSportTestCase):
    def test_school_admin_cannot_open_the_console(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("edusport:platform"))
        self.assertEqual(response.status_code, 403)

    def test_control_tower_issues_a_single_use_entry_code(self):
        self.client.force_login(self.staff)
        url = reverse("edusport:platform_org", args=[self.org.pk])
        response = self.client.post(url, {"action": "issue_code"})
        self.assertEqual(response.status_code, 200)
        code = response.context["entry_code"]
        self.assertTrue(code.startswith("ESP-"))
        self.link.refresh_from_db()
        self.assertTrue(self.link.has_entry_code)
        self.assertEqual(self.link.entry_code_hint, code[-4:])
        self.assertNotEqual(self.link.entry_code_hash, code)

        # Reloading never shows the code again.
        follow_up = self.client.get(url)
        self.assertIsNone(follow_up.context["entry_code"])

    def test_control_tower_assigns_a_plan_and_extends_trial(self):
        self.client.force_login(self.staff)
        url = reverse("edusport:platform_org", args=[self.org.pk])
        self.client.post(url, {"action": "set_plan", "plan": "federation",
                               "billing_cycle": "annual"})
        subscription = self.org.subscription
        subscription.refresh_from_db()
        self.assertEqual(subscription.plan.slug, "federation")
        self.assertEqual(subscription.status, "active")
        self.assertIsNotNone(subscription.current_period_end)

        self.client.post(url, {"action": "extend_trial"})
        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "trialing")

    def test_standalone_organisation_creation_grants_admin_membership(self):
        self.client.force_login(self.staff)
        response = self.client.post(reverse("edusport:platform_create"), {
            "name": "Nairobi County League", "org_type": "league", "country": "KE",
            "email": "league@nairobi.test",
        })
        organisation = SportsOrganisation.objects.get(name="Nairobi County League")
        self.assertRedirects(response, reverse("edusport:platform_org", args=[organisation.pk]))
        self.assertTrue(
            SportsOrganisationMembership.objects.filter(
                organisation=organisation, user=self.staff, role="org_admin",
            ).exists()
        )
        self.assertFalse(organisation.is_school_linked)


class EntitlementTests(EduSportTestCase):
    def test_baseline_plan_features(self):
        entitlements = entitlements_for(self.org)
        self.assertTrue(entitlements.can("teams"))
        self.assertFalse(entitlements.can("finance"))
        self.assertEqual(entitlements.limit("clubs"), 10)

    def test_federation_plan_unlocks_finance(self):
        subscription = self.org.subscription
        subscription.plan = OrganisationPlan.objects.get(slug="federation")
        subscription.status = "active"
        subscription.current_period_end = timezone.localdate() + timedelta(days=200)
        subscription.trial_ends_at = None
        subscription.save()
        entitlements = entitlements_for(self.org)
        self.assertTrue(entitlements.can("finance"))
        self.assertIsNone(entitlements.limit("clubs"))

    def test_lapsed_subscription_keeps_only_workspace_access(self):
        subscription = self.org.subscription
        subscription.status = "expired"
        subscription.trial_ends_at = timezone.now() - timedelta(days=100)
        subscription.save()
        entitlements = entitlements_for(self.org)
        self.assertFalse(entitlements.can("teams"))
        self.assertTrue(entitlements.can("workspace"))


class AuditTests(EduSportTestCase):
    def test_audit_summary_is_readable(self):
        entry = SportsOrganisationAuditLog.objects.create(
            organisation=self.org, action="test.event", detail={"school": 12, "ok": True},
        )
        self.assertEqual(entry.detail_summary, "school=12 · ok=True")

    def test_school_admin_audit_page_is_scoped(self):
        ensure_membership(self.org, self.admin, "org_admin")
        school2, link2, _ = self._second_school()
        SportsOrganisationAuditLog.objects.create(
            organisation=link2.organisation, action="other.event",
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("edusport:audit"))
        self.assertEqual(response.status_code, 200)
        actions = [entry.action for entry in response.context["entries"]]
        self.assertNotIn("other.event", actions)
