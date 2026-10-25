"""Revision Centre + Control Tower Revision Materials tests.

Covers navigation, upload/management, publishing workflow, school isolation,
search/browsing and protected downloads — plus regression checks that the
existing Library Management entry points still work.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from results.models import (
    AuditLog, School, SchoolClass, SchoolSubscription, Subject, Teacher,
    TeacherPermission,
)
from .models import RevisionMaterial

User = get_user_model()

CT_URL = reverse("module_library:ct_revision_materials")
CENTRE_URL = reverse("module_library:revision_centre")


def pdf_file(name="paper.pdf", content=b"%PDF-1.4 test content"):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def make_material(**kwargs):
    """ORM-created RevisionMaterial with a valid PDF file."""
    defaults = {
        "title": "Mathematics Paper 1",
        "material_type": "past_paper",
        "class_name": "Form 3",
        "subject_name": "Mathematics",
        "examination_name": "KCSE",
        "examination_year": 2023,
        "academic_year_name": "2026",
        "term_name": "Term 1",
        "original_filename": "kcse-2023-math.pdf",
        "status": "draft",
    }
    defaults.update(kwargs)
    file = defaults.pop("file", None) or pdf_file()
    material = RevisionMaterial(**defaults)
    material.file.save(file.name, file, save=True)
    return material


class RevisionTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school_a = School.objects.create(name="Alpha Academy", code="ALP")
        cls.school_b = School.objects.create(name="Beta High", code="BET")
        cls.ceo = User.objects.create_user(
            username="ct_boss", email="ct@x.test", password="x", role="ceo")
        cls.admin_a = User.objects.create_user(
            username="admin_a", email="a@x.test", password="x", role="admin")
        cls.admin_a.school = cls.school_a
        cls.admin_a.save()
        cls.admin_b = User.objects.create_user(
            username="admin_b", email="b@x.test", password="x", role="admin")
        cls.admin_b.school = cls.school_b
        cls.admin_b.save()
        today = date.today()
        for school in (cls.school_a, cls.school_b):
            # A signal may already seed a trial subscription for new schools.
            SchoolSubscription.objects.update_or_create(
                school=school,
                defaults={
                    "start_date": today - timedelta(days=5),
                    "end_date": today + timedelta(days=30),
                    "is_active": True,
                })
        cls.klass = SchoolClass.objects.create(
            name="Form 3", school=cls.school_a)
        cls.subject = Subject.objects.create(
            school=cls.school_a, name="Mathematics")
        cls.published = make_material(
            title="Algebra Revision Notes", material_type="revision_notes",
            subject_name="Mathematics", class_name="Form 3",
            status="published", published_at=None)
        cls.draft = make_material(
            title="Draft History Map", material_type="worksheet",
            subject_name="History", class_name="Form 1", status="draft")

    def login(self, user):
        self.client.force_login(user)


class NavigationTests(RevisionTestBase):
    def test_ct_sidebar_entry_visible_to_ceo(self):
        self.login(self.ceo)
        res = self.client.get(CT_URL)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, reverse("module_library:ct_revision_materials"))
        self.assertContains(res, "Revision Materials")

    def test_revision_centre_reachable_through_library_management(self):
        self.login(self.admin_a)
        res = self.client.get(reverse("school_admin_dashboard"))
        self.assertEqual(res.status_code, 200)
        # The sidebar keeps a single Library Management link — no dropdown.
        self.assertContains(res, reverse("module_library:dashboard"))
        self.assertNotContains(res, "librarySubmenu")
        # Revision Centre is a tab inside Library Management itself.
        lib = self.client.get(reverse("module_library:dashboard"))
        self.assertEqual(lib.status_code, 200)
        self.assertContains(lib, reverse("module_library:revision_centre"))

    def test_library_pages_still_render(self):
        self.login(self.admin_a)
        for url in (reverse("module_library:dashboard"),
                    reverse("module_library:catalog"),
                    reverse("module_library:digital_library")):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, url)

    def test_library_module_nav_includes_revision_centre(self):
        self.login(self.admin_a)
        res = self.client.get(reverse("module_library:dashboard"))
        self.assertContains(res, reverse("module_library:revision_centre"))


class AccessControlTests(RevisionTestBase):
    def test_anonymous_redirected_to_login(self):
        for url in (CT_URL, CENTRE_URL,
                    reverse("module_library:ct_revision_upload")):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302, url)
            self.assertIn("login", res["Location"])

    def test_school_admin_cannot_open_ct_management(self):
        self.login(self.admin_a)
        res = self.client.get(CT_URL)
        self.assertEqual(res.status_code, 302)
        self.assertNotEqual(res["Location"],
                            reverse("module_library:ct_revision_materials"))

    def test_school_admin_cannot_upload_or_act(self):
        self.login(self.admin_a)
        res = self.client.post(reverse("module_library:ct_revision_upload"), {
            "title": "Sneaky", "class_name": "Form 1",
            "subject_name": "Math", "material_type": "worksheet",
            "file": pdf_file(),
        })
        self.assertEqual(res.status_code, 302)
        self.assertFalse(RevisionMaterial.objects.filter(title="Sneaky").exists())

        res = self.client.post(
            reverse("module_library:ct_revision_action",
                    args=[self.published.pk]),
            {"action": "unpublish"})
        self.assertEqual(res.status_code, 302)
        self.published.refresh_from_db()
        self.assertEqual(self.published.status, "published")  # unchanged

    def test_teacher_without_library_permission_denied(self):
        teacher_user = User.objects.create_user(
            username="t_no_lib", email="tnl@x.test", password="x",
            role="teacher")
        teacher_user.school = self.school_a
        teacher_user.save()
        teacher = Teacher.objects.create(
            school=self.school_a, full_name="No Lib", email="tnl@x.test",
            user=teacher_user)
        TeacherPermission.objects.update_or_create(
            teacher=teacher, defaults={"can_access_library": False})
        self.login(teacher_user)
        res = self.client.get(CENTRE_URL)
        self.assertEqual(res.status_code, 302)

    def test_teacher_with_library_permission_allowed(self):
        teacher_user = User.objects.create_user(
            username="t_lib", email="tl@x.test", password="x",
            role="teacher")
        teacher_user.school = self.school_a
        teacher_user.save()
        teacher = Teacher.objects.create(
            school=self.school_a, full_name="Lib Teacher", email="tl@x.test",
            user=teacher_user)
        TeacherPermission.objects.update_or_create(
            teacher=teacher, defaults={"can_access_library": True})
        self.login(teacher_user)
        res = self.client.get(CENTRE_URL)
        self.assertEqual(res.status_code, 200)


class UploadAndManagementTests(RevisionTestBase):
    def _upload_payload(self, **overrides):
        data = {
            "title": "Chemistry Mock 2024",
            "class_name": "Form 4",
            "subject_name": "Chemistry",
            "material_type": "mock_paper",
            "examination_name": "Mock",
            "examination_year": "2024",
            "academic_year_name": "2026",
            "term_name": "Term 2",
            "source": "School-internal",
            "description": "Bring a calculator.",
            "status": "draft",
        }
        data.update(overrides)
        return data

    def test_upload_form_class_picker_lists_system_classes_only(self):
        self.login(self.ceo)
        # A class registered by ANOTHER school must be offered as well.
        SchoolClass.objects.create(name="Grade 9", school=self.school_b)
        res = self.client.get(reverse("module_library:ct_revision_upload"))
        self.assertEqual(res.status_code, 200)
        # Strict <select> — the free-text input + datalist are gone.
        self.assertContains(res, 'name="class_name"')
        self.assertNotContains(res, 'list="class-options"')
        # Choices come from the classes/grades of every school, deduplicated.
        self.assertContains(res, 'value="Form 3"')   # school A
        self.assertContains(res, 'value="Grade 9"')  # school B
        # A material whose class is no longer registered stays selectable
        # when editing, so legacy records remain saveable.
        res = self.client.get(
            reverse("module_library:ct_revision_edit", args=[self.draft.pk]))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'value="Form 1" selected')

    def test_authorized_upload_creates_draft(self):
        self.login(self.ceo)
        payload = self._upload_payload()
        file = payload.pop("file", None) or pdf_file("chem.pdf")
        res = self.client.post(
            reverse("module_library:ct_revision_upload"),
            {**payload, "file": file})
        self.assertEqual(res.status_code, 302)
        material = RevisionMaterial.objects.get(title="Chemistry Mock 2024")
        self.assertEqual(material.status, "draft")
        self.assertEqual(material.created_by, self.ceo)
        self.assertEqual(material.original_filename, "chem.pdf")
        # Safe storage name: uuid under revision_materials/, no client name.
        self.assertTrue(material.file.name.startswith("revision_materials/"))
        self.assertNotIn("chem.pdf", material.file.name)

    def test_publish_immediately_from_upload(self):
        self.login(self.ceo)
        payload = self._upload_payload(status="published")
        file = payload.pop("file", None) or pdf_file()
        res = self.client.post(
            reverse("module_library:ct_revision_upload"),
            {**payload, "file": file})
        self.assertEqual(res.status_code, 302)
        material = RevisionMaterial.objects.get(title="Chemistry Mock 2024")
        self.assertEqual(material.status, "published")
        self.assertIsNotNone(material.published_at)
        self.assertEqual(material.published_by, self.ceo)

    def test_required_fields_enforced_server_side(self):
        self.login(self.ceo)
        res = self.client.post(
            reverse("module_library:ct_revision_upload"),
            {"title": "", "class_name": "", "subject_name": "",
             "material_type": "nope"})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(RevisionMaterial.objects.count(), 2)  # setUp only

    def test_invalid_file_rejected(self):
        self.login(self.ceo)
        # Disallowed extension
        res = self.client.post(
            reverse("module_library:ct_revision_upload"),
            {**self._upload_payload(),
             "file": SimpleUploadedFile("evil.exe", b"MZ\x90\x00")})
        self.assertEqual(res.status_code, 400)
        # Content does not match the declared extension
        res = self.client.post(
            reverse("module_library:ct_revision_upload"),
            {**self._upload_payload(),
             "file": pdf_file("fake.pdf", b"<html>not a pdf</html>")})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(
            RevisionMaterial.objects.filter(
                title="Chemistry Mock 2024").count(), 0)

    def test_bad_examination_year_rejected(self):
        self.login(self.ceo)
        res = self.client.post(
            reverse("module_library:ct_revision_upload"),
            {**self._upload_payload(examination_year="1800"),
             "file": pdf_file()})
        self.assertEqual(res.status_code, 400)

    def test_draft_can_be_edited(self):
        self.login(self.ceo)
        res = self.client.post(
            reverse("module_library:ct_revision_edit", args=[self.draft.pk]),
            {"title": "Draft History Map — updated", "class_name": "Form 1",
             "subject_name": "History", "material_type": "worksheet",
             "status": "draft"})
        self.assertEqual(res.status_code, 302)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.title, "Draft History Map — updated")

    def test_file_replacement_keeps_record_and_cleans_old_file(self):
        self.login(self.ceo)
        material = make_material(title="Replaceable")
        old_name = material.file.name
        self.assertTrue(default_storage.exists(old_name))
        res = self.client.post(
            reverse("module_library:ct_revision_edit", args=[material.pk]),
            {"title": "Replaceable", "class_name": "Form 3",
             "subject_name": "Mathematics", "material_type": "worksheet",
             "status": "draft", "file": pdf_file("replacement.pdf",
                                                 b"%PDF-1.4 new edition")})
        self.assertEqual(res.status_code, 302)
        material.refresh_from_db()
        self.assertIsNotNone(material.pk)  # identity preserved
        self.assertNotEqual(material.file.name, old_name)
        self.assertTrue(default_storage.exists(material.file.name))
        self.assertFalse(default_storage.exists(old_name))
        self.assertEqual(material.original_filename, "replacement.pdf")

    def test_publish_unpublish_archive_restore_actions(self):
        self.login(self.ceo)
        action_url = reverse("module_library:ct_revision_action",
                             args=[self.draft.pk])

        self.client.post(action_url, {"action": "publish"})
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "published")
        self.assertIsNotNone(self.draft.published_at)
        self.assertEqual(self.draft.published_by, self.ceo)

        self.client.post(action_url, {"action": "unpublish"})
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "draft")
        self.assertIsNone(self.draft.published_at)

        self.client.post(action_url, {"action": "archive"})
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "archived")

        self.client.post(action_url, {"action": "restore"})
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "draft")

    def test_publish_without_file_blocked(self):
        self.login(self.ceo)
        material = RevisionMaterial.objects.create(
            title="No file yet", material_type="worksheet",
            class_name="Form 2", subject_name="English", status="draft")
        self.client.post(
            reverse("module_library:ct_revision_action", args=[material.pk]),
            {"action": "publish"})
        material.refresh_from_db()
        self.assertEqual(material.status, "draft")

    def test_management_actions_are_audited(self):
        self.login(self.ceo)
        self.client.post(
            reverse("module_library:ct_revision_action",
                    args=[self.draft.pk]),
            {"action": "publish"})
        self.assertTrue(AuditLog.objects.filter(
            model_name="RevisionMaterial",
            object_id=str(self.draft.pk)).exists())

    def test_overview_stats_are_database_backed(self):
        self.login(self.ceo)
        res = self.client.get(CT_URL + "?tab=overview")
        stats = res.context["stats"]
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["published"], 1)
        self.assertEqual(stats["draft"], 1)
        self.assertEqual(stats["archived"], 0)
        self.assertEqual(stats["classes"], 2)  # Form 1 + Form 3


class PublishingWorkflowTests(RevisionTestBase):
    def test_draft_not_visible_in_school_centre(self):
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL)
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, self.draft.title)

    def test_published_visible_with_metadata(self):
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL)
        self.assertContains(res, self.published.title)
        self.assertContains(res, "Form 3")
        self.assertContains(res, "Mathematics")
        self.assertContains(res, "2023")  # examination year

    def test_unpublishing_removes_from_school_view(self):
        self.login(self.ceo)
        material = make_material(title="Temporarily Live", status="published")
        self.client.post(
            reverse("module_library:ct_revision_action", args=[material.pk]),
            {"action": "unpublish"})
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL)
        # Assert on the actual result set (a leftover flash message could
        # still echo the title in the page chrome).
        visible = [m.title for m in res.context["results"]]
        self.assertNotIn("Temporarily Live", visible)
        self.assertNotIn(self.draft.title, visible)
        # …but the record is preserved for management
        material.refresh_from_db()
        self.assertIsNotNone(material.pk)

    def test_archived_material_not_browsed(self):
        make_material(title="Old Papers 2019", status="archived")
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL)
        self.assertNotContains(res, "Old Papers 2019")

    def test_school_isolation_targeted_material(self):
        targeted = make_material(
            title="Only For Beta", status="published")
        targeted.schools.add(self.school_b)
        self.login(self.admin_a)  # school A
        self.assertNotContains(self.client.get(CENTRE_URL), "Only For Beta")
        self.login(self.admin_b)  # school B
        self.assertContains(self.client.get(CENTRE_URL), "Only For Beta")

    def test_edited_metadata_reflected_in_school_view(self):
        self.login(self.ceo)
        self.client.post(
            reverse("module_library:ct_revision_edit",
                    args=[self.published.pk]),
            {"title": self.published.title, "class_name": "Form 4",
             "subject_name": "Mathematics", "material_type": "revision_notes",
             "examination_year": "2023", "status": "published"})
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL)
        self.assertContains(res, "Form 4")


class SearchAndBrowsingTests(RevisionTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.extra = make_material(
            title="Biology Cells Notes", material_type="revision_notes",
            subject_name="Biology", class_name="Form 2",
            examination_year=2021, status="published")

    def test_search_by_title(self):
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL, {"q": "Algebra"})
        self.assertContains(res, "Algebra Revision Notes")
        self.assertNotContains(res, "Biology Cells Notes")

    def test_class_and_type_filters(self):
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL, {"class": "Form 2"})
        self.assertContains(res, "Biology Cells Notes")
        self.assertNotContains(res, "Algebra Revision Notes")

        res = self.client.get(CENTRE_URL, {"type": "revision_notes"})
        self.assertContains(res, "Algebra Revision Notes")
        self.assertContains(res, "Biology Cells Notes")

    def test_examination_year_filter(self):
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL, {"year": "2021"})
        self.assertContains(res, "Biology Cells Notes")
        self.assertNotContains(res, "Algebra Revision Notes")

    def test_combined_filters_and_empty_state(self):
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL,
                              {"type": "revision_notes", "year": "2023",
                               "class": "Form 3"})
        self.assertContains(res, "Algebra Revision Notes")
        self.assertNotContains(res, "Biology Cells Notes")

        res = self.client.get(CENTRE_URL, {"subject": "Nonexistent Subject"})
        self.assertContains(
            res, "No revision materials are available for these filters yet")

    def test_pagination(self):
        for i in range(13):
            make_material(title=f"Paginated Item {i}", status="published")
        self.login(self.admin_a)
        res = self.client.get(CENTRE_URL)
        self.assertEqual(res.context["page_obj"].paginator.count, 15)
        self.assertEqual(len(res.context["page_obj"].object_list), 12)
        res = self.client.get(CENTRE_URL, {"page": 2})
        self.assertEqual(res.context["page_obj"].number, 2)
        self.assertEqual(len(res.context["page_obj"].object_list), 3)


class DownloadAndStorageTests(RevisionTestBase):
    def test_authorized_download_increments_counter(self):
        self.login(self.admin_a)
        url = reverse("module_library:revision_download",
                      args=[self.published.pk])
        before = RevisionMaterial.objects.filter(
            pk=self.published.pk).values_list(
            "download_count", flat=True).get()
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertIn("attachment", res["Content-Disposition"])
        self.assertIn(self.published.original_filename,
                      res["Content-Disposition"])
        self.published.refresh_from_db()
        self.assertEqual(self.published.download_count, before + 1)

    def test_draft_file_not_reachable_by_school_user(self):
        self.login(self.admin_a)
        res = self.client.get(
            reverse("module_library:revision_download",
                    args=[self.draft.pk]))
        self.assertEqual(res.status_code, 404)
        res = self.client.get(
            reverse("module_library:revision_preview",
                    args=[self.draft.pk]))
        self.assertEqual(res.status_code, 404)

    def test_targeted_file_not_reachable_by_other_school(self):
        targeted = make_material(title="Beta Only File", status="published")
        targeted.schools.add(self.school_b)
        self.login(self.admin_a)
        res = self.client.get(
            reverse("module_library:revision_download", args=[targeted.pk]))
        self.assertEqual(res.status_code, 404)

    def test_control_tower_can_open_drafts(self):
        self.login(self.ceo)
        res = self.client.get(
            reverse("module_library:revision_download",
                    args=[self.draft.pk]))
        self.assertEqual(res.status_code, 200)

    def test_direct_media_url_blocked(self):
        self.login(self.admin_a)
        res = self.client.get(f"/media/{self.draft.file.name}")
        self.assertEqual(res.status_code, 404)
        res = self.client.get(f"/media/{self.published.file.name}")
        self.assertEqual(res.status_code, 404)

    def test_anonymous_cannot_download(self):
        res = self.client.get(
            reverse("module_library:revision_download",
                    args=[self.published.pk]))
        self.assertEqual(res.status_code, 302)
        self.assertIn("login", res["Location"])

    def test_preview_falls_back_for_unsupported_format(self):
        docx = SimpleUploadedFile(
            "notes.docx", b"PK\x03\x04docx-bytes",
            content_type="application/vnd.openxmlformats-officedocument"
                         ".wordprocessingml.document")
        material = make_material(title="Word Notes", file=docx,
                                 original_filename="notes.docx",
                                 status="published")
        self.login(self.admin_a)
        res = self.client.get(
            reverse("module_library:revision_preview", args=[material.pk]))
        self.assertRedirects(
            res, reverse("module_library:revision_detail",
                         args=[material.pk]))


class SchoolUploadTests(RevisionTestBase):
    """Schools upload their OWN materials for their records — owned by and
    visible only to that school, never leaking to other schools."""

    URL = reverse("module_library:revision_upload")

    def _payload(self, **overrides):
        data = {
            "title": "School A Local Worksheet",
            "class_name": "Form 3",
            "subject_name": "History",
            "material_type": "worksheet",
            "examination_name": "Class-test",
            "examination_year": "2025",
            "academic_year_name": "2026",
            "term_name": "Term 2",
            "source": "School-internal",
            "description": "For our learners.",
        }
        data.update(overrides)
        return data

    def test_school_staff_can_upload_for_their_records(self):
        self.login(self.admin_a)
        res = self.client.post(
            self.URL, {**self._payload(), "file": pdf_file("worksheet.pdf")})
        self.assertEqual(res.status_code, 302)
        material = RevisionMaterial.objects.get(
            title="School A Local Worksheet")
        self.assertEqual(material.school, self.school_a)   # owned by school A
        self.assertEqual(material.status, "published")     # live in their centre
        self.assertEqual(list(material.schools.all()),
                         [self.school_a])                  # scoped: A only
        self.assertEqual(material.created_by, self.admin_a)

    def test_school_material_visible_only_to_own_school(self):
        self.login(self.admin_a)
        res = self.client.post(
            self.URL, {**self._payload(), "file": pdf_file("ws.pdf")})
        self.assertEqual(res.status_code, 302)
        # Own school sees it in its Revision Centre…
        res = self.client.get(CENTRE_URL)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "School A Local Worksheet")
        # …and staff see the Upload Material button there.
        self.assertContains(res, reverse("module_library:revision_upload"))
        # …the other school does not, but still sees the platform material.
        self.login(self.admin_b)
        res = self.client.get(CENTRE_URL)
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, "School A Local Worksheet")
        self.assertContains(res, self.published.title)

    def test_upload_form_lists_own_school_classes_only(self):
        SchoolClass.objects.create(name="Form 2", school=self.school_b)
        self.login(self.admin_a)
        res = self.client.get(self.URL)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'name="class_name"')
        self.assertContains(res, 'value="Form 3"')      # own class offered
        self.assertNotContains(res, 'value="Form 2"')   # other school's not
        # No platform availability-scope picker on the school side.
        self.assertNotContains(res, 'name="schools"')

    def test_students_and_parents_cannot_upload(self):
        for role in ("student", "parent"):
            user = User.objects.create_user(
                username=f"{role}_x", email=f"{role}@x.test", password="x",
                role=role, school=self.school_a)
            self.login(user)
            res = self.client.get(self.URL)
            self.assertEqual(res.status_code, 302)
            res = self.client.post(
                self.URL,
                {**self._payload(title=f"Nope {role}"), "file": pdf_file()})
            self.assertEqual(res.status_code, 302)
        self.assertFalse(
            RevisionMaterial.objects.filter(title__startswith="Nope").exists())

    def test_ct_user_without_school_redirected(self):
        self.login(self.ceo)
        res = self.client.get(self.URL)
        self.assertEqual(res.status_code, 302)
        self.assertEqual(RevisionMaterial.objects.count(), 2)  # setUp only

    def test_uploads_appear_in_ct_management(self):
        self.login(self.admin_a)
        self.client.post(
            self.URL, {**self._payload(), "file": pdf_file("ws.pdf")})
        self.login(self.ceo)
        res = self.client.get(CT_URL + "?tab=all")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "School A Local Worksheet")

    def test_anonymous_redirected_to_login(self):
        res = self.client.get(self.URL)
        self.assertEqual(res.status_code, 302)
        self.assertIn("login", res["Location"])
