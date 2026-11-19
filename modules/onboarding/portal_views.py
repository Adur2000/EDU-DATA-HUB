"""Client-facing onboarding portal and Control Tower settings surfaces."""
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST


from . import services
from .documents import build_context, document_pdf_bytes, pack_pdf_bytes, render_body
from .forms import OnboardingEmailTemplateForm, SubprocessorForm
from .models import (
    ClientOnboarding,
    OnboardingAccessToken,
    OnboardingDocument,
    OnboardingEmailTemplate,
    OnboardingSettings,
    OnboardingTeamMember,
    Subprocessor,
)
from .views import _base_context, forbidden, onboarding_required, require_capability


# ---------------------------------------------------------------------------
# Subprocessors
# ---------------------------------------------------------------------------
@onboarding_required
@require_capability("legal")
def subprocessor_new(request):
    if request.method == "POST":
        form = SubprocessorForm(request.POST)
        if form.is_valid():
            sub = form.save(commit=False)
            sub.created_by = request.user
            sub.save()
            services.audit(None, f"Subprocessor added: {sub.name}", actor=request.user)
            messages.success(request, "Subprocessor added. Add it to the register document before sending.")
            return redirect("/onboarding/?tab=subprocessors")
        messages.error(request, "Please correct the subprocessor form.")
    else:
        form = SubprocessorForm()
    ctx = _base_context(request, "subprocessors")
    ctx.update({"form": form, "mode": "new"})
    return render(request, "onboarding/subprocessor_form.html", ctx)


@onboarding_required
@require_capability("legal")
def subprocessor_edit(request, pk):
    sub = get_object_or_404(Subprocessor, pk=pk)
    if request.method == "POST":
        form = SubprocessorForm(request.POST, instance=sub)
        if form.is_valid():
            form.save()
            services.audit(None, f"Subprocessor updated: {sub.name}", actor=request.user)
            messages.success(request, "Subprocessor updated.")
            return redirect("/onboarding/?tab=subprocessors")
    else:
        form = SubprocessorForm(instance=sub)
    ctx = _base_context(request, "subprocessors")
    ctx.update({"form": form, "subprocessor": sub, "mode": "edit"})
    return render(request, "onboarding/subprocessor_form.html", ctx)


@onboarding_required
@require_capability("legal")
@require_POST
def subprocessor_status(request, pk):
    sub = get_object_or_404(Subprocessor, pk=pk)
    sub.status = request.POST.get("status", sub.status)
    if request.POST.get("reviewed") == "1":
        sub.last_reviewed = timezone.localdate()
    sub.save(update_fields=["status", "last_reviewed"])
    services.audit(None, f"Subprocessor {sub.name} → {sub.get_status_display()}", actor=request.user)
    messages.success(request, "Subprocessor updated.")
    return redirect("/onboarding/?tab=subprocessors")


# ---------------------------------------------------------------------------
# Email templates / team
# ---------------------------------------------------------------------------
@onboarding_required
def email_template_edit(request, key):
    if not services.can(request.user, "settings") and not services.can(request.user, "legal"):
        return forbidden()
    tpl = get_object_or_404(OnboardingEmailTemplate, key=key)
    if request.method == "POST":
        form = OnboardingEmailTemplateForm(request.POST, instance=tpl)
        if form.is_valid():
            form.save()
            services.audit(None, f"Email template updated: {tpl.label}", actor=request.user)
            messages.success(request, "Email template saved.")
            return redirect("/onboarding/?tab=settings")
        messages.error(request, "Please correct the email template.")
    else:
        form = OnboardingEmailTemplateForm(instance=tpl)
    ctx = _base_context(request, "settings")
    ctx.update({"form": form, "email_template": tpl})
    return render(request, "onboarding/email_template_form.html", ctx)


@onboarding_required
@require_capability("settings")
@require_POST
def team_member_save(request):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    user_id = request.POST.get("user_id")
    role = request.POST.get("role")
    if role not in dict(OnboardingTeamMember.ROLES):
        messages.error(request, "Choose a valid onboarding role.")
        return redirect("/onboarding/?tab=settings")
    user = get_object_or_404(User, pk=user_id)
    if services.is_control_tower(user) and not user.is_superuser:
        messages.error(request, "That account already has full Control Tower authority.")
        return redirect("/onboarding/?tab=settings")
    OnboardingTeamMember.objects.update_or_create(
        user=user, defaults={"role": role, "is_active": True},
    )
    services.audit(None, f"Onboarding team role set: {user} → {role}", actor=request.user)
    messages.success(request, "Onboarding authority updated.")
    return redirect("/onboarding/?tab=settings")


@onboarding_required
@require_capability("settings")
@require_POST
def team_member_remove(request, pk):
    member = get_object_or_404(OnboardingTeamMember, pk=pk)
    label = str(member.user)
    member.is_active = False
    member.save(update_fields=["is_active"])
    services.audit(None, f"Onboarding authority removed: {label}", actor=request.user)
    messages.success(request, "Onboarding authority removed.")
    return redirect("/onboarding/?tab=settings")


@onboarding_required
@require_capability("settings")
@require_POST
def settings_save(request):
    settings_obj = OnboardingSettings.load()
    from .forms import OnboardingSettingsForm

    form = OnboardingSettingsForm(request.POST, instance=settings_obj)
    if form.is_valid():
        form.save()
        services.audit(None, "Onboarding settings updated", actor=request.user)
        messages.success(request, "Settings saved.")
    else:
        messages.error(request, "Please correct the settings form.")
    return redirect("/onboarding/?tab=settings")


# ---------------------------------------------------------------------------
# Client portal (expiring token, no school account required)
# ---------------------------------------------------------------------------
def _case_from_token(token):
    record = OnboardingAccessToken.objects.select_related("case").filter(token=token).first()
    if record is None or not record.valid:
        raise Http404("This onboarding link has expired.")
    return record.case


def _portal_documents(case):
    """Only documents the client is allowed to see: never drafts or internal
    comments. Superseded versions are hidden so a client can never sign an
    outdated contract."""
    return (
        case.documents.exclude(status__in=["draft", "superseded"])
        .select_related("template").order_by("doc_type", "-version")
    )


def client_portal(request, token):
    case = _case_from_token(token)
    if case.status in ("DRAFT", "INTERNAL_REVIEW", "READY_TO_SEND"):
        return render(request, "onboarding/client_expired.html", {"case": case}, status=410)
    documents = list(_portal_documents(case))
    project = getattr(case, "implementation", None)
    ctx = {
        "case": case,
        "documents": documents,
        "awaiting": [d for d in documents if d.status in ("sent", "viewed", "rejected")],
        "signed": [d for d in documents if d.status in ("signed_uploaded", "approved")],
        "project": project,
        "tasks": project.tasks.all() if project else [],
        "token": token,
        "submitted": request.GET.get("submitted") == "1",
        "progress": case.progress(),
    }
    return render(request, "onboarding/client_portal.html", ctx)


def client_document_pdf(request, token, doc_id):
    case = _case_from_token(token)
    document = get_object_or_404(OnboardingDocument, pk=doc_id, case=case)
    if document.status in ("draft", "superseded"):
        raise Http404("That document is not available.")
    if document.status == "sent":
        document.status = "viewed"
        document.save(update_fields=["status"])
        if case.status == "SENT_TO_CLIENT":
            try:
                services.transition(case, "CLIENT_VIEWED", note="Client opened the pack")
            except services.WorkflowError:
                pass
    services.audit(case, f"Client downloaded {document.title}", document=document)
    pdf = document_pdf_bytes(document, case)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{services.document_download_name(document)}"'
    )
    return response


def client_pack_pdf(request, token):
    case = _case_from_token(token)
    documents = [d for d in _portal_documents(case) if d.status in ("sent", "viewed", "signed_uploaded", "approved")]
    if not documents:
        raise Http404("No documents are available yet.")
    pdf = pack_pdf_bytes(case, documents)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{case.reference}-pack.pdf"'
    return response


@require_POST
def client_upload(request, token, doc_id):
    from .documents_views import _validate_pdf

    case = _case_from_token(token)
    document = get_object_or_404(OnboardingDocument, pk=doc_id, case=case)
    if document.status == "approved":
        messages.error(request, "That document has already been approved and cannot be replaced.")
        return redirect("onboarding:client_portal", token=token)
    if document.status in ("draft", "superseded"):
        raise Http404("That document is not available.")
    upload = request.FILES.get("signed_file")
    ok, error = _validate_pdf(upload)
    if not ok:
        messages.error(request, error)
        return redirect("onboarding:client_portal", token=token)
    if request.POST.get("authorised") != "on":
        messages.error(request, "Confirm that you are authorised to sign for the school.")
        return redirect("onboarding:client_portal", token=token)
    document.signed_file = upload
    document.signed_filename = upload.name
    document.status = "signed_uploaded"
    document.signed_uploaded_at = timezone.now()
    document.save(update_fields=["signed_file", "signed_filename", "status", "signed_uploaded_at"])
    services.record_signature(
        document, signer_type="client",
        name=request.POST.get("signer_name", ""), designation=request.POST.get("signer_title", ""),
        email=request.POST.get("signer_email", ""), method="wet",
        authority_confirmed=True, accepted=True,
        evidence={"filename": upload.name, "uploaded_via": "client_portal"},
    )
    services.audit(case, f"Client uploaded signed copy: {document.title}", document=document,
                   new="signed_uploaded", signer=request.POST.get("signer_name", ""))
    services.refresh_case_signing_status(case)
    _notify_tower(case, document)
    services.send_case_email(case, "signed_received", sender=None)
    return redirect(f"/onboarding/client/{token}/?submitted=1")


@require_POST
def client_accept(request, token, doc_id):
    """Electronic acceptance — audited, but still reviewed by the provider."""
    case = _case_from_token(token)
    document = get_object_or_404(OnboardingDocument, pk=doc_id, case=case)
    if document.status in ("approved", "draft", "superseded"):
        raise Http404("That document cannot be accepted.")
    if request.POST.get("accept") != "on" or request.POST.get("authorised") != "on":
        messages.error(request, "Tick both confirmations to accept electronically.")
        return redirect("onboarding:client_portal", token=token)
    services.record_signature(
        document, signer_type="client",
        name=request.POST.get("signer_name", ""), designation=request.POST.get("signer_title", ""),
        email=request.POST.get("signer_email", ""), method="electronic",
        authority_confirmed=True, accepted=True,
        evidence={"uploaded_via": "client_portal", "intent": "explicit acceptance checkbox",
                  "user_agent": request.META.get("HTTP_USER_AGENT", "")[:180]},
    )
    document.status = "signed_uploaded"
    document.signed_uploaded_at = timezone.now()
    document.save(update_fields=["status", "signed_uploaded_at"])
    services.audit(case, f"Client electronically accepted: {document.title}", document=document,
                   new="signed_uploaded")
    services.refresh_case_signing_status(case)
    _notify_tower(case, document)
    return redirect(f"/onboarding/client/{token}/?submitted=1")


def _notify_tower(case, document):
    """Tell the responsible administrator a signed copy arrived."""
    to_email = getattr(case.assigned_to, "email", "") or ""
    if not to_email:
        return
    from modules.email import services as email_services

    log, _created = email_services.enqueue_email(
        school=case.school, sender=None, to_email=to_email,
        to_name=getattr(case.assigned_to, "get_full_name", lambda: "")() or "Onboarding team",
        subject=f"Signed document received — {case.reference}",
        body=(f"{case.legal_name} submitted a signed copy of {document.title} "
              f"(v{document.version}). Review it in Client Onboarding: "
              f"/onboarding/applications/{case.pk}/"),
        source="onboarding", idempotency_key=f"onb-notify-{document.pk}-{document.signed_uploaded_at}",
        skip_flag_check=True,
    )
    if log is not None:
        email_services.send_inline(log)
