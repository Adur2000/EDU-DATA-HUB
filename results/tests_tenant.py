"""Gate 2 — resolver, context switch and school-id bypass tests.

Runs against the migrated test database. Covers spec §5.2 (single resolver,
no browser-supplied school id), §5.3 (POST-only switch, re-validation) and
§5.5 (per-organisation kill switch), plus a ratchet that walks every URL
pattern and fails when a new module reads school data without delegating to
``results.tenant``.
"""
import inspect
import json
from datetime import date, timedelta
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import get_resolver
from django.utils import timezone

from results import tenant
from results.models import (
    AuditLog,
    Organisation,
    OrganisationMembership,
    OrganisationMembershipSchool,
    School,
    SchoolAdmin,
    SchoolSubscription,
    Student,
    User,
)


def make_school(name, **kwargs):
    return School.objects.create(name=name, code=f"S{School.objects.count() + 1:04d}", **kwargs)


def make_user(username, school=None, role="teacher"):
    user = User.objects.create_user(username=username, password="test-pass-123")
    user.role = role
    user.school = school
    user.save(update_fields=["role", "school"])
    return user


def make_subscription(school):
    """Ensure a valid subscription (the app creates a trial on school save)."""
    subscription, _ = SchoolSubscription.objects.get_or_create(school=school)
    subscription.plan_type = "paid"
    subscription.is_active = True
    subscription.start_date = date.today()
    subscription.end_date = date.today() + timedelta(days=30)
    subscription.save()
    return subscription


def make_org(name="Janeiro Group", reference="JJEG-1", enabled=True):
    return Organisation.objects.create(
        name=name, reference=reference, status="active",
        group_features_enabled=enabled,
    )


class ResolverSemanticsTests(TestCase):
    """The one resolver keeps every legacy helper's exact behaviour."""

    def setUp(self):
        self.school = make_school("Alpha")
        self.other = make_school("Beta")

    def test_school_admin_profile_resolves(self):
        admin = make_user("alpha-admin", role="admin")
        SchoolAdmin.objects.create(user=admin, school=self.school)
        self.assertEqual(
            tenant.resolve_user_school(admin).pk, self.school.pk)

    def test_direct_school_fk_resolves(self):
        staff = make_user("alpha-staff", school=self.school, role="staff")
        self.assertEqual(tenant.user_school_only(staff).pk, self.school.pk)

    def test_student_profile_is_resolvable_by_canonical(self):
        student_user = make_user("learner", role="student")
        Student.objects.create(
            school=self.school, student_id="A-001", name="Learner",
            user=student_user)
        self.assertEqual(
            tenant.resolve_user_school(student_user).pk, self.school.pk)

    def test_legacy_views_helper_still_skips_students(self):
        from results.views import get_school
        student_user = make_user("learner2", role="student")
        Student.objects.create(
            school=self.school, student_id="A-002", name="Learner 2",
            user=student_user)
        self.assertIsNone(get_school(student_user))

    def test_superuser_legacy_school_helper_keeps_first_school_fallback(self):
        from results.utils.school import get_school
        root = User.objects.create_superuser(
            username="root", password="test-pass-123", email="root@x.test")
        self.assertEqual(get_school(root).pk, School.objects.order_by("pk").first().pk)

    def test_staff_helper_is_user_school_only(self):
        staff = make_user("alpha-staff2", school=self.school, role="staff")
        self.assertEqual(tenant.user_school_only(staff).pk, self.school.pk)
        # Control Tower (no school) resolves to None, never to a tenant.
        ceo = make_user("ct-ceo", role="ceo")
        self.assertIsNone(tenant.user_school_only(ceo))


class ActingContextTests(TestCase):
    def setUp(self):
        self.school = make_school("Alpha")
        self.other = make_school("Beta")
        self.org = make_org()
        self.other_org = make_org(name="Other Group", reference="OTH-1")
        self.school.organisation = self.org
        self.school.save(update_fields=["organisation"])
        self.director = make_user("director", role="staff")
        OrganisationMembership.objects.create(
            organisation=self.org, user=self.director, role="director",
            status="active", school_scope="all")
        make_subscription(self.school)

    def test_standalone_user_is_standalone(self):
        staff = make_user("plain-staff", school=self.school, role="staff")
        self.client.force_login(staff)
        response = self.client.get("/dashboard/")
        # The context is attached for every request.
        self.assertEqual(response.wsgi_request.acting_context.mode, "standalone")
        self.assertEqual(response.wsgi_request.active_school.pk, self.school.pk)

    def test_group_member_without_selection_has_no_active_school(self):
        self.client.force_login(self.director)
        response = self.client.get("/group/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.wsgi_request.acting_context.mode, "group")
        self.assertIsNone(response.wsgi_request.active_school)

    def test_switch_is_post_only_and_records_audit(self):
        self.client.force_login(self.director)
        self.assertEqual(
            self.client.get(f"/group/switch/{self.school.pk}/").status_code, 405)
        response = self.client.post(f"/group/switch/{self.school.pk}/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session[tenant.SESSION_SCHOOL_KEY], self.school.pk)
        self.assertTrue(
            AuditLog.objects.filter(action_type="context_switch",
                                    school=self.school,
                                    organisation=self.org).exists())

    def test_foreign_school_switch_is_refused(self):
        self.client.force_login(self.director)
        with self.assertRaises(PermissionDenied):
            tenant.switch_school(self._request(), self.other)

    def test_org_kill_switch_drops_group_context(self):
        self.org.group_features_enabled = False
        self.org.save(update_fields=["group_features_enabled"])
        self.client.force_login(self.director)
        response = self.client.get("/group/")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.wsgi_request.acting_context.mode, "standalone")

    def test_selected_scope_restricts_schools(self):
        membership = OrganisationMembership.objects.get(user=self.director)
        membership.school_scope = "selected"
        membership.save(update_fields=["school_scope"])
        OrganisationMembershipSchool.objects.create(
            membership=membership, school=self.school)
        self.client.force_login(self.director)
        self.assertEqual(
            self.client.get(f"/group/school/{self.school.pk}/").status_code, 200)
        self.assertEqual(
            self.client.get(f"/group/school/{self.other.pk}/").status_code, 403)

    def test_revoked_membership_clears_a_stored_selection(self):
        self.client.force_login(self.director)
        self.client.post(f"/group/switch/{self.school.pk}/")
        membership = OrganisationMembership.objects.get(user=self.director)
        membership.status = "revoked"
        membership.save(update_fields=["status"])
        self.client.get("/group/")
        self.assertNotIn(tenant.SESSION_SCHOOL_KEY, self.client.session)

    def test_read_only_group_role_cannot_write(self):
        # Release 2: the Director preset writes; a plain member stays read-only.
        viewer = make_user("viewer", role="staff")
        OrganisationMembership.objects.create(
            organisation=self.org, user=viewer, role="member",
            status="active", school_scope="all")
        self.client.force_login(viewer)
        self.client.post(f"/group/switch/{self.school.pk}/")
        request = self.client.get("/login/").wsgi_request
        request.user = viewer
        request.session = self.client.session
        with self.assertRaises(PermissionDenied):
            tenant.require_writable_school(request)

    def test_director_preset_may_write(self):
        self.client.force_login(self.director)
        self.client.post(f"/group/switch/{self.school.pk}/")
        request = self.client.get("/login/").wsgi_request
        request.user = self.director
        request.session = self.client.session
        self.assertEqual(
            tenant.require_writable_school(request).pk, self.school.pk)

    def test_standalone_school_sees_no_group_navigation(self):
        staff = make_user("plain-staff2", school=self.school, role="admin")
        self.client.force_login(staff)
        # A standalone user gets a hard 403, never an empty group shell.
        self.assertEqual(self.client.get("/group/").status_code, 403)

    # -- helpers ---------------------------------------------------------
    def _request(self):
        request = self.client.get("/login/").wsgi_request
        request.user = self.director
        request.session = self.client.session
        return request


class SchoolIdBypassTests(TestCase):
    """A browser-supplied school id must never cross a tenant boundary."""

    def setUp(self):
        self.school = make_school("Alpha")
        self.other = make_school("Beta")
        make_subscription(self.school)
        self.user = make_user("alpha-admin", school=self.school, role="admin")

    def _request(self, data=None):
        request = self.client.post("/login/", data or {}).wsgi_request
        request.user = self.user
        request.session = self.client.session
        return request

    def test_school_user_is_pinned_to_own_school_ignoring_post_id(self):
        resolved = tenant.resolve_request_school(
            self._request({"school_id": self.other.pk}), self.other.pk)
        self.assertEqual(resolved.pk, self.school.pk)

    def test_school_less_non_control_tower_is_denied(self):
        ghost = make_user("ghost", role="staff")
        request = self._request({"school_id": self.other.pk})
        request.user = ghost
        with self.assertRaises(PermissionDenied):
            tenant.resolve_request_school(request, self.other.pk)

    def test_control_tower_explicit_id_is_validated(self):
        ceo = make_user("ct", role="ceo")
        request = self._request({"school_id": self.other.pk})
        request.user = ceo
        self.assertEqual(
            tenant.resolve_request_school(request, self.other.pk).pk,
            self.other.pk,
        )
        with self.assertRaises(PermissionDenied):
            tenant.resolve_request_school(request, "not-an-id")

    def test_unknown_school_id_is_404_for_control_tower(self):
        from django.http import Http404
        ceo = make_user("ct2", role="ceo")
        request = self._request()
        request.user = ceo
        with self.assertRaises(Http404):
            tenant.resolve_request_school(request, 999999)


class HealthConsentBypassTests(TestCase):
    """Integration: the health consent write no longer trusts POST school_id."""

    def setUp(self):
        self.school = make_school("Alpha")
        self.other = make_school("Beta")
        make_subscription(self.school)
        self.user = make_user("health-admin", school=self.school, role="admin")

    def test_consent_add_ignores_a_foreign_school_id(self):
        from modules.health.models import ConsentForm
        student = Student.objects.create(
            school=self.school, student_id="A-100", name="Learner")
        self.client.force_login(self.user)
        self.client.post("/modules/health/consent/add/", {
            "school_id": self.other.pk,
            "student_id": student.pk,
            "form_type": "medical",
            "date_signed": date.today().isoformat(),
            "signed_by": "Parent",
            "relationship": "Mother",
        })
        self.assertFalse(ConsentForm.objects.filter(school=self.other).exists())
        self.assertTrue(ConsentForm.objects.filter(school=self.school).exists())

    def test_school_less_user_cannot_post_a_consent(self):
        from modules.health.models import ConsentForm
        ghost = make_user("ghost-health", role="staff")
        self.client.force_login(ghost)
        response = self.client.post("/modules/health/consent/add/", {
            "school_id": self.other.pk,
            "form_type": "medical",
            "date_signed": date.today().isoformat(),
        })
        self.assertIn(response.status_code, (403, 302))
        self.assertFalse(ConsentForm.objects.filter(school=self.other).exists())


class UrlResolverRatchetTests(TestCase):
    """Walk every URL pattern and flag modules bypassing the resolver (spec 5.2)."""

    BASELINE_PATH = Path(__file__).resolve().parent.parent / "docs" / "tenant-resolver-baseline.json"

    #: Source markers that mean "this module decides a school itself".
    SCHOOL_MARKERS = ("user.school", "request.user.school", ".filter(school",
                      "school_id=", "school=request")
    RESOLVER_MARKERS = ("results.tenant", "from .tenant", "tenant.user_school_only",
                        "tenant.resolve_user_school", "tenant.active_school")

    def _iter_callbacks(self):
        seen = set()

        def walk(patterns):
            for pattern in patterns:
                if hasattr(pattern, "url_patterns"):
                    yield from walk(pattern.url_patterns)
                else:
                    callback = getattr(pattern, "callback", None)
                    if callback is not None and id(callback) not in seen:
                        seen.add(id(callback))
                        yield callback

        yield from walk(get_resolver().url_patterns)

    def _offenders(self):
        offenders = set()
        for callback in self._iter_callbacks():
            target = getattr(callback, "view_class", None) or callback
            module = inspect.getmodule(target)
            if module is None:
                continue
            name = getattr(module, "__name__", "")
            if not (name.startswith("results") or name.startswith("modules")
                    or name.startswith("website")):
                continue
            try:
                source = inspect.getsource(module)
            except (OSError, TypeError):
                continue
            if any(marker in source for marker in self.SCHOOL_MARKERS) and not any(
                    marker in source for marker in self.RESOLVER_MARKERS):
                offenders.add(name)
        return offenders

    def test_no_new_module_bypasses_the_resolver(self):
        baseline = set(json.loads(self.BASELINE_PATH.read_text())) \
            if self.BASELINE_PATH.exists() else set()
        offenders = self._offenders()
        new_offenders = sorted(offenders - baseline)
        self.assertEqual(
            new_offenders, [],
            "These modules read school data without delegating to "
            "results.tenant. Add them to the resolver (or to the documented "
            f"baseline): {new_offenders}",
        )


class ControlTowerOrganisationTests(TestCase):
    """Create → attach → kill switch → detach, through the real screens."""

    def setUp(self):
        self.ceo = User.objects.create_superuser(
            username="ct-owner", password="test-pass-123", email="ct@x.test")
        self.school = make_school("Alpha")
        self.client.force_login(self.ceo)

    def test_list_and_create_render(self):
        self.assertEqual(
            self.client.get("/control-tower/organisations/").status_code, 200)
        response = self.client.post("/control-tower/organisations/new/", {
            "name": "Janeiro Group",
            "reference": "JJEG-1",
            "org_type": "school_group",
        })
        self.assertEqual(response.status_code, 302)
        organisation = Organisation.objects.get(reference="JJEG-1")
        self.assertEqual(
            self.client.get(f"/control-tower/organisations/{organisation.pk}/").status_code,
            200,
        )

    def test_attach_school_and_toggle_kill_switch(self):
        organisation = make_org()
        self.client.post(
            f"/control-tower/organisations/{organisation.pk}/attach/",
            {"school_id": self.school.pk},
        )
        self.school.refresh_from_db()
        self.assertEqual(self.school.organisation_id, organisation.pk)

        self.client.post(
            f"/control-tower/organisations/{organisation.pk}/features/")
        organisation.refresh_from_db()
        self.assertFalse(organisation.group_features_enabled)

        self.client.post(
            f"/control-tower/organisations/{organisation.pk}/features/")
        organisation.refresh_from_db()
        self.assertTrue(organisation.group_features_enabled)

    def test_detach_returns_school_to_standalone(self):
        organisation = make_org()
        self.school.organisation = organisation
        self.school.save(update_fields=["organisation"])
        self.client.post(
            f"/control-tower/organisations/{organisation.pk}/detach/{self.school.pk}/")
        self.school.refresh_from_db()
        self.assertIsNone(self.school.organisation_id)

    def test_member_add_grants_a_read_only_group_role(self):
        organisation = make_org()
        director = make_user("director-ct", role="staff")
        self.client.post(
            f"/control-tower/organisations/{organisation.pk}/members/add/",
            {"username": director.username, "role": "director",
             "school_scope": "all"},
        )
        membership = OrganisationMembership.objects.get(
            organisation=organisation, user=director)
        self.assertEqual(membership.role, "director")
        self.assertIn(tenant.CAP_WRITE_SCHOOL,
                      tenant.ROLE_CAPABILITIES["director"])
        self.assertNotIn(tenant.CAP_WRITE_SCHOOL,
                         tenant.ROLE_CAPABILITIES["member"])

    def test_non_control_tower_cannot_open_group_management(self):
        outsider = make_user("outsider", school=self.school, role="admin")
        self.client.force_login(outsider)
        response = self.client.get("/control-tower/organisations/")
        self.assertIn(response.status_code, (302, 403))
