"""Regression tests for the production-hardening corrections.

Covers three fixes:

* sensitive ``/media/`` files are scoped to the owning tenant, not merely to
  "any signed-in user";
* the main login form throttles repeated failures per IP and IP+username;
* the timetable drag-and-drop endpoint requires a POST with a valid CSRF
  token (it was previously ``@csrf_exempt``).
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import Client, TestCase
from django.urls import reverse

from .models import School, SchoolSubscription, StaffRecord, Student

User = get_user_model()


class MediaTenantOwnershipTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Media School A")
        self.school_b = School.objects.create(name="Media School B")
        self.user_a = User.objects.create_user(
            username="media-a", password="x", role="admin", school=self.school_a,
        )
        self.user_b = User.objects.create_user(
            username="media-b", password="x", role="admin", school=self.school_b,
        )
        self.student_a = Student.objects.create(
            school=self.school_a, student_id="M/A/1", name="Media Learner A",
        )
        self._created = []

    def tearDown(self):
        cache.clear()
        for name in self._created:
            try:
                default_storage.delete(name)
            except OSError:
                pass

    def _save(self, name):
        saved = default_storage.save(name, ContentFile(b"fixture-bytes"))
        self._created.append(saved)
        return saved

    def test_student_photo_is_readable_only_by_its_own_school(self):
        name = self._save("student_photos/media-owner-test.png")
        self.student_a.photo = name
        self.student_a.save(update_fields=["photo"])

        self.client.force_login(self.user_a)
        self.assertEqual(self.client.get(f"/media/{name}").status_code, 200)

        self.client.force_login(self.user_b)
        self.assertEqual(self.client.get(f"/media/{name}").status_code, 404)

    def test_orphaned_sensitive_upload_is_not_served(self):
        """No owning row means no owner: fail closed, do not leak the file."""
        name = self._save("student_photos/orphan-test.png")
        self.client.force_login(self.user_a)
        self.assertEqual(self.client.get(f"/media/{name}").status_code, 404)

    def test_staff_document_of_another_school_is_refused(self):
        name = self._save("staff_documents/national_id/tenant-test.pdf")
        StaffRecord.objects.create(
            school=self.school_a, name="Staff A", role="Teacher",
            national_id_file=name,
        )
        self.client.force_login(self.user_a)
        self.assertEqual(self.client.get(f"/media/{name}").status_code, 200)

        self.client.force_login(self.user_b)
        self.assertEqual(self.client.get(f"/media/{name}").status_code, 404)

    def test_control_tower_can_still_open_sensitive_media(self):
        name = self._save("student_photos/control-tower-test.png")
        self.student_a.photo = name
        self.student_a.save(update_fields=["photo"])
        owner = User.objects.create_superuser(
            username="media-tower", password="x", email="tower@example.test",
        )
        self.client.force_login(owner)
        self.assertEqual(self.client.get(f"/media/{name}").status_code, 200)

    def test_public_allow_list_unchanged(self):
        name = self._save("school_logos/public-test.png")
        self.assertEqual(self.client.get(f"/media/{name}").status_code, 200)


class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.ip = "203.0.113.7"
        self.school = School.objects.create(name="Throttle School")
        self.user = User.objects.create_user(
            username="throttle-user", password="correct-password",
            role="admin", school=self.school,
        )
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"is_active": True,
                      "end_date": date.today() + timedelta(days=60)},
        )

    def tearDown(self):
        cache.clear()

    def _fail(self, username="throttle-user", ip=None):
        return self.client.post(
            reverse("login"),
            {"username": username, "password": "wrong-password"},
            REMOTE_ADDR=ip or self.ip,
        )

    def test_repeated_failures_are_locked_out(self):
        for _ in range(8):
            self.assertNotEqual(self._fail().status_code, 429)
        locked = self._fail()
        self.assertEqual(locked.status_code, 429)

    def test_a_different_address_is_not_locked_out(self):
        for _ in range(8):
            self._fail()
        response = self._fail(ip="198.51.100.22")
        self.assertNotEqual(response.status_code, 429)

    def test_successful_login_clears_the_counter(self):
        for _ in range(3):
            self._fail()
        response = self.client.post(
            reverse("login"),
            {"username": "throttle-user", "password": "correct-password"},
            REMOTE_ADDR=self.ip,
        )
        self.assertEqual(response.status_code, 302)
        # Counter reset: the next wrong attempt is a normal failure, not 429.
        self.assertNotEqual(self._fail().status_code, 429)


class TimetableCsrfTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Csrf School")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"is_active": True,
                      "end_date": date.today() + timedelta(days=60)},
        )
        self.admin = User.objects.create_user(
            username="csrf-admin", password="x", role="admin", school=self.school,
        )

    def test_post_without_csrf_token_is_rejected(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        response = client.post(
            reverse("move_timetable"),
            data='{"id": 1, "slot": 1}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    def test_get_is_not_allowed(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("move_timetable"))
        self.assertEqual(response.status_code, 405)
