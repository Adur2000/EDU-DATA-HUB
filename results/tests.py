        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ceo_school_control", args=[self.school.id]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        for module in ["Transport", "Hr", "Fees", "Results", "Library", "Health"]:
            self.assertIn(module, body)
        self.assertIn('name="transport"', body)
        self.assertIn('name="hr"', body)

    def test_ceo_disabled_module_removes_sidebar_from_school(self):
        from results.views import _sidebar_perms
        self.client.force_login(self.ceo)
        data = {f: "on" for f in self._ALL_MODULES if f != "transport"}
        data.update({"action": "features", "school_id": str(self.school.id)})
        resp = self.client.post(reverse("ceo_school_control"), data)
        self.assertEqual(resp.status_code, 302)

        # Enforced in the sidebar permission map for the school admin
        perms = _sidebar_perms(self.admin)
        self.assertTrue(perms["results"])
        self.assertFalse(perms["transport"])

        # And the admin dashboard no longer renders the Transport sidebar item
        self.client.force_login(self.admin)
        page = self.client.get(reverse("school_admin_dashboard"))
        body = page.content.decode()
        self.assertNotIn("Transport &amp; Fleet", body)
        self.assertIn("Results", body)

    def test_suspended_school_loses_all_sidebar_access(self):
        from results.models import SchoolControl
        from results.views import _sidebar_perms
        SchoolControl.objects.update_or_create(
            school=self.school, defaults={"is_suspended": True})
        perms = _sidebar_perms(self.admin)
        self.assertTrue(all(v is False for v in perms.values()))

    def test_non_ceo_blocked_from_control_center(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("ceo_school_control"))
        self.assertEqual(resp.status_code, 302)

    def test_ceo_disabled_module_hides_main_buttons_and_reports(self):
        from results.models import SchoolFeatureAccess
        self.client.force_login(self.ceo)
        acc, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        acc.results = False
        acc.save()

        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        # Main action buttons gated by the results module disappear
        # (button classes are unique to the main button-group, unlike the
        # Staff Permissions table headers which reuse the same labels)
        # (CSS rules reuse the bare class names, so assert the full markup)
        self.assertNotIn('class="dashboard-button btn-teal"', body)   # Exam Results
        self.assertNotIn('class="dashboard-button btn-green"', body)  # Upload Summary
        # Results KPI card hidden, Students KPI still visible
        self.assertNotIn("<p>Results</p>", body)
        self.assertIn("<p>Students</p>", body)
        # Reports dropdown no longer offers Academic Performance
        # (data-key also appears in the JS helper, so check the export URL)
        self.assertNotIn('/reports/export/academic/', body)
        self.assertIn('/reports/export/fee/', body)

    def test_reports_menu_filters_by_module(self):
        from results.models import SchoolFeatureAccess
        self.client.force_login(self.ceo)
        acc, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        acc.library = False
        acc.save()

        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        self.assertNotIn('data-key="library_borrowings"', body)
        self.assertNotIn('data-key="library_overdue"', body)
        self.assertIn('data-key="academic"', body)
        self.assertIn('data-key="sports_participation"', body)

    def test_analytics_filter_and_report_cards_gated_by_module(self):
        from results.models import SchoolFeatureAccess
        self.client.force_login(self.ceo)
        acc, _ = SchoolFeatureAccess.objects.get_or_create(school=self.school)
        acc.analytics = False
        acc.save()

        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        # Student/class filters and the per-student report cards disappear
        self.assertNotIn('name="student_id"', body)
        self.assertNotIn('name="class_id"', body)
        self.assertNotIn("Subject Performance", body)
        self.assertNotIn("Weekly Attendance Overview", body)
        # The permissions table and rest of the dashboard remain
        self.assertIn("Staff Permissions", body)


class AccountManagementPrivacyTests(TestCase):
    """Account Management is school-scoped and privacy-safe: global CEO /
    super-admin accounts never appear in a school's list, and roles come
    from the User model (canonical) instead of stale UserProfile rows."""

    def setUp(self):
        from .models import UserProfile
        self.school = School.objects.create(name="Privacy Academy", code="PA")
        # CEO / superuser whose legacy data points at this school
        self.ceo = User.objects.create_superuser(
            username="priv_ceo", email="ceo@p.test", password="x")
        self.ceo.school = self.school
        self.ceo.save()
        UserProfile.objects.update_or_create(
            user=self.ceo, defaults={"role": "student", "school": self.school})
        # School admin whose profile.role is stale ("student")
        self.admin = User.objects.create_user(
            username="priv_admin", email="admin@p.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": "student", "school": self.school})
        # Ordinary teacher with the same stale profile
        self.teacher = User.objects.create_user(
            username="priv_teach", email="t@p.test", password="x", role="teacher")
        self.teacher.school = self.school
        self.teacher.save()
        UserProfile.objects.update_or_create(
            user=self.teacher, defaults={"role": "student", "school": self.school})

    def test_ceo_superuser_hidden_from_school_account_management(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("account_management"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertNotIn("priv_ceo", body)
        self.assertNotIn("ceo@p.test", body)
        self.assertIn("priv_admin", body)

    def test_role_uses_user_model_not_stale_profile(self):
        self.client.force_login(self.admin)
        body = self.client.get(reverse("account_management")).content.decode()
        # Stale profiles say "student"; canonical User.role must win.
        self.assertIn("School Admin", body)
        self.assertIn("Teacher", body)
        self.assertNotIn("badge student", body)
        # Role labels appear next to the right usernames
        idx_admin = body.find("priv_admin")
        idx_teacher = body.find("priv_teach")
        self.assertLess(idx_admin, body.find("School Admin", idx_admin))
        self.assertLess(idx_teacher, body.find("Teacher", idx_teacher))

    def test_ceo_still_visible_in_control_tower(self):
        from .views import _ROLE_LABELS
        self.assertEqual(_ROLE_LABELS["admin"], "School Admin")
        self.assertEqual(_ROLE_LABELS["ceo"], "CEO")
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ceo_dashboard"))
        self.assertEqual(resp.status_code, 200)


class SubscriptionStatusTests(TestCase):
    """The school admin dashboard shows a live subscription chip: plan type,
    days remaining and a color status, while expired schools are bounced to
    the subscription-expired page before they can see the dashboard."""

    def setUp(self):
        from datetime import timedelta
        self.school = School.objects.create(name="Sub Status Academy")
        self.admin = User.objects.create_user(
            username="sub_admin", email="sub@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def test_dashboard_shows_plan_and_days_left(self):
        from datetime import date, timedelta
        sub = self.school.schoolsubscription
        sub.plan_type = "paid"
        sub.end_date = date.today() + timedelta(days=45)
        sub.save()
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("Paid Plan", body)
        self.assertIn("45 days left", body)
        self.assertIn("sub-ok", body)
        self.assertIn("Live countdown", body)

    def test_expiring_subscription_shows_warning(self):
        from datetime import date, timedelta
        sub = self.school.schoolsubscription
        sub.end_date = date.today() + timedelta(days=10)
        sub.save()
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("sub-warn", body)
        self.assertIn("10 days left", body)

    def test_expired_subscription_redirects_away(self):
        from datetime import date, timedelta
        sub = self.school.schoolsubscription
        sub.end_date = date.today() - timedelta(days=1)
        sub.save()
        resp = self.client.get(reverse("dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("subscription_expired"))


class DataImportOnboardingTests(TestCase):
    """Upload Data: new schools import their existing records from Excel
    (.xlsx) files prepared with the per-type templates."""

    def setUp(self):
        import io as _io
        from openpyxl import Workbook
        self._io = _io
        self._Workbook = Workbook
        self.school = School.objects.create(name="Import Academy")
        self.admin = User.objects.create_user(
            username="import_admin", email="ia@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

    def _xlsx(self, rows):
        wb = self._Workbook()
        ws = wb.active
        for row in rows:
            ws.append(row)
        buf = self._io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "upload.xlsx"
        return buf

    def _post(self, data_type, rows):
        return self.client.post(
            reverse("data_import"),
            {"data_type": data_type, "file": self._xlsx(rows)})

    def test_students_import_creates_class_and_updates_on_rerun(self):
        resp = self._post("students", [
            ["Student ID", "Name", "Gender", "Date of Birth", "Class", "Parent Name", "Parent Phone", "Student Type"],
            ["S001", "Alice", "Female", "2010-05-14", "Grade 4", "Mr Test", "0711", "Day Scholar"],
        ])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Student.objects.filter(school=self.school).count(), 1)
        self.assertTrue(SchoolClass.objects.filter(school=self.school, name="Grade 4").exists())
        self._post("students", [
            ["Student ID", "Name", "Gender", "Date of Birth", "Class", "Parent Name", "Parent Phone", "Student Type"],
            ["S001", "Alice B", "Female", "2010-05-14", "Grade 4", "Mr Test", "0711", "Day Scholar"],
        ])
        self.assertEqual(Student.objects.filter(school=self.school).count(), 1)
        self.assertEqual(Student.objects.get(school=self.school, student_id="S001").name, "Alice B")

    def test_attendance_import_keeps_imported_date(self):
        self._post("students", [["Student ID", "Name"], ["S1", "A"]])
        resp = self._post("attendance", [
            ["Student ID", "Date", "Status"],
            ["S1", "2026-08-09", "Present"],
        ])
        self.assertEqual(resp.status_code, 200)
        rec = Attendance.objects.get(student__school=self.school)
        self.assertEqual(rec.date.isoformat(), "2026-08-09")
        self.assertEqual(rec.status, "Present")

    def test_missing_required_column_reported(self):
        resp = self._post("attendance", [["Student ID", "Status"], ["S1", "Present"]])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Missing required column(s)")
        self.assertEqual(Attendance.objects.filter(student__school=self.school).count(), 0)

    def test_unknown_student_row_reported(self):
        resp = self._post("attendance", [
            ["Student ID", "Date", "Status"],
            ["X1", "2026-08-09", "Present"],
        ])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "not found")

    def test_template_download_and_bad_type_404(self):
        resp = self.client.get(reverse("data_import_template", args=["students"]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(
            self.client.get(reverse("data_import_template", args=["bogus"])).status_code,
            404)

    def test_non_admin_blocked_from_import(self):
        from django.test import Client as _Client
        t = User.objects.create_user(
            username="import_teach", email="it@s.test", password="x",
            role="teacher", school=self.school)
        c2 = _Client()
        c2.force_login(t)
        resp = c2.post(reverse("data_import"), {
            "data_type": "students",
            "file": self._xlsx([["Student ID", "Name"], ["S1", "x"]]),
        })
        self.assertEqual(resp.status_code, 302)

    def test_dashboard_renders_upload_dialog(self):
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("Upload Data (New School)", body)
        self.assertIn("uploadDialog", body)
        self.assertIn("fmt_attendance", body)
        self.assertIn("fmt_fees", body)


class ControlTowerActionPagesTests(TestCase):
    """Advanced SaaS pages for the Control Tower: Activity Log, Add User and
    Add School (with auto-provisioning)."""

    def setUp(self):
        from results.plans import seed_default_plans
        seed_default_plans()
        self.ceo = User.objects.create_superuser(
            username="ct_actions_ceo", email="ca@c.test", password="x")
        self.school = School.objects.create(name="Actions Academy")
        self.client.force_login(self.ceo)

    def test_activity_log_renders_with_kpis(self):
        resp = self.client.get(reverse("activity_log"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Total Events", body)
        self.assertIn("Actors", body)
        self.assertIn("Filter", body)

    def test_add_user_renders_and_creates_account(self):
        resp = self.client.get(reverse("add_user"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Create Account", resp.content.decode())
        resp = self.client.post(reverse("add_user"), {
            "username": "new_teacher_act", "email": "nt@act.test",
            "password1": "Str0ngPass!x", "password2": "Str0ngPass!x",
            "role": "teacher", "school": self.school.id,
        })
        self.assertEqual(resp.status_code, 302)
        from django.contrib.auth import get_user_model as _gum
        u = _gum().objects.get(username="new_teacher_act")
        self.assertEqual(u.role, "teacher")  # canonical role kept in sync
        self.assertEqual(u.school, self.school)
        from results.models import UserProfile
        self.assertEqual(UserProfile.objects.get(user=u).role, "teacher")

    def test_add_school_auto_provisions_plan(self):
        from results.models import (SchoolSubscription, SchoolBillingConfig,
                                    SchoolFeatureAccess, SubscriptionPlan)
        resp = self.client.post(reverse("add_school"), {
            "name": "Auto Provision Academy", "address": "1 Main St",
            "phone": "0700000000", "email": "apa@t.test",
            "plan_id": SubscriptionPlan.objects.get(plan_type="starter").id,
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        school = School.objects.get(name="Auto Provision Academy")
        self.assertTrue(school.code and school.code.startswith("SCH"))
        sub = SchoolSubscription.objects.get(school=school)
        self.assertEqual(sub.plan.plan_type, "starter")
        self.assertTrue(sub.is_active)
        billing = SchoolBillingConfig.objects.get(school=school)
        self.assertEqual(billing.subscription_fee, sub.plan.price)
        access = SchoolFeatureAccess.objects.get(school=school)
        self.assertTrue(access.transport)   # Starter includes transport
        self.assertFalse(access.sports)     # Starter does not include sports

    def test_non_ceo_blocked_from_add_pages(self):
        admin = User.objects.create_user(
            username="ct_actions_admin", email="ca2@s.test", password="x",
            role="admin")
        c2 = Client()
        c2.force_login(admin)
        self.assertEqual(c2.get(reverse("add_school")).status_code, 302)
        self.assertEqual(c2.get(reverse("add_user")).status_code, 302)


class ExecutiveReportsTests(TestCase):
    """Control Tower Reports & Analytics shows live cross-school analytics and
    keeps school admins scoped to their own school."""

    def setUp(self):
        self.ceo = User.objects.create_superuser(
            username="rep_ceo", email="rc@c.test", password="x")
        self.school_a = School.objects.create(name="Report Academy A")
        self.school_b = School.objects.create(name="Report Academy B")
        self.client.force_login(self.ceo)

    def test_ceo_sees_executive_analytics(self):
        resp = self.client.get(reverse("reports"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("School Leaderboard", body)
        self.assertIn("Revenue Trend", body)
        self.assertIn("Report Academy A", body)
        self.assertIn("Report Academy B", body)
        self.assertIn("Report Library", body)

    def test_school_admin_scoped_to_own_school(self):
        admin = User.objects.create_user(
            username="rep_admin", email="ra@s.test", password="x", role="admin")
        admin.school = self.school_a
        admin.save()
        c2 = Client()
        c2.force_login(admin)
        resp = c2.get(reverse("reports"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Report Academy A", body)
        self.assertNotIn("Report Academy B", body)
        self.assertNotIn("All schools", body)  # no cross-school filter for admins


class SubscriptionPlansTests(TestCase):
    """CEO System Settings: the plan catalog is assigned per school and the
    plan is applied across the whole system (subscription, billing, capacity
    limits and module visibility)."""

    def setUp(self):
        from results.plans import seed_default_plans
        seed_default_plans()
        self.ceo = User.objects.create_superuser(
            username="plans_ceo", email="pc@c.test", password="x")
        self.school = School.objects.create(name="Plans Academy")
        self.client.force_login(self.ceo)

    def test_default_plans_seeded_and_page_renders(self):
        from results.models import SubscriptionPlan
        self.assertGreaterEqual(
            SubscriptionPlan.objects.filter(plan_type="enterprise").count(), 1)
        resp = self.client.get(reverse("settings"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Plan Catalog", body)
        self.assertIn("Free Trial", body)
        self.assertIn("School Assignments", body)

    def test_non_ceo_blocked_from_settings(self):
        admin = User.objects.create_user(
            username="plans_admin", email="pa@s.test", password="x",
            role="admin")
        c2 = Client()
        c2.force_login(admin)
        self.assertEqual(c2.get(reverse("settings")).status_code, 302)

    def test_assign_plan_applies_across_system(self):
        from results.models import (SubscriptionPlan, SchoolSubscription,
                                    SchoolBillingConfig, SchoolFeatureAccess)
        from results.plans import apply_plan_to_school
        plan = SubscriptionPlan.objects.get(plan_type="growth")
        apply_plan_to_school(plan, self.school,
                             start_date="2026-01-01", end_date="2026-12-31")
        sub = SchoolSubscription.objects.get(school=self.school)
        self.assertEqual(sub.plan, plan)
        self.assertEqual(sub.plan_type, "paid")
        self.assertEqual(str(sub.end_date), "2026-12-31")
        self.assertTrue(sub.is_active)
        billing = SchoolBillingConfig.objects.get(school=self.school)
        self.assertEqual(billing.subscription_fee, plan.price)
        self.assertEqual(billing.max_students, plan.max_students)
        access = SchoolFeatureAccess.objects.get(school=self.school)
        # Modules on the plan are ON; modules outside the plan are OFF.
        self.assertTrue(access.transport)
        self.assertFalse(access.sports)

    def test_plan_limit_enforcement(self):
        from results.models import (SubscriptionPlan, SchoolSubscription,
                                    Student, Teacher)
        from results.plans import apply_plan_to_school, plan_limit_reached
        plan = SubscriptionPlan.objects.get(plan_type="starter")  # 500 students / 40 teachers
        apply_plan_to_school(plan, self.school,
                             start_date="2026-01-01", end_date="2026-12-31")
        self.assertFalse(plan_limit_reached(self.school, "students"))
        for i in range(plan.max_students):
            Student.objects.create(
                school=self.school, name=f"Cap {i}", student_id=f"CAP{i}")
        self.assertTrue(plan_limit_reached(self.school, "students"))
        for i in range(plan.max_teachers):
            Teacher.objects.create(
                school=self.school, full_name=f"T Cap {i}",
                email=f"cap{i}@t.test")
        self.assertTrue(plan_limit_reached(self.school, "teachers"))

    def test_add_student_view_blocks_at_limit(self):
        from results.models import SubscriptionPlan
        from results.plans import apply_plan_to_school
        plan = SubscriptionPlan.objects.get(plan_type="trial")  # 200 students
        apply_plan_to_school(plan, self.school,
                             start_date="2026-01-01", end_date="2026-12-31")
        from results.models import Student
        for i in range(plan.max_students):
            Student.objects.create(
                school=self.school, name=f"Fill {i}", student_id=f"FILL{i}")
        admin = User.objects.create_user(
            username="plans_admin2", email="pa2@s.test", password="x",
            role="admin")
        admin.school = self.school
        admin.save()
        from results.models import SchoolClass
        klass = SchoolClass.objects.create(
            name="Form 1", school=self.school)
        c2 = Client()
        c2.force_login(admin)
        resp = c2.post(reverse("add_student"), {
            "name": "Over Limit", "student_class": klass.pk,
            "gender": "Male", "student_type": "Day Scholar",
            "parent_name": "P", "parent_phone": "0700000000",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Student.objects.filter(
            school=self.school, name="Over Limit").exists())


class CommunicationRecipientsTests(TestCase):
    """Communication & Alerts: Direct Message lists every staff member and
    lets school admins chat with the Control Tower (CEO)."""

    def setUp(self):
        from results.models import StaffRecord
        self.school = School.objects.create(name="Comm Academy")
        self.ceo = User.objects.create_superuser(
            username="comm_ceo", email="ceo@c.test", password="x")
        self.admin = User.objects.create_user(
            username="comm_admin", email="ca@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.staff = StaffRecord.objects.create(
            school=self.school, name="Jane Clerk", role="Secretary",
            email="", phone="0712345678")
        self.client.force_login(self.admin)

    def test_dashboard_lists_staff_and_ceo_recipients(self):
        resp = self.client.get(reverse("module_communication:dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Contact Control Tower", body)
        self.assertIn('value="ceo"', body)
        self.assertIn(f"s:{self.staff.pk}", body)
        self.assertIn("Jane Clerk", body)
        self.assertIn("<optgroup", body)

    def test_recipient_options_show_role_and_school(self):
        # A second user in the same school so the "School Users" group is non-empty
        User.objects.create_user(
            username="comm_teacher", email="ct@s.test", password="x",
            role="teacher", school=self.school)
        body = self.client.get(reverse("module_communication:dashboard")).content.decode()
        # School users appear as Name (Role) — School so the Control Tower can
        # tell schools apart when the same name exists in many schools.
        self.assertIn("comm_teacher (Teacher) — Comm Academy", body)
        # Staff without a login account appear with their role and school too.
        self.assertIn("Jane Clerk (Secretary) — Comm Academy", body)
        # The Control Tower entry keeps its own label (no redundant school).
        self.assertIn("comm_ceo — Control Tower", body)

    def test_direct_message_to_staff_provisions_account(self):
        from results.models import resolve_staff_user
        resp = self.client.post(
            reverse("module_communication:conversation_new_direct"),
            {"user_id": f"s:{self.staff.pk}"})
        self.assertIn(resp.status_code, (200, 302))
        user = resolve_staff_user(self.staff)
        self.assertIsNotNone(user)
        from modules.communication.models import ConversationMember
        conv = ConversationMember.objects.filter(
            user=user, conversation__school=self.school,
            conversation__conversation_type="direct").first()
        self.assertIsNotNone(conv)

    def test_school_admin_can_chat_with_control_tower(self):
        from modules.communication.models import Conversation, ConversationMember, Message
        resp = self.client.post(
            reverse("module_communication:conversation_new_direct"),
            {"user_id": "ceo"})
        self.assertIn(resp.status_code, (200, 302))
        conv = Conversation.objects.filter(
            school=self.school, conversation_type="direct",
            members__user=self.ceo).first()
        self.assertIsNotNone(conv)
        self.assertEqual(
            set(conv.members.values_list("user_id", flat=True)),
            {self.admin.pk, self.ceo.pk})
        # The CEO sees it and can reply (HTML escapes the & in the title)
        from django.test import Client as _Client
        c2 = _Client()
        c2.force_login(self.ceo)
        self.assertContains(
            c2.get(reverse("module_communication:dashboard")),
            conv.title.replace("&", "&amp;"))
        reply = c2.post(
            reverse("module_communication:message_send", args=[conv.pk]),
            {"content": "Hello from the Control Tower"})
        self.assertIn(reply.status_code, (200, 302))
        self.assertTrue(
            Message.objects.filter(
                conversation=conv, sender=self.ceo,
                content="Hello from the Control Tower").exists())

    def test_group_chat_accepts_staff_members(self):
        from modules.communication.models import Conversation, ConversationMember
        resp = self.client.post(
            reverse("module_communication:conversation_new_group"),
            {"title": "Ops Team", "member_ids": [f"s:{self.staff.pk}"]})
        self.assertIn(resp.status_code, (200, 302))
        conv = Conversation.objects.filter(
            school=self.school, conversation_type="group",
            title="Ops Team").first()
        self.assertIsNotNone(conv)
        self.assertEqual(conv.members.count(), 2)  # admin + staff


class ControlTowerCommunicationTests(TestCase):
    """The Control Tower has an executive Communication Center that shows
    every school's conversations (grouped by school) and lets the CEO reply
    without deleting any history."""

    def setUp(self):
        from results.models import StaffRecord
        self.school = School.objects.create(name="CT Comm Academy")
        self.ceo = User.objects.create_superuser(
            username="ct_comm_ceo", email="cc@c.test", password="x")
        self.admin = User.objects.create_user(
            username="ct_comm_admin", email="cma@s.test", password="x",
            role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.ceo)

    def test_ceo_inbox_shows_school_messages_grouped(self):
        from modules.communication.models import (Conversation, ConversationMember,
                                                  Message)
        # School admin starts a chat with the CEO and sends a message
        ac = Client()
        ac.force_login(self.admin)
        ac.post(reverse("module_communication:conversation_new_direct"),
                {"user_id": "ceo"})
        conv = Conversation.objects.filter(
            school=self.school, members__user=self.ceo,
            conversation_type="direct").first()
        self.assertIsNotNone(conv)
        ac.post(reverse("module_communication:message_send", args=[conv.pk]),
                {"content": "Need budget approval please"})

        body = self.client.get(reverse("module_communication:ceo_dashboard")).content.decode()
        self.assertEqual(self.client.get(reverse("module_communication:ceo_dashboard")).status_code, 200)
        self.assertIn(self.school.name, body)
        self.assertIn("Need budget approval please", body)
        self.assertIn("Reply", body)
        self.assertIn("Unread for You", body)

    def test_ceo_reply_preserves_all_messages(self):
        from modules.communication.models import (Conversation, ConversationMember,
                                                  Message)
        ac = Client()
        ac.force_login(self.admin)
        ac.post(reverse("module_communication:conversation_new_direct"),
                {"user_id": "ceo"})
        conv = Conversation.objects.filter(
            school=self.school, members__user=self.ceo,
            conversation_type="direct").first()
        ac.post(reverse("module_communication:message_send", args=[conv.pk]),
                {"content": "Original message from school"})
        before = Message.objects.filter(conversation=conv).count()

        resp = self.client.post(
            reverse("module_communication:message_send", args=[conv.pk]),
            {"content": "Approved from the Control Tower"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Message.objects.filter(conversation=conv).count(), before + 1)
        self.assertTrue(Message.objects.filter(
            conversation=conv, content="Original message from school").exists())

    def test_non_ceo_blocked_from_ceo_inbox(self):
        c2 = Client()
        c2.force_login(self.admin)
        resp = c2.get(reverse("module_communication:ceo_dashboard"))
        self.assertEqual(resp.status_code, 302)

    def test_control_tower_sidebar_links_communication(self):
        body = self.client.get(reverse("ceo_dashboard")).content.decode()
        self.assertIn("/modules/communication/ceo/", body)
        self.assertIn("Communication", body)


class ControlTowerSchoolsDirectoryTests(TestCase):
    """The Control Tower Schools page is a full executive directory with live
    per-school usage, plan, subscription runway and governance actions; the
    main dashboard's Attendance/Pass-by-School charts render real data."""

    def setUp(self):
        self.ceo = User.objects.create_superuser(
            username="ct_dir_ceo", email="dir@c.test", password="x")
        self.school = School.objects.create(
            name="Directory Academy", code="DIR001")
        self.admin = User.objects.create_user(
            username="dir_admin", email="da@s.test", password="x",
            role="admin")
        self.admin.school = self.school
        self.admin.save()

    def test_schools_page_renders_executive_directory_for_ceo(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("schools"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Schools Directory", body)
        self.assertIn("Directory Academy", body)
        self.assertIn("Total Schools", body)
        # Control-tower sidebar present with Schools marked active
        self.assertIn(reverse("schools"), body)
        self.assertIn(reverse("add_school"), body)

    def test_schools_page_scopes_and_searches(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("schools"), {"q": "Directory"})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Directory Academy", body)
        resp2 = self.client.get(reverse("schools"), {"q": "NoSuchSchool"})
        self.assertIn("No schools found", resp2.content.decode())

    def test_schools_page_blocks_non_ceo(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("schools"))
        self.assertEqual(resp.status_code, 302)

    def test_dashboard_attendance_pass_charts_push_quoted_names(self):
        """Regression: unquoted school names caused a JS ReferenceError that
        killed the Attendance/Pass-by-School charts on the main dashboard."""
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("ceo_dashboard")).content.decode()
        self.assertIn('names.push("Directory Academy")', body)
        self.assertNotIn("names.push(Directory", body)
        # Both chart canvases present with their builders
        self.assertIn("attendanceChart", body)
        self.assertIn("passChart", body)


class BoardroomMeetingsTests(TestCase):
    """Boardroom & Meetings: scheduling, live Jitsi rooms, secretary
    assignment, minutes and role-based scoping for admins and the CEO."""

    def setUp(self):
        from datetime import timedelta
        from results.models import StaffRecord
        self.ceo = User.objects.create_superuser(
            username="br_ceo", email="br@c.test", password="x")
        self.school = School.objects.create(name="Board Academy", code="BRD")
        self.admin = User.objects.create_user(
            username="br_admin", email="ba@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        self.staff = StaffRecord.objects.create(
            school=self.school, name="Jane Minute", role="Secretary")

    def _create(self, client, title="Board Meeting", days=2, school_id=None,
                attendees=None):
        from datetime import timedelta
        from django.utils import timezone
        data = {
            "title": title, "agenda": "Term review",
            "date": (timezone.now() + timedelta(days=days)).strftime("%Y-%m-%d"),
            "time": "10:00", "duration": "60", "video": "on",
        }
        if school_id:
            data["scope"] = str(school_id)
        if attendees:
            data["attendees"] = attendees
        return client.post(reverse("module_boardroom:meeting_create"), data)

    def test_admin_creates_school_meeting_and_scope_holds(self):
        from modules.boardroom.models import BoardroomMeeting
        self.client.force_login(self.admin)
        resp = self._create(self.client, school_id=self.school.id)
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.filter(title="Board Meeting").first()
        self.assertIsNotNone(m)
        self.assertEqual(m.school_id, self.school.id)
        self.assertTrue(m.room_name.startswith("edudata-"))
        self.assertEqual(m.attendees.filter(user=self.admin, role="chair").count(), 1)
        # Admin list shows own meeting only
        body = self.client.get(reverse("module_boardroom:meetings")).content.decode()
        self.assertIn("Board Meeting", body)

    def test_ceo_creates_control_tower_meeting_and_sees_everything(self):
        from modules.boardroom.models import BoardroomMeeting
        self.client.force_login(self.ceo)
        resp = self._create(self.client, title="CEO Summit", school_id="ct")
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.filter(title="CEO Summit").first()
        self.assertIsNotNone(m)
        self.assertIsNone(m.school)  # control-tower scope
        body = self.client.get(reverse("module_boardroom:meetings")).content.decode()
        self.assertIn("CEO Summit", body)

    def test_room_page_embeds_jitsi_and_marks_live_attended(self):
        from datetime import timedelta
        from django.utils import timezone
        from modules.boardroom.models import BoardroomMeeting, BoardroomAttendee
        self.client.force_login(self.admin)
        resp = self._create(self.client, school_id=self.school.id)
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.get(title="Board Meeting")
        room = self.client.get(reverse("module_boardroom:meeting_room", args=[m.pk]))
        self.assertEqual(room.status_code, 200)
        body = room.content.decode()
        self.assertIn("meet.jit.si/" + m.room_name, body)
        m.refresh_from_db()
        self.assertEqual(m.status, "live")
        att = BoardroomAttendee.objects.get(meeting=m, user=self.admin)
        self.assertEqual(att.status, "attended")

    def test_secretary_assignment_and_minutes(self):
        from datetime import timedelta
        from django.utils import timezone
        from modules.boardroom.models import (BoardroomMeeting,
                                              BoardroomAttendee, MinutesItem)
        self.client.force_login(self.admin)
        resp = self._create(self.client, school_id=self.school.id,
                            attendees=[f"s:{self.staff.pk}"])
        self.assertIn(resp.status_code, (200, 302))
        m = BoardroomMeeting.objects.get(title="Board Meeting")
        # staff attendee (invited by name)
        staff_att = m.attendees.filter(name="Jane Minute").first()
        self.assertIsNotNone(staff_att)
        # assign secretary
        resp = self.client.post(
            reverse("module_boardroom:meeting_set_secretary", args=[m.pk]),
            {"attendee_id": staff_att.pk})
        self.assertIn(resp.status_code, (200, 302))
        staff_att.refresh_from_db()
        self.assertEqual(staff_att.role, "secretary")
        # minutes
        resp = self.client.post(
            reverse("module_boardroom:meeting_minutes_add", args=[m.pk]),
            {"topic": "Approve budget", "decision": "Approved",
             "action_owner": "Jane", "status": "open"})
        self.assertIn(resp.status_code, (200, 302))
        item = MinutesItem.objects.get(meeting=m, topic="Approve budget")
        self.assertEqual(item.decision, "Approved")
        body = self.client.get(
            reverse("module_boardroom:meeting_detail", args=[m.pk])).content.decode()
        self.assertIn("Approve budget", body)
        self.assertIn("Secretary", body)

    def test_admin_cannot_see_other_school_meetings(self):
        from modules.boardroom.models import BoardroomMeeting
        other = School.objects.create(name="Other School", code="OTH")
        from datetime import timedelta
        from django.utils import timezone
        m = BoardroomMeeting.objects.create(
            school=other, title="Other's Meeting", room_name="edudata-other-1",
            host=self.ceo, start=timezone.now() + timedelta(days=1))
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("module_boardroom:meeting_detail", args=[m.pk]))
        self.assertEqual(resp.status_code, 302)  # redirected away
        body = self.client.get(reverse("module_boardroom:meetings")).content.decode()
        self.assertNotIn("Other's Meeting", body)

    def test_sidebar_links_boardroom_for_admin_and_ceo(self):
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("ceo_dashboard")).content.decode()
        self.assertIn("Boardroom", body)
        self.assertIn(reverse("module_boardroom:meetings"), body)
        self.client.force_login(self.admin)
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("Boardroom &amp; Meetings", body)


class ElectionTests(TestCase):
    """World-class elections: per-school scoping, voting booth, analytics."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from results.models import Election, Candidate, Student
        self.now = timezone.now()
        self.td = timedelta
        self.ceo = User.objects.create_superuser(
            username="el_ceo", email="el@c.test", password="x")
        self.school = School.objects.create(name="Election Academy", code="ELC")
        self.other = School.objects.create(name="Other Academy", code="OTH2")
        self.admin = User.objects.create_user(
            username="el_admin", email="ea@s.test", password="x", role="admin")
        self.admin.school = self.school
        self.admin.save()
        Student.objects.create(
            school=self.school, student_id="EL001", name="Voter One")
        Student.objects.create(
            school=self.school, student_id="EL002", name="Voter Two")

    def _election(self, school, title="Head Prefect Elections",
                  start_delta=-1, end_delta=2, etype="student"):
        from results.models import Election
        e = Election.objects.create(
            title=title, election_type=etype, school=school,
            start_date=self.now + self.td(hours=start_delta),
            end_date=self.now + self.td(days=end_delta))
        return e

    def test_admin_sees_own_school_elections_and_creates_one(self):
        e = self._election(self.school)
        self._election(self.other, title="Other School Election")
        self.client.force_login(self.admin)
        body = self.client.get(reverse("election_list")).content.decode()
        self.assertIn("Head Prefect Elections", body)
        self.assertNotIn("Other School Election", body)
        self.assertEqual(e.status, "live")
        self.assertEqual(e.voter_count, 2)

    def test_create_election_assigns_school_and_rejects_bad_dates(self):
        from results.models import Election
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("create_election"), {
            "title": "Green Council",
            "election_type": "student",
            "start_date": (self.now - self.td(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "end_date": (self.now + self.td(days=2)).strftime("%Y-%m-%dT%H:%M"),
        })
        self.assertEqual(resp.status_code, 302)
        e = Election.objects.get(title="Green Council")
        self.assertEqual(e.school, self.school)
        # invalid window is rejected and nothing is saved
        resp = self.client.post(reverse("create_election"), {
            "title": "Bad Window",
            "election_type": "student",
            "start_date": (self.now + self.td(days=3)).strftime("%Y-%m-%dT%H:%M"),
            "end_date": (self.now + self.td(days=1)).strftime("%Y-%m-%dT%H:%M"),
        })
        self.assertFalse(Election.objects.filter(title="Bad Window").exists())

    def test_voting_flow_and_results_analytics(self):
        e = self._election(self.school)
        self.client.force_login(self.admin)
        self.client.post(
            reverse("create_candidate", args=[e.pk]),
            {"name": "Alice", "position": "Head Prefect", "manifesto": "Lead well"})
        self.client.post(
            reverse("create_candidate", args=[e.pk]),
            {"name": "Brian", "position": "Head Prefect", "manifesto": "Sport first"})
        cand = e.candidates.first()
        # vote
        self.client.post(reverse("election_detail", args=[e.pk]),
                         {"candidate_id": cand.pk})
        self.assertEqual(e.votes_cast, 1)
        # results page shows analytics + winner
        body = self.client.get(
            reverse("election_results", args=[e.pk])).content.decode()
        self.assertIn("shareChart", body)
        self.assertIn("Voter Turnout", body)
        self.assertIn("Winner", body)
        # re-voting updates, does not double count
        other = e.candidates.exclude(pk=cand.pk).first()
        self.client.post(reverse("election_detail", args=[e.pk]),
                         {"candidate_id": other.pk})
        self.assertEqual(e.votes_cast, 1)
        self.assertEqual(other.votes.count(), 1)

    def test_voting_blocked_when_not_live(self):
        from results.models import Candidate
        e = self._election(self.school, start_delta=-3, end_delta=-1)  # ended
        c = Candidate.objects.create(election=e, name="Late", position="Rep")
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("election_detail", args=[e.pk]),
            {"candidate_id": c.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(e.votes_cast, 0)

    def test_ceo_sees_all_schools_and_school_field_on_create(self):
        self._election(self.school)
        self._election(self.other, title="Other School Election")
        self.client.force_login(self.ceo)
        body = self.client.get(reverse("election_list")).content.decode()
        self.assertIn("Head Prefect Elections", body)
        self.assertIn("Other School Election", body)
        self.assertIn("All Schools", body)
        body = self.client.get(reverse("create_election")).content.decode()
        self.assertIn('name="school"', body)
