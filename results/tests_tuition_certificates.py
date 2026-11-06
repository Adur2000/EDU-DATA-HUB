"""Certificate Management — tenancy, serials, PDF, QR verification, portals.

Acceptance criteria exercised here:

* tenant-branded branding (logo upload, Control Tower route) and isolation,
* unique, sequential serials per tenant (and no reuse after revocation),
* issuance snapshot so branding changes never rewrite issued certificates,
* print-ready PDF bytes,
* public verification (valid / revoked / unknown) with minimum disclosure,
* student portal ownership (own certificates only),
* tutors: read-only, no implicit issuance.
"""

from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from . import tuition_certificates as engine
from .models import (
    SchoolFeatureAccess,
    TuitionCertificate,
    TuitionCertificateBranding,
    TuitionCertificateType,
    TuitionRoomStudent,
    TuitionStudentUserLink,
    TuitionTeacherAccess,
)
from .tests_tuition_security import TuitionBase

User = get_user_model()
TODAY = timezone.localdate()


def _png(name="logo.png", colour="navy"):
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (48, 48), colour).save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class CertificateTestCase(TuitionBase):
    """Shared fixtures: a type, a portal account linked to a student."""

    def setUp(self):
        super().setUp()
        engine.ensure_certificate_types(self.school_a)
        self.ctype = TuitionCertificateType.objects.filter(
            school=self.school_a).order_by("name").first()
        # TuitionBase already links student_user_a to "Portal Pupil"; point
        # that single account at the student this suite issues for.
        TuitionStudentUserLink.objects.filter(
            student_user=self.student_user_a).update(tuition_student=self.student)
        self.link = TuitionStudentUserLink.objects.get(
            student_user=self.student_user_a)
        self.other = TuitionRoomStudent.objects.create(
            school=self.school_a, name="Other Learner", date_registered=TODAY)

    def _issue(self, client=None, student=None, school_type=None, date=None):
        client = client or self.client
        client.force_login(self.admin_a)
        response = client.post(reverse("tuition_certificate_create"), {
            "action": "issue",
            "student": (student or self.student).pk,
            "certificate_type": (school_type or self.ctype).pk,
            "subject": self.subject.pk,
            "programme_name": "",
            "achievement_statement": "",
            "award_date": (date or TODAY).isoformat(),
        })
        # Consume the flash message (it names the serial) so later assertions
        # look at page content, not the previous action's banner.
        client.get(reverse("tuition_certificate_dashboard"))
        return response

    def _cert(self, student=None):
        return TuitionCertificate.objects.get(
            student=student or self.student)


class SerialTests(CertificateTestCase):
    def test_serials_are_unique_and_sequential_per_tenant(self):
        for _ in range(3):
            self.assertEqual(self._issue().status_code, 302)
        serials = list(TuitionCertificate.objects
                       .filter(school=self.school_a)
                       .order_by("issued_at").values_list("serial", flat=True))
        prefix = engine.certificate_prefix(self.school_a)
        self.assertEqual(len(serials), 3)
        self.assertEqual(len(set(serials)), 3)
        self.assertEqual(serials[0], f"{prefix}-{TODAY.year}-000001")
        self.assertEqual(serials[2], f"{prefix}-{TODAY.year}-000003")

    def test_allocator_never_reuses_a_number(self):
        serials = {engine.allocate_certificate_serial(self.school_a, TODAY.year)
                   for _ in range(40)}
        self.assertEqual(len(serials), 40)

    def test_revoked_serial_is_never_reissued(self):
        self._issue()
        cert = self._cert()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_certificate_revoke", args=[cert.pk]),
                         {"revocation_reason": "Issued in error"})
        cert.refresh_from_db()
        self.assertEqual(cert.status, "revoked")
        new_serial = engine.allocate_certificate_serial(
            self.school_a, TODAY.year)
        self.assertNotEqual(new_serial, cert.serial)


class IssuanceTests(CertificateTestCase):
    def test_preview_does_not_create_a_record(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("tuition_certificate_create"), {
            "action": "preview", "student": self.student.pk,
            "certificate_type": self.ctype.pk, "subject": self.subject.pk,
            "award_date": TODAY.isoformat(),
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Certificate of")
        self.assertContains(resp, "PREVIEW")
        self.assertFalse(TuitionCertificate.objects.exists())

    def test_issuing_records_the_snapshot_and_redirects(self):
        resp = self._issue()
        self.assertEqual(resp.status_code, 302)
        cert = self._cert()
        self.assertEqual(cert.status, "issued")
        self.assertEqual(cert.school, self.school_a)
        self.assertEqual(cert.issued_by, self.admin_a)
        self.assertEqual(len(cert.verification_ref), 32)
        self.assertEqual(cert.branding_snapshot["institution_name"],
                         self.school_a.name)

    def test_future_award_date_is_rejected(self):
        self.client.force_login(self.admin_a)
        future = TODAY.replace(year=TODAY.year + 1)
        resp = self.client.post(reverse("tuition_certificate_create"), {
            "action": "issue", "student": self.student.pk,
            "certificate_type": self.ctype.pk, "subject": self.subject.pk,
            "award_date": future.isoformat(),
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(TuitionCertificate.objects.exists())

    def test_pdf_download_is_a_real_pdf(self):
        self._issue()
        cert = self._cert()
        resp = self.client.get(reverse("tuition_certificate_pdf",
                                       args=[cert.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertGreater(len(resp.content), 3000)

    def test_branding_change_does_not_rewrite_issued_certificate(self):
        self._issue()
        cert = self._cert()
        original = cert.branding_snapshot["institution_name"]
        self.school_a.name = "Renamed Centre"
        self.school_a.save(update_fields=["name"])
        TuitionCertificateBranding.objects.filter(
            school=self.school_a).update(tagline="Brand new tagline")
        cert.refresh_from_db()
        self.assertEqual(cert.branding_snapshot["institution_name"], original)
        self.assertNotEqual(cert.branding_snapshot.get("tagline"),
                            "Brand new tagline")


class SignatureBlockTests(CertificateTestCase):
    """Both ruled signatures must always be readable — Head of Tuition and
    Programme Director — even before a centre fills in people's names."""

    def test_default_roles_are_printed_when_only_designations_exist(self):
        self._issue()
        ctx = engine.certificate_context(self._cert())
        self.assertEqual([s["label"] for s in ctx["signatories"]],
                         ["Head of Tuition", "Programme Director"])
        self.assertEqual([s["role"] for s in ctx["signatories"]],
                         ["Authorised signatory", "Authorised signatory"])

    def test_configured_names_replace_the_role_labels(self):
        engine.get_branding(self.school_a)
        TuitionCertificateBranding.objects.filter(school=self.school_a).update(
            signatory1_name="Dr. James Mwangi",
            signatory1_designation="Head of Tuition",
            signatory2_name="Mrs. Grace Njoroge",
            signatory2_designation="Programme Director")
        self._issue()
        ctx = engine.certificate_context(self._cert())
        self.assertEqual([(s["label"], s["role"]) for s in ctx["signatories"]],
                         [("Dr. James Mwangi", "Head of Tuition"),
                          ("Mrs. Grace Njoroge", "Programme Director")])

    def test_pdf_carries_both_signature_roles(self):
        from pypdf import PdfReader

        self._issue()
        resp = self.client.get(reverse("tuition_certificate_pdf",
                                       args=[self._cert().pk]))
        text = "\n".join(page.extract_text() or ""
                         for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn("Head of Tuition", text)
        self.assertIn("Programme Director", text)

    def test_issued_page_shows_both_signature_roles(self):
        self._issue()
        resp = self.client.get(reverse("tuition_certificate_detail",
                                       args=[self._cert().pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Head of Tuition")
        self.assertContains(resp, "Programme Director")

    def test_branding_defaults_fill_both_designations(self):
        branding = TuitionCertificateBranding.objects.create(school=self.school_a)
        TuitionCertificateBranding.objects.filter(pk=branding.pk).update(
            signatory1_designation="", signatory2_designation="")
        branding = engine.get_branding(self.school_a)
        self.assertEqual(branding.signatory1_designation, "Head of Tuition")
        self.assertEqual(branding.signatory2_designation, "Programme Director")


class VerificationTests(CertificateTestCase):
    def test_valid_certificate_verifies_publicly(self):
        self._issue()
        cert = self._cert()
        resp = self.client.get(reverse("tuition_certificate_verify",
                                       args=[cert.verification_ref]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn(cert.serial, html)
        self.assertIn(cert.student_name, html)
        self.assertIn("valid", html)

    def test_revoked_certificate_reports_revoked(self):
        self._issue()
        cert = self._cert()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_certificate_revoke", args=[cert.pk]),
                         {"revocation_reason": "Wrong programme"})
        resp = self.client.get(reverse("tuition_certificate_verify",
                                       args=[cert.verification_ref]))
        html = resp.content.decode()
        self.assertIn("revoked", html.lower())
        self.assertIn("Wrong programme", html)

    def test_unknown_reference_is_not_found(self):
        resp = self.client.get(reverse("tuition_certificate_verify",
                                       args=["not-a-real-reference"]))
        self.assertEqual(resp.status_code, 404)
        self.assertIn("No certificate found", resp.content.decode())

    def test_serial_alone_does_not_resolve_a_certificate(self):
        self._issue()
        cert = self._cert()
        resp = self.client.get(reverse("tuition_certificate_verify",
                                       args=[cert.serial]))
        self.assertEqual(resp.status_code, 404)


class TenantIsolationTests(CertificateTestCase):
    def test_other_tenant_cannot_open_or_download_the_certificate(self):
        self._issue()
        cert = self._cert()
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(
            reverse("tuition_certificate_detail", args=[cert.pk])).status_code, 404)
        self.assertEqual(self.client.get(
            reverse("tuition_certificate_pdf", args=[cert.pk])).status_code, 404)

    def test_register_only_lists_own_tenant(self):
        self._issue()
        self.client.force_login(self.admin_b)
        html = self.client.get(
            reverse("tuition_certificate_register")).content.decode()
        self.assertNotIn(self._cert().serial, html)

    def test_branding_is_per_tenant(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("tuition_certificate_settings"), {
            "action": "branding", "tagline": "A Centre Excellence",
            "certificate_prefix": "TCA", "logo": _png(),
        })
        self.assertEqual(resp.status_code, 302)
        self.school_a.refresh_from_db()
        self.assertTrue(self.school_a.logo.name.endswith(".png"))
        self.assertEqual(engine.get_branding(self.school_a).tagline,
                         "A Centre Excellence")
        self.assertFalse(bool(self.school_b.logo))
        self.assertFalse(TuitionCertificateBranding.objects
                         .filter(school=self.school_b).exists())

    def test_control_tower_edits_one_tenant_branding(self):
        self.client.force_login(self.ceo)
        resp = self.client.get(reverse("ct_tuition_branding",
                                       args=[self.school_a.pk]))
        self.assertEqual(resp.status_code, 200)
        self.client.post(reverse("ct_tuition_branding", args=[self.school_a.pk]), {
            "action": "branding", "tagline": "Set by the Control Tower",
        })
        self.assertEqual(engine.get_branding(self.school_a).tagline,
                         "Set by the Control Tower")
        self.assertFalse(TuitionCertificateBranding.objects
                         .filter(school=self.school_b).exists())


class PortalAndPermissionTests(CertificateTestCase):
    def test_student_sees_and_downloads_only_own_certificate(self):
        self._issue()
        mine = self._cert()
        self._issue(student=self.other)
        theirs = self._cert(self.other)
        self.client.force_login(self.student_user_a)
        resp = self.client.get(reverse("tuition_student_certificates"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn(mine.serial, html)
        self.assertNotIn(theirs.serial, html)
        self.assertEqual(self.client.get(reverse(
            "tuition_student_certificate_pdf", args=[mine.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse(
            "tuition_student_certificate_pdf", args=[theirs.pk])).status_code, 404)

    def test_student_without_link_has_no_certificate_page(self):
        self.client.force_login(self.student_user_a)
        self.link.delete()
        self.assertEqual(self.client.get(
            reverse("tuition_student_certificates")).status_code, 404)

    def test_tutor_cannot_issue_certificates(self):
        TuitionTeacherAccess.objects.filter(teacher=self.tutor).update(
            can_students=True)
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_certificate_create"))
        self.assertNotEqual(resp.status_code, 200)
        self.assertFalse(TuitionCertificate.objects.exists())

    def test_tutor_reads_certificates_of_own_students_only(self):
        self._issue()
        TuitionTeacherAccess.objects.filter(teacher=self.tutor).update(
            can_students=True)
        self.client.force_login(self.tutor_user)
        resp = self.client.get(reverse("tuition_tutor_certificates"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn(self._cert().serial, html)
        # Read-only: no issuance link anywhere on the tutor page.
        self.assertNotIn(reverse("tuition_certificate_create"), html)

    def test_plain_teacher_is_kept_out_of_certificate_management(self):
        self.client.force_login(self.teacher_a)
        self.assertNotEqual(self.client.get(
            reverse("tuition_certificate_dashboard")).status_code, 200)

    def test_tuition_only_tenant_can_issue(self):
        engine.ensure_certificate_types(self.centre_c)
        ctype = TuitionCertificateType.objects.filter(school=self.centre_c).first()
        centre_student = TuitionRoomStudent.objects.create(
            school=self.centre_c, name="Centre Learner", date_registered=TODAY)
        self.client.force_login(self.admin_c)
        resp = self.client.post(reverse("tuition_certificate_create"), {
            "action": "issue", "student": centre_student.pk,
            "certificate_type": ctype.pk, "programme_name": "Evening Programme",
            "award_date": TODAY.isoformat(),
        })
        self.assertEqual(resp.status_code, 302)
        cert = TuitionCertificate.objects.get(student=centre_student)
        self.assertEqual(cert.school, self.centre_c)
        self.assertEqual(cert.subject_name, "Evening Programme")


class AdminPageRenderTests(CertificateTestCase):
    def test_every_admin_page_renders(self):
        self.client.force_login(self.admin_a)
        for name in (
            "tuition_certificate_dashboard",
            "tuition_certificate_create",
            "tuition_certificate_register",
            "tuition_certificate_settings",
            "tuition_certificate_verify_lookup",
        ):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 200, name)
        self._issue()
        cert = self._cert()
        self.assertEqual(self.client.get(reverse(
            "tuition_certificate_detail", args=[cert.pk])).status_code, 200)


class SettingsTests(CertificateTestCase):
    def test_type_in_use_cannot_be_deleted(self):
        self._issue()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_certificate_settings"), {
            "action": "delete_type", "type_id": self.ctype.pk})
        self.assertTrue(TuitionCertificateType.objects.filter(
            pk=self.ctype.pk).exists())

    def test_new_type_can_be_hidden(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("tuition_certificate_settings"), {
            "action": "add_type", "name": "Certificate of Leadership"})
        ctype = TuitionCertificateType.objects.get(
            school=self.school_a, name="Certificate of Leadership")
        self.client.post(reverse("tuition_certificate_settings"), {
            "action": "toggle_type", "type_id": ctype.pk})
        ctype.refresh_from_db()
        self.assertFalse(ctype.is_active)

    def test_logo_upload_rejects_non_images(self):
        self.client.force_login(self.admin_a)
        bad = SimpleUploadedFile("notes.txt", b"not an image",
                                 content_type="text/plain")
        self.client.post(reverse("tuition_certificate_settings"), {
            "action": "branding", "tagline": "x", "logo": bad})
        self.school_a.refresh_from_db()
        self.assertFalse(bool(self.school_a.logo))
