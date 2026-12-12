"""Admissions & Enrolment Management Centre — dashboard, integration and public views."""

import csv
import io
import json
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_POST

from results.decorators import subscription_required
from results.models import AcademicYear, Invoice, School, SchoolClass, Stream, Student
from results.utils.school import get_school
from results.views import require_perm

from . import bridge, services
from .models import (
    APPLICATION_STATUSES,
    SOURCE_CHOICES,
    STATUS_APPROVED,
    STATUS_ASSESSMENT_SCHEDULED,
    STATUS_COMPLETED,
    STATUS_DOCUMENTS_REQUIRED,
    STATUS_ENROLLED,
    STATUS_ENQUIRY,
    STATUS_INTERVIEW_SCHEDULED,
    STATUS_LABELS,
    STATUS_OFFER_ACCEPTED,
    STATUS_OFFER_DECLINED,
    STATUS_OFFER_ISSUED,
    STATUS_PAYMENT_PENDING,
    STATUS_PAYMENT_VERIFIED,
    STATUS_RECEIVED,
    STATUS_REGISTRATION_PENDING,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
    STATUS_TRANSFERRED,
    STATUS_UNDER_REVIEW,
    STATUS_WAITLISTED,
    STATUS_WITHDRAWN,
    AdmissionApplication,
    AdmissionAssessment,
    AdmissionDocument,
    AdmissionFieldMapping,
    AdmissionFormConnection,
    AdmissionIntake,
    AdmissionRequirement,
    AdmissionSettings,
    AdmissionSubmission,
)
from .sync import interval_seconds as sheet_sync_interval

OPEN_STATUSES = [STATUS_ENQUIRY, STATUS_SUBMITTED, STATUS_RECEIVED,
                 STATUS_UNDER_REVIEW, STATUS_DOCUMENTS_REQUIRED,
                 STATUS_WAITLISTED]

#: stage key -> (title, subtitle, queryset filter, section group)
STAGES = {
    "enquiries": ("Enquiries", "Prospective families and walk-in interest.",
                  {"status__in": [STATUS_ENQUIRY]}),
    "applications": ("Online Applications", "Every submitted application, native and Google Forms.",
                     {"status__in": [STATUS_SUBMITTED, STATUS_RECEIVED, STATUS_UNDER_REVIEW,
                                     STATUS_DOCUMENTS_REQUIRED, STATUS_ASSESSMENT_SCHEDULED,
                                     STATUS_INTERVIEW_SCHEDULED, STATUS_WAITLISTED,
                                     STATUS_APPROVED, STATUS_OFFER_ISSUED,
                                     STATUS_OFFER_ACCEPTED, STATUS_REGISTRATION_PENDING,
                                     STATUS_PAYMENT_PENDING, STATUS_PAYMENT_VERIFIED]}),
    "review": ("Application Review", "Applications waiting for an admissions officer.",
               {"status__in": [STATUS_SUBMITTED, STATUS_RECEIVED, STATUS_UNDER_REVIEW]}),
    "documents": ("Documents Verification", "Applications with documents to check.",
                  {"status__in": [STATUS_DOCUMENTS_REQUIRED]}),
    "assessments": ("Assessments & Interviews", "Scheduled entrance tests and interviews.",
                    {"status__in": [STATUS_ASSESSMENT_SCHEDULED,
                                    STATUS_INTERVIEW_SCHEDULED]}),
    "decisions": ("Admission Decisions", "Applications ready for a decision.",
                  {"status__in": [STATUS_UNDER_REVIEW, STATUS_ASSESSMENT_SCHEDULED,
                                  STATUS_INTERVIEW_SCHEDULED, STATUS_WAITLISTED]}),
    "offers": ("Admission Offers", "Offers issued, accepted, declined or expired.",
               {"offer_record__isnull": False}),
    "registration": ("Registration", "Accepted offers moving into registration.",
                     {"status__in": [STATUS_OFFER_ACCEPTED, STATUS_REGISTRATION_PENDING]}),
    "payments": ("Payments", "Registration charges and payment verification.",
                 {"status__in": [STATUS_REGISTRATION_PENDING, STATUS_PAYMENT_PENDING,
                                 STATUS_PAYMENT_VERIFIED]}),
    "enrolment": ("Enrolment", "Approved applicants ready to become students.",
                  {"status__in": [STATUS_OFFER_ACCEPTED, STATUS_REGISTRATION_PENDING,
                                  STATUS_PAYMENT_PENDING, STATUS_PAYMENT_VERIFIED]}),
    "onboarding": ("Student Onboarding", "Enrolled learners and portal provisioning.",
                   {"status__in": [STATUS_ENROLLED]}),
    "reenrolment": ("Re-enrolment", "Continuing learners for the next academic year.",
                    {"status__in": [STATUS_ENROLLED], "reenrolled_at__isnull": True}),
    "transfers": ("Transfers & Withdrawals", "Learners who left or transferred.",
                  {"status__in": [STATUS_TRANSFERRED, STATUS_WITHDRAWN]}),
    "graduates": ("Graduated & Completed", "Completed learners and their records.",
                  {"status__in": [STATUS_COMPLETED]}),
}


def _admissions_gate(view_func):
    """Login + the same student-management permission the register uses."""
    gated = subscription_required(require_perm("can_manage_students")(view_func))

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if request.user.is_authenticated and getattr(
                getattr(request.user, "school", None), "tenant_mode", "full_school"
        ) == "tuition_only":
            messages.error(request, "The Admissions Centre is for school tenants.")
            return redirect("dashboard")
        return gated(request, *args, **kwargs)

    return login_required(wrapper)


def _is_admin(user):
    from results.group_access import has_school_admin_rights
    return has_school_admin_rights(user)


def _admin_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not _is_admin(request.user):
            messages.error(
                request,
                "Only a school administrator can manage admissions settings and "
                "Google Forms connections.")
            return redirect("module_admissions:overview")
        return view_func(request, *args, **kwargs)

    return wrapper


def _school(request):
    school = get_school(request.user)
    if school is None:
        messages.error(request, "Your account is not linked to a school.")
        return None
    return school


def _scoped(request):
    school = _school(request)
    if school is None:
        raise Http404("No school")
    return school


def _share_form_url(url):
    """The real Google Form link, without Google's editor helper parameter.

    Copying the link from the Google Forms editor adds ``?usp=header`` (or
    similar). It is not part of the form address, so it is dropped: the link
    stays a working Google Form link, just shorter.
    """
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    url = (url or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    query = [(key, value)
             for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if key != "usp"]
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(query), ""))


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------
@_admissions_gate
def overview(request):
    school = _scoped(request)
    if request.method == "POST" and request.POST.get("action") == "sync_register":
        result = bridge.reconcile_school(school, actor=request.user)
        if result["created"]:
            messages.success(
                request,
                f"{result['created']} continuing learner(s) added to the "
                "Admissions Centre from the student register.")
        else:
            messages.info(
                request,
                "The Admissions Centre and the student register already agree.")
        return redirect("module_admissions:overview")
    # Learners who were already on the register before the Centre existed get
    # their continuing-learner record here. A no-op after the first load.
    bridge.reconcile_school(school, actor=request.user)
    services.settings_for(school)
    stats = services.dashboard_stats(school)
    applications = AdmissionApplication.objects.filter(school=school)

    by_class = (applications.exclude(target_class__isnull=True)
                .values("target_class__name")
                .annotate(n=Count("id")).order_by("-n")[:8])
    by_year = (applications.exclude(academic_year__isnull=True)
               .values("academic_year__name")
               .annotate(n=Count("id")).order_by("-academic_year__name")[:5])
    by_source = (applications.values("source").annotate(n=Count("id")).order_by("-n"))

    recent = applications.select_related(
        "target_class", "academic_year", "assigned_officer")[:8]
    connections = list(AdmissionFormConnection.objects.filter(school=school))
    # The real Google Form links, so staff can copy one and share it. A parent
    # who opens it fills the real Google Form, and the Apps Script on that form
    # sends the answers back into the Centre.
    for conn in connections:
        conn.share_url = _share_form_url(conn.form_url)
    form_links = [
        {"name": conn.name, "url": conn.share_url,
         "open": conn.is_accepting_applications,
         "closed_note": conn.applications_window_note}
        for conn in connections if conn.share_url
    ]
    connection_errors = [conn for conn in connections if conn.last_error]
    pending_docs = AdmissionDocument.objects.filter(
        application__school=school, status="pending").count()
    payments_pending = applications.filter(payment_status="pending").count()
    processing_days = []
    for app in applications.filter(enrolled_at__isnull=False,
                                   submitted_at__isnull=False)[:200]:
        processing_days.append((app.enrolled_at - app.submitted_at).days)
    avg_days = round(sum(processing_days) / len(processing_days), 1) if processing_days else None

    pipeline = [(label, key, stats["by_status"].get(key, 0))
                for key, label in APPLICATION_STATUSES]

    # --- Pipeline board -----------------------------------------------------
    # Six working stages with their totals only. The applicant lists live in
    # their own queues, so a growing pipeline cannot stretch the dashboard.
    board_stages = [
        ("Applications", "applications", [STATUS_SUBMITTED, STATUS_RECEIVED]),
        ("Review", "review", [STATUS_UNDER_REVIEW]),
        ("Documents", "documents", [STATUS_DOCUMENTS_REQUIRED]),
        ("Assessments", "assessments",
         [STATUS_ASSESSMENT_SCHEDULED, STATUS_INTERVIEW_SCHEDULED]),
        ("Offers", "offers",
         [STATUS_APPROVED, STATUS_OFFER_ISSUED, STATUS_OFFER_ACCEPTED]),
        ("Enrolment", "enrolment",
         [STATUS_REGISTRATION_PENDING, STATUS_PAYMENT_PENDING,
          STATUS_PAYMENT_VERIFIED]),
    ]
    pipeline_board = [
        {
            "label": label,
            "count": sum(stats["by_status"].get(status, 0) for status in statuses),
            "url": reverse(f"module_admissions:{key}"),
        }
        for label, key, statuses in board_stages
    ]

    # --- Needs attention ----------------------------------------------------
    needs_attention = []
    if stats["awaiting_review"]:
        needs_attention.append({
            "icon": "⏱", "tone": "amber",
            "label": f"{stats['awaiting_review']} application(s) waiting for review",
            "note": "Ready for an admissions officer",
            "action": "Review", "url": reverse("module_admissions:review"),
        })
    if pending_docs:
        needs_attention.append({
            "icon": "📎", "tone": "amber",
            "label": f"{pending_docs} document(s) awaiting verification",
            "note": "Uploaded documents to check",
            "action": "Verify", "url": reverse("module_admissions:documents"),
        })
    if stats["assessments_pending"]:
        needs_attention.append({
            "icon": "🎓", "tone": "amber",
            "label": f"{stats['assessments_pending']} assessment(s) pending",
            "note": "Entrance tests and interviews",
            "action": "Schedule", "url": reverse("module_admissions:assessments"),
        })
    if payments_pending:
        needs_attention.append({
            "icon": "💳", "tone": "red",
            "label": f"{payments_pending} registration payment(s) to verify",
            "note": "Unconfirmed registration payments",
            "action": "Payments", "url": reverse("module_admissions:payments"),
        })
    for conn in connection_errors:
        needs_attention.append({
            "icon": "🔗", "tone": "red",
            "label": f"{conn.name} needs attention",
            "note": (conn.last_error or "")[:90],
            "action": "Fix",
            "url": reverse("module_admissions:connection_detail", args=[conn.pk]),
        })

    # --- Source split -------------------------------------------------------
    source_labels = dict(SOURCE_CHOICES)
    source_rows = [
        {"label": source_labels.get(row["source"], row["source"]),
         "n": row["n"]}
        for row in by_source
    ]
    max_source = max((row["n"] for row in source_rows), default=0)
    max_class = max((row["n"] for row in by_class), default=0)
    ready_to_enrol = (stats["by_status"].get(STATUS_APPROVED, 0)
                      + stats["by_status"].get(STATUS_OFFER_ACCEPTED, 0))

    return render(request, "admissions/overview.html", {
        "stats": stats,
        "pipeline": pipeline,
        "pipeline_board": pipeline_board,
        "needs_attention": needs_attention,
        "by_class": by_class,
        "max_class": max_class,
        "by_year": by_year,
        "by_source": by_source,
        "source_rows": source_rows,
        "max_source": max_source,
        "recent": recent,
        "connections": connections,
        "form_links": form_links,
        "pending_docs": pending_docs,
        "payments_pending": payments_pending,
        "ready_to_enrol": ready_to_enrol,
        "avg_processing_days": avg_days,
        "active_nav": "overview",
    })


# ---------------------------------------------------------------------------
# Queues
# ---------------------------------------------------------------------------
@_admissions_gate
def queue(request, stage):
    school = _scoped(request)
    if stage not in STAGES:
        raise Http404("Unknown admissions section")
    title, subtitle, filters = STAGES[stage]
    if stage in ("reenrolment", "onboarding"):
        # Continuing learners must be here even if they were admitted before
        # the Centre was switched on.
        bridge.reconcile_school(school, actor=request.user)
    qs = AdmissionApplication.objects.filter(school=school).select_related(
        "target_class", "target_stream", "academic_year", "assigned_officer",
        "student", "offer_record")

    if stage == "documents":
        qs = qs.filter(Q(status=STATUS_DOCUMENTS_REQUIRED) |
                       Q(documents__status="pending")).distinct()
    elif stage == "assessments":
        qs = qs.filter(Q(status__in=[STATUS_ASSESSMENT_SCHEDULED,
                                     STATUS_INTERVIEW_SCHEDULED]) |
                       Q(assessments__outcome="pending")).distinct()
    elif stage == "payments":
        qs = qs.filter(Q(status__in=[STATUS_REGISTRATION_PENDING,
                                     STATUS_PAYMENT_PENDING, STATUS_PAYMENT_VERIFIED]) |
                       Q(payment_status="pending")).distinct()
    else:
        qs = qs.filter(**filters)

    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(full_name__icontains=q) | Q(reference__icontains=q) |
                       Q(parent_name__icontains=q) | Q(parent_email__icontains=q) |
                       Q(parent_phone__icontains=q))
    status = request.GET.get("status") or ""
    if status:
        qs = qs.filter(status=status)
    source = request.GET.get("source") or ""
    if source:
        qs = qs.filter(source=source)
    class_id = request.GET.get("class") or ""
    if class_id.isdigit():
        qs = qs.filter(target_class_id=int(class_id))
    year_id = request.GET.get("year") or ""
    if year_id.isdigit():
        qs = qs.filter(academic_year_id=int(year_id))

    qs = qs.order_by("-created_at", "-id")
    paginator = Paginator(qs, 20)
    page = paginator.get_page(request.GET.get("page"))

    return render(request, "admissions/queue.html", {
        "stage": stage,
        "title": title,
        "subtitle": subtitle,
        "page_obj": page,
        "applications": page.object_list,
        "total": paginator.count,
        "statuses": APPLICATION_STATUSES,
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "filters": {"q": q, "status": status, "source": source,
                    "class": class_id, "year": year_id},
        "active_nav": stage,
    })


# ---------------------------------------------------------------------------
# Application workspace
# ---------------------------------------------------------------------------
@_admissions_gate
def application_detail(request, pk):
    school = _scoped(request)
    application = get_object_or_404(
        AdmissionApplication.objects.select_related(
            "school", "target_class", "target_stream", "academic_year", "student",
            "assigned_officer", "invoice", "decided_by", "payment_verified_by",
        ), pk=pk, school=school)

    if request.method == "POST":
        try:
            _handle_application_action(request, application)
        except services.LifecycleError as exc:
            messages.error(request, str(exc))
        return redirect("module_admissions:application_detail", pk=application.pk)

    # Expire an overdue offer lazily so the badge is always truthful.
    offer = getattr(application, "offer_record", None)
    if offer and offer.is_expired:
        services.respond_to_offer(offer, "expire", actor=request.user,
                                  note="Acceptance deadline passed.")

    officers = _officer_candidates(school)
    # Loaded once and reused by the readiness checklist, the template and the
    # blocker checks, so opening one application stays a small fixed number of
    # queries instead of repeating them per card.
    documents = list(application.documents.select_related("verified_by"))
    assessments = list(application.assessments.all())
    events = list(application.events.select_related("actor")[:60])
    settings_obj = services.settings_for(school)
    offer = getattr(application, "offer_record", None)
    blockers = services.enrolment_blockers(
        application, settings_obj=settings_obj, documents=documents)

    detail_values = [
        application.gender, application.date_of_birth, application.student_type,
        application.target_class_id, application.target_stream_id,
        application.academic_year_id, application.previous_school,
        application.parent_name,
        application.parent_email or application.parent_phone,
    ]
    missing_details = sum(1 for value in detail_values if not value)
    docs_verified = sum(1 for doc in documents if doc.status == "verified")
    docs_pending = sum(1 for doc in documents
                       if doc.status in ("pending", "rejected"))
    approved_statuses = {STATUS_APPROVED, STATUS_OFFER_ACCEPTED,
                         STATUS_REGISTRATION_PENDING, STATUS_PAYMENT_PENDING,
                         STATUS_PAYMENT_VERIFIED, STATUS_ENROLLED}
    readiness = [
        {"label": "Application received", "ok": True,
         "note": application.status_label},
        {"label": "Details complete", "ok": not missing_details,
         "note": "All fields present" if not missing_details
                 else f"{missing_details} missing"},
        {"label": "Documents",
         "ok": bool(documents) and not docs_pending,
         "note": f"{docs_verified} of {len(documents)} verified"},
        {"label": "Assessment", "ok": bool(assessments),
         "note": "Scheduled" if assessments else "None scheduled"},
        {"label": "Approved", "ok": application.status in approved_statuses,
         "note": application.status_label},
        {"label": "Registration payment",
         "ok": application.payment_status == "verified"
               or not settings_obj.requires_payment_before_enrolment,
         "note": application.get_payment_status_display()},
    ]

    return render(request, "admissions/application_detail.html", {
        "application": application,
        "events": events,
        "documents": documents,
        "assessments": assessments,
        "offer": offer,
        "officers": officers,
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "streams": Stream.objects.filter(school=school).order_by("name"),
        "years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "blockers": blockers,
        "readiness": readiness,
        "missing_details": missing_details,
        "docs_verified": docs_verified,
        "docs_pending": docs_pending,
        "settings_obj": settings_obj,
        "statuses": APPLICATION_STATUSES,
        "active_nav": "applications",
    })


def _officer_candidates(school):
    from results.models import User

    return User.objects.filter(
        Q(school=school) | Q(is_superuser=True),
        is_active=True,
    ).order_by("first_name", "username")[:60]


def _handle_application_action(request, application):
    action = (request.POST.get("action") or "").strip()
    note = (request.POST.get("note") or "").strip()

    if action == "assign":
        officer_id = request.POST.get("officer") or ""
        from results.models import User

        officer = None
        if officer_id.isdigit():
            officer = User.objects.filter(pk=int(officer_id)).first()
        application.assigned_officer = officer
        application.save(update_fields=["assigned_officer", "updated_at"])
        services.record_event(application, "assigned", actor=request.user,
                              note=f"Assigned to {officer.get_full_name() or officer.username}"
                              if officer else "Assignment cleared.")
        messages.success(request, "Admissions officer updated.")
        return

    if action == "status":
        new_status = request.POST.get("status") or ""
        if new_status == STATUS_ENROLLED and not application.student_id:
            # The last stage is the student register, not a label: create the
            # learner so the class register really holds them.
            if not application.target_class_id:
                raise services.LifecycleError(
                    "Choose the class the learner is joining in Placement & "
                    "registration before you mark the application enrolled.")
            student, created = services.enrol_application(
                application, request.user, force=True)
            messages.success(
                request,
                f"{student.name} is in the student register as "
                f"{student.student_id} for {student.student_class.name}."
                if created else
                f"{student.name} was already in the student register "
                f"({student.student_id}); the application was linked.")
            return
        services.set_status(application, new_status, actor=request.user,
                            note=note, skip=True)
        messages.success(request, f"Status set to {application.status_label}.")
        return

    if action == "decision":
        decision = request.POST.get("decision") or ""
        mapping = {"approve": STATUS_APPROVED, "reject": STATUS_REJECTED,
                   "waitlist": STATUS_WAITLISTED, "review": STATUS_UNDER_REVIEW}
        if decision not in mapping:
            raise services.LifecycleError("Choose a decision.")
        services.set_status(application, mapping[decision], actor=request.user,
                            note=note, skip=True, event_type="decision")
        messages.success(request, f"Decision recorded: {application.status_label}.")
        return

    if action == "request_documents":
        services.set_status(application, STATUS_DOCUMENTS_REQUIRED,
                            actor=request.user, note=note or "Documents requested.")
        messages.success(request, "Marked as waiting for documents.")
        return

    if action in ("verify_document", "reject_document", "delete_document"):
        doc = get_object_or_404(AdmissionDocument, pk=request.POST.get("document"),
                                application=application)
        if action == "delete_document":
            doc.file.delete(save=False)
            doc.delete()
            services.record_event(application, "document_removed", actor=request.user,
                                  note=f"Document removed: {doc.kind}.")
            messages.success(request, "Document removed.")
            return
        doc.status = "verified" if action == "verify_document" else "rejected"
        doc.notes = note or doc.notes
        doc.verified_by = request.user
        doc.verified_at = timezone.now()
        doc.save(update_fields=["status", "notes", "verified_by", "verified_at"])
        services.record_event(
            application, "document_verified" if doc.status == "verified"
            else "document_rejected", actor=request.user,
            note=f"{doc.kind}: {doc.get_status_display()}. {note}".strip())
        if doc.status == "verified" and application.status == STATUS_DOCUMENTS_REQUIRED:
            if not application.documents.filter(status="pending").exists():
                services.set_status(application, STATUS_UNDER_REVIEW, actor=request.user,
                                    note="All documents verified.")
        messages.success(request, f"Document {doc.get_status_display().lower()}.")
        return

    if action == "upload_document":
        upload = request.FILES.get("file")
        kind = (request.POST.get("kind") or "Supporting document").strip()[:80]
        if upload is None:
            raise services.LifecycleError("Choose a file to upload.")
        if upload.size > 10 * 1024 * 1024:
            raise services.LifecycleError("Documents must be 10 MB or smaller.")
        doc = AdmissionDocument.objects.create(
            application=application, kind=kind, file=upload,
            original_name=upload.name[:255],
            mime_type=(upload.content_type or "")[:120],
            size_bytes=upload.size, source="upload",
        )
        services.record_event(application, "document_uploaded", actor=request.user,
                              note=f"Uploaded {kind} ({upload.name}).")
        messages.success(request, "Document uploaded for verification.")
        return

    if action == "schedule_assessment":
        kind = request.POST.get("kind") or "assessment"
        scheduled_raw = request.POST.get("scheduled_for") or ""
        scheduled_for = None
        if scheduled_raw:
            from django.utils.dateparse import parse_datetime

            scheduled_for = parse_datetime(scheduled_raw)
            if scheduled_for and timezone.is_naive(scheduled_for):
                scheduled_for = timezone.make_aware(scheduled_for)
        AdmissionAssessment.objects.create(
            application=application, kind=kind,
            scheduled_for=scheduled_for,
            mode=(request.POST.get("mode") or "in_person")[:20],
            location=(request.POST.get("location") or "")[:200],
            assessor_name=(request.POST.get("assessor_name") or "")[:140],
            notes=note,
            created_by=request.user,
        )
        target = (STATUS_INTERVIEW_SCHEDULED if kind == "interview"
                  else STATUS_ASSESSMENT_SCHEDULED)
        if application.status != target:
            services.set_status(application, target, actor=request.user,
                                note=note or f"{kind.title()} scheduled.")
        else:
            services.record_event(application, "assessment_scheduled",
                                  actor=request.user, note=note)
        messages.success(request, f"{kind.title()} scheduled.")
        return

    if action == "record_assessment":
        assessment = get_object_or_404(AdmissionAssessment,
                                       pk=request.POST.get("assessment"),
                                       application=application)
        assessment.outcome = request.POST.get("outcome") or "pending"
        score = request.POST.get("score") or ""
        max_score = request.POST.get("max_score") or ""
        try:
            assessment.score = Decimal(score) if score else None
            assessment.max_score = Decimal(max_score) if max_score else None
        except (InvalidOperation, ValueError):
            raise services.LifecycleError("Scores must be numbers.")
        assessment.notes = note or assessment.notes
        if assessment.outcome != "pending":
            assessment.completed_at = timezone.now()
        assessment.save()
        services.record_event(application, "assessment_recorded", actor=request.user,
                              note=f"{assessment.get_kind_display()}: "
                                   f"{assessment.get_outcome_display()}. {note}".strip())
        messages.success(request, "Assessment result saved.")
        return

    if action == "set_placement":
        class_id = request.POST.get("target_class") or ""
        stream_id = request.POST.get("target_stream") or ""
        if class_id.isdigit():
            application.target_class = get_object_or_404(
                SchoolClass, pk=int(class_id), school=application.school)
        elif class_id == "":
            application.target_class = None
        if stream_id.isdigit():
            application.target_stream = get_object_or_404(
                Stream, pk=int(stream_id), school=application.school)
        fee = request.POST.get("registration_fee") or ""
        if fee:
            try:
                application.registration_fee = Decimal(fee)
            except (InvalidOperation, ValueError):
                raise services.LifecycleError("The registration fee must be a number.")
        application.save()
        services.record_event(application, "placement", actor=request.user,
                              note="Class placement / registration fee updated.")
        # A placement made in the Centre is the learner's class in the
        # register too.
        bridge.sync_student_from_application(application, actor=request.user)
        messages.success(request, "Placement saved.")
        return

    if action == "issue_offer" or action == "resend_offer":
        offer = getattr(application, "offer_record", None)
        days = request.POST.get("days") or None
        conditions = request.POST.get("conditions") or ""
        if action == "issue_offer" or offer is None:
            offer = services.issue_offer(application, request.user, days=days,
                                         conditions=conditions, notes=note)
        else:
            services.respond_to_offer(offer, "resend", actor=request.user,
                                      note=note or "Offer re-sent.")
        sent = _send_offer_email(application, offer)
        if sent:
            messages.success(request, f"Offer issued and emailed to {application.parent_email}.")
        elif application.parent_email:
            messages.warning(request,
                             "Offer saved, but the email could not be sent. "
                             "Download the letter and send it manually.")
        else:
            messages.success(request, "Offer issued. No parent email on file — "
                                      "download the letter to send it.")
        return

    if action in ("accept_offer", "decline_offer", "withdraw_offer", "expire_offer"):
        offer = getattr(application, "offer_record", None)
        if offer is None:
            raise services.LifecycleError("This application has no offer yet.")
        verb = {"accept_offer": "accept", "decline_offer": "decline",
                "withdraw_offer": "withdraw", "expire_offer": "expire"}[action]
        services.respond_to_offer(offer, verb, actor=request.user, note=note)
        messages.success(request, f"Offer marked {offer.status}.")
        return

    if action == "payment":
        outcome = request.POST.get("payment") or ""
        reference = (request.POST.get("payment_reference") or "").strip()[:120]
        amount = request.POST.get("amount") or ""
        if amount:
            try:
                application.registration_fee = Decimal(amount)
            except (InvalidOperation, ValueError):
                raise services.LifecycleError("The registration fee must be a number.")
        if outcome == "verified":
            application.payment_status = "verified"
            application.payment_reference = reference
            application.payment_verified_at = timezone.now()
            application.payment_verified_by = request.user
            if application.status in (STATUS_REGISTRATION_PENDING, STATUS_PAYMENT_PENDING):
                services.set_status(application, STATUS_PAYMENT_VERIFIED,
                                    actor=request.user,
                                    note=note or "Registration payment verified.")
        elif outcome == "rejected":
            application.payment_status = "rejected"
            application.payment_reference = reference
            application.payment_verified_at = None
            application.payment_verified_by = None
        elif outcome == "pending":
            application.payment_status = "pending"
            application.payment_reference = reference
            if application.status in (STATUS_REGISTRATION_PENDING,):
                services.set_status(application, STATUS_PAYMENT_PENDING,
                                    actor=request.user, note=note)
        else:
            raise services.LifecycleError("Choose a payment outcome.")
        application.save()
        services.record_event(application, "payment", actor=request.user,
                              note=f"Payment {application.payment_status}. {note}".strip())
        messages.success(request, "Payment status updated. Only verified payments "
                                  "are posted to the ledger at enrolment.")
        return

    if action == "enrol":
        student, created = services.enrol_application(
            application, request.user, force=request.POST.get("force") == "1")
        messages.success(
            request,
            f"{student.name} enrolled as {student.student_id}."
            if created else f"{student.name} is already in the student register "
                            f"({student.student_id}); the application was linked.")
        return

    if action == "reenrol":
        year_id = request.POST.get("academic_year") or ""
        application.reenrolled_at = timezone.now()
        if year_id.isdigit():
            application.academic_year = get_object_or_404(
                AcademicYear, pk=int(year_id), school=application.school)
        application.save()
        if application.student_id:
            services.set_student_state(
                application.student, "active", actor=request.user,
                note=note or "Re-enrolled through admissions.",
                application=application)
        services.record_event(application, "reenrolled", actor=request.user, note=note)
        messages.success(request, "Re-enrolment recorded for the selected year.")
        return

    if action == "withdraw":
        application.withdrawn_at = timezone.now()
        application.withdrawal_reason = note
        application.save(update_fields=["withdrawn_at", "withdrawal_reason", "updated_at"])
        services.set_status(application, STATUS_WITHDRAWN, actor=request.user, note=note)
        if application.student_id:
            services.set_student_state(
                application.student, "withdrawn", actor=request.user,
                note=note or "Withdrawn through admissions.",
                application=application)
        messages.success(request, "Application marked withdrawn.")
        return

    if action == "transfer":
        application.transfer_school = (request.POST.get("transfer_school") or "")[:255]
        application.transferred_at = timezone.now()
        application.save(update_fields=["transfer_school", "transferred_at", "updated_at"])
        services.set_status(application, STATUS_TRANSFERRED, actor=request.user,
                            note=note or f"Transferred to {application.transfer_school}.")
        if application.student_id:
            services.set_student_state(
                application.student, "transferred", actor=request.user,
                note=(note or f"Transferred to {application.transfer_school}.")[:255],
                application=application)
        messages.success(request, "Transfer recorded. Historical records are kept.")
        return

    if action == "complete":
        application.completed_at = timezone.now()
        application.save(update_fields=["completed_at", "updated_at"])
        services.set_status(application, STATUS_COMPLETED, actor=request.user, note=note)
        if application.student_id:
            services.set_student_state(
                application.student, "graduated", actor=request.user,
                note=note or "Graduated / completed through admissions.",
                application=application)
        messages.success(request, "Learner marked as completed.")
        return

    if action == "note":
        if not note:
            raise services.LifecycleError("Write a note first.")
        services.record_event(application, "note", actor=request.user, note=note)
        messages.success(request, "Note added to the application history.")
        return

    raise services.LifecycleError("Unknown action.")


def _send_offer_email(application, offer):
    if not application.parent_email:
        return 0
    from django.conf import settings as django_settings
    from django.core.mail import send_mail

    subject = f"Admission offer {offer.reference} — {application.school.name}"
    body = (
        f"Dear {application.parent_name or 'Parent/Guardian'},\n\n"
        f"We are pleased to offer {application.full_name} a place at "
        f"{application.school.name}"
        + (f" in {application.target_class}" if application.target_class else "")
        + f" for the {application.academic_year or 'coming'} academic year.\n\n"
        f"Offer reference: {offer.reference}\n"
        f"Acceptance deadline: {offer.expires_at:%d %B %Y}\n\n"
        f"{offer.conditions}\n\n"
        "You can track this application with reference "
        f"{application.reference} on the school's admissions page.\n\n"
        f"{application.school.name}"
    )
    try:
        return send_mail(subject, body, None, [application.parent_email],
                         fail_silently=True)
    except Exception:
        return 0


@_admissions_gate
def application_new(request):
    school = _scoped(request)
    if request.method == "POST":
        settings_obj = services.settings_for(school)
        full_name = (request.POST.get("full_name") or "").strip()
        if not full_name:
            messages.error(request, "The applicant's full name is required.")
        else:
            intake_id = request.POST.get("intake") or ""
            intake = (AdmissionIntake.objects.filter(pk=int(intake_id), school=school).first()
                      if intake_id.isdigit() else None)
            class_id = request.POST.get("target_class") or ""
            stream_id = request.POST.get("target_stream") or ""
            year_id = request.POST.get("academic_year") or ""
            app = AdmissionApplication.objects.create(
                school=school,
                reference=services.next_reference(school),
                intake=intake,
                category=(request.POST.get("category") or
                          (intake.name if intake else ""))[:120],
                source=request.POST.get("source") or "walk_in",
                status=(request.POST.get("status") or STATUS_ENQUIRY),
                full_name=full_name[:255],
                gender=(request.POST.get("gender") or "")[:10],
                date_of_birth=services.coerce_date(request.POST.get("date_of_birth")),
                previous_school=(request.POST.get("previous_school") or "")[:255],
                student_type=(request.POST.get("student_type") or "")[:20],
                target_class=(SchoolClass.objects.filter(
                    pk=int(class_id), school=school).first()
                    if class_id.isdigit() else None),
                target_stream=(Stream.objects.filter(
                    pk=int(stream_id), school=school).first()
                    if stream_id.isdigit() else None),
                academic_year=(AcademicYear.objects.filter(
                    pk=int(year_id), school=school).first()
                    if year_id.isdigit() else None),
                parent_name=(request.POST.get("parent_name") or "")[:200],
                parent_email=(request.POST.get("parent_email") or "")[:254],
                parent_phone=(request.POST.get("parent_phone") or "")[:40],
                address=request.POST.get("address") or "",
                notes=request.POST.get("notes") or "",
                medical_notes=request.POST.get("medical_notes") or "",
                registration_fee=(intake.registration_fee if intake else
                                  settings_obj.registration_fee),
                payment_status=("pending" if (intake.registration_fee if intake
                                               else settings_obj.registration_fee) else
                                "not_required"),
                created_by=request.user,
                submitted_at=(timezone.now()
                              if (request.POST.get("status") or "") != STATUS_ENQUIRY
                              else None),
            )
            services.record_event(app, "created", actor=request.user, to_status=app.status,
                                  note="Application created in the Admissions Centre.")
            messages.success(request, f"Application {app.reference} created.")
            return redirect("module_admissions:application_detail", pk=app.pk)

    return render(request, "admissions/application_form.html", {
        "intakes": AdmissionIntake.objects.filter(school=school, is_active=True),
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "streams": Stream.objects.filter(school=school).order_by("name"),
        "years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "statuses": APPLICATION_STATUSES,
        "active_nav": "applications",
    })


@_admissions_gate
def document_download(request, pk, doc_id):
    school = _scoped(request)
    doc = get_object_or_404(
        AdmissionDocument, pk=doc_id, application__pk=pk,
        application__school=school)
    if not doc.file:
        raise Http404("No file")
    response = FileResponse(doc.file.open("rb"),
                            content_type=doc.mime_type or "application/octet-stream")
    response["Content-Disposition"] = (
        f'attachment; filename="{slugify(doc.original_name or doc.kind) or "document"}"')
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@_admissions_gate
def offer_letter(request, pk):
    school = _scoped(request)
    application = get_object_or_404(AdmissionApplication, pk=pk, school=school)
    offer = getattr(application, "offer_record", None)
    if offer is None:
        messages.error(request, "Issue the offer before printing the letter.")
        return redirect("module_admissions:application_detail", pk=pk)
    return render(request, "admissions/offer_letter.html", {
        "application": application,
        "offer": offer,
        "school": school,
        "settings_obj": services.settings_for(school),
    })


# ---------------------------------------------------------------------------
# Google Forms connections
# ---------------------------------------------------------------------------
@_admissions_gate
def sync_register(request):
    """Explicit one-click backfill from the student register."""
    school = _scoped(request)
    if request.method != "POST":
        return redirect("module_admissions:overview")
    result = bridge.reconcile_school(school, actor=request.user)
    if result["created"]:
        messages.success(
            request,
            f"{result['created']} continuing learner(s) added from the "
            "student register.")
    else:
        messages.info(request, "Every learner on the register is already "
                               "in the Admissions Centre.")
    return redirect("module_admissions:overview")


@_admissions_gate
@_admin_required
def connections(request):
    school = _scoped(request)
    rows = AdmissionFormConnection.objects.filter(school=school).select_related(
        "academic_year", "target_class", "intake").annotate(
        submission_count=Count("submissions"),
        application_count=Count("submissions__application", distinct=True))
    return render(request, "admissions/connections.html", {
        "connections": rows,
        "active_nav": "connections",
    })


@_admissions_gate
@_admin_required
def form_links(request):
    """Download the school's connected Google Form links to share."""
    school = _scoped(request)
    rows = (AdmissionFormConnection.objects.filter(school=school)
            .order_by("name"))
    lines = ["Form\tCategory\tStatus\tLink"]
    for form in rows:
        lines.append("\t".join([
            form.name,
            form.category or "Admissions",
            "OPEN" if form.applications_open else "CLOSED",
            form.form_url,
        ]))
    if len(lines) == 1:
        lines.append("No Google Form is connected yet.")
    response = HttpResponse("\n".join(lines),
                            content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = (
        'attachment; filename="admission-form-links.txt"')
    return response


@_admissions_gate
@_admin_required
def form_responses(request):
    """Every Google Forms delivery, with its answers — no spreadsheet needed."""
    school = _scoped(request)
    if request.method == "POST":
        _import_response(request, school)
        return redirect("module_admissions:form_responses")

    qs = AdmissionSubmission.objects.filter(school=school).select_related(
        "connection", "application")
    status = request.GET.get("status") or ""
    if status:
        qs = qs.filter(status=status)
    connection_id = request.GET.get("connection") or ""
    if connection_id.isdigit():
        qs = qs.filter(connection_id=int(connection_id))
    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(google_response_id__icontains=q) |
                       Q(application__full_name__icontains=q) |
                       Q(application__reference__icontains=q))

    counts = {}
    for row in (AdmissionSubmission.objects.filter(school=school)
                .values("status").annotate(n=Count("id"))):
        counts[row["status"]] = row["n"]

    name_titles = {}
    for mapping in AdmissionFieldMapping.objects.filter(
            connection__school=school, target_field="full_name"):
        name_titles.setdefault(mapping.connection_id, []).append(
            (mapping.question_title or "").strip().lower())

    rows = []
    for sub in qs.order_by("-received_at", "-id")[:200]:
        answers = _display_answers(sub.payload)
        applicant = ""
        for title, value in answers.items():
            if title.strip().lower() in name_titles.get(sub.connection_id, []):
                applicant = value
                break
        rows.append({"submission": sub, "answers": answers,
                     "applicant": applicant})

    connections = AdmissionFormConnection.objects.filter(school=school)
    return render(request, "admissions/responses.html", {
        "rows": rows,
        "counts": counts,
        "filed": counts.get("processed", 0) + counts.get("reconciled", 0),
        "failed": counts.get("failed", 0),
        "duplicates": counts.get("duplicate", 0),
        "total": sum(counts.values()),
        "connections": connections,
        "statuses": AdmissionSubmission.STATUSES,
        "filters": {"q": q, "status": status, "connection": connection_id},
        "active_nav": "form_responses",
    })


def _display_answers(payload):
    """Answers rendered for staff: one readable string per question."""
    answers = {}
    for title, value in services.normalize_answers(payload).items():
        if isinstance(value, (list, tuple)):
            value = ", ".join(str(part) for part in value)
        answers[title] = "" if value is None else str(value)
    return answers


def _parse_pasted_answers(raw):
    """Turn pasted ``Question = Answer`` lines into an answers mapping."""
    answers = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        for separator in (" = ", "=", ": ", ":"):
            if separator in line:
                title, value = line.split(separator, 1)
                break
        else:
            continue
        title = " ".join(title.split())
        if title:
            answers[title] = value.strip()
    return answers


def _import_response(request, school):
    """Record a response by hand when Google could not reach this server."""
    connection = get_object_or_404(
        AdmissionFormConnection, pk=request.POST.get("connection") or 0,
        school=school)
    answers = _parse_pasted_answers(request.POST.get("answers"))
    if not answers:
        messages.warning(
            request,
            "Paste at least one line as “Question title = answer”, one answer "
            "per line.")
        return
    payload = {
        "form_id": connection.form_id,
        "response_id": "manual-" + uuid.uuid4().hex[:12],
        "manual": True,
        "answers": answers,
    }
    try:
        submission, state = services.ingest_submission(
            connection, payload, source_ip="manual-import")
    except services.IntegrationError as exc:
        messages.error(request, f"Response not imported: {exc}")
        return
    if state == "failed":
        messages.error(
            request,
            "Response saved, but it could not become an application: "
            + (submission.error or "check the field mapping."))
        return
    reference = (submission.application.reference
                 if submission.application else "no application")
    messages.success(request, f"Response imported and filed as {reference}.")


@_admissions_gate
@_admin_required
def connection_new(request):
    school = _scoped(request)
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        form_url = (request.POST.get("form_url") or "").strip()
        form_id = services.parse_form_url(form_url)
        errors = []
        if not name:
            errors.append("Give the connection a name.")
        if not form_id:
            errors.append("Paste the full Google Form link (it contains /forms/d/e/…).")
        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            year_id = request.POST.get("academic_year") or ""
            class_id = request.POST.get("target_class") or ""
            stream_id = request.POST.get("target_stream") or ""
            intake_id = request.POST.get("intake") or ""
            connection = AdmissionFormConnection.objects.create(
                school=school,
                name=name[:140],
                form_url=form_url,
                form_id=form_id,
                category=(request.POST.get("category") or "")[:120],
                academic_year=(AcademicYear.objects.filter(
                    pk=int(year_id), school=school).first()
                    if year_id.isdigit() else None),
                target_class=(SchoolClass.objects.filter(
                    pk=int(class_id), school=school).first()
                    if class_id.isdigit() else None),
                target_stream=(Stream.objects.filter(
                    pk=int(stream_id), school=school).first()
                    if stream_id.isdigit() else None),
                intake=(AdmissionIntake.objects.filter(
                    pk=int(intake_id), school=school).first()
                    if intake_id.isdigit() else None),
                spreadsheet_id=(request.POST.get("spreadsheet_id") or "").strip()[:200],
                spreadsheet_url=(request.POST.get("spreadsheet_url") or "").strip(),
                created_by=request.user,
            )
            secret = services.rotate_secret(connection)
            request.session[f"admission_secret_{connection.pk}"] = secret
            messages.success(
                request,
                "Connection saved as a draft. Copy the signing secret and the Apps "
                "Script below — they are shown only this once.")
            return redirect("module_admissions:connection_detail", pk=connection.pk)

    return render(request, "admissions/connection_form.html", {
        "years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "streams": Stream.objects.filter(school=school).order_by("name"),
        "intakes": AdmissionIntake.objects.filter(school=school, is_active=True),
        "active_nav": "connections",
    })


@_admissions_gate
@_admin_required
def connection_detail(request, pk):
    school = _scoped(request)
    connection = get_object_or_404(AdmissionFormConnection, pk=pk, school=school)
    if request.method == "POST":
        action = request.POST.get("action") or ""
        try:
            if action == "activate":
                if connection.integration_method != "apps_script":
                    raise services.LifecycleError(
                        "Only the Apps Script method can be activated here.")
                if not connection.mappings.exists():
                    raise services.LifecycleError(
                        "Map at least the applicant's name before activating.")
                connection.status = "active"
                connection.last_error = ""
                connection.save(update_fields=["status", "last_error", "updated_at"])
                messages.success(request, "Connection activated. New submissions will "
                                          "now create applications.")
            elif action == "pause":
                connection.status = "paused"
                connection.save(update_fields=["status", "updated_at"])
                messages.success(request, "Connection paused — deliveries are refused.")
            elif action == "close_applications":
                connection.applications_open = False
                connection.applications_window_changed_at = timezone.now()
                connection.save(update_fields=["applications_open",
                                               "applications_window_changed_at",
                                               "updated_at"])
                messages.success(
                    request,
                    "Applications closed. The form stays connected, but new "
                    "responses are refused until you open it again.")
            elif action == "open_applications":
                connection.applications_open = True
                connection.applications_window_changed_at = timezone.now()
                connection.save(update_fields=["applications_open",
                                               "applications_window_changed_at",
                                               "updated_at"])
                messages.success(
                    request,
                    "Applications opened. New responses on this form will be "
                    "filed as applications again.")
            elif action == "disconnect":
                connection.status = "disconnected"
                connection.secret_token = ""
                connection.save(update_fields=["status", "secret_token", "updated_at"])
                messages.success(request, "Connection disconnected and its secret revoked.")
            elif action == "rotate":
                secret = services.rotate_secret(connection)
                request.session[f"admission_secret_{connection.pk}"] = secret
                connection.status = "draft"
                connection.save(update_fields=["status", "updated_at"])
                messages.success(request, "New secret generated. Update the Apps Script "
                                          "with it; the old secret no longer works.")
            elif action == "test":
                _test_connection(connection, request)
            elif action == "retry_submission":
                _retry_submission(request, connection)
            elif action == "add_mapping":
                _save_mappings(request, connection)
            elif action == "fetch_questions":
                _load_form_questions(connection, request)
            elif action == "save_sheet":
                _save_response_sheet(request, connection)
            elif action == "sync_sheet":
                _sync_response_sheet(connection, request)
            elif action == "save_questions":
                _save_question_titles(request, connection)
            elif action == "delete_mapping":
                AdmissionFieldMapping.objects.filter(
                    pk=request.POST.get("mapping"), connection=connection).delete()
                messages.success(request, "Mapping removed.")
        except (services.LifecycleError, services.IntegrationError) as exc:
            messages.error(request, str(exc))
        return redirect("module_admissions:connection_detail", pk=connection.pk)

    # Kept in this browser session until the script is downloaded, so the
    # download link works on the page it redirects to. It is never stored in
    # the database in plain text and never appears in a URL.
    secret = request.session.get(f"admission_secret_{connection.pk}", "")
    endpoint = request.build_absolute_uri(services.endpoint_path(connection))
    script = services.apps_script_template(
        connection, secret or "<rotate the secret to reveal it>", endpoint)
    sample_titles = []
    for submission in connection.submissions.exclude(payload={})[:10]:
        sample_titles.extend(services.normalize_answers(submission.payload).keys())
    # Questions already read from the form itself keep the mapping screen usable
    # before the first submission has arrived.
    for title in (connection.question_titles or []):
        if title not in sample_titles:
            sample_titles.append(title)
    # Keep order, drop duplicates.
    sample_titles = list(dict.fromkeys(sample_titles))
    return render(request, "admissions/connection_detail.html", {
        "connection": connection,
        "secret": secret,
        "endpoint": endpoint,
        "script": script,
        "mappings": connection.mappings.all(),
        "targets": services.FIELD_TARGETS,
        "suggestions": services.suggestions_for(connection, sample_titles),
        "submissions": connection.submissions.select_related(
            "application").order_by("-received_at")[:40],
        "delivery_count": connection.submissions.count(),
        "sheet_csv_url": services.sheet_csv_url(connection),
        "sheet_sync_minutes": max(1, round(sheet_sync_interval() / 60)),
        "active_nav": "connections",
    })


def _save_response_sheet(request, connection):
    """Store the response spreadsheet the app pulls answers from."""
    url = (request.POST.get("spreadsheet_url") or "").strip()
    sheet_id = services.parse_sheet_id(url)
    if url and not sheet_id:
        raise services.IntegrationError(
            "Paste the response spreadsheet link — it contains "
            "“/spreadsheets/d/…”.")
    connection.spreadsheet_url = url[:500]
    connection.spreadsheet_id = sheet_id[:200]
    connection.save(update_fields=["spreadsheet_url", "spreadsheet_id", "updated_at"])
    messages.success(
        request,
        "Response sheet saved. Pull the responses to file them now."
        if url else "Response sheet link removed.")


def _sync_response_sheet(connection, request):
    """Pull every answer row from the sheet, for servers Google cannot reach."""
    result = services.sync_connection_from_sheet(connection)
    if result["sent"]:
        messages.success(
            request,
            f"{result['sent']} response(s) pulled from the sheet and filed; "
            f"{result['skipped']} row(s) were already filed."
            + (f" {result['closed']} row(s) arrived while applications were "
               f"closed and were not accepted." if result.get("closed") else ""))
    elif result.get("closed"):
        messages.warning(
            request,
            f"Applications are closed: {result['closed']} new response(s) were "
            "recorded as not accepted. Open applications to accept new ones.")
    elif result["failed"]:
        messages.error(
            request,
            f"{result['failed']} row(s) could not be filed. "
            + " ".join(result["errors"][:3]))
    else:
        messages.info(
            request,
            f"No new responses: all {result['skipped']} row(s) were already filed.")
    if result["sent"] and result["errors"]:
        messages.warning(request, " ".join(result["errors"][:3]))


def _test_connection(connection, request):
    problems = []
    if not connection.form_id:
        problems.append("The Google Form id could not be read from the URL.")
    if not connection.secret_token:
        problems.append("No signing secret is configured.")
    if not connection.mappings.filter(target_field="full_name").exists():
        problems.append("No question is mapped to the applicant's full name.")
    if not connection.mappings.exists():
        problems.append("No field mappings exist yet.")
    if problems:
        connection.test_status = "failed"
        connection.tested_at = timezone.now()
        connection.last_error = " ".join(problems)
        connection.last_error_at = timezone.now()
        connection.save(update_fields=["test_status", "tested_at", "last_error",
                                       "last_error_at", "updated_at"])
        raise services.LifecycleError("Connection test failed: " + " ".join(problems))

    # Prove the stored secret can verify a correctly signed request.
    secret = services.connection_secret(connection)
    body = json.dumps({"form_id": connection.form_id, "response_id": "",
                       "answers": {"Connection test": "ok"}}).encode()
    timestamp = str(int(timezone.now().timestamp()))
    import hashlib
    import hmac

    signature = hmac.new(secret.encode(), f"{timestamp}.{body.decode()}".encode(),
                         hashlib.sha256).hexdigest()
    import json as _json

    # The self-test runs before activation (the page tells admins to test,
    # then activate), so the active-only delivery gate must not apply here.
    services.verify_webhook(connection, body, timestamp, signature,
                            require_active=False)
    connection.test_status = "ok"
    connection.tested_at = timezone.now()
    connection.save(update_fields=["test_status", "tested_at", "updated_at"])
    messages.success(
        request,
        "Signature self-test passed: timestamp, HMAC and stored secret all verify. "
        "Install the Apps Script trigger to send live submissions.")


def _retry_submission(request, connection):
    submission = get_object_or_404(AdmissionSubmission,
                                   pk=request.POST.get("submission"),
                                   connection=connection)
    if submission.status not in ("failed", "received"):
        messages.info(request, "Only failed submissions are retried.")
        return
    answers = services.normalize_answers(submission.payload)
    data, errors = services.apply_answers(connection, answers)
    if errors:
        submission.error = " ".join(errors)
        submission.status = "failed"
        submission.attempts += 1
        submission.save(update_fields=["error", "status", "attempts"])
        messages.error(request, "Retry failed: " + submission.error)
        return
    restricted = {k: data.pop(k) for k in list(data) if k in services.RESTRICTED_TARGETS}
    application = services._reconcile_or_create(
        connection, data, restricted, answers, submission.payload,
        submission.google_response_id)
    submission.application = application
    submission.status = "processed"
    submission.error = ""
    submission.attempts += 1
    submission.processed_at = timezone.now()
    submission.save(update_fields=["application", "status", "error", "attempts",
                                   "processed_at"])
    connection.status = "active"
    connection.last_error = ""
    connection.save(update_fields=["status", "last_error", "updated_at"])
    messages.success(request, f"Submission processed into {application.reference}.")


def _store_question_titles(connection, titles):
    cleaned = []
    for title in titles:
        title = " ".join(str(title or "").split())[:300]
        if title and title not in cleaned:
            cleaned.append(title)
    connection.question_titles = cleaned[:200]
    connection.save(update_fields=["question_titles", "updated_at"])
    return len(connection.question_titles)


def _load_form_questions(connection, request):
    """Read the question list straight from the school's live Google Form."""
    titles, form_title, error = services.fetch_form_questions(connection.form_id)
    if not titles:
        messages.warning(request, error or "No questions were returned.")
        return
    count = _store_question_titles(connection, titles)
    label = f"“{form_title}”" if form_title else "the form"
    messages.success(request, f"Loaded {count} question(s) from {label}. "
                              "Choose the field each one fills and save.")


def _save_question_titles(request, connection):
    """Fallback for forms Google will not show anonymously: paste the titles."""
    raw = request.POST.get("question_titles") or ""
    titles = [line.strip() for line in raw.splitlines() if line.strip()]
    if not titles:
        messages.warning(request, "Paste at least one question title, one per line.")
        return
    count = _store_question_titles(connection, titles)
    messages.success(request, f"{count} question title(s) saved. Map them below.")


def _save_mappings(request, connection):
    titles = request.POST.getlist("question_title")
    targets = request.POST.getlist("target_field")
    required = set(request.POST.getlist("required"))
    saved = 0
    for index, title in enumerate(titles):
        title = (title or "").strip()
        if not title or index >= len(targets):
            continue
        target = targets[index]
        if not target:
            # Setting a question back to "ignore" must drop the mapping it had.
            AdmissionFieldMapping.objects.filter(
                connection=connection, question_title=title[:300]).delete()
            continue
        if target not in services.FIELD_TARGET_LABELS:
            continue
        AdmissionFieldMapping.objects.update_or_create(
            connection=connection, question_title=title[:300],
            defaults={"target_field": target,
                      "is_required": str(index) in required,
                      "question_key": f"q{index}"},
        )
        saved += 1
    if saved:
        messages.success(request, f"{saved} field mapping(s) saved.")
    else:
        messages.warning(request, "Nothing to save — add at least one question.")


@_admissions_gate
@_admin_required
@require_GET
def connection_script(request, pk):
    school = _scoped(request)
    connection = get_object_or_404(AdmissionFormConnection, pk=pk, school=school)
    secret = request.session.pop(f"admission_secret_{connection.pk}", "")
    if not secret:
        messages.error(request, "Rotate the secret to download a fresh Apps Script "
                                "file containing it.")
        return redirect("module_admissions:connection_detail", pk=pk)
    endpoint = request.build_absolute_uri(services.endpoint_path(connection))
    script = services.apps_script_template(connection, secret, endpoint)
    response = HttpResponse(script, content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="edudata-{connection.pk}-apps-script.gs"')
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def google_forms_endpoint(request, pk):
    """Receive one Apps Script delivery. Secret-signed, replay-limited, tenant-bound."""
    connection = AdmissionFormConnection.objects.filter(pk=pk).select_related(
        "school").first()
    if connection is None:
        return JsonResponse({"ok": False, "error": "Unknown connection."}, status=404)
    body = request.body or b""
    timestamp = request.headers.get("X-EduData-Timestamp", "")
    signature = request.headers.get("X-EduData-Signature", "")
    try:
        services.verify_webhook(connection, body, timestamp, signature)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise services.IntegrationError("Body must be valid JSON.", 400)
        submission, state = services.ingest_submission(
            connection, payload,
            source_ip=request.META.get("REMOTE_ADDR", ""),
            signature=signature)
    except services.IntegrationError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=exc.status)
    if state == "failed":
        return JsonResponse({"ok": False, "error": submission.error,
                             "submission": submission.pk}, status=422)
    return JsonResponse({
        "ok": True,
        "state": state,
        "submission": submission.pk,
        "application": submission.application.reference if submission.application else "",
    })


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
@_admissions_gate
@_admin_required
def settings_view(request):
    school = _scoped(request)
    settings_obj = services.settings_for(school)
    if request.method == "POST":
        action = request.POST.get("action") or "settings"
        if action == "settings":
            for field, limit in (
                ("landing_headline", 180), ("landing_intro", None),
                ("instructions", None), ("privacy_note", None),
                ("contact_email", 254), ("contact_phone", 40),
                ("application_prefix", 12), ("notify_email", 254),
            ):
                value = (request.POST.get(field) or "").strip()
                setattr(settings_obj, field, value[:limit] if limit else value)
            settings_obj.offer_validity_days = max(
                1, int(request.POST.get("offer_validity_days") or 14))
            try:
                settings_obj.registration_fee = Decimal(
                    request.POST.get("registration_fee") or "0")
            except (InvalidOperation, ValueError):
                messages.error(request, "Registration fee must be a number.")
            settings_obj.requires_payment_before_enrolment = (
                request.POST.get("requires_payment_before_enrolment") == "on")
            settings_obj.requires_offer_acceptance = (
                request.POST.get("requires_offer_acceptance") == "on")
            settings_obj.allow_public_applications = (
                request.POST.get("allow_public_applications") == "on")
            settings_obj.save()
            messages.success(request, "Admissions settings saved.")
        elif action == "intake":
            year_id = request.POST.get("academic_year") or ""
            class_id = request.POST.get("target_class") or ""
            stream_id = request.POST.get("target_stream") or ""
            name = (request.POST.get("name") or "").strip()
            if not name:
                messages.error(request, "Give the intake a name (e.g. Form 1 2027).")
            else:
                AdmissionIntake.objects.create(
                    school=school, name=name[:120],
                    academic_year=(AcademicYear.objects.filter(
                        pk=int(year_id), school=school).first()
                        if year_id.isdigit() else None),
                    target_class=(SchoolClass.objects.filter(
                        pk=int(class_id), school=school).first()
                        if class_id.isdigit() else None),
                    target_stream=(Stream.objects.filter(
                        pk=int(stream_id), school=school).first()
                        if stream_id.isdigit() else None),
                    application_method=request.POST.get("application_method") or "native",
                    google_form_url=(request.POST.get("google_form_url") or "").strip(),
                    opens_on=services.coerce_date(request.POST.get("opens_on")),
                    closes_on=services.coerce_date(request.POST.get("closes_on")),
                    instructions=request.POST.get("instructions") or "",
                    registration_fee=services.coerce_decimal(
                        request.POST.get("intake_fee") or "0"),
                )
                messages.success(request, "Admission intake added.")
        elif action == "toggle_intake":
            intake = get_object_or_404(AdmissionIntake, pk=request.POST.get("intake"),
                                       school=school)
            intake.is_active = not intake.is_active
            intake.save(update_fields=["is_active"])
            messages.success(request, "Intake updated.")
        elif action == "requirement":
            label = (request.POST.get("label") or "").strip()
            if not label:
                messages.error(request, "Give the requirement a label.")
            else:
                AdmissionRequirement.objects.create(
                    school=school, label=label[:160],
                    key=slugify(label)[:60] or "requirement",
                    stage=request.POST.get("stage") or "documents",
                    is_required=request.POST.get("is_required") == "on",
                    applies_to_category=(request.POST.get("category") or "")[:120],
                )
                messages.success(request, "Requirement saved.")
        elif action == "delete_requirement":
            AdmissionRequirement.objects.filter(
                pk=request.POST.get("requirement"), school=school).delete()
            messages.success(request, "Requirement removed.")
        return redirect("module_admissions:settings")

    return render(request, "admissions/settings.html", {
        "settings_obj": settings_obj,
        "intakes": AdmissionIntake.objects.filter(school=school).select_related(
            "academic_year", "target_class", "target_stream"),
        "requirements": AdmissionRequirement.objects.filter(school=school),
        "years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "streams": Stream.objects.filter(school=school).order_by("name"),
        "public_url": request.build_absolute_uri(
            reverse("admissions_public:landing", args=[school.code or school.pk])),
        "active_nav": "settings",
    })


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
@_admissions_gate
def reports(request):
    school = _scoped(request)
    qs = AdmissionApplication.objects.filter(school=school).select_related(
        "target_class", "academic_year", "offer_record")
    year = request.GET.get("year") or ""
    if year.isdigit():
        qs = qs.filter(academic_year_id=int(year))
    source = request.GET.get("source") or ""
    if source:
        qs = qs.filter(source=source)
    class_id = request.GET.get("class") or ""
    if class_id.isdigit():
        qs = qs.filter(target_class_id=int(class_id))

    if request.GET.get("export") == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["Reference", "Applicant", "Status", "Source", "Category",
                         "Class", "Academic year", "Parent", "Parent phone",
                         "Submitted", "Enrolled", "Offer status", "Payment"])
        for app in qs.order_by("-created_at"):
            writer.writerow([
                app.reference, app.full_name, app.status_label, app.get_source_display(),
                app.category, app.target_class or "", app.academic_year or "",
                app.parent_name, app.parent_phone,
                app.submitted_at.strftime("%Y-%m-%d") if app.submitted_at else "",
                app.enrolled_at.strftime("%Y-%m-%d") if app.enrolled_at else "",
                app.offer_record.status if hasattr(app, "offer_record") else "",
                app.get_payment_status_display(),
            ])
        response = HttpResponse(buffer.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="admissions-report.csv"'
        response["Cache-Control"] = "no-store"
        return response

    totals = qs.aggregate(
        total=Count("id"),
        enrolled=Count("id", filter=Q(status=STATUS_ENROLLED)),
        rejected=Count("id", filter=Q(status=STATUS_REJECTED)),
        withdrawn=Count("id", filter=Q(status=STATUS_WITHDRAWN)),
        google=Count("id", filter=Q(source="google_forms")),
    )
    by_class = (qs.exclude(target_class__isnull=True)
                .values("target_class__name").annotate(n=Count("id")).order_by("-n"))
    by_status = (qs.values("status").annotate(n=Count("id")).order_by("-n"))
    by_source = (qs.values("source").annotate(n=Count("id")).order_by("-n"))
    by_month = []
    for app in qs.exclude(submitted_at=None):
        by_month.append(app.submitted_at.strftime("%Y-%m"))
    month_counts = {}
    for month in by_month:
        month_counts[month] = month_counts.get(month, 0) + 1

    return render(request, "admissions/reports.html", {
        "totals": totals,
        "by_class": by_class,
        "by_status": [(STATUS_LABELS.get(row["status"], row["status"]), row["n"])
                      for row in by_status],
        "by_source": by_source,
        "month_counts": sorted(month_counts.items()),
        "years": AcademicYear.objects.filter(school=school).order_by("-name"),
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "filters": {"year": year, "source": source, "class": class_id},
        "active_nav": "reports",
    })


# ---------------------------------------------------------------------------
# Public applicant experience
# ---------------------------------------------------------------------------
def _public_school(code):
    school = (School.objects.filter(code__iexact=code).first()
              or (School.objects.filter(pk=int(code)).first() if str(code).isdigit() else None))
    if school is None:
        raise Http404("School not found")
    return school


@require_GET
def public_landing(request, code):
    school = _public_school(code)
    config = services.settings_for(school)
    intakes = AdmissionIntake.objects.filter(
        school=school, is_active=True).select_related(
        "academic_year", "target_class", "target_stream").order_by("closes_on")
    return render(request, "admissions/public_landing.html", {
        "school": school,
        "config": config,
        "intakes": intakes,
        "closed": not config.allow_public_applications,
        "status_url": reverse("admissions_public:status", args=[school.code or school.pk]),
    })


def _public_intake(school, request):
    intake_id = request.POST.get("intake") or request.GET.get("intake") or ""
    if intake_id.isdigit():
        return AdmissionIntake.objects.filter(
            pk=int(intake_id), school=school, is_active=True).first()
    return (AdmissionIntake.objects.filter(school=school, is_active=True)
            .order_by("closes_on").first())


def _public_rate_limited(request, limit=5, window=3600):
    """Cheap per-IP throttle for the signed-out application form."""
    from django.core.cache import cache

    ip = request.META.get("REMOTE_ADDR", "unknown")
    key = f"admissions-public-{ip}"
    used = cache.get(key, 0)
    if used >= limit:
        return True
    cache.set(key, used + 1, window)
    return False


@csrf_protect
def public_apply(request, code):
    school = _public_school(code)
    config = services.settings_for(school)
    intake = _public_intake(school, request)
    if not config.allow_public_applications:
        messages.error(request, "Online applications are currently closed.")
        return redirect("admissions_public:landing", code=school.code or school.pk)

    if request.method == "POST":
        if _public_rate_limited(request):
            messages.error(
                request,
                "Too many applications from this connection. Please wait an hour "
                "or contact the school office.")
            return render(request, "admissions/public_apply.html", {
                "school": school, "config": config, "intake": intake,
                "intakes": AdmissionIntake.objects.filter(school=school, is_active=True),
                "classes": SchoolClass.objects.filter(school=school).order_by("name"),
                "streams": Stream.objects.filter(school=school).order_by("name"),
                "years": AcademicYear.objects.filter(school=school).order_by("-name"),
            })
        full_name = (request.POST.get("full_name") or "").strip()
        parent_name = (request.POST.get("parent_name") or "").strip()
        parent_contact = ((request.POST.get("parent_email") or "").strip()
                          or (request.POST.get("parent_phone") or "").strip())
        errors = []
        if not full_name:
            errors.append("Enter the applicant's full name.")
        if not parent_name:
            errors.append("Enter the parent or guardian's name.")
        if not parent_contact:
            errors.append("Give a parent email address or phone number so the school "
                          "can reach you.")
        for error in errors:
            messages.error(request, error)
        if not errors:
            class_id = request.POST.get("target_class") or ""
            stream_id = request.POST.get("target_stream") or ""
            year_id = request.POST.get("academic_year") or ""
            application = AdmissionApplication.objects.create(
                school=school,
                reference=services.next_reference(school),
                intake=intake,
                category=(request.POST.get("category") or
                          (intake.name if intake else "General"))[:120],
                source=services.SOURCE_NATIVE,
                status=STATUS_SUBMITTED,
                full_name=full_name[:255],
                gender=(request.POST.get("gender") or "")[:10],
                date_of_birth=services.coerce_date(request.POST.get("date_of_birth")),
                previous_school=(request.POST.get("previous_school") or "")[:255],
                student_type=(request.POST.get("student_type") or "")[:20],
                target_class=(SchoolClass.objects.filter(
                    pk=int(class_id), school=school).first()
                    if class_id.isdigit() else (intake.target_class if intake else None)),
                target_stream=(Stream.objects.filter(
                    pk=int(stream_id), school=school).first()
                    if stream_id.isdigit() else (intake.target_stream if intake else None)),
                academic_year=(AcademicYear.objects.filter(
                    pk=int(year_id), school=school).first()
                    if year_id.isdigit() else (intake.academic_year if intake else None)),
                parent_name=parent_name[:200],
                parent_email=(request.POST.get("parent_email") or "")[:254],
                parent_phone=(request.POST.get("parent_phone") or "")[:40],
                address=request.POST.get("address") or "",
                notes=request.POST.get("notes") or "",
                medical_notes=request.POST.get("medical_notes") or "",
                registration_fee=(intake.registration_fee if intake
                                  else config.registration_fee),
                payment_status=("pending" if (intake.registration_fee if intake
                                               else config.registration_fee) else
                                "not_required"),
                submitted_at=timezone.now(),
                submitted_answers={key: value for key, value in request.POST.items()
                                   if key not in ("csrfmiddlewaretoken", "intake")},
            )
            services.record_event(application, "submitted",
                                  to_status=STATUS_SUBMITTED,
                                  note="Submitted through the public application form.")
            return render(request, "admissions/public_success.html", {
                "school": school, "application": application, "config": config,
            })

    return render(request, "admissions/public_apply.html", {
        "school": school,
        "config": config,
        "intake": intake,
        "intakes": AdmissionIntake.objects.filter(school=school, is_active=True),
        "classes": SchoolClass.objects.filter(school=school).order_by("name"),
        "streams": Stream.objects.filter(school=school).order_by("name"),
        "years": AcademicYear.objects.filter(school=school).order_by("-name"),
    })


@csrf_protect
def public_status(request, code):
    school = _public_school(code)
    result = None
    error = ""
    if request.method == "POST":
        reference = (request.POST.get("reference") or "").strip()
        contact = (request.POST.get("contact") or "").strip().lower()
        application = AdmissionApplication.objects.filter(
            school=school, reference__iexact=reference).first()
        if application is None:
            error = "No application matches that reference at this school."
        else:
            match = (application.parent_email or "").lower() == contact or (
                (application.parent_phone or "").replace(" ", "")
                == contact.replace(" ", ""))
            if not match:
                error = ("The contact details do not match this application. "
                         "Use the email or phone number you applied with.")
            else:
                result = application
    return render(request, "admissions/public_status.html", {
        "school": school, "result": result, "error": error,
    })
