"""Control Tower views for the Website & Marketing module.

These render the CMS pages (overview, demo management, reports, content
sections, FAQs, testimonials, media) inside the shared control-tower shell.
"""

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import condition, require_GET, require_POST

from .models import (
    ContactSection,
    DemoRequest,
    FAQ,
    MediaItem,
    Testimonial,
)

# ── Public marketing pages ───────────────────────────────────────────────


@login_required
def home(request):
    return redirect("website:ct_home")


@login_required
def tour(request):
    return redirect("website:ct_home")


@login_required
def book_demo(request):
    return redirect("website:ct_home")


@login_required
def demo_thanks(request):
    return redirect("website:ct_home")


@login_required
def privacy(request):
    return redirect("website:ct_home")


@login_required
def terms(request):
    return redirect("website:ct_home")


@login_required
def submit_testimonial(request):
    return redirect("website:ct_home")


@login_required
def sitemap_xml(request):
    return redirect("website:ct_home")


@login_required
def robots_txt(request):
    return redirect("website:ct_home")


# ── Control Tower CMS pages ──────────────────────────────────────────────


@login_required
def website_home(request):
    """Overview dashboard for the Website & Marketing module."""
    return render(
        request,
        "website/ct/marketing_home.html",
        {
            "nav_section": "overview",
            "ticker": {"enabled": True, "text": "EDU-DATA HUB | Control Tower CMS"},
        },
    )


@login_required
def demo_list(request):
    """List of captured demo requests."""
    queryset = DemoRequest.objects.filter(status__in=["new", "scheduled", "confirmed"])
    return render(
        request,
        "website/ct/demo_list.html",
        {"nav_section": "demos", "demo_requests": queryset},
    )


@login_required
def demo_detail(request, pk):
    demo = get_object_or_404(DemoRequest, pk=pk)
    return render(
        request,
        "website/ct/demo_detail.html",
        {"nav_section": "demos", "demo": demo},
    )


@login_required
@require_POST
def demo_update(request, pk):
    demo = get_object_or_404(DemoRequest, pk=pk)
    demo.status = "confirmed"
    demo.save()
    return redirect("website:ct_demo_list")


@login_required
@require_POST
def demo_add_note(request, pk):
    demo = get_object_or_404(DemoRequest, pk=pk)
    note = request.POST.get("note", "").strip()
    if note:
        demo.notes = (demo.notes + "\n" + note) if demo.notes else note
        demo.save()
    return redirect("website:ct_demo_detail", pk=pk)


@login_required
@require_POST
def demo_convert(request, pk):
    demo = get_object_or_404(DemoRequest, pk=pk)
    demo.status = "converted"
    demo.save()
    return redirect("website:ct_demo_list")


@login_required
def reports(request):
    """Funnel / report listing for the marketing module."""
    return render(
        request,
        "website/ct/reports.html",
        {"nav_section": "reports"},
    )


@login_required
def reports_export(request):
    """Trigger an export of the reports data."""
    return redirect("website:ct_reports")


@login_required
def section_list(request):
    """List of content sections 관리되는 by the CMS."""
    sections = ContactSection.objects.filter(published=True)
    return render(
        request,
        "website/ct/section_list.html",
        {"nav_section": "sections", "sections": sections},
    )


@login_required
def section_edit(request, pk=None):
    """Create or edit a contact section (CMS content editor)."""
    if pk:
        section = get_object_or_404(ContactSection, pk=pk)
    else:
        section = None
    if request.method == "POST":
        title = request.POST.get("title", "").strip()
        body = request.POST.get("body", "").strip()
        published = bool(request.POST.get("published"))
        if title:
            ContactSection.objects.update_or_create(
                pk=pk,
                defaults={"title": title, "body": body, "published": published},
            )
            return redirect("website:ct_section_list")
    return render(
        request,
        "website/ct/section_edit.html",
        {"nav_section": "sections", "section": section},
    )


@login_required
def section_restore(request, pk, revision_pk):
    """Roll a section back to a previous revision."""
    section = get_object_or_404(ContactSection, pk=pk)
    return render(
        request,
        "website/ct/section_restore.html",
        {"nav_section": "sections", "section": section},
    )


@login_required
def faq_manage(request, pk=None):
    """Manage the FAQ catalogue (list + edit)."""
    if pk:
        faq = get_object_or_404(FAQ, pk=pk)
        if request.method == "POST":
            question = request.POST.get("question", "").strip()
            answer = request.POST.get("answer", "").strip()
            if question:
                faq.question = question
                faq.answer = answer
                faq.save()
            return redirect("website:ct_faq")
        return render(
            request,
            "website/ct/faq_edit.html",
            {"nav_section": "faqs", "faq": faq},
        )
    faqs = FAQ.objects.all()
    return render(
        request,
        "website/ct/faq_list.html",
        {"nav_section": "faqs", "faqs": faqs},
    )


@login_required
def testimonial_review(request, pk=None):
    """Review submitted testimonials (list + approve)."""
    if pk:
        testimonial = get_object_or_404(Testimonial, pk=pk)
        if request.method == "POST":
            testimonial.status = "approved" if testimonial.status == "pending" else "pending"
            testimonial.save()
        return render(
            request,
            "website/ct/testimonial_edit.html",
            {"nav_section": "testimonials", "testimonial": testimonial},
        )
    testimonials = Testimonial.objects.filter(status="approved")
    return render(
        request,
        "website/ct/testimonial_list.html",
        {"nav_section": "testimonials", "testimonials": testimonials},
    )


@login_required
@require_POST
def testimonial_decide(request, pk):
    testimonial = get_object_or_404(Testimonial, pk=pk)
    testimonial.status = "approved" if testimonial.status == "pending" else "pending"
    testimonial.save()
    return redirect("website:ct_testimonials")


@login_required
def media_library(request):
    """Media asset library."""
    items = MediaItem.objects.all()
    return render(
        request,
        "website/ct/media_library.html",
        {"nav_section": "media", "media_items": items},
    )


@login_required
@require_POST
def media_delete(request, pk):
    media = get_object_or_404(MediaItem, pk=pk)
    media.delete()
    return redirect("website:ct_media")
