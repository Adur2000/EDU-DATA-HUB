"""Control Tower views: Demo Management + Website & Marketing CMS.

Access control: every view here requires a signed-in platform operator
(superuser or role in ceo/super_admin). School users, teachers, students,
parents and anonymous visitors are rejected — demo leads, contact details
and internal notes never leave the Control Tower.
"""
from __future__ import annotations

import csv
import json
import logging
from collections import Counter
from datetime import timedelta
from statistics import median

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from results.audit import log_event

from .forms import (
    ConvertDemoForm,
    DemoNoteForm,
    DemoWorkflowForm,
    FAQForm,
    MediaAssetForm,
    SiteSectionForm,
    TestimonialReviewForm,
)
from .models import (
    ContentRevision,
    DEMO_INTEREST_CHOICES,
    DemoActivity,
    DemoRequest,
    DemoStatus,
    FAQ,
    MediaAsset,
    SectionStatus,
    SiteSection,
    Testimonial,
    TestimonialStatus,
)

logger = logging.getLogger(__name__)

User = get_user_model()


def ct_operator_required(view):
    """Allow only platform operators (superuser / ceo / super_admin)."""

    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            messages.info(request, "Please sign in to access the Control Tower.")
            return redirect(f"/login/?next={request.path}")
        if not (user.is_superuser
                or getattr(user, "role", "") in ("ceo", "super_admin")):
            raise PermissionDenied(
                "Demo management and website content are restricted to "
                "platform operators."
            )
        return view(request, *args, **kwargs)

    return wrapper


# ===========================================================================
# DEMO MANAGEMENT
# ===========================================================================

@ct_operator_required
def demo_list(request):
    """Searchable, filterable list of demo requests with funnel metrics."""
    qs = DemoRequest.objects.select_related("assigned_to", "converted_school")

    q = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    interest = (request.GET.get("interest") or "").strip()
    date_from = (request.GET.get("from") or "").strip()
    date_to = (request.GET.get("to") or "").strip()
    school = (request.GET.get("school") or "").strip()

    if q:
        qs = qs.filter(
            Q(full_name__icontains=q)
            | Q(work_email__icontains=q)
            | Q(school_name__icontains=q)
            | Q(phone__icontains=q)
        )
    if status and status in DemoStatus.values:
        qs = qs.filter(status=status)
    if interest:
        qs = qs.filter(interests__icontains=interest)
    if school:
        qs = qs.filter(school_name__icontains=school)
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)

    # Funnel metrics (over ALL requests, not the filtered page).
    total = DemoRequest.objects.count()
    by_status = {
        row["status"]: row["n"]
        for row in DemoRequest.objects.values("status").annotate(n=Count("id"))
    }
    converted = DemoRequest.objects.filter(
        converted_school__isnull=False,
    ).count()
    follow_ups_due = sum(
        1 for r in DemoRequest.objects.filter(status=DemoStatus.FOLLOW_UP)
        if r.is_overdue_follow_up
    )
    conversion_rate = (converted / total * 100) if total else 0.0

    context = {
        "nav_section": "demos",
        "demo_requests": qs[:200],
        "filters": {"q": q, "status": status, "interest": interest,
                    "from": date_from, "to": date_to, "school": school},
        "status_choices": DemoStatus.choices,
        "metrics": {
            "total": total,
            "new": by_status.get("new", 0),
            "scheduled": by_status.get("scheduled", 0),
            "completed": by_status.get("completed", 0),
            "follow_up": by_status.get("follow_up", 0),
            "closed": by_status.get("closed", 0),
            "converted": converted,
            "conversion_rate": round(conversion_rate, 1),
            "follow_ups_due": follow_ups_due,
        },
    }
    return render(request, "website/ct/demo_list.html", context)


@ct_operator_required
def demo_detail(request, pk):
    demo = get_object_or_404(
        DemoRequest.objects.select_related("assigned_to", "converted_school"), pk=pk,
    )
    return render(request, "website/ct/demo_detail.html", {
        "nav_section": "demos",
        "demo": demo,
        "workflow_form": DemoWorkflowForm(instance=demo),
        "note_form": DemoNoteForm(),
        "convert_form": ConvertDemoForm(),
        "activities": demo.activities.select_related("actor"),
        "status_choices": DemoStatus.choices,
    })


@ct_operator_required
@require_POST
def demo_update(request, pk):
    """Apply status / assignment / scheduling changes (+ audit trail)."""
    demo = get_object_or_404(DemoRequest, pk=pk)
    form = DemoWorkflowForm(request.POST, instance=demo)
    if form.is_valid():
        old_status = demo.status
        demo = form.save()
        if old_status != demo.status:
            DemoActivity.objects.create(
                demo_request=demo, actor=request.user, kind="status",
                body=f"Status changed from '{old_status}' to '{demo.status}'.",
            )
        if demo.status == DemoStatus.SCHEDULED and demo.scheduled_at:
            DemoActivity.objects.create(
                demo_request=demo, actor=request.user, kind="schedule",
                body=f"Demo scheduled for "
                     f"{demo.scheduled_at:%a, %d %b %Y %H:%M} "
                     f"({demo.get_demo_format_display()}).",
            )
        log_event(request.user, None, f"Demo request #{demo.pk} updated",
                  module="website", model_name="DemoRequest", request=request)
        messages.success(request, "Demo request updated.")
    else:
        messages.error(request, "Could not update — please check the form.")
    return redirect("website:ct_demo_detail", pk=pk)


@ct_operator_required
@require_POST
def demo_add_note(request, pk):
    """Record contact history / internal notes (never public)."""
    demo = get_object_or_404(DemoRequest, pk=pk)
    form = DemoNoteForm(request.POST)
    if form.is_valid():
        DemoActivity.objects.create(
            demo_request=demo,
            actor=request.user,
            kind=form.cleaned_data["kind"],
            body=form.cleaned_data["body"].strip(),
        )
        messages.success(request, "Note recorded.")
    else:
        messages.error(request, "Note could not be saved.")
    return redirect("website:ct_demo_detail", pk=pk)


@ct_operator_required
@require_POST
def demo_convert(request, pk):
    """Mark a request converted onto an EXISTING school record.

    Linking (never creating) the school prevents duplicate onboarding or
    duplicate school rows when a prospect becomes a customer.
    """
    demo = get_object_or_404(DemoRequest, pk=pk)
    form = ConvertDemoForm(request.POST)
    if form.is_valid():
        school = form.cleaned_data["school"]
        if school is None:
            messages.error(request, "Select the school this prospect became.")
            return redirect("website:ct_demo_detail", pk=pk)
        with transaction.atomic():
            demo.converted_school = school
            demo.converted_at = timezone.now()
            demo.status = DemoStatus.CLOSED
            demo.save(update_fields=[
                "converted_school", "converted_at", "status", "updated_at"])
            DemoActivity.objects.create(
                demo_request=demo, actor=request.user, kind="convert",
                body=f"Marked converted — linked to existing school "
                     f"'{school.name}' (#{school.pk}).",
            )
        log_event(request.user, None,
                  f"Demo request #{demo.pk} converted to school #{school.pk}",
                  module="website", model_name="DemoRequest", request=request)
        messages.success(request, f"Marked as converted → {school.name}.")
    else:
        messages.error(request, "Could not record the conversion.")
    return redirect("website:ct_demo_detail", pk=pk)


# ===========================================================================
# WEBSITE & MARKETING (CMS)
# ===========================================================================

@ct_operator_required
def website_home(request):
    """Unified *Website Management* hub: the demo pipeline and the site
    content in one professional workspace for platform operators."""
    month_ago = timezone.now() - timedelta(days=30)
    qs = DemoRequest.objects.all()

    total = qs.count()
    converted = qs.filter(converted_school__isnull=False).count()
    by_status = {
        row["status"]: row["n"]
        for row in qs.values("status").annotate(n=Count("id"))
    }
    follow_ups_due = sum(
        1 for r in qs.filter(status=DemoStatus.FOLLOW_UP)
        if r.is_overdue_follow_up
    )

    context = {
        "nav_section": "overview",
        "demo_metrics": {
            "total": total,
            "last30": qs.filter(created_at__gte=month_ago).count(),
            "new": by_status.get("new", 0),
            "scheduled": by_status.get("scheduled", 0),
            "completed": by_status.get("completed", 0),
            "follow_up": by_status.get("follow_up", 0),
            "converted": converted,
            "conversion_rate": round(converted / total * 100, 1) if total else 0.0,
            "follow_ups_due": follow_ups_due,
        },
        "recent_demos": qs.select_related("assigned_to", "converted_school")[:6],
        "sections": SiteSection.objects.all()[:100],
        "published_sections": SiteSection.objects.filter(
            status=SectionStatus.PUBLISHED).count(),
        "faqs": FAQ.objects.all()[:100],
        "live_faqs": FAQ.objects.filter(is_published=True).count(),
        "pending_testimonials": Testimonial.objects.filter(
            status=TestimonialStatus.PENDING).count(),
        "published_testimonials": Testimonial.objects.filter(
            status=TestimonialStatus.APPROVED).count(),
        "media_count": MediaAsset.objects.count(),
        "recent_revisions": ContentRevision.objects.select_related(
            "section", "faq", "actor")[:10],
    }
    return render(request, "website/ct/marketing_home.html", context)


# -- shared helpers for reports + CSV export ---------------------------------

def _report_range(request):
    """Optional ``from``/``to`` date filters, shared by reports + export."""
    date_from = (request.GET.get("from") or "").strip()
    date_to = (request.GET.get("to") or "").strip()
    qs = DemoRequest.objects.select_related("assigned_to", "converted_school")
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)
    return qs, date_from, date_to


def _choice_label(field: str, value: str) -> str:
    choices = dict(DemoRequest._meta.get_field(field).choices)
    return choices.get(value, value)


@ct_operator_required
def reports(request):
    """Funnel, demand and acquisition reports for website demo leads."""
    qs, date_from, date_to = _report_range(request)

    total = qs.count()
    converted = qs.filter(converted_school__isnull=False).count()
    by_status = {
        row["status"]: row["n"]
        for row in qs.values("status").annotate(n=Count("id"))
    }
    follow_ups_due = sum(
        1 for r in qs.filter(status=DemoStatus.FOLLOW_UP)
        if r.is_overdue_follow_up
    )
    funnel = [(label, by_status.get(value, 0)) for value, label in DemoStatus.choices]
    funnel.append(("→ Converted to a school", converted))

    # Monthly trend (every month present in the filtered range).
    monthly = (
        qs.annotate(month=TruncMonth("created_at"))
        .values("month").annotate(n=Count("id")).order_by("month")
    )
    trend_labels = [m["month"].strftime("%b %y") if m["month"] else "—"
                    for m in monthly]
    trend_values = [m["n"] for m in monthly]

    # Demand by area of interest (stored as comma-separated codes).
    interest_counts = Counter()
    for raw in qs.values_list("interests", flat=True):
        interest_counts.update(
            c.strip() for c in (raw or "").split(",") if c.strip())
    interest_lookup = dict(DEMO_INTEREST_CHOICES)
    top_interests = sorted(
        ((interest_lookup.get(code, code), n) for code, n in interest_counts.items()),
        key=lambda kv: kv[1], reverse=True,
    )[:8]

    def _breakdown(field):
        return [
            {"label": _choice_label(field, row[field]), "n": row["n"]}
            for row in qs.values(field).annotate(n=Count("id")).order_by("-n")
        ]

    by_format = _breakdown("demo_format")
    by_population = _breakdown("student_population")
    top_schools = list(
        qs.values("school_name").annotate(n=Count("id"))
        .order_by("-n", "school_name")[:8]
    )

    # Acquisition sources (UTM tags → referrer host → Direct).
    demos = list(qs.prefetch_related("activities"))
    top_sources = Counter(d.source_label() for d in demos).most_common(8)

    # Response performance: hours from request → first human touch.
    first_touch = []
    for d in demos:
        acts = list(d.activities.all())
        if acts:
            first = min(a.created_at for a in acts)
            first_touch.append((first - d.created_at).total_seconds() / 3600.0)
    median_touch = round(median(first_touch), 1) if first_touch else None

    chart_data = json.dumps({
        "trend": {"labels": trend_labels, "values": trend_values},
        "interests": {
            "labels": [i[0] for i in top_interests],
            "values": [i[1] for i in top_interests],
        },
        "formats": {
            "labels": [r["label"] for r in by_format],
            "values": [r["n"] for r in by_format],
        },
        "populations": {
            "labels": [r["label"] for r in by_population],
            "values": [r["n"] for r in by_population],
        },
        "sources": {
            "labels": [s[0] for s in top_sources],
            "values": [s[1] for s in top_sources],
        },
    }).replace("</", "<\\/")   # never allow a stray </script> breakout

    export_query = "?" + request.GET.urlencode() if request.GET.urlencode() else ""

    context = {
        "nav_section": "reports",
        "filters": {"from": date_from, "to": date_to},
        "metrics": {
            "total": total,
            "converted": converted,
            "conversion_rate": round(converted / total * 100, 1) if total else 0.0,
            "scheduled": by_status.get("scheduled", 0),
            "completed": by_status.get("completed", 0),
            "follow_ups_due": follow_ups_due,
            "median_first_touch": median_touch,
        },
        "funnel": funnel,
        "top_interests": top_interests,
        "by_format": by_format,
        "by_population": by_population,
        "top_schools": top_schools,
        "top_sources": top_sources,
        "chart_data": chart_data,
        "export_url": reverse("website:ct_reports_export") + export_query,
    }
    return render(request, "website/ct/reports.html", context)


@ct_operator_required
def reports_export(request):
    """CSV export of every demo lead (respects the same date filters)."""
    qs, _, _ = _report_range(request)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="demo-requests.csv"'
    writer = csv.writer(response)
    writer.writerow([
        "Received", "Name", "Work email", "Phone", "School", "Role",
        "Population", "Interests", "Format", "Preferred at",
        "Asked us to contact", "Status", "Assigned to", "Demo time",
        "Converted school", "Converted at", "Source", "UTM source",
        "UTM medium", "UTM campaign", "Referrer", "Marketing consent",
        "Message", "IP",
    ])
    for d in qs.iterator():
        writer.writerow([
            d.created_at.strftime("%Y-%m-%d %H:%M"),
            d.full_name, d.work_email, d.phone, d.school_name,
            d.professional_role, d.get_student_population_display(),
            "; ".join(d.interest_labels()), d.get_demo_format_display(),
            d.preferred_at.strftime("%Y-%m-%d %H:%M") if d.preferred_at else "",
            "yes" if d.contact_to_arrange else "no",
            d.get_status_display(),
            (d.assigned_to.get_full_name() or d.assigned_to.username)
            if d.assigned_to else "",
            d.scheduled_at.strftime("%Y-%m-%d %H:%M") if d.scheduled_at else "",
            d.converted_school.name if d.converted_school else "",
            d.converted_at.strftime("%Y-%m-%d") if d.converted_at else "",
            d.source_label(), d.utm_source, d.utm_medium, d.utm_campaign,
            d.referrer, "yes" if d.marketing_consent else "no",
            d.message, d.submitted_ip or "",
        ])
    return response


# -- content sections -------------------------------------------------------

@ct_operator_required
def section_list(request):
    return render(request, "website/ct/section_list.html", {
        "nav_section": "sections",
        "sections": SiteSection.objects.all(),
    })


@ct_operator_required
@require_http_methods(["GET", "POST"])
def section_edit(request, pk=None):
    section = (get_object_or_404(SiteSection, pk=pk) if pk else None)
    if request.method == "POST":
        form = SiteSectionForm(request.POST, instance=section)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.updated_by = request.user
            action = request.POST.get("action", "save")
            if action == "publish":
                obj.status = SectionStatus.PUBLISHED
                obj.published_at = timezone.now()
            elif action == "archive":
                obj.status = SectionStatus.ARCHIVED
            obj.save()
            log_event(request.user, None,
                      f"Site section '{obj.key}' {action}",
                      module="website", model_name="SiteSection", request=request)
            messages.success(request, f"Saved '{obj.key}'.")
            return redirect("website:ct_section_list")
    else:
        form = SiteSectionForm(instance=section)
    return render(request, "website/ct/section_edit.html", {
        "nav_section": "sections",
        "form": form, "section": section,
        "revisions": (section.revisions.select_related("actor")[:30]
                      if section else ContentRevision.objects.none()),
    })


@ct_operator_required
@require_POST
def section_restore(request, pk, revision_pk):
    """Restore an earlier snapshot of a section's copy."""
    section = get_object_or_404(SiteSection, pk=pk)
    revision = get_object_or_404(ContentRevision, pk=revision_pk, section=section)
    snap = revision.snapshot or {}
    section.title = snap.get("title", section.title)
    section.body = snap.get("body", section.body)
    section.seo_title = snap.get("seo_title", section.seo_title)
    section.seo_description = snap.get(
        "seo_description", section.seo_description)
    section.updated_by = request.user
    section.save()
    ContentRevision.objects.create(
        section=section, action="restore", snapshot=snap, actor=request.user)
    messages.success(request, "Previous version restored.")
    return redirect("website:ct_section_edit", pk=section.pk)


# -- FAQ --------------------------------------------------------------------

@ct_operator_required
@require_http_methods(["GET", "POST"])
def faq_manage(request, pk=None):
    faq = (get_object_or_404(FAQ, pk=pk) if pk else None)
    if request.method == "POST":
        if request.POST.get("action") == "delete" and faq:
            faq.delete()
            messages.success(request, "FAQ deleted.")
            return redirect("website:ct_faq")
        form = FAQForm(request.POST, instance=faq)
        if form.is_valid():
            form.save()
            messages.success(request, "FAQ saved.")
            return redirect("website:ct_faq")
    else:
        form = FAQForm(instance=faq)
    return render(request, "website/ct/faq_manage.html", {
        "nav_section": "faqs",
        "form": form, "faq": faq, "faqs": FAQ.objects.all(),
    })


# -- testimonials moderation ------------------------------------------------

@ct_operator_required
def testimonial_review(request):
    status_filter = (request.GET.get("status") or "pending").strip()
    if status_filter not in TestimonialStatus.values:
        status_filter = "pending"
    items = Testimonial.objects.filter(status=status_filter)
    return render(request, "website/ct/testimonials.html", {
        "nav_section": "testimonials",
        "testimonials": items,
        "status_choices": TestimonialStatus.choices,
        "active_status": status_filter,
    })


@ct_operator_required
@require_POST
def testimonial_decide(request, pk):
    testimonial = get_object_or_404(Testimonial, pk=pk)
    form = TestimonialReviewForm(request.POST, instance=testimonial)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.reviewed_by = request.user
        if obj.status == TestimonialStatus.APPROVED and not obj.published_at:
            obj.published_at = timezone.now()
        obj.save()
        log_event(request.user, None,
                  f"Testimonial #{obj.pk} → {obj.status}",
                  module="website", model_name="Testimonial", request=request)
        messages.success(request, f"Testimonial marked '{obj.status}'.")
    else:
        messages.error(request, "Could not update the testimonial.")
    next_url = request.POST.get("next") or "/control-tower/website/testimonials/"
    return redirect(next_url)


# -- media library ----------------------------------------------------------

@ct_operator_required
@require_http_methods(["GET", "POST"])
def media_library(request):
    if request.method == "POST":
        form = MediaAssetForm(request.POST, request.FILES)
        if form.is_valid():
            asset = form.save(commit=False)
            asset.uploaded_by = request.user
            asset.save()
            log_event(request.user, None,
                      f"Uploaded media '{asset.title}'",
                      module="website", model_name="MediaAsset", request=request)
            messages.success(request, "Image uploaded.")
            return redirect("website:ct_media")
        messages.error(request, "Upload rejected — check the file type and size.")
    else:
        form = MediaAssetForm()
    return render(request, "website/ct/media.html", {
        "nav_section": "media",
        "form": form, "assets": MediaAsset.objects.all()[:120],
    })


@ct_operator_required
@require_POST
def media_delete(request, pk):
    asset = get_object_or_404(MediaAsset, pk=pk)
    asset.file.delete(save=False)
    asset.delete()
    messages.success(request, "Image deleted.")
    return redirect("website:ct_media")
