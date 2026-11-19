"""Client Onboarding — document generation, downloads, email and templates."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST


from . import services
from .documents import (
    PLACEHOLDER_NAMES,
    build_context,
    document_pdf_bytes,
    missing_placeholders,
    pack_pdf_bytes,
    render_body,
)
from .forms import DocumentTemplateForm
from .models import (
    DOC_TYPES,
    ClientOnboarding,
    DocumentTemplate,
    OnboardingDocument,
)
from .views import _base_context, forbidden, onboarding_required, require_capability


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------
@onboarding_required
@require_capability("prepare")
@require_POST
def generate_documents(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    selected = request.POST.getlist("doc_types")
    try:
        docs = services.generate_documents(case, selected, actor=request.user)
        messages.success(request, f"{len(docs)} document(s) generated as drafts.")
    except services.GenerationError as exc:
        messages.error(request, str(exc))
    return redirect("onboarding:application_detail", pk=case.pk)


@onboarding_required
@require_capability("prepare")
@require_POST
def regenerate_document(request, pk, doc_pk):
    document = get_object_or_404(OnboardingDocument, pk=doc_pk, case_id=pk)
    try:
        services.generate_documents(document.case, [document.doc_type], actor=request.user)
        messages.success(request, "A new version was generated. The previous version is unchanged.")
    except services.GenerationError as exc:
        messages.error(request, str(exc))
    return redirect("onboarding:document_view", pk=document.case.pk, doc_pk=document.pk)


@onboarding_required
@require_capability("prepare")
@require_POST
def save_document_body(request, pk, doc_pk):
    """Edit a client-specific draft document before it is sent."""
    document = get_object_or_404(OnboardingDocument, pk=doc_pk, case_id=pk)
    if document.status != "draft":
        messages.error(request, "This document has already been sent; generate a new version to change it.")
        return redirect("onboarding:document_view", pk=document.case.pk, doc_pk=document.pk)
    body = request.POST.get("body", "")
    missing = missing_placeholders(body, build_context(document.case))
    if missing:
        messages.error(request, "Unresolved placeholders: " + ", ".join(missing))
        return redirect("onboarding:document_view", pk=document.case.pk, doc_pk=document.pk)
    document.body = body
    document.compute_hash()
    document.save(update_fields=["body", "content_hash"])
    services.audit(document.case, f"Draft document edited: {document.title} v{document.version}",
                   actor=request.user, document=document)
    messages.success(request, "Draft document saved.")
    return redirect("onboarding:document_view", pk=document.case.pk, doc_pk=document.pk)


# ---------------------------------------------------------------------------
# Preview / download
# ---------------------------------------------------------------------------
@onboarding_required
@require_capability("view")
def document_view(request, pk, doc_pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    document = get_object_or_404(OnboardingDocument, pk=doc_pk, case=case)
    context = build_context(case)
    context.update(services.document_extra_context(document, case))
    html = render_body(document.body, context)
    ctx = _base_context(request, "agreements")
    ctx.update({
        "case": case, "document": document, "body_html": html,
        "missing": missing_placeholders(document.body, context),
        "signatures": document.signatures.order_by("signed_at"),
        "events": document.audit_events.select_related("actor")[:40],
        "previous_versions": case.documents.filter(doc_type=document.doc_type).exclude(pk=document.pk),
    })
    return render(request, "onboarding/document_view.html", ctx)


@onboarding_required
@require_capability("view")
def document_pdf(request, pk, doc_pk):
    document = get_object_or_404(OnboardingDocument, pk=doc_pk, case_id=pk)
    services.audit(document.case, f"Document downloaded (PDF): {document.title}", actor=request.user,
                   document=document)
    pdf = document_pdf_bytes(document, document.case)
    filename = services.document_download_name(document)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@onboarding_required
@require_capability("view")
def case_pack_pdf(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    executed = request.GET.get("executed") == "1"
    documents = case.documents.exclude(status="superseded")
    if executed:
        documents = documents.filter(status="approved")
    documents = documents.order_by("doc_type", "-version")
    if not documents.exists():
        messages.error(request, "There are no documents to package yet.")
        return redirect("onboarding:application_detail", pk=case.pk)
    services.audit(case, "Contract pack downloaded", actor=request.user,
                   executed=executed, count=documents.count())
    pdf = pack_pdf_bytes(case, list(documents))
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{case.reference}-{"executed" if executed else "pack"}.pdf"'
    )
    return response


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
@onboarding_required
@require_capability("send")
@require_POST
def document_send(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    doc_ids = request.POST.getlist("document_ids")
    documents = list(case.documents.filter(pk__in=doc_ids).exclude(status="superseded"))
    if not documents:
        messages.error(request, "Select at least one generated document to send.")
        return redirect("onboarding:application_detail", pk=case.pk)
    drafts = [d for d in documents if d.status not in ("draft", "rejected", "sent", "signed_uploaded", "approved")]
    if drafts:
        messages.error(request, "Only generated drafts or already-sent documents can be emailed.")
        return redirect("onboarding:application_detail", pk=case.pk)

    subject = request.POST.get("subject") or "EduData Hub – Client Onboarding and Subscription Agreement"
    body = request.POST.get("body") or ""
    if not body:
        body = services._fill(
            (services.email_template("sent_for_signature").body
             if services.email_template("sent_for_signature") else ""),
            case,
            {
                "documents": "\n".join(f"- {d.title} (v{d.version})" for d in documents),
                "portal_url": request.build_absolute_uri(f"/onboarding/client/{case.portal_token.token}/")
                if case.portal_token else "",
                "deadline": "As soon as possible",
            },
        )
    logs = services.send_documents(case, documents, sender=request.user, subject=subject, body=body)
    sent = [log for log in logs if log.status == "sent"]
    failed = [log for log in logs if log.status != "sent"]
    if sent:
        if case.status in ("DRAFT", "INTERNAL_REVIEW", "READY_TO_SEND"):
            try:
                services.transition(case, "SENT_TO_CLIENT", actor=request.user,
                                    note="Contract pack emailed to client")
            except services.WorkflowError:
                pass
        messages.success(request, f"{len(sent)} document(s) emailed to the client.")
    for log in failed:
        messages.error(request, f"Delivery failed for {log.to_email}: {(log.error or 'unknown error')[:180]}")
    if not logs:
        messages.error(request, "The email service could not queue this message — check the email settings.")
    return redirect("onboarding:application_detail", pk=case.pk)


# ---------------------------------------------------------------------------
# Review / signature
# ---------------------------------------------------------------------------
@onboarding_required
@require_capability("legal")
@require_POST
def document_decide(request, pk, doc_pk):
    document = get_object_or_404(OnboardingDocument, pk=doc_pk, case_id=pk)
    approve = request.POST.get("decision") != "reject"
    services.approve_document(document, actor=request.user, approve=approve,
                              reason=request.POST.get("reason", ""))
    if approve:
        messages.success(request, "Document approved.")
        services.send_case_email(document.case, "agreement_approved", sender=request.user)
    else:
        messages.warning(request, "Document rejected — the client will be asked to correct it.")
        services.send_case_email(document.case, "correction_required", sender=request.user,
                                 extra={"reason": request.POST.get("reason", "")})
    return redirect("onboarding:document_view", pk=pk, doc_pk=doc_pk)


@onboarding_required
@require_capability("legal")
def document_upload_signed(request, pk, doc_pk):
    """Control Tower records a signed copy received by email."""
    case = get_object_or_404(ClientOnboarding, pk=pk)
    document = get_object_or_404(OnboardingDocument, pk=doc_pk, case=case)
    if request.method == "POST":
        upload = request.FILES.get("signed_file")
        ok, error = _validate_pdf(upload)
        if not ok:
            messages.error(request, error)
            return redirect(f"/onboarding/applications/{case.pk}/?section=documents")
        document.signed_file = upload
        document.signed_filename = upload.name
        document.status = "signed_uploaded"
        document.signed_uploaded_at = timezone.now()
        document.save(update_fields=["signed_file", "signed_filename", "status", "signed_uploaded_at"])
        services.record_signature(
            document, signer_type="client",
            name=request.POST.get("signer_name") or case.representative_name,
            designation=request.POST.get("signer_title") or case.representative_title,
            email=request.POST.get("signer_email") or case.representative_email,
            method="wet", authority_confirmed=True, accepted=True,
            evidence={"received_by": request.user.username, "filename": upload.name},
            actor=request.user,
        )
        services.audit(case, f"Signed copy received: {document.title}", actor=request.user,
                       document=document, previous="sent", new="signed_uploaded")
        services.refresh_case_signing_status(case, actor=request.user)
        messages.success(request, "Signed copy stored. Review it, then approve it.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=documents")


def _validate_pdf(upload):
    if upload is None:
        return False, "Choose the signed PDF file."
    if not upload.name.lower().endswith(".pdf"):
        return False, "Only PDF files are accepted."
    if upload.size > 15 * 1024 * 1024:
        return False, "The signed PDF must be 15 MB or smaller."
    head = upload.read(5)
    upload.seek(0)
    if head[:4] != b"%PDF":
        return False, "That file is not a valid PDF."
    return True, ""


@onboarding_required
@require_capability("view")
def signed_file_download(request, pk, doc_pk):
    document = get_object_or_404(OnboardingDocument, pk=doc_pk, case_id=pk)
    if not document.signed_file:
        raise Http404("No signed copy on file.")
    services.audit(document.case, f"Signed copy downloaded: {document.title}", actor=request.user,
                   document=document)
    return FileResponse(document.signed_file.open("rb"), as_attachment=True,
                        filename=document.signed_filename or "signed.pdf")


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------
@onboarding_required
@require_capability("templates")
def template_new(request):
    if request.method == "POST":
        form = DocumentTemplateForm(request.POST)
        if form.is_valid():
            tpl = form.save(commit=False)
            tpl.version = (DocumentTemplate.objects.filter(
                doc_type=tpl.doc_type, jurisdiction=tpl.jurisdiction
            ).order_by("-version").values_list("version", flat=True).first() or 0) + 1
            tpl.status = "draft"
            tpl.created_by = request.user
            tpl.save()
            services.audit(None, f"Template created: {tpl.title} v{tpl.version}", actor=request.user)
            messages.success(request, "Template saved as a draft.")
            return redirect("onboarding:template_edit", pk=tpl.pk)
        messages.error(request, "Please correct the template form.")
    else:
        form = DocumentTemplateForm()
    ctx = _base_context(request, "templates")
    ctx.update({"form": form, "mode": "new", "placeholders": PLACEHOLDER_NAMES})
    return render(request, "onboarding/template_form.html", ctx)


@onboarding_required
@require_capability("templates")
def template_edit(request, pk):
    tpl = get_object_or_404(DocumentTemplate, pk=pk)
    if tpl.status == "published":
        # Editing a published template would silently change contracts that
        # were already sent; work on a new version instead.
        new = DocumentTemplate.objects.create(
            key=tpl.key, doc_type=tpl.doc_type, title=tpl.title,
            jurisdiction=tpl.jurisdiction, customer_type=tpl.customer_type,
            version=tpl.version + 1, body=tpl.body, status="draft",
            created_by=request.user,
            notes=f"New version of published v{tpl.version}.",
        )
        services.audit(None, f"New template version drafted: {new.title} v{new.version}", actor=request.user)
        messages.info(request, f"Published v{tpl.version} is unchanged — editing v{new.version} instead.")
        return redirect("onboarding:template_edit", pk=new.pk)

    if request.method == "POST":
        form = DocumentTemplateForm(request.POST, instance=tpl)
        if form.is_valid():
            form.save()
            services.audit(None, f"Template edited: {tpl.title} v{tpl.version}", actor=request.user)
            messages.success(request, "Template saved.")
            return redirect("onboarding:template_edit", pk=tpl.pk)
        messages.error(request, "Please correct the template form.")
    else:
        form = DocumentTemplateForm(instance=tpl)
    ctx = _base_context(request, "templates")
    ctx.update({"form": form, "template": tpl, "mode": "edit",
                "placeholders": PLACEHOLDER_NAMES,
                "versions": DocumentTemplate.objects.filter(
                    doc_type=tpl.doc_type, jurisdiction=tpl.jurisdiction).order_by("-version")})
    return render(request, "onboarding/template_form.html", ctx)


@onboarding_required
@require_capability("legal")
@require_POST
def template_publish(request, pk):
    tpl = get_object_or_404(DocumentTemplate, pk=pk)
    missing = [k for k in ("legal_reviewer", "effective_date") if not getattr(tpl, k)]
    if missing:
        messages.error(request, "Record the legal reviewer and effective date before publishing.")
        return redirect("onboarding:template_edit", pk=tpl.pk)
    DocumentTemplate.objects.filter(
        doc_type=tpl.doc_type, jurisdiction=tpl.jurisdiction, status="published",
    ).exclude(pk=tpl.pk).update(status="archived")
    tpl.status = "published"
    tpl.approved_by = request.user
    tpl.approved_at = timezone.now()
    tpl.save(update_fields=["status", "approved_by", "approved_at"])
    services.audit(None, f"Template published: {tpl.title} v{tpl.version}", actor=request.user)
    messages.success(request, "Template published — new documents will use this version.")
    return redirect("onboarding:template_edit", pk=tpl.pk)


@onboarding_required
@require_capability("templates")
@require_POST
def template_duplicate(request, pk):
    tpl = get_object_or_404(DocumentTemplate, pk=pk)
    copy = DocumentTemplate.objects.create(
        key=tpl.key, doc_type=tpl.doc_type, title=f"{tpl.title} (copy)",
        jurisdiction=tpl.jurisdiction, customer_type=tpl.customer_type,
        version=(DocumentTemplate.objects.filter(
            doc_type=tpl.doc_type, jurisdiction=tpl.jurisdiction
        ).order_by("-version").values_list("version", flat=True).first() or 0) + 1,
        body=tpl.body, status="draft", created_by=request.user,
    )
    services.audit(None, f"Template duplicated: {copy.title} v{copy.version}", actor=request.user)
    messages.success(request, "Template duplicated as a draft.")
    return redirect("onboarding:template_edit", pk=copy.pk)


@onboarding_required
@require_capability("templates")
@require_POST
def template_archive(request, pk):
    tpl = get_object_or_404(DocumentTemplate, pk=pk)
    tpl.status = "archived"
    tpl.save(update_fields=["status"])
    services.audit(None, f"Template archived: {tpl.title} v{tpl.version}", actor=request.user)
    messages.success(request, "Template archived.")
    return redirect("/onboarding/?tab=templates")


@onboarding_required
@require_capability("templates")
def template_preview(request, pk):
    tpl = get_object_or_404(DocumentTemplate, pk=pk)
    case = ClientOnboarding.objects.select_related("plan").order_by("-created_at").first()
    ctx = _base_context(request, "templates")
    ctx.update({"template": tpl, "sample_case": case})
    ctx["body_html"] = render_body(tpl.body, build_context(case)) if case else tpl.body
    return render(request, "onboarding/template_preview.html", ctx)


@onboarding_required
@require_capability("legal")
@require_POST
def template_publish_all_seeded(request):
    """Approve the seeded catalogue in one explicit legal decision."""
    updated = 0
    for tpl in DocumentTemplate.objects.filter(status="draft"):
        tpl.status = "published"
        tpl.approved_by = request.user
        tpl.approved_at = timezone.now()
        tpl.effective_date = tpl.effective_date or timezone.localdate()
        tpl.legal_reviewer = tpl.legal_reviewer or request.user.get_full_name() or request.user.username
        tpl.save(update_fields=["status", "approved_by", "approved_at", "effective_date", "legal_reviewer"])
        updated += 1
    services.audit(None, f"{updated} seeded template(s) published", actor=request.user)
    messages.success(request, f"{updated} template(s) published. Review each one with your legal adviser.")
    return redirect("/onboarding/?tab=templates")
