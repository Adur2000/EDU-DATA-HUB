"""Tests for the configurable multi-school grading engine.

Covers: engine calculation + boundary values, templates, validation,
activation/versioning, tenant isolation, permission gating, report-card
legend rendering, exports, analytics, and regression for schools without
a custom system (legacy CBC parity).
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from . import grading
from .models import (
    Exam,
    GradingRule,
    GradingSystem,
    Result,
    School,
    SchoolClass,
    Student,
    Subject,
    Term,
    User,
)

User = get_user_model()


class GradingTestBase(TestCase):
    """Shared fixtures: a school with an admin, teacher, and a student."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name="Grading Academy")
        cls.other_school = School.objects.create(name="Rival Academy")
        cls.admin = User.objects.create_user(
            username="gadmin", email="ga@s.test", password="x", role="admin"
        )
        cls.admin.school = cls.school
        cls.admin.save()
        # A post_save signal auto-creates the SchoolAdmin profile.
        cls.school_admin = cls.admin.schooladmin
        cls.other_admin = User.objects.create_user(
            username="radmin", email="ra@s.test", password="x", role="admin"
        )
        cls.other_admin.school = cls.other_school
        cls.other_admin.save()

        cls.klass = SchoolClass.objects.create(name="Grade 4", school=cls.school)
        cls.student = Student.objects.create(
            name="Test Kid", school=cls.school, student_class=cls.klass,
            student_id="STU/G/0001", gender="Male",
        )
        cls.subject = Subject.objects.create(name="Mathematics", school=cls.school)
        cls.term = Term.objects.create(name="Term 1", school=cls.school)
        cls.exam = Exam.objects.create(
            name="Opener", school=cls.school, term=cls.term, year=2026, max_score=100
        )


class EngineCalculationTests(GradingTestBase):
    """calculate_grade across the legacy fallback and a custom system."""

    def test_legacy_fallback_matches_cbc_boundaries(self):
        cases = {
            95: "EE1", 90: "EE1", 89.9: "EE2", 75: "EE2",
            74: "ME1", 58: "ME1", 57: "ME2", 41: "ME2",
            40: "AE1", 31: "AE1", 30: "AE2", 21: "AE2",
            20: "BE1", 11: "BE1", 10: "BE2", 0: "BE2",
        }
        for mark, expected in cases.items():
            self.assertEqual(
                grading.calculate_grade(mark)["grade_code"],
                expected,
                f"mark {mark}",
            )

    def test_invalid_marks_return_empty_grade(self):
        for bad in (None, "", "abc"):
            g = grading.calculate_grade(bad)
            self.assertEqual(g["grade_code"], "")
            self.assertEqual(g["points"], 0)
            self.assertEqual(g["status"], "")

    def test_custom_system_boundaries_and_ties(self):
        system = GradingSystem.objects.create(
            school=self.school, name="Letters", grading_type="percentage",
            max_mark=100, passing_mark=50, status="draft",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=80, max_mark=100,
            grade_code="A", points=12, remark="Excellent", is_pass=True,
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=50, max_mark=79,
            grade_code="B", points=8, remark="Good", is_pass=True,
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=49,
            grade_code="E", points=2, remark="Weak", is_pass=False,
        )
        self.assertEqual(grading.calculate_grade(100, grading_system=system)["grade_code"], "A")
        self.assertEqual(grading.calculate_grade(80, grading_system=system)["grade_code"], "A")
        self.assertEqual(grading.calculate_grade(79.9, grading_system=system)["grade_code"], "B")
        self.assertEqual(grading.calculate_grade(50, grading_system=system)["grade_code"], "B")
        self.assertEqual(grading.calculate_grade(49, grading_system=system)["grade_code"], "E")
        self.assertEqual(grading.calculate_grade(0, grading_system=system)["grade_code"], "E")
        # Decimal marks
        self.assertEqual(grading.calculate_grade(73.5, grading_system=system)["grade_code"], "B")
        # Full payload shape
        g = grading.calculate_grade(85, grading_system=system)
        self.assertEqual(g["grade_code"], "A")
        self.assertEqual(g["grade_name"], "A")
        self.assertEqual(g["points"], 12)
        self.assertEqual(g["status"], "Pass")

    def test_mark_outside_all_ranges_is_safe(self):
        system = GradingSystem.objects.create(
            school=self.school, name="Narrow", max_mark=50, passing_mark=25,
            status="draft",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=50,
            grade_code="X", points=1, is_pass=True,
        )
        g = grading.calculate_grade(75, grading_system=system)
        self.assertEqual(g["grade_code"], "")
        self.assertEqual(g["status"], "")

    def test_school_active_system_is_used(self):
        template = GradingSystem.objects.filter(school__isnull=True, name__contains="Percentage").first()
        system = grading.duplicate_for_school(template, self.school, self.admin)
        grading.activate_system(system, self.admin)
        g = grading.calculate_grade(92, school=self.school)
        self.assertEqual(g["grade_code"], "A")
        # The other school still uses legacy CBC
        self.assertEqual(
            grading.calculate_grade(92, school=self.other_school)["grade_code"], "EE1"
        )


class TemplateTests(GradingTestBase):
    def test_builtin_templates_exist(self):
        grading.ensure_builtin_templates()
        names = list(
            GradingSystem.objects.filter(school__isnull=True)
            .values_list("name", flat=True)
        )
        self.assertTrue(any("CBC" in n for n in names))
        self.assertTrue(any("Percentage" in n for n in names))
        self.assertTrue(any("Descriptor" in n for n in names))

    def test_duplicate_copies_rules_and_never_touches_template(self):
        template = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        before = list(template.rules.values_list("grade_code", flat=True))
        system = grading.duplicate_for_school(template, self.school, self.admin)
        self.assertEqual(system.school, self.school)
        self.assertEqual(system.status, "draft")
        self.assertEqual(system.based_on, template)
        self.assertEqual(
            list(system.rules.values_list("grade_code", flat=True)), before
        )
        # Template untouched
        self.assertEqual(
            list(template.rules.values_list("grade_code", flat=True)), before
        )
        self.assertEqual(template.status, "active")

    def test_cbc_template_matches_legacy_exactly(self):
        tpl = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        for mark in [0, 5, 10, 11, 20, 21, 30, 31, 40, 41, 57, 58, 74, 75, 89, 90, 100]:
            legacy = grading.calculate_grade(mark, None)
            via = grading.calculate_grade(mark, tpl)
            self.assertEqual(
                (legacy["grade_code"], legacy["points"]),
                (via["grade_code"], via["points"]),
                f"mark {mark}",
            )


class ValidationTests(GradingTestBase):
    def _system(self, **kw):
        defaults = dict(
            school=self.school, name="V", grading_type="percentage",
            max_mark=100, passing_mark=50, status="draft",
        )
        defaults.update(kw)
        return GradingSystem.objects.create(**defaults)

    def test_valid_system_passes(self):
        system = self._system()
        GradingRule.objects.create(
            grading_system=system, min_mark=50, max_mark=100,
            grade_code="P", points=6, is_pass=True,
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=49,
            grade_code="F", points=1, is_pass=False,
        )
        self.assertEqual(grading.validate_grading_system(system), [])

    def test_overlap_rejected(self):
        system = self._system()
        GradingRule.objects.create(
            grading_system=system, min_mark=80, max_mark=100, grade_code="A", points=6
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=70, max_mark=89, grade_code="B", points=4
        )
        errors = grading.validate_grading_system(system)
        self.assertTrue(any("overlaps" in e for e in errors))

    def test_min_greater_than_max_rejected(self):
        system = self._system()
        GradingRule.objects.create(
            grading_system=system, min_mark=90, max_mark=80, grade_code="A", points=6
        )
        errors = grading.validate_grading_system(system)
        self.assertTrue(any("greater than" in e for e in errors))

    def test_duplicate_codes_rejected(self):
        system = self._system()
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=40, grade_code="A", points=2
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=41, max_mark=100, grade_code="A", points=6
        )
        errors = grading.validate_grading_system(system)
        self.assertTrue(any("Duplicate grade code" in e for e in errors))

    def test_out_of_bounds_range_rejected(self):
        system = self._system(max_mark=100)
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=120, grade_code="A", points=6
        )
        errors = grading.validate_grading_system(system)
        self.assertTrue(any("exceeds the system maximum" in e for e in errors))

    def test_gap_above_zero_rejected(self):
        system = self._system()
        GradingRule.objects.create(
            grading_system=system, min_mark=10, max_mark=100, grade_code="A", points=6
        )
        errors = grading.validate_grading_system(system)
        self.assertTrue(any("starts at 0" in e for e in errors))

    def test_top_boundary_uncovered_rejected(self):
        system = self._system()
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=90, grade_code="A", points=6
        )
        errors = grading.validate_grading_system(system)
        self.assertTrue(any("covers the maximum mark" in e for e in errors))

    def test_passing_mark_above_max_rejected(self):
        system = self._system(passing_mark=120)
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=100, grade_code="A", points=6
        )
        errors = grading.validate_grading_system(system)
        self.assertTrue(any("cannot exceed" in e for e in errors))

    def test_activation_blocked_for_invalid(self):
        system = self._system()
        GradingRule.objects.create(
            grading_system=system, min_mark=80, max_mark=100, grade_code="A", points=6
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=70, max_mark=85, grade_code="B", points=4
        )
        with self.assertRaises(ValueError):
            grading.activate_system(system, self.admin)
        system.refresh_from_db()
        self.assertEqual(system.status, "draft")


class ActivationAndVersioningTests(GradingTestBase):
    def test_activate_archives_previous_active(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        first = grading.duplicate_for_school(t, self.school, self.admin)
        grading.activate_system(first, self.admin)
        second = grading.duplicate_for_school(t, self.school, self.admin, name="Second")
        grading.activate_system(second, self.admin)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, "archived")
        self.assertEqual(second.status, "active")
        # Exactly one active system
        self.assertEqual(
            GradingSystem.objects.filter(school=self.school, status="active").count(), 1
        )

    def test_template_cannot_be_activated_for_school(self):
        template = GradingSystem.objects.filter(school__isnull=True).first()
        with self.assertRaises(ValueError):
            grading.activate_system(template, self.admin)

    def test_new_version_preserves_active_and_results(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        system = grading.duplicate_for_school(t, self.school, self.admin)
        grading.activate_system(system, self.admin)

        result = Result.objects.create(
            student=self.student, subject=self.subject,
            exam=self.exam, marks=78, school=self.school,
            grading_system=system,
        )

        v2 = grading.create_new_version(system, self.admin)
        self.assertEqual(v2.version, 2)
        self.assertEqual(v2.status, "draft")
        self.assertEqual(v2.rules.count(), system.rules.count())
        system.refresh_from_db()
        self.assertEqual(system.status, "active")

        # Historical result still points at the version it was graded with
        result.refresh_from_db()
        self.assertEqual(result.grading_system, system)
        self.assertEqual(
            grading.grade_for_result(result)["grade_code"],
            grading.calculate_grade(78, grading_system=system)["grade_code"],
        )

    def test_activate_v2_archives_v1_but_history_stays(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        v1 = grading.duplicate_for_school(t, self.school, self.admin)
        grading.activate_system(v1, self.admin)
        result = Result.objects.create(
            student=self.student, subject=self.subject,
            exam=self.exam, marks=78, school=self.school,
            grading_system=v1,
        )
        v2 = grading.create_new_version(v1, self.admin)
        grading.activate_system(v2, self.admin)
        result.refresh_from_db()
        # The report still grades via v1 even though v1 is archived
        self.assertEqual(result.grading_system.status, "archived")
        self.assertEqual(result.grade_code, "EE2")  # 78 → EE2 on the CBC scale

    def test_unique_active_constraint(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        a = grading.duplicate_for_school(t, self.school, self.admin, name="A")
        b = grading.duplicate_for_school(t, self.school, self.admin, name="B")
        grading.activate_system(a, self.admin)
        from django.db import IntegrityError, transaction
        b.status = "active"
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                b.save()


class TenantIsolationTests(GradingTestBase):
    def _login(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_admin_cannot_open_other_schools_system(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        foreign = grading.duplicate_for_school(t, self.other_school, self.other_admin)
        client = self._login(self.admin)
        resp = client.get(reverse("grading_detail", args=[foreign.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_admin_cannot_edit_other_schools_system(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        foreign = grading.duplicate_for_school(t, self.other_school, self.other_admin)
        client = self._login(self.admin)
        resp = client.post(
            reverse("grading_rule_add", args=[foreign.pk]),
            data={"min_mark": 0, "max_mark": 10, "grade_code": "HACK", "points": 1},
        )
        self.assertIn(resp.status_code, (302, 404))
        if resp.status_code == 302:  # redirected with an error, not saved
            foreign.refresh_from_db()
            self.assertFalse(
                foreign.rules.filter(grade_code="HACK").exists()
            )

    def test_admin_cannot_activate_foreign_system(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        foreign = grading.duplicate_for_school(t, self.other_school, self.other_admin)
        client = self._login(self.admin)
        resp = client.post(reverse("grading_activate", args=[foreign.pk]))
        self.assertIn(resp.status_code, (302, 404))
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, "draft")

    def test_admin_cannot_edit_global_template(self):
        template = GradingSystem.objects.filter(school__isnull=True, name__contains="Percentage").first()
        client = self._login(self.admin)
        resp = client.post(
            reverse("grading_template_rule_add", args=[template.pk]),
            data={"min_mark": 0, "max_mark": 1, "grade_code": "HACK", "points": 0},
        )
        self.assertIn(resp.status_code, (302, 404))
        template.refresh_from_db()
        codes = list(template.rules.values_list("grade_code", flat=True))
        self.assertNotIn("HACK", codes)

    def test_school_systems_list_is_scoped(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        grading.duplicate_for_school(t, self.other_school, self.other_admin)
        client = self._login(self.admin)
        resp = client.get(reverse("grading_home"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Rival Academy")

    def test_duplicate_active_names_across_schools_allowed(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        mine = grading.duplicate_for_school(t, self.school, self.admin)
        theirs = grading.duplicate_for_school(t, self.other_school, self.other_admin)
        grading.activate_system(mine, self.admin)
        grading.activate_system(theirs, self.other_admin)
        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertEqual(mine.status, "active")
        self.assertEqual(theirs.status, "active")


class PermissionTests(GradingTestBase):
    def setUp(self):
        super().setUp()
        self.client = Client()

    def test_anonymous_redirected(self):
        resp = self.client.get(reverse("grading_home"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)

    def test_teacher_can_view_rules_but_not_configure(self):
        from .models import Teacher
        teacher_user = User.objects.create_user(
            username="gteach", email="gteach@s.test", password="x", role="teacher"
        )
        Teacher.objects.create(
            full_name="G Teach", email="gteach@s.test", school=self.school,
            user=teacher_user,
        )
        client = Client()
        client.force_login(teacher_user)
        resp = client.get(reverse("grading_rules_view"))
        self.assertEqual(resp.status_code, 200)
        # Configuration views are read-only for teachers: the home shows their
        # school's system but never config controls.
        resp = client.get(reverse("grading_home"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Use Template")
        self.assertNotContains(resp, "New Custom System")

    def test_teacher_cannot_activate(self):
        from .models import Teacher
        teacher_user = User.objects.create_user(
            username="gteach2", email="gteach2@s.test", password="x", role="teacher"
        )
        Teacher.objects.create(
            full_name="G Teach 2", email="gteach2@s.test", school=self.school,
            user=teacher_user,
        )
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="CBC").first()
        system = grading.duplicate_for_school(t, self.school, self.admin)
        client = Client()
        client.force_login(teacher_user)
        resp = client.post(reverse("grading_activate", args=[system.pk]))
        self.assertIn(resp.status_code, (302, 404))
        system.refresh_from_db()
        self.assertEqual(system.status, "draft")

    def test_superuser_manages_templates(self):
        superuser = User.objects.create_superuser(
            username="gceo", email="ceo@s.test", password="x"
        )
        template = GradingSystem.objects.filter(school__isnull=True, name__contains="Percentage").first()
        client = Client()
        client.force_login(superuser)
        resp = client.get(reverse("grading_template_edit", args=[template.pk]))
        self.assertEqual(resp.status_code, 200)
        resp = client.post(
            reverse("grading_template_rule_add", args=[template.pk]),
            data={
                "min_mark": 98, "max_mark": 99, "grade_code": "ZZ",
                "points": 9, "is_pass": "on",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(template.rules.filter(grade_code="ZZ").exists())
        # cleanup so the CBC parity fixture stays pristine for other tests
        template.rules.filter(grade_code="ZZ").delete()


class UIIntegrationTests(GradingTestBase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.admin)

    def _login_admin(self):
        pass

    def test_create_custom_system_flow(self):
        resp = self.client.post(reverse("grading_create"), data={
            "name": "My Letters", "description": "School-specific",
            "grading_type": "percentage", "max_mark": 100, "passing_mark": 50,
        })
        self.assertEqual(resp.status_code, 302)
        system = GradingSystem.objects.get(school=self.school, name="My Letters")
        self.assertEqual(system.status, "draft")
        self.assertEqual(system.created_by, self.admin)

    def test_use_template_creates_draft(self):
        template = GradingSystem.objects.filter(
            school__isnull=True, name__contains="Percentage"
        ).first()
        resp = self.client.post(reverse("grading_use_template", args=[template.pk]))
        self.assertEqual(resp.status_code, 302)
        system = GradingSystem.objects.get(school=self.school, name=template.name)
        self.assertEqual(system.status, "draft")
        self.assertEqual(system.rules.count(), template.rules.count())

    def test_draft_rule_add_edit_delete(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="Percentage").first()
        system = grading.duplicate_for_school(t, self.school, self.admin)
        rule = system.rules.first()
        # edit
        resp = self.client.post(
            reverse("grading_rule_edit", args=[system.pk, rule.pk]),
            data={
                "min_mark": 91, "max_mark": 100, "grade_code": "EE1",
                "grade_name": "Top", "points": 8, "remark": "Superb",
                "is_pass": "on", "display_order": 0, "color": "#123456",
            },
        )
        self.assertEqual(resp.status_code, 302)
        rule.refresh_from_db()
        self.assertEqual(rule.min_mark, Decimal("91"))
        self.assertEqual(rule.remark, "Superb")
        # delete
        resp = self.client.post(
            reverse("grading_rule_delete", args=[system.pk, rule.pk])
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(system.rules.filter(pk=rule.pk).exists())
        # add
        resp = self.client.post(
            reverse("grading_rule_add", args=[system.pk]),
            data={
                "min_mark": 0, "max_mark": 10, "grade_code": "NEW",
                "points": 1, "is_pass": "on", "display_order": 9,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(system.rules.filter(grade_code="NEW").exists())

    def test_rules_locked_once_active(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="Percentage").first()
        system = grading.duplicate_for_school(t, self.school, self.admin)
        grading.activate_system(system, self.admin)
        rule = system.rules.first()
        resp = self.client.post(
            reverse("grading_rule_edit", args=[system.pk, rule.pk]),
            data={
                "min_mark": 0, "max_mark": 1, "grade_code": "CHANGED",
                "points": 1, "is_pass": "on",
            },
        )
        self.assertEqual(resp.status_code, 302)
        rule.refresh_from_db()
        self.assertEqual(rule.grade_code, "A")  # unchanged (non-draft locked)

    def test_detail_shows_validation_errors_and_preview(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="Percentage").first()
        system = grading.duplicate_for_school(t, self.school, self.admin)
        system.rules.all().delete()
        GradingRule.objects.create(
            grading_system=system, min_mark=80, max_mark=100, grade_code="A", points=6
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=70, max_mark=85, grade_code="B", points=4
        )
        resp = self.client.get(
            reverse("grading_detail", args=[system.pk]) + "?preview_mark=84"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "overlaps")
        self.assertContains(resp, "B")  # preview graded the mark server-side

    def test_activation_button_disabled_when_invalid(self):
        t = GradingSystem.objects.filter(school__isnull=True, name__contains="Percentage").first()
        system = grading.duplicate_for_school(t, self.school, self.admin)
        system.rules.all().delete()  # empty = invalid
        resp = self.client.get(reverse("grading_detail", args=[system.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Cannot activate")

    def test_home_lists_templates_with_previews(self):
        resp = self.client.get(reverse("grading_home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Kenyan CBC")
        self.assertContains(resp, "Percentage / Letter Grades")

    def test_school_dashboard_links_grading(self):
        resp = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse("grading_home"))


class ReportCardIntegrationTests(GradingTestBase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.admin)
        self.result = Result.objects.create(
            student=self.student, subject=self.subject,
            exam=self.exam, marks=78, school=self.school,
        )

    def _report_url(self):
        return (
            reverse("student_report")
            + f"?student_id={self.student.pk}&exam_id={self.exam.pk}"
        )

    def test_report_renders_with_legacy_legend(self):
        resp = self.client.get(self._report_url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "ME1")
        self.assertContains(resp, "GRADING SYSTEM")  # legend section present
        # Hardcoded tiles are gone; legend comes from the engine
        self.assertContains(resp, "90")  # range from legend

    def test_report_uses_custom_system_and_shows_its_legend(self):
        system = GradingSystem.objects.create(
            school=self.school, name="Letters", grading_type="percentage",
            max_mark=100, passing_mark=50, status="draft",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=70, max_mark=100,
            grade_code="A", grade_name="Distinction", points=12,
            remark="Excellent", is_pass=True, color="#0ea5e9",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=69,
            grade_code="C", grade_name="Pass", points=6,
            remark="Average", is_pass=True, color="#f59e0b",
        )
        grading.activate_system(system, self.admin)

        self.result.grading_system = system
        self.result.save()

        resp = self.client.get(self._report_url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Distinction")
        self.assertContains(resp, "Letters")
        self.assertNotContains(resp, "ME1")  # old scale not shown anywhere

    def test_excel_export_uses_active_system(self):
        system = GradingSystem.objects.create(
            school=self.school, name="Letters", grading_type="percentage",
            max_mark=100, passing_mark=50, status="draft",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=70, max_mark=100, grade_code="A", points=12
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=69, grade_code="C", points=6
        )
        grading.activate_system(system, self.admin)

        from .report_exports import _collect_academic
        title, headers, rows, extra = _collect_academic(self.school, self.exam)
        # The PL column for Mathematics should show "A" (78 ≥ 70), not "ME1"
        row = rows[0]
        pl_index = headers.index("PL Mathematics")
        self.assertEqual(row[pl_index], "A")


class DistributionTests(GradingTestBase):
    def test_distribution_counts_and_colors(self):
        system = GradingSystem.objects.create(
            school=self.school, name="Letters", grading_type="percentage",
            max_mark=100, passing_mark=50, status="draft",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=50, max_mark=100,
            grade_code="P", points=6, is_pass=True, color="#0ea5e9",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=49,
            grade_code="F", points=1, is_pass=False, color="#dc2626",
        )
        marks = [80, 90, 30, 40]
        dist = grading.grade_distribution(
            [type("R", (), {"marks": m, "grading_system": system})() for m in marks],
            grading_system=system,
        )
        by_code = {d["code"]: d for d in dist}
        self.assertEqual(by_code["P"]["count"], 2)
        self.assertEqual(by_code["F"]["count"], 2)
        self.assertEqual(by_code["P"]["color"], "#0ea5e9")
        self.assertEqual(by_code["P"]["pct"], 50.0)

    def test_legacy_distribution(self):
        marks = [95, 80, 45, 10]
        results = [
            type("R", (), {"marks": m, "grading_system": None})() for m in marks
        ]
        dist = grading.grade_distribution(results)
        by_code = {d["code"]: d for d in dist}
        self.assertEqual(by_code["EE1"]["count"], 1)
        self.assertEqual(by_code["EE2"]["count"], 1)
        self.assertEqual(by_code["ME2"]["count"], 1)
        self.assertEqual(by_code["BE2"]["count"], 1)


class AnalyticsIntegrationTests(GradingTestBase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.admin)
        Result.objects.create(
            student=self.student, subject=self.subject,
            exam=self.exam, marks=82, school=self.school,
        )

    def test_analytics_page_renders_with_grading_context(self):
        resp = self.client.get(reverse("analytics_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("grading_legend", resp.context)
        self.assertIn("grading_rules", resp.context)

    def test_analytics_uses_custom_system(self):
        system = GradingSystem.objects.create(
            school=self.school, name="Letters", grading_type="percentage",
            max_mark=100, passing_mark=50, status="draft",
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=80, max_mark=100, grade_code="A", points=12
        )
        GradingRule.objects.create(
            grading_system=system, min_mark=0, max_mark=79, grade_code="C", points=6
        )
        grading.activate_system(system, self.admin)
        resp = self.client.get(reverse("analytics_dashboard"))
        self.assertEqual(resp.status_code, 200)
        # Trend level for avg 82 should be "A" under the custom system
        trend = resp.context["trend"]
        self.assertTrue(trend)
        self.assertEqual(trend[0]["level"], "A")
