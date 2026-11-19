"""Workflow, generation, email and audit services for Client Onboarding."""
import io
import logging

from django.db import transaction
from django.utils import timezone
from django.utils.html import escape

from results.audit import log_event
from results.models import School, SchoolSubscription

from .documents import (
    DEFAULT_PROCESSING_ACTIVITIES,
    PLACEHOLDER_RE,
    build_context,
    document_pdf_bytes,
    missing_placeholders,
    render_body,
    seed_templates,
)
from .models import (
    DOC_TYPES,
    ClientOnboarding,
    DataProcessingActivity,
    DocumentSignature,
    DocumentTemplate,
    ImplementationProject,
    ImplementationTask,
    OnboardingApproval,
    OnboardingAuditEvent,
    OnboardingEmailTemplate,
    OnboardingSettings,
    OnboardingStatus,
    OnboardingDocument,
    Subprocessor,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------
FULL_ROLES = {"ceo", "super_admin"}


def is_control_tower(user):
    """Platform Control Tower account — never a school-bound account."""
    if getattr(user, "is_superuser", False):
        return True
    return (
        getattr(user, "role", None) in FULL_ROLES
        and getattr(user, "school_id", None) is None
    )


def is_tenant_account(user):
    """Any account attached to a school (school admin, teacher, parent…)."""
    return getattr(user, "school_id", None) is not None


def has_onboarding_access(user):
    """Control Tower users plus explicitly granted platform onboarding staff.

    Client Onboarding is a platform (provider-side) area: an account bound to a
    school is always refused, even if an onboarding team row was created for it
    by mistake.
    """
    if not getattr(user, "is_authenticated", False):
        return False
    if is_tenant_account(user) and not getattr(user, "is_superuser", False):
        return False
    if is_control_tower(user):
        return True
    member = getattr(user, "onboarding_team", None)
    return bool(member is not None and member.is_active)


def rights(user):
    """Capability set for this user inside Client Onboarding.

    CEO / Super Admin have every capability. Other Control Tower users only get
    the capabilities granted by an ``OnboardingTeamMember`` row — legal
    authority is never implied by being a Control Tower user.
    """
    all_rights = {
        "view", "prepare", "send", "legal", "approve", "activate",
        "finance", "templates", "audit", "settings",
    }
    if not getattr(user, "is_authenticated", False):
        return set()
    if not has_onboarding_access(user):
        return set()
    if is_control_tower(user):
        return all_rights
    member = getattr(user, "onboarding_team", None)
    if member is None or not member.is_active:
        return set()
    base = {"view", "audit"}
    if member.role == "legal":
        return base | {"prepare", "send", "legal", "approve", "templates"}
    if member.role == "finance":
        return base | {"finance"}
    if member.role == "officer":
        return base | {"prepare", "send", "settings"}
    return base


def can(user, capability):
    return capability in rights(user)


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
def audit(case, action, *, actor=None, document=None, previous="", new="", **metadata):
    """Append one onboarding audit row plus a platform audit row."""
    label = ""
    if actor is not None:
        label = (actor.get_full_name() or actor.username) if hasattr(actor, "username") else str(actor)
    event = OnboardingAuditEvent.objects.create(
        case=case, document=document, actor=actor if getattr(actor, "pk", None) else None,
        actor_label=label, action=action, previous_status=str(previous or ""),
        new_status=str(new or ""), metadata=metadata or {},
    )
    try:
        log_event(
            actor if getattr(actor, "pk", None) else None,
            getattr(case, "school", None), action,
            action_type="onboarding", module="onboarding",
            model_name=(document or case).__class__.__name__,
            object_id=getattr(document or case, "pk", ""),
            details=f"{(case.reference if case else '')} {action}"[:255],
        )
    except Exception:  # auditing must never break the workflow
        logger.exception("platform audit failed for onboarding event")
    return event


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------
OPEN_STATES = [
    OnboardingStatus.DRAFT, OnboardingStatus.INTERNAL_REVIEW,
    OnboardingStatus.READY_TO_SEND, OnboardingStatus.SENT_TO_CLIENT,
    OnboardingStatus.CLIENT_VIEWED, OnboardingStatus.AWAITING_CLIENT_SIGNATURE,
    OnboardingStatus.PARTIALLY_SIGNED, OnboardingStatus.CLIENT_SIGNED,
    OnboardingStatus.AWAITING_PROVIDER_APPROVAL,
    OnboardingStatus.PROVIDER_COUNTERSIGNED, OnboardingStatus.FULLY_EXECUTED,
    OnboardingStatus.IMPLEMENTATION_IN_PROGRESS,
    OnboardingStatus.AWAITING_GO_LIVE_ACCEPTANCE, OnboardingStatus.APPROVED,
    OnboardingStatus.ONBOARDED, OnboardingStatus.ACTIVE,
]
TERMINAL_STATES = [
    OnboardingStatus.REJECTED, OnboardingStatus.NEEDS_CORRECTION,
    OnboardingStatus.EXPIRED, OnboardingStatus.WITHDRAWN,
    OnboardingStatus.CANCELLED, OnboardingStatus.TERMINATED,
]

# Forward path plus the correction/withdrawal routes the business needs.
TRANSITIONS = {
    "DRAFT": {"INTERNAL_REVIEW", "WITHDRAWN"},
    "INTERNAL_REVIEW": {"READY_TO_SEND", "NEEDS_CORRECTION", "DRAFT"},
    "NEEDS_CORRECTION": {"DRAFT", "INTERNAL_REVIEW", "WITHDRAWN"},
    "READY_TO_SEND": {"SENT_TO_CLIENT", "INTERNAL_REVIEW", "WITHDRAWN"},
    "SENT_TO_CLIENT": {"CLIENT_VIEWED", "AWAITING_CLIENT_SIGNATURE", "WITHDRAWN", "EXPIRED"},
    "CLIENT_VIEWED": {"AWAITING_CLIENT_SIGNATURE", "WITHDRAWN", "EXPIRED"},
    "AWAITING_CLIENT_SIGNATURE": {"PARTIALLY_SIGNED", "CLIENT_SIGNED", "WITHDRAWN", "EXPIRED"},
    "PARTIALLY_SIGNED": {"CLIENT_SIGNED", "AWAITING_CLIENT_SIGNATURE", "EXPIRED"},
    "CLIENT_SIGNED": {"AWAITING_PROVIDER_APPROVAL", "NEEDS_CORRECTION"},
    "AWAITING_PROVIDER_APPROVAL": {"PROVIDER_COUNTERSIGNED", "NEEDS_CORRECTION", "REJECTED"},
    "PROVIDER_COUNTERSIGNED": {"FULLY_EXECUTED"},
    "FULLY_EXECUTED": {"IMPLEMENTATION_IN_PROGRESS", "TERMINATED"},
    "IMPLEMENTATION_IN_PROGRESS": {"AWAITING_GO_LIVE_ACCEPTANCE", "TERMINATED"},
    "AWAITING_GO_LIVE_ACCEPTANCE": {"APPROVED", "IMPLEMENTATION_IN_PROGRESS", "TERMINATED"},
    "APPROVED": {"ONBOARDED", "ACTIVE", "TERMINATED"},
    "ONBOARDED": {"ACTIVE", "TERMINATED"},
    "ACTIVE": {"TERMINATED"},
    "REJECTED": {"DRAFT", "WITHDRAWN"},
    "EXPIRED": {"DRAFT", "WITHDRAWN"},
    "TERMINATED": set(),
    "WITHDRAWN": {"DRAFT"},
    "CANCELLED": set(),
}


class WorkflowError(Exception):
    pass


def transition(case, new_status, *, actor=None, note=""):
    """Validate and apply a status change, recording who did it."""
    new_status = str(new_status)
    if new_status not in dict(OnboardingStatus.choices):
        raise WorkflowError(f"Unknown status {new_status}")
    previous = case.status
    if previous == new_status:
        return case
    allowed = TRANSITIONS.get(previous, set())
    if new_status not in allowed:
        raise WorkflowError(
            f"Cannot move from {previous} to {new_status}. Allowed: "
            + (", ".join(sorted(allowed)) or "none")
        )

    # Execution can never happen before every required document is approved.
    if new_status in ("FULLY_EXECUTED", "IMPLEMENTATION_IN_PROGRESS"):
        pending = case.documents.exclude(status__in=("approved", "superseded")).count()
        if pending:
            raise WorkflowError(
                f"{pending} document(s) are not approved yet — the agreement cannot be "
                "marked executed before all required documents are signed and approved."
            )
        case.executed_at = case.executed_at or timezone.now()

    if new_status == "ACTIVE":
        if not case.school_id:
            raise WorkflowError("Attach this case to an existing school before activation.")

    case.status = new_status
    update_fields = ["status", "updated_at"]
    if new_status == "SENT_TO_CLIENT" and not case.sent_at:
        case.sent_at = timezone.now()
        update_fields.append("sent_at")
    if case.executed_at:
        update_fields.append("executed_at")
    case.save(update_fields=list(dict.fromkeys(update_fields)))
    audit(case, f"Status changed to {new_status}", actor=actor,
          previous=previous, new=new_status, note=note)
    return case


# ---------------------------------------------------------------------------
# Document generation
# ---------------------------------------------------------------------------
class GenerationError(Exception):
    def __init__(self, message, missing=None):
        super().__init__(message)
        self.missing = missing or []


def preferred_jurisdiction(case):
    country = (case.country or "").strip().lower()
    if country in ("kenya", "ke"):
        return ["kenya", "international"]
    if country in ("united kingdom", "uk", "great britain", "england"):
        return ["uk", "international"]
    if country in ("united states", "usa", "us"):
        return ["us", "international"]
    if country in ("ireland", "germany", "france", "spain", "italy", "netherlands",
                   "belgium", "portugal", "sweden", "denmark", "finland", "poland",
                   "austria", "greece", "czechia", "romania") or "europe" in country:
        return ["eu", "international"]
    return ["international", "kenya"]


def template_for(case, doc_type):
    """Latest published template for the case's jurisdiction, then fallbacks."""
    for jurisdiction in preferred_jurisdiction(case):
        tpl = (
            DocumentTemplate.objects.filter(
                doc_type=doc_type, jurisdiction=jurisdiction, status="published",
            ).order_by("-version").first()
        )
        if tpl:
            return tpl
    return None


def _table(headers, rows):
    head = "".join(f"<th>{escape(str(h))}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(c)) if c not in (None, '') else '&nbsp;'}</td>" for c in row) + "</tr>"
        for row in rows
    ) or f'<tr><td colspan="{len(headers)}">No records recorded yet.</td></tr>'
    return f'<table class="grid"><tr>{head}</tr>{body}</table>'


def _activity_table(case):
    rows = [
        (a.category, a.purpose, a.data_subjects, a.data_categories, a.operations,
         a.authorised_roles, a.retention_period, a.storage_location or case.data_hosting_location,
         "Yes" if a.is_children_data else "No")
        for a in case.processing_activities.all()
    ]
    return _table(
        ["Category", "Purpose", "Data subjects", "Data categories", "Operations",
         "Authorised roles", "Retention", "Storage", "Children"], rows,
    )


def _subprocessor_table():
    rows = [
        (s.name, s.service_provided, s.country, s.storage_location, s.data_categories,
         s.processing_purpose, s.transfer_details, s.safeguards,
         s.last_reviewed.strftime("%d %b %Y") if s.last_reviewed else "", s.get_status_display())
        for s in Subprocessor.objects.all()
    ]
    return _table(
        ["Provider", "Service", "Country", "Data storage", "Data categories", "Purpose",
         "Transfer details", "Safeguards", "Last reviewed", "Status"], rows,
    )


def _signature_table(document):
    rows = [
        (s.get_signer_type_display(), s.name, s.designation, s.get_method_display(),
         "Yes" if s.authority_confirmed else "No",
         timezone.localtime(s.signed_at).strftime("%d %b %Y %H:%M"), s.email)
        for s in document.signatures.all()
    ]
    return _table(
        ["Party", "Signatory", "Designation", "Method", "Authority confirmed", "Signed at", "Email"],
        rows,
    )


def document_extra_context(document, case):
    latest_sig = document.signatures.order_by("-signed_at").first()
    provider_sig = document.signatures.filter(signer_type="provider").order_by("-signed_at").first()
    return {
        "dpa_schedule_table": _activity_table(case),
        "subprocessor_table": _subprocessor_table(),
        "document_title": document.title,
        "document_reference": document.reference,
        "document_version": f"v{document.version}",
        "document_hash": document.content_hash or "Computed at execution",
        "authority_confirmed": "Yes" if latest_sig and latest_sig.authority_confirmed else "Pending",
        "signature_method": latest_sig.get_method_display() if latest_sig else "Pending",
        "signed_at": timezone.localtime(latest_sig.signed_at).strftime("%d %b %Y %H:%M") if latest_sig else "Pending",
        "signature_timezone": (latest_sig.timezone_name if latest_sig else "") or "Recorded at signing",
        "signature_evidence": (latest_sig.evidence if latest_sig else "") or "Recorded at signing",
        "document_status": document.get_status_display(),
        "provider_countersignature": (
            f"{provider_sig.name} — {timezone.localtime(provider_sig.signed_at).strftime('%d %b %Y %H:%M')}"
            if provider_sig else "Pending"
        ),
        "final_execution_date": (
            timezone.localtime(case.executed_at).strftime("%d %b %Y") if case.executed_at else "Pending"
        ),
        "signature_audit_table": _signature_table(document),
    }


def generate_documents(case, doc_types, actor=None, *, override_body=None):
    """Create a new immutable version of each requested document.

    Raises ``GenerationError`` listing any unresolved placeholder — a final
    contract is never emitted with a blank field.
    """
    created = []
    if not doc_types:
        raise GenerationError("Select at least one document to generate.")
    # The signature/execution record is generated from real signing events only.
    requested = [d for d in doc_types if d in dict(DOC_TYPES)]
    if not requested:
        raise GenerationError("No valid document types selected.")

    for doc_type in requested:
        template = template_for(case, doc_type)
        if template is None:
            raise GenerationError(
                f"No published template exists for “{dict(DOC_TYPES)[doc_type]}”. "
                "Publish a legal template first (Document Templates tab)."
            )
        body_source = template.body
        if override_body and doc_type in override_body:
            body_source = override_body[doc_type]

        context = build_context(case)
        # table placeholders are supplied with empty values here only so the
        # placeholder check can pass; the real tables are added on render.
        context.update({
            "dpa_schedule_table": "table", "subprocessor_table": "table",
            "document_title": "table", "document_reference": "table",
            "document_version": "table", "document_hash": "table",
            "authority_confirmed": "table", "signature_method": "table",
            "signed_at": "table", "signature_timezone": "table",
            "signature_evidence": "table", "document_status": "table",
            "provider_countersignature": "table", "final_execution_date": "table",
            "signature_audit_table": "table",
        })
        missing = missing_placeholders(body_source, context)
        if missing:
            raise GenerationError(
                "This document cannot be generated yet — complete these fields first: "
                + ", ".join(missing),
                missing=missing,
            )

        next_version = (
            OnboardingDocument.objects.filter(case=case, doc_type=doc_type)
            .order_by("-version").values_list("version", flat=True).first() or 0
        ) + 1
        # Supersede the previous draft/unsent version of the same type.
        OnboardingDocument.objects.filter(
            case=case, doc_type=doc_type, status__in=("draft", "rejected"),
        ).update(status="superseded")

        doc = OnboardingDocument.objects.create(
            case=case, template=template, doc_type=doc_type,
            title=template.title, version=next_version,
            jurisdiction=template.jurisdiction, body=body_source,
            status="draft", generated_by=actor,
        )
        doc.compute_hash()
        doc.save(update_fields=["content_hash"])
        audit(case, f"Document generated: {doc.title} v{doc.version}",
              actor=actor, document=doc, new="draft")
        created.append(doc)
    return created


def render_document_html(document, case):
    context = build_context(case)
    context.update(document_extra_context(document, case))
    return render_body(document.body, context)


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------
def ensure_seeded(actor=None):
    seed_templates(actor)
    _seed_email_templates()


EMAIL_TEMPLATES = [
    ("invitation", "Client onboarding invitation",
     "EduData Hub – Your onboarding has started ({{reference}})",
     "Dear {{school_name}},\n\nWe are pleased to begin your onboarding with EduData Hub.\n\n"
     "Reference: {{reference}}\nPortal: {{portal_url}}\n\nKind regards,\nEduData Hub"),
    ("ready_for_review", "Agreement ready for review",
     "EduData Hub – Agreement ready for review ({{reference}})",
     "Dear {{school_name}},\n\nYour onboarding documents are ready for review.\n\n{{documents}}\n\n"
     "Reference: {{reference}}\n\nKind regards,\nEduData Hub"),
    ("sent_for_signature", "Agreement sent for signature",
     "EduData Hub – Client Onboarding and Subscription Agreement",
     "Dear {{school_name}},\n\nPlease find your onboarding and subscription agreement attached.\n\n"
     "Documents requiring signature:\n{{documents}}\n\nHow to sign: print, sign and return the "
     "signed PDF, or submit through the secure portal: {{portal_url}}\n\n"
     "Submission deadline: {{deadline}}\nContact: {{support_email}}\n\nKind regards,\nEduData Hub"),
    ("signature_reminder", "Signature reminder",
     "Reminder – signature required ({{reference}})",
     "Dear {{school_name}},\n\nOur records show that some documents are still awaiting your "
     "signature. Portal: {{portal_url}}\n\nKind regards,\nEduData Hub"),
    ("signed_received", "Signed document received",
     "EduData Hub – Signed documents received ({{reference}})",
     "Dear {{school_name}},\n\nThank you — we have received your signed documents and they are now "
     "under review. We will confirm once countersigned.\n\nKind regards,\nEduData Hub"),
    ("correction_required", "Document correction required",
     "Action needed – correction required ({{reference}})",
     "Dear {{school_name}},\n\nA document needs correction before we can proceed.\n\n"
     "Details: {{reason}}\n\nKind regards,\nEduData Hub"),
    ("agreement_approved", "Agreement approved",
     "EduData Hub – Agreement approved ({{reference}})",
     "Dear {{school_name}},\n\nYour documents have been approved. Implementation can now begin.\n\n"
     "Kind regards,\nEduData Hub"),
    ("countersigned", "Provider countersignature completed",
     "EduData Hub – Agreement fully executed ({{reference}})",
     "Dear {{school_name}},\n\nYour agreement is now fully executed. The final executed pack is "
     "available in your onboarding portal: {{portal_url}}\n\nKind regards,\nEduData Hub"),
    ("implementation_started", "Implementation started",
     "EduData Hub – Implementation started ({{reference}})",
     "Dear {{school_name}},\n\nImplementation has started. Milestones are visible in your portal.\n\n"
     "Kind regards,\nEduData Hub"),
    ("training_scheduled", "Training scheduled",
     "EduData Hub – Training scheduled ({{reference}})",
     "Dear {{school_name}},\n\nYour training session has been scheduled. Details will follow.\n\n"
     "Kind regards,\nEduData Hub"),
    ("go_live_approval", "Go-live approval required",
     "EduData Hub – Go-live acceptance required ({{reference}})",
     "Dear {{school_name}},\n\nPlease review and sign the Go-Live Acceptance Form: {{portal_url}}\n\n"
     "Kind regards,\nEduData Hub"),
    ("client_activated", "Client activated",
     "Welcome to EduData Hub – your account is active",
     "Dear {{school_name}},\n\nYour EduData Hub subscription is now active. Welcome aboard!\n\n"
     "Kind regards,\nEduData Hub"),
    ("renewal_reminder", "Renewal reminder",
     "EduData Hub – Renewal due ({{reference}})",
     "Dear {{school_name}},\n\nYour subscription expires on {{end_date}}. Please confirm renewal "
     "using the Renewal & Cancellation Form.\n\nKind regards,\nEduData Hub"),
    ("cancellation_confirmation", "Cancellation confirmation",
     "EduData Hub – Cancellation request received ({{reference}})",
     "Dear {{school_name}},\n\nWe have received your cancellation request. No data has been deleted; "
     "we will contact you about export arrangements.\n\nKind regards,\nEduData Hub"),
    ("data_export_completed", "Data export completed",
     "EduData Hub – Data export completed ({{reference}})",
     "Dear {{school_name}},\n\nYour data export has been completed and delivered.\n\n"
     "Kind regards,\nEduData Hub"),
    ("data_deletion_completed", "Data deletion completed",
     "EduData Hub – Data deletion certified ({{reference}})",
     "Dear {{school_name}},\n\nDeletion of live-system data has been completed and certified. "
     "Backup retention is documented in your certificate.\n\nKind regards,\nEduData Hub"),
]


def _seed_email_templates():
    for key, label, subject, body in EMAIL_TEMPLATES:
        OnboardingEmailTemplate.objects.get_or_create(
            key=key, defaults={"label": label, "subject": subject, "body": body},
        )


def ensure_implementation(case):
    project, created = ImplementationProject.objects.get_or_create(case=case)
    if created:
        defaults = [
            ("profile", "School profile verification", False),
            ("modules", "Module configuration", False),
            ("admins", "Administrator accounts setup", False),
            ("migration", "Data migration", True),
            ("users", "User provisioning", True),
            ("training", "Staff training", True),
            ("testing", "Functional testing", True),
            ("go_live", "Go-live acceptance", True),
            ("activation", "Subscription activation", False),
        ]
        ImplementationTask.objects.bulk_create([
            ImplementationTask(project=project, key=key, label=label, is_client_task=client)
            for key, label, client in defaults
        ])
    return project


def ensure_dpa_schedule(case):
    if case.processing_activities.exists():
        return
    settings_obj = OnboardingSettings.load()
    storage = case.data_hosting_location or settings_obj.data_hosting_location
    DataProcessingActivity.objects.bulk_create([
        DataProcessingActivity(
            case=case, category=category, purpose=purpose, data_subjects=subjects,
            data_categories=categories, operations=operations, authorised_roles=roles,
            retention_period=retention, storage_location=storage,
            instructions="Process only on the School's documented instructions.",
            safeguards="Role-based access, tenant isolation, audit logging",
            is_children_data=children,
        )
        for category, purpose, subjects, categories, operations, roles, retention, children
        in DEFAULT_PROCESSING_ACTIVITIES
    ])


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
def email_template(key):
    return OnboardingEmailTemplate.objects.filter(key=key, is_active=True).first()


def _fill(text, case, extra=None):
    values = build_context(case)
    values.setdefault("portal_url", "")
    values.update({k: str(v) for k, v in (extra or {}).items()})
    def _sub(match):
        return str(values.get(match.group(1), ""))
    return PLACEHOLDER_RE.sub(_sub, text or "")


def send_case_email(case, template_key, *, sender, extra=None, attachments=None,
                    subject_override="", body_override=""):
    """Send through the existing email service and return the EmailLog (or None)."""
    from modules.email import services as email_services

    tpl = email_template(template_key)
    subject = subject_override or _fill(tpl.subject if tpl else "EduData Hub – Client onboarding", case, extra)
    body = body_override or _fill(tpl.body if tpl else "", case, extra)
    log, created = email_services.enqueue_email(
        school=case.school,
        sender=sender,
        to_email=case.contact_email or case.representative_email,
        to_name=case.representative_name or case.legal_name,
        subject=subject,
        body=body,
        source="onboarding",
        idempotency_key=f"onboarding-{case.pk}-{template_key}-{timezone.now().timestamp():.0f}",
        related_object_id=case.reference,
        attachments=attachments or None,
        skip_flag_check=True,
    )
    if log is None:
        return None
    email_services.send_inline(log)
    log.refresh_from_db()
    audit(case, f"Email “{subject}” — {log.get_status_display()}", actor=sender,
          template=template_key, email_log=log.pk, status=log.status)
    return log


def send_documents(case, documents, *, sender, subject, body):
    """Email generated documents as PDF attachments (existing email service)."""
    from django.core.files.base import ContentFile

    from modules.email import services as email_services

    created = []
    for doc in documents:
        pdf = document_pdf_bytes(doc, case)
        content = ContentFile(pdf)
        content.name = f"{doc.reference}.pdf"
        log, _ok = email_services.enqueue_email(
            school=case.school,
            sender=sender,
            to_email=case.contact_email or case.representative_email,
            to_name=case.representative_name or case.legal_name,
            subject=subject,
            body=body,
            is_html=False,
            source="onboarding",
            idempotency_key=f"onboarding-{case.pk}-{doc.pk}-{doc.version}",
            related_object_id=doc.reference,
            attachments=[content],
            skip_flag_check=True,
        )
        if log is None:
            continue
        email_services.send_inline(log)
        log.refresh_from_db()
        doc.email_log_id = str(log.pk)
        if log.status == "sent":
            doc.status = "sent"
            doc.sent_at = doc.sent_at or timezone.now()
        doc.save(update_fields=["email_log_id", "status", "sent_at"])
        audit(case, f"Document sent by email: {doc.title} v{doc.version}", actor=sender,
              document=doc, new=doc.status)
        created.append(log)
    return created


# ---------------------------------------------------------------------------
# Signatures and approval
# ---------------------------------------------------------------------------
def record_signature(document, *, signer_type, name, designation="", email="",
                     method="wet", authority_confirmed=True, accepted=True,
                     evidence=None, timezone_name="", actor=None):
    sig = DocumentSignature.objects.create(
        document=document, signer_type=signer_type, name=name,
        designation=designation, email=email, method=method,
        authority_confirmed=authority_confirmed, accepted=accepted,
        document_hash=document.content_hash,
        timezone_name=timezone_name or str(timezone.get_current_timezone()),
        evidence=evidence or {},
    )
    return sig


def refresh_case_signing_status(case, actor=None):
    """Derive the case status from the documents actually signed."""
    docs = list(case.documents.exclude(status="superseded"))
    if not docs:
        return case
    if any(d.status == "rejected" for d in docs):
        return case
    approved = [d for d in docs if d.status == "approved"]
    uploaded = [d for d in docs if d.status == "signed_uploaded"]
    if len(approved) == len(docs) and case.status in (
        "CLIENT_SIGNED", "PARTIALLY_SIGNED", "AWAITING_CLIENT_SIGNATURE",
        "SENT_TO_CLIENT", "CLIENT_VIEWED", "AWAITING_PROVIDER_APPROVAL",
    ):
        try:
            if case.status in ("SENT_TO_CLIENT", "CLIENT_VIEWED", "AWAITING_CLIENT_SIGNATURE"):
                transition(case, "PARTIALLY_SIGNED", actor=actor, note="Signed documents received")
            if case.status == "PARTIALLY_SIGNED":
                transition(case, "CLIENT_SIGNED", actor=actor, note="All documents received")
        except WorkflowError:
            pass
    return case


# ---------------------------------------------------------------------------
# Activation (existing subscription system, no parallel records)
# ---------------------------------------------------------------------------
def activate_subscription(case, actor=None):
    """Activate the EXISTING SchoolSubscription after Control Tower approval.

    Never creates a school, never creates a second subscription: if the school
    has no subscription row yet it is created exactly as the school-registration
    signal would, on the same school record.
    """
    if case.status not in ("APPROVED", "ONBOARDED"):
        raise WorkflowError(
            "Onboarding must be approved before the subscription can be activated."
        )
    if case.school is None:
        raise WorkflowError("Attach the onboarding case to an existing school first.")
    sub, _created = SchoolSubscription.objects.get_or_create(school=case.school)
    if case.plan_id:
        sub.plan = case.plan
        sub.plan_type = case.plan.plan_type if case.plan else sub.plan_type
    if case.start_date:
        sub.start_date = case.start_date
    if case.end_date:
        sub.end_date = case.end_date
    sub.is_active = True
    sub.save()
    case.activated_at = timezone.now()
    case.save(update_fields=["activated_at", "updated_at"])
    if case.status != "ACTIVE":
        try:
            transition(case, "ACTIVE", actor=actor, note="Subscription activated")
        except WorkflowError:
            pass
    audit(case, "Subscription activated", actor=actor,
          school_id=getattr(case.school, "pk", None), plan=getattr(case.plan, "name", ""))
    try:
        from results.models import SchoolControl
        control, _ = SchoolControl.objects.get_or_create(school=case.school)
        control.is_active = True
        control.is_suspended = False
        control.save(update_fields=["is_active", "is_suspended"])
    except Exception:
        logger.exception("could not update SchoolControl on activation")
    return sub


def approve_document(document, *, actor, approve=True, reason=""):
    case = document.case
    previous = document.status
    if approve:
        document.status = "approved"
        document.approved_at = timezone.now()
        document.approved_by = actor
        document.rejection_reason = ""
    else:
        document.status = "rejected"
        document.rejection_reason = reason
    document.save(update_fields=["status", "approved_at", "approved_by", "rejection_reason"])
    audit(case, ("Document approved" if approve else "Document rejected") + f": {document.title}",
          actor=actor, document=document, previous=previous, new=document.status,
          reason=reason)
    refresh_case_signing_status(case, actor=actor)
    return document


def record_approval(case, stage, decision, actor, comments=""):
    OnboardingApproval.objects.create(
        case=case, stage=stage, decision=decision, approver=actor, comments=comments,
    )
    audit(case, f"Approval {decision}: {stage}", actor=actor, stage=stage,
          decision=decision, comments=comments)


def pdf_for_documents(case, documents):
    """Return a single PDF (pack) as bytes."""
    from .documents import pack_pdf_bytes
    return pack_pdf_bytes(case, documents)


def document_download_name(document):
    safe = "".join(c if c.isalnum() or c in "-_ " else "" for c in document.title)
    return f"{document.reference}-{safe.strip().replace(' ', '_')}.pdf"


def random_password(length=12):
    import secrets
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))
