"""The Accountant owns the finance portal — not the teacher hub.

These tests pin the wiring a school relies on after granting someone the
Accountant role: the login lands on the Accountant Dashboard, the sidebar is
only finance plus their own school life (calendar, private inbox, news), and
no teaching module leaks in. A teacher who merely holds a fee permission must
keep the teacher portal.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    School,
    StaffPermission,
    StaffRecord,
    Teacher,
    TeacherPermission,
)
from .portal import portal_nav
from .portal_views import _home_for_role_live

User = get_user_model()


class AccountantPortalTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Finance Academy")

        self.accountant = User.objects.create_user(
            username="acct_kalisto", email="kalisto@finance.test", password="x",
            role="staff")
        self.accountant.school = self.school
        self.accountant.save()
        self.record = StaffRecord.objects.create(
            school=self.school, user=self.accountant, name="Kalisto Accountant",
            role="Accountant", email="kalisto@finance.test")
        perm, _ = StaffPermission.objects.get_or_create(staff=self.record)
        perm.can_manage_accountant = True
        perm.can_manage_fees = True
        perm.can_manage_accounting = True
        perm.save()

        self.client.force_login(self.accountant)

    def test_home_is_the_accountant_dashboard(self):
        self.assertEqual(_home_for_role_live(self.accountant),
                         "accountant_dashboard")

    def test_sidebar_is_finance_plus_private_school_life_only(self):
        labels = [item["label"] for item in portal_nav("staff", self.accountant)]
        self.assertEqual(labels, [
            "Accountant Dashboard", "School Calendar", "Communication",
            "News Centre", "FunZone",
        ])
        for forbidden in ("Dashboard", "My Classes", "Marks Entry",
                          "Attendance", "Timetable", "Academic Hub",
                          "Upload Marks", "Bus Tracker & ETA"):
            self.assertNotIn(forbidden, labels)

    def test_teacher_and_staff_hubs_bounce_the_accountant(self):
        for name in ("teacher_dashboard", "staff_dashboard"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 302, name)
            self.assertEqual(response["Location"],
                             reverse("accountant_dashboard"), name)

    def test_dashboard_renders_inside_the_portal_shell(self):
        response = self.client.get(reverse("accountant_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("portal-sidebar", body)
        self.assertIn("Accountant Dashboard", body)
        self.assertIn(reverse("school_calendar"), body)
        self.assertIn(reverse("teacher_communication"), body)
        self.assertIn(reverse("module_communication:news_home"), body)
        self.assertEqual(response.context["portal_role"], "accountant")
        self.assertNotIn("My Classes", body)
        # The finance sections are rows of the portal's ONE sidebar — not a
        # second sidebar beside it, and not the tab strip the standalone
        # school-admin finance page keeps.
        self.assertIn('data-ws="fee_structure"', body)
        self.assertIn("Fee Structure", body)
        self.assertNotIn('class="acct-shell"', body)
        self.assertNotIn('class="acct-side"', body)
        self.assertNotIn('class="acct-nav-item', body)
        # A template comment must never be printed on the page. A `{# ... #}`
        # that spans lines is not a comment to Django — it used to show up as
        # literal text at the top of the finance sidebar.
        self.assertNotIn("{#", body)
        self.assertNotIn("Role workspace", body)
        # ONE set of buttons: the finance sections are sidebar rows only. The
        # horizontal tab strip is the standalone admin page's, not the portal's.
        self.assertNotIn('class="tab-nav"', body)
        self.assertNotIn('class="tb active"', body)

    def test_private_school_life_pages_open(self):
        for name in ("school_calendar", "teacher_communication",
                     "module_communication:news_home"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_admin_still_gets_the_standalone_finance_page(self):
        admin = User.objects.create_user(
            username="finance_admin", email="admin@finance.test", password="x",
            role="admin")
        admin.school = self.school
        admin.save()
        self.client.force_login(admin)

        response = self.client.get(reverse("accountant_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        # Admins keep their own admin chrome, not the portal shell — and their
        # original horizontal tab strip, not the accountant-portal sidebar.
        self.assertNotIn('id="portalSidebar"', body)
        self.assertNotIn('class="ps-item', body)
        self.assertNotIn('class="acct-shell"', body)
        self.assertIn('class="tab-nav"', body)


class NonAccountantPortalTests(TestCase):
    """A finance grant alone must not move a teacher out of the teacher hub."""

    def setUp(self):
        self.school = School.objects.create(name="Teaching Academy")
        self.teacher_user = User.objects.create_user(
            username="teach_fees", email="teach@academy.test", password="x",
            role="teacher")
        self.teacher_user.school = self.school
        self.teacher_user.save()
        self.teacher = Teacher.objects.create(
            school=self.school, full_name="Fee Teacher",
            email="teach@academy.test", user=self.teacher_user)
        perm, _ = TeacherPermission.objects.get_or_create(teacher=self.teacher)
        perm.can_manage_fees = True
        perm.save()

        self.client.force_login(self.teacher_user)

    def test_teacher_with_fee_permission_keeps_the_teacher_portal(self):
        self.assertEqual(_home_for_role_live(self.teacher_user),
                         "teacher_dashboard")
        response = self.client.get(reverse("teacher_dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_teacher_nav_is_unchanged(self):
        labels = [item["label"] for item in portal_nav("teacher", self.teacher_user)]
        self.assertIn("Dashboard", labels)
        self.assertIn("My Classes", labels)
        self.assertIn("Attendance", labels)
