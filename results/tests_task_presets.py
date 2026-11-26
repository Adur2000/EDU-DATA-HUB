"""Task presets grant the modules a staff/teacher job actually needs."""
from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse

from .models import (
    School, SchoolSubscription, StaffPermission, StaffRecord, TeacherPermission,
)
from .portal import portal_nav

User = get_user_model()


class TaskPresetDefinitionTests(TestCase):
    def test_every_preset_targets_real_permission_fields(self):
        from .task_presets import TASK_PRESETS
        for key, preset in TASK_PRESETS.items():
            for field in preset["fields"]:
                self.assertTrue(hasattr(TeacherPermission, field),
                                f"{key}: bad teacher field {field}")
                self.assertTrue(hasattr(StaffPermission, field),
                                f"{key}: bad staff field {field}")


class TaskPresetTests(TestCase):
    def test_teacher_edit_shows_and_applies_additional_task(self):
        from .models import Teacher

        teacher = Teacher.objects.create(
            school=self.school, full_name="Edit Teacher", email="edit@task.test",
        )
        TeacherPermission.objects.get_or_create(teacher=teacher)
        response = self.client.get(reverse("edit_teacher", args=[teacher.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Additional task / module access")

        response = self.client.post(reverse("edit_teacher", args=[teacher.id]), {
            "full_name": "Edit Teacher", "email": "edit@task.test",
            "tsc_number": "", "password": "", "subjects": [],
            "task": "hr",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(TeacherPermission.objects.get(teacher=teacher).can_manage_hr)
        self.assertTrue(
            StaffPermission.objects.get(staff=teacher.staff_record).can_manage_hr
        )

    def test_staff_can_be_given_several_modules_at_once(self):
        """One person, several workspaces — the presets are additive."""
        from .task_presets import module_access_summary

        resp = self.client.post(reverse("teachers_and_staff"), {
            "name": "Multi Role", "role": "Support Staff",
            "email": "multi@task.test", "phone": "",
            "national_id": "", "payroll_number": "",
            "task": ["library", "transport"],
        })
        self.assertEqual(resp.status_code, 302)
        record = StaffRecord.objects.get(email="multi@task.test")
        perm = StaffPermission.objects.get(staff=record)
        self.assertTrue(perm.can_access_library)
        self.assertTrue(perm.can_access_transport)
        summary = module_access_summary(perm)
        self.assertIn("Library", summary)
        self.assertIn("Transport & Fleet", summary)

    def test_teacher_can_be_given_several_modules_in_one_submission(self):
        from .models import Teacher

        resp = self.client.post(reverse("add_teacher"), {
            "full_name": "Multi Teacher", "email": "multi.teacher@task.test",
            "password": "Teach123!", "school": "", "subjects": [],
            "task": ["sports", "discipline"],
        })
        self.assertEqual(resp.status_code, 302)
        teacher = Teacher.objects.get(email="multi.teacher@task.test")
        perm = TeacherPermission.objects.get(teacher=teacher)
        self.assertTrue(perm.can_access_sports)
        self.assertTrue(perm.can_access_discipline)
        # The linked staff record stays in step with the teacher row.
        staff_perm = StaffPermission.objects.get(staff=teacher.staff_record)
        self.assertTrue(staff_perm.can_access_sports)
        self.assertTrue(staff_perm.can_access_discipline)

    def test_add_staff_form_offers_every_module_as_a_checkbox(self):
        response = self.client.get(reverse("teachers_and_staff"))
        html = response.content.decode()
        self.assertIn('type="checkbox" name="task" value="library"', html)
        self.assertIn('type="checkbox" name="task" value="transport"', html)
        self.assertIn("choose one or more", html)

    def test_staff_edit_applies_task_and_view_shows_module_access(self):
        record = StaffRecord.objects.create(
            school=self.school, name="Transport Staff", role="Support Staff",
            email="transport@task.test",
        )
        StaffPermission.objects.get_or_create(staff=record)
        response = self.client.post(reverse("edit_staff", args=[record.pk]), {
            "name": record.name, "role": record.role,
            "email": record.email, "phone": "", "national_id": "",
            "payroll_number": "", "task": "transport",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            StaffPermission.objects.get(staff=record).can_access_transport
        )

        response = self.client.get(reverse("teachers_and_staff"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Transport &amp; Fleet")
        self.assertContains(response, "Additional task / module access")


    def setUp(self):
        self.school = School.objects.create(name="Task Academy", code="TASK1")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid", "is_active": True,
                      "end_date": "2030-12-31"},
        )
        self.admin = User.objects.create_user(
            username="task_admin", email="admin@task.test", password="x",
            role="admin", school=self.school,
        )
        self.client = Client()
        self.client.force_login(self.admin)

    def test_academic_teacher_task_grants_academic_permissions(self):
        resp = self.client.post(reverse("add_teacher"), {
            "full_name": "Academic Teacher", "email": "academic@task.test",
            "password": "Teach123!", "school": "",
            "subjects": [], "task": "academic",
        })
        self.assertEqual(resp.status_code, 302)
        from .models import Teacher
        teacher = Teacher.objects.get(email="academic@task.test")
        perm = TeacherPermission.objects.get(teacher=teacher)
        self.assertTrue(perm.can_upload_marks)
        self.assertTrue(perm.can_manage_exams)
        self.assertTrue(perm.can_manage_classes)
        self.assertTrue(perm.can_access_curriculum)
        # The granted task is visible as portal navigation.
        labels = [i["label"] for i in portal_nav("teacher", teacher.user)]
        self.assertIn("Academic Hub", labels)
        self.assertIn("Marks Entry", labels)

        # The academic task also unlocks Lesson Plans on the teacher portal.
        teacher.user.must_change_password = False
        teacher.user.save(update_fields=["must_change_password"])
        self.client.force_login(teacher.user)
        response = self.client.get(reverse("teacher_dashboard"))
        self.assertEqual(response.status_code, 200)
        dashboard = response.content.decode()
        self.assertNotIn("Lesson Plans 🔒", dashboard)
        self.assertIn(reverse("module_curriculum:teacher_dashboard"), dashboard)

        # A Control Tower switch still wins over a per-teacher grant.
        from .models import SchoolFeatureAccess
        SchoolFeatureAccess.objects.update_or_create(
            school=self.school, defaults={"curriculum": False})
        dashboard = self.client.get(reverse("teacher_dashboard")).content.decode()
        self.assertIn("Lesson Plans 🔒", dashboard)

    def test_sports_teacher_task_grants_sports(self):
        self.client.post(reverse("add_teacher"), {
            "full_name": "Sports Teacher", "email": "sports@task.test",
            "password": "Teach123!", "school": "",
            "subjects": [], "task": "sports",
        })
        from .models import Teacher
        perm = TeacherPermission.objects.get(
            teacher=Teacher.objects.get(email="sports@task.test"))
        self.assertTrue(perm.can_access_sports)
        labels = [i["label"] for i in portal_nav(
            "teacher", Teacher.objects.get(email="sports@task.test").user)]
        self.assertIn("Sports & Clubs", labels)

    def test_staff_task_grants_accountant_and_portal_button(self):
        resp = self.client.post(reverse("teachers_and_staff"), {
            "name": "Bursar B", "role": "Accountant",
            "email": "bursar@task.test", "phone": "",
            "national_id": "", "payroll_number": "",
            "task": "accounts",
        })
        self.assertEqual(resp.status_code, 302)
        record = StaffRecord.objects.get(email="bursar@task.test")
        perm = StaffPermission.objects.get(staff=record)
        self.assertTrue(perm.can_manage_accountant)
        self.assertTrue(perm.can_manage_fees)

        login = User.objects.create_user(
            username="bursar_login", password="x", role="staff",
            school=self.school,
        )
        record.user = login
        record.save(update_fields=["user"])
        labels = [i["label"] for i in portal_nav("staff", login)]
        self.assertIn("Accountant Dashboard", labels)

    def test_control_tower_creates_school_linked_support_staff(self):
        ceo = User.objects.create_superuser(
            username="task_ceo", email="ceo@task.test", password="x")
        c = Client()
        c.force_login(ceo)
        resp = c.post(reverse("add_user"), {
            "username": "ct_librarian", "email": "lib@task.test",
            "password1": "Str0ngPass!x", "password2": "Str0ngPass!x",
            "role": "staff", "school": self.school.id,
            "full_name": "CT Librarian", "phone": "0700000000",
            "staff_role": "Support Staff", "task": "library",
        })
        self.assertEqual(resp.status_code, 302)
        login = User.objects.get(username="ct_librarian")
        self.assertEqual(login.school, self.school)
        self.assertEqual(login.role, "staff")
        record = StaffRecord.objects.get(user=login)
        self.assertEqual(record.school, self.school)
        self.assertTrue(StaffPermission.objects.get(staff=record).can_access_library)

    def test_control_tower_adds_school_linked_staff_record_without_login(self):
        ceo = User.objects.create_superuser(
            username="task_ceo3", email="ceo3@task.test", password="x")
        c = Client()
        c.force_login(ceo)
        resp = c.post(reverse("add_user"), {
            "form_type": "staff_record",
            "school": self.school.id,
            "name": "CT Store Keeper",
            "staff_role": "Store Manager",
            "email": "store@task.test",
            "phone": "0711111111",
            "task": "store",
        })
        self.assertEqual(resp.status_code, 302)
        record = StaffRecord.objects.get(email="store@task.test")
        self.assertEqual(record.school, self.school)
        self.assertIsNone(record.user)
        self.assertTrue(StaffPermission.objects.get(staff=record).can_access_erp)

    def test_control_tower_creates_school_linked_teacher_with_task(self):
        ceo = User.objects.create_superuser(
            username="task_ceo2", email="ceo2@task.test", password="x")
        c = Client()
        c.force_login(ceo)
        resp = c.post(reverse("add_user"), {
            "username": "ct_sports", "email": "ctsports@task.test",
            "password1": "Str0ngPass!x", "password2": "Str0ngPass!x",
            "role": "teacher", "school": self.school.id,
            "full_name": "CT Sports Teacher", "task": "sports",
        })
        self.assertEqual(resp.status_code, 302)
        from .models import Teacher
        teacher = Teacher.objects.get(email="ctsports@task.test")
        self.assertEqual(teacher.school, self.school)
        self.assertTrue(
            TeacherPermission.objects.get(teacher=teacher).can_access_sports)
