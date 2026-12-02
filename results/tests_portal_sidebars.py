"""Every portal sidebar: no duplicate rows, and every row opens its page.

A sidebar that offers the same button twice, or a button that bounces the
user somewhere else, reads as a broken system. These tests walk the rendered
sidebar of each role the way a user does.
"""

from django.test import Client, TestCase
from django.urls import reverse

from results.models import (
    School, SchoolSubscription, StaffPermission, StaffRecord, User,
)


def _subscription(school):
    SchoolSubscription.objects.update_or_create(
        school=school, defaults={"plan_type": "premium", "is_active": True})


def _user(username, role, school, staff_role=None, perms=None):
    user = User.objects.create_user(
        username=username, email=f"{username}@academy.test", password="x",
        role=role)
    user.school = school
    user.save()
    if staff_role:
        record = StaffRecord.objects.create(
            school=school, user=user, name=username.title(), role=staff_role)
        row, _ = StaffPermission.objects.get_or_create(staff=record)
        for field in (perms or ()):
            setattr(row, field, True)
        row.save()
    return user


def sidebar_links(html):
    """(label, href) for every portal sidebar row, in page order."""
    import re

    rows = []
    for anchor in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html, re.S):
        attrs, inner = anchor.group(1), anchor.group(2)
        if "ps-item" not in attrs:
            continue
        href = re.search(r'href="([^"]+)"', attrs)
        label = re.search(r'class="ps-label"[^>]*>(.*?)</span>', inner, re.S)
        if href and label:
            rows.append((label.group(1).strip(), href.group(1)))
    return rows


class PortalSidebarTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Sidebar Academy")
        _subscription(self.school)

    def _html(self, user, path):
        client = Client()
        client.force_login(user)
        response = client.get(path, follow=True)
        self.assertEqual(response.status_code, 200, path)
        return client, response.content.decode()

    def test_no_sidebar_repeats_a_row(self):
        people = [
            (_user("side_store", "staff", self.school, "Store Manager",
                   ["can_access_erp"]), reverse("module_erp:store_dashboard")),
            (_user("side_chef", "staff", self.school, "School Chef",
                   ["can_access_erp"]),
             reverse("module_erp:dashboard") + "?section=kitchen&tab=today"),
            (_user("side_accountant", "staff", self.school, "Accountant",
                   ["can_manage_accountant", "can_manage_fees"]),
             reverse("accountant_dashboard")),
            (_user("side_teacher", "teacher", self.school, "Teacher",
                   ["can_upload_marks", "can_view_results"]),
             reverse("teacher_dashboard")),
        ]
        for user, path in people:
            with self.subTest(user=user.username):
                _, html = self._html(user, path)
                rows = sidebar_links(html)
                self.assertTrue(rows, "the sidebar rendered no rows")
                seen = [(label, href) for label, href in rows]
                self.assertEqual(len(seen), len(set(seen)),
                                 f"{user.username} repeats a row: {seen}")

    def test_store_manager_rows_all_open(self):
        user = _user("store_rows", "staff", self.school, "Store Manager",
                     ["can_access_erp"])
        client, html = self._html(user, reverse("module_erp:store_dashboard"))
        for label, href in sidebar_links(html):
            with self.subTest(row=label):
                self.assertEqual(client.get(href).status_code, 200, href)

    def test_chef_rows_all_open(self):
        user = _user("chef_rows", "staff", self.school, "School Chef",
                     ["can_access_erp"])
        client, html = self._html(
            user, reverse("module_erp:dashboard") + "?section=kitchen&tab=today")
        for label, href in sidebar_links(html):
            with self.subTest(row=label):
                self.assertEqual(client.get(href).status_code, 200, href)

    def test_school_admin_has_a_dashboard_row(self):
        user = _user("admin_home", "admin", self.school)
        _, html = self._html(user, "/school-admin/dashboard/")
        self.assertIn('href="/school-admin/dashboard/"', html)
        self.assertIn("Dashboard", html)

    def test_teacher_tuition_without_a_tutor_link_explains_itself(self):
        # A teacher in a full-school tenant cannot enter the tuition room; the
        # row must lead to the explanation page, never bounce to the dashboard.
        user = _user("plain_teacher", "teacher", self.school, "Teacher",
                     ["can_manage_tuition"])
        client, html = self._html(user, reverse("teacher_dashboard"))
        tuition = [href for label, href in sidebar_links(html)
                   if label == "Tuition Management"]
        self.assertTrue(tuition)
        self.assertEqual(client.get(tuition[0]).status_code, 200)
