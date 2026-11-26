"""The ballot shows the picture stored for the nominated person.

Candidates are picked from the student/teacher/staff records, so the ballot
must reuse the portrait already uploaded there instead of asking for a
second photo.
"""
import io
import tempfile

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Candidate, Election, School, Student, Teacher, User


def _jpeg_bytes(colour="red"):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (12, 12), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


class CandidatePhotoOnBallotTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.TemporaryDirectory()
        cls._override = override_settings(MEDIA_ROOT=cls._media.name)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        cls._media.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.now = timezone.now()
        self.school = School.objects.create(name="Ballot Photo School")
        self.admin = User.objects.create_user(
            username="photo_election_admin", email="pea@s.test", password="x",
            role="admin",
        )
        self.admin.school = self.school
        self.admin.save()
        self.election = Election.objects.create(
            title="Photo Elections",
            election_type="student",
            school=self.school,
            start_date=self.now - timezone.timedelta(hours=1),
            end_date=self.now + timezone.timedelta(days=2),
        )

    def _student(self, name, colour="red"):
        student = Student.objects.create(
            school=self.school, name=name, student_id=name[:4].upper(),
        )
        student.photo.save(
            f"{name.split()[0].lower()}.jpg",
            ContentFile(_jpeg_bytes(colour)),
            save=True,
        )
        return student

    def test_linked_student_photo_is_used_on_ballot(self):
        student = self._student("Alice Wanjiru")
        candidate = Candidate.objects.create(
            election=self.election, name=student.name, student=student,
            position="Head Prefect",
        )
        self.assertEqual(candidate.photo_url, student.photo.url)

        self.client.force_login(self.admin)
        body = self.client.get(
            reverse("election_detail", args=[self.election.pk])
        ).content.decode()
        self.assertIn(student.photo.url, body)
        self.assertIn('class="c-photo"', body)

    def test_linked_teacher_photo_is_used_on_staff_ballot(self):
        self.election.election_type = "staff"
        self.election.save(update_fields=["election_type"])
        teacher = Teacher.objects.create(
            school=self.school, full_name="Brian Otieno",
        )
        teacher.photo.save(
            "brian.jpg", ContentFile(_jpeg_bytes("blue")), save=True,
        )
        candidate = Candidate.objects.create(
            election=self.election, name=teacher.full_name, teacher=teacher,
            position="Chairperson",
        )
        self.assertEqual(candidate.photo_url, teacher.photo.url)

    def test_staff_account_image_is_used(self):
        staff = User.objects.create_user(
            username="election_staff", email="st@s.test", password="x",
            role="staff", first_name="Cara", last_name="Njeri",
        )
        staff.school = self.school
        staff.image.save(
            "cara.jpg", ContentFile(_jpeg_bytes("green")), save=True,
        )
        candidate = Candidate.objects.create(
            election=self.election, name="Cara Njeri", staff=staff,
            position="Treasurer",
        )
        self.assertEqual(candidate.photo_url, staff.image.url)

    def test_candidate_without_linked_person_falls_back(self):
        candidate = Candidate.objects.create(
            election=self.election, name="Manual Candidate",
            position="Secretary",
        )
        self.assertEqual(candidate.photo_url, "")
        self.client.force_login(self.admin)
        body = self.client.get(
            reverse("election_detail", args=[self.election.pk])
        ).content.decode()
        self.assertIn("c-photo-ph", body)
        self.assertIn(">M</span>", body)

    def test_missing_file_does_not_render_a_broken_image(self):
        student = Student.objects.create(
            school=self.school, name="Gone Photo", student_id="GON1",
        )
        student.photo.name = "student_photos/deleted-elsewhere.jpg"
        student.save(update_fields=["photo"])
        candidate = Candidate.objects.create(
            election=self.election, name=student.name, student=student,
            position="Head Prefect",
        )
        self.assertEqual(candidate.photo_url, "")
