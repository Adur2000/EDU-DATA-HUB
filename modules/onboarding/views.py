"""Client Onboarding — Control Tower dashboard, case workspace and workflow."""
from datetime import timedelta

from functools import wraps

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from results.models import School, SubscriptionPlan

from . import services
from .forms import ClientOnboardingForm
from .models import (
    DOC_TYPES,
    ClientOnboarding,
    ContractChangeRequest,
    ContractRenewal,
    DataProcessingActivity,
    DataReturnCertificate,
    DocumentTemplate,
    ImplementationProject,
    ImplementationTask,
    OnboardingApproval,
    OnboardingAuditEvent,
    OnboardingDocument,
    OnboardingEmailTemplate,
    OnboardingSettings,
    OnboardingStatus,
    OnboardingTeamMember,
    Subprocessor,
)

TABS = [
    ("overview", "Overview"),
    ("applications", "Client Applications"),
    ("agreements", "Agreements & Contracts"),
    ("templates", "Document Templates"),
    ("data_protection", "Data Protection"),
    ("subprocessors", "Subprocessors"),
    ("implementation", "Implementation"),
    ("signatures", "Digital Signatures"),
    ("approvals", "Approvals"),
    ("renewals", "Renewals & Cancellations"),
    ("audit", "Audit Trail"),
    ("settings", "Settings"),
]
TAB_KEYS = [key for key, _ in TABS]


def forbidden():
    return HttpResponseForbidden("You do not have permission to do that in Client Onboarding.")


def onboarding_required(view):
    """Control Tower users, plus staff explicitly granted an onboarding role.

    A school admin, teacher, parent or student never reaches these surfaces.
    """
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        if not services.has_onboarding_access(request.user):
            messages.error(request, "Client Onboarding is a Control Tower area.")
            return redirect("dashboard")
        return view(request, *args, **kwargs)
    return wrapper


def require_capability(capability):
    """Server-side capability check (never trust the UI)."""
    def decorator(view):
        def wrapper(request, *args, **kwargs):
            if not services.can(request.user, capability):
                return forbidden()
            return view(request, *args, **kwargs)
        wrapper.__name__ = view.__name__
        wrapper.__doc__ = view.__doc__
        return wrapper
    return decorator


def _base_context(request, tab):
    return {
        "tab": tab,
        "tabs": TABS,
        "ob_rights": services.rights(request.user),
        "ob_settings": OnboardingSettings.load(),
        "status_choices": OnboardingStatus.choices,
        "doc_types": DOC_TYPES,
    }


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@onboarding_required
def dashboard(request):
    if not services.can(request.user, "view"):
        return forbidden()
    tab = request.GET.get("tab") or "overview"
    if tab not in TAB_KEYS:
        tab = "overview"
    ctx = _base_context(request, tab)
    ctx.update(_filters(request))

    queryset = _filtered_cases(request)
    ctx["page"] = Paginator(queryset, 20).get_page(request.GET.get("page"))

    if tab == "overview":
        ctx.update(_overview_context(request, queryset))
    elif tab == "applications":
        ctx["cases"] = ctx["page"].object_list
    elif tab == "agreements":
        docs = OnboardingDocument.objects.select_related("case", "case__school", "template")
        if request.GET.get("status"):
            docs = docs.filter(status=request.GET["status"])
        if request.GET.get("type"):
            docs = docs.filter(doc_type=request.GET["type"])
        if request.GET.get("q"):
            q = request.GET["q"]
            docs = docs.filter(Q(title__icontains=q) | Q(reference__icontains=q) |
                               Q(case__legal_name__icontains=q))
        ctx["documents"] = docs.order_by("-generated_at")[:200]
    elif tab == "templates":
        ctx["templates"] = DocumentTemplate.objects.select_related("approved_by").order_by(
            "doc_type", "jurisdiction", "-version")
        ctx["template_count"] = DocumentTemplate.objects.count()
        ctx["published_count"] = DocumentTemplate.objects.filter(status="published").count()
    elif tab == "data_protection":
        ctx["activities"] = (
            DataProcessingActivity.objects.select_related("case")
            .order_by("case__legal_name", "category")[:300]
        )
        ctx["cases_with_schedule"] = (
            ClientOnboarding.objects.annotate(n=Count("processing_activities"))
            .filter(n__gt=0).select_related("school")[:100]
        )
    elif tab == "subprocessors":
        ctx["subprocessors"] = Subprocessor.objects.all()
        ctx["active_subprocessors"] = Subprocessor.objects.filter(status="active").count()
    elif tab == "implementation":
        ctx["projects"] = (
            ImplementationProject.objects.select_related("case")
            .prefetch_related("tasks").order_by("-updated_at")[:100]
        )
        ctx["open_tasks"] = ImplementationTask.objects.exclude(status="complete").count()
    elif tab == "signatures":
        from .models import DocumentSignature
        ctx["signatures"] = (
            DocumentSignature.objects.select_related("document", "document__case")
            .order_by("-signed_at")[:200]
        )
        ctx["executed_cases"] = (
            ClientOnboarding.objects.filter(executed_at__isnull=False)
            .select_related("school").order_by("-executed_at")[:50]
        )
    elif tab == "approvals":
        ctx["pending_approvals"] = (
            ClientOnboarding.objects.filter(
                status__in=["CLIENT_SIGNED", "AWAITING_PROVIDER_APPROVAL",
                            "AWAITING_GO_LIVE_ACCEPTANCE", "PROVIDER_COUNTERSIGNED"]
            ).select_related("school").order_by("-updated_at")
        )
        ctx["approval_history"] = OnboardingApproval.objects.select_related(
            "case", "approver").order_by("-created_at")[:60]
        ctx["signed_docs"] = (
            OnboardingDocument.objects.filter(status="signed_uploaded")
            .select_related("case").order_by("-signed_uploaded_at")[:60]
        )
    elif tab == "renewals":
        ctx["renewals"] = ContractRenewal.objects.select_related("case").order_by("-created_at")[:120]
        ctx["change_requests"] = ContractChangeRequest.objects.select_related("case").order_by("-created_at")[:120]
        ctx["data_returns"] = DataReturnCertificate.objects.select_related("case").order_by("-created_at")[:60]
        ctx["expiring"] = (
            ClientOnboarding.objects.filter(
                end_date__isnull=False,
                end_date__lte=timezone.localdate() + timedelta(days=90),
                status__in=["ACTIVE", "ONBOARDED", "APPROVED", "FULLY_EXECUTED"],
            ).select_related("school").order_by("end_date")[:60]
        )
    elif tab == "audit":
        events = OnboardingAuditEvent.objects.select_related("case", "actor", "document")
        if request.GET.get("action"):
            events = events.filter(action__icontains=request.GET["action"])
        ctx["events"] = events.order_by("-created_at")[:300]
    elif tab == "settings":
        ctx["settings_form"] = _settings_form(request)
        ctx["email_templates"] = OnboardingEmailTemplate.objects.all()
        ctx["team"] = OnboardingTeamMember.objects.select_related("user").order_by("role")
        ctx["plans"] = SubscriptionPlan.objects.order_by("name")
        ctx["schools"] = School.objects.order_by("name")
        ctx["doc_types"] = DOC_TYPES
        from django.contrib.auth import get_user_model
        ctx["user_choices"] = (
            get_user_model().objects.filter(is_active=True).order_by("username")[:400]
        )
    return render(request, "onboarding/dashboard.html", ctx)


def _settings_form(request):
    """Display-only; saving is POSTed to onboarding:settings_save so the
    capability check lives on the endpoint that writes."""
    from .forms import OnboardingSettingsForm
    return OnboardingSettingsForm(instance=OnboardingSettings.load())


def _filters(request):
    return {
        "q": request.GET.get("q", ""),
        "status": request.GET.get("status", ""),
        "country": request.GET.get("country", ""),
        "date_from": request.GET.get("date_from", ""),
        "date_to": request.GET.get("date_to", ""),
    }


def _filtered_cases(request):
    qs = ClientOnboarding.objects.select_related("school", "plan", "assigned_to")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(legal_name__icontains=q) | Q(reference__icontains=q)
            | Q(contact_email__icontains=q) | Q(registration_number__icontains=q)
            | Q(representative_name__icontains=q)
        )
    if request.GET.get("status"):
        qs = qs.filter(status=request.GET["status"])
    if request.GET.get("country"):
        qs = qs.filter(country__icontains=request.GET["country"])
    if request.GET.get("date_from"):
        qs = qs.filter(created_at__date__gte=request.GET["date_from"])
    if request.GET.get("date_to"):
        qs = qs.filter(created_at__date__lte=request.GET["date_to"])
    return qs.order_by("-created_at")


def _overview_context(request, queryset):
    from modules.email.models import EmailLog

    qs = queryset
    counts = {
        "total": qs.count(),
        "new": qs.filter(status="DRAFT").count(),
        "preparing": qs.filter(status__in=["DRAFT", "INTERNAL_REVIEW", "READY_TO_SEND"]).count(),
        "sent": qs.filter(status__in=["SENT_TO_CLIENT", "CLIENT_VIEWED"]).count(),
        "awaiting_signature": qs.filter(status__in=["AWAITING_CLIENT_SIGNATURE", "PARTIALLY_SIGNED"]).count(),
        "partially_signed": qs.filter(status="PARTIALLY_SIGNED").count(),
        "fully_signed": qs.filter(status__in=["FULLY_EXECUTED", "IMPLEMENTATION_IN_PROGRESS",
                                              "AWAITING_GO_LIVE_ACCEPTANCE", "APPROVED",
                                              "ONBOARDED", "ACTIVE"]).count(),
        "awaiting_approval": qs.filter(status__in=["CLIENT_SIGNED", "AWAITING_PROVIDER_APPROVAL",
                                                   "PROVIDER_COUNTERSIGNED"]).count(),
        "approved": qs.filter(status__in=["APPROVED", "ONBOARDED"]).count(),
        "implementing": qs.filter(status="IMPLEMENTATION_IN_PROGRESS").count(),
        "awaiting_go_live": qs.filter(status="AWAITING_GO_LIVE_ACCEPTANCE").count(),
        "active": qs.filter(status="ACTIVE").count(),
        "expiring": qs.filter(
            end_date__isnull=False,
            end_date__lte=timezone.localdate() + timedelta(days=60),
            status__in=["ACTIVE", "ONBOARDED", "APPROVED", "FULLY_EXECUTED"],
        ).count(),
        "pending_renewals": ContractRenewal.objects.filter(status="submitted").count(),
        "cancelled": qs.filter(status__in=["CANCELLED", "WITHDRAWN", "TERMINATED"]).count(),
    }
    all_docs = OnboardingDocument.objects.exclude(status="superseded")
    doc_total = all_docs.count()
    doc_approved = all_docs.filter(status="approved").count()
    completion = int(round(doc_approved / doc_total * 100)) if doc_total else 0

    return {
        "counts": counts,
        "completion_pct": completion,
        "recent_events": OnboardingAuditEvent.objects.select_related("case", "actor").order_by("-created_at")[:8],
        "recent_sent": OnboardingDocument.objects.filter(sent_at__isnull=False)
                        .select_related("case").order_by("-sent_at")[:6],
        "pending_client": qs.filter(status__in=["SENT_TO_CLIENT", "CLIENT_VIEWED",
                                                "AWAITING_CLIENT_SIGNATURE", "PARTIALLY_SIGNED"])[:6],
        "pending_approvals": qs.filter(status__in=["CLIENT_SIGNED", "AWAITING_PROVIDER_APPROVAL"])[:6],
        "upcoming_renewals": qs.filter(
            end_date__isnull=False, end_date__gte=timezone.localdate(),
            end_date__lte=timezone.localdate() + timedelta(days=90),
        ).order_by("end_date")[:6],
        "email_failures": EmailLog.objects.filter(source="onboarding", status="failed").order_by("-created_at")[:6],
        "completed": qs.filter(status__in=["ONBOARDED", "ACTIVE"]).order_by("-updated_at")[:6],
        "workflow": [
            ("Select plan", counts["new"] == 0),
            ("Complete forms", counts["preparing"] < counts["total"]),
            ("Review & approve", counts["awaiting_approval"] > 0 or counts["approved"] > 0),
            ("Sign & return", counts["awaiting_signature"] > 0 or counts["fully_signed"] > 0),
            ("Go-live", counts["active"] > 0),
        ],
        "doc_type_summary": DocumentTemplate.objects.filter(status="published")
                              .values("doc_type").annotate(n=Count("id")).order_by("doc_type"),
    }


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
@onboarding_required
@require_capability("prepare")
def application_new(request):
    if request.method == "POST":
        form = ClientOnboardingForm(request.POST)
        if form.is_valid():
            case = form.save(commit=False)
            case.created_by = request.user
            case.assigned_to = case.assigned_to or request.user
            case.save()
            services.ensure_seeded(request.user)
            services.ensure_dpa_schedule(case)
            services.ensure_implementation(case)
            case.ensure_token()
            services.audit(case, "Client application created", actor=request.user, new=case.status)
            messages.success(request, f"Onboarding application {case.reference} created.")
            return redirect("onboarding:application_detail", pk=case.pk)
        messages.error(request, "Please correct the highlighted fields.")
    else:
        initial = {
            "currency": OnboardingSettings.load().default_currency or "KES",
            "governing_law": OnboardingSettings.load().default_governing_law or "Kenya",
            "dispute_resolution_location": OnboardingSettings.load().default_dispute_location,
            "data_hosting_location": OnboardingSettings.load().data_hosting_location,
            "assigned_to": request.user.pk,
        }
        form = ClientOnboardingForm(initial=initial)
    ctx = _base_context(request, "applications")
    ctx.update({"form": form, "mode": "new"})
    return render(request, "onboarding/application_form.html", ctx)


@onboarding_required
@require_capability("view")
def application_detail(request, pk):
    case = get_object_or_404(
        ClientOnboarding.objects.select_related("school", "plan", "assigned_to", "created_by"), pk=pk)
    services.ensure_seeded(request.user)
    services.ensure_dpa_schedule(case)
    project = services.ensure_implementation(case)
    section = request.GET.get("section", "documents")
    ctx = _base_context(request, "applications")
    ctx.update({
        "case": case,
        "section": section,
        "documents": case.documents.select_related("template", "approved_by").order_by("doc_type", "-version"),
        "templates_available": DocumentTemplate.objects.filter(status="published"),
        "activities": case.processing_activities.all(),
        "project": project,
        "tasks": project.tasks.all(),
        "approvals": case.approvals.select_related("approver")[:20],
        "renewals": case.renewals.all(),
        "changes": case.change_requests.all(),
        "data_returns": case.data_returns.all(),
        "events": case.audit_events.select_related("actor", "document")[:80],
        "signatures": [],
        "portal_token": getattr(getattr(case, "portal_token", None), "token", ""),
        "token_valid": case.token_valid,
        "doc_types": DOC_TYPES,
        "missing_for_send": _missing_for_case(case),
        "allowed_next": services.TRANSITIONS.get(case.status, set()),
        "status_choices": OnboardingStatus.choices,
        "plans": SubscriptionPlan.objects.order_by("name"),
    })
    return render(request, "onboarding/application_detail.html", ctx)


def _missing_for_case(case):
    from .documents import RUNTIME_PLACEHOLDERS, build_context, missing_placeholders

    context = build_context(case)
    # Tables, hashes and signature evidence are produced by the renderer, not
    # typed in by the user — never list them as fields to complete.
    context.update({name: "table" for name in RUNTIME_PLACEHOLDERS})
    template = DocumentTemplate.objects.filter(status="published").first()
    if template is None:
        return ["No published legal template"]
    missing = set()
    for tpl in DocumentTemplate.objects.filter(status="published").values_list("body", flat=True):
        missing.update(missing_placeholders(tpl, context))
    return sorted(missing)


@onboarding_required
@require_capability("prepare")
def application_edit(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    if request.method == "POST":
        form = ClientOnboardingForm(request.POST, instance=case)
        if form.is_valid():
            form.save()
            services.audit(case, "Client details updated", actor=request.user)
            messages.success(request, "Application updated.")
            return redirect("onboarding:application_detail", pk=case.pk)
    else:
        form = ClientOnboardingForm(instance=case)
        form.initial["selected_modules"] = ", ".join(case.selected_modules or [])
    ctx = _base_context(request, "applications")
    ctx.update({"form": form, "case": case, "mode": "edit"})
    return render(request, "onboarding/application_form.html", ctx)


@onboarding_required
@require_capability("prepare")
@require_POST
def case_transition(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    target = request.POST.get("status")
    try:
        services.transition(case, target, actor=request.user, note=request.POST.get("note", ""))
        messages.success(request, f"Status moved to {case.get_status_display()}.")
    except services.WorkflowError as exc:
        messages.error(request, str(exc))
    if target == "SENT_TO_CLIENT":
        services.send_case_email(case, "sent_for_signature", sender=request.user, extra={
            "portal_url": request.build_absolute_uri(f"/onboarding/client/{case.portal_token.token}/") if case.portal_token else "",
            "documents": ", ".join(case.documents.exclude(status="superseded").values_list("title", flat=True)),
            "deadline": request.POST.get("deadline", "As soon as possible"),
        })
    return redirect("onboarding:application_detail", pk=case.pk)


@onboarding_required
@require_capability("approve")
@require_POST
def case_approve(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    stage = request.POST.get("stage") or case.get_status_display()
    decision = "approved" if request.POST.get("decision") != "rejected" else "rejected"
    services.record_approval(case, stage, decision, request.user, request.POST.get("comments", ""))
    if decision == "rejected":
        try:
            services.transition(case, "NEEDS_CORRECTION", actor=request.user, note=request.POST.get("comments", ""))
        except services.WorkflowError:
            pass
        services.send_case_email(case, "correction_required", sender=request.user,
                                 extra={"reason": request.POST.get("comments", "")})
        messages.warning(request, "Approval rejected — the case was sent back for correction.")
        return redirect("onboarding:application_detail", pk=case.pk)

    order = ["AWAITING_PROVIDER_APPROVAL", "PROVIDER_COUNTERSIGNED", "FULLY_EXECUTED",
             "IMPLEMENTATION_IN_PROGRESS", "AWAITING_GO_LIVE_ACCEPTANCE", "APPROVED", "ONBOARDED"]
    try:
        if case.status in order:
            services.transition(case, order[order.index(case.status) + 1], actor=request.user,
                                note=request.POST.get("comments", ""))
        messages.success(request, f"Approved at stage “{stage}”. Status: {case.get_status_display()}.")
    except (services.WorkflowError, IndexError) as exc:
        messages.error(request, str(exc))
    return redirect("onboarding:application_detail", pk=case.pk)


@onboarding_required
@require_capability("activate")
@require_POST
def case_activate(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    try:
        services.activate_subscription(case, actor=request.user)
        services.send_case_email(case, "client_activated", sender=request.user)
        messages.success(request, "Subscription activated on the existing school record.")
    except services.WorkflowError as exc:
        messages.error(request, str(exc))
    return redirect("onboarding:application_detail", pk=pk)


@onboarding_required
@require_capability("prepare")
@require_POST
def task_update(request, pk):
    task = get_object_or_404(ImplementationTask, pk=pk)
    if task.status != request.POST.get("status"):
        task.status = request.POST.get("status") or task.status
        task.owner = request.POST.get("owner", task.owner)
        task.notes = request.POST.get("notes", task.notes)
        task.save(update_fields=["status", "owner", "notes", "updated_at"])
        services.audit(task.project.case, f"Implementation task “{task.label}” → {task.get_status_display()}",
                       actor=request.user)
    project = task.project
    if project.tasks.exists() and not project.tasks.exclude(status="complete").exists():
        case = project.case
        if case.status == "IMPLEMENTATION_IN_PROGRESS":
            try:
                services.transition(case, "AWAITING_GO_LIVE_ACCEPTANCE", actor=request.user,
                                    note="All implementation tasks complete")
            except services.WorkflowError:
                pass
    return redirect("onboarding:application_detail", pk=task.project.case.pk)


@onboarding_required
@require_capability("prepare")
@require_POST
def activity_save(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    activity_id = request.POST.get("activity_id")
    activity = (DataProcessingActivity.objects.filter(pk=activity_id, case=case).first()
                if activity_id else DataProcessingActivity(case=case))
    if activity is None:
        return forbidden()
    activity.category = request.POST.get("category", activity.category or "New category")
    for field in ("purpose", "data_subjects", "data_categories", "operations",
                  "authorised_roles", "retention_period", "storage_location",
                  "instructions", "safeguards"):
        setattr(activity, field, request.POST.get(field, getattr(activity, field) or ""))
    activity.is_children_data = bool(request.POST.get("is_children_data"))
    activity.save()
    services.audit(case, f"Processing activity saved: {activity.category}", actor=request.user)
    messages.success(request, "Data processing schedule updated.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=dpa")


@onboarding_required
@require_capability("prepare")
@require_POST
def activity_delete(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    activity = get_object_or_404(DataProcessingActivity, pk=request.POST.get("activity_id"), case=case)
    label = activity.category
    activity.delete()
    services.audit(case, f"Processing activity removed: {label}", actor=request.user)
    messages.success(request, "Processing activity removed.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=dpa")


@onboarding_required
@require_capability("prepare")
@require_POST
def renewal_create(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    renewal = ContractRenewal.objects.create(
        case=case,
        request_type=request.POST.get("request_type", "renewal"),
        decision=request.POST.get("decision", ""),
        requested_termination_date=request.POST.get("termination_date") or None,
        reason=request.POST.get("reason", ""),
        outstanding_payments=request.POST.get("outstanding_payments") or 0,
        data_export_required=bool(request.POST.get("data_export_required")),
        created_by=request.user,
    )
    if renewal.requested_plan_id is None and request.POST.get("plan"):
        renewal.requested_plan_id = request.POST.get("plan")
        renewal.save(update_fields=["requested_plan"])
    services.audit(case, f"{renewal.get_request_type_display()} request created", actor=request.user)
    services.send_case_email(case, "cancellation_confirmation" if renewal.request_type == "cancellation"
                             else "renewal_reminder", sender=request.user,
                             extra={"end_date": case.end_date.strftime("%d %b %Y") if case.end_date else ""})
    messages.success(request, "Request recorded.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=renewals")


@onboarding_required
@require_capability("approve")
@require_POST
def renewal_decide(request, pk, renewal_id):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    renewal = get_object_or_404(ContractRenewal, pk=renewal_id, case=case)
    renewal.status = request.POST.get("decision", renewal.status)
    renewal.approved_by = request.user
    renewal.save(update_fields=["status", "approved_by"])
    services.audit(case, f"{renewal.get_request_type_display()} {renewal.status}", actor=request.user)
    messages.success(request, f"{renewal.get_request_type_display()} marked {renewal.status}.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=renewals")


@onboarding_required
@require_capability("prepare")
@require_POST
def change_request_create(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    ContractChangeRequest.objects.create(
        case=case, description=request.POST.get("description", ""),
        business_reason=request.POST.get("business_reason", ""),
        requested_completion=request.POST.get("requested_completion") or None,
        cost_impact=request.POST.get("cost_impact", ""),
        security_impact=request.POST.get("security_impact", ""),
        implementation_impact=request.POST.get("implementation_impact", ""),
        created_by=request.user,
    )
    services.audit(case, "Change request created", actor=request.user)
    messages.success(request, "Change request recorded.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=renewals")


@onboarding_required
@require_capability("approve")
@require_POST
def change_request_decide(request, pk, change_id):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    change = get_object_or_404(ContractChangeRequest, pk=change_id, case=case)
    change.status = request.POST.get("decision", change.status)
    change.approved_by = request.user
    change.save(update_fields=["status", "approved_by"])
    services.audit(case, f"Change request {change.status}", actor=request.user)
    messages.success(request, "Change request updated.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=renewals")


@onboarding_required
@require_capability("prepare")
@require_POST
def data_return_save(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    cert = case.data_returns.first() or DataReturnCertificate(case=case)
    for field in ("export_format", "categories_exported", "delivery_method",
                  "backup_retention", "legal_exceptions"):
        setattr(cert, field, request.POST.get(field, getattr(cert, field) or ""))
    for field in ("export_requested_at", "export_completed_at", "receipt_confirmed_at", "deletion_date"):
        value = request.POST.get(field)
        if value:
            setattr(cert, field, value)
    cert.status = request.POST.get("status", cert.status or "in_progress")
    cert.save()
    services.audit(case, "Data return / deletion record updated", actor=request.user)
    messages.success(request, "Data return and deletion record saved.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=data_return")


@onboarding_required
@require_capability("approve")
@require_POST
def data_return_certify(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    cert = case.data_returns.first()
    if cert is None:
        messages.error(request, "Save the data return record before certifying it.")
    else:
        cert.status = "certified"
        cert.certified_by = request.user
        cert.save(update_fields=["status", "certified_by"])
        services.audit(case, "Data deletion certified", actor=request.user)
        services.send_case_email(case, "data_deletion_completed", sender=request.user)
        messages.success(request, "Data return and deletion certified.")
    return redirect(f"/onboarding/applications/{case.pk}/?section=data_return")


@onboarding_required
@require_capability("prepare")
@require_POST
def send_invitation(request, pk):
    case = get_object_or_404(ClientOnboarding, pk=pk)
    token = case.ensure_token()
    link = request.build_absolute_uri(f"/onboarding/client/{token}/")
    log = services.send_case_email(case, "invitation", sender=request.user, extra={"portal_url": link})
    if log is None:
        messages.error(request, "The email could not be queued — check the email provider settings.")
    elif log.status == "failed":
        messages.error(request, f"Email failed: {log.error[:200]}")
    else:
        messages.success(request, f"Invitation sent (status: {log.get_status_display()}).")
    return redirect("onboarding:application_detail", pk=case.pk)
