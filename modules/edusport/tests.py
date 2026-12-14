"""EduSport tenancy tests — activation, isolation, entitlements, audit."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from modules.sports.models import (
    Certificate, EquipmentCheckout, EquipmentItem, Facility, FacilityBooking, Match,
    SportTeam, Tournament,
)
from results.models import (
    School,
    SchoolFeatureAccess,
    SchoolSubscription,
    Student,
    Teacher,
    TeacherPermission,
)

from .entitlements import FEATURES, entitlements_for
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
    entry_code_for,
    entry_code_matches,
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
        """Activate with the pair the sidebar shows: school code + secret key."""
        return self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code,
            "entry_code": self.school.ensure_import_secret(),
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

    def test_federation_trials_on_the_federation_plan(self):
        """A federation cannot run on Starter: no athletes, competitions or officiating."""
        from .services import bootstrap_organisation

        federation = bootstrap_organisation(
            name="Nairobi County Football Federation", org_type="federation",
            actor=self.staff,
        )
        self.assertEqual(federation.subscription.plan.slug, "federation")
        entitlements = entitlements_for(federation)
        for feature in ("athletes", "competitions", "officials", "transfers",
                        "certificates", "finance", "public_portal", "api"):
            self.assertTrue(entitlements.can(feature), feature)
        # Schools are untouched by the mapping.
        self.assertEqual(self.org.subscription.plan.slug, "starter")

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
        good = entry_code_for(self.school)
        self.link.failed_attempts = SportsOrganisationSchoolLink.MAX_FAILED_ATTEMPTS
        self.link.last_failed_at = timezone.now()
        self.link.save(update_fields=["failed_attempts", "last_failed_at"])

        response = self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": good,
        })
        self.assertRedirects(response, reverse("edusport:home"))
        self.link.refresh_from_db()
        self.assertFalse(self.link.is_activated)

    def test_entry_code_is_the_sidebar_key(self):
        """One pair, exactly like the Tuition Room import: code + sidebar key."""
        key = self.school.ensure_import_secret()
        self.assertEqual(entry_code_for(self.school), key)
        self.assertTrue(entry_code_matches(self.school, key))
        # Forgiveness for pasted formatting, never for a different key.
        self.assertTrue(entry_code_matches(self.school, f" {key.lower()} "))
        self.assertFalse(entry_code_matches(self.school, "ESP-AAAA-AAAA-AAAA"))

        self.client.force_login(self.admin)
        response = self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": key,
        })
        self.assertRedirects(response, reverse("edusport:workspace"))
        self.link.refresh_from_db()
        self.assertTrue(self.link.is_activated)

    def test_another_schools_key_cannot_activate_this_school(self):
        school2, link2, _ = self._second_school()
        other_key = school2.ensure_import_secret()
        self.client.force_login(self.admin)
        self.client.post(reverse("edusport:activate"), {
            "school_code": self.school.code, "entry_code": other_key,
        })
        self.link.refresh_from_db()
        self.assertFalse(self.link.is_activated)

    def test_admin_of_one_school_cannot_activate_another(self):
        school2, link2, _ = self._second_school()
        code2 = school2.ensure_import_secret()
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
        self.school.ensure_import_secret()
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
        code = entry_code_for(self.school)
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
        code = entry_code_for(self.school)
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
        # A teacher at another school is not a member of this tenant, so the
        # workspace falls back to the EduSport entry page.
        other = School.objects.create(name="Elsewhere High")
        outsider = User.objects.create_user(
            username="outsider", email="outsider@elsewhere.test", password="pw",
            role="teacher", school=other,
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
        """Guards the Command Centre against N+1 creep.

        The dashboard is a fixed set of aggregates and sliced lists: memberships,
        branding, settings, subscription, plan and the school link all ride on the
        tenant join.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        SportTeam.objects.create(school=self.school, name="Budget XI", sport="football")
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(
            len(queries.captured_queries), 40,
            f"workspace used {len(queries.captured_queries)} queries",
        )

    def test_workspace_query_count_does_not_grow_with_the_tenant(self):
        """A tenant ten times larger must cost the same number of queries."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        SportTeam.objects.create(school=self.school, name="Baseline XI", sport="football")
        # Warm the per-request caches first. The cold first request pays for
        # setup lookups that every later request reuses; the rule here is that
        # a bigger tenant must not add queries, not that it is cheaper cold.
        self.client.get(reverse("edusport:workspace"))
        with CaptureQueriesContext(connection) as small:
            self.client.get(reverse("edusport:workspace"))

        for index in range(10):
            team = SportTeam.objects.create(
                school=self.school, name=f"Squad {index}", sport="football",
            )
            for offset in range(3):
                Match.objects.create(
                    school=self.school, team=team, opponent=f"Rivals {index}-{offset}",
                    date=timezone.localdate() + timedelta(days=offset), status="scheduled",
                )
        with CaptureQueriesContext(connection) as large:
            self.client.get(reverse("edusport:workspace"))

        self.assertEqual(
            len(large.captured_queries), len(small.captured_queries),
            "the Command Centre must not add queries as the tenant grows",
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


class SchoolStaffWorkspaceTests(EduSportTestCase):
    """Teachers enter their own school's workspace without an invitation."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self._activate()
        self.teacher = User.objects.create_user(
            username="riverside_teacher", email="teacher@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        roster = Teacher.objects.create(
            school=self.school, full_name="Riverside Teacher", user=self.teacher,
        )
        TeacherPermission.objects.update_or_create(
            teacher=roster, defaults={"can_access_sports": True},
        )

    def _login(self, user=None):
        self.client.force_login(user or self.teacher)

    def test_teacher_opens_the_current_workspace_design(self):
        self._login()
        response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("es-scope", body)
        self.assertEqual(response.context["organisation"].pk, self.org.pk)
        self.assertTrue(response.context["can_write"])

    def test_teacher_sees_only_their_own_school_records(self):
        SportTeam.objects.create(school=self.school, name="Riverside XI", sport="football")
        school2, link2, _ = self._second_school()
        SportTeam.objects.create(school=school2, name="Lakeside XI", sport="football")
        self._login()
        response = self.client.get(reverse("edusport:workspace") + "?panel=teams")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Riverside XI", body)
        self.assertNotIn("Lakeside XI", body)

    def test_teacher_can_record_sports_data(self):
        self._login()
        response = self.client.post(reverse("edusport:workspace"), {
            "action": "create_team", "panel": "teams", "name": "Riverside Hawks",
            "sport": "basketball", "age_group": "open", "gender": "mixed",
        })
        self.assertIn(response.status_code, (302, 303))
        self.assertTrue(SportTeam.objects.filter(
            school=self.school, name="Riverside Hawks",
        ).exists())

    def test_teacher_cannot_open_organisation_administration(self):
        self._login()
        for name in ("edusport:settings", "edusport:members", "edusport:audit"):
            with self.subTest(url=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)

    def test_learners_and_guardians_stay_out(self):
        for role in ("student", "parent"):
            with self.subTest(role=role):
                user = User.objects.create_user(
                    username=f"portal_{role}", email=f"{role}@riverside.test",
                    password="pw", role=role, school=self.school,
                )
                self._login(user)
                response = self.client.get(reverse("edusport:workspace"))
                self.assertRedirects(response, reverse("edusport:home"))

    def test_teacher_sidebar_entry_points_at_the_workspace(self):
        from results.portal import portal_nav

        # Drop the relation caches the fixture writes left on the instance so
        # the permission row is resolved exactly as it would be per request.
        self.teacher.refresh_from_db()
        nav = portal_nav("teacher", self.teacher)
        links = [item.get("url") for item in nav]
        self.assertIn(reverse("edusport:workspace"), links)

    def test_school_without_an_active_link_keeps_the_classic_page(self):
        from modules.edusport.access import school_workspace_url

        school = School.objects.create(name="Not Yet Live")
        user = User.objects.create_user(
            username="notyet_teacher", email="ny@test.test", password="pw",
            role="teacher", school=school,
        )
        self.assertIsNone(school_workspace_url(user))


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

    def test_control_tower_shows_the_same_pair_as_the_sidebar(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("edusport:platform_org", args=[self.org.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["school_entry_code"], self.school.ensure_import_secret(),
        )
        # Nothing is issued from here any more — the school's own key is used.
        self.assertNotIn("issue_code", response.context)
        self.assertEqual(self.client.post(
            reverse("edusport:platform_org", args=[self.org.pk]),
            {"action": "issue_code"},
        ).status_code, 302)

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
    def test_full_school_module_access_unlocks_every_edusport_feature(self):
        """A 29/29 Control Tower school keeps its full Sports & Clubs rights
        even while the linked EduSport tenant is still on the Starter trial."""
        access, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        for field in access._meta.fields:
            if field.get_internal_type() == "BooleanField":
                setattr(access, field.name, True)
        access.save()

        entitlements = entitlements_for(self.org)
        for feature in FEATURES:
            self.assertTrue(entitlements.can(feature), feature)

        self.client.force_login(self.admin)
        self._activate()
        response = self.client.get(reverse("edusport:workspace"))
        body = response.content.decode()
        for label in ("Athletes", "Tournaments &amp; standings", "Certification Centre"):
            self.assertNotIn(f'data-lock-label="{label}"', body, label)

    def test_partial_school_access_keeps_the_plan_ceiling(self):
        access, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        access.finance = False
        access.save()
        entitlements = entitlements_for(self.org)
        self.assertFalse(entitlements.can("finance"))
        self.assertFalse(entitlements.can("certificates"))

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


class SportsCentreTests(EduSportTestCase):
    """EduSport is the single entry point for every sports & clubs service."""

    def test_workspace_surfaces_every_sports_service(self):
        self.client.force_login(self.admin)
        self._activate()
        response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for label in ("Matchday Centre", "Teams", "Fixtures &amp; results",
                      "Clubs &amp; societies", "Athletes", "Schedule",
                      "Calendar", "Tournaments", "Equipment", "Facilities",
                      "Talent scouting", "Parent access",
                      "Certification Centre", "Reports"):
            self.assertIn(label, body, f"missing service: {label}")
        # Every service opens as a workspace panel, never the old module page.
        for name in ("equipment", "facilities", "scouting", "reports", "parent"):
            self.assertIn(f"?panel={name}", body, name)
        self.assertNotIn("/modules/sports/", body)
        # …and plan-locked ones stay discoverable as locks, never as 403 links.
        for label in ("Certification Centre",):
            self.assertIn(f'data-lock-label="{label}"', body, label)

    def test_sidebar_keeps_only_the_edusport_entry(self):
        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        self.assertNotIn(f'href="{reverse("module_sports:dashboard")}"', body)
        self.assertIn(reverse("edusport:home"), body)
        self.assertIn("EduSport", body)


class CommandCentreTests(EduSportTestCase):
    """The workspace is a command centre with real numbers, not empty cards."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self._activate()

    def test_new_organisation_gets_guided_onboarding(self):
        response = self.client.get(reverse("edusport:workspace"))
        self.assertTrue(response.context["command"]["is_new"])
        self.assertContains(response, "Welcome to EduSport")
        self.assertContains(response, "Add your first team")
        self.assertContains(response, "Create a competition")

    def test_today_and_alerts_are_built_from_real_engine_rows(self):
        today = timezone.localdate()
        team = SportTeam.objects.create(school=self.school, name="First XI", sport="football")
        Match.objects.create(
            school=self.school, team=team, opponent="Lakeside High",
            date=today, status="scheduled", venue="Main pitch",
        )
        Match.objects.create(
            school=self.school, team=team, opponent="Old Boys",
            date=today - timedelta(days=5), status="scheduled",
        )
        facility = Facility.objects.create(school=self.school, name="Main pitch")
        FacilityBooking.objects.create(
            school=self.school, facility=facility, date=today,
            purpose="Evening training", status="pending",
        )
        item = EquipmentItem.objects.create(school=self.school, name="Match balls")
        EquipmentCheckout.objects.create(
            school=self.school, item=item, borrower_name="Coach",
            quantity=2, due_return=today - timedelta(days=3), status="out",
        )

        response = self.client.get(reverse("edusport:workspace"))
        command = response.context["command"]
        self.assertEqual(command["stats"]["upcoming"], 1)
        self.assertEqual(command["stats"]["unconfirmed"], 1)
        self.assertEqual([m.opponent for m in command["today"]], ["Lakeside High"])
        titles = " ".join(alert["title"] for alert in command["alerts"])
        self.assertIn("fixture(s) still unconfirmed", titles)
        self.assertIn("facility booking(s) awaiting approval", titles)
        self.assertIn("equipment loan(s) overdue", titles)
        self.assertContains(response, "Lakeside High")
        self.assertContains(response, "Upcoming games")

    def test_coach_sees_only_their_own_squads(self):
        from results.models import Teacher

        coach_user = User.objects.create_user(
            username="coach_lens", email="coach@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        teacher = Teacher.objects.create(
            school=self.school, full_name="Coach Lens", user=coach_user,
            email="coach.teacher@riverside.test",
        )
        mine = SportTeam.objects.create(
            school=self.school, name="U16 A", sport="football", coach=teacher,
        )
        SportTeam.objects.create(school=self.school, name="U19 B", sport="football")
        Match.objects.create(
            school=self.school, team=mine, opponent="Lakeside High",
            date=timezone.localdate() + timedelta(days=2), status="scheduled",
        )
        ensure_membership(self.org, coach_user, "coach")

        self.client.force_login(coach_user)
        response = self.client.get(reverse("edusport:workspace"))
        lens = response.context["command"]["role_lens"]
        self.assertEqual(lens["role"], "coach")
        self.assertEqual([team.name for team in lens["teams"]], ["U16 A"])
        self.assertEqual([match.opponent for match in lens["fixtures"]], ["Lakeside High"])
        self.assertContains(response, "Your teams")
        self.assertNotContains(response, "U19 B")

    def test_administrators_do_not_get_a_personal_lens(self):
        response = self.client.get(reverse("edusport:workspace"))
        self.assertIsNone(response.context["command"]["role_lens"])

    def test_kpis_follow_the_organisation_type(self):
        SportTeam.objects.create(school=self.school, name="First XI", sport="football")
        response = self.client.get(reverse("edusport:workspace"))
        labels = [row["label"] for row in response.context["command"]["kpis"]]
        self.assertEqual(labels[0], "Teams")

        self.org.org_type = "federation"
        self.org.save(update_fields=["org_type"])
        response = self.client.get(reverse("edusport:workspace"))
        labels = [row["label"] for row in response.context["command"]["kpis"]]
        self.assertEqual(labels[0], "Member clubs")


class NavigationTests(EduSportTestCase):
    """Grouped navigation with honest lock states — never a flat feature flood."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self._activate()

    def test_sidebar_avoids_the_host_nav_element(self):
        """The platform styles every <nav> as its blue/green top bar."""
        body = self.client.get(reverse("edusport:workspace")).content.decode()
        self.assertIn('class="es-navgroup" role="navigation"', body)
        self.assertNotIn('<nav class="es-navgroup"', body)
        self.assertIn('class="es-side"', body)

    def test_groups_render_in_order(self):
        body = self.client.get(reverse("edusport:workspace")).content.decode()
        positions = [body.index(f'aria-label="{group}"') for group in
                     ("Home", "Sport", "Competitions", "Operations",
                      "Performance", "Community", "Organisation")]
        self.assertEqual(positions, sorted(positions))

    def test_plan_locked_feature_keeps_a_trigger_and_modal(self):
        """Starter has no certificates: the item stays visible but locked."""
        response = self.client.get(reverse("edusport:workspace"))
        self.assertContains(response, 'data-lock-label="Certification Centre"')
        self.assertContains(response, 'data-lock-plan="Professional"')
        self.assertContains(response, "es-lock-modal")
        self.assertContains(response, "Feature not included")

    def test_locked_items_are_not_links(self):
        body = self.client.get(reverse("edusport:workspace")).content.decode()
        self.assertNotIn(
            f'href="{reverse("module_sports:certification_centre")}"', body,
        )

    def test_administration_links_are_hidden_from_ordinary_members(self):
        coach = User.objects.create_user(
            username="coach_nav", email="coach@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        ensure_membership(self.org, coach, "coach")
        self.client.force_login(coach)
        body = self.client.get(reverse("edusport:workspace")).content.decode()
        self.assertNotIn("Members &amp; roles", body)
        self.assertNotIn("Organisation settings", body)
        self.assertIn("Command Centre", body)

    def test_standalone_organisation_explains_the_missing_school_link(self):
        from .services import bootstrap_organisation

        federation = bootstrap_organisation(
            name="Nairobi County Football Federation", org_type="federation",
            actor=self.staff,
        )
        owner = User.objects.create_user(
            username="fed_admin", email="fed@rfc.test", password="pw", role="staff",
        )
        ensure_membership(federation, owner, "org_admin")
        self.client.force_login(owner)
        response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        # Every engine entry stays visible, each explaining the missing school link.
        self.assertGreater(body.count('data-lock-reason="workspace"'), 1)
        self.assertIn("Teams", body)
        self.assertContains(response, "Standalone workspace")
        self.assertTrue(federation.is_school_linked is False)

    def test_platform_owner_is_never_locked_out_of_any_tenant(self):
        """A school-less federation must still be open to the CEO / superuser."""
        from .services import bootstrap_organisation

        bootstrap_organisation(
            name="Nairobi County Football Federation", org_type="federation",
            actor=self.staff,
        )
        self.client.force_login(self.staff)
        response = self.client.get(reverse("edusport:workspace"))
        body = response.content.decode()
        self.assertEqual(body.count('data-lock-reason="workspace"'), 0)
        self.assertEqual(body.count('data-lock-reason="plan"'), 0)
        self.assertIn(f'href="{reverse("edusport:workspace")}?panel=teams"', body)

    def test_ceo_role_is_recognised_regardless_of_case(self):
        from modules.sports.access import is_platform_staff

        ceo = User.objects.create_user(
            username="ceo_upper", email="ceo_upper@riverside.test", password="pw",
            role="CEO",
        )
        self.assertTrue(is_platform_staff(ceo))


class FeatureSwitchTests(EduSportTestCase):
    """Control Tower can lock or unlock any service for one tenant."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.staff)
        self.url = reverse("edusport:platform_org", args=[self.org.pk])

    def test_console_renders_the_switches(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Feature &amp; service switches")
        self.assertContains(response, 'name="feature"')

    def test_locking_a_plan_feature_closes_its_direct_url(self):
        # Starter includes teams; switch it off for this tenant only.
        self.client.post(self.url, {"action": "set_features", "feature": []})
        self.org.refresh_from_db()
        self.assertIs(self.org.feature_overrides.get("teams"), False)
        self.assertFalse(entitlements_for(self.org).can("teams"))

        self.client.force_login(self.admin)
        response = self.client.get(reverse("module_sports:teams"))
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "switched off", status_code=403)

    def test_unlocking_a_feature_the_plan_lacks(self):
        entitlements = entitlements_for(self.org)
        self.assertFalse(entitlements.can("certificates"))
        # A browser posts every checked box: the plan's features plus the new one.
        self.client.post(self.url, {
            "action": "set_features",
            "feature": sorted(entitlements.plan_features | {"certificates"}),
        })
        self.org.refresh_from_db()
        self.assertEqual(self.org.feature_overrides, {"certificates": True})
        self.assertTrue(entitlements_for(self.org).can("certificates"))

        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(reverse("module_sports:certification_centre")).status_code, 200,
        )

    def test_reset_returns_to_the_plan(self):
        self.client.post(self.url, {"action": "set_features", "feature": []})
        self.org.refresh_from_db()
        self.assertTrue(self.org.feature_overrides)

        self.client.post(self.url, {"action": "reset_features"})
        self.org.refresh_from_db()
        self.assertEqual(self.org.feature_overrides, {})
        self.assertTrue(entitlements_for(self.org).can("teams"))

    def test_every_switch_is_audited(self):
        self.client.post(self.url, {"action": "set_features", "feature": []})
        entry = SportsOrganisationAuditLog.objects.filter(
            organisation=self.org, action="organisation.features_updated",
        ).first()
        self.assertIsNotNone(entry)
        self.assertIn("teams", entry.detail["locked"])

    def test_platform_staff_bypass_tenant_switches(self):
        self.client.post(self.url, {"action": "set_features", "feature": []})
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("module_sports:teams")).status_code, 200)


class CertificationCentreTests(EduSportTestCase):
    """The EduSport certification desk must issue, edit, verify and revoke."""

    def setUp(self):
        super().setUp()
        self.org.feature_overrides = {"certificates": True}
        self.org.save(update_fields=["feature_overrides"])
        self.client.force_login(self.staff)
        session = self.client.session
        session["edusport_organisation"] = self.org.pk
        session.save()
        self.student = Student.objects.create(
            school=self.school, student_id="CERT-001", name="Amina Wanjiku",
        )
        self.url = f"{reverse('edusport:workspace')}?panel=certificates"

    def test_panel_renders_issue_edit_preview_verify_and_register(self):
        certificate = Certificate.objects.create(
            school=self.school, student=self.student,
            certificate_type="participation", category="sports",
            title="Athletics Day", detail="100m finalist",
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Generate and issue certificates", body)
        self.assertIn("Verification desk", body)
        self.assertIn(certificate.serial, body)
        self.assertIn("data-cert-edit", body)
        self.assertIn("data-cert-revoke", body)
        self.assertIn('data-cert-tab-target="cert-preview"', body)
        self.assertIn('data-cert-tab-target="cert-register"', body)
        self.assertIn("Certificate design preview", body)
        self.assertIn("cert-preview-stage", body)
        self.assertNotIn("data-cert-sample", body)
        # A linked school must never show the "link this organisation" warning,
        # and its learners must be selectable in the issue form.
        self.assertNotIn("Link this organisation to a school", body)
        self.assertIn(self.student.name, body)

    def test_issue_certificate_to_selected_learners(self):
        response = self.client.post(self.url, {
            "panel": "certificates", "action": "issue_certificate",
            "category": "sports", "certificate_type": "achievement",
            "title": "Regional Finals", "date": "2026-10-12",
            "student_ids": [self.student.pk], "template": "excellence",
            "detail": "Winners", "signatory": "Principal",
        })
        self.assertEqual(response.status_code, 302)
        certificate = Certificate.objects.get(student=self.student, title="Regional Finals")
        self.assertEqual(certificate.issued_by, self.staff)
        self.assertTrue(certificate.serial.startswith("EDH-SPT-"))
        self.assertTrue(SportsOrganisationAuditLog.objects.filter(
            organisation=self.org, action="certificate.issued",
        ).exists())

    def test_school_admin_gets_the_write_controls(self):
        self.client.force_login(self.admin)
        self._activate()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Generate and issue certificates")
        self.assertContains(response, "data-cert-edit")
        response = self.client.post(self.url, {
            "panel": "certificates", "action": "issue_certificate",
            "category": "sports", "certificate_type": "participation",
            "title": "School Games", "date": "2026-10-12",
            "student_ids": [self.student.pk], "template": "institutional",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Certificate.objects.filter(
            student=self.student, title="School Games", issued_by=self.admin,
        ).exists())

    def test_edit_keeps_certificate_tenant_scoped(self):
        certificate = Certificate.objects.create(
            school=self.school, student=self.student,
            certificate_type="participation", title="Old title",
        )
        self.client.post(self.url, {
            "panel": "certificates", "action": "update_certificate",
            "certificate_id": certificate.pk, "category": "sports",
            "certificate_type": "excellence", "title": "New title",
            "detail": "Top scorer", "date": "2026-09-01",
            "template": "institutional", "signatory": "Coach",
        })
        certificate.refresh_from_db()
        self.assertEqual(certificate.title, "New title")
        self.assertEqual(certificate.certificate_type, "excellence")
        self.assertTrue(SportsOrganisationAuditLog.objects.filter(
            organisation=self.org, action="certificate.updated",
        ).exists())

        other_school, _, _ = self._second_school()
        outsider = Certificate.objects.create(
            school=other_school, student=Student.objects.create(
                school=other_school, student_id="OTHER-1", name="Other Learner",
            ), certificate_type="participation", title="Other tenant",
        )
        self.client.post(self.url, {
            "panel": "certificates", "action": "update_certificate",
            "certificate_id": outsider.pk, "title": "Hijacked",
        })
        outsider.refresh_from_db()
        self.assertEqual(outsider.title, "Other tenant")

    def test_revoke_changes_public_verification_and_can_be_restored(self):
        certificate = Certificate.objects.create(
            school=self.school, student=self.student,
            certificate_type="participation", title="Athletics Day",
        )
        self.client.post(self.url, {
            "panel": "certificates", "action": "revoke_certificate",
            "certificate_id": certificate.pk, "reason": "Issued in error",
        })
        certificate.refresh_from_db()
        self.assertIsNotNone(certificate.revoked_at)
        self.assertEqual(certificate.revoke_reason, "Issued in error")
        verify = self.client.get(reverse(
            "module_sports:verify_certificate", args=[certificate.serial],
        ))
        self.assertContains(verify, "revoked")

        self.client.post(self.url, {
            "panel": "certificates", "action": "restore_certificate",
            "certificate_id": certificate.pk,
        })
        certificate.refresh_from_db()
        self.assertIsNone(certificate.revoked_at)


class ControlTowerAdminLoginTests(EduSportTestCase):
    """The Control Tower issues the tenant's admin credentials."""

    def _create_login(self, email="grace@riverside.test", **extra):
        self.client.force_login(self.staff)
        payload = {"action": "create_admin", "full_name": "Grace Wanjiru", "email": email}
        payload.update(extra)
        return self.client.post(
            reverse("edusport:platform_org", args=[self.org.pk]), payload,
        )

    def test_created_admin_gets_credentials_and_manages_users(self):
        response = self._create_login()
        self.assertEqual(response.status_code, 200)  # password stays on screen
        credentials = response.context["credentials"]
        self.assertContains(response, credentials["password"])
        self.assertContains(response, credentials["username"])

        user = User.objects.get(email="grace@riverside.test")
        self.assertEqual(user.school_id, self.school.pk)
        self.assertEqual(user.role, "admin")
        self.assertTrue(user.must_change_password)
        membership = SportsOrganisationMembership.objects.get(
            organisation=self.org, user=user)
        self.assertEqual(membership.role, "org_admin")
        self.assertTrue(SportsOrganisationAuditLog.objects.filter(
            organisation=self.org, action="admin.login_created", target_id=str(user.pk),
        ).exists())

        # The one-time password is shown in the console and actually works.
        self.assertTrue(self.client.login(
            username=credentials["username"], password=credentials["password"],
        ))

        # First sign-in is held on the change-password page…
        held = self.client.get(reverse("edusport:members"))
        self.assertRedirects(held, "/change-password/", fetch_redirect_response=False)

        # …and afterwards the Members area (their user management) is theirs.
        user.must_change_password = False
        user.save(update_fields=["must_change_password"])
        members = self.client.get(reverse("edusport:members"))
        self.assertEqual(members.status_code, 200)
        self.assertContains(members, "Invite")

    def test_existing_account_is_attached_as_tenant_admin(self):
        existing = User.objects.create_user(
            username="grace", email="grace@riverside.test", password="pw",
            role="teacher", school=self.school,
        )
        self._create_login()
        existing.refresh_from_db()
        self.assertTrue(SportsOrganisationMembership.objects.filter(
            organisation=self.org, user=existing, role="org_admin", status="active",
        ).exists())

    def test_reset_issues_a_new_one_time_password(self):
        self._create_login()
        user = User.objects.get(email="grace@riverside.test")
        membership = SportsOrganisationMembership.objects.get(
            organisation=self.org, user=user)

        self.client.force_login(self.staff)
        response = self.client.post(
            reverse("edusport:platform_org", args=[self.org.pk]),
            {"action": "reset_admin_password", "membership_id": membership.pk},
        )
        temp = response.context["credentials"]["password"]
        self.assertContains(response, temp)
        self.assertTrue(self.client.login(username=user.username, password=temp))
        user.refresh_from_db()
        self.assertTrue(user.must_change_password)

    def test_chosen_username_and_password_sign_in_exactly_as_typed(self):
        """The report that started this: 'Otieno' / 'Otieno@2000' must work."""
        response = self._create_login(
            email="otieno@riverside.test", username="Otieno", password="Otieno@2000",
        )
        credentials = response.context["credentials"]
        self.assertEqual(credentials["username"], "Otieno")
        self.assertEqual(credentials["password"], "Otieno@2000")

        client = self.client_class()
        self.assertTrue(client.login(username="Otieno", password="Otieno@2000"))
        # That login really is the tenant administrator.
        self.assertTrue(SportsOrganisationMembership.objects.filter(
            organisation=self.org, user__username="Otieno", role="org_admin",
        ).exists())

    def test_username_already_taken_is_reported(self):
        User.objects.create_user(username="Otieno", email="other@riverside.test", password="pw")
        response = self._create_login(email="otieno@riverside.test", username="otieno")
        self.assertContains(response, "already taken")
        self.assertFalse(User.objects.filter(email="otieno@riverside.test").exists())

    def test_supplied_password_applies_to_an_existing_account(self):
        from django.contrib.auth import authenticate

        User.objects.create_user(
            username="Otieno", email="otieno@riverside.test", password="OldPass123",
            role="teacher", school=self.school,
        )
        response = self._create_login(
            email="otieno@riverside.test", password="Otieno@2000",
        )
        credentials = response.context["credentials"]
        self.assertEqual(credentials["password"], "Otieno@2000")
        self.assertIsNotNone(authenticate(username="Otieno", password="Otieno@2000"))

    def test_superuser_password_cannot_be_reset_from_a_tenant(self):
        """The console must not be able to lock the platform owner out."""
        owner = User.objects.create_superuser(
            username="owner", email="owner@riverside.test", password="OwnerPass123",
            role="CEO",
        )
        membership = ensure_membership(self.org, owner, "org_admin")

        self.client.force_login(self.staff)
        response = self.client.post(
            reverse("edusport:platform_org", args=[self.org.pk]),
            {"action": "reset_admin_password", "membership_id": membership.pk},
            follow=True,
        )
        self.assertContains(response, "platform superuser")
        self.assertTrue(self.client.login(username="owner", password="OwnerPass123"))
        owner.refresh_from_db()
        self.assertFalse(owner.must_change_password)

    def test_weak_password_is_rejected(self):
        response = self._create_login(password="short")
        self.assertContains(response, "at least 8 characters")
        self.assertFalse(User.objects.filter(email="grace@riverside.test").exists())

    def test_standalone_admin_lands_in_the_workspace(self):
        from results.portal_views import _home_for_role

        from .services import bootstrap_organisation

        organisation = bootstrap_organisation(
            name="Riverside RFC", org_type="club", actor=self.staff,
        )
        user = User.objects.create_user(
            username="club_admin", email="club@rfc.test", password="pw", role="staff",
        )
        ensure_membership(organisation, user, "org_admin")
        self.assertEqual(_home_for_role(user), "edusport:workspace")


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


class MatchdayCentreTests(EduSportTestCase):
    """Squad planning: pitch, formation, availability, publishing, tenancy."""

    def setUp(self):
        super().setUp()
        from datetime import time

        from modules.sports.models import TeamMember
        from results.models import Student

        self.client.force_login(self.admin)
        self._activate()
        self.team = SportTeam.objects.create(
            school=self.school, organisation=self.org, name="Riverside FC",
            sport="football", age_group="U19",
        )
        self.members = []
        for index in range(13):
            student = Student.objects.create(
                school=self.school, student_id=f"S{index:03d}", name=f"Player {index}",
            )
            self.members.append(TeamMember.objects.create(
                team=self.team, student=student,
                position=["goalkeeper", "defender", "midfielder", "forward"][index % 4],
                jersey_number=index + 1,
            ))
        self.match = Match.objects.create(
            school=self.school, organisation=self.org, team=self.team,
            opponent="Lakeside United", date=timezone.localdate() + timedelta(days=3),
            time=time(15, 0), venue="National Stadium", match_type="league",
        )
        self.url = reverse("edusport:matchday", args=[self.match.pk])

    def _post(self, **data):
        return self.client.post(self.url, data)

    def _select_xi(self, count=11):
        for member in self.members[:count]:
            self._post(action="add_xi", member=member.pk)

    def test_builder_renders_pitch_and_formation(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "es-pitch")
        self.assertContains(response, "Starting XI")
        self.assertContains(response, "4-3-3")
        self.assertContains(response, self.match.opponent)

    def test_adding_a_player_seats_them_in_a_pitch_slot(self):
        from modules.sports.models import MatchSquadPlayer

        self._post(action="add_xi", member=self.members[0].pk)
        player = MatchSquadPlayer.objects.get(member=self.members[0])
        self.assertEqual(player.role, "xi")
        self.assertTrue(player.slot)

    def test_starting_eleven_is_capped_at_eleven(self):
        from modules.sports.models import MatchSquadPlayer

        self._select_xi(12)
        self.assertEqual(MatchSquadPlayer.objects.filter(squad__match=self.match, role="xi").count(), 11)

    def test_a_player_cannot_appear_twice(self):
        from modules.sports.models import MatchSquadPlayer

        self._post(action="add_xi", member=self.members[0].pk)
        self._post(action="add_bench", member=self.members[0].pk)
        self.assertEqual(MatchSquadPlayer.objects.filter(member=self.members[0]).count(), 1)

    def test_unavailable_player_blocks_publishing(self):
        from modules.sports.models import MatchLineup

        self._select_xi()
        self._post(action="availability", member=self.members[3].pk, availability="injured")
        self._post(action="publish")
        self.assertFalse(MatchLineup.objects.filter(match=self.match).exists())
        self.match.refresh_from_db()

    def test_publishing_writes_the_official_lineup_once(self):
        from modules.sports.matchday import season_stats
        from modules.sports.models import MatchLineup

        self._select_xi()
        self._post(action="add_bench", member=self.members[11].pk)
        self._post(action="publish")
        lineups = MatchLineup.objects.filter(match=self.match)
        self.assertEqual(lineups.count(), 12)
        self.assertEqual(lineups.filter(is_starter=True).count(), 11)
        self._post(action="publish")  # republishing must not duplicate rows
        self.assertEqual(MatchLineup.objects.filter(match=self.match).count(), 12)
        stats = season_stats(self.team)
        self.assertEqual(stats[self.members[0].pk]["starts"], 1)

    def test_formation_change_reassigns_slots(self):
        from modules.sports.models import MatchSquadPlayer

        self._select_xi()
        self._post(action="formation", formation="4-4-2")
        slots = set(MatchSquadPlayer.objects.filter(
            squad__match=self.match, role="xi").values_list("slot", flat=True))
        self.assertIn("LM", slots)
        self.assertNotIn("CAM", slots)

    def test_cross_organisation_match_is_not_reachable(self):
        from modules.edusport.models import SportsOrganisationMembership

        _, link, other_admin = self._second_school()
        ensure_membership(link.organisation, other_admin, "org_admin")
        SportsOrganisationMembership.objects.filter(
            user=self.admin, organisation=link.organisation).delete()
        self.client.force_login(other_admin)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        response = self.client.post(self.url, {"action": "add_xi", "member": self.members[0].pk})
        self.assertEqual(response.status_code, 404)
        self.assertFalse(Match.objects.filter(pk=self.match.pk, team__school=link.organisation.school).exists())

    def test_a_view_only_role_cannot_change_the_squad(self):
        from modules.sports.models import MatchSquadPlayer

        referee = User.objects.create_user(
            username="referee_riverside", email="ref@riverside.test", password="pw",
            role="staff", school=self.school,
        )
        ensure_membership(self.org, referee, "referee")
        self.client.force_login(referee)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self._post(action="add_xi", member=self.members[0].pk)
        self.assertFalse(MatchSquadPlayer.objects.filter(squad__match=self.match).exists())


class PanelNavigationTests(EduSportTestCase):
    """Every sidebar destination renders inside the workspace shell."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self._activate()

    def test_sidebar_never_links_to_the_old_module(self):
        body = self.client.get(reverse("edusport:workspace")).content.decode()
        sidebar = body.split('class="es-side"', 1)[1].split("</aside>", 1)[0]
        self.assertNotIn("/modules/sports/", sidebar)
        self.assertIn("?panel=teams", sidebar)
        self.assertIn("?panel=matchday", sidebar)

    def test_every_panel_renders_in_place(self):
        from .panels import PANEL_FEATURES

        entitlements = entitlements_for(self.org)
        for panel in ("teams", "clubs", "athletes", "matchday", "fixtures",
                      "tournaments", "calendar", "schedule", "facilities",
                      "equipment", "scouting", "reports", "members", "audit"):
            feature = PANEL_FEATURES.get(panel)
            expected = 200 if not feature or entitlements.can(feature) else 403
            response = self.client.get(reverse("edusport:workspace") + f"?panel={panel}")
            self.assertEqual(response.status_code, expected, panel)
            if expected == 200:
                self.assertContains(response, "es-side", msg_prefix=panel)

    def test_creating_a_team_from_the_panel(self):
        self.client.post(reverse("edusport:workspace"), {
            "panel": "teams", "action": "create_team",
            "name": "Riverside Falcons", "sport": "football", "age_group": "U16",
        })
        self.assertTrue(SportTeam.objects.filter(
            school=self.school, name="Riverside Falcons").exists())

    def test_typed_athlete_is_registered_without_a_dropdown(self):
        from modules.sports.models import TeamMember

        team = SportTeam.objects.create(
            school=self.school, organisation=self.org, name="Riverside FC", sport="football",
        )
        self.client.post(reverse("edusport:workspace"), {
            "panel": "athletes", "action": "add_athlete", "team": team.pk,
            "name": "Typed Athlete", "position": "forward", "jersey_number": "9",
        })
        member = TeamMember.objects.filter(team=team).select_related("student").first()
        self.assertIsNotNone(member)
        self.assertEqual(member.student.name, "Typed Athlete")
        self.assertEqual(member.jersey_number, 9)


class MatchdayWorkflowTests(EduSportTestCase):
    """Locking, unlocking and the optional approval step."""

    def setUp(self):
        super().setUp()
        from datetime import time

        from modules.sports.models import TeamMember
        from results.models import Student

        self.client.force_login(self.admin)
        self._activate()
        self.team = SportTeam.objects.create(
            school=self.school, organisation=self.org, name="Riverside FC", sport="football",
        )
        self.members = []
        for index in range(13):
            student = Student.objects.create(
                school=self.school, student_id=f"W{index:03d}", name=f"Workflow {index}",
            )
            self.members.append(TeamMember.objects.create(
                team=self.team, student=student, position="midfielder", jersey_number=index + 1,
            ))
        self.match = Match.objects.create(
            school=self.school, organisation=self.org, team=self.team,
            opponent="Harbour City", date=timezone.localdate() + timedelta(days=2),
            time=time(16, 0),
        )
        self.url = reverse("edusport:matchday", args=[self.match.pk])
        for member in self.members[:11]:
            self.client.post(self.url, {"action": "add_xi", "member": member.pk})

    def test_locked_squad_rejects_edits_until_unlocked(self):
        from modules.sports.models import MatchSquad, MatchSquadPlayer

        self.client.post(self.url, {"action": "publish"})
        self.assertEqual(MatchSquad.objects.get(match=self.match).status, "locked")
        self.client.post(self.url, {"action": "add_bench", "member": self.members[11].pk})
        self.assertFalse(MatchSquadPlayer.objects.filter(member=self.members[11]).exists())
        self.client.post(self.url, {"action": "unlock"})
        self.assertEqual(MatchSquad.objects.get(match=self.match).status, "confirmed")
        self.client.post(self.url, {"action": "add_bench", "member": self.members[11].pk})
        self.assertTrue(MatchSquadPlayer.objects.filter(member=self.members[11]).exists())

    def test_competition_can_require_admin_approval(self):
        from modules.sports.models import MatchSquad

        tournament = Tournament.objects.create(
            school=self.school, organisation=self.org, name="County Cup",
            sport="football", approval_required=True,
        )
        self.match.tournament = tournament
        self.match.save(update_fields=["tournament"])
        coach = User.objects.create_user(
            username="coach_riverside", email="coach@riverside.test", password="pw",
            role="staff", school=self.school,
        )
        ensure_membership(self.org, coach, "coach")
        self.client.force_login(coach)
        self.client.post(self.url, {"action": "status", "status": "confirmed"})
        self.assertEqual(MatchSquad.objects.get(match=self.match).status, "draft")
        self.client.post(self.url, {"action": "status", "status": "review"})
        self.assertEqual(MatchSquad.objects.get(match=self.match).status, "review")


class StandaloneClubTests(EduSportTestCase):
    """A federation with no school still runs its own fixtures and competitions."""

    def setUp(self):
        super().setUp()
        from .services import bootstrap_organisation

        self.federation = bootstrap_organisation(
            name="County Football Federation", org_type="federation", actor=self.staff,
        )
        self.fed_admin = User.objects.create_user(
            username="fed_secretary", email="secretary@cff.test", password="pw", role="staff",
        )
        ensure_membership(self.federation, self.fed_admin, "org_admin")
        self.client.force_login(self.fed_admin)
        self.client.post(reverse("edusport:switch"),
                         {"organisation_id": self.federation.pk})
        self.workspace = reverse("edusport:workspace")

    def test_federation_can_create_a_team_fixture_and_result(self):
        self.client.post(self.workspace, {
            "panel": "teams", "action": "create_team",
            "name": "County FC", "sport": "football", "age_group": "open",
        })
        team = SportTeam.objects.get(organisation=self.federation, name="County FC")
        self.assertIsNone(team.school_id)

        self.client.post(self.workspace, {
            "panel": "fixtures", "action": "create_fixture", "team": team.pk,
            "opponent": "Harbour United", "date": timezone.localdate().isoformat(),
            "time": "15:00", "venue": "National Stadium", "match_type": "league",
        })
        match = Match.objects.get(team=team)
        self.assertIsNone(match.school_id)
        self.client.post(self.workspace, {
            "panel": "fixtures", "action": "record_result",
            "match": match.pk, "home_score": "3", "away_score": "1",
        })
        match.refresh_from_db()
        self.assertEqual(match.status, "completed")
        self.assertEqual((match.home_score, match.away_score), (3, 1))
        self.assertIn("3", self.client.get(self.workspace + "?panel=fixtures")
                      .content.decode())

    def test_federation_panels_are_reachable_but_learner_panels_are_not(self):
        self.assertEqual(self.client.get(self.workspace + "?panel=teams").status_code, 200)
        self.assertEqual(self.client.get(self.workspace + "?panel=fixtures").status_code, 200)
        self.assertEqual(self.client.get(self.workspace + "?panel=tournaments").status_code, 200)
        # Athletes are learner records: still honestly locked for a club without a school.
        self.assertEqual(self.client.get(self.workspace + "?panel=athletes").status_code, 403)

    def test_panel_header_offers_the_create_button(self):
        body = self.client.get(self.workspace + "?panel=fixtures").content.decode()
        self.assertIn("+ Add fixture", body)
        self.assertIn('id="es-add"', body)


class MemberAccessTests(EduSportTestCase):
    """Control Tower narrows one person's services without changing the plan."""

    def test_denied_service_is_blocked_and_explained(self):
        self.client.force_login(self.admin)
        self._activate()
        membership = SportsOrganisationMembership.objects.get(
            organisation=self.org, user=self.admin)
        membership.feature_overrides = {"teams": False}
        membership.save(update_fields=["feature_overrides"])

        workspace = reverse("edusport:workspace")
        self.assertEqual(self.client.get(workspace + "?panel=teams").status_code, 403)
        # Other services the plan includes stay open.
        self.assertEqual(self.client.get(workspace + "?panel=clubs").status_code, 200)
        body = self.client.get(workspace).content.decode()
        self.assertIn('data-lock-reason="access"', body)

    def test_control_tower_saves_and_resets_access(self):
        ensure_membership(self.org, self.admin, "org_admin")
        membership = SportsOrganisationMembership.objects.get(
            organisation=self.org, user=self.admin)
        self.client.force_login(self.staff)
        url = reverse("edusport:platform_org", args=[self.org.pk])

        page = self.client.get(url).content.decode()
        self.assertIn("Member access", page)

        self.client.post(url, {
            "action": "set_member_access", "membership_id": membership.pk,
            "feature": ["workspace", "teams", "clubs"],
        })
        membership.refresh_from_db()
        self.assertIs(membership.feature_overrides.get("teams"), None)
        self.assertIs(membership.feature_overrides.get("matches"), False)

        self.client.post(url, {
            "action": "reset_member_access", "membership_id": membership.pk,
        })
        membership.refresh_from_db()
        self.assertEqual(membership.feature_overrides, {})
