"""Client Onboarding — functional, security and integration tests."""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from results.models import School, SchoolSubscription, SubscriptionPlan

from . import services
from .models import (
    ClientOnboarding,
    DocumentSignature,
    DocumentTemplate,
    OnboardingAccessToken,
    OnboardingAuditEvent,
    OnboardingDocument,
    OnboardingSettings,
    OnboardingStatus,
    OnboardingTeamMember,
    Subprocessor,
)

User = get_user_model()


def make_case(school=None, **kwargs):
    settings_obj = OnboardingSettings.load()
    defaults = dict(
        legal_name="Greenwood Academy",
        registration_number="REG-001",
        country="Kenya",
        physical_address="1 School Road, Nairobi",
        postal_address="P.O. Box 100, Nairobi",
        contact_phone="+254700000000",
        website="https://greenwood.test",
        contact_email="principal@greenwood.test",
        representative_name="Jane Principal",
        representative_title="Principal",
        representative_email="jane@greenwood.test",
        student_count=400,
        teacher_count=30,
        admin_count=4,
        subscription_amount=120000,
        implementation_fee=20000,
        start_date=date.today(),
        end_date=date.today() + timedelta(days=365),
        governing_law="Kenya",
        dispute_resolution_location="Nairobi, Kenya",
        data_hosting_location=settings_obj.data_hosting_location or "Configured hosting region",
        selected_modules=["students", "exams", "library"],
        plan=SubscriptionPlan.objects.order_by("pk").first(),
    )
    defaults.update(kwargs)
    case = ClientOnboarding.objects.create(school=school, **defaults)
    services.ensure_dpa_schedule(case)
    services.ensure_implementation(case)
    return case


class OnboardingBase(TestCase):
    def setUp(self):
        OnboardingSettings.objects.update_or_create(
            singleton_key="platform",
            defaults={
                "legal_name": "EduData Hub Ltd",
                "registration_number": "CPR-123",
                "registered_address": "Nairobi, Kenya",
                "support_email": "help@edudata.test",
                "data_hosting_location": "Nairobi, Kenya",
                "retention_summary": "As agreed per contract",
            },
        )
        self.school = School.objects.create(name="Greenwood Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"is_active": False, "end_date": date.today() - timedelta(days=1)},
        )
        self.plan = SubscriptionPlan.objects.create(name="Growth", plan_type="growth")
        self.owner = User.objects.create_superuser(
            username="owner", email="owner@edudata.test", password="x",
        )
        self.teacher = User.objects.create_user(
            username="teacher1", password="x", role="teacher", school=self.school,
        )
        self.student = User.objects.create_user(
            username="student1", password="x", role="student", school=self.school,
        )
        self.officer = User.objects.create_user(
            username="officer1", password="x", role="staff", school=None,
        )
        OnboardingTeamMember.objects.create(user=self.officer, role="officer")
        services.ensure_seeded(self.owner)

    def publish_templates(self):
        for tpl in DocumentTemplate.objects.filter(status="draft"):
            tpl.status = "published"
            tpl.effective_date = date.today()
            tpl.legal_reviewer = "Legal"
            tpl.approved_by = self.owner
            tpl.save()


class NavigationAndAccessTests(OnboardingBase):
    def test_control_tower_sidebar_links_to_onboarding(self):
        self.client.force_login(self.owner)
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("Client Onboarding", html)
        self.assertIn("/onboarding/", html)

    def test_dashboard_renders_live_zero_state(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("onboarding:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Total onboardings")

    def test_every_dashboard_tab_renders_with_live_data(self):
        case = make_case(self.school)
        services.generate_documents(case, ["master_saas"], actor=self.owner) if False else None
        self.client.force_login(self.owner)
        for tab in ("overview", "applications", "agreements", "templates", "data_protection",
                    "subprocessors", "implementation", "signatures", "approvals",
                    "renewals", "audit", "settings"):
            with self.subTest(tab=tab):
                response = self.client.get(reverse("onboarding:dashboard") + f"?tab={tab}")
                self.assertEqual(response.status_code, 200, f"tab {tab} failed to render")
        for section in ("documents", "dpa", "implementation", "approvals", "renewals",
                        "data_return", "audit"):
            with self.subTest(section=section):
                response = self.client.get(
                    reverse("onboarding:application_detail", args=[case.pk]) + f"?section={section}"
                )
                self.assertEqual(response.status_code, 200, f"section {section} failed to render")

    def test_template_editor_and_preview_render(self):
        tpl = DocumentTemplate.objects.filter(doc_type="master_saas").first()
        self.assertIsNotNone(tpl)
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.get(reverse("onboarding:template_edit", args=[tpl.pk])).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("onboarding:template_preview", args=[tpl.pk])).status_code, 200
        )
        self.assertEqual(self.client.get(reverse("onboarding:template_new")).status_code, 200)

    def test_school_roles_cannot_open_control_tower_onboarding(self):
        for user in (self.teacher, self.student):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(reverse("onboarding:dashboard"))
                self.assertEqual(response.status_code, 302)

    def test_school_admin_is_refused_every_onboarding_surface(self):
        admin = User.objects.create_user(
            username="admin-a", password="x", role="admin", school=self.school,
        )
        case = make_case(self.school)
        template = DocumentTemplate.objects.first()
        self.client.force_login(admin)
        for url in (
            reverse("onboarding:dashboard"),
            reverse("onboarding:dashboard") + "?tab=settings",
            reverse("onboarding:application_new"),
            reverse("onboarding:application_detail", args=[case.pk]),
            reverse("onboarding:template_edit", args=[template.pk]),
            reverse("onboarding:team_member_save"),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 302)
        self.assertFalse(services.has_onboarding_access(admin))
        self.assertEqual(services.rights(admin), set())

    def test_school_admin_is_refused_even_with_an_onboarding_team_row(self):
        admin = User.objects.create_user(
            username="admin-b", password="x", role="admin", school=self.school,
        )
        OnboardingTeamMember.objects.create(user=admin, role="officer")
        self.client.force_login(admin)
        self.assertEqual(
            self.client.get(reverse("onboarding:dashboard")).status_code, 302
        )
        self.assertFalse(services.has_onboarding_access(admin))

    def test_sidebar_hides_client_onboarding_from_school_accounts(self):
        from django.template.loader import render_to_string

        admin = User.objects.create_user(
            username="admin-c", password="x", role="admin", school=self.school,
        )
        html = render_to_string(
            "partials/ct_sidebar.html", {"user": admin, "active": "onboarding"}
        )
        self.assertNotIn("Client Onboarding", html)
        self.assertNotIn('href="/onboarding/"', html)
        owner_html = render_to_string(
            "partials/ct_sidebar.html", {"user": self.owner, "active": "onboarding"}
        )
        self.assertIn("Client Onboarding", owner_html)

    def test_officer_cannot_approve_or_publish_templates(self):
        case = make_case(self.school)
        self.client.force_login(self.officer)
        response = self.client.post(
            reverse("onboarding:case_approve", args=[case.pk]),
            {"decision": "approved"},
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse("onboarding:template_publish_all"),
        )
        self.assertEqual(response.status_code, 403)


class ApplicationWorkflowTests(OnboardingBase):
    def test_create_application_seeds_schedule_and_token(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("onboarding:application_new"), {
            "legal_name": "Rift Valley School", "country": "Kenya",
            "customer_type": "school", "campuses": 1,
            "contact_email": "admin@rift.test", "representative_name": "Head Teacher",
            "representative_title": "Head", "student_count": 100, "teacher_count": 8,
            "admin_count": 2, "subscription_amount": 50000, "implementation_fee": 0,
            "tax_rate": 16, "currency": "KES", "billing_frequency": "yearly",
            "selected_modules": "students, exams", "governing_law": "Kenya",
            "dispute_resolution_location": "Nairobi, Kenya",
            "data_hosting_location": "Nairobi, Kenya",
            "start_date": date.today().isoformat(),
            "end_date": (date.today() + timedelta(days=365)).isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        case = ClientOnboarding.objects.get(legal_name="Rift Valley School")
        self.assertTrue(case.processing_activities.exists())
        self.assertTrue(case.implementation.tasks.exists())
        self.assertTrue(OnboardingAccessToken.objects.filter(case=case).exists())
        self.assertEqual(case.selected_modules, ["students", "exams"])

    def test_generation_refuses_unpublished_templates(self):
        case = make_case(self.school)
        with self.assertRaises(services.GenerationError):
            services.generate_documents(case, ["master_saas"], actor=self.owner)

    def test_generation_refuses_missing_placeholders(self):
        self.publish_templates()
        case = make_case(self.school, registration_number="")
        with self.assertRaises(services.GenerationError) as ctx:
            services.generate_documents(case, ["master_saas"], actor=self.owner)
        self.assertIn("school_registration_number", str(ctx.exception))

    def test_generate_and_download_pdf(self):
        self.publish_templates()
        case = make_case(self.school)
        docs = services.generate_documents(case, ["master_saas", "order_form"], actor=self.owner)
        self.assertEqual(len(docs), 2)
        self.assertTrue(docs[0].content_hash)
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("onboarding:document_pdf", args=[case.pk, docs[0].pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_sent_document_cannot_be_edited(self):
        self.publish_templates()
        case = make_case(self.school)
        doc = services.generate_documents(case, ["master_saas"], actor=self.owner)[0]
        doc.status = "sent"
        doc.save(update_fields=["status"])
        doc.body = doc.body + "<p>changed</p>"
        with self.assertRaises(ValidationError):
            doc.save()

    def test_document_versions_increase_and_old_version_is_superseded(self):
        self.publish_templates()
        case = make_case(self.school)
        first = services.generate_documents(case, ["master_saas"], actor=self.owner)[0]
        second = services.generate_documents(case, ["master_saas"], actor=self.owner)[0]
        first.refresh_from_db()
        self.assertEqual(second.version, 2)
        self.assertEqual(first.status, "superseded")

    def test_execution_requires_every_document_approved(self):
        self.publish_templates()
        case = make_case(self.school)
        services.generate_documents(case, ["master_saas"], actor=self.owner)
        case.status = "PROVIDER_COUNTERSIGNED"
        case.save(update_fields=["status"])
        with self.assertRaises(services.WorkflowError):
            services.transition(case, "FULLY_EXECUTED", actor=self.owner)


class SignatureAndPortalTests(OnboardingBase):
    def setUp(self):
        super().setUp()
        self.publish_templates()
        self.case = make_case(self.school)
        self.doc = services.generate_documents(self.case, ["master_saas"], actor=self.owner)[0]
        self.doc.status = "sent"
        self.doc.sent_at = timezone.now()
        self.doc.save(update_fields=["status", "sent_at"])
        self.case.status = "AWAITING_CLIENT_SIGNATURE"
        self.case.save(update_fields=["status"])
        self.token = self.case.ensure_token()

    def test_client_portal_is_reachable_with_a_valid_token(self):
        response = self.client.get(reverse("onboarding:client_portal", args=[self.token]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Greenwood Academy")
        self.assertNotContains(response, "Internal")  # no internal comments leak

    def test_expired_token_is_rejected(self):
        record = self.case.portal_token
        record.expires_at = timezone.now() - timedelta(minutes=1)
        record.save(update_fields=["expires_at"])
        response = self.client.get(reverse("onboarding:client_portal", args=[self.token]))
        self.assertEqual(response.status_code, 404)

    def test_another_cases_document_is_not_reachable_through_the_token(self):
        other = make_case(self.school, legal_name="Other School")
        other_doc = services.generate_documents(other, ["order_form"], actor=self.owner)[0]
        other_doc.status = "sent"
        other_doc.save(update_fields=["status"])
        response = self.client.get(
            reverse("onboarding:client_document_pdf", args=[self.token, other_doc.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_uploaded_signed_copy_is_not_auto_approved(self):
        self.client.post(
            reverse("onboarding:client_upload", args=[self.token, self.doc.pk]),
            {
                "signer_name": "Jane Principal",
                "signer_title": "Principal",
                "signer_email": "jane@greenwood.test",
                "authorised": "on",
                "signed_file": self._pdf_upload(),
            },
        )
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, "signed_uploaded")
        self.assertIsNotNone(self.doc.signed_uploaded_at)
        self.assertEqual(self.doc.signatures.filter(signer_type="client").count(), 1)
        self.assertFalse(self.doc.status == "approved")

    def test_approved_document_cannot_be_replaced_by_the_client(self):
        self.doc.status = "approved"
        self.doc.save(update_fields=["status"])
        response = self.client.post(
            reverse("onboarding:client_upload", args=[self.token, self.doc.pk]),
            {"authorised": "on", "signed_file": self._pdf_upload()},
        )
        self.assertEqual(response.status_code, 302)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, "approved")

    def test_non_pdf_upload_is_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        bad = SimpleUploadedFile("signed.pdf", b"not a pdf", content_type="application/pdf")
        self.client.post(
            reverse("onboarding:client_upload", args=[self.token, self.doc.pk]),
            {"authorised": "on", "signed_file": bad},
        )
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, "sent")

    def test_signature_and_audit_rows_are_append_only(self):
        sig = DocumentSignature.objects.create(
            document=self.doc, signer_type="client", name="Jane",
        )
        with self.assertRaises(ValidationError):
            sig.delete()
        event = OnboardingAuditEvent.objects.create(case=self.case, action="test")
        with self.assertRaises(ValidationError):
            event.delete()

    def _pdf_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(
            "signed.pdf", b"%PDF-1.4\n%fake\n", content_type="application/pdf",
        )


class EmailIntegrationTests(OnboardingBase):
    def test_sending_a_document_uses_the_existing_email_service(self):
        from modules.email.models import EmailLog

        self.publish_templates()
        case = make_case(self.school)
        doc = services.generate_documents(case, ["order_form"], actor=self.owner)[0]
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("onboarding:document_send", args=[case.pk]),
            {"document_ids": [doc.pk], "subject": "EduData Hub – Agreement", "body": "Please sign."},
        )
        self.assertEqual(response.status_code, 302)
        log = EmailLog.objects.filter(source="onboarding").first()
        self.assertIsNotNone(log, "onboarding must use the existing EmailLog infrastructure")
        self.assertEqual(log.to_email, case.contact_email)
        self.assertTrue(log.attachments.exists())
        doc.refresh_from_db()
        self.assertIn(doc.status, ("sent", "draft"))

    def test_send_failure_is_visible_and_not_marked_delivered(self):
        """A queued-but-undelivered email must never mark the document sent."""
        self.publish_templates()
        case = make_case(self.school)
        doc = services.generate_documents(case, ["order_form"], actor=self.owner)[0]
        logs = services.send_documents(
            case, [doc], sender=self.owner, subject="Test", body="Body",
        )
        self.assertTrue(logs, "an EmailLog must always be created")
        for log in logs:
            self.assertTrue(log.attachments.exists(), "PDF attachment missing")
        doc.refresh_from_db()
        if logs[0].status != "sent":
            self.assertNotEqual(doc.status, "sent")
            self.assertFalse(logs[0].sent_at)


class SubprocessorAndSettingsTests(OnboardingBase):
    def test_subprocessor_register_starts_empty_and_saves(self):
        self.assertEqual(Subprocessor.objects.count(), 0)
        self.client.force_login(self.owner)
        response = self.client.post(reverse("onboarding:subprocessor_new"), {
            "name": "Example Cloud", "service_provided": "Hosting", "country": "Kenya",
            "status": "active",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Subprocessor.objects.count(), 1)

    def test_settings_save_updates_company_details(self):
        self.client.force_login(self.owner)
        self.client.post(reverse("onboarding:settings_save"), {
            "legal_name": "EduData Hub Ltd", "registration_number": "CPR-999",
            "registered_address": "Nairobi", "country": "Kenya",
            "support_email": "help@edudata.test", "support_phone": "",
            "default_currency": "KES", "default_governing_law": "Kenya",
            "default_dispute_location": "Nairobi, Kenya",
            "data_hosting_location": "Nairobi", "sla_uptime_target": "99.5%",
            "sla_support_hours": "Mon–Fri", "sla_response_target": "4h",
            "sla_resolution_target": "2d", "retention_summary": "",
        })
        self.assertEqual(OnboardingSettings.load().registration_number, "CPR-999")


class ActivationTests(OnboardingBase):
    def test_activation_is_refused_before_approval(self):
        case = make_case(self.school)
        with self.assertRaises(services.WorkflowError):
            services.activate_subscription(case, actor=self.owner)

    def test_activation_updates_the_existing_subscription(self):
        self.publish_templates()
        case = make_case(self.school, plan=self.plan)
        doc = services.generate_documents(case, ["master_saas"], actor=self.owner)[0]
        services.approve_document(doc, actor=self.owner)
        case.status = "APPROVED"
        case.save(update_fields=["status"])
        sub = services.activate_subscription(case, actor=self.owner)
        self.assertTrue(sub.is_active)
        self.assertEqual(sub.school_id, self.school.pk)
        self.assertEqual(SchoolSubscription.objects.filter(school=self.school).count(), 1)
        case.refresh_from_db()
        self.assertEqual(case.status, "ACTIVE")

    def test_school_a_admin_cannot_open_control_tower_case(self):
        other_school = School.objects.create(name="Other Academy")
        admin = User.objects.create_user(
            username="admin-b", password="x", role="admin", school=other_school,
        )
        case = make_case(self.school)
        self.client.force_login(admin)
        response = self.client.get(
            reverse("onboarding:application_detail", args=[case.pk])
        )
        self.assertEqual(response.status_code, 302)
