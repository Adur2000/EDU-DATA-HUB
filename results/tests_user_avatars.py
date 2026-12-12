"""Each account shows its own profile picture, not the viewer's.

The old avatar URL named no person, so a staff list showed the signed-in
user's face on every row, and nothing at all when the viewer had no photo.
"""
import base64

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase
from django.urls import reverse

from results import avatars
from results.models import School, Teacher, User

# A real 1x1 PNG, so Pillow can make a thumbnail from it.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class AvatarTests(TestCase):
    def setUp(self):
        self._created = []
        self.school = School.objects.create(name="Avatar School")
        self.other_school = School.objects.create(name="Other Avatar School")
        self.admin = User.objects.create_user(
            username="avatar_admin", password="x", role="admin",
            school=self.school)
        self.ceo = User.objects.create_superuser(
            username="avatar_ceo", email="ceo@avatar.test", password="x")
        self.first = User.objects.create_user(
            username="avatar_first", password="x", role="teacher",
            school=self.school)
        self.second = User.objects.create_user(
            username="avatar_second", password="x", role="teacher",
            school=self.school)
        self.outsider = User.objects.create_user(
            username="avatar_outsider", password="x", role="teacher",
            school=self.other_school)

    def tearDown(self):
        for name in self._created:
            try:
                default_storage.delete(name)
            except OSError:
                pass

    def _picture(self, user, folder="profile_pics"):
        name = default_storage.save(f"{folder}/picture.png", ContentFile(PNG))
        self._created.append(name)
        user.image = name
        user.save(update_fields=["image"])
        return name

    def test_the_endpoint_streams_the_person_it_names(self):
        self._picture(self.first)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("user_avatar", args=[self.first.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("image/"))
        self.assertTrue(response.content)

    def test_a_user_without_a_picture_answers_404(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("user_avatar", args=[self.first.pk]))
        self.assertEqual(response.status_code, 404)

    def test_another_school_cannot_read_the_picture(self):
        self._picture(self.first)
        self.client.force_login(self.outsider)
        response = self.client.get(reverse("user_avatar", args=[self.first.pk]))
        self.assertEqual(response.status_code, 404)

    def test_head_office_can_read_a_school_picture(self):
        self._picture(self.first)
        self.client.force_login(self.ceo)
        response = self.client.get(reverse("user_avatar", args=[self.first.pk]))
        self.assertEqual(response.status_code, 200)

    def test_the_account_list_points_at_each_account_s_own_picture(self):
        self._picture(self.first)
        self._picture(self.second)
        self.client.force_login(self.ceo)
        page = self.client.get(reverse("user_list"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("user_avatar", args=[self.first.pk]))
        self.assertContains(page, reverse("user_avatar", args=[self.second.pk]))

    def test_a_photo_on_the_teacher_record_is_the_account_picture(self):
        name = default_storage.save("teacher_photos/picture.png", ContentFile(PNG))
        self._created.append(name)
        Teacher.objects.create(
            school=self.school, user=self.first, full_name="First Teacher",
            photo=name)
        self.assertIsNotNone(avatars.avatar_field(self.first))
        self.client.force_login(self.admin)
        response = self.client.get(reverse("user_avatar", args=[self.first.pk]))
        self.assertEqual(response.status_code, 200)

    def test_the_signed_in_user_endpoint_still_works(self):
        self._picture(self.admin)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("my_avatar"))
        self.assertEqual(response.status_code, 200)

    def test_the_teacher_dashboard_hero_shows_the_picture(self):
        self._picture(self.first)
        self.client.force_login(self.first)
        page = self.client.get(reverse("teacher_dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("my_avatar"))

    def test_account_management_shows_the_account_s_own_picture(self):
        self._picture(self.first)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("account_management"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("user_avatar", args=[self.first.pk]))

    def test_the_hr_employee_list_shows_each_person_s_picture(self):
        from results.models import StaffRecord

        self._picture(self.first)
        StaffRecord.objects.create(
            school=self.school, user=self.first, name="First Teacher",
            role="Teacher")
        self.client.force_login(self.admin)
        page = self.client.get(
            reverse("hr_workspace_slug", args=["employees"]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("user_avatar", args=[self.first.pk]))
