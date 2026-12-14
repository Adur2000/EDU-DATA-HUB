"""Tenant-isolation regression tests.

Every school must see only its own data. The only content shared across
schools is what Control Tower publishes platform-wide (documentation guides
and published scheme templates), never another tenant's live records.
"""
from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse

from modules.health.models import Allergy, HealthPassport

from .models import (
    School, SchoolControl, SchoolFeatureAccess, SchoolSubscription, Student,
)


class TenantIsolationTests(TestCase):
    def setUp(self):
        # Dashboard cards are cached per school for 30 s. A test must never
        # read a summary another test warmed for the same (re-used) id.
        from django.core.cache import cache
        cache.clear()
        self.school_a = School.objects.create(name="Alpha Academy")
        self.school_b = School.objects.create(name="Beta Academy")

        # School creation already provisions a subscription row via signals.
        for school in (self.school_a, self.school_b):
            SchoolSubscription.objects.update_or_create(
                school=school,
                defaults={
                    "is_active": True,
                    "end_date": date.today() + timedelta(days=90),
                },
            )

        self.admin_a = self._user("admin-a", "admin", self.school_a)
        self.admin_b = self._user("admin-b", "admin", self.school_b)
        self.no_school_admin = self._user("admin-none", "admin", None)

        self.student_a = Student.objects.create(
            school=self.school_a, student_id="A/001", name="Alpha Learner",
        )
        self.student_b = Student.objects.create(
            school=self.school_b, student_id="B/001", name="Beta Learner",
        )
        self.client.force_login(self.admin_a)

    def _user(self, username, role, school):
        from django.contrib.auth import get_user_model

        return get_user_model().objects.create_user(
            username=username, password="test-password", role=role, school=school,
        )

    # ── Dashboard ────────────────────────────────────────────────────────────

    def test_admin_without_a_school_never_sees_another_schools_dashboard(self):
        self.client.force_login(self.no_school_admin)
        response = self.client.get(reverse("school_admin_dashboard"))
        self.assertRedirects(
            response, reverse("no_school"), fetch_redirect_response=False,
        )

    def test_dashboard_shows_only_the_callers_school_data(self):
        response = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Alpha Learner", body)
        self.assertNotIn("Beta Learner", body)

    def test_school_dashboard_is_not_reachable_by_guessing_another_id(self):
        forbidden = self.client.get(
            reverse("school_dashboard", args=[self.school_b.pk])
        )
        self.assertEqual(forbidden.status_code, 404)

        own = self.client.get(reverse("school_dashboard", args=[self.school_a.pk]))
        self.assertEqual(own.status_code, 200)

    # ── Control Tower only surfaces ──────────────────────────────────────────

    def test_school_admin_cannot_open_the_platform_user_directory(self):
        for name in ("user_list", "add_user"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name), follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "Beta Academy")

    def test_school_admin_cannot_delete_or_edit_another_schools_user(self):
        response = self.client.post(reverse("delete_user", args=[self.admin_b.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            type(self.admin_b).objects.filter(pk=self.admin_b.pk).exists()
        )

        response = self.client.get(reverse("edit_user", args=[self.admin_b.pk]))
        self.assertEqual(response.status_code, 302)

    def test_school_admin_cannot_change_another_schools_feature_access(self):
        response = self.client.post(
            reverse("school_feature_access", args=[self.school_b.pk]),
            {"curriculum": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            SchoolFeatureAccess.objects.filter(school=self.school_b).exists()
        )

    def test_school_admin_cannot_suspend_or_activate_schools(self):
        response = self.client.get(reverse("suspend_school", args=[self.school_b.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            SchoolControl.objects.filter(
                school=self.school_b, is_suspended=True
            ).exists()
        )

    # ── Fees / staff / exam filters leak no other tenant ─────────────────────

    def test_filters_do_not_list_other_schools(self):
        for name in ("fee_report", "teacher_history", "exam_history"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("Beta Academy", response.content.decode())

    # ── Health records ───────────────────────────────────────────────────────

    def test_health_passport_of_another_school_is_not_reachable(self):
        passport_a = HealthPassport.objects.create(
            school=self.school_a, student=self.student_a, created_by=self.admin_a,
        )
        passport_b = HealthPassport.objects.create(
            school=self.school_b, student=self.student_b, created_by=self.admin_b,
        )

        own = self.client.get(
            reverse("module_health:passport_detail", args=[passport_a.pk])
        )
        self.assertEqual(own.status_code, 200)

        forbidden = self.client.get(
            reverse("module_health:passport_detail", args=[passport_b.pk])
        )
        self.assertEqual(forbidden.status_code, 404)

    def test_school_linked_account_keeps_tower_style_role_inside_its_school(self):
        """A role name must never widen the tenant boundary.

        Health, transport, ERP and communication resolve the tenant from the
        account's school first; only a genuinely school-less Control Tower
        account reads across schools. An account created with a Control
        Tower-style role but attached to a school stays pinned to it.
        """
        branch_ceo = self._user("ceo-branch", "ceo", self.school_b)
        passport_a = HealthPassport.objects.create(
            school=self.school_a, student=self.student_a, created_by=self.admin_a,
        )

        self.client.force_login(branch_ceo)
        response = self.client.get(
            reverse("module_health:passport_detail", args=[passport_a.pk])
        )
        self.assertEqual(response.status_code, 404)

    # ── Audit analytics ──────────────────────────────────────────────────────

    def test_audit_analytics_are_control_tower_only(self):
        for name, args in (
            ("audit_overview", []),
            ("audit_school_detail", [self.school_b.pk]),
            ("audit_user_timeline", [self.admin_b.pk]),
        ):
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=args))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.url, reverse("activity_log"))

    def test_audit_school_csv_of_another_school_is_refused(self):
        response = self.client.get(
            reverse("audit_school_csv", args=[self.school_b.pk])
        )
        self.assertEqual(response.status_code, 302)

    # ── Messaging ────────────────────────────────────────────────────────────

    def test_conversation_of_another_school_is_not_reachable(self):
        from modules.communication.models import Conversation

        foreign = Conversation.objects.create(
            school=self.school_b, title="Beta staff room",
            conversation_type="group", created_by=self.admin_b,
        )
        response = self.client.get(
            reverse("module_communication:conversation_detail", args=[foreign.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            foreign.messages.exists()
        )

    # ── Control Tower dashboard ──────────────────────────────────────────────

    def test_control_tower_dashboard_still_renders_for_platform_owner(self):
        from django.contrib.auth import get_user_model

        owner = get_user_model().objects.create_superuser(
            username="platform-owner", password="test-password",
            email="owner@example.test",
        )
        self.client.force_login(owner)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Alpha Academy", body)
        self.assertIn("Beta Academy", body)

    def test_health_child_record_of_another_school_cannot_be_deleted(self):
        passport_b = HealthPassport.objects.create(
            school=self.school_b, student=self.student_b, created_by=self.admin_b,
        )
        allergy_b = Allergy.objects.create(
            passport=passport_b, allergy_type="food", description="Peanuts",
        )

        response = self.client.post(
            reverse("module_health:allergy_delete", args=[allergy_b.pk])
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Allergy.objects.filter(pk=allergy_b.pk).exists())


class ExtendedModuleIsolationTests(TestCase):
    """Sports, discipline, accommodation and EduSport keep tenants apart.

    These modules were added after the original isolation pass; each one must
    resolve the caller's school server-side and 404 rather than render another
    tenant's record when an id is guessed.
    """

    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.utils import timezone

        from modules.accommodation.models import Dormitory
        from modules.discipline.models import BehaviorCategory, BehaviorRecord
        from modules.edusport.models import SportsOrganisationSchoolLink
        from modules.sports.models import SportTeam

        self.Dormitory = Dormitory
        self.BehaviorCategory = BehaviorCategory
        self.BehaviorRecord = BehaviorRecord
        self.SportTeam = SportTeam

        self.school_a = School.objects.create(name="Alpha Academy")
        self.school_b = School.objects.create(name="Beta Academy")
        for school in (self.school_a, self.school_b):
            school.refresh_from_db()
            SchoolSubscription.objects.update_or_create(
                school=school,
                defaults={"is_active": True,
                          "end_date": timezone.localdate() + timedelta(days=90)},
            )

        User = get_user_model()
        self.admin_a = User.objects.create_user(
            username="ext-admin-a", password="pw", role="admin", school=self.school_a,
        )
        self.admin_b = User.objects.create_user(
            username="ext-admin-b", password="pw", role="admin", school=self.school_b,
        )

        self.team_a = SportTeam.objects.create(
            school=self.school_a, name="Alpha First XI", sport="football",
        )
        self.team_b = SportTeam.objects.create(
            school=self.school_b, name="Beta First XI", sport="football",
        )

        self.category_a = BehaviorCategory.objects.create(
            school=self.school_a, name="Merit Award", type="Merit", default_points=5,
        )
        self.category_b = BehaviorCategory.objects.create(
            school=self.school_b, name="Beta Demerit", type="Demerit", default_points=-3,
        )
        self.student_a = Student.objects.create(
            school=self.school_a, student_id="A/900", name="Alpha Learner",
        )
        self.student_b = Student.objects.create(
            school=self.school_b, student_id="B/900", name="Beta Learner",
        )
        self.record_b = BehaviorRecord.objects.create(
            school=self.school_b, student=self.student_b, category=self.category_b,
            recorded_by=self.admin_b, points=-3, description="Beta private incident",
        )

        self.dorm_b = Dormitory.objects.create(
            school=self.school_b, name="Beta Kilimanjaro", gender="Boys",
        )

        self.link_a = SportsOrganisationSchoolLink.objects.select_related(
            "organisation").get(school=self.school_a)
        self.link_b = SportsOrganisationSchoolLink.objects.select_related(
            "organisation").get(school=self.school_b)
        self.client.force_login(self.admin_a)

    # ── Sports ───────────────────────────────────────────────────────────────

    def test_sports_team_of_another_school_is_not_reachable(self):
        own = self.client.get(
            reverse("module_sports:team_detail", args=[self.team_a.pk])
        )
        self.assertEqual(own.status_code, 200)

        foreign = self.client.get(
            reverse("module_sports:team_detail", args=[self.team_b.pk])
        )
        self.assertEqual(foreign.status_code, 404)

    def test_sports_team_list_excludes_other_schools(self):
        response = self.client.get(reverse("module_sports:teams"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Alpha First XI", body)
        self.assertNotIn("Beta First XI", body)

    # ── Discipline ───────────────────────────────────────────────────────────

    def test_behavior_record_of_another_school_is_not_reachable(self):
        record_a = self.BehaviorRecord.objects.create(
            school=self.school_a, student=self.student_a, category=self.category_a,
            recorded_by=self.admin_a, points=5, description="Alpha public merit",
        )
        own = self.client.get(
            reverse("module_discipline:record_detail", args=[record_a.pk])
        )
        self.assertEqual(own.status_code, 200)

        foreign = self.client.get(
            reverse("module_discipline:record_detail", args=[self.record_b.pk])
        )
        self.assertEqual(foreign.status_code, 404)

    def test_behavior_log_never_lists_another_schools_records(self):
        response = self.client.get(reverse("module_discipline:log"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Beta private incident", response.content.decode())

    # ── Accommodation ────────────────────────────────────────────────────────

    def test_dormitory_of_another_school_cannot_be_edited(self):
        response = self.client.post(
            reverse("module_accommodation:dorm_edit", args=[self.dorm_b.pk]),
            {"name": "Hijacked", "gender": "Boys"},
        )
        self.assertEqual(response.status_code, 404)
        self.dorm_b.refresh_from_db()
        self.assertEqual(self.dorm_b.name, "Beta Kilimanjaro")

    def test_bed_allocation_board_excludes_other_schools(self):
        response = self.client.get(reverse("module_accommodation:bed_allocations"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Beta Kilimanjaro", response.content.decode())

    # ── EduSport ─────────────────────────────────────────────────────────────

    def test_edusport_workspace_counts_only_the_callers_tenant(self):
        self.SportTeam.objects.create(
            school=self.school_a, name="Alpha Second XI", sport="football",
        )
        self.SportTeam.objects.create(
            school=self.school_b, name="Beta Lakeside XI", sport="football",
        )
        activate = self.client.post(reverse("edusport:activate"), {
            "school_code": self.school_a.code,
            "entry_code": self.school_a.ensure_import_secret(),
        })
        self.assertIn(activate.status_code, (200, 302))

        response = self.client.get(reverse("edusport:workspace"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["usage"]["teams"], 2)
        self.assertEqual(
            response.context["organisation"].pk, self.link_a.organisation_id,
        )

    def test_school_admin_cannot_open_another_tenants_platform_console(self):
        response = self.client.get(
            reverse("edusport:platform_org", args=[self.link_b.organisation_id])
        )
        self.assertNotEqual(response.status_code, 200)
