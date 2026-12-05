"""Release 3 (Gate 4) tests — templates, board pack, benchmarks, dashboards.

Covers spec §9 plus the user's "reuse the school dashboards for the group"
requirement: template capture/preview/push with overrides and a log, the
consolidated PDF/Excel board pack, benchmarks limited to the group's own
schools, the Control Tower health page, and the store / kitchen / academics
group dashboards with their capability and tenant boundaries.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import resolve, reverse
from django.utils import timezone

from results import group_reports, group_templates, snapshots, tenant
from results.models import (
    AuditLog,
    FeeStructure,
    GradingRule,
    GradingSystem,
    GroupTemplate,
    GroupTemplatePush,
    Organisation,
    OrganisationMembership,
    SchoolClass,
    SchoolKpiSnapshot,
    SchoolTemplateOverride,
    StoreItem,
    Student,
)
from results.tests_tenant import make_org, make_school, make_user


def membership(org, user, role="director", scope="all"):
    return OrganisationMembership.objects.create(
        organisation=org, user=user, role=role, status="active",
        school_scope=scope)


def link(org, *schools):
    for school in schools:
        school.organisation = org
        school.save(update_fields=["organisation"])


def with_class(school, name="Grade 1"):
    return SchoolClass.objects.create(school=school, name=name)


class TemplatePushTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.source = make_school("Source")
        self.target = make_school("Target")
        link(self.org, self.source, self.target)
        self.source_class = with_class(self.source, "Grade 1")
        self.target_class = with_class(self.target, "Grade 1")
        FeeStructure.objects.create(
            school=self.source, student_class=self.source_class,
            academic_year=2026, term="Term 1",
            tuition_day_scholar=Decimal("15000"),
            tuition_boarding=Decimal("25000"))
        self.template = GroupTemplate.objects.create(
            organisation=self.org, kind="fee_structure", name="2026 Fees",
            source_school=self.source,
            payload=group_templates.capture_from_school(
                "fee_structure", self.source))
        self.director = make_user("director", role="staff")
        membership(self.org, self.director)

    def test_capture_reads_the_schools_own_configuration(self):
        payload = group_templates.capture_from_school(
            "fee_structure", self.source)
        self.assertEqual(len(payload["rows"]), 1)
        self.assertEqual(payload["rows"][0]["class"], "Grade 1")
        self.assertEqual(payload["rows"][0]["tuition_day_scholar"], "15000.00")

    def test_diff_and_preview_write_nothing(self):
        rows = group_templates.diff(
            "fee_structure", self.target, self.template.payload)
        self.assertTrue(rows)
        self.assertEqual(group_templates.summarise(rows)["new"], 3)
        self.assertFalse(FeeStructure.objects.filter(school=self.target).exists())
        self.assertFalse(GroupTemplatePush.objects.exists())

    def test_apply_creates_the_target_rows_and_logs_the_push(self):
        outcome = group_templates.apply_template(
            self.template, self.target, user=self.director)
        self.assertEqual(outcome["result"], "applied")
        fee = FeeStructure.objects.get(school=self.target, academic_year=2026)
        self.assertEqual(fee.tuition_day_scholar, Decimal("15000.00"))
        push = GroupTemplatePush.objects.get(template=self.template)
        self.assertEqual(push.school, self.target)
        self.assertEqual(push.result, "applied")
        self.assertEqual(push.mode, "apply")

    def test_school_override_blocks_a_second_push_unless_confirmed(self):
        group_templates.apply_template(self.template, self.target)
        FeeStructure.objects.filter(school=self.target).update(
            tuition_day_scholar=Decimal("999.00"))
        skipped = group_templates.apply_template(self.template, self.target)
        self.assertEqual(skipped["result"], "skipped")
        self.assertEqual(
            FeeStructure.objects.get(school=self.target).tuition_day_scholar,
            Decimal("999.00"))
        forced = group_templates.apply_template(
            self.template, self.target, overwrite=True)
        self.assertEqual(forced["result"], "applied")
        self.assertEqual(
            FeeStructure.objects.get(school=self.target).tuition_day_scholar,
            Decimal("15000.00"))

    def test_a_missing_class_fails_without_partial_writes(self):
        FeeStructure.objects.all().delete()
        with_class(self.source, "Grade 9")
        GroupTemplate.objects.filter(pk=self.template.pk).update(
            payload={"rows": [
                {"class": "Grade 9", "academic_year": 2026, "term": "Term 1",
                 "tuition_day_scholar": "1", "tuition_boarding": "1",
                 "tuition_weekly_boarding": "1"},
                {"class": "Ghost", "academic_year": 2026, "term": "Term 1",
                 "tuition_day_scholar": "1", "tuition_boarding": "1",
                 "tuition_weekly_boarding": "1"},
            ]})
        self.template.refresh_from_db()
        outcome = group_templates.apply_template(self.template, self.target)
        self.assertEqual(outcome["result"], "failed")
        self.assertFalse(FeeStructure.objects.filter(school=self.target).exists())
        self.assertEqual(
            GroupTemplatePush.objects.get(template=self.template).result,
            "failed")

    def test_grading_scale_is_pushed_as_a_school_owned_system(self):
        template = GroupTemplate.objects.create(
            organisation=self.org, kind="grading_scale", name="A–E",
            payload={
                "name": "A–E", "grading_type": "percentage",
                "max_mark": 100, "passing_mark": 50,
                "rules": [
                    {"min_mark": "0", "max_mark": "49", "grade_code": "E",
                     "is_pass": False},
                    {"min_mark": "50", "max_mark": "100", "grade_code": "A",
                     "is_pass": True},
                ],
            })
        outcome = group_templates.apply_template(
            template, self.target, user=self.director, activate_grading=True)
        self.assertEqual(outcome["result"], "applied")
        system = GradingSystem.objects.get(school=self.target, name="A–E")
        self.assertEqual(system.status, "active")
        self.assertEqual(GradingRule.objects.filter(grading_system=system).count(), 2)

    def test_academic_calendar_push_writes_weeks(self):
        from modules.curriculum.models import AcademicCalendar, AcademicWeek

        template = GroupTemplate.objects.create(
            organisation=self.org, kind="academic_calendar", name="2026 Calendar",
            payload={
                "title": "Term 1 2026",
                "start_date": "2026-01-05", "end_date": "2026-02-01",
                "weeks": [
                    {"number": 1, "start_date": "2026-01-05",
                     "end_date": "2026-01-09", "label": "Week 1"},
                    {"number": 2, "start_date": "2026-01-12",
                     "end_date": "2026-01-16", "label": "Half term",
                     "break_kind": "half_term"},
                ],
            })
        outcome = group_templates.apply_template(template, self.target)
        self.assertEqual(outcome["result"], "applied")
        calendar = AcademicCalendar.objects.get(
            school=self.target, title="Term 1 2026")
        self.assertEqual(AcademicWeek.objects.filter(calendar=calendar).count(), 2)

    def test_report_card_template_stores_school_settings(self):
        template = GroupTemplate.objects.create(
            organisation=self.org, kind="report_card", name="Branded",
            payload={"header_title": "Target Academy",
                     "footer_note": "Powered by the group",
                     "show_logo": True, "pass_mark": 40,
                     "comment_bank": ["Well done"]})
        group_templates.apply_template(template, self.target)
        settings = group_templates.report_card_settings(self.target)
        self.assertEqual(settings["footer_note"], "Powered by the group")
        self.assertEqual(settings["pass_mark"], 40)
        self.assertTrue(
            SchoolTemplateOverride.objects.filter(
                school=self.target, kind="report_card").exists())

    def test_push_page_requires_confirmation_and_director_role(self):
        self.client.force_login(self.director)
        url = f"/group/templates/{self.template.pk}/"
        response = self.client.post(url, {"school_ids": [self.target.pk]})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(FeeStructure.objects.filter(school=self.target).exists())

        response = self.client.post(url, {
            "school_ids": [self.target.pk], "confirm": "yes"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(FeeStructure.objects.filter(school=self.target).exists())

        finance = make_user("finance", role="staff")
        membership(self.org, finance, "finance")
        self.client.force_login(finance)
        self.assertEqual(self.client.get("/group/templates/").status_code, 403)

    def test_another_organisations_template_is_not_reachable(self):
        other_org = make_org("Other Group", "ORG-2")
        outsider = make_user("outsider", role="staff")
        membership(other_org, outsider)
        self.client.force_login(outsider)
        response = self.client.get(f"/group/templates/{self.template.pk}/")
        self.assertEqual(response.status_code, 404)


class BoardPackTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.a = make_school("Alpha")
        self.b = make_school("Beta")
        link(self.org, self.a, self.b)
        for index, school in enumerate((self.a, self.b)):
            Student.objects.create(
                school=school, student_id=f"S{index}", name=f"Learner {index}")
        snapshots.write_snapshots(date.today(), [self.a, self.b])
        self.director = make_user("director", role="staff")
        membership(self.org, self.director)

    def test_board_pack_pdf_and_excel_download(self):
        self.client.force_login(self.director)
        pdf = self.client.get("/group/board-pack/?format=pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertEqual(pdf["Cache-Control"], "private, no-store")
        self.assertTrue(pdf.content.startswith(b"%PDF"))

        excel = self.client.get("/group/board-pack/?format=xlsx")
        self.assertEqual(excel.status_code, 200)
        self.assertIn("spreadsheetml", excel["Content-Type"])
        self.assertTrue(excel.content.startswith(b"PK"))

    def test_board_pack_totals_equal_the_schools(self):
        pack = group_reports.build_board_pack(
            self.org, [self.a, self.b], user=self.director)
        self.assertEqual(pack["totals"]["students"], 2)
        self.assertEqual(
            pack["totals"]["students"],
            sum(row["students"] for row in pack["rows"]))
        self.assertEqual(pack["as_of"], date.today())

    def test_reading_roles_cannot_open_the_board_pack(self):
        member = make_user("member", role="staff")
        membership(self.org, member, "member")
        self.client.force_login(member)
        self.assertEqual(self.client.get("/group/board-pack/").status_code, 403)


class BenchmarkTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.a = make_school("Alpha")
        self.b = make_school("Beta")
        link(self.org, self.a, self.b)
        self.outsider_school = make_school("Outside")
        other = make_org("Other", "ORG-9")
        link(other, self.outsider_school)
        SchoolKpiSnapshot.objects.create(
            school=self.a, date=date.today(),
            metrics={"students": 10, "fees_billed": "1000", "fees_collected": "900",
                     "attendance_rate": 90.0, "mean_score": 70.0})
        SchoolKpiSnapshot.objects.create(
            school=self.b, date=date.today(),
            metrics={"students": 20, "fees_billed": "1000", "fees_collected": "500",
                     "attendance_rate": 80.0, "mean_score": 60.0})
        SchoolKpiSnapshot.objects.create(
            school=self.outsider_school, date=date.today(),
            metrics={"students": 99, "attendance_rate": 10.0})
        self.director = make_user("director", role="staff")
        membership(self.org, self.director)

    def test_benchmarks_include_only_the_groups_own_schools(self):
        card = group_reports.benchmark_scorecard([self.a, self.b])
        self.assertEqual(len(card["rows"]), 2)
        names = {row["school"].name for row in card["rows"]}
        self.assertNotIn("Outside", names)

    def test_ranks_follow_the_direction(self):
        card = group_reports.benchmark_scorecard([self.a, self.b])
        by_name = {row["school"].name: row for row in card["rows"]}
        self.assertEqual(by_name["Alpha"]["ranks"]["attendance_rate"], 1)
        self.assertEqual(by_name["Beta"]["ranks"]["attendance_rate"], 2)
        self.assertEqual(by_name["Alpha"]["ranks"]["collection_rate"], 1)

    def test_benchmark_page_loads_for_a_group_member(self):
        self.client.force_login(self.director)
        response = self.client.get("/group/benchmarks/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["rows"]), 2)


class GroupDashboardTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link(self.org, self.school)
        StoreItem.objects.create(
            school=self.school, name="Maize", category="kitchen",
            quantity=Decimal("10"), reorder_level=Decimal("12"),
            unit_value=Decimal("100"))
        self.director = make_user("director", role="staff")
        membership(self.org, self.director)

    def test_store_dashboard_totals_come_from_school_records(self):
        self.client.force_login(self.director)
        response = self.client.get("/group/store/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["totals"]["items"], 1)
        self.assertEqual(response.context["totals"]["low_stock"], 1)
        self.assertEqual(
            response.context["totals"]["stock_value"], Decimal("1000.00"))

    def test_store_role_sees_store_but_not_finance(self):
        store = make_user("store", role="staff")
        membership(self.org, store, "store")
        self.client.force_login(store)
        self.assertEqual(self.client.get("/group/store/").status_code, 200)
        self.assertEqual(self.client.get("/group/finance/").status_code, 403)
        self.assertEqual(self.client.get("/group/catering/").status_code, 403)

    def test_catering_role_sees_kitchen_but_not_hr(self):
        chef = make_user("chef", role="staff")
        membership(self.org, chef, "catering")
        self.client.force_login(chef)
        self.assertEqual(self.client.get("/group/catering/").status_code, 200)
        self.assertEqual(self.client.get("/group/hr/").status_code, 403)
        self.assertEqual(self.client.get("/group/store/").status_code, 403)

    def test_academics_page_matches_the_schools_values(self):
        Student.objects.create(school=self.school, student_id="A1", name="One")
        snapshots.write_snapshots(date.today(), [self.school])
        self.client.force_login(self.director)
        response = self.client.get("/group/academics/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["totals"]["students"], 1)

    def test_standalone_school_admin_is_unaffected_by_group_routes(self):
        standalone = make_school("Standalone")
        admin = make_user("solo", school=standalone, role="admin")
        self.client.force_login(admin)
        # A standalone user has no organisation context, so group screens refuse.
        self.assertEqual(self.client.get("/group/").status_code, 403)
        self.assertEqual(self.client.get("/group/store/").status_code, 403)

    def test_group_member_cannot_open_another_organisations_school(self):
        other = make_org("Other", "ORG-3")
        foreign = make_school("Foreign")
        link(other, foreign)
        self.client.force_login(self.director)
        response = self.client.get(f"/group/school/{foreign.pk}/")
        self.assertEqual(response.status_code, 403)


class GroupHealthTests(TestCase):
    def setUp(self):
        self.org = make_org()
        self.fresh = make_school("Fresh")
        self.stale = make_school("Stale")
        link(self.org, self.fresh, self.stale)
        SchoolKpiSnapshot.objects.create(
            school=self.fresh, date=timezone.localdate(), metrics={"students": 1})
        SchoolKpiSnapshot.objects.create(
            school=self.stale, date=timezone.localdate() - timedelta(days=10),
            metrics={"students": 1})
        self.ceo = make_user("ceo", role="ceo")

    def test_health_page_marks_a_stale_school(self):
        self.client.force_login(self.ceo)
        response = self.client.get(
            f"/control-tower/organisations/{self.org.pk}/health/")
        self.assertEqual(response.status_code, 200)
        rows = {row["school"].name: row for row in response.context["rows"]}
        self.assertFalse(rows["Fresh"]["stale"])
        self.assertTrue(rows["Stale"]["stale"])

    def test_health_page_is_control_tower_only(self):
        director = make_user("director", role="staff")
        membership(self.org, director)
        self.client.force_login(director)
        response = self.client.get(
            f"/control-tower/organisations/{self.org.pk}/health/")
        self.assertIn(response.status_code, (302, 403))


class ExistingDashboardReuseTests(TestCase):
    """A group member uses the *existing* school screens, not copies."""

    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link(self.org, self.school)

    def _actor(self, username, role):
        user = make_user(username, role="staff")
        membership(self.org, user, role)
        client = self.client
        client.force_login(user)
        client.post(f"/group/switch/{self.school.pk}/")
        return client

    def test_director_uses_school_admin_dashboard_with_the_banner(self):
        client = self._actor("director", "director")
        response = client.get("/school-admin/dashboard/")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Managing", body)
        self.assertIn(self.school.name, body)

    def test_read_only_member_cannot_open_the_school_admin_dashboard(self):
        client = self._actor("reader", "member")
        self.assertEqual(client.get("/school-admin/dashboard/").status_code, 403)

    def test_dashboard_without_a_selected_school_returns_to_the_group(self):
        user = make_user("director2", role="staff")
        membership(self.org, user, "director")
        self.client.force_login(user)
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/group/")

    def test_hr_finance_and_store_reuse_their_own_portals(self):
        cases = (("hr", "/hr/"), ("finance", "/accountant/"), ("store", "/store/"))
        for role, path in cases:
            client = self._actor(f"actor-{role}", role)
            self.assertEqual(client.get(path).status_code, 200, role)

    def test_a_portal_outside_the_role_is_refused(self):
        client = self._actor("finance-only", "finance")
        self.assertEqual(client.get("/hr/").status_code, 403)
        self.assertEqual(client.get("/store/").status_code, 403)

    def test_a_group_portal_role_lands_on_its_own_portal_from_dashboard(self):
        cases = (("finance", "/accountant/"), ("hr", "/hr/"),
                 ("store", "/store/"))
        for role, portal in cases:
            client = self._actor(f"home-{role}", role)
            response = client.get("/dashboard/")
            self.assertEqual(response.status_code, 302, role)
            self.assertEqual(response["Location"], portal, role)


class GroupWriteGateTests(TestCase):
    """The systemic gate must map the writes that are really mounted.

    The name lists below are the mounted finance / HR write endpoints; each
    must resolve to its module capability, and a live POST must prove that
    Finance and HR can write inside their own module while being refused the
    other's (both directions).
    """

    FINANCE_WRITE_URLS = (
        ("add_expense", ()), ("delete_expense", (1,)),
        ("add_bank_account", ()), ("add_cashbook_entry", ()),
        ("add_budget", ()), ("approve_budget", (1,)),
        ("add_asset", ()), ("edit_asset", (1,)), ("delete_asset", (1,)),
        ("assign_asset", (1,)), ("return_asset", (1,)),
        ("add_maintenance", (1,)), ("complete_maintenance", (1,)),
        ("module_erp:depreciation_calculate", ()),
        ("module_erp:depreciation_delete", (1,)),
        ("add_fee", ()), ("generate_invoice", ()), ("fee_structure", ()),
        ("payment_methods", ()), ("tuition_finance", ()),
    )

    HR_WRITE_URLS = (
        ("hr_set_payroll_number", (1,)), ("hr_exit_add", ()),
        ("hr_exit_approve", (1,)), ("hr_exit_complete", (1,)),
        ("hr_review_add", ()), ("hr_review_edit", (1,)),
        ("hr_review_delete", (1,)), ("add_contract", ()),
        ("add_leave_request", ()), ("approve_leave", (1,)),
        ("reject_leave", (1,)), ("generate_payroll", ()),
        ("hr_payroll_calculate", ()), ("mark_payroll_paid", (1,)),
        ("statutory_rule_save", ()), ("payroll_run_create", ()),
        ("payroll_run_edit", (1,)), ("payroll_run_delete", (1,)),
        ("payroll_run_close", (1,)), ("hr_payroll_finalise", (1,)),
        ("salary_advance_add", ()), ("salary_advance_decide", (1,)),
        ("department_add", ()), ("department_delete", (1,)),
        ("biometric_import", ()), ("hr_feedback_settings", ()),
        ("hr_feedback_update", (1,)), ("add_teacher", ()),
        ("edit_teacher", (1,)), ("delete_teacher", (1,)),
        ("edit_staff", (1,)), ("delete_staff", (1,)),
        ("update_teacher_permissions", (1,)),
        ("bulk_update_teacher_permissions", ()),
        ("bulk_update_staff_permissions", ()),
    )

    def setUp(self):
        self.org = make_org()
        self.school = make_school("Alpha")
        link(self.org, self.school)

    def _actor(self, username, role):
        user = make_user(username, role="staff")
        membership(self.org, user, role)
        self.client.force_login(user)
        self.client.post(f"/group/switch/{self.school.pk}/")
        return self.client

    def _assert_mounts(self, urls, capability, label):
        for name, args in urls:
            path = reverse(name, args=args)
            match = resolve(path)
            self.assertEqual(match.url_name, name.split(":")[-1],
                             f"{label}: {path}")
            self.assertEqual(
                tenant.required_write_capability(path, match.url_name),
                capability, f"{label}: {name} ({path})")

    def test_every_mounted_finance_write_needs_manage_finance(self):
        self._assert_mounts(self.FINANCE_WRITE_URLS,
                            tenant.CAP_MANAGE_FINANCE, "finance")

    def test_every_mounted_hr_write_needs_manage_hr(self):
        self._assert_mounts(self.HR_WRITE_URLS,
                            tenant.CAP_MANAGE_HR, "hr")

    def test_finance_can_reach_a_finance_write(self):
        client = self._actor("gate-finance", "finance")
        response = client.post(reverse("add_expense"), {
            "category": "other", "amount": "10", "description": "Gate test",
            "date": date.today().isoformat(),
        })
        self.assertNotEqual(response.status_code, 403)

    def test_hr_can_reach_an_hr_write(self):
        client = self._actor("gate-hr", "hr")
        response = client.post(reverse("department_add"), {"name": "Science"})
        self.assertNotEqual(response.status_code, 403)

    def test_finance_is_refused_hr_writes(self):
        client = self._actor("gate-finance-hr", "finance")
        response = client.post(reverse("department_add"), {"name": "Science"})
        self.assertEqual(response.status_code, 403)

    def test_hr_is_refused_finance_writes(self):
        client = self._actor("gate-hr-fin", "hr")
        response = client.post(reverse("add_expense"), {
            "category": "other", "amount": "10", "description": "Gate test",
            "date": date.today().isoformat(),
        })
        self.assertEqual(response.status_code, 403)
