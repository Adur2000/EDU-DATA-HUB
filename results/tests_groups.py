"""School groups: one plan and one payment covering many campuses."""

import base64
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from . import groups as group_engine
from .forms import CustomUserCreationForm
from .models import (
    Attendance,
    Fee,
    ResultUpload,
    SchoolClass,
    TeacherAttendance,
    School,
    SchoolFeatureAccess,
    SchoolGroup,
    SchoolSubscription,
    StaffRecord,
    Student,
    SubscriptionPlan,
    Teacher,
    User,
)
from .plans import apply_plan_to_school, seed_default_plans


class GroupBase(TestCase):
    def setUp(self):
        seed_default_plans()
        self.ceo = User.objects.create_user(
            username="groupceo", password="pass", role="ceo",
            is_superuser=True)
        self.group = SchoolGroup.objects.create(
            name="Riverside Group", group_type="chain")
        self.school_a = School.objects.create(name="Riverside Alpha")
        self.school_b = School.objects.create(name="Riverside Beta")
        self.school_c = School.objects.create(name="Riverside Gamma")
        self.plan = SubscriptionPlan.objects.get(plan_type="group_starter")

    def attach(self, group=None, *schools):
        group = group or self.group
        for school in schools:
            group_engine.attach_school(group, school)

    def login_ceo(self):
        self.client.force_login(self.ceo)


class GroupPlanCatalogTests(GroupBase):
    def test_group_plans_seeded_with_school_allowance(self):
        self.assertEqual(self.plan.audience, "group")
        self.assertEqual(self.plan.max_schools, 3)
        self.assertEqual(self.plan.schools_display, "3")

    def test_school_plan_cannot_be_assigned_to_a_group(self):
        school_plan = SubscriptionPlan.objects.get(plan_type="starter")
        with self.assertRaises(group_engine.GroupPlanError):
            group_engine.validate_plan_for_group(school_plan, self.group)

    def test_group_plan_never_reaches_a_standalone_school(self):
        with self.assertRaises(ValueError):
            apply_plan_to_school(self.plan, self.school_a)


class GroupPaymentTests(GroupBase):
    def setUp(self):
        super().setUp()
        self.attach(self.group, self.school_a, self.school_b)

    def test_payment_unlocks_every_school_in_the_group(self):
        group_engine.apply_plan_to_group(
            self.plan, self.group, amount_paid=45000,
            payment_reference="MPESA123", updated_by=self.ceo)

        self.group.refresh_from_db()
        self.assertEqual(self.group.status, "active")
        self.assertEqual(self.group.last_payment_reference, "MPESA123")
        self.assertTrue(self.group.is_valid())

        for school in (self.school_a, self.school_b):
            sub = SchoolSubscription.objects.get(school=school)
            self.assertEqual(sub.plan, self.plan)
            self.assertTrue(sub.is_active)
            access = SchoolFeatureAccess.objects.get(school=school)
            self.assertTrue(access.students)
            self.assertTrue(access.transport)
            # Grouped schools are never billed the group price a second time.
            from .models import SchoolBillingConfig
            billing = SchoolBillingConfig.objects.get(school=school)
            self.assertEqual(billing.subscription_fee, 0)

    def test_plan_allowance_is_a_hard_cap_on_campuses(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_c)  # 3 of 3 allowed
        fourth = School.objects.create(name="Riverside Delta")
        with self.assertRaises(group_engine.GroupPlanError):
            group_engine.attach_school(self.group, fourth)
        self.assertIsNone(fourth.group_id)

    def test_school_joining_a_live_group_is_unlocked_immediately(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        group_engine.attach_school(self.group, self.school_c)
        sub = SchoolSubscription.objects.get(school=self.school_c)
        self.assertEqual(sub.plan, self.plan)
        self.assertTrue(sub.is_valid())

    def test_detaching_keeps_the_schools_own_records(self):
        group_engine.detach_school(self.group, self.school_a)
        self.school_a.refresh_from_db()
        self.assertIsNone(self.school_a.group_id)
        self.assertTrue(
            SchoolSubscription.objects.filter(school=self.school_a).exists())


class GroupAdminAccountTests(GroupBase):
    def test_group_admin_requires_a_group(self):
        form = CustomUserCreationForm(data={
            "username": "director", "email": "d@example.com",
            "password1": "Str0ngPass!23", "password2": "Str0ngPass!23",
            "role": "group_admin", "school_group": "",
        })
        self.assertFalse(form.is_valid())

    def test_group_admin_is_scoped_to_its_group_and_lands_on_the_console(self):
        form = CustomUserCreationForm(data={
            "username": "director", "email": "director@example.com",
            "password1": "Str0ngPass!23", "password2": "Str0ngPass!23",
            "role": "group_admin", "school_group": self.group.pk,
        })
        self.assertTrue(form.is_valid(), form.errors)
        director = form.save()
        self.assertEqual(director.role, "group_admin")
        self.assertEqual(director.school_group, self.group)
        self.assertIsNone(director.school_id)

        from .portal_views import _home_for_role_live
        self.assertEqual(_home_for_role_live(director), "group_console")

        self.client.force_login(director)
        response = self.client.get(reverse("group_console"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Riverside Group")


class GroupControlTowerTests(GroupBase):
    def test_create_group_from_the_control_tower(self):
        self.login_ceo()
        response = self.client.post(reverse("ct_groups"), {
            "name": "Lakeside Network", "group_type": "network",
            "plan_id": self.plan.pk,
        })
        created = SchoolGroup.objects.get(name="Lakeside Network")
        self.assertRedirects(
            response, reverse("ct_group_detail", args=[created.pk]))
        # A paid group plan applied at creation is active straight away.
        self.assertEqual(created.status, "active")
        self.assertEqual(created.plan, self.plan)
        self.assertIsNotNone(created.end_date)
        self.assertTrue(created.code.startswith("GRP"))

    def test_group_pages_and_settings_render(self):
        self.attach(self.group, self.school_a)
        self.login_ceo()
        for url in (reverse("ct_groups"),
                    reverse("ct_group_detail", args=[self.group.pk]),
                    reverse("add_school"),
                    reverse("add_user"),
                    reverse("settings")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
        detail = self.client.get(
            reverse("ct_group_detail", args=[self.group.pk]))
        # The group's plan allowance and its member school are both shown.
        self.assertContains(detail, "Riverside Alpha")
        self.assertContains(detail, "Group Starter")

    def test_activating_a_plan_on_the_group_page_unlocks_schools(self):
        self.attach(self.group, self.school_a)
        self.login_ceo()
        response = self.client.post(
            reverse("ct_group_detail", args=[self.group.pk]),
            {"action": "assign_plan", "plan_id": self.plan.pk,
             "amount_paid": "45000", "payment_reference": "BANK-9",
             "start_date": date.today().isoformat(),
             "end_date": (date.today() + timedelta(days=120)).isoformat()})
        self.assertEqual(response.status_code, 302)
        self.group.refresh_from_db()
        self.assertEqual(self.group.plan, self.plan)
        sub = SchoolSubscription.objects.get(school=self.school_a)
        self.assertEqual(sub.plan, self.plan)

    def test_add_school_page_refuses_a_school_beyond_the_allowance(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a, self.school_b, self.school_c)
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Epsilon", "group_id": self.group.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(School.objects.filter(name="Riverside Epsilon").exists())

    def test_add_school_defaults_to_standalone(self):
        self.attach(self.group, self.school_a)
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Standalone",
            "school_scope": "standalone",
            "group_id": self.group.pk,  # ignored for a standalone customer
        })
        self.assertEqual(response.status_code, 302)
        created = School.objects.get(name="Riverside Standalone")
        self.assertIsNone(created.group_id)
        self.assertIsNotNone(SchoolSubscription.objects.get(
            school=created).plan_id)

    def test_add_school_can_join_a_group_explicitly(self):
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a)
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Delta",
            "school_scope": "group", "group_id": self.group.pk,
        })
        self.assertEqual(response.status_code, 302)
        created = School.objects.get(name="Riverside Delta")
        self.assertEqual(created.group_id, self.group.pk)
        sub = SchoolSubscription.objects.get(school=created)
        self.assertEqual(sub.plan, self.plan)

    def test_add_school_as_group_requires_a_group(self):
        self.login_ceo()
        response = self.client.post(reverse("add_school"), {
            "name": "Riverside Orphan", "school_scope": "group",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            School.objects.filter(name="Riverside Orphan").exists())

    def test_portfolio_shows_every_group_in_one_place(self):
        from decimal import Decimal

        from modules.billing.models import LedgerEntry

        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a, self.school_b)
        Student.objects.create(
            school=self.school_a, student_id="PA-1", name="Alpha One")
        Student.objects.create(
            school=self.school_b, student_id="PB-1", name="Beta Two")
        Teacher.objects.create(
            school=self.school_a, full_name="Teacher One")
        LedgerEntry.create_double_entry(
            group=self.group, debit_account="cash_mpesa",
            credit_account="revenue", amount=Decimal("45000"),
            reference_type="subscription", reference_id="x",
            transaction_id="TX-PORT-1")

        self.login_ceo()
        response = self.client.get(reverse("ct_groups"))
        self.assertContains(response, "Group Portfolio")
        self.assertContains(response, self.group.name)
        self.assertContains(response, "Group Starter")
        portfolio = response.context["portfolio"]
        self.assertEqual(portfolio["groups"], 1)
        self.assertEqual(portfolio["schools"], 2)
        self.assertEqual(portfolio["students"], 2)
        self.assertEqual(portfolio["teachers"], 1)
        self.assertEqual(portfolio["revenue"], Decimal("45000"))

    def test_group_console_is_not_reachable_for_a_group_less_login(self):
        teacher = User.objects.create_user(
            username="plainteacher", password="pass", role="teacher",
            school=self.school_a)
        self.client.force_login(teacher)
        response = self.client.get(reverse("group_console"))
        self.assertEqual(response.status_code, 302)

class GroupStaffAccessTests(GroupBase):
    """Group staff run every campus of their own group, with campus rights."""

    def setUp(self):
        super().setUp()
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a, self.school_b)

    def head(self):
        return User.objects.create_user(
            username="grouphead", password="pass", role="group_admin",
            school_group=self.group)

    def test_group_head_opens_the_school_admin_dashboard_per_campus(self):
        Student.objects.create(
            school=self.school_a, student_id="GA-1", name="Alpha One")
        Student.objects.create(
            school=self.school_a, student_id="GA-2", name="Alpha Two")
        Student.objects.create(
            school=self.school_b, student_id="GB-1", name="Beta One")
        self.client.force_login(self.head())

        response = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(response.status_code, 200, response.get("Location"))
        self.assertEqual(response.context["students"].count(), 2)

        response = self.client.get(
            reverse("school_admin_dashboard"), {"campus": self.school_b.pk})
        self.assertEqual(response.context["students"].count(), 1)
        self.assertEqual(response.context["students"][0].name, "Beta One")

    def test_group_head_has_admin_sidebar_rights(self):
        self.client.force_login(self.head())
        response = self.client.get(reverse("school_admin_dashboard"))
        perms = response.context["sidebar_perms"]
        self.assertTrue(perms.get("students"))
        self.assertTrue(perms.get("fees"))

    def test_campus_switch_is_limited_to_the_group(self):
        outsider = School.objects.create(name="Outsider School")
        self.client.force_login(self.head())

        response = self.client.get(
            reverse("group_campus_switch", args=[outsider.pk]))
        self.assertEqual(response.status_code, 404)

        response = self.client.get(
            reverse("group_campus_switch", args=[self.school_b.pk]) + "?to=admin")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.client.session["group_campus_id"], self.school_b.pk)

    def test_head_office_switch_without_a_target_returns_to_the_overview(self):
        """A bare campus switch must not trip the persona limit for the head."""
        from django.contrib.messages import get_messages

        self.client.force_login(self.head())
        response = self.client.get(
            reverse("group_campus_switch", args=[self.school_b.pk]))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("group_console"))
        self.assertEqual(
            self.client.session["group_campus_id"], self.school_b.pk)
        errors = [
            str(message) for message in get_messages(response.wsgi_request)
            if message.level_tag == "error"
        ]
        self.assertEqual(errors, [])

    def test_group_accountant_opens_the_finance_desk_for_every_campus(self):
        account = User.objects.create_user(
            username="groupacct", password="pass", role="staff",
            school=self.school_a, school_group=self.group)
        StaffRecord.objects.create(
            user=account, school=self.school_a, name="Group Accountant",
            role="Accountant")
        self.client.force_login(account)

        response = self.client.get(reverse("accountant_dashboard"))
        self.assertEqual(response.status_code, 200, response.get("Location"))
        self.assertEqual(response.context["school"], self.school_a)

        response = self.client.get(
            reverse("accountant_dashboard"), {"campus": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["school"], self.school_b)

    def test_every_head_office_sidebar_destination_opens(self):
        """No sidebar button may bounce a group head back to the login page."""
        from .group_office import nav_sections

        head = self.head()
        self.client.force_login(head)
        sections = nav_sections(
            head, self.school_a, "overview",
            set(self.group.plan.modules or []))
        items = [item for section in sections for item in section["items"]]
        # Placeholder entries (Boardroom & Meetings) open a toast, not a page.
        self.assertTrue(any(item.get("soon") for item in items))
        links = [item["url"] for item in items if not item.get("soon")]
        self.assertGreater(len(links), 20)

        for url in links:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(
                    response.status_code, 200,
                    f"{url} -> {response.status_code} {response.get('Location', '')}")

    def test_head_office_sidebar_covers_every_school_admin_button(self):
        """Every school-admin sidebar entry the head office needs is present,
        including the admissions centre and its Google Forms connections."""
        from .group_office import nav_sections

        head = self.head()
        sections = nav_sections(
            head, self.school_a, "overview",
            set(self.group.plan.modules or []))
        labels = {item["label"] for section in sections
                  for item in section["items"]}
        for label in ("Admissions", "Admissions Centre", "Google Forms",
                      "Teacher Workload",
                      "Staff Permissions", "Activity Log",
                      "Teachers and Staff", "Accountant Dashboard",
                      "Tuition Management", "Payroll & HR",
                      "Account Management", "ERP & Operations",
                      "Library Management", "Transport & Fleet",
                      "Accommodation", "Discipline & Behavior",
                      "Health & Medical", "EduSport",
                      "Communication & Alerts", "News Centre", "Calendar",
                      "Alumni & Fundraising", "Upload Documents", "Settings"):
            self.assertIn(label, labels)

    def test_attendance_is_one_sidebar_button_with_four_tabs(self):
        """Overview, students, teachers and weekly live behind one button."""
        from .group_office import nav_sections

        head = self.head()
        self.client.force_login(head)
        sections = nav_sections(
            head, self.school_a, "attendance",
            set(self.group.plan.modules or []))
        labels = [item["label"] for section in sections for item in section["items"]]
        self.assertEqual(labels.count("Attendance Overview"), 1)
        self.assertNotIn("Weekly Attendance", labels)
        self.assertNotIn("Teachers Attendance", labels)

        for tab in ("overview", "students", "teachers", "weekly"):
            with self.subTest(tab=tab):
                response = self.client.get(
                    reverse("group_attendance"), {"tab": tab})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["tab"], tab)

    def test_head_office_marks_a_learner_register_on_any_campus(self):
        day = date.today()
        klass = SchoolClass.objects.create(
            name="Grade 4", school=self.school_a)
        student = Student.objects.create(
            school=self.school_a, student_id="A-1", name="Alpha One",
            student_class=klass)

        self.client.force_login(self.head())
        response = self.client.post(
            f"{reverse('group_attendance')}?tab=students&campus={self.school_a.pk}",
            {"tab": "students", "date": day.isoformat(),
             "mark_class": klass.pk, f"status_{student.id}": "Present"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Attendance.objects.filter(
            student=student, date=day, status="Present").exists())

    def test_only_the_head_office_marks_learner_registers(self):
        day = date.today()
        klass = SchoolClass.objects.create(
            name="Grade 5", school=self.school_a)
        student = Student.objects.create(
            school=self.school_a, student_id="A-2", name="Alpha Two",
            student_class=klass)

        clerk = User.objects.create_user(
            username="groupclerk", password="pass", role="staff",
            school=self.school_a, school_group=self.group)
        self.client.force_login(clerk)
        response = self.client.post(
            f"{reverse('group_attendance')}?tab=students&campus={self.school_a.pk}",
            {"tab": "students", "date": day.isoformat(),
             "mark_class": klass.pk, f"status_{student.id}": "Present"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Attendance.objects.filter(
            student=student, date=day).exists())

    def test_head_office_downloads_the_group_admission_form_links(self):
        self.client.force_login(self.head())
        response = self.client.get(reverse("group_admission_links"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn("Campus", response.content.decode())

    def test_teacher_and_weekly_tabs_show_every_campus(self):
        teacher_a = User.objects.create_user(
            username="teacher-a", password="pass", school=self.school_a)
        teacher_b = User.objects.create_user(
            username="teacher-b", password="pass", school=self.school_b)
        TeacherAttendance.objects.create(teacher=teacher_a, status="Present")
        TeacherAttendance.objects.create(teacher=teacher_b, status="Absent")

        self.client.force_login(self.head())
        response = self.client.get(
            reverse("group_attendance"), {"tab": "teachers"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["teacher_stats"]["total"], 2)

        response = self.client.get(
            reverse("group_attendance"), {"tab": "weekly"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["week_rows"]), 2)
        self.assertEqual(len(response.context["week_days"]), 5)

    def test_group_head_opens_the_admissions_centre_and_google_forms(self):
        """The head office reaches the same admissions surfaces an admin does,
        pinned to one campus of its own group, and can manage the settings."""
        head = self.head()
        self.client.force_login(head)

        for name in ("module_admissions:overview",
                     "module_admissions:connections",
                     "module_admissions:settings",
                     "admin_teacher_workload",
                     "admin_weekly_attendance",
                     "admin_staff_permissions",
                     "admin_activity_log"):
            with self.subTest(view=name):
                response = self.client.get(
                    reverse(name), {"campus": self.school_a.pk})
                self.assertEqual(
                    response.status_code, 200,
                    f"{name} -> {response.status_code} "
                    f"{response.get('Location', '')}")

        body = self.client.get(
            reverse("group_students"), {"campus": self.school_a.pk}
        ).content.decode()
        self.assertIn(reverse("module_admissions:overview"), body)
        self.assertIn(reverse("module_admissions:connections"), body)
        self.assertIn("Google Forms", body)

    def test_group_head_can_act_on_a_campus_not_just_look(self):
        """The head office runs the campus admin desk, so action guards that
        were written for ``role == "admin"`` must let a linked group head
        through — and still refuse a bare group_admin with no group."""
        from .views import is_school_admin

        head = self.head()
        self.assertTrue(is_school_admin(head))
        self.client.force_login(head)

        # Admin-only save surface (guarded by _admin_or_redirect).
        response = self.client.get(reverse("admin_staff_permissions"))
        self.assertEqual(response.status_code, 200, response.get("Location"))

        stray = User.objects.create_user(
            username="stray_act", password="pass", role="group_admin")
        self.assertFalse(is_school_admin(stray))

    def test_group_pages_offer_the_campus_action_desk(self):
        Student.objects.create(
            school=self.school_b, student_id="RB-1", name="Beta One")
        head = self.head()
        self.client.force_login(head)

        body = self.client.get(
            reverse("group_students"), {"campus": self.school_b.pk}
        ).content.decode()
        admin_url = f"{reverse('school_admin_dashboard')}?campus={self.school_b.pk}"
        cash_url = f"{reverse('accountant_dashboard')}?campus={self.school_b.pk}"
        self.assertIn(admin_url, body)
        self.assertIn(cash_url, body)
        self.assertIn("Campus", body)

        # The hand-off really opens that campus's desk.
        response = self.client.get(
            reverse("school_admin_dashboard"), {"campus": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["students"].count(), 1)

        # With no campus in scope the button is absent: it must never point
        # at a campus the head office did not pick.
        body = self.client.get(reverse("group_students")).content.decode()
        self.assertNotIn("Open school admin", body)

    def test_every_head_office_page_offers_the_campus_action_buttons(self):
        """Every collective page carries the school admin's create/edit strip,
        pinned to the campus in scope, so the head office creates records
        (a learner, a teacher, a member of staff) instead of only reading."""
        head = self.head()
        self.client.force_login(head)
        pages = {
            "group_students": ("Add student", "Student ID numbers"),
            "group_staff": ("Add teacher", "Add staff and logins"),
            "group_academics": ("Create exam", "Exam results"),
            "group_attendance": ("Attendance records", "Attendance report"),
            "group_finance": ("Record fee", "Fee defaulters"),
            "group_members": ("Add staff and logins", "Staff permissions"),
            "group_audit": ("Activity log", "Staff permissions"),
            "group_reports": ("Open school admin", "Exam results"),
        }
        for name, labels in pages.items():
            with self.subTest(page=name):
                body = self.client.get(
                    reverse(name), {"campus": self.school_a.pk}
                ).content.decode()
                self.assertIn('class="gh-actionbar"', body)
                for label in labels:
                    self.assertIn(label, body)
                self.assertIn(
                    f"campus={self.school_a.pk}", body,
                    "action buttons must carry the campus in scope")

                # With every campus in scope the strip asks for a campus
                # instead of silently writing to one of them.
                body = self.client.get(reverse(name)).content.decode()
                self.assertIn("Choose a campus in the scope bar", body)

    def test_head_office_opens_every_creation_tool_in_the_action_strip(self):
        """The strip's destinations are the live school-admin tools: adding a
        learner issues the next admission number, adding a teacher creates the
        staff record and login — all for the campus in scope."""
        head = self.head()
        self.client.force_login(head)
        for name in ("add_student", "student_id_format", "add_teacher",
                     "teachers_and_staff", "add_exam", "exam_history",
                     "attendance_list", "attendance_report", "add_fee",
                     "defaulters", "admin_activity_log"):
            with self.subTest(view=name):
                response = self.client.get(
                    reverse(name), {"campus": self.school_b.pk})
                self.assertEqual(
                    response.status_code, 200,
                    f"{name} -> {response.status_code} "
                    f"{response.get('Location', '')}")

        # The ID-number editor is that campus's own format, not the login's.
        response = self.client.get(
            reverse("student_id_format"), {"campus": self.school_b.pk})
        self.assertEqual(response.context["idf"]["school"]["id"],
                         self.school_b.pk)

    def test_head_office_edits_a_learner_and_a_staff_record_by_row(self):
        from .models import StaffRecord

        student = Student.objects.create(
            school=self.school_b, student_id="RB-EDIT", name="Beta Edit")
        staff = StaffRecord.objects.create(
            school=self.school_b, name="Beta Clerk", role="Secretary")
        head = self.head()
        self.client.force_login(head)

        body = self.client.get(
            reverse("group_students"), {"campus": self.school_b.pk}
        ).content.decode()
        self.assertIn(
            f"{reverse('edit_student', args=[student.pk])}?campus={self.school_b.pk}",
            body)

        body = self.client.get(
            reverse("group_staff"), {"campus": self.school_b.pk}
        ).content.decode()
        self.assertIn(
            f"{reverse('teachers_and_staff')}?tab=staff&campus={self.school_b.pk}",
            body)

        # The row link opens the learner's edit form on that campus.
        response = self.client.get(
            reverse("edit_student", args=[student.pk]),
            {"campus": self.school_b.pk})
        self.assertEqual(response.status_code, 200)

    def test_head_office_holds_the_module_action_rights(self):
        """Module action gates that used to require ``role == "admin"`` now
        recognise a linked group head office, and still refuse a bare
        group_admin with no group."""
        from modules.accommodation.views import has_school_admin_rights
        from modules.boardroom.views import _is_school_admin as boardroom_admin
        from modules.discipline.views import _is_admin as discipline_admin

        head = self.head()
        self.assertTrue(discipline_admin(head))
        self.assertTrue(boardroom_admin(head))
        self.assertTrue(has_school_admin_rights(head))

        stray = User.objects.create_user(
            username="stray_module", password="pass", role="group_admin")
        self.assertFalse(discipline_admin(stray))
        self.assertFalse(boardroom_admin(stray))
        self.assertFalse(has_school_admin_rights(stray))

    def test_group_overview_totals_stay_cumulative_with_a_campus_in_scope(self):
        """A head office reports the group, not one campus: choosing a campus
        narrows the charts and highlights its row but never replaces the
        cumulative figures, and the quick actions name the campus they open."""
        Student.objects.create(
            school=self.school_a, student_id="KA-1", name="Alpha One")
        Student.objects.create(
            school=self.school_a, student_id="KA-2", name="Alpha Two")
        Student.objects.create(
            school=self.school_b, student_id="KB-1", name="Beta One")
        self.client.force_login(self.head())

        whole = self.client.get(reverse("group_console"))
        one = self.client.get(reverse("group_console"),
                              {"campus": self.school_b.pk})

        self.assertEqual(whole.context["kpi_students"], 3)
        self.assertEqual(one.context["kpi_students"], 3)
        self.assertEqual(one.context["scope_row"]["students"], 1)
        self.assertIn("highlighted", one.context["scope_note"])

        # A campus pins the quick actions to that campus; All campuses opens
        # the group's collective page for the same desk, so no button goes
        # dead and none silently points at the first school.
        self.assertNotIn('aria-disabled="true"', one.content.decode())
        self.assertNotIn('aria-disabled="true"', whole.content.decode())
        self.assertIn(
            f"{reverse('analytics_dashboard')}?campus={self.school_b.pk}",
            one.content.decode(),
            "quick actions must carry the campus in scope")
        whole_body = whole.content.decode()
        for group_page in ("group_academics", "group_staff",
                           "group_attendance", "election_list"):
            self.assertIn(f'href="{reverse(group_page)}', whole_body,
                          f"All campuses must open {group_page}")
        self.assertIn("#uploads", whole_body)
        self.assertIn("#approvals", whole_body)

    def test_group_overview_list_cards_page_seven_rows_at_a_time(self):
        """Every list card on the head-office dashboard carries the seven-a-page
        pager — the bar lists included — so a group that keeps growing never
        stretches the page."""
        for index in range(12):
            Student.objects.create(
                school=self.school_a, student_id=f"PG-{index}",
                name=f"Pager Learner {index}")
        Student.objects.create(
            school=self.school_b, student_id="PG-B", name="Pager Beta")
        self.client.force_login(self.head())

        body = self.client.get(reverse("group_console")).content.decode()
        self.assertGreaterEqual(body.count("data-gh-pager"), 6)
        self.assertIn('data-page-size="7"', body)
        self.assertNotIn('data-page-size="10"', body)
        # The fee bars are a list too, and used to grow without a pager.
        self.assertIn('data-pager-item=".gh-bar-row"', body)

    def test_every_group_list_card_pages_seven_rows_at_a_time(self):
        """The seven-row pager is not just the overview: every list card on
        every group head-office page opts in, one pager per table."""
        self.client.force_login(self.head())
        pages = (
            "group_members", "group_audit", "group_finance",
            "group_attendance", "group_academics", "group_reports",
            "group_students", "group_staff",
        )
        for name in pages:
            with self.subTest(page=name):
                body = self.client.get(reverse(name)).content.decode()
                tables = body.count("<table")
                self.assertGreaterEqual(tables, 1, f"{name} should list rows")
                # The shared script names the attribute too; the markup
                # attribute is the one followed by a space.
                self.assertEqual(
                    body.count("data-gh-pager "), tables,
                    f"every table card on {name} must carry the pager")
                self.assertEqual(
                    body.count('data-page-size="7"'), tables,
                    f"every pager on {name} must page seven rows")
                self.assertEqual(
                    body.count("data-pager-item="), tables,
                    f"every pager on {name} must name its row selector")

    def test_group_overview_keeps_reports_in_the_reports_menu(self):
        """The overview's own hero carries no reports shortcut; the exports
        live on the Group reports page, between Back to overview and print."""
        self.client.force_login(self.head())
        overview = self.client.get(reverse("group_console")).content.decode()
        self.assertNotIn(
            f'class="gh-btn" href="{reverse("group_reports")}"', overview,
            "the overview must not repeat the reports button by the profile")

        reports = self.client.get(reverse("group_reports")).content.decode()
        back = reports.index("Back to overview")
        menu = reports.index('class="gh-reports"')
        printable = reports.index("Print / save PDF")
        self.assertLess(back, menu)
        self.assertLess(menu, printable)

    def test_group_head_sets_break_times_for_the_campus_in_scope(self):
        """Breaks are a school's own decision, so the head office edits them
        for the campus it is working in instead of only reading them."""
        from .models import TimetableBreak

        self.client.force_login(self.head())
        page = self.client.get(
            reverse("timetable_grid"), {"campus": self.school_b.pk})
        body = page.content.decode()
        self.assertIn("Edit break times", body)
        self.assertIn(self.school_b.name, body)

        response = self.client.post(reverse("edit_timetable_breaks"), {
            "campus": self.school_b.pk,
            "start_tea": "10:20", "end_tea": "10:40", "active_tea": "on",
            "start_large": "12:30", "end_large": "13:10",
            "active_large": "on",
            "start_games": "15:00", "end_games": "15:30",
            "active_games": "on",
            "start_remedial": "16:00", "end_remedial": "16:45",
        })
        self.assertEqual(response.status_code, 302)
        tea = TimetableBreak.objects.get(school=self.school_b, kind="tea")
        self.assertEqual(tea.start_time.strftime("%H:%M"), "10:20")
        self.assertTrue(tea.is_active)
        self.assertFalse(
            TimetableBreak.objects.filter(school=self.school_a).exists(),
            "a campus's break times must not leak to its sibling campuses")

    def test_head_office_top_bar_carries_the_theme_toggle(self):
        """The school dashboard's light/dark switch sits beside the profile
        there; the head office header offers the same control."""
        self.client.force_login(self.head())
        body = self.client.get(reverse("group_console")).content.decode()
        self.assertIn("gh-theme-btn", body)
        self.assertIn("toggleTheme()", body)
        self.assertLess(
            body.index("gh-theme-btn"), body.index('class="gh-avatar"'),
            "the theme button belongs beside the profile avatar")

    def test_head_office_header_shows_the_uploaded_picture(self):
        """A picture uploaded from Edit Profile is the header avatar, not the
        initials it used to fall back to on the group pages."""
        media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_root, True)
        with override_settings(MEDIA_ROOT=media_root):
            head = self.head()
            head.image = SimpleUploadedFile(
                "head-office.png",
                base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4"
                    "nGNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="),
                content_type="image/png")
            head.save()
            self.client.force_login(head)

            body = self.client.get(reverse("group_console")).content.decode()
            self.assertIn('class="gh-avatar"', body)
            self.assertIn(reverse("my_avatar"), body)

    def test_group_sidebar_has_academic_hub_without_exam_items(self):
        """The head-office sidebar keeps one Academic Hub item like the school
        admin dashboard; Joint Exams and Exam Results live inside its tabs."""
        from .group_office import nav_sections

        sections = nav_sections(
            self.head(), self.school_a, "academics",
            set(self.group.plan.modules or []))
        items = [item for section in sections for item in section["items"]]
        keys = {item["key"] for item in items}
        labels = {item["label"] for item in items}
        self.assertIn("academics", keys)
        academic = next(item for item in items if item["key"] == "academics")
        self.assertEqual(academic["label"], "Academic Hub")
        self.assertEqual(academic["url"], reverse("group_academics"))
        self.assertNotIn("exam_results", keys)
        self.assertNotIn("Joint Exams", labels)
        self.assertNotIn("Exam Results", labels)

    def test_group_academic_hub_tabs_and_school_drill_links(self):
        """All three Academic Hub tabs share the hub shell, keep the campus in
        scope, and offer school drill links without changing their own URLs."""
        self.client.force_login(self.head())
        campus_qs = f"?campus={self.school_a.pk}"
        for page, active_tab in (
                ("group_academics", "overview"),
                ("group_joint_exams", "joint"),
                ("group_exam_results", "results")):
            with self.subTest(page=page):
                response = self.client.get(
                    reverse(page), {"campus": self.school_a.pk})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["hub_tab"], active_tab)
                body = response.content.decode()
                self.assertIn("Academic hub", body)
                self.assertIn("Drill into a school", body)
                self.assertIn("All campuses", body)
                for label in ("Overview", "Joint Exams", "Exam Results"):
                    self.assertIn(label, body)
                self.assertIn(reverse("group_academics") + campus_qs, body)
                self.assertIn(reverse("group_joint_exams") + campus_qs, body)
                self.assertIn(reverse("group_exam_results") + campus_qs, body)
                self.assertIn(
                    f'href="{reverse(page)}{campus_qs}"', body,
                    "the selected school drill link must keep the current tab")

        # The overview campus row drills into that school's Academic Hub.
        body = self.client.get(
            reverse("group_academics"), {"campus": self.school_b.pk}
        ).content.decode()
        self.assertIn(
            f'href="{reverse("group_academics")}?campus={self.school_b.pk}"',
            body)

    def test_group_academic_hub_lists_uploads_from_every_campus(self):
        """The All campuses academic hub lists marks imports from each school,
        so Upload Summary is not a dead end when no campus is in scope."""
        ResultUpload.objects.create(
            school=self.school_a, original_filename="alpha-marks.xlsx",
            saved_count=12)
        ResultUpload.objects.create(
            school=self.school_b, original_filename="beta-marks.xlsx",
            saved_count=7)
        self.client.force_login(self.head())

        body = self.client.get(reverse("group_academics")).content.decode()
        self.assertIn("alpha-marks.xlsx", body)
        self.assertIn("beta-marks.xlsx", body)
        self.assertIn('id="uploads"', body)
        self.assertIn('id="approvals"', body)

    def test_group_reports_export_covers_every_campus_and_only_this_group(self):
        """All campuses exports one workbook: a group summary plus a sheet per
        campus, and never a school outside the group."""
        import io

        from openpyxl import load_workbook

        Student.objects.create(
            school=self.school_a, student_id="XA-1", name="Alpha Export")
        Student.objects.create(
            school=self.school_b, student_id="XB-1", name="Beta Export")
        outsider = School.objects.create(name="Outside Academy")
        Student.objects.create(
            school=outsider, student_id="XO-1", name="Outside Learner")

        self.client.force_login(self.head())
        response = self.client.get(
            reverse("group_report_export", args=("students", "excel")))
        self.assertEqual(response.status_code, 200)

        wb = load_workbook(io.BytesIO(response.content))
        self.assertIn("Group summary", wb.sheetnames)
        self.assertIn(self.school_a.name, wb.sheetnames)
        self.assertIn(self.school_b.name, wb.sheetnames)

        cells = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                cells.extend(str(c) for c in row if c is not None)
        joined = " ".join(cells)
        self.assertIn("Alpha Export", joined)
        self.assertIn("Beta Export", joined)
        self.assertNotIn("Outside Learner", joined)
        self.assertNotIn("Outside Academy", joined)

        # The Reports menu sits on the printable Group reports page, next to
        # Back to overview, and carries the scope.
        body = self.client.get(
            reverse("group_reports"), {"campus": self.school_b.pk}
        ).content.decode()
        self.assertIn(
            f"{reverse('group_report_export', args=('students', 'excel'))}"
            f"?campus={self.school_b.pk}", body)
        self.assertIn("Back to overview", body)
        self.assertNotIn(
            "gh-reports",
            self.client.get(reverse("group_students")).content.decode(),
            "the top bar keeps no reports menu")

    def test_academic_report_exports_each_campus_latest_exam(self):
        """Academic Performance needs an exam. Without one the group workbook
        used to write empty sheets; each campus now contributes its latest
        exam, the same fallback the school admin's export uses."""
        import io

        from openpyxl import load_workbook

        from .models import Exam, Result, Subject

        subject = Subject.objects.create(school=self.school_a, name="Maths")
        old = Exam.objects.create(
            name="Term 1 Exam", year=2026, school=self.school_a)
        latest = Exam.objects.create(
            name="Term 3 Exam", year=2026, school=self.school_a)
        student = Student.objects.create(
            school=self.school_a, student_id="AE-1", name="Exam Learner")
        Result.objects.create(
            school=self.school_a, student=student, subject=subject,
            exam=old, marks=41)
        Result.objects.create(
            school=self.school_a, student=student, subject=subject,
            exam=latest, marks=83)

        self.client.force_login(self.head())
        response = self.client.get(
            reverse("group_report_export", args=("academic", "excel")))
        self.assertEqual(response.status_code, 200)

        wb = load_workbook(io.BytesIO(response.content))
        sheet = wb[self.school_a.name]
        cells = [c.value for row in sheet.iter_rows() for c in row
                 if c.value is not None]
        self.assertIn("Exam Learner", cells)
        self.assertIn("Term 3 Exam", " ".join(str(c) for c in cells))
        self.assertIn(83, cells)
        self.assertNotIn(41, cells)

        # A specific exam can be pinned for the campus that owns it.
        response = self.client.get(
            reverse("group_report_export", args=("academic", "excel")),
            {"campus": self.school_a.pk, "exam": old.pk})
        self.assertEqual(response.status_code, 200)
        wb = load_workbook(io.BytesIO(response.content))
        cells = [c.value for ws in wb.worksheets for row in ws.iter_rows()
                 for c in row if c.value is not None]
        self.assertIn(41, cells)
        self.assertNotIn(83, cells)

    def test_academic_export_says_when_a_campus_has_no_exam(self):
        """A campus with no exam must not look like a failed export: its sheet
        says so plainly, in the group workbook and the campus export."""
        import io

        from openpyxl import load_workbook

        from .models import Exam, Result, Subject

        # Beta has a learner but no exam at all; Alpha has both.
        Student.objects.create(
            school=self.school_b, student_id="NOEX-1", name="No Exam Learner")
        subject = Subject.objects.create(school=self.school_a, name="Maths")
        exam = Exam.objects.create(
            name="Term 3 Exam", year=2026, school=self.school_a)
        learner = Student.objects.create(
            school=self.school_a, student_id="EX-1", name="Has Exam Learner")
        Result.objects.create(
            school=self.school_a, student=learner, subject=subject,
            exam=exam, marks=70)

        self.client.force_login(self.head())
        url = reverse("group_report_export", args=("academic", "excel"))
        wb = load_workbook(io.BytesIO(self.client.get(url).content))

        def sheet_text(sheet):
            return " ".join(
                str(c.value) for row in sheet.iter_rows() for c in row
                if c.value is not None)

        beta = sheet_text(wb[self.school_b.name])
        self.assertIn("No exam on file", beta)
        self.assertNotIn("No Exam Learner", beta)

        alpha = sheet_text(wb[self.school_a.name])
        self.assertIn("Has Exam Learner", alpha)
        self.assertNotIn("No exam on file", alpha)

        # A single-campus export carries the same note, above the table.
        response = self.client.get(url, {"campus": self.school_b.pk})
        wb = load_workbook(io.BytesIO(response.content))
        text = " ".join(str(c.value) for ws in wb.worksheets
                        for row in ws.iter_rows() for c in row
                        if c.value is not None)
        self.assertIn("No exam on file", text)

        # The PDF says it in the heading rather than leaving a blank table
        # unlabelled.
        response = self.client.get(
            reverse("group_report_export", args=("academic", "pdf")),
            {"campus": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get("Content-Type"), "application/pdf")

    def test_academic_report_ignores_an_exam_outside_the_group(self):
        import io

        from openpyxl import load_workbook

        from .models import Exam, Result, Subject

        outsider = School.objects.create(name="Outside Academy")
        outsider_exam = Exam.objects.create(
            name="Outside Exam", year=2026, school=outsider)
        subject = Subject.objects.create(school=self.school_a, name="Maths")
        latest = Exam.objects.create(
            name="Term 3 Exam", year=2026, school=self.school_a)
        student = Student.objects.create(
            school=self.school_a, student_id="AF-1", name="Inside Learner")
        Result.objects.create(
            school=self.school_a, student=student, subject=subject,
            exam=latest, marks=77)
        Result.objects.create(
            school=outsider, student=Student.objects.create(
                school=outsider, student_id="OF-1", name="Outside Learner"),
            subject=Subject.objects.create(school=outsider, name="Maths"),
            exam=outsider_exam, marks=99)

        self.client.force_login(self.head())
        response = self.client.get(
            reverse("group_report_export", args=("academic", "excel")),
            {"campus": self.school_a.pk, "exam": outsider_exam.pk})
        self.assertEqual(response.status_code, 200)
        wb = load_workbook(io.BytesIO(response.content))
        cells = [c.value for ws in wb.worksheets for row in ws.iter_rows()
                 for c in row if c.value is not None]
        joined = " ".join(str(c) for c in cells)
        self.assertIn("Inside Learner", joined)
        self.assertNotIn("Outside Learner", joined)
        self.assertNotIn("Outside Exam", joined)

    def test_dated_report_export_applies_the_range_per_campus_and_summary(self):
        """The head-office export takes the same optional From/To range as the
        school admin's: each campus sheet holds only that period, and the
        group summary reports the same period per campus."""
        import io

        from openpyxl import load_workbook

        from .models import Attendance
        from .report_exports import DATED_REPORTS

        self.assertIn("attendance", DATED_REPORTS)
        student = Student.objects.create(
            school=self.school_a, student_id="AT-1", name="Range Learner")
        Attendance.objects.create(
            student=student, date=date(2026, 1, 5), status="Present")
        Attendance.objects.create(
            student=student, date=date(2026, 2, 5), status="Absent")

        self.client.force_login(self.head())
        url = reverse("group_report_export", args=("attendance", "excel"))

        # No range: both marks are exported and the summary has no range column.
        wb = load_workbook(io.BytesIO(self.client.get(url).content))
        summary = wb["Group summary"]
        headers = [summary.cell(row=3, column=i).value
                   for i in range(1, summary.max_column + 1)]
        self.assertNotIn("Records in range", headers)
        self.assertEqual(wb[self.school_a.name].max_row - 3, 2)

        # January only: one mark on the campus sheet, and the summary counts it.
        response = self.client.get(
            url, {"start": "2026-01-01", "end": "2026-01-31"})
        self.assertEqual(response.status_code, 200)
        wb = load_workbook(io.BytesIO(response.content))
        summary = wb["Group summary"]
        last = summary.max_column
        self.assertEqual(summary.cell(row=3, column=last).value,
                         "Records in range")
        counts = {
            summary.cell(row=r, column=1).value:
                summary.cell(row=r, column=last).value
            for r in range(4, summary.max_row + 1)
        }
        self.assertEqual(counts[self.school_a.name], 1)
        self.assertEqual(counts["Group total"], 1)
        self.assertEqual(wb[self.school_a.name].max_row - 3, 1)
        self.assertIn("2026-01-01 to 2026-01-31",
                      str(wb[self.school_a.name]["A2"].value))

        # A campus-scoped dated export also carries the range.
        response = self.client.get(
            url, {"campus": self.school_a.pk,
                  "start": "2026-02-01", "end": "2026-02-28"})
        wb = load_workbook(io.BytesIO(response.content))
        rows = [c.value for ws in wb.worksheets for row in ws.iter_rows()
                for c in row if c.value is not None]
        self.assertIn("Absent", rows)
        self.assertNotIn("Present", rows)

        # The menu offers the range on dated reports only.
        body = self.client.get(reverse("group_reports")).content.decode()
        self.assertIn('id="ghRepFrom"', body)
        self.assertIn('id="ghRepTo"', body)
        self.assertIn('data-dated="1"', body)
        self.assertIn("2026-02-01 to 2026-02-28",
                      str(wb.worksheets[0]["A3"].value))

    def test_every_needs_exam_report_is_handled_by_the_group_export(self):
        """Only Academic Performance is flagged needs_exam today; if another is
        added it must not be exported without its exam."""
        from .report_exports import REPORTS

        requiring = [r["key"] for r in REPORTS if r.get("needs_exam")]
        self.assertEqual(requiring, ["academic"])

    def test_a_campus_report_export_holds_only_that_campus(self):
        import io

        from openpyxl import load_workbook

        Student.objects.create(
            school=self.school_a, student_id="YA-1", name="Alpha Only")
        Student.objects.create(
            school=self.school_b, student_id="YB-1", name="Beta Only")
        self.client.force_login(self.head())

        response = self.client.get(
            reverse("group_report_export", args=("students", "excel")),
            {"campus": self.school_a.pk})
        self.assertEqual(response.status_code, 200)

        wb = load_workbook(io.BytesIO(response.content))
        cells = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                cells.extend(str(c) for c in row if c is not None)
        joined = " ".join(cells)
        self.assertIn("Alpha Only", joined)
        self.assertNotIn("Beta Only", joined)

    def test_group_reports_page_follows_the_campus_scope(self):
        self.client.force_login(self.head())
        response = self.client.get(
            reverse("group_reports"), {"campus": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["scope_campus"], self.school_b)
        self.assertEqual(
            [row["school"] for row in response.context["academics"]["campus_rows"]],
            [self.school_b])

    def test_group_reports_page_takes_an_optional_range(self):
        """The printable report honours the same From/To range as the export
        menu, per campus, and stays all time when no dates are given."""
        from datetime import datetime

        from django.utils import timezone as dj_timezone

        from .models import Attendance, Exam, Fee, Result, Subject

        student = Student.objects.create(
            school=self.school_a, student_id="RP-1", name="Range Learner")
        Attendance.objects.create(
            student=student, date=date(2026, 1, 5), status="Present")
        Attendance.objects.create(
            student=student, date=date(2026, 3, 5), status="Absent")
        Fee.objects.create(
            school=self.school_a, student=student, amount=Decimal("100"),
            date_paid=dj_timezone.make_aware(datetime(2026, 1, 6, 9, 0)))
        subject = Subject.objects.create(school=self.school_a, name="Maths")
        exam = Exam.objects.create(
            name="Range Exam", year=2026, school=self.school_a)
        Result.objects.create(
            school=self.school_a, student=student, subject=subject,
            exam=exam, marks=80)

        self.client.force_login(self.head())
        url = reverse("group_reports")

        # No dates: all time, so both attendance marks and the December result
        # are included even though they fall outside the dashboard's 30 days.
        whole = self.client.get(url)
        self.assertEqual(whole.status_code, 200)
        self.assertEqual(whole.context["metrics"]["attendance_note"], "all time")
        self.assertAlmostEqual(
            float(whole.context["metrics"]["totals"]["attendance_pct"]), 50.0)
        self.assertEqual(whole.context["metrics"]["totals"]["collected"],
                         Decimal("100"))
        self.assertEqual(whole.context["academics"]["results"], 1)

        # January only: one attendance mark and the January payment count, the
        # March absence and the result recorded later do not.
        january = self.client.get(
            url, {"start": "2026-01-01", "end": "2026-01-31"})
        self.assertEqual(january.status_code, 200)
        self.assertEqual(january.context["range_label"],
                         "2026-01-01 to 2026-01-31")
        self.assertAlmostEqual(
            float(january.context["metrics"]["totals"]["attendance_pct"]), 100.0)
        self.assertEqual(january.context["metrics"]["totals"]["collected"],
                         Decimal("100"))
        self.assertEqual(january.context["academics"]["results"], 0)
        self.assertEqual(january.context["finance"]["counts"]["invoices"], 0)
        self.assertIn("2026-01-01 to 2026-01-31",
                      january.content.decode())

        # A reversed or partial range is normalised, never an error page.
        reversed_range = self.client.get(
            url, {"start": "2026-01-31", "end": "2026-01-01"})
        self.assertEqual(reversed_range.status_code, 200)
        self.assertEqual(reversed_range.context["range_label"],
                         "2026-01-01 to 2026-01-31")
        self.assertEqual(self.client.get(url, {"start": "not-a-date"})
                         .status_code, 200)

    def test_connect_form_link_carries_the_campus_in_scope(self):
        """A group head office works one campus at a time, so the Admissions
        "Connect a form" button names the campus instead of relying on the
        campus remembered in the session. A plain school admin gets the
        ordinary link."""
        head = self.head()
        self.client.force_login(head)
        body = self.client.get(
            reverse("module_admissions:connections"),
            {"campus": self.school_b.pk}).content.decode()
        new_url = reverse("module_admissions:connection_new")
        self.assertIn(f'{new_url}?campus={self.school_b.pk}', body)

        solo = School.objects.create(name="Solo Academy", code="SOLO")
        admin = User.objects.create_user(
            username="solo_admin", password="pass", role="admin",
            school=solo)
        self.client.force_login(admin)
        body = self.client.get(
            reverse("module_admissions:connections")).content.decode()
        self.assertIn(f'href="{new_url}"', body)
        self.assertNotIn(f'{new_url}?campus=', body)

    def test_group_head_can_edit_its_own_profile(self):
        head = self.head()
        self.client.force_login(head)

        response = self.client.get(reverse("edit_profile"))
        self.assertEqual(response.status_code, 200)

        response = self.client.post(reverse("edit_profile"), {
            "first_name": "Group", "last_name": "Head",
            "email": "grouphead@example.com",
        })
        self.assertRedirects(
            response, reverse("group_console"),
            fetch_redirect_response=False)
        head.refresh_from_db()
        self.assertEqual(head.first_name, "Group")
        self.assertEqual(head.email, "grouphead@example.com")

    def test_group_admin_without_a_group_gets_no_admin_rights(self):
        """The role alone must not stand in for a real group membership."""
        from .group_access import is_group_head
        from .views import has_perm_flag

        stray = User.objects.create_user(
            username="straygroupadmin", password="pass", role="group_admin")
        self.assertFalse(is_group_head(stray))
        self.assertFalse(has_perm_flag(stray, "students"))

        self.client.force_login(stray)
        response = self.client.get(reverse("teacher_attendance"))
        self.assertNotEqual(response.status_code, 200)

    def test_group_console_shows_every_campus_and_group_totals(self):
        Student.objects.create(
            school=self.school_a, student_id="GC-1", name="Alpha One")
        Student.objects.create(
            school=self.school_b, student_id="GC-2", name="Beta One")
        Fee.objects.create(
            school=self.school_a,
            student=Student.objects.get(student_id="GC-1"),
            amount=Decimal("12000"), term="Term 1", category="Fee",
            payment_method="Cash")
        self.client.force_login(self.head())

        response = self.client.get(reverse("group_console"))
        self.assertEqual(response.status_code, 200)
        totals = response.context["campus_totals"]
        self.assertEqual(totals["campuses"], 2)
        self.assertEqual(totals["students"], 2)
        self.assertEqual(totals["collected"], Decimal("12000"))
        self.assertContains(response, self.school_a.name)
        self.assertContains(response, self.school_b.name)

    def test_group_store_manager_opens_the_store_desk_per_campus(self):
        manager = User.objects.create_user(
            username="groupstore", password="pass", role="staff",
            school=self.school_a, school_group=self.group)
        StaffRecord.objects.create(
            user=manager, school=self.school_a, name="Group Store Manager",
            role="Store Manager")
        self.client.force_login(manager)

        response = self.client.get(reverse("module_erp:store_dashboard"))
        self.assertIn(response.status_code, (200, 302))
        if response.status_code == 302:
            self.assertNotIn("/login", response["Location"])

        response = self.client.get(
            reverse("module_erp:store_dashboard"),
            {"campus": self.school_b.pk})
        self.assertIn(response.status_code, (200, 302))

    def test_group_store_manager_keeps_the_store_desk_and_loses_finance(self):
        """Typing a finance URL must not open the accountant's numbers."""
        manager = self._group_persona("iso.store", "Store Manager")
        self.client.force_login(manager)

        self.assertEqual(self.client.get(reverse("store_dashboard")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("export_store_pdf")).status_code, 200)

        for name in ("fee_report", "fee_structure", "add_fee",
                     "generate_invoice"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("group_store"))
        receipt = self.client.get(reverse("generate_receipt", args=[1]))
        self.assertEqual(receipt.status_code, 302)
        self.assertEqual(receipt["Location"], reverse("group_store"))

    def test_group_accountant_keeps_finance_and_loses_the_store_desk(self):
        accountant = self._group_persona("iso.acct", "Accountant")
        self.client.force_login(accountant)

        for name in ("fee_report", "fee_structure", "add_fee",
                     "generate_invoice", "accountant_dashboard"):
            with self.subTest(page=name):
                self.assertEqual(
                    self.client.get(reverse(name)).status_code, 200)

        for name in ("store_dashboard", "export_store_pdf"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("group_finance"))

    def test_group_chef_loses_the_store_and_finance_desks(self):
        chef = self._group_persona("iso.chef", "School Chef")
        self.client.force_login(chef)

        for name in ("store_dashboard", "export_store_pdf", "fee_report",
                     "fee_structure", "add_fee", "generate_invoice"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("group_kitchen"))

        # The chef keeps the kitchen console they own.
        kitchen = self.client.get(
            reverse("module_erp:dashboard") + "?section=kitchen&tab=today")
        self.assertEqual(kitchen.status_code, 200)

    def test_head_office_opens_the_store_and_finance_desks(self):
        self.client.force_login(self.head())
        for name in ("store_dashboard", "fee_report", "fee_structure",
                     "add_fee", "generate_invoice", "accountant_dashboard"):
            with self.subTest(page=name):
                self.assertEqual(
                    self.client.get(reverse(name)).status_code, 200)

    def test_granted_staff_keep_the_store_desk(self):
        """The gate decides the desk, not the persona: an admin grant counts."""
        from .models import ModulePermission

        clerk = User.objects.create_user(
            username="iso.clerk", password="pass", role="staff",
            school=self.school_a, school_group=self.group)
        StaffRecord.objects.create(
            user=clerk, school=self.school_a, name="Store Clerk",
            role="Store Keeper")
        ModulePermission.objects.create(
            user=clerk, module="store", can_view=True)

        self.client.force_login(clerk)
        self.assertEqual(
            self.client.get(reverse("store_dashboard")).status_code, 200)

    def _group_persona(self, username, staff_role):
        user = User.objects.create_user(
            username=username, password="pass", role="staff",
            school=self.school_a, school_group=self.group)
        StaffRecord.objects.create(
            user=user, school=self.school_a, name=staff_role, role=staff_role)
        return user

    def test_group_store_desk_lists_every_campus_and_drills_in(self):
        manager = self._group_persona("group.store.desk", "Store Manager")
        self.client.force_login(manager)

        response = self.client.get(reverse("group_store"))
        self.assertEqual(response.status_code, 200)
        rows = response.context["campus_rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(response.context["totals"]["campuses"], 2)
        for row in rows:
            self.assertIn(f"campus={row['school'].pk}", row["desk_url"])
            self.assertIn("/modules/erp/store/", row["desk_url"])
        # The cumulative desk is the persona's home, not one campus.
        self.assertContains(response, "Every campus store")

    def test_group_kitchen_desk_lists_every_campus_and_drills_in(self):
        chef = self._group_persona("group.kitchen.desk", "School Chef")
        self.client.force_login(chef)

        response = self.client.get(reverse("group_kitchen"))
        self.assertEqual(response.status_code, 200)
        rows = response.context["campus_rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(response.context["totals"]["campuses"], 2)
        for row in rows:
            self.assertIn(f"campus={row['school'].pk}", row["desk_url"])
            self.assertIn("/modules/erp/chef/", row["desk_url"])
        self.assertContains(response, "Every campus kitchen")

    def test_group_store_manager_cannot_open_the_head_office(self):
        """The store manager sees the store, never the portfolio."""
        manager = self._group_persona("group.store.scope", "Store Manager")
        self.client.force_login(manager)

        for name in ("group_console", "group_students", "group_staff",
                     "group_finance", "group_members", "group_audit",
                     "group_reports"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("group_store"))

        response = self.client.get(reverse("group_store"))
        self.assertEqual(response.status_code, 200)
        labels = [item["label"]
                  for section in response.context["nav_sections"]
                  for item in section["items"]]
        self.assertIn("Store overview", labels)
        for hidden in ("Group overview", "Group members", "Group audit",
                       "Group reports", "Accountant Dashboard",
                       "Kitchen overview"):
            self.assertNotIn(hidden, labels)

    def test_group_personas_only_open_their_own_desk(self):
        cases = (
            ("scope.acct", "Accountant", "group_finance", "group_store"),
            ("scope.chef", "School Chef", "group_kitchen", "group_finance"),
        )
        for username, staff_role, own, other in cases:
            user = self._group_persona(username, staff_role)
            with self.subTest(role=staff_role):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse(own)).status_code, 200)
                self.assertEqual(
                    self.client.get(reverse(other)).status_code, 302)
                self.assertEqual(
                    self.client.get(reverse("group_console")).status_code, 302)

    def test_each_cumulative_page_explains_the_campus_desk_rights(self):
        """The Desk links act like the campus's own desk; say so in the page."""
        self.client.force_login(self.head())
        for name in ("group_store", "group_kitchen", "group_finance"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, "same rights")
                self.assertContains(response, "Each campus")
                self.assertContains(response, "Scope bar")

    def test_group_campus_tables_keep_the_campus_and_desk_columns(self):
        self.client.force_login(self.head())
        for name in ("group_finance", "group_store", "group_kitchen"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertContains(
                    response, 'class="gh-table gh-campus-table"')

    def test_group_personas_land_on_their_cumulative_desk(self):
        from .group_access import group_home_name
        from .portal_views import _home_for_role_live

        accountant = self._group_persona("land.accountant", "Accountant")
        manager = self._group_persona("land.store", "Store Manager")
        chef = self._group_persona("land.chef", "School Chef")

        self.assertEqual(group_home_name(accountant), "group_finance")
        self.assertEqual(group_home_name(manager), "group_store")
        self.assertEqual(group_home_name(chef), "group_kitchen")
        self.assertEqual(_home_for_role_live(accountant), "group_finance")
        self.assertEqual(_home_for_role_live(manager), "group_store")
        self.assertEqual(_home_for_role_live(chef), "group_kitchen")

    def test_group_finance_rows_open_the_campus_accountant_desk(self):
        self.client.force_login(self.head())
        response = self.client.get(reverse("group_finance"))
        self.assertEqual(response.status_code, 200)
        for row in response.context["campus_rows"]:
            self.assertIn(f"campus={row['school'].pk}", row["desk_url"])
            self.assertIn("/accountant/", row["desk_url"])

    def test_head_office_sidebar_lists_store_and_kitchen_overviews(self):
        self.client.force_login(self.head())
        response = self.client.get(reverse("group_console"))
        labels = [item["label"]
                  for section in response.context["nav_sections"]
                  for item in section["items"]]
        self.assertIn("Store overview", labels)
        self.assertIn("Kitchen overview", labels)

    def test_group_chef_reaches_the_kitchen_console(self):
        chef = User.objects.create_user(
            username="groupchef", password="pass", role="staff",
            school=self.school_a, school_group=self.group)
        StaffRecord.objects.create(
            user=chef, school=self.school_a, name="Group Chef",
            role="School Chef")
        self.client.force_login(chef)

        response = self.client.get(reverse("module_erp:chef_home"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("section=kitchen", response["Location"])

        kitchen = self.client.get(response["Location"])
        self.assertEqual(kitchen.status_code, 200)

    def test_quick_actions_open_the_group_page_named_by_the_button(self):
        """Each main-dashboard button opens the desk it names for the whole
        group — Analytics is analytics, not the academic hub — and every one
        of those pages really renders."""
        self.client.force_login(self.head())
        body = self.client.get(reverse("group_console")).content.decode()

        targets = {
            "Analytics": reverse("group_analytics"),
            "Exam Results": reverse("group_exam_results"),
            "Teacher Records": reverse("group_staff"),
            "Attendance Records": reverse("group_attendance") + "?tab=students",
            "Elections": reverse("election_list"),
            "Upload Summary": reverse("group_academics") + "#uploads",
            "Exam Approval": reverse("group_academics") + "#approvals",
        }
        for label, url in targets.items():
            with self.subTest(button=label):
                self.assertIn(f'href="{url}"', body,
                              f"{label} must open {url}")

        for url in (reverse("group_analytics"), reverse("group_exam_results"),
                    reverse("group_campuses"), reverse("group_staff"),
                    reverse("group_attendance"), reverse("election_list")):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200,
                                 f"{url} -> {response.status_code}")

    def test_campuses_sidebar_opens_the_campuses_page_not_the_overview(self):
        """Campuses is its own page: one card per school, no dashboard charts
        to load, and the row of desks that opens each campus."""
        from .group_office import nav_sections

        head = self.head()
        sections = nav_sections(
            head, self.school_a, "campuses",
            set(self.group.plan.modules or []))
        items = {item["key"]: item for section in sections
                 for item in section["items"]}
        self.assertEqual(items["campuses"]["url"], reverse("group_campuses"))
        self.assertTrue(items["campuses"]["active"])

        self.client.force_login(head)
        response = self.client.get(reverse("group_campuses"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('id="gh-kpis"', body)
        self.assertIn(self.school_a.name, body)
        self.assertIn(self.school_b.name, body)
        self.assertIn("School admin", body)
        # The directory is not the overview: no chart bundle, no report cards.
        self.assertNotIn("gh-chart-data", body)
        self.assertLess(len(response.content), 120000)

        one = self.client.get(
            reverse("group_campuses"), {"campus": self.school_b.pk})
        self.assertEqual(one.status_code, 200)
        self.assertEqual([row["school"] for row in one.context["rows"]],
                         [self.school_b])

    def test_analytics_button_opens_the_group_analytics_page(self):
        Student.objects.create(
            school=self.school_b, student_id="AN-1", name="Beta Analyst")
        self.client.force_login(self.head())

        whole = self.client.get(reverse("group_analytics"))
        self.assertEqual(whole.status_code, 200)
        body = whole.content.decode()
        self.assertIn("gh-chart-data", body)
        self.assertIn("Campus comparison", body)
        self.assertEqual(len(whole.context["campus_rows"]), 2)

        one = self.client.get(
            reverse("group_analytics"), {"campus": self.school_b.pk})
        self.assertEqual(one.status_code, 200)
        self.assertEqual([row["school"] for row in one.context["campus_rows"]],
                         [self.school_b])

    def test_group_analytics_is_the_collective_analytics_desk(self):
        """The sidebar's Data Analytics item and the main-dashboard Analytics
        button both open the group analytics page, not the group main page.
        The page covers every campus, keeps the school-admin tabs and stays on
        analytics for each tab."""
        from .group_office import nav_sections

        Student.objects.create(
            school=self.school_b, student_id="AN-2", name="Beta Analyst")
        head = self.head()
        sections = nav_sections(
            head, self.school_a, "data_analytics",
            set(self.group.plan.modules or []))
        items = {item["key"]: item for section in sections
                 for item in section["items"]}
        self.assertEqual(items["data_analytics"]["url"],
                         reverse("group_analytics"))
        self.assertTrue(items["data_analytics"]["active"])

        self.client.force_login(head)
        console = self.client.get(reverse("group_console")).content.decode()
        self.assertIn(reverse("group_analytics"), console)
        self.assertIn("Data Analytics", console)

        for tab in ("", "academics", "attendance", "finance", "campuses"):
            url = reverse("group_analytics")
            if tab:
                url += "?tab=" + tab
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertEqual(response.context["active_tab"], tab or "overview")
            body = response.content.decode()
            self.assertIn("gh-crumbs", body)
            self.assertIn(self.school_a.name, body)
            self.assertIn(self.school_b.name, body)
            # Never the group main dashboard.
            self.assertNotIn("Open a campus desk", body)
            self.assertNotIn('id="quick-actions"', body)
            if not tab:
                self.assertIn("Campus comparison", body)
                self.assertIn("gh-chart-data", body)
                self.assertEqual(len(response.context["campus_rows"]), 2)

    def test_exam_results_page_lists_approved_results_from_every_campus(self):
        """Exam Results is a real register across campuses, with group-wide
        filters, and only approved results appear."""
        from .models import Exam, Result, ResultApproval, Subject

        head = self.head()
        exam_a = Exam.objects.create(name="Midterm", year=2026, school=self.school_a)
        exam_b = Exam.objects.create(name="Midterm", year=2026, school=self.school_b)
        maths_a = Subject.objects.create(school=self.school_a, name="Mathematics")
        maths_b = Subject.objects.create(school=self.school_b, name="Mathematics")
        learner_a = Student.objects.create(
            school=self.school_a, student_id="EX-A", name="Alpha Examiner")
        learner_b = Student.objects.create(
            school=self.school_b, student_id="EX-B", name="Beta Examiner")
        for learner, exam, subject, marks in (
                (learner_a, exam_a, maths_a, 72),
                (learner_b, exam_b, maths_b, 48)):
            result = Result.objects.create(
                student=learner, subject=subject, exam=exam,
                school=learner.school, marks=marks, submitted_by=head)
            ResultApproval.objects.create(
                result=result, status="approved", submitted_by=head)

        self.client.force_login(head)
        response = self.client.get(reverse("group_exam_results"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["entries"], 2)
        self.assertEqual(response.context["average"], 60.0)
        body = response.content.decode()
        self.assertIn("Alpha Examiner", body)
        self.assertIn("Beta Examiner", body)
        self.assertIn("Midterm", body)

        narrowed = self.client.get(
            reverse("group_exam_results"), {"campus": self.school_b.pk})
        self.assertEqual(narrowed.context["entries"], 1)
        self.assertNotIn("Alpha Examiner", narrowed.content.decode())

        by_subject = self.client.get(
            reverse("group_exam_results"), {"subject": "Mathematics"})
        self.assertEqual(by_subject.context["entries"], 2)

    def test_group_exam_results_does_not_query_terms_per_row(self):
        """Exam Results joins each exam's term once, not once per row."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from .models import Exam, Result, ResultApproval, Subject, Term

        head = self.head()
        term_a = Term.objects.create(name="Term 1", school=self.school_a)
        term_b = Term.objects.create(name="Term 1", school=self.school_b)
        exam_a = Exam.objects.create(
            name="Midterm", year=2026, school=self.school_a, term=term_a)
        exam_b = Exam.objects.create(
            name="Midterm", year=2026, school=self.school_b, term=term_b)
        subject = Subject.objects.create(school=self.school_a, name="Maths")
        for index in range(12):
            school = self.school_a if index % 2 == 0 else self.school_b
            exam = exam_a if school == self.school_a else exam_b
            learner = Student.objects.create(
                school=school, student_id=f"PERF-{index}",
                name=f"Perf Learner {index}")
            result = Result.objects.create(
                student=learner, subject=subject, exam=exam,
                school=school, marks=50 + index, submitted_by=head)
            ResultApproval.objects.create(
                result=result, status="approved", submitted_by=head)

        self.client.force_login(head)
        self.client.get(reverse("group_exam_results"))  # warm caches
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse("group_exam_results"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["entries"], 12)
        term_queries = [q["sql"] for q in ctx.captured_queries
                        if 'FROM "results_term"' in q["sql"]]
        # One query may read the current term for the page header; the 12
        # result rows must not add one lazy term query each.
        self.assertLessEqual(len(term_queries), 1,
                             "terms must travel with the exam join, not one query per row")
        self.assertLessEqual(len(ctx), 35)

    def test_group_analytics_does_not_reload_campuses_per_helper(self):
        """Campuses are read once per request, so adding one does not grow SQL."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        head = self.head()
        self.client.force_login(head)
        self.client.get(reverse("group_analytics"))  # warm
        with CaptureQueriesContext(connection) as first:
            response = self.client.get(reverse("group_analytics"))
        self.assertEqual(response.status_code, 200)

        self.attach(self.group, self.school_c)
        with CaptureQueriesContext(connection) as second:
            response = self.client.get(reverse("group_analytics"))
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(
            len(second), len(first) + 2,
            "group analytics must use grouped campus queries, not one per campus",
        )
        self.assertLessEqual(len(second), 60)

    def test_head_office_adds_a_group_member_with_a_login(self):
        head = self.head()
        self.client.force_login(head)
        response = self.client.post(reverse("group_members"), {
            "action": "create", "first_name": "Mary", "last_name": "Njeri",
            "username": "mary.njeri", "email": "mary@example.com",
            "role": "admin", "campus": self.school_b.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertEqual(response.status_code, 302)
        member = User.objects.get(username="mary.njeri")
        self.assertEqual(member.school, self.school_b)
        self.assertEqual(member.school_group, self.group)
        self.assertEqual(member.role, "admin")
        self.assertEqual(member.get_full_name(), "Mary Njeri")
        self.assertTrue(member.must_change_password)
        self.assertTrue(
            self.client.login(username="mary.njeri", password="secret123"))

        # A head-office login is never pinned to one campus.
        self.client.force_login(head)
        self.client.post(reverse("group_members"), {
            "action": "create", "first_name": "Peter", "last_name": "Ochieng",
            "username": "peter.ochieng", "role": "group_admin",
            "campus": self.school_a.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        clearance = User.objects.get(username="peter.ochieng")
        self.assertIsNone(clearance.school)
        self.assertEqual(clearance.school_group, self.group)

        # A taken username is refused, with nothing created.
        self.client.post(reverse("group_members"), {
            "action": "create", "username": "mary.njeri", "role": "staff",
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertEqual(
            User.objects.filter(username__iexact="mary.njeri").count(), 1)

    def test_head_office_adds_a_bursar_for_a_campus(self):
        self.client.force_login(self.head())
        self.client.post(reverse("group_members"), {
            "action": "create", "first_name": "Bilha", "last_name": "Omondi",
            "username": "bilha.bursar", "email": "bilha@example.com",
            "role": "staff", "staff_role": "Accountant",
            "campus": self.school_b.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        member = User.objects.get(username="bilha.bursar")
        self.assertEqual(member.role, "staff")
        self.assertEqual(member.school, self.school_b)
        self.assertEqual(member.school_group, self.group)
        self.assertEqual(member.staff_record.school, self.school_b)
        self.assertEqual(member.staff_record.role, "Accountant")
        self.assertEqual(member.staff_record.name, "Bilha Omondi")

    def test_head_office_adds_a_secretary_with_the_default_untouched(self):
        self.client.force_login(self.head())
        self.client.post(reverse("group_members"), {
            "action": "create", "username": "sec.one", "role": "staff",
            "staff_role": "Secretary", "campus": self.school_a.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertEqual(
            User.objects.get(username="sec.one").staff_record.role,
            "Secretary")

        # No staff role chosen: the ordinary Support Staff default applies.
        self.client.post(reverse("group_members"), {
            "action": "create", "username": "sec.two", "role": "staff",
            "campus": self.school_a.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertEqual(
            User.objects.get(username="sec.two").staff_record.role,
            "Support Staff")

    def test_a_bad_staff_role_is_refused(self):
        self.client.force_login(self.head())
        self.client.post(reverse("group_members"), {
            "action": "create", "username": "bad.staff", "role": "staff",
            "staff_role": "Head Teacher", "campus": self.school_a.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertFalse(User.objects.filter(username="bad.staff").exists())

    def test_teacher_role_ignores_a_staff_role(self):
        self.client.force_login(self.head())
        self.client.post(reverse("group_members"), {
            "action": "create", "username": "teach.one", "role": "teacher",
            "staff_role": "Secretary", "campus": self.school_a.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertEqual(
            User.objects.get(username="teach.one").staff_record.role,
            "Teacher")

    def test_head_office_lists_the_group_staff_roles(self):
        self.client.force_login(self.head())
        response = self.client.get(reverse("group_members"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for label in ("Group head office", "Group accountant",
                      "Group store manager", "Group chef",
                      "School admin", "Staff", "Teacher"):
            self.assertIn(label, html)
        # Ordinary staff take a roster role such as secretary or bursar.
        for label in ("Accountant", "Secretary", "Support Staff"):
            self.assertIn(label, html)

    def test_head_office_adds_group_personas_for_a_campus(self):
        from .group_access import group_home_name

        self.client.force_login(self.head())
        cases = (
            ("acct.persona", "group_accountant", "Accountant",
             "group_finance"),
            ("store.persona", "group_store", "Store Manager",
             "group_store"),
            ("chef.persona", "group_chef", "School Chef",
             "group_kitchen"),
        )
        for username, role, staff_role, home in cases:
            self.client.post(reverse("group_members"), {
                "action": "create", "first_name": "Group", "last_name": role,
                "username": username, "role": role,
                "campus": self.school_b.pk,
                "password": "secret123", "password_confirm": "secret123",
            })
            member = User.objects.get(username=username)
            self.assertEqual(member.role, "staff")
            self.assertEqual(member.school, self.school_b)
            self.assertEqual(member.school_group, self.group)
            self.assertEqual(member.staff_record.school, self.school_b)
            self.assertEqual(member.staff_record.role, staff_role)
            # The persona lands on its own desk, not the admin dashboard.
            self.assertEqual(group_home_name(member), home)

    def test_teacher_role_creates_the_teacher_record(self):
        from .portal import teacher_for_user

        self.client.force_login(self.head())
        self.client.post(reverse("group_members"), {
            "action": "create", "first_name": "Tess", "last_name": "Kilonzo",
            "username": "tess.teaches", "email": "tess@example.com",
            "role": "teacher", "campus": self.school_b.pk,
            "password": "secret123", "password_confirm": "secret123",
        })
        member = User.objects.get(username="tess.teaches")
        self.assertEqual(member.role, "teacher")
        self.assertEqual(member.school, self.school_b)
        self.assertEqual(member.school_group, self.group)

        teacher = member.teacher
        self.assertEqual(teacher.school, self.school_b)
        self.assertEqual(teacher.full_name, "Tess Kilonzo")
        self.assertEqual(teacher.email, "tess@example.com")
        # The model signal adds the roster row the staff pages read.
        self.assertEqual(member.staff_record.role, "Teacher")
        # The teacher portal finds its record from the login.
        self.assertEqual(teacher_for_user(member), teacher)

    def test_group_staff_role_needs_a_campus(self):
        self.client.force_login(self.head())
        self.client.post(reverse("group_members"), {
            "action": "create", "username": "no.campus",
            "role": "group_accountant",
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertFalse(User.objects.filter(username="no.campus").exists())

    def test_every_role_except_head_office_needs_a_campus(self):
        self.client.force_login(self.head())
        for index, role in enumerate(
                ("group_store", "group_chef", "teacher", "admin", "staff")):
            username = f"no.campus.{index}"
            self.client.post(reverse("group_members"), {
                "action": "create", "username": username, "role": role,
                "password": "secret123", "password_confirm": "secret123",
            })
            self.assertFalse(
                User.objects.filter(username=username).exists(), role)

    def test_a_failed_teacher_record_leaves_no_half_created_login(self):
        from unittest.mock import patch

        from .models import Teacher

        self.client.force_login(self.head())
        with patch("results.models.Teacher.objects.create",
                   side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("group_members"), {
                    "action": "create", "username": "half.teacher",
                    "role": "teacher", "campus": self.school_a.pk,
                    "password": "secret123", "password_confirm": "secret123",
                })
        self.assertFalse(User.objects.filter(username="half.teacher").exists())
        self.assertFalse(Teacher.objects.filter(
            full_name="half.teacher").exists())

    def test_head_office_resets_a_members_credentials(self):
        member = User.objects.create_user(
            username="campusadmin", password="oldpass", role="admin",
            school=self.school_a, school_group=self.group)
        self.client.force_login(self.head())

        response = self.client.post(reverse("group_members"), {
            "action": "credentials", "member": member.pk,
            "new_username": "campus.admin", "new_password": "newpass123",
            "is_active": "on",
        })
        self.assertEqual(response.status_code, 302)
        member.refresh_from_db()
        self.assertEqual(member.username, "campus.admin")
        self.assertTrue(member.check_password("newpass123"))
        self.assertTrue(member.must_change_password)
        self.assertTrue(member.is_active)

        # Leaving the box unticked blocks the sign-in from the same form.
        self.client.post(reverse("group_members"), {
            "action": "credentials", "member": member.pk,
            "new_username": "campus.admin",
        })
        member.refresh_from_db()
        self.assertFalse(member.is_active)
        self.assertTrue(member.check_password("newpass123"))

    def test_only_the_head_office_manages_group_members(self):
        accountant = User.objects.create_user(
            username="groupacct3", password="pass", role="staff",
            school=self.school_a, school_group=self.group)
        self.client.force_login(accountant)

        # A group member without the head-office role never reaches the
        # member list, so no login it can create is ever offered to it.
        response = self.client.get(reverse("group_members"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(reverse("group_members"), response["Location"])

        self.client.post(reverse("group_members"), {
            "action": "create", "username": "sneaky.login", "role": "admin",
            "password": "secret123", "password_confirm": "secret123",
        })
        self.assertFalse(
            User.objects.filter(username="sneaky.login").exists())

        # A member of another group is never editable from this one.
        outsider_group = SchoolGroup.objects.create(
            name="Other Group", group_type="chain")
        outsider = User.objects.create_user(
            username="outsider", password="pass", role="admin",
            school_group=outsider_group)
        self.client.force_login(self.head())
        self.client.post(reverse("group_members"), {
            "action": "credentials", "member": outsider.pk,
            "new_password": "hijacked123",
        })
        outsider.refresh_from_db()
        self.assertTrue(outsider.check_password("pass"))


class GroupTeacherBackfillTests(GroupBase):
    """The one-time command adds the Teacher record to older logins."""

    def setUp(self):
        super().setUp()
        self.attach(self.group, self.school_a, self.school_b)

    def _login(self, username, school=None, group=None, email=""):
        user = User.objects.create_user(
            username=username, password="pass", role="teacher",
            school=school or self.school_a, school_group=group or self.group)
        if email:
            user.email = email
            user.save()
        return user

    def _run(self, *args):
        from io import StringIO

        from django.core.management import call_command

        out, err = StringIO(), StringIO()
        call_command("backfill_group_teacher_records", *args,
                     stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_dry_run_reports_and_writes_nothing(self):
        from .models import Teacher

        self._login("old.teacher")

        out, _ = self._run()
        self.assertIn("would create", out)
        self.assertIn("old.teacher", out)
        self.assertIn("Nothing", out)
        self.assertEqual(Teacher.objects.count(), 0)

    def test_apply_creates_the_teacher_record_and_its_rows(self):
        from .models import StaffRecord, Teacher, TeacherPermission
        from .portal import teacher_for_user

        user = self._login("old.teacher2", email="old2@example.com",
                           group=self.group)

        out, _ = self._run("--apply")
        self.assertIn("created:", out)
        self.assertIn("Created 1", out)

        teacher = Teacher.objects.get(user=user)
        self.assertEqual(teacher.school, self.school_a)
        self.assertEqual(teacher.full_name, "old.teacher2")
        self.assertEqual(teacher.email, "old2@example.com")
        self.assertTrue(TeacherPermission.objects.filter(
            teacher=teacher).exists())
        self.assertEqual(StaffRecord.objects.get(
            school=self.school_a, teacher=teacher).role, "Teacher")
        self.assertEqual(teacher_for_user(user), teacher)

    def test_second_run_finds_nothing_to_do(self):
        self._login("old.teacher3")
        self._run("--apply")

        out, _ = self._run("--apply")
        self.assertIn("No teacher logins are missing", out)

    def test_group_filter_leaves_other_groups_alone(self):
        from .models import Teacher

        own = self._login("group.only")
        other_group = SchoolGroup.objects.create(
            name="Other Group", group_type="chain")
        outsider_school = School.objects.create(name="Outsider School")
        other = self._login("other.group.login", school=outsider_school,
                            group=other_group)

        out, _ = self._run("--group", self.group.name, "--apply")
        self.assertIn("group.only", out)
        self.assertNotIn("other.group.login", out)
        self.assertTrue(Teacher.objects.filter(user=own).exists())
        self.assertFalse(Teacher.objects.filter(user=other).exists())

    def test_taken_email_does_not_block_the_backfill(self):
        from .models import Teacher

        Teacher.objects.create(school=self.school_b, full_name="Owner",
                               email="shared@example.com")
        user = self._login("old.teacher4", email="shared@example.com")

        _, err = self._run("--apply")
        self.assertNotIn("failed:", err)
        self.assertIsNone(Teacher.objects.get(user=user).email)


class GroupStudentTransferTests(GroupBase):
    """A head office moves a learner from one campus of its group to another."""

    def setUp(self):
        super().setUp()
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.attach(self.group, self.school_a, self.school_b)
        self.head_user = User.objects.create_user(
            username="transferhead", password="pass", role="group_admin",
            school_group=self.group)
        self.class_a = SchoolClass.objects.create(
            name="Form 1", school=self.school_a)
        self.class_b = SchoolClass.objects.create(
            name="Form 1", school=self.school_b)
        self.student = Student.objects.create(
            school=self.school_a, student_id="RA-001", name="Amina Wanjiru",
            gender="Female", student_class=self.class_a,
            parent_name="Grace Wanjiru", parent_phone="0700000000",
            father_email="grace@example.test", student_type="Boarding")
        from .group_office import current_term_name
        self.term = current_term_name(self.group)
        Fee.objects.create(
            school=self.school_a, student=self.student,
            amount=Decimal("15000"), term=self.term)

    def _url(self, student=None):
        return reverse("group_student_transfer",
                       args=[(student or self.student).pk])

    def test_page_shows_the_learner_and_the_term_fees(self):
        self.client.force_login(self.head_user)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Amina Wanjiru", body)
        self.assertIn("15000", body)
        self.assertIn(self.term, body)
        self.assertIn(self.school_b.name, body)

    def test_transfer_copies_details_and_carries_the_term_fees(self):
        from .models import AuditLog, StudentTransfer

        self.client.force_login(self.head_user)
        response = self.client.post(self._url(), {
            "to_school": self.school_b.pk,
            "student_class": self.class_b.pk,
            "note": "Parent relocated",
        })
        self.assertEqual(response.status_code, 302)

        moved = Student.objects.get(school=self.school_b, name="Amina Wanjiru")
        self.assertEqual(moved.gender, "Female")
        self.assertEqual(moved.parent_name, "Grace Wanjiru")
        self.assertEqual(moved.parent_phone, "0700000000")
        self.assertEqual(moved.father_email, "grace@example.test")
        self.assertEqual(moved.student_type, "Boarding")
        self.assertEqual(moved.student_class, self.class_b)
        self.assertEqual(moved.enrolment_state, "active")
        self.assertNotEqual(moved.student_id, "")

        self.student.refresh_from_db()
        self.assertEqual(self.student.enrolment_state, "transferred")
        self.assertIn(self.school_b.name, self.student.enrolment_state_note)

        transfer = StudentTransfer.objects.get(student=moved)
        self.assertEqual(transfer.previous_student, self.student)
        self.assertEqual(transfer.from_school, self.school_a)
        self.assertEqual(transfer.to_school, self.school_b)
        self.assertEqual(transfer.term, self.term)
        self.assertEqual(transfer.fees_paid, Decimal("15000"))
        self.assertEqual(transfer.old_student_id, "RA-001")
        self.assertEqual(transfer.new_student_id, moved.student_id)
        self.assertEqual(transfer.moved_by, self.head_user)
        self.assertEqual(transfer.note, "Parent relocated")

        self.assertTrue(AuditLog.objects.filter(
            school=self.school_b, model_name="Student",
            object_id=str(moved.pk), action__icontains="transferred in").exists())

    def test_transfer_credit_settles_the_term_and_group_counts_cash_once(self):
        from . import group_office
        from .models import Ledger, StudentTransfer

        payments_before = Ledger.objects.filter(
            transaction_type="PAYMENT").count()
        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk,
            "student_class": self.class_b.pk,
        })
        transfer = StudentTransfer.objects.get()
        moved = transfer.student

        # The receiving learner now has the term money on record.
        credit = Fee.objects.get(student=moved)
        self.assertEqual(credit.amount, Decimal("15000"))
        self.assertEqual(credit.term, self.term)
        self.assertEqual(credit.transfer_in, transfer)
        self.assertEqual(credit.school, self.school_a)
        self.assertEqual(credit.payment_method, "Transfer credit")
        self.assertIsNone(credit.invoice_id)
        # No second cash entry was written.
        self.assertEqual(
            Ledger.objects.filter(transaction_type="PAYMENT").count(),
            payments_before)
        self.assertEqual(moved.total_paid, Decimal("15000"))

        # Group totals count the money once, at the campus that took it.
        rows, totals = group_office.campus_metrics(self.group)
        self.assertEqual(totals["collected"], Decimal("15000"))
        by_school = {row["school"].pk: row["collected"] for row in rows}
        self.assertEqual(by_school[self.school_a.pk], Decimal("15000"))
        self.assertEqual(by_school[self.school_b.pk], Decimal("0"))

        # The receiving campus statement names the old campus and the money.
        accountant = User.objects.create_user(
            username="transferbursar", password="x", role="staff",
            school=self.school_b)
        StaffRecord.objects.create(
            school=self.school_b, user=accountant, name="Bursar",
            role="Accountant", email="bursar@beta.test")
        self.client.force_login(accountant)
        statement = self.client.get(
            reverse("student_statement", args=[moved.pk]))
        self.assertEqual(statement.status_code, 200)
        self.assertContains(statement, "fees paid at Riverside Alpha")
        self.assertContains(statement, "KES 15000.0")

    def test_transfer_credit_clamps_fee_report_pending_to_zero(self):
        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk, "student_class": self.class_b.pk})
        moved = Student.objects.get(school=self.school_b, name="Amina Wanjiru")
        self.assertEqual(moved.total_paid, Decimal("15000"))
        self.assertLess(moved.balance, 0)

        accountant = User.objects.create_user(
            username="transferfeebursar", password="x", role="staff",
            school=self.school_b)
        StaffRecord.objects.create(
            school=self.school_b, user=accountant, name="Bursar",
            role="Accountant", email="feebursar@beta.test")
        self.client.force_login(accountant)
        response = self.client.get(reverse("fee_report"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("-15000", body)
        row = body[body.find("Amina Wanjiru"):]
        row = row[:row.find("</tr>")]
        cells = [c.split("</td>")[0].strip() for c in row.split("<td>")[1:]]
        # Cells after the name: Fee Due, Fee Paid, Pending (a campus user
        # sees no School column).
        self.assertEqual(cells[0], "0", msg=row)
        self.assertIn("15000", cells[1], msg=row)
        self.assertEqual(cells[2], "0", msg=row)
        self.assertNotIn("defaulter", row)

    def test_parent_statement_hides_receipt_link_for_a_transfer_credit(self):
        from modules.payments.models import StudentParentLink

        from .models import StudentTransfer

        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk, "student_class": self.class_b.pk})
        transfer = StudentTransfer.objects.get()
        moved = transfer.student
        credit = Fee.objects.get(student=moved)
        cash = Fee.objects.create(
            school=self.school_b, student=moved, amount=Decimal("500"),
            term=self.term, payment_method="Cash")

        parent = User.objects.create_user(
            username="254700000000", password="x", role="parent")
        StudentParentLink.objects.create(student=moved, parent=parent)
        self.client.force_login(parent)
        response = self.client.get(reverse("parent_fee_statement"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Transfer credit", body)
        self.assertIn("Paid at old campus", body)
        # The credit has no receipt link: the money was received at the old
        # campus. A normal payment keeps its receipt link.
        self.assertNotIn(
            reverse("download_receipt_pdf", args=[credit.pk]), body)
        self.assertIn(reverse("download_receipt_pdf", args=[cash.pk]), body)

    def test_parent_cannot_download_a_receipt_pdf_for_a_transfer_credit(self):
        from modules.payments.models import StudentParentLink

        from .models import StudentTransfer

        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk, "student_class": self.class_b.pk})
        transfer = StudentTransfer.objects.get()
        moved = transfer.student
        credit = Fee.objects.get(student=moved)
        cash = Fee.objects.create(
            school=self.school_b, student=moved, amount=Decimal("500"),
            term=self.term, payment_method="Cash")

        parent = User.objects.create_user(
            username="254700000001", password="x", role="parent")
        StudentParentLink.objects.create(student=moved, parent=parent)
        self.client.force_login(parent)

        url = reverse("download_receipt_pdf", args=[credit.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)
        self.assertNotEqual(response.get("Content-Type"), "application/pdf")
        self.assertNotIn(b"%PDF", response.content[:8])
        # The legacy alias goes through the same block.
        legacy = self.client.get(
            reverse("generate_receipt_pdf", args=[credit.pk]))
        self.assertEqual(legacy.status_code, 403)
        # A real payment still downloads its receipt.
        ok = self.client.get(reverse("download_receipt_pdf", args=[cash.pk]))
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.get("Content-Type"), "application/pdf")
        self.assertTrue(ok.content.startswith(b"%PDF"))

    def test_fee_views_clamp_credit_and_hide_its_receipt_links(self):
        from .finance_exports import _collect_collections, _collect_student_balances
        from .models import StudentTransfer

        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk, "student_class": self.class_b.pk})
        moved = StudentTransfer.objects.get().student
        credit = Fee.objects.get(student=moved)
        cash = Fee.objects.create(
            school=self.school_b, student=moved, amount=Decimal("500"),
            term=self.term, payment_method="Cash")
        credit_url = reverse("generate_receipt", args=[credit.pk])
        credit_pdf = reverse("download_receipt_pdf", args=[credit.pk])
        cash_url = reverse("generate_receipt", args=[cash.pk])

        accountant = User.objects.create_user(
            username="viewsbursar", password="x", role="staff",
            school=self.school_b)
        StaffRecord.objects.create(
            school=self.school_b, user=accountant, name="Bursar",
            role="Accountant", email="views@beta.test")
        self.client.force_login(accountant)

        # Accountant dashboard: no negative balance, no receipt link for the
        # transfer credit, and the learner reads as cleared.
        response = self.client.get(reverse("accountant_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("-15000", body)
        self.assertNotIn(credit_url, body)
        self.assertNotIn(credit_pdf, body)
        self.assertIn(cash_url, body)
        students_tab = body[body.find('id="tab-students"'):]
        row = students_tab[
            students_tab.find('<td class="left">Amina Wanjiru</td>'):]
        row = row[:row.find("</tr>")]
        self.assertIn("Cleared", row)
        self.assertIn("KES 0.00", row)
        self.assertNotIn("-15000", row)

        # Defaulters receipt history at the old campus holds the credit row
        # (the credit carries the old campus as its school). It says where
        # the money went instead of offering receipt buttons.
        admin = User.objects.create_user(
            username="viewsadmin", password="x", role="admin",
            school=self.school_b)
        admin_a = User.objects.create_user(
            username="viewsadmina", password="x", role="admin",
            school=self.school_a)
        self.client.force_login(admin_a)
        response = self.client.get(
            reverse("defaulters") + "?tab=receipt_history")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Paid at old campus", body)
        self.assertNotIn(credit_url, body)
        self.assertNotIn(credit_pdf, body)

        # The receiving campus keeps the real receipt buttons and never puts
        # the transfer credit on its receipt desk.
        self.client.force_login(admin)
        response = self.client.get(
            reverse("defaulters") + "?tab=receipt_history")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(cash_url, body)
        self.assertNotIn(credit_url, body)
        self.assertNotIn(credit_pdf, body)

        # Learner statement: outstanding balance is zero, not negative.
        self.client.force_login(accountant)
        response = self.client.get(
            reverse("student_statement", args=[moved.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("-15000", body)
        self.assertIn("Cleared", body)

        # Exports: receipt register skips the credit; balances never go below
        # zero and the covered learner shows as cleared.
        _, _, rows, _ = _collect_collections(self.school_b, "", None)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("Transfer credit", " ".join(str(c) for c in rows[0]))
        _, _, rows, _ = _collect_student_balances(self.school_b, "", None)
        amina = next(r for r in rows if r[1] == "Amina Wanjiru")
        self.assertEqual(amina[6], "0.00")
        self.assertEqual(amina[7], "Cleared")
        self.assertTrue(all(not str(r[6]).startswith("-") for r in rows))

        # Admissions register: the covered learner shows as cleared.
        self.client.force_login(admin)
        response = self.client.get(reverse("student_list"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Cleared", body)
        self.assertNotIn("in credit", body)

    def test_invoice_run_does_not_bill_the_transferred_term_again(self):
        from .models import Invoice

        self.client.force_login(self.head_user)
        self.client.post(self._url(), {"to_school": self.school_b.pk})
        moved = Student.objects.get(school=self.school_b)
        accountant = User.objects.create_user(
            username="transferbursar2", password="x", role="staff",
            school=self.school_b)
        StaffRecord.objects.create(
            school=self.school_b, user=accountant, name="Bursar",
            role="Accountant", email="bursar2@beta.test")
        self.client.force_login(accountant)

        other_term = next(t for t in ("Term 1", "Term 2", "Term 3")
                          if t != self.term)
        for term in (self.term, other_term):
            response = self.client.post(reverse("generate_invoice"), {
                "scope": "student", "student": moved.pk, "term": term,
                "tuition": "15000", "transport": "0", "other_fees": "0",
            })
            self.assertEqual(response.status_code, 302)

        # The paid term is left alone; another term still gets an invoice.
        self.assertFalse(
            Invoice.objects.filter(student=moved, term=self.term).exists())
        self.assertTrue(
            Invoice.objects.filter(student=moved, term=other_term).exists())

    def test_transfer_keeps_the_admission_number_when_it_is_free(self):
        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk, "keep_number": "on"})
        moved = Student.objects.get(school=self.school_b, name="Amina Wanjiru")
        self.assertEqual(moved.student_id, "RA-001")

    def test_transfer_refuses_a_duplicate_admission_number(self):
        Student.objects.create(
            school=self.school_b, student_id="RA-001", name="Beta Pupil")
        self.client.force_login(self.head_user)
        response = self.client.post(self._url(), {
            "to_school": self.school_b.pk, "keep_number": "on"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            Student.objects.filter(school=self.school_b,
                                   name="Amina Wanjiru").exists())
        self.student.refresh_from_db()
        self.assertEqual(self.student.enrolment_state, "active")

    def test_transfer_refuses_a_campus_outside_the_group(self):
        outsider = School.objects.create(name="Outsider Campus")
        self.client.force_login(self.head_user)
        response = self.client.post(self._url(), {"to_school": outsider.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            Student.objects.filter(school=outsider).exists())
        self.student.refresh_from_db()
        self.assertEqual(self.student.enrolment_state, "active")

    def test_transfer_refuses_a_learner_from_another_group(self):
        other_group = SchoolGroup.objects.create(
            name="Other Group", group_type="chain")
        other_school = School.objects.create(name="Other Campus")
        group_engine.attach_school(other_group, other_school)
        outsider = Student.objects.create(
            school=other_school, student_id="OX-1", name="Other Learner")
        self.client.force_login(self.head_user)
        response = self.client.get(self._url(outsider))
        self.assertEqual(response.status_code, 404)

    def test_register_offers_transfer_and_lists_the_moves(self):
        self.client.force_login(self.head_user)
        body = self.client.get(reverse("group_students")).content.decode()
        self.assertIn(reverse("group_student_transfer",
                              args=[self.student.pk]), body)

        self.client.post(self._url(), {
            "to_school": self.school_b.pk, "student_class": self.class_b.pk})
        body = self.client.get(reverse("group_students")).content.decode()
        self.assertIn("Inter-campus transfers", body)
        self.assertIn("Amina Wanjiru", body)
        self.assertIn(self.school_b.name, body)

    def test_receiving_campus_sees_the_carried_term_fees(self):
        self.client.force_login(self.head_user)
        self.client.post(self._url(), {"to_school": self.school_b.pk})
        moved = Student.objects.get(school=self.school_b, name="Amina Wanjiru")
        response = self.client.get(
            reverse("edit_student", args=[moved.pk]),
            {"campus": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Transferred in from", body)
        self.assertIn("15000", body)
        self.assertIn(self.term, body)

    def test_second_submit_makes_no_second_move_and_no_second_success(self):
        from .models import StudentTransfer

        self.attach(self.group, self.school_c)
        self.client.force_login(self.head_user)
        first = self.client.post(self._url(), {
            "to_school": self.school_b.pk, "student_class": self.class_b.pk,
        }, follow=True)
        first_body = first.content.decode()
        self.assertEqual(first_body.count("travel with the record"), 1)
        self.assertEqual(StudentTransfer.objects.count(), 1)
        pupils = Student.objects.count()

        # The same form is sent again, this time naming a third campus.
        second = self.client.post(self._url(), {
            "to_school": self.school_c.pk}, follow=True)
        second_body = second.content.decode()
        self.assertEqual(Student.objects.count(), pupils)
        self.assertFalse(
            Student.objects.filter(school=self.school_c,
                                   name="Amina Wanjiru").exists())
        self.assertEqual(StudentTransfer.objects.count(), 1)
        self.assertEqual(second_body.count("travel with the record"), 0)
        self.assertIn("already transferred", second_body)
        self.assertIn("No second move was made", second_body)

        # A stale client reading the old record is refused the same way.
        fresh = self.client.get(self._url())
        self.assertEqual(fresh.status_code, 302)
        self.assertIn("/group/students/", fresh["Location"])

    def test_resubmit_shows_no_leftover_success_banner(self):
        from .models import StudentTransfer

        self.client.force_login(self.head_user)
        # First submit: its redirect is not loaded, so its success banner is
        # still waiting in the session.
        first = self.client.post(self._url(), {"to_school": self.school_b.pk})
        self.assertEqual(first.status_code, 302)
        pupils = Student.objects.count()
        # The same form is sent again, and this time the redirect is loaded.
        second = self.client.post(
            self._url(), {"to_school": self.school_b.pk}, follow=True)
        body = second.content.decode()
        self.assertEqual(Student.objects.count(), pupils)
        self.assertEqual(StudentTransfer.objects.count(), 1)
        self.assertNotIn("travel with the record", body)
        self.assertIn("already transferred", body)
        self.assertIn("No second move was made", body)

    def test_failure_after_partial_work_rolls_everything_back(self):
        from unittest import mock

        from .models import Ledger, StudentTransfer
        from modules.communication.models import Notification as InboxNote

        admin_b = User.objects.create_user(
            username="rollbackadmin", password="x", role="admin",
            school=self.school_b)
        payments_before = Ledger.objects.filter(
            transaction_type="PAYMENT").count()
        self.client.force_login(self.head_user)
        with mock.patch(
                "modules.admissions.services.set_student_state",
                side_effect=RuntimeError("state service down")):
            response = self.client.post(
                self._url(), {"to_school": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("The transfer did not complete", body)
        self.assertIn("nothing from this request was saved", body)
        self.assertNotIn("travel with the record", body)
        self.assertNotIn("could not be sent", body)

        self.assertFalse(StudentTransfer.objects.exists())
        self.assertFalse(Student.objects.filter(school=self.school_b).exists())
        self.assertFalse(
            Fee.objects.filter(payment_method="Transfer credit").exists())
        self.assertEqual(Fee.objects.count(), 1)
        self.assertEqual(
            Ledger.objects.filter(transaction_type="PAYMENT").count(),
            payments_before)
        self.assertFalse(InboxNote.objects.filter(user=admin_b).exists())
        self.student.refresh_from_db()
        self.assertEqual(self.student.enrolment_state, "active")

    def test_notice_failure_after_save_keeps_the_move_and_says_so(self):
        from unittest import mock

        from .models import StudentTransfer

        self.client.force_login(self.head_user)
        with mock.patch("results.group_office.notify_transfer_in",
                        side_effect=RuntimeError("notice down")):
            response = self.client.post(
                self._url(), {"to_school": self.school_b.pk}, follow=True)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("travel with the record", body)
        self.assertIn("the move is saved", body)
        self.assertIn(
            "notification to the receiving campus admin could not be sent",
            body)
        self.assertNotIn("did not complete", body)
        self.assertNotIn("nothing from this request was saved", body)

        self.assertEqual(StudentTransfer.objects.count(), 1)
        moved = Student.objects.get(school=self.school_b, name="Amina Wanjiru")
        self.assertEqual(moved.total_paid, Decimal("15000"))
        self.assertTrue(Fee.objects.filter(
            student=moved, payment_method="Transfer credit").exists())

    def test_notice_that_cannot_be_saved_reports_the_move_truthfully(self):
        from unittest import mock

        admin_b = User.objects.create_user(
            username="inboxfailadmin", password="x", role="admin",
            school=self.school_b)
        self.client.force_login(self.head_user)
        with mock.patch(
                "modules.communication.models.Notification.objects.bulk_create",
                side_effect=RuntimeError("inbox down")):
            response = self.client.post(
                self._url(), {"to_school": self.school_b.pk}, follow=True)
        body = response.content.decode()
        self.assertIn("travel with the record", body)
        self.assertIn("could not be sent", body)
        self.assertNotIn("did not complete", body)
        self.assertFalse(admin_b.notifications.exists())

    def test_unexpected_failure_says_nothing_was_saved(self):
        from unittest import mock

        from .models import StudentTransfer

        self.client.force_login(self.head_user)
        with mock.patch("results.student_ids.generate_student_id",
                        side_effect=RuntimeError("id service down")):
            response = self.client.post(self._url(), {
                "to_school": self.school_b.pk})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("The transfer did not complete", body)
        self.assertIn("nothing from this request was saved", body)
        self.assertNotIn("travel with the record", body)

        self.assertFalse(StudentTransfer.objects.exists())
        self.assertFalse(Student.objects.filter(
            school=self.school_b, name="Amina Wanjiru").exists())
        self.student.refresh_from_db()
        self.assertEqual(self.student.enrolment_state, "active")

    def test_receiving_campus_register_shows_the_move_and_the_term_fees(self):
        self.client.force_login(self.head_user)
        self.client.post(self._url(), {"to_school": self.school_b.pk})

        campus_admin = User.objects.create_user(
            username="betaadmin", password="pass", role="admin",
            school=self.school_b)
        self.client.force_login(campus_admin)
        response = self.client.get(reverse("student_list"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Transferred in", body)
        self.assertIn(self.school_a.name, body)
        self.assertIn("fees paid", body)
        self.assertIn("15000", body)
        self.assertEqual(body.count("Transferred in"), 1)

        # A learner with no transfer shows no badge.
        Student.objects.create(
            school=self.school_b, student_id="RB-9", name="Beta Local")
        body = self.client.get(reverse("student_list")).content.decode()
        self.assertEqual(body.count("Transferred in"), 1)

        # The campus Students Overview page shows the same move and fees.
        overview = self.client.get(reverse("students"))
        self.assertEqual(overview.status_code, 200)
        text = overview.content.decode()
        self.assertEqual(text.count("Transferred in"), 1)
        self.assertIn(self.school_a.name, text)
        self.assertIn(self.term, text)
        self.assertIn("15000", text)

    def test_transfer_letter_names_both_campuses_numbers_and_term_fees(self):
        from django.utils import timezone

        from .models import StudentTransfer

        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk, "student_class": self.class_b.pk})
        transfer = StudentTransfer.objects.get()
        moved = transfer.student

        response = self.client.get(
            reverse("group_transfer_letter", args=[transfer.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Transfer letter", body)
        self.assertIn("Amina Wanjiru", body)
        self.assertIn(self.school_a.name, body)
        self.assertIn(self.school_b.name, body)
        self.assertIn("RA-001", body)
        self.assertIn(moved.student_id, body)
        self.assertIn(timezone.localtime(transfer.moved_at).strftime("%d %b %Y"),
                      body)
        self.assertIn("15000", body)
        self.assertIn(self.term, body)
        self.assertIn("TRF-", body)

        # The register offers the same letter after the move.
        register = self.client.get(reverse("group_students")).content.decode()
        self.assertIn(
            reverse("group_transfer_letter", args=[transfer.pk]), register)

    def test_transfer_letter_is_head_office_only(self):
        self.client.force_login(self.head_user)
        self.client.post(self._url(), {"to_school": self.school_b.pk})
        from .models import StudentTransfer
        transfer = StudentTransfer.objects.get()

        teacher = User.objects.create_user(
            username="letterteacher", password="pass", role="teacher",
            school=self.school_b)
        self.client.force_login(teacher)
        response = self.client.get(
            reverse("group_transfer_letter", args=[transfer.pk]))
        self.assertEqual(response.status_code, 302)

    def test_transfer_letter_refuses_another_groups_move(self):
        from .models import StudentTransfer

        other_group = SchoolGroup.objects.create(
            name="Other Letter Group", group_type="chain")
        other_school = School.objects.create(name="Other Letter Campus")
        group_engine.attach_school(other_group, other_school)
        outsider = Student.objects.create(
            school=other_school, student_id="OL-1", name="Other Learner")
        transfer = StudentTransfer.objects.create(
            student=outsider, from_school=self.school_a,
            to_school=other_school, old_student_id="RA-9",
            new_student_id="OL-1", term=self.term, fees_paid=Decimal("0"))

        self.client.force_login(self.head_user)
        response = self.client.get(
            reverse("group_transfer_letter", args=[transfer.pk]))
        self.assertEqual(response.status_code, 404)

    def test_transfer_notifies_the_receiving_campus_admin(self):
        from modules.communication.models import Notification as InboxNote

        admin_b = User.objects.create_user(
            username="betadmin", password="x", role="admin",
            school=self.school_b)
        admin_a = User.objects.create_user(
            username="alphaadmin", password="x", role="admin",
            school=self.school_a)
        teacher_b = User.objects.create_user(
            username="betteacher", password="x", role="teacher",
            school=self.school_b)

        self.client.force_login(self.head_user)
        self.client.post(self._url(), {
            "to_school": self.school_b.pk,
            "student_class": self.class_b.pk,
        })
        # A second submit must not send the notice again.
        self.client.post(self._url(), {"to_school": self.school_b.pk})
        moved = Student.objects.get(school=self.school_b)

        notes = list(InboxNote.objects.filter(user=admin_b))
        self.assertEqual(len(notes), 1)
        note = notes[0]
        self.assertEqual(note.school, self.school_b)
        self.assertFalse(note.is_read)
        self.assertIn("Amina Wanjiru", note.title)
        self.assertIn(self.school_a.name, note.title)
        self.assertIn("Amina Wanjiru", note.body)
        self.assertIn(self.school_a.name, note.body)
        self.assertIn("15,000.00", note.body)
        self.assertIn(self.term, note.body)
        self.assertEqual(
            note.action_url, reverse("edit_student", args=[moved.pk]))

        # Only the receiving campus admin is told.
        self.assertFalse(InboxNote.objects.filter(user=admin_a).exists())
        self.assertFalse(InboxNote.objects.filter(user=teacher_b).exists())
        self.assertFalse(InboxNote.objects.filter(user=self.head_user).exists())
        self.assertEqual(admin_b.notifications.filter(is_read=False).count(), 1)

        # The admin reads it in the school inbox.
        self.client.force_login(admin_b)
        inbox = self.client.get(reverse("module_communication:dashboard"))
        self.assertEqual(inbox.status_code, 200)
        self.assertContains(inbox, "Amina Wanjiru transferred in from")

    # ---- The head office transfers page ------------------------------------

    def _make_move(self, name, sid, from_school, to_school, term,
                   fees, when, group=None):
        from django.utils import timezone
        from .models import StudentTransfer

        if group is None:
            group = self.group
        origin = Student.objects.create(
            school=from_school, student_id=sid, name=name,
            enrolment_state="transferred")
        moved = Student.objects.create(
            school=to_school, student_id=sid + "-N", name=name)
        return StudentTransfer.objects.create(
            student=moved, previous_student=origin,
            from_school=from_school, to_school=to_school,
            old_student_id=sid, new_student_id=sid + "-N",
            term=term, fees_paid=Decimal(fees), moved_at=when,
            moved_by=self.head_user)

    def _transfer_fixtures(self):
        from django.utils import timezone
        from .models import SchoolGroup

        group_engine.attach_school(self.group, self.school_c)
        self._make_move("Amina Wanjiru", "TA-001", self.school_a,
                        self.school_b, "Term 1", "15000",
                        timezone.now() - timedelta(days=3))
        self._make_move("Baraka Otieno", "TB-010", self.school_b,
                        self.school_c, "Term 2", "8000",
                        timezone.now() - timedelta(days=2))
        self._make_move("Cynthia Mwangi", "TA-020", self.school_a,
                        self.school_b, "Term 2", "12000",
                        timezone.now() - timedelta(days=1))
        # Another group's move must never appear.
        other_group = SchoolGroup.objects.create(
            name="Other Transfers Group", group_type="chain")
        other_a = School.objects.create(name="Other Transfers Alpha")
        other_b = School.objects.create(name="Other Transfers Beta")
        group_engine.attach_school(other_group, other_a)
        group_engine.attach_school(other_group, other_b)
        self._make_move("Zawadi Other", "OZ-001", other_a, other_b,
                        "Term 1", "99000", timezone.now(),
                        group=other_group)

    def test_transfers_page_lists_every_move_with_fees_carried(self):
        self._transfer_fixtures()
        self.client.force_login(self.head_user)
        response = self.client.get(reverse("group_transfers"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for name in ("Amina Wanjiru", "Baraka Otieno", "Cynthia Mwangi"):
            self.assertIn(name, body)
        self.assertNotIn("Zawadi Other", body)
        self.assertIn("15000.00", body)
        self.assertIn("8000.00", body)
        self.assertIn("12000.00", body)
        self.assertIn("35000.00", body)  # fees carried, all three moves
        self.assertIn(self.school_c.name, body)

    def test_transfers_page_filters_by_campus_and_term(self):
        self._transfer_fixtures()
        self.client.force_login(self.head_user)

        by_campus = self.client.get(
            reverse("group_transfers"), {"campus": self.school_c.pk})
        body = by_campus.content.decode()
        self.assertIn("Baraka Otieno", body)
        self.assertNotIn("Cynthia Mwangi", body)
        self.assertNotIn("Amina Wanjiru", body)

        by_term = self.client.get(
            reverse("group_transfers"), {"term": "Term 2"})
        body = by_term.content.decode()
        self.assertIn("Baraka Otieno", body)
        self.assertIn("Cynthia Mwangi", body)
        self.assertNotIn("Amina Wanjiru", body)

        both = self.client.get(
            reverse("group_transfers"),
            {"campus": self.school_a.pk, "term": "Term 2"})
        body = both.content.decode()
        self.assertIn("Cynthia Mwangi", body)
        self.assertNotIn("Baraka Otieno", body)
        self.assertNotIn("Amina Wanjiru", body)

    def test_transfers_page_downloads_excel_and_pdf(self):
        import io

        from openpyxl import load_workbook

        self._transfer_fixtures()
        self.client.force_login(self.head_user)

        response = self.client.get(
            reverse("group_transfers_download", args=["excel"]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheet", response["Content-Type"])
        sheet = load_workbook(io.BytesIO(response.content)).active
        text = "\n".join(
            str(cell.value) for row in sheet.iter_rows() for cell in row
            if cell.value is not None)
        self.assertIn("Amina Wanjiru", text)
        self.assertIn("Cynthia Mwangi", text)
        self.assertIn("35,000.00 carried", text)
        self.assertNotIn("Zawadi Other", text)

        filtered = self.client.get(
            reverse("group_transfers_download", args=["excel"]),
            {"campus": self.school_c.pk, "term": "Term 2"})
        sheet = load_workbook(io.BytesIO(filtered.content)).active
        text = "\n".join(
            str(cell.value) for row in sheet.iter_rows() for cell in row
            if cell.value is not None)
        self.assertIn("Baraka Otieno", text)
        self.assertNotIn("Cynthia Mwangi", text)

        pdf = self.client.get(
            reverse("group_transfers_download", args=["pdf"]),
            {"term": "Term 2"})
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_transfers_page_is_head_office_only(self):
        self._transfer_fixtures()
        accountant = User.objects.create_user(
            username="transferpageacc", password="x", role="staff",
            school=self.school_b)
        StaffRecord.objects.create(
            school=self.school_b, user=accountant, name="Bursar",
            role="Accountant", email="accpage@beta.test")
        self.client.force_login(accountant)
        for url in (
                reverse("group_transfers"),
                reverse("group_transfers_download", args=["excel"])):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)

    def test_register_links_to_the_transfers_page(self):
        self.client.force_login(self.head_user)
        response = self.client.get(reverse("group_students"))
        self.assertContains(response, reverse("group_transfers"))

    def test_a_campus_login_cannot_open_the_transfer_page(self):
        clerk = User.objects.create_user(
            username="campusclerk", password="pass", role="teacher",
            school_group=self.group)
        self.client.force_login(clerk)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(response["Location"], self._url())
