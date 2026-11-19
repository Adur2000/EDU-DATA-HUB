"""Direct /media/ access policy (srms.urls.protected_media).

Sensitive uploads require a signed-in session, a small public allow-list
stays anonymous (school logos, branding, marketing images, bus QR codes),
and revision-material files are never served directly — even to signed-in
users (only the permission-checked preview/download views may).
"""
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase

from results.models import User


class MediaAccessTests(TestCase):
    def setUp(self):
        self._created = []
        self.user = User.objects.create_user(
            username="media_user", password="x", role="teacher")

    def tearDown(self):
        for name in self._created:
            try:
                default_storage.delete(name)
            except OSError:
                pass

    def _save(self, name):
        saved = default_storage.save(name, ContentFile(b"fixture-bytes"))
        self._created.append(saved)
        return saved

    def test_anonymous_get_404_for_sensitive_media(self):
        name = self._save("student_photos/pupil.png")
        resp = self.client.get(f"/media/{name}")
        self.assertEqual(resp.status_code, 404)

    def test_signed_in_user_can_load_media(self):
        name = self._save("student_photos/pupil.png")
        self.client.force_login(self.user)
        resp = self.client.get(f"/media/{name}")
        self.assertEqual(resp.status_code, 200)

    def test_public_allow_list_served_anonymously(self):
        name = self._save("school_logos/logo.png")
        resp = self.client.get(f"/media/{name}")
        self.assertEqual(resp.status_code, 200)

    def test_staff_documents_require_a_session(self):
        name = self._save("staff_documents/national_id/scan.pdf")
        resp = self.client.get(f"/media/{name}")
        self.assertEqual(resp.status_code, 404)
        self.client.force_login(self.user)
        resp = self.client.get(f"/media/{name}")
        self.assertEqual(resp.status_code, 200)

    def test_signed_onboarding_contracts_never_served_directly(self):
        """A signed contract is a cross-tenant document; only the capability-
        checked onboarding view may stream it, never a bare /media/ URL."""
        name = self._save("onboarding/signed/contract.pdf")
        self.client.force_login(self.user)
        resp = self.client.get(f"/media/{name}")
        self.assertEqual(resp.status_code, 404)

    def test_revision_materials_never_served_directly(self):
        name = self._save("revision_materials/2026/10/paper.pdf")
        self.client.force_login(self.user)
        resp = self.client.get(f"/media/{name}")
        self.assertEqual(resp.status_code, 404)
